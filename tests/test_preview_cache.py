"""Use encoded MP4s to verify proxy reuse and sound at real section boundaries."""

from threading import Event

import pytest
from PySide6.QtGui import QColor, QImage

from fmx import media, preview, render
from fmx.model import Clip, Project
from tests.media import channels, probe, rgb_frames, rms


def pixel(buf):
    return tuple(buf[:3])


@pytest.mark.parametrize("fps", [24, 30, 29])
def test_edit_only_rebuilds_affected_video_block(app, tmp_path, still, footage, noise, monkeypatch, fps):
    p = Project(width=320, height=180, fps=fps, assets=list(map(media.probe, [footage, still, noise[0]])))
    p.tracks[2].clips = [Clip(asset=0, length=12 * fps + 3)]
    p.tracks[1].clips = [Clip(asset=1, start=fps, length=fps)]
    p.tracks[3].clips = [Clip(asset=2, start=9 * fps, length=2 * fps)]
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    cache = preview.ProxyCache(cache_dir)
    calls = []
    segment = preview._segment

    def observe(p, path, start, end, *args):
        calls.append((start, end))
        return segment(p, path, start, end, *args)

    monkeypatch.setattr(preview, "_segment", observe)
    a, b, c = (tmp_path / (name + ".mp4") for name in ("a", "b", "c"))
    progress = []
    cache.render(p, a, 320, progress=progress.append)
    assert calls == [(0, 10 * fps), (10 * fps, p.duration)]
    assert progress == sorted(progress) and progress[-1] == 100
    first = rgb_frames(a, 320, 180, [fps, 2 * fps, 10 * fps - 1, 10 * fps])
    assert pixel(first[fps])[0] > 220
    for n in (2 * fps, 10 * fps - 1, 10 * fps):
        assert pixel(first[n])[2] > 220
    left, right = channels(a)
    assert rms(left, 9.5) > 500 and rms(left, 10.5) > 500
    assert rms(right, 10.5) < 40 and rms(left, 8.5) < 40
    for changed in ("overlay", "audio"):
        calls.clear()
        if changed == "overlay":
            p.tracks[1].clips[0].opacity = 0.25
            dest = b
        else:
            p.tracks[3].clips[0].volume = 0.2
            dest = c
        cache.render(p, dest, 320)
        assert calls == ([(0, 10 * fps)] if changed == "overlay" else [])
        stream, _ = probe(dest)
        assert int(stream["nb_frames"]) == p.duration
        second = rgb_frames(dest, 320, 180, [fps, 10 * fps])
        assert 35 < pixel(second[fps])[0] < 100 and pixel(second[10 * fps])[2] > 220
    lower, _ = channels(c)
    assert 0.15 < rms(lower, 10.5) / rms(left, 10.5) < 0.25
    assert len(list(cache_dir.iterdir())) == 3


def test_source_replacement_and_cancel_no_partial(app, tmp_path, still, monkeypatch):
    p = Project(width=320, height=180, fps=5, assets=[media.probe(still)])
    p.tracks[1].clips = [Clip(asset=0, length=60)]
    folder = tmp_path / "cache"
    folder.mkdir()
    cache = preview.ProxyCache(folder)
    path = tmp_path / "before.mp4"
    cache.render(p, path, 320)
    existing = set(folder.iterdir())
    replacement = QImage(320, 180, QImage.Format.Format_RGB32)
    replacement.fill(QColor("blue"))
    assert replacement.save(str(still))
    stop = Event()

    def cancel(n):
        if n > 10:
            stop.set()

    out = tmp_path / "cancelled.mp4"
    with pytest.raises(render.Cancelled):
        cache.render(p, out, 320, stop, cancel)
    assert not out.exists() and set(folder.iterdir()) == existing
    after = tmp_path / "after.mp4"
    cache.render(p, after, 320)
    assert pixel(rgb_frames(after, 320, 180, [0, 50])[50])[2] > 220
    cache.clear()
    assert not list(folder.iterdir())


def test_window_uses_section_cache_when_editing(app, tmp_path, still, monkeypatch):
    from fmx.ui import MainWindow
    from tests.test_ui import settle, wait_until

    p = Project(width=320, height=180, fps=5, assets=[media.probe(still)])
    p.tracks[1].clips = [Clip(asset=0, start=0, length=20), Clip(asset=0, start=50, length=15)]
    calls = []
    segment = preview._segment

    def observe(p, path, start, end, *args):
        calls.append((start, end))
        return segment(p, path, start, end, *args)

    monkeypatch.setattr(preview, "_segment", observe)
    window = MainWindow()
    window.audio.setMuted(True)
    # No save prompt on teardown; the test never writes a project.
    monkeypatch.setattr(window, "discard", lambda: True)
    try:
        window.replace(p)
        settle(window)
        window.play()
        settle(window)
        # Only the block at the playhead is rendered before playback starts.
        assert window.proxy and window.proxy.is_file()
        assert calls == [(0, 50)] and window.proxy_range == (0, 50)
        wait_until(window.player.isPlaying, timeout=10)
        # The next section is rendered while the first one plays, and playback goes on into it.
        wait_until(lambda: window.ahead is not None or window.proxy_range == (50, 65), timeout=30)
        assert calls == [(0, 50), (50, 65)]
        wait_until(lambda: window.proxy_range == (50, 65) and window.frame >= 51, timeout=30)
        assert window.player.isPlaying() and window.job is None
        window.player.pause()
        calls.clear()
        assert window.edit(lambda p: setattr(p.tracks[1].clips[0], "opacity", 0.25))
        settle(window)
        assert window.proxy is None and window.ahead is None
        window.seek(0)
        settle(window)
        window.play()
        settle(window)
        # Only the edited block is rendered again; the cached one after it joins the section.
        assert window.proxy and window.proxy.is_file()
        assert calls == [(0, 50)] and window.proxy_range == (0, 65)
    finally:
        window.close()
        app.processEvents()
