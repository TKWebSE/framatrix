import os
import random
import subprocess
import wave
from array import array

import pytest
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="session")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


@pytest.fixture
def still(tmp_path):
    path = tmp_path / "赤い 画像.png"
    image = QImage(320, 180, QImage.Format.Format_RGB32)
    image.fill(QColor("red"))
    assert image.save(str(path))
    return path


@pytest.fixture
def footage(tmp_path):
    # The colour switch catches a decoder accidentally stuck on frame 0.
    path = tmp_path / "青から緑へ 30s.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "color=blue:s=320x180:r=30:d=15",
            "-f",
            "lavfi",
            "-i",
            "color=lime:s=320x180:r=30:d=15",
            "-filter_complex",
            "[0:v][1:v]concat=n=2:v=1:a=0",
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


@pytest.fixture
def noise(tmp_path):
    # Short nonmusical stereo test bursts, one channel per file.
    paths = []
    for channel in range(2):
        path = tmp_path / f"ノイズ {channel}.wav"
        rng = random.Random(channel)
        samples = array("h")
        for _ in range(48_000 * 2):
            value = rng.randint(-8000, 8000)
            samples.extend((0, value) if channel else (value, 0))
        with wave.open(str(path), "wb") as wav:
            wav.setparams((2, 2, 48_000, 0, "NONE", "not compressed"))
            wav.writeframes(samples.tobytes())
        paths.append(path)
    return paths


@pytest.fixture(autouse=True)
def isolate_voice_startup(monkeypatch):
    # Never consult a developer's engine registration in an editor test.
    monkeypatch.setattr("fmx.voice_start.read_setting", lambda: None)
