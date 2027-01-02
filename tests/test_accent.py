import json

import pytest

from fmx import accent, storage, voicevox
from tests.test_ui import choose, click, wait_until
from tests.test_voicevox_ui import prepare

pytest_plugins = ["tests.test_voicevox_ui"]


def test_tune_preview_commit(editor, engine, audition, tmp_path, monkeypatch):
    d = prepare(editor, engine)
    click(d, "accent", wait=False)
    wait_until(lambda: d.accent_dialog is not None)
    a = d.accent_dialog
    a.pitch.setValue(5.85)
    a.pause.setValue(0.25)
    click(a, "applyAccent", wait=False)
    wait_until(lambda: d.job is None)
    assert d.tuning
    click(d, "playVoice", wait=False)
    wait_until(lambda: d.preview is not None, timeout=6)
    click(d, "stopVoice", wait=False)
    choose(monkeypatch, "getSaveFileName", tmp_path / "声.wav")
    click(d, "generateVoice", wait=False)
    wait_until(lambda: editor.voice_dialog is None, timeout=8)
    bodies = [b for _, path, _, b in engine.calls if path == "/synthesis"]
    assert len(bodies) == 2 and bodies[0] == bodies[1]
    row = json.loads(bodies[0])["accent_phrases"][0]
    assert row["moras"][0]["pitch"] == 5.85 and row["pause_mora"]["vowel_length"] == 0.25
    path = tmp_path / "アクセント.fmx"
    storage.save(editor.project, path)
    assert storage.load(path) == editor.project and editor.project.assets[0].speech.tuning
    editor.edit_speech(editor.lane, editor.index)
    d = editor.voice_dialog
    wait_until(lambda: d.job is None)
    assert d.tuning
    d.script.setPlainText("別の言葉")
    assert not d.tuning


def test_change_nucleus_recomputes(engine, monkeypatch):
    e = voicevox.Engine()
    q = voicevox.decode(e.analyze("テテ", 42, strict=True))
    row = q["accent_phrases"][0]
    row["moras"] *= 2
    base = voicevox.query_body(q)

    def pitch(method, path, data):
        assert method == "POST" and path == "/mora_pitch?speaker=42"
        items = json.loads(data)
        assert items[0]["accent"] == 2
        items[0]["moras"][1]["pitch"] = 6
        return json.dumps(items).encode()

    monkeypatch.setattr(e, "_request", pitch)
    tuned = accent.adjust(e, 42, base, accent.rows_of(q), [[2, 0, [5.1, 5.2]]])
    assert accent.check_data(tuned)[1] == [[2, 0, [5.1, 6]]]
    with pytest.raises(voicevox.VoiceError):
        accent.apply(base + b" ", tuned)
    for data in [[0, 1, [4]], [1, -1, [6]], [1, 1, [float("inf")]], [1, 1, [True]]]:
        with pytest.raises(voicevox.VoiceError):
            accent.check_data(json.dumps(["0" * 64, [data]]))
