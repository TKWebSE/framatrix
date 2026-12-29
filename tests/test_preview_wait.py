"""#72: the preview starts at the playhead, plays on section by section, and an edit while
paused redraws the frame from the pictures already decoded."""

import subprocess
from threading import Event

import pytest
from PySide6.QtGui import QColor, QImage

from fmx import media, preview, render
from fmx.model import Clip, Key, Project
from tests.media import channels, probe, rgb_frames, rms


@pytest.fixture
def halves(tmp_path, app):
    """A 1280x720 movie, red on the left and blue on the right, to see where it is drawn."""
    path = tmp_path / "左赤 右青.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "color=red:s=640x720:r=10:d=3",
            "-f",
            "lavfi",
            "-i",
            "color=blue:s=640x720:r=10:d=3",
            "-filter_complex",
            "[0:v][1:v]hstack",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            str(path),
        ],
        check=True,
        timeout=30,
    )
    return path


def sources(monkeypatch):
    made = []
    source = render.Source

    def observe(*args, **kw):
        reader = source(*args, **kw)
        made.append(reader)
        return reader

    monkeypatch.setattr(render, "Source", observe)
    return made


def difference(a, b):
    assert (a.width(), a.height()) == (b.width(), b.height())
    total = 0
    for y in range(0, a.height(), 4):
        for x in range(0, a.width(), 4):
            p, q = a.pixelColor(x, y), b.pixelColor(x, y)
            total += abs(p.red() - q.red()) + abs(p.green() - q.green()) + abs(p.blue() - q.blue())
    return total / ((a.width() // 4) * (a.height() // 4) * 3)


def test_preview_decodes_small_and_keeps_the_layout(app, halves, monkeypatch):
    p = Project(width=1280, height=720, fps=10, assets=[media.probe(halves)])
    p.tracks[2].clips = [Clip(asset=0, length=30)]
    p.tracks[1].clips = [
        Clip(
            asset=0,
            length=30,
            cover=True,
            rotation=20,
            x=200,
            keys=[Key(0, 0, 0, 0.5, 1), Key(29, 0, 0, 1.5, 1)],
        )
    ]
    made = sources(monkeypatch)
    small = render.frame(p, 15, 320)
    assert all(reader.w < 1280 for reader in made)
    # The same frame decoded at full size, drawn on the same preview canvas.
    monkeypatch.setattr(render, "decode_size", lambda p, a, c, w: (a.width, a.height))
    full = render.frame(p, 15, 320)
    assert difference(small, full) < 6
    # Export decodes at full size.
    made.clear()
    render.frame(p, 15)
    assert all((reader.w, reader.h) == (1280, 720) for reader in made)


def test_decode_size_follows_the_largest_zoom(app, halves):
    a = media.probe(halves)
    p = Project(width=1920, height=1080)
    assert render.decode_size(p, a, Clip(asset=0), 1920) == (1280, 720)
    w, h = render.decode_size(p, a, Clip(asset=0), 640)
    assert (w, h) == (800, 450) and w / h == pytest.approx(16 / 9, abs=0.01)
    zoomed = render.decode_size(p, a, Clip(asset=0, keys=[Key(0, 0, 0, 1, 1), Key(9, 0, 0, 1.6, 1)]), 640)
    assert zoomed == (1280, 720)


def test_paused_edit_redraws_from_kept_pictures(app, halves, monkeypatch):
    p = Project(width=640, height=360, fps=10, assets=[media.probe(halves)])
    p.tracks[2].clips = [Clip(asset=0, length=30)]
    p.tracks[0].clips = [Clip(length=30, text="字幕")]
    made = sources(monkeypatch)
    session = render.StillRenderer()
    try:
        session.frame(p, 12, 320)
        assert len(made) == 1
        # A caption and the position of the picture change; the source picture does not.
        p.tracks[0].clips[0].text = "変えた字幕"
        p.tracks[2].clips[0].x = 120
        session.close()  # As the window does on every edit.
        image = session.frame(p, 12, 320)
        assert len(made) == 1 and made[0].proc.poll() is not None
        assert difference(image, render.frame(p, 12, 320)) < 1
        # Colour, trim and speed change what the decoder makes, so they decode again.
        for change, value in (("brightness", 0.3), ("speed", 0.5), ("offset", 0.5)):
            setattr(p.tracks[2].clips[0], change, value)
            session.close()
            before = len(made)
            image = session.frame(p, 12, 320)
            assert len(made) == before + 1, change
            assert difference(image, render.frame(p, 12, 320)) < 1, change
    finally:
        session.release()
    assert not session.frames.images


def test_source_frames_stay_within_their_limit(app):
    frames = render.SourceFrames()
    frames.limit = 3 * 100 * 100 * 4
    for n in range(5):
        image = QImage(100, 100, QImage.Format.Format_RGB32)
        image.fill(QColor(n, 0, 0))
        frames.put(n, image)
    assert list(frames.images) == [2, 3, 4] and frames.bytes == frames.limit
    assert frames.get(0) is None and frames.get(4).pixelColor(0, 0).red() == 4


def test_section_starts_at_the_playhead_and_keeps_sound_in_step(app, tmp_path, footage, noise, monkeypatch):
    fps = 10
    p = Project(width=320, height=180, fps=fps, assets=list(map(media.probe, [footage, noise[0]])))
    p.tracks[2].clips = [Clip(asset=0, length=30 * fps)]
    p.tracks[3].clips = [Clip(asset=1, start=9 * fps, length=2 * fps, fade_in=5)]
    folder = tmp_path / "cache"
    folder.mkdir()
    cache = preview.ProxyCache(folder)
    calls = []
    segment = preview._segment

    def observe(p, path, start, end, *args):
        calls.append((start, end))
        return segment(p, path, start, end, *args)

    monkeypatch.setattr(preview, "_segment", observe)
    progress = []
    middle = tmp_path / "middle.mp4"
    peak, _, first, last = cache.render_window(p, middle, 320, 150, 1, progress=progress.append)
    assert (first, last) == (100, 200) and calls == [(100, 200)]
    assert progress == sorted(progress) and progress[-1] == 100 and peak is not None
    video, audio = probe(middle)
    assert int(video["nb_frames"]) == 100 and abs(float(audio["duration"]) - 10) < 0.05
    pixels = rgb_frames(middle, 320, 180, [49, 51])
    assert pixels[49][2] > 200 and pixels[51][1] > 200  # Blue until 15 s, then green.
    # The section's sound is the full mix from 10 s: the noise rings on until 11 s.
    whole = tmp_path / "whole.mp4"
    cache.render(p, whole, 320)
    left, _ = channels(middle)
    full, _ = channels(whole)
    assert rms(left, 0.5) > 500 and rms(left, 1.5) < 40
    assert rms(left, 0.5) == pytest.approx(rms(full, 10.5), rel=0.05)

    calls.clear()
    start = tmp_path / "start.mp4"
    *_, first, last = cache.render_window(p, start, 320, 0, 1)
    # One block is rendered; the cached block after it joins without rendering.
    assert (first, last) == (0, 300) and calls == []
    p.tracks[2].clips[0].opacity = 0.5
    *_, first, last = cache.render_window(p, tmp_path / "edited.mp4", 320, 0, 1)
    assert (first, last) == (0, 100) and calls == [(0, 100)]
    *_, first, last = cache.render_window(p, tmp_path / "rest.mp4", 320, 100, 5, limit=1)
    assert (first, last) == (100, 200) and calls == [(0, 100), (100, 200)]


def test_playback_waits_for_the_next_section_and_goes_on(app, tmp_path, still, monkeypatch):
    from fmx.ui import MainWindow
    from tests.test_ui import settle, wait_until

    p = Project(width=320, height=180, fps=5, assets=[media.probe(still)])
    p.tracks[1].clips = [Clip(asset=0, length=25)]
    gate = Event()
    segment = preview._segment

    def held(p, path, start, end, *args):
        if start:
            assert gate.wait(30)
        return segment(p, path, start, end, *args)

    monkeypatch.setattr(preview, "_segment", held)
    window = MainWindow()
    window.audio.setMuted(True)
    monkeypatch.setattr(window, "discard", lambda: True)
    window.preview_cache.seconds = 2  # Sections of 10 frames, 2 seconds of playback each.
    try:
        window.replace(p)
        settle(window)
        window.play()
        wait_until(lambda: window.proxy_range == (0, 10) and window.job and window.job.kind == "先読み", 30)
        assert window.main.isEnabled()  # Reading ahead does not block editing.
        wait_until(lambda: window.waiting, timeout=30)
        assert window.frame == 10 and not window.player.isPlaying()
        assert "準備" in window.status.text()
        window.play()  # Pressed while waiting: it keeps waiting.
        assert window.waiting
        gate.set()
        wait_until(lambda: window.proxy_range == (10, 25) and window.player.isPlaying(), timeout=30)
        assert not window.waiting
        wait_until(lambda: window.frame >= 12, timeout=30)
    finally:
        gate.set()
        window.close()
        app.processEvents()
