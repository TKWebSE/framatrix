"""Qt entrypoint tests for three-way close, cancellation and file preservation."""

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from fmx import storage
from fmx.ui import MainWindow
from tests.test_ui import choose, click, dialogs, window  # noqa: F401

# ruff: noqa: F811


def click_prompt(window, caption, action):
    # Restore actual widget; fixture stubs only legacy choices.
    window.ask_unsaved = MainWindow.ask_unsaved.__get__(window)
    seen = []

    def pick():
        prompt = QApplication.activeModalWidget()
        assert isinstance(prompt, QMessageBox)
        buttons = {button.text(): button for button in prompt.buttons()}
        seen.extend(buttons)
        assert buttons["キャンセル"] is prompt.defaultButton()
        if caption == "Esc":
            QTest.keyClick(prompt, Qt.Key.Key_Escape)
        elif caption == "X":
            prompt.close()
        else:
            QTest.mouseClick(buttons[caption], Qt.MouseButton.LeftButton)

    QTimer.singleShot(0, pick)
    action()
    assert set(seen) == {"保存して閉じる", "破棄して閉じる", "キャンセル"}
    window.ask_unsaved = lambda: "discard"


def test_close_initial_save_cancel_and_success(window, monkeypatch, tmp_path):
    click(window, "addText")
    before = window.project
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: ("", ""))
    click_prompt(window, "保存して閉じる", window.close)
    assert window.isVisible() and window.project is before and window.path is None
    path = tmp_path / "手動名.fmx"
    choose(monkeypatch, "getSaveFileName", path)
    click_prompt(window, "保存して閉じる", window.close)
    assert not window.isVisible() and storage.load(path) == before and window.saved == before


def test_close_cancel_escape_x_and_discard(window):
    click(window, "addText")
    before = window.project
    for caption in ("キャンセル", "Esc", "X"):
        click_prompt(window, caption, window.close)
        assert window.isVisible() and window.project is before and window.path is None
    click_prompt(window, "破棄して閉じる", window.close)
    assert not window.isVisible() and window.path is None


def test_close_existing_save_failure_and_conflict(window, monkeypatch, tmp_path, dialogs):
    path = tmp_path / "existing.fmx"
    choose(monkeypatch, "getSaveFileName", path)
    click(window, "save")
    saved = path.read_bytes()
    click(window, "addText")
    before = window.project
    real = storage.save

    def fail(*args, **kwargs):
        raise OSError("synthetic write failure")

    monkeypatch.setattr(storage, "save", fail)
    click_prompt(window, "保存して閉じる", window.close)
    assert window.isVisible() and window.project is before and path.read_bytes() == saved and dialogs
    monkeypatch.setattr(storage, "save", real)
    path.write_bytes(b"external revision")
    click_prompt(window, "保存して閉じる", window.close)
    assert window.isVisible() and window.project is before and path.read_bytes() == b"external revision"


def test_close_save_existing_no_new_dialog(window, tmp_path, monkeypatch):
    path = tmp_path / "existing.fmx"
    choose(monkeypatch, "getSaveFileName", path)
    click(window, "save")
    click(window, "addText")
    before = window.project
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("existing save must not prompt for a name")),
    )
    click_prompt(window, "保存して閉じる", window.close)
    assert not window.isVisible() and storage.load(path) == before


def test_new_or_open_cancel_failed_save_keeps_edit(window, monkeypatch):
    click(window, "addText")
    before = window.project
    window.ask_unsaved = lambda: "save"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **kw: ("", ""))
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("open must wait for save")),
    )
    click(window, "openProject")
    assert window.project is before and window.path is None
    window.ask_unsaved = lambda: "discard"


def test_save_dialog_changes_do_not_close_or_write(window, monkeypatch, tmp_path):
    click(window, "addText")
    proposed = tmp_path / "candidate.fmx"
    before = window.project

    def modify(*args, **kw):
        click(window, "addText")
        return str(proposed), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", modify)
    window.ask_unsaved = lambda: "save"
    window.close()
    assert window.isVisible() and window.project is not before and not proposed.exists()
    window.ask_unsaved = lambda: "discard"


def test_managed_normal_close_saves_project_fixed_name(window, tmp_path, monkeypatch):
    from fmx import project_folder
    from fmx.model import Project

    path, revision = project_folder.create(tmp_path, "管理名", Project())
    window.replace(Project(), path, revision)
    click(window, "addText")
    before = window.project
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("managed save must keep fixed filename")),
    )
    click_prompt(window, "保存して閉じる", window.close)
    assert not window.isVisible() and path.name == "project.fmx" and storage.load(path) == before
    assert (Path(path).parent / project_folder.MARKER).is_file()
