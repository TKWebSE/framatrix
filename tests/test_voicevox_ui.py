"""Drive the editor against a private loopback VOICEVOX test double."""

import io
import json
import random
import wave
from array import array
from contextlib import contextmanager
from copy import deepcopy
from http.server import BaseHTTPRequestHandler
from socketserver import ThreadingTCPServer
from threading import Event, Thread
from urllib.parse import parse_qs, urlsplit

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
)

from fmx import voicevox
from fmx.ui import MainWindow
from tests.media import channels, probe, rms
from tests.test_ui import choose, click, settle, wait_until


def signal_wav():
    # One second of low-level nonmusical noise at the engine's mono sample rate.
    data = io.BytesIO()
    rng = random.Random(13)
    with wave.open(data, "wb") as out:
        out.setparams((1, 2, 24000, 0, "NONE", ""))
        out.writeframes(array("h", (rng.randint(-3500, 3500) for _ in range(24000))).tobytes())
    return data.getvalue()


@pytest.fixture
def engine(monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            url = urlsplit(self.path)
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            server.calls.append((self.command, url.path, parse_qs(url.query), body))
            mime = "application/json"
            if self.command == "GET" and url.path == "/speakers":
                data = json.dumps(
                    [
                        {
                            "name": "テスト話者",
                            "speaker_uuid": "51a95de5-0334-4c4a-97b8-b7515abb723c",
                            "styles": [
                                {"name": "標準", "id": 13, "type": "talk"},
                                {"name": "小声", "id": 42, "type": "talk"},
                            ],
                        }
                    ]
                ).encode()
            elif self.command == "POST" and url.path == "/audio_query":
                data = json.dumps(
                    {
                        "accent_phrases": [
                            {
                                "moras": [
                                    {
                                        "text": "テ",
                                        "consonant": "t",
                                        "consonant_length": 0.06,
                                        "vowel": "e",
                                        "vowel_length": 0.1,
                                        "pitch": 5.2,
                                    }
                                ],
                                "accent": 1,
                                "pause_mora": None,
                                "is_interrogative": False,
                            }
                        ],
                        "kana": "テ'",
                        "speedScale": 1.0,
                        "pitchScale": 0.0,
                        "intonationScale": 1.0,
                        "volumeScale": 1.0,
                        "prePhonemeLength": 0.1,
                        "postPhonemeLength": 0.1,
                        "outputSamplingRate": 24000,
                        "outputStereo": False,
                    }
                ).encode()
            elif self.command == "POST" and url.path == "/synthesis":
                server.entered.set()
                if not server.release.wait(15):
                    return self.send_error(500)
                data, mime = server.wav, "audio/wav"
            else:
                return self.send_error(404)
            try:
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass  # A cancelled client may close first.

        do_POST = do_GET

    with ThreadingTCPServer(("127.0.0.1", 0), Handler) as server:
        server.calls = []
        server.wav = signal_wav()
        server.entered, server.release = Event(), Event()
        server.release.set()
        monkeypatch.setattr(voicevox, "PORT", server.server_address[1])
        thread = Thread(target=server.serve_forever, args=(0.05,))
        thread.start()
        try:
            yield server
        finally:
            server.release.set()
            server.shutdown()
            thread.join()


@pytest.fixture
def editor(app, engine, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *_: QMessageBox.StandardButton.Ok)
    with editing_window() as window:
        try:
            yield window
        finally:
            engine.release.set()


@contextmanager
def editing_window():
    window = MainWindow()
    window.resize(1440, 960)
    window.show()
    settle(window)
    try:
        yield window
    finally:
        settle(window)
        if window.voice_dialog is not None:
            wait_until(lambda: window.voice_dialog is None or window.voice_dialog.job is None, timeout=15)
            if window.voice_dialog is not None:
                click(window.voice_dialog, "cancelVoice", wait=False)
        if window.isVisible():
            window.close()
        QApplication.processEvents()


SCRIPT = "テスト & 確認？ #1"


def prepare(editor, engine):
    click(editor, "voicevox")
    dlg = editor.voice_dialog
    assert dlg.isVisible()
    assert not dlg.script.acceptDrops() and not dlg.script.viewport().acceptDrops()
    dlg.findChild(QPlainTextEdit, "script").setPlainText(SCRIPT)
    assert not engine.calls
    click(dlg, "loadSpeakers", wait=False)
    styles = dlg.findChild(QComboBox, "voiceStyle")
    wait_until(lambda: styles.count() == 2, timeout=10)
    assert engine.calls == [("GET", "/speakers", {}, b"")]
    QTest.keyClick(styles, Qt.Key.Key_End)
    assert "小声" in styles.currentText()
    assert dlg.findChild(QLineEdit, "credit").text() == "VOICEVOX:テスト話者"
    return dlg


def test_create_voice_undo_reopen_and_mix(editor, engine, monkeypatch, tmp_path):
    w = editor
    QTest.keyClick(w.findChild(QComboBox, "resolution"), Qt.Key.Key_End)
    click(w, "addText")
    w.position.setValue(12)
    settle(w)
    before = deepcopy(w.project)
    dlg = prepare(w, engine)
    path = tmp_path / "読み上げ 01.wav"
    choose(monkeypatch, "getSaveFileName", path)
    click(dlg, "generateVoice", wait=False)
    wait_until(lambda: w.current is not None and w.current.asset is not None, timeout=20)
    settle(w)
    assert QApplication.activeModalWidget() is None and w.isEnabled()
    assert [(method, route) for method, route, _, _ in engine.calls] == [
        ("GET", "/speakers"),
        ("POST", "/audio_query"),
        ("POST", "/synthesis"),
    ]
    query, synthesis = engine.calls[1:]
    assert query[2]["text"] == [SCRIPT]
    assert query[2]["speaker"] == synthesis[2]["speaker"] == ["42"]
    assert json.loads(synthesis[3])["accent_phrases"][0]["moras"][0]["text"] == "テ"
    assert path.read_bytes() == engine.wav
    assert w.project.tracks[w.lane].kind == "narration"
    assert (w.current.start, w.current.length) == (12, 30)
    asset = w.project.assets[w.current.asset]
    assert asset.kind == "audio" and asset.audio
    assert asset.path == str(path) and asset.duration == 1
    assert asset.credit.notice == "VOICEVOX:テスト話者"
    assert asset.credit.terms == "https://voicevox.hiroshiba.jp/term/"
    assert not asset.credit.confirmed
    after = deepcopy(w.project)
    click(w, "undo")
    assert w.project == before and path.read_bytes() == engine.wav
    click(w, "redo")
    assert w.project == after

    project_path = tmp_path / "ナレーション.fmx"
    choose(monkeypatch, "getSaveFileName", project_path)
    click(w, "saveAs")
    w.close()
    with editing_window() as reopened:
        choose(monkeypatch, "getOpenFileName", project_path)
        click(reopened, "openProject")
        assert reopened.project == after
        out = tmp_path / "音声合成.mp4"
        choose(monkeypatch, "getSaveFileName", out)
        click(reopened, "exportVideo")
        assert out.is_file(), reopened.status.text()
        assert reopened.export_notes[0].count("VOICEVOX:テスト話者") == 1
        assert SCRIPT not in reopened.export_notes[0]
    video, audio = probe(out)
    assert int(video["nb_frames"]) == after.duration
    assert float(audio["duration"]) == pytest.approx(after.duration / after.fps, abs=1 / after.fps)
    left, right = channels(out)
    for samples in (left, right):
        onset = next(i for i, v in enumerate(samples) if abs(v) > 300)
        assert onset / 48000 == pytest.approx(12 / after.fps, abs=1 / after.fps)
        assert rms(samples, 0.7) > 300
        assert rms(samples, 1.6) < 30
    assert len(engine.calls) == 3  # Neither reopening nor exporting re-synthesizes audio.


def test_cancel_synthesis_keeps_timeline_and_files(editor, engine, monkeypatch, tmp_path):
    before = deepcopy(editor.project)
    dlg = prepare(editor, engine)
    target = tmp_path / "中止.wav"
    choose(monkeypatch, "getSaveFileName", target)
    engine.release.clear()
    try:
        click(dlg, "generateVoice", wait=False)
        wait_until(engine.entered.is_set, timeout=10)
        click(dlg, "cancelVoice", wait=False)
    finally:
        engine.release.set()
    wait_until(
        lambda: (
            QApplication.activeModalWidget() is None
            or dlg.findChild(QPushButton, "generateVoice").isEnabled()
        ),
        timeout=10,
    )
    assert editor.project == before
    assert not list(tmp_path.iterdir())


def test_reject_invalid_engine_audio(editor, engine, monkeypatch, tmp_path):
    before = deepcopy(editor.project)
    dlg = prepare(editor, engine)
    engine.wav = b"not a WAV"
    target = tmp_path / "無効.wav"
    choose(monkeypatch, "getSaveFileName", target)
    click(dlg, "generateVoice", wait=False)
    wait_until(engine.entered.is_set, timeout=10)
    wait_until(lambda: dlg.findChild(QPushButton, "generateVoice").isEnabled(), timeout=10)
    assert "不正" in dlg.findChild(QLabel, "voiceStatus").text()
    assert editor.project == before
    assert not list(tmp_path.iterdir())


def test_invalid_script_and_existing_file_do_not_send_text(editor, engine, monkeypatch, tmp_path):
    dlg = prepare(editor, engine)
    script = dlg.findChild(QPlainTextEdit, "script")
    generate = dlg.findChild(QPushButton, "generateVoice")
    for invalid in ("", "  \n", "台" * (voicevox.MAX_TEXT + 1)):
        script.setPlainText(invalid)
        assert not generate.isEnabled()
    script.setPlainText("台" * voicevox.MAX_TEXT)
    assert generate.isEnabled()
    existing = tmp_path / "既存.wav"
    existing.write_bytes(b"preserve")
    choose(monkeypatch, "getSaveFileName", existing)
    click(dlg, "generateVoice", wait=False)
    wait_until(generate.isEnabled, timeout=10)
    assert "同名" in dlg.findChild(QLabel, "voiceStatus").text()
    assert existing.read_bytes() == b"preserve"
    assert not editor.project.assets and not editor.project.duration
    assert engine.calls == [("GET", "/speakers", {}, b"")]
