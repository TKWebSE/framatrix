"""Automatic subtitles: the sound goes to whisper.cpp on this PC and comes back as a draft."""

import os
import sys
import wave
from array import array
from pathlib import Path
from threading import Event

import pytest
from PySide6.QtWidgets import QApplication

from fmx import transcribe
from fmx.media import probe as import_asset
from fmx.model import Clip, Project
from fmx.srt_dialog import AUTO, SrtDialog

from .test_ui import click, dialogs, settle, wait_until, window  # noqa: F401

STANDIN = Path(__file__).with_name("whisper_standin.py")


def silence_then_tone(path):
    """One second of silence, then one second of a loud square wave, mono 48 kHz."""
    samples = array("h", [0] * 48_000)
    samples.extend(12000 if (i // 50) % 2 else -12000 for i in range(48_000))
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, 48_000, 0, "NONE", "not compressed"))
        out.writeframes(samples.tobytes())
    return path


@pytest.fixture
def model(tmp_path):
    path = tmp_path / "モデル" / "ggml-small.bin"
    path.parent.mkdir()
    path.write_bytes(b"lmgg" + bytes(1024**2))
    return path


@pytest.fixture
def standin(monkeypatch):
    monkeypatch.setattr(transcribe, "command", lambda: [sys.executable, "-I", str(STANDIN)])


@pytest.fixture
def narrated(tmp_path):
    """Narration from frame 60: one second of silence, then one second of sound."""
    p = Project(width=320, height=180)
    p.assets = [import_asset(silence_then_tone(tmp_path / "ナレーション.wav"))]
    p.tracks[3].clips = [Clip(asset=0, start=60, length=60)]
    return p


def test_model_file_is_checked(tmp_path, model):
    assert transcribe.check_model(model) == model
    for name, data, message in (
        ("ggml-small.txt", b"lmgg" + bytes(1024**2), "ggml-○○.bin"),
        ("ggml-tiny.bin", b"lmgg", "大きさ"),
        ("ggml-fake.bin", b"PK\x03\x04" + bytes(1024**2), "ggml 形式のモデルではありません"),
    ):
        path = tmp_path / name
        path.write_bytes(data)
        with pytest.raises(ValueError, match=message):
            transcribe.check_model(path)


def test_model_beside_whisper_is_found(tmp_path, monkeypatch):
    folder = tmp_path / "whisper"
    (folder / "models").mkdir(parents=True)
    tool = folder / ("whisper-cli.exe" if os.name == "nt" else "whisper-cli")
    tool.write_text("tool", encoding="ascii")
    tool.chmod(0o700)
    monkeypatch.setenv("PATH", str(folder))
    assert transcribe.default_model() is None
    for name in ("ggml-base.bin", "models/ggml-medium.bin", "ggml-large-v3-turbo.bin"):
        (folder / name).write_bytes(b"lmgg" + bytes(1024**2))
    (folder / "ggml-large-v3.bin").write_bytes(b"broken")
    assert transcribe.default_model() == str(folder / "ggml-large-v3-turbo.bin")


def test_cues_without_words_are_dropped():
    data = (
        "1\n00:00:00,000 --> 00:00:01,000\n [音楽]\n\n"
        "2\n00:00:01,000 --> 00:00:02,000\n ♪～\n\n"
        "3\n00:00:02,000 --> 00:00:03,000\n (笑)\n 本当に？\n\n"
        "4\n00:00:03,000 --> 00:00:04,000\n [BLANK_AUDIO]\n"
    ).encode()
    # A line of marks alone goes; words stay.
    assert transcribe.clean(data).decode() == "00:00:02,000 --> 00:00:03,000\n本当に？"


def test_speech_lands_where_it_is_heard(app, standin, model, narrated):
    seen = []
    clips = transcribe.transcribe(narrated, 3, 0, model, "ja", Event(), seen.append)
    assert [c.text for c in clips] == ["こんにちは", "字幕を自動で作ります。"]
    # The sound starts one second into the clip that starts at frame 60.
    assert clips[0].start == 90 and clips[0].length == 15
    assert clips[1].start == 105 and clips[1].end == 120
    assert seen[0] == 2 and seen[-1] == 100 and 10 <= seen[3] <= 98


def test_whole_track_and_speed(app, standin, model, narrated):
    narrated.tracks[3].clips[0].speed = 2.0
    narrated.tracks[3].clips[0].length = 30
    clips = transcribe.transcribe(narrated, 3, -1, model, "auto")
    assert clips[0].start == 75  # Twice as fast: the sound starts half a second in.


def test_nothing_to_hear(app, standin, model, narrated):
    with pytest.raises(ValueError, match="聞こえる音声"):
        transcribe.transcribe(narrated, 2, -1, model)
    narrated.tracks[3].clips[0].muted = True
    with pytest.raises(ValueError, match="聞こえる音声"):
        transcribe.transcribe(narrated, 3, 0, model)


def test_cancel_stops_whisper(app, standin, model, narrated):
    stop = Event()

    def report(value):
        if value >= 10:
            stop.set()

    with pytest.raises(transcribe.Cancelled):
        transcribe.transcribe(narrated, 3, 0, model, "ja", stop, report)


def test_missing_whisper_explains_path(app, model, narrated, tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path), os.environ["PATH"]]))
    monkeypatch.setattr(transcribe.media, "executable", _only_ffmpeg(transcribe.media.executable))
    with pytest.raises(RuntimeError, match="whisper-cli"):
        transcribe.transcribe(narrated, 3, 0, model)


def _only_ffmpeg(real):
    def find(name):
        if name == "whisper-cli":
            raise RuntimeError("whisper-cli が見つかりません")
        return real(name)

    return find


def test_editor_drafts_and_adds_a_track(window, standin, model, narrated):  # noqa: F811
    w = window
    assert w.edit(lambda p: p.__dict__.update(narrated.__dict__), (3, 0))
    settle(w)
    w.whisper_model = str(model)
    click(w, "srt", wait=False)
    dialog = QApplication.activeModalWidget()
    assert isinstance(dialog, SrtDialog)
    dialog.mode.setCurrentIndex(AUTO)
    assert dialog.source.currentData() == (3, 0) and dialog.model == str(model)
    click(dialog, "srtTranscribe", wait=False)
    wait_until(lambda: dialog.job is None)
    assert "こんにちは" in dialog.view.toPlainText()
    assert w.project.tracks[0].name != "自動字幕"
    click(dialog, "srtCommit", wait=False)
    settle(w)
    track = w.project.tracks[0]
    assert track.name == "自動字幕" and [c.start for c in track.clips] == [90, 105]
    click(w, "undo")
    assert w.project.tracks[0].name != "自動字幕"


def test_closing_the_dialog_cancels(window, standin, model, narrated):  # noqa: F811
    w = window
    assert w.edit(lambda p: p.__dict__.update(narrated.__dict__), (3, 0))
    settle(w)
    w.whisper_model = str(model)
    click(w, "srt", wait=False)
    dialog = QApplication.activeModalWidget()
    dialog.mode.setCurrentIndex(AUTO)
    dialog.language.addItem("遅い", "slow")
    dialog.language.setCurrentIndex(dialog.language.count() - 1)
    transcribe.LANGUAGES["slow"] = "遅い"
    try:
        click(dialog, "srtTranscribe", wait=False)
        wait_until(lambda: dialog.job is not None)
        click(dialog, "srtClose", wait=False)
        wait_until(lambda: w.srt_dialog is None, timeout=20)
    finally:
        del transcribe.LANGUAGES["slow"]
    assert w.project.tracks[0].name != "自動字幕"
