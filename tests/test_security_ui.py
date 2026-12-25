"""Race conditions at the user-confirmation and worker-cancellation boundaries."""

from threading import Event

import pytest
from PySide6.QtWidgets import QMessageBox

from fmx import media
from fmx.model import Clip, Project
from fmx.ui import MainWindow
from tests.test_ui import choose, click, settle, wait_until


@pytest.fixture
def editor(app, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *_: QMessageBox.StandardButton.Ok)
    w = MainWindow()
    p = Project(width=160, height=90)
    p.tracks[0].clips.append(Clip(text="検証", length=8))
    w.replace(p)
    w.resize(1440, 960)
    w.show()
    settle(w)
    yield w
    settle(w)
    w.close()
    app.processEvents()


@pytest.mark.parametrize(
    ("operation", "name"),
    [
        ("exportVideo", "movie.mp4"),
        ("saveAs", "movie.fmx"),
    ],
)
def test_changes_while_confirmation_is_open_are_protected(editor, tmp_path, monkeypatch, operation, name):
    target = tmp_path / name
    target.write_bytes(b"original")
    choose(monkeypatch, "getSaveFileName", target)

    def confirm(*_):
        # Model a second application changing the file while the dialog is open.
        target.write_bytes(b"changed after question")
        return QMessageBox.StandardButton.Yes

    with monkeypatch.context() as patch:
        patch.setattr(QMessageBox, "question", confirm)
        click(editor, operation)
    assert target.read_bytes() == b"changed after question"


@pytest.mark.parametrize("action", ["importMedia", "relink"])
def test_cancellation_discards_probe_results(editor, still, tmp_path, monkeypatch, action):
    if action == "relink":
        original = tmp_path / "original.png"
        original.write_bytes(still.read_bytes())
        choose(monkeypatch, "getOpenFileNames", original)
        click(editor, "importMedia")
        editor.assets.setCurrentRow(0)
        choose(monkeypatch, "getOpenFileName", still)
    else:
        choose(monkeypatch, "getOpenFileNames", still)
    before = editor.project
    probe = media.probe
    entered, release = Event(), Event()

    def blocking_probe(path):
        entered.set()
        if not release.wait(15):
            raise TimeoutError("No cancellation request")
        return probe(path)

    monkeypatch.setattr(media, "probe", blocking_probe)
    click(editor, action, wait=False)
    try:
        wait_until(entered.is_set, timeout=10)
        click(editor, "cancelJob", wait=False)
    finally:
        release.set()
    settle(editor)
    assert editor.project == before
    assert still.exists()


def test_close_when_worker_finishes_in_confirmation_dialog(editor, tmp_path, monkeypatch):
    choose(monkeypatch, "getSaveFileName", tmp_path / "close.mp4")
    click(editor, "exportVideo", wait=False)
    assert editor.job is not None

    def confirm(*_):
        # Like a real modal dialog, let Qt process the worker's finished signal.
        settle(editor)
        return QMessageBox.StandardButton.Yes

    with monkeypatch.context() as patch:
        patch.setattr(QMessageBox, "question", confirm)
        editor.close()
    assert not editor.isVisible()
