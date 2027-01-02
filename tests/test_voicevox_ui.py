"""Drive the editor against a private loopback VOICEVOX test double."""

import base64
import io
import json
import random
import struct
import wave
import zlib
from array import array
from contextlib import contextmanager
from copy import deepcopy
from http.server import BaseHTTPRequestHandler
from socketserver import ThreadingTCPServer
from threading import Event, Thread
from urllib.parse import parse_qs, urlsplit

import pytest
from PySide6.QtCore import QObject, Qt, Signal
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


MANIFEST = {
    "name": "VOICEVOX ENGINE",
    "brand_name": "VOICEVOX",
    "uuid": "074fc39e-678b-4c13-8916-ffca8d505d1d",
    "default_sampling_rate": 24000,
}
TEST_UUID = "51a95de5-0334-4c4a-97b8-b7515abb723c"


def dummy_png(color, width=32, height=32):
    """Self-created colored PNG, no real character artwork."""

    def chunk(kind, value):
        return struct.pack(">I", len(value)) + kind + value + struct.pack(">I", zlib.crc32(kind + value))

    raw = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    raw += chunk(b"IDAT", zlib.compress((b"\0" + bytes(color) * width) * height))
    return base64.b64encode(raw + chunk(b"IEND", b"")).decode("ascii")


def art_fixture():
    return {
        "portrait": dummy_png((20, 100, 200), 32, 48),
        "style_infos": [
            {"id": 13, "icon": dummy_png((200, 30, 30))},
            {"id": 42, "icon": dummy_png((30, 200, 30)), "portrait": dummy_png((200, 100, 20), 32, 48)},
        ],
    }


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
            if self.command == "GET" and url.path == "/engine_manifest":
                data = json.dumps(server.manifest).encode()
            elif self.command == "GET" and url.path == "/speakers":
                data = json.dumps(server.speakers).encode()
            elif self.command == "GET" and url.path == "/speaker_info":
                uuid = parse_qs(url.query).get("speaker_uuid", [""])[0]
                art = server.extra_art.get(uuid, server.art)
                if art is None:
                    return self.send_error(404)
                data = json.dumps(art).encode()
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
        server.manifest = MANIFEST.copy()
        server.wav = signal_wav()
        server.art = art_fixture()
        server.speakers = [
            {
                "name": "テスト話者",
                "speaker_uuid": TEST_UUID,
                "styles": [
                    {"name": "標準", "id": 13, "type": "talk"},
                    {"name": "小声", "id": 42, "type": "talk"},
                ],
            }
        ]
        server.extra_art = {}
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
        window.ask_unsaved = lambda: "discard"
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
    guide = dlg.findChild(QLabel, "confirmGuide")
    assert not guide.isVisible() and "規約を確認したら" in guide.text() and "クレジット" in guide.text()
    styles = dlg.findChild(QComboBox, "voiceStyle")
    wait_until(lambda: styles.count() == 2 and dlg.job is None, timeout=10)
    assert engine.calls == [
        ("GET", "/engine_manifest", {}, b""),
        ("GET", "/speakers", {}, b""),
        ("GET", "/speaker_info", {"speaker_uuid": [TEST_UUID], "resource_format": ["url"]}, b""),
    ]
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
        ("GET", "/engine_manifest"),
        ("GET", "/speakers"),
        ("GET", "/speaker_info"),
        ("GET", "/engine_manifest"),
        ("POST", "/audio_query"),
        ("POST", "/synthesis"),
    ]
    query, synthesis = engine.calls[4:]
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
    assert len(engine.calls) == 6  # Neither reopening nor exporting re-synthesizes audio.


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
    assert engine.calls == [
        ("GET", "/engine_manifest", {}, b""),
        ("GET", "/speakers", {}, b""),
        ("GET", "/speaker_info", {"speaker_uuid": [TEST_UUID], "resource_format": ["url"]}, b""),
        ("GET", "/engine_manifest", {}, b""),
    ]


