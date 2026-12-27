"""Waveforms and small pictures on the timeline: made in the background, drawn inside clips."""

import wave
from array import array
from time import monotonic, sleep

from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from fmx import overview
from fmx.media import probe as import_asset
from fmx.model import Asset, Clip

from .test_ui import dialogs, settle, window  # noqa: F401


def silence_then_tone(path):
    """One second of silence, then one second of a loud square wave, mono 48 kHz."""
    samples = array("h", [0] * 48_000)
    samples.extend(12000 if (i // 50) % 2 else -12000 for i in range(48_000))
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, 48_000, 0, "NONE", "not compressed"))
        out.writeframes(samples.tobytes())
    return path


def colour(image, x=None, y=None):
    c = QColor(image.pixel(image.width() // 2 if x is None else x, image.height() // 2 if y is None else y))
    return c.red(), c.green(), c.blue()


def ready(view, what, asset, timeout=60):
    deadline = monotonic() + timeout
    while (result := view.get(what, asset)) is None:
        assert monotonic() < deadline, "Timed out waiting for the overview"
        QApplication.processEvents()
        sleep(0.02)
    return result


def test_peaks_follow_the_sound(app, tmp_path):
    asset = import_asset(silence_then_tone(tmp_path / "無音と音.wav"))
    result = overview.peaks(asset, overview.Event())
    assert abs(len(result.data) - 2 * overview.PEAK_RATE) <= 1
    assert result.level(0.05, 0.9) == 0
    # Square root of a 0.37 square wave, a little more where resampling rings at the edges.
    assert 0.55 < result.level(1.1, 1.9) < 0.75
    # Asking past the end, or for an empty span, is not an error.
    assert result.level(5, 6) == 0 and result.level(1.5, 1.5) > 0.55


def test_thumbs_follow_the_picture(app, footage):
    asset = import_asset(footage)
    strip = overview.thumbs(asset, overview.Event())
    # One picture a second, from key frames, up to the last key frame.
    assert 20 <= len(strip.images) <= 30 and strip.step == 1
    first = strip.at(0)
    assert first.height() == overview.THUMB_HEIGHT and first.width() == 86
    assert colour(first)[2] > 200  # Blue at the start.
    assert colour(strip.at(29))[1] > 200  # Green at the end.
    assert strip.at(-5) is first and strip.at(10_000) is strip.images[-1]


def test_a_still_is_one_picture(app, still):
    strip = overview.thumbs(import_asset(still), overview.Event())
    assert len(strip.images) == 1 and strip.step == 0
    assert colour(strip.at(12))[0] > 200


def test_the_cache_makes_each_overview_once(app, tmp_path, footage):
    view = overview.Overview()
    try:
        asset = import_asset(footage)
        assert view.get("thumbs", asset) is None
        strip = ready(view, "thumbs", asset)
        assert view.get("thumbs", asset) is strip
        # A missing file draws plain and starts nothing.
        gone = Asset(str(tmp_path / "ない.mp4"), "video", 1.0, 320, 180)
        assert view.get("thumbs", gone) is None and not view.queue
        # A file replaced in place is read again after the next edit.
        view.forget()
        assert view.get("thumbs", asset) is strip
    finally:
        view.close()


def test_close_stops_waiting_work(app, footage):
    view = overview.Overview()
    view.close()
    assert view.get("thumbs", import_asset(footage)) is None
    assert view.thread is None and not view.queue


def test_timeline_draws_pictures_and_waves(window, tmp_path, footage):  # noqa: F811
    w = window
    video = import_asset(footage)
    sound = import_asset(silence_then_tone(tmp_path / "ナレーション.wav"))

    def place(p):
        p.assets[:] = [video, sound]
        p.tracks[2].clips = [Clip(asset=0, length=900)]
        p.tracks[3].clips = [Clip(asset=1, length=60)]

    assert w.edit(place)
    settle(w)
    line = w.timeline
    ready(line.overview, "thumbs", video)
    peaks = ready(line.overview, "peaks", sound)

    def drawn(lane):
        # Tall enough for every lane even in a small window; QImage.pixel() outside an image
        # answers a made-up colour.
        height = max(line.viewport().height(), line.vertical(4) + line.row)
        image = QImage(line.viewport().width(), height, QImage.Format.Format_RGB32)
        image.fill(QColor("black"))
        q = QPainter(image)
        c = w.project.tracks[lane].clips[0]
        assert line.draw_overview(q, line.rect(lane, c), c, "#80c0ff", False)
        q.end()
        return image

    def lit(image, lane, first, last):
        top = line.vertical(lane)
        return sum(
            sum(colour(image, x, y))
            for x in range(line.horizontal(first), line.horizontal(last))
            for y in range(top, top + line.row)
        )

    # Blue pictures inside the video clip; a waveform only where the narration is loud.
    pictures = drawn(2)
    assert colour(pictures, line.horizontal(200), line.vertical(2) + line.row // 2)[2] > 150
    waves = drawn(3)
    # Well before the sound starts at frame 30, so resampling cannot ring into it.
    assert lit(waves, 3, 4, 20) == 0, list(peaks.data[:100])
    assert lit(waves, 3, 34, 58) > 0
    # The whole timeline paints with them, and the check box turns them off.
    line.viewport().grab()
    w.waves.setChecked(False)
    assert not line.show_overview
    line.viewport().grab()
