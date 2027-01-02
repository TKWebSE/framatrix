from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from fmx import storage
from tests.test_ui import choose, click, settle, wait_until
from tests.test_voicevox_ui import SCRIPT, prepare

pytest_plugins = ["tests.test_voicevox_ui"]


def create(w, engine, tmp_path, monkeypatch):
    d = prepare(w, engine)
    choose(monkeypatch, "getSaveFileName", tmp_path / "前.wav")
    click(d, "generateVoice", wait=False)
    wait_until(lambda: w.voice_dialog is None)
    settle(w)
    assert w.current and w.project.assets[0].speech.script == SCRIPT


def reopen(w):
    t = w.timeline
    t.reveal_clip(w.lane, w.current)
    point = t.rect(w.lane, w.current).center()
    QTest.mouseDClick(t.viewport(), Qt.MouseButton.LeftButton, pos=point)
    d = w.voice_dialog
    assert d is not None
    wait_until(lambda: d.job is None)
    assert d.script.toPlainText() == SCRIPT and d.styles.currentData() == ("テスト話者", 42)
    return d


def test_reedit_one_clip(editor, engine, tmp_path, monkeypatch):
    w = editor
    create(w, engine, tmp_path, monkeypatch)
    lane = w.lane

    def duplicate(p):
        other = deepcopy(p.tracks[lane].clips[0])
        other.start = 60
        p.tracks[lane].clips.append(other)

    w.edit(duplicate, (lane, 0))
    settle(w)
    path = tmp_path / "再編集.fmx"
    storage.save(w.project, path)
    before = storage.load(path)
    assert before == w.project
    d = reopen(w)
    d.script.setPlainText("別の台本")
    choose(monkeypatch, "getSaveFileName", tmp_path / "後.wav")
    click(d, "generateVoice", wait=False)
    wait_until(lambda: w.voice_dialog is None)
    settle(w)
    assert w.current.asset == 1 and w.current.start == 0
    assert w.project.tracks[lane].clips[1].asset == 0 and w.project.assets[1].speech.script == "別の台本"
    click(w, "undo")
    assert w.project == before
    click(w, "redo")
    assert w.project.assets[1].speech.script == "別の台本"
    assert (tmp_path / "前.wav").read_bytes() == (tmp_path / "後.wav").read_bytes() == engine.wav
