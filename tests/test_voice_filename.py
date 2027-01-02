from datetime import datetime

from fmx.voice_filename import suggest
from tests.test_ui import click, wait_until
from tests.test_voicevox_ui import prepare

pytest_plugins = ["tests.test_voicevox_ui"]


def test_name(tmp_path):
    args = (tmp_path, "テスト/話者", "今日は\n青空です。\u202e*")
    now = datetime(2027, 1, 2, 12, 39)
    path = suggest(*args, now=now)
    assert path.name == "270102_1239_テスト_話者_今日は_青空です。.wav"
    path.write_bytes(b"original")
    assert suggest(*args, now=now).name == path.stem + "_02.wav"
    assert path.read_bytes() == b"original"
    assert suggest(tmp_path, "CON", "../../", now=now).name.endswith("CON_音声.wav")


def test_manual_name_and_cancel(editor, engine, monkeypatch, tmp_path):
    d = prepare(editor, engine)
    monkeypatch.setattr("fmx.export_path.initial_folder", lambda: tmp_path)
    seen = []

    def cancel(*args, **kwargs):
        seen.append(args[2])
        return "", ""

    monkeypatch.setattr("PySide6.QtWidgets.QFileDialog.getSaveFileName", cancel)
    click(d, "generateVoice", wait=False)
    wait_until(lambda: bool(seen))
    assert "_テスト話者_" in seen[0] and seen[0].endswith(".wav")
    assert not editor.project.assets and not list(tmp_path.iterdir())
    assert not any(c[0] == "POST" for c in engine.calls)
