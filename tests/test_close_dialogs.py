"""Closing the main window over an open dialog leads to the exit check, not to a dead click."""

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from tests.test_ui import click, wait_until

pytest_plugins = ["tests.test_ui", "tests.test_voicevox_ui"]
DIALOGS = [("voicevox", "voice_dialog"), ("autoGenerate", "manga_dialog")]
Reply = QMessageBox.StandardButton


@pytest.fixture
def prompts(monkeypatch):
    texts = []
    answers = []
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args: texts.append(args[2]) or (answers.pop(0) if answers else Reply.Yes),
    )
    return texts, answers


@pytest.mark.parametrize("action,attribute", DIALOGS)
def test_idle_dialog_closes_with_the_window(window, engine, action, attribute):
    click(window, action)
    wait_until(lambda: getattr(window, attribute).job is None)
    assert getattr(window, attribute).isVisible()
    window.close()
    assert getattr(window, attribute) is None and not window.isVisible()


@pytest.mark.parametrize("action,attribute", DIALOGS)
def test_unsaved_edit_is_still_confirmed(window, prompts, engine, action, attribute):
    texts, answers = prompts
    click(window, "addText")
    before = window.project
    click(window, action)
    wait_until(lambda: getattr(window, attribute).job is None)
    answers.append(Reply.No)
    window.close()
    assert getattr(window, attribute) is None
    assert window.isVisible() and window.project is before and window.isEnabled()
    assert texts == ["未保存の変更を破棄しますか？"]
    window.close()
    assert not window.isVisible() and len(texts) == 2


@pytest.mark.parametrize("keep", [False, True])
def test_running_voice_is_cancelled_before_the_exit_check(
    window, engine, prompts, tmp_path, monkeypatch, keep
):
    from tests.test_ui import choose
    from tests.test_voicevox_ui import prepare

    texts, answers = prompts
    click(window, "addText")
    before = window.project
    dialog = prepare(window, engine)
    engine.release.clear()
    target = tmp_path / "voice.wav"
    choose(monkeypatch, "getSaveFileName", target)
    click(dialog, "generateVoice", wait=False)
    wait_until(engine.entered.is_set, timeout=10)
    if keep:
        answers.append(Reply.No)
    window.close()
    window.close()  # A second click while the worker ends must not ask twice.
    assert window.isVisible() and not texts
    engine.release.set()
    wait_until(lambda: window.voice_dialog is None, timeout=10)
    QApplication.processEvents()
    assert texts == ["未保存の変更を破棄しますか？"]
    assert window.isVisible() is keep and window.project is before
    assert not target.exists() and not window.close_after_dialog


def test_generation_that_wins_the_race_does_not_replace_the_edit(window, prompts, tmp_path, engine):
    from fmx.model import Project

    texts, answers = prompts
    click(window, "addText")
    before = window.project
    click(window, "autoGenerate")
    dialog = window.manga_dialog
    wait_until(lambda: dialog.job is None)
    dialog.result_project = Project(), tmp_path / "project.fmx"
    window.close_after_dialog = True
    dialog.accept()
    assert window.project is before and not texts and str(tmp_path) in window.status.text()
    answers.append(Reply.No)
    window.resume_close()
    assert window.isVisible() and len(texts) == 1


def test_close_after_voice_fetch_finished_before_qt_delivery(window, engine, prompts):
    texts, answers = prompts
    click(window, "addText")
    before = window.project
    answers.append(Reply.No)
    click(window, "voicevox", wait=False)
    # Hold the GUI thread until finished has been emitted but worker_done is still queued.
    job = window.voice_dialog.job
    assert job is not None and job.wait(10000)
    window.close()
    wait_until(lambda: window.voice_dialog is None, timeout=3)
    assert texts == ["未保存の変更を破棄しますか？"]
    assert window.isVisible() and window.project is before and not window.close_after_dialog