def test_artwork_matches_style_and_missing_is_nonfatal(editor, engine):
    dlg = prepare(editor, engine)
    styles = dlg.styles
    assert styles.itemIcon(0).pixmap(40).toImage().pixelColor(20, 20).red() == 200
    assert styles.itemIcon(1).pixmap(40).toImage().pixelColor(20, 20).green() == 200
    assert dlg.speaker_name.text() == "テスト話者"
    assert dlg.speaker_style.text() == "小声"
    pix = dlg.portrait.icon().pixmap(96).toImage()
    assert pix.pixelColor(pix.width() // 2, pix.height() // 2).red() == 200
    QTest.keyClick(styles, Qt.Key.Key_Home)
    assert dlg.speaker_style.text() == "標準"
    pix = dlg.portrait.icon().pixmap(96).toImage()
    assert pix.pixelColor(pix.width() // 2, pix.height() // 2).blue() == 200
    assert dlg.credit.text() == "VOICEVOX:テスト話者"

    engine.art = None
    click(dlg, "loadSpeakers", wait=False)
    wait_until(lambda: styles.count() == 2 and dlg.job is None, timeout=10)
    assert styles.currentData() == ("テスト話者", 13)
    assert not styles.itemIcon(0).isNull() and not dlg.portrait.icon().pixmap(96).isNull()
    assert dlg.generate.isEnabled()
    assert dlg.speaker_name.text() == "テスト話者"
    assert not editor.project.assets


def test_untrusted_images_not_read_or_requested(editor, engine):
    engine.art = {
        "portrait": "https://example.invalid/p.png",
        "style_infos": [{"id": 13, "icon": "file:///etc/passwd"}, {"id": 42, "icon": "not base64!"}],
    }
    dlg = prepare(editor, engine)
    assert all(choice.icon is None and choice.portrait is None for choice in dlg.choices)
    assert dlg.generate.isEnabled()


def test_all_choices_preloaded_without_extra_selection_requests(editor, engine):
    from uuid import UUID

    for n in (1, 2):
        uuid = str(UUID(int=n))
        engine.speakers.append(
            {"name": f"test {n}", "speaker_uuid": uuid, "styles": [{"name": "normal", "id": 100 + n}]}
        )
        engine.extra_art[uuid] = {
            "portrait": dummy_png((10, 60, 220)),
            "style_infos": [{"id": 100 + n, "icon": dummy_png((10, 60, 220))}],
        }
    click(editor, "voicevox")
    dlg = editor.voice_dialog
    dlg.script.setPlainText(SCRIPT)
    wait_until(lambda: dlg.job is None and dlg.styles.count() == 4)
    assert len(engine.calls) == 5
    assert dlg.choices[-1].uuid == str(UUID(int=2))
    assert dlg.choices[-1].icon is not None and dlg.choices[-1].portrait is not None
    assert {call[2]["speaker_uuid"][0] for call in engine.calls if call[1] == "/speaker_info"} == {
        TEST_UUID,
        str(UUID(int=1)),
        str(UUID(int=2)),
    }
    dlg.styles.setCurrentIndex(3)
    assert dlg.job is None and len(engine.calls) == 5
    assert dlg.generate.isEnabled()
    dlg.styles.setCurrentIndex(0)
    dlg.styles.setCurrentIndex(3)
    assert len(engine.calls) == 5  # in-dialog cache


def test_transient_image_error_retries_on_selection(editor, engine):
    engine.art = None
    click(editor, "voicevox")
    dialog = editor.voice_dialog
    dialog.script.setPlainText(SCRIPT)
    wait_until(lambda: dialog.job is None and dialog.styles.count() == 2)
    assert len(engine.calls) == 4
    assert "画像の取得に失敗" in dialog.status.text() and dialog.generate.isEnabled()
    engine.art = art_fixture()
    dialog.styles.setCurrentIndex(1)
    wait_until(lambda: dialog.job is None)
    assert dialog.choices[1].portrait is not None and dialog.generate.isEnabled()
    assert dialog.credit.text() == "VOICEVOX:テスト話者"
    assert all(call[0] == "GET" for call in engine.calls)


def test_auto_load_priority_retry_and_previous(editor, engine):
    original = engine.speakers[0]
    engine.speakers = []
    click(editor, "voicevox")
    d = editor.voice_dialog
    d.script.setPlainText(SCRIPT)
    wait_until(lambda: d.job is None)
    assert (
        not d.styles.isEnabled() and not d.generate.isEnabled() and "未取得" in d.styles.placeholderText()
    )
    engine.speakers = [
        original,
        {"name": "春日部つむぎ", "styles": [{"id": 55, "name": "標準"}]},
        {"name": "ずんだもん", "styles": [{"id": 56, "name": "小声"}, {"id": 57, "name": "ノーマル"}]},
    ]
    click(d, "loadSpeakers", wait=False)
    wait_until(lambda: d.job is None)
    assert d.styles.currentData() == ("ずんだもん", 57)
    assert d.credit.text() == "VOICEVOX:ずんだもん" and d.script.toPlainText() == SCRIPT
    d.styles.setCurrentIndex(1)
    d.reject()
    click(editor, "voicevox")
    d = editor.voice_dialog
    wait_until(lambda: d.job is None)
    assert d.styles.currentData() == ("テスト話者", 42) and not d.script.toPlainText()
    engine.speakers = engine.speakers[1:2]
    click(d, "loadSpeakers", wait=False)
    wait_until(lambda: d.job is None)
    assert d.styles.currentData() == ("春日部つむぎ", 55)
    assert all(call[0] == "GET" for call in engine.calls)


def test_picture_opens_shared_picker_with_mouse_and_space(editor, engine):
    d = prepare(editor, engine)
    QTest.mouseClick(d.portrait, Qt.MouseButton.LeftButton)
    wait_until(d.styles.view().isVisible)
    QTest.keyClick(d.styles.view(), Qt.Key.Key_Home)
    QTest.keyClick(d.styles.view(), Qt.Key.Key_Return)
    wait_until(lambda: not d.styles.view().isVisible())
    assert d.styles.currentData() == ("テスト話者", 13)
    assert "標準" in d.portrait.accessibleName()
    assert d.credit.text() == "VOICEVOX:テスト話者"
    d.portrait.setFocus()
    QTest.keyClick(d.portrait, Qt.Key.Key_Space)
    wait_until(d.styles.view().isVisible)
    QTest.keyClick(d.styles.view(), Qt.Key.Key_Escape)
    assert d.generate.isEnabled()


def test_script_takes_spare_space_and_terms_are_optional(editor, engine):
    d = prepare(editor, engine)
    d.resize(520, 470)
    QTest.qWait(50)
    assert d.width() <= 520 and d.height() <= 470
    assert d.script.height() >= 130 and d.script.y() > d.styles.y() + d.styles.height()
    assert d.generate.isVisible() and d.cancel.isVisible() and not d.credit.isVisible()
    size = d.script.size()
    d.resize(790, 700)
    QTest.qWait(50)
    assert d.script.height() > size.height() + 140 and d.script.width() > size.width()
    d.script.setPlainText("あ" * 301)
    assert "301" in d.count.text() and not d.generate.isEnabled()
    d.script.setPlainText(SCRIPT)
    d.script.setFocus()
    QTest.keyClick(d.script, Qt.Key.Key_Tab)
    assert d.play_voice.hasFocus()
    QTest.keyClick(d.play_voice, Qt.Key.Key_Tab)
    assert d.rules.hasFocus()
    click(d, "voiceTerms", wait=False)
    assert d.credit.isVisible() and d.credit.text() == "VOICEVOX:テスト話者"
    d.terms.reject()
    assert d.script.toPlainText() == SCRIPT and d.generate.isEnabled()
    assert all(call[0] == "GET" for call in engine.calls)


def test_voice_button_uses_only_approved_current_pixels(editor, engine):
    b = editor.voice_button
    default = b.icon().cacheKey()
    assert not b.icon().isNull() and "ナレーション" in b.accessibleName()
    assert not engine.calls
    d = prepare(editor, engine)
    assert b.icon().cacheKey() == default and not d.use_icon.isChecked()
    click(d, "voiceTerms", wait=False)
    d.use_icon.click()
    assert b.icon().cacheKey() != default
    d.terms.reject()
    d.styles.setCurrentIndex(0)
    assert b.icon().cacheKey() == default and not d.use_icon.isChecked()
    d.styles.setCurrentIndex(1)
    assert b.icon().cacheKey() != default
    engine.art["style_infos"][1]["icon"] = dummy_png((40, 100, 100))
    click(d, "loadSpeakers", wait=False)
    wait_until(lambda: d.job is None)
    assert b.icon().cacheKey() == default and not d.use_icon.isChecked()
    assert d.credit.text() == "VOICEVOX:テスト話者"
    assert not editor.project.assets


def test_substitute_keeps_validation_warning_local_to_the_affected_style(editor, engine):
    engine.art["style_infos"][0]["icon"] = "not a valid image"
    click(editor, "voicevox")
    d = editor.voice_dialog
    wait_until(lambda: d.job is None)
    d.script.setPlainText(SCRIPT)
    assert d.choices[0].icon and d.choices[0].portrait  # Both use the valid shared portrait.
    assert "ハッシュ" in d.status.text() and d.generate.isEnabled()
    assert d.choices[0].prefetched  # No automatic retry on a validation failure.
    d.styles.setCurrentIndex(1)
    assert not d.choices[1].issue and "ハッシュ" not in d.status.text()
    assert d.generate.isEnabled() and all(call[0] == "GET" for call in engine.calls)


def test_all_speaker_styles_have_images_when_dialog_opens(editor, engine):
    for i, speaker_uuid in enumerate(
        ("51a95de5-0334-4c4a-97b8-b7515abb723d", "51a95de5-0334-4c4a-97b8-b7515abb723e")
    ):
        keys = [100 + i * 2, 101 + i * 2]
        engine.speakers.append(
            {
                "name": f"Speaker {i + 2}",
                "speaker_uuid": speaker_uuid,
                "styles": [
                    {"name": "Normal", "id": keys[0], "type": "talk"},
                    {"name": "Happy", "id": keys[1], "type": "talk"},
                ],
            }
        )
        engine.extra_art[speaker_uuid] = {
            "portrait": dummy_png((50, 60, 70)),
            "style_infos": [
                {"id": keys[0], "icon": dummy_png((100, 20, 30))},
                {"id": keys[1], "icon": dummy_png((10, 200, 30))},
            ],
        }
    click(editor, "voicevox")
    d = editor.voice_dialog
    wait_until(lambda: d.job is None and d.styles.count() == 6, timeout=10)
    assert all(c.icon and c.portrait and c.prefetched for c in d.choices)
    calls_before = list(engine.calls)
    d.styles.setCurrentIndex(5)
    assert d.choices[5].key == 103
    assert d.choices[5].icon.pixelColor(0, 0).getRgb()[:3] == (10, 200, 30)
    assert d.job is None and engine.calls == calls_before


@pytest.fixture
def audition(monkeypatch):
    class FakeAudio(QObject):
        finished = Signal(str)

        def __init__(self, parent):
            super().__init__(parent)
            self.wav = None
            self.stopped = False
            instances.append(self)

        def play(self, wav):
            self.wav = wav

        def stop(self):
            self.stopped = True
            self.wav = None

    instances = []
    monkeypatch.setattr("fmx.voice_dialog.AudioPreview", FakeAudio)
    return instances


def test_audition_reuses_local_verified_synthesis_without_saving(editor, engine, audition):
    d = prepare(editor, engine)
    before = deepcopy(editor.project)
    assert d.play_voice.isEnabled() and not d.stop_voice.isEnabled()
    assert all(call[0] == "GET" for call in engine.calls)
    click(d, "playVoice", wait=False)
    wait_until(lambda: d.preview is not None and d.job is None)
    assert len(audition) == 1 and audition[0].wav == engine.wav
    assert not d.play_voice.isEnabled() and d.stop_voice.isEnabled() and not d.generate.isEnabled()
    assert editor.project == before
    assert [(call[0], call[1]) for call in engine.calls[-3:]] == [
        ("GET", "/engine_manifest"),
        ("POST", "/audio_query"),
        ("POST", "/synthesis"),
    ]
    assert engine.calls[-2][2]["text"] == [SCRIPT]
    assert engine.calls[-2][2]["speaker"] == engine.calls[-1][2]["speaker"] == ["42"]
    d.play_preview()  # Reject reentrant/programmatic double-click.
    assert len(audition) == 1
    click(d, "stopVoice", wait=False)
    assert audition[0].stopped and audition[0].wav is None
    assert d.preview is None and d.play_voice.isEnabled() and d.generate.isEnabled()
    click(d, "playVoice", wait=False)
    wait_until(lambda: d.preview is not None and len(audition) == 2)
    audition[0].finished.emit("old signal")
    assert d.preview is audition[1] and not audition[1].stopped
    audition[1].finished.emit("試聴が完了しました。")
    assert d.preview is None and audition[1].stopped and d.play_voice.isEnabled()
    assert editor.project == before
    assert d.script.toPlainText() == SCRIPT


@pytest.mark.parametrize("action", ["stop", "edit", "close", "exit"])
def test_audition_cancel_before_wav_discards_late_response(editor, engine, audition, action):
    d = prepare(editor, engine)
    before = deepcopy(editor.project)
    engine.release.clear()
    click(d, "playVoice", wait=False)
    wait_until(engine.entered.is_set)
    assert d.stop_voice.isEnabled() and not d.generate.isEnabled()
    assert not d.play_voice.isEnabled()
    if action == "stop":
        click(d, "stopVoice", wait=False)
    elif action == "edit":
        d.script.setPlainText(SCRIPT + " changed")
    elif action == "close":
        d.reject()
    else:
        editor.close()
    engine.release.set()
    if action in ("close", "exit"):
        wait_until(lambda: editor.voice_dialog is None)
    else:
        wait_until(lambda: d.job is None)
        assert d.preview is None and not d.stop_voice.isEnabled()
        assert d.play_voice.isEnabled() and d.generate.isEnabled()
    assert not audition and editor.project == before


@pytest.mark.parametrize("action", ["edit", "style", "close"])
def test_audition_while_playing_stops_on_input_change_or_close(editor, engine, audition, action):
    d = prepare(editor, engine)
    click(d, "playVoice", wait=False)
    wait_until(lambda: d.preview is not None)
    if action == "edit":
        d.script.setPlainText("new text")
    elif action == "style":
        d.styles.setCurrentIndex(0)
    else:
        d.reject()
    assert audition[0].stopped and audition[0].wav is None
    if action != "close":
        assert d.preview is None and d.play_voice.isEnabled() and d.generate.isEnabled()
    else:
        assert editor.voice_dialog is None


def test_audition_bad_manifest_and_wav_errors_keep_dialog_usable(editor, engine, audition):
    d = prepare(editor, engine)
    engine.manifest["uuid"] = "changed"
    click(d, "playVoice", wait=False)
    wait_until(lambda: d.job is None)
    assert not audition and all(call[0] == "GET" for call in engine.calls)
    assert d.play_voice.isEnabled()
    engine.manifest = MANIFEST.copy()
    engine.wav = b"bad data"
    click(d, "playVoice", wait=False)
    wait_until(lambda: d.job is None)
    assert not audition and d.preview is None and d.play_voice.isEnabled()
    engine.wav = signal_wav()
    click(d, "playVoice", wait=False)
    wait_until(lambda: d.preview is not None)
    audition[0].finished.emit("audio device unavailable")
    assert d.status.text() == "audio device unavailable"
    assert audition[0].stopped and d.preview is None and d.play_voice.isEnabled()


def test_audition_completed_worker_before_stop_does_not_play(editor, engine, audition):
    d = prepare(editor, engine)
    click(d, "playVoice", wait=False)
    assert d.job.wait(5000)
    assert d.job.result == engine.wav  # Worker done, GUI slot for finished not yet consumed.
    d.stop_preview()
    wait_until(lambda: d.job is None)
    assert not audition and d.preview is None and d.play_voice.isEnabled()
