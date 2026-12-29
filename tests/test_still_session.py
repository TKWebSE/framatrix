"""Paused seeks use the real decoder and release it when the source changes."""

import subprocess
from threading import Event

import pytest
from PySide6.QtGui import QColor, QImage

from fmx import media, render
from fmx.model import Clip, Project


@pytest.fixture
def pattern(tmp_path, app):
    path = tmp_path / "test-pattern.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x96:r=25:d=3",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            str(path),
        ],
        check=True,
        timeout=15,
    )
    return path


@pytest.mark.parametrize("speed,offset", [(1, 0), (0.5, 0.04), (1.25, 0.12)])
def test_next_frame_reuses_decoder_without_changing_pixels(app, pattern, monkeypatch, speed, offset):
    p = Project(width=160, height=96, fps=30, assets=[media.probe(pattern)])
    p.tracks[2].clips = [Clip(asset=0, length=50, speed=speed, offset=offset)]
    indices = (10, 11, 12, 13, 14, 14, 15, 19, 2, 3)
    expected = [bytes(image.constBits()) for image in (render.frame(p, i) for i in indices)]
    readers = []
    source = render.Source

    def observe(*args, **kw):
        reader = source(*args, **kw)
        readers.append(reader)
        return reader

    monkeypatch.setattr(render, "Source", observe)
    session = render.StillRenderer()
    try:
        for index, pixels in zip(indices, expected, strict=True):
            image = session.frame(p, index)
            assert bytes(image.constBits()) == pixels, index
        assert len(readers) == 3
        assert all(reader.proc.poll() is not None for reader in readers[:-1])
    finally:
        session.close()
    assert all(reader.proc.poll() is not None for reader in readers)


def test_still_decoder_invalidation(app, still, monkeypatch):
    p = Project(width=320, height=180, assets=[media.probe(still)])
    p.tracks[1].clips = [Clip(asset=0, length=30)]
    session = render.StillRenderer()
    readers = []
    source = render.Source

    def observe(*args, **kw):
        reader = source(*args, **kw)
        readers.append(reader)
        return reader

    monkeypatch.setattr(render, "Source", observe)
    try:
        assert session.frame(p, 0).pixelColor(10, 10) == QColor("red")
        assert session.frame(p, 1).pixelColor(10, 10) == QColor("red")
        assert len(readers) == 1
        replacement = QImage(320, 180, QImage.Format.Format_RGB32)
        replacement.fill(QColor("blue"))
        assert replacement.save(str(still))
        assert session.frame(p, 2).pixelColor(10, 10) == QColor("blue")
        assert len(readers) == 2 and readers[0].proc.poll() is not None
        cancel = Event()
        cancel.set()
        with pytest.raises(render.Cancelled):
            session.frame(p, 3, cancel=cancel)
        assert readers[-1].proc.poll() is not None
        # The unchanged file is drawn from the kept picture, with no new decoder.
        assert session.frame(p, 3).pixelColor(10, 10) == QColor("blue")
        session.used -= session.idle_seconds
        assert session.frame(p, 4).pixelColor(10, 10) == QColor("blue")
        assert len(readers) == 2 and all(reader.proc.poll() is not None for reader in readers)
    finally:
        session.close()


def test_window_steps_with_one_live_decoder(app, pattern, monkeypatch):
    from fmx.ui import MainWindow
    from tests.test_ui import settle

    p = Project(width=160, height=96, assets=[media.probe(pattern)])
    p.tracks[2].clips = [Clip(asset=0, length=30)]
    readers = []
    source = render.Source

    def observe(*args, **kw):
        reader = source(*args, **kw)
        readers.append(reader)
        return reader

    monkeypatch.setattr(render, "Source", observe)
    window = MainWindow()
    try:
        window.replace(p)
        settle(window)
        for n in range(1, 6):
            window.seek(n)
            settle(window)
            assert window.frame == n and not window.screen.image.isNull()
        assert len(readers) == 1
        # A frame seen before is drawn from the kept picture, and the stepping decoder stops.
        window.seek(0)
        settle(window)
        assert len(readers) == 1 and readers[0].proc.poll() is not None
        window.seek(10)
        settle(window)
        assert len(readers) == 2 and not window.screen.image.isNull()
    finally:
        window.close()
        app.processEvents()
    assert all(reader.proc.poll() is not None for reader in readers)
