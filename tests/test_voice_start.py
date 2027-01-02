"""No installed application is launched or configured in these tests."""

import json
from unittest.mock import Mock

import pytest

from fmx import voice_start as vs
from fmx import voicevox as vv
from tests.test_ui import choose, click, wait_until
from tests.test_voicevox_ui import MANIFEST

pytest_plugins = ["tests.test_voicevox_ui"]


def test_registered_path_must_match(tmp_path, monkeypatch):
    path = tmp_path / "run.exe"
    engine = vv.Engine()
    path.write_bytes(b"MZsynthetic")
    with pytest.raises(vv.VoiceError):
        vs.fingerprint(path, engine)
    (tmp_path / "engine_manifest.json").write_text(json.dumps(MANIFEST))
    pair = vs.fingerprint(path, engine)
    spawn = Mock()
    monkeypatch.setattr(vs.subprocess, "Popen", spawn)
    monkeypatch.setattr(vs.subprocess, "CREATE_NO_WINDOW", 0, raising=False)
    monkeypatch.setenv("VV_HOST", "unsafe")
    vs.start_pinned(pair, engine, path)
    assert spawn.call_args.args[0] == [
        str(path),
        "--host",
        "127.0.0.1",
        "--port",
        "50021",
        "--disable_mutable_api",
    ]
    assert spawn.call_args.kwargs["shell"] is False and "VV_HOST" not in spawn.call_args.kwargs["env"]
    path.write_bytes(b"MZchanged")
    with pytest.raises(vv.VoiceError, match="変更"):
        vs.start_pinned(pair, engine, path)
    spawn.assert_called_once()
    for candidate in ("../run.exe", r"\\remote\server\run.exe", "unknown.exe"):
        with pytest.raises(vv.VoiceError):
            vs.fingerprint(candidate, engine)


def test_owned_only_and_reuse(monkeypatch):
    service = vs.Service()
    service.approved = ("synthetic", "pin")
    child = Mock()
    child.poll.return_value = None
    start = Mock(return_value=child)
    monkeypatch.setattr(vs, "launch", start)
    monkeypatch.setattr(vs, "probe", Mock(side_effect=[True, False, True, True]))
    service.prepare(vv.Engine())
    service.shutdown()
    start.assert_not_called()
    child.terminate.assert_not_called()
    service.prepare(vv.Engine())
    service.prepare(vv.Engine())
    start.assert_called_once()
    service.shutdown()
    service.shutdown()
    child.terminate.assert_called_once()


def test_foreign_service_gets_no_script_or_launch(editor, engine, monkeypatch, tmp_path):
    start = Mock()
    monkeypatch.setattr(vs, "launch", start)
    editor.voice_service.approved = ("synthetic", "pin")
    engine.manifest = {"name": "Other service"}
    click(editor, "voicevox")
    d = editor.voice_dialog
    wait_until(lambda: d.job is None)
    assert not d.generate.isEnabled() and "50021" in d.status.text()
    assert engine.calls == [("GET", "/engine_manifest", {}, b"")]
    engine.manifest = MANIFEST
    click(d, "loadSpeakers", wait=False)
    wait_until(lambda: d.job is None)
    d.script.setPlainText("テスト")
    engine.manifest = {}
    choose(monkeypatch, "getSaveFileName", tmp_path / "voice.wav")
    click(d, "generateVoice", wait=False)
    wait_until(lambda: d.job is None)
    assert all(call[0] == "GET" for call in engine.calls) and not list(tmp_path.iterdir())
    start.assert_not_called()


def test_automatic_preparation_editor(editor, engine, monkeypatch):
    start = Mock()
    monkeypatch.setattr(vs, "launch", start)
    editor.prepare_voice()
    assert editor.voice_service.job is None
    editor.voice_service.approved = ("synthetic", "pin")
    editor.prepare_voice()
    job = editor.voice_service.job
    editor.prepare_voice()
    assert editor.voice_service.job is job
    wait_until(lambda: editor.voice_service.job is None)
    assert not editor.voice_service.error
    assert engine.calls == [("GET", "/engine_manifest", {}, b"")]
    start.assert_not_called()


def test_failed_start_cleans_owned_child(monkeypatch):
    service = vs.Service()
    service.approved = ("synthetic", "pin")
    child = Mock()
    child.poll.return_value = None
    monkeypatch.setattr(vs, "probe", Mock(side_effect=[False, vv.VoiceError(vs.BUSY)]))
    monkeypatch.setattr(vs, "launch", lambda *args: child)
    with pytest.raises(vv.VoiceError):
        service.prepare(vv.Engine())
    child.terminate.assert_called_once()


@pytest.mark.skipif(vs.os.name != "nt", reason="Windows file sharing")
def test_windows_pinned_file_is_locked(tmp_path):
    path = tmp_path / "run.exe"
    path.write_bytes(b"MZfixture")
    unlock = vs.lock_executable(path)
    try:
        assert path.read_bytes() == b"MZfixture"
        with pytest.raises(PermissionError):
            path.write_bytes(b"replacement")
    finally:
        unlock()
    path.write_bytes(b"replacement")


def test_editor_close_after_worker_finished_before_signal_delivery(editor, monkeypatch):
    # Block the GUI event loop until the worker emitted finished. A listener
    # connected by closeEvent at this point would never see that signal.
    service = editor.voice_service
    service.approved = ("synthetic", "pin")
    monkeypatch.setattr(service, "prepare", lambda engine: None)
    editor.prepare_voice()
    assert service.job.wait(5000)
    editor.close()
    assert not editor.isEnabled()
    wait_until(lambda: not editor.isVisible(), timeout=5)
    assert service.job is None


@pytest.mark.parametrize("closing", [False, True])
def test_cancel_after_fingerprint_never_prompts_or_registers(editor, engine, monkeypatch, closing):
    click(editor, "voicevox")
    dialog = editor.voice_dialog
    wait_until(lambda: dialog.job is None)
    ask, save = Mock(return_value=False), Mock()
    monkeypatch.setattr(editor, "ask", ask)
    monkeypatch.setattr(vs, "save_setting", save)
    dialog.engine = vv.Engine()
    dialog.run("実行ファイルを確認", lambda *_: ("synthetic", "pin"))
    assert dialog.job.wait(5000)  # The result is queued, but has not reached the dialog.
    if closing:
        editor.close()
        wait_until(lambda: not editor.isVisible(), timeout=5)
    else:
        dialog.reject()
        wait_until(lambda: dialog.job is None)
        assert dialog.isVisible() and "中止" in dialog.status.text()
    ask.assert_not_called()
    save.assert_not_called()
    assert editor.voice_service.approved is None
