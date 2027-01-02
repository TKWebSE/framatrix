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
    w.ask_unsaved = lambda: "discard"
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


@pytest.mark.parametrize("when", ["reading", "saving"])
def test_ctrl_s_cannot_overwrite_a_revision_the_editor_never_saw(editor, tmp_path, monkeypatch, when):
    from fmx import storage

    path = tmp_path / "project.fmx"
    other = tmp_path / "other.fmx"
    storage.save(Project(width=320, height=180), path)
    replacement = Project(width=640, height=360)
    storage.save(replacement, other)
    choose(monkeypatch, "getOpenFileName", path)
    choose(monkeypatch, "getSaveFileName", path)
    warnings = []
    monkeypatch.setattr(editor, "warn", lambda error: warnings.append(str(error)))

    if when == "reading":
        # A second editor saves between reading the bytes and displaying the project.
        original = storage.json.loads

        def concurrent_read(*args, **kwargs):
            other.replace(path)
            return original(*args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(storage.json, "loads", concurrent_read)
            click(editor, "openProject")
    else:
        click(editor, "openProject")
        original = storage.save

        def concurrent_save(*args, **kwargs):
            result = original(*args, **kwargs)
            other.replace(path)
            return result

        with monkeypatch.context() as patch:
            patch.setattr(storage, "save", concurrent_save)
            click(editor, "save")

    assert not other.exists()
    if editor.path:
        click(editor, "addText")
        click(editor, "save")
    assert storage.load(path) == replacement
    assert warnings and "変更" in warnings[-1]


def test_save_detects_in_place_edit_with_preserved_timestamp(editor, tmp_path, monkeypatch):
    import os

    from fmx import storage

    path = tmp_path / "project.fmx"
    storage.save(Project(width=320, height=180), path)
    choose(monkeypatch, "getOpenFileName", path)
    click(editor, "openProject")
    click(editor, "addText")
    before = path.stat()
    changed = storage.project_bytes(Project(width=640, height=360))
    assert len(changed) == before.st_size
    path.write_bytes(changed)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    click(editor, "save")
    assert path.read_bytes() == changed
    assert editor.project != editor.saved


def test_concurrent_save_during_replace(tmp_path, monkeypatch):
    import os

    from fmx import storage

    path = tmp_path / "project.fmx"
    revision = storage.save(Project(), path)
    first = Project(width=320, height=180)
    replace = os.replace

    def simultaneous(source, target):
        with monkeypatch.context() as patch:
            patch.setattr(os, "replace", replace)
            with pytest.raises(ValueError, match="保存中"):
                storage.save(Project(width=640, height=360), path, overwrite=revision)
        replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", simultaneous)
        next_revision = storage.save(first, path, overwrite=revision)
    assert storage.load(path) == first
    storage.save(Project(), path, overwrite=next_revision)
    assert list(tmp_path.iterdir()) == [path]


def test_save_as_detects_in_place_edit_while_asking(editor, tmp_path, monkeypatch):
    import os

    path = tmp_path / "project.fmx"
    path.write_bytes(b"original")
    choose(monkeypatch, "getSaveFileName", path)

    def confirm(*_):
        before = path.stat()
        path.write_bytes(b"modified")
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)
    click(editor, "saveAs")
    assert path.read_bytes() == b"modified"
    assert editor.path is None
