"""Real Qt key routing: navigation only, with synthetic local audio clips."""
# ruff: noqa: F811

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPlainTextEdit

from fmx import media
from fmx.model import Clip, Project, Track
from tests.test_ui import click, dialogs, settle, window  # noqa: F401
from tests.test_voicevox_ui import engine  # noqa: F401


def setup(window, noise):
    p = Project(width=320, height=180)
    p.assets = [media.probe(noise[0])]
    p.tracks[0].clips = [Clip(start=25, length=20, text="字幕")]
    # Deliberately unordered clips. Equal starts compare by lane, then list index.
    p.tracks[3].clips = [Clip(asset=0, start=120, length=12), Clip(asset=0, start=20, length=12)]
    p.tracks[4].clips = [Clip(asset=0, start=30, length=12)]
    p.tracks.extend(Track("subtitle", "空のトラック") for _ in range(12))
    p.tracks.append(
        Track(
            "narration",
            "別の声",
            [
                Clip(asset=0, start=120, length=12),
                Clip(asset=0, start=120, length=12, muted=True),
                Clip(asset=0, start=1200, length=12),
            ],
            muted=True,
        )
    )
    window.replace(p)
    settle(window)
    window.timeline.setFocus()
    QApplication.processEvents()
    assert window.timeline.hasFocus()
    return p


def press(window, backward=False):
    focus = QApplication.focusWidget()
    assert focus is not None
    QTest.keyClick(
        focus,
        Qt.Key.Key_Tab,
        Qt.KeyboardModifier.ShiftModifier if backward else Qt.KeyboardModifier.NoModifier,
    )
    QApplication.processEvents()


def selection(window):
    return window.lane, window.index


def test_tab_selects_only_narration_across_muted_tracks_and_scrolls(window, noise):
    p = setup(window, noise)
    window.select(3, 1)
    before = window.project
    frame, head = window.frame, window.timeline.head
    player_state = window.player.playbackState()
    initial_title = window.windowTitle()
    assert window.timeline.horizontalScrollBar().value() == 0
    for wanted in [(3, 0), (17, 0), (17, 1), (17, 2), (17, 2)]:
        press(window)
        assert selection(window) == wanted and window.timeline.hasFocus()
        lane, index = wanted
        r = window.timeline.rect(lane, p.tracks[lane].clips[index])
        assert r.left() >= window.timeline.left and r.right() < window.timeline.viewport().width()
        assert r.top() >= window.timeline.top and r.bottom() < window.timeline.viewport().height()
    assert window.timeline.horizontalScrollBar().value() > 0
    assert window.timeline.verticalScrollBar().value() > 0
    for wanted in [(17, 1), (17, 0), (3, 0), (3, 1), (3, 1)]:
        press(window, backward=True)
        assert selection(window) == wanted and window.timeline.hasFocus()
    assert window.project is before and window.saved is before and window.project == p
    assert window.frame == frame and window.timeline.head == head
    assert window.player.playbackState() == player_state and not window.autoplay
    assert window.windowTitle() == initial_title and window.path is None and window.file_revision is None
    assert not window.history.past and not window.history.future


def test_normal_tab_stays_focus_traversal_for_other_selection_and_forms(window, noise):
    setup(window, noise)
    for lane, index, extra in ((0, 0, set()), (4, 0, set()), (-1, -1, set()), (3, 1, {(3, 0)})):
        window.select(lane, index)
        window.timeline.extra = extra.copy()
        window.timeline.setFocus()
        QApplication.processEvents()
        press(window)
        assert not window.timeline.hasFocus()
        assert selection(window) == (lane, index) and window.timeline.extra == extra
    window.select(3, 1)
    field = window.findChild(QLineEdit, "background")
    field.setFocus()
    press(window)
    assert selection(window) == (3, 1) and not field.hasFocus()


def test_deleted_and_undone_selection_requires_new_single_selection(window, noise):
    p = setup(window, noise)
    window.select(3, 1)
    click(window, "deleteClip")
    assert window.index == -1
    for action in (None, "undo", "redo"):
        if action:
            click(window, action)
        window.timeline.setFocus()
        press(window)
        assert not window.timeline.hasFocus() and window.index == -1
    assert len(window.project.tracks[3].clips) == len(p.tracks[3].clips) - 1
    window.select(3, 0)
    window.timeline.setFocus()
    press(window)
    assert selection(window) == (17, 0)


def test_actual_voice_dialog_handles_its_tab_without_timeline_selection(window, noise, engine):
    setup(window, noise)
    window.select(3, 1)
    click(window, "voicevox")
    dialog = window.voice_dialog
    field = dialog.findChild(QPlainTextEdit, "script")
    field.setPlainText("合成テストの台本文")
    field.setFocus()
    QApplication.processEvents()
    assert field.hasFocus()
    press(window)
    assert selection(window) == (3, 1) and dialog.isVisible()
    assert field.toPlainText().startswith("合成テストの台本文")
    combo = dialog.findChild(QComboBox, "voiceStyle")
    if combo.isEnabled():
        combo.setFocus()
        press(window, backward=True)
        assert selection(window) == (3, 1)
    dialog.reject()


def test_mouse_selection_gives_real_keyboard_focus_and_single_clip_end_stays(window, noise):
    p = setup(window, noise)
    window.findChild(QLineEdit, "background").setFocus()
    timeline = window.timeline
    # User starts by clicking the clip, not via programmatic selection.
    QTest.mouseClick(
        timeline.viewport(), Qt.MouseButton.LeftButton, pos=timeline.rect(3, p.tracks[3].clips[1]).center()
    )
    QApplication.processEvents()
    assert timeline.hasFocus() and selection(window) == (3, 1)
    press(window)
    assert selection(window) == (3, 0)
    # Ctrl+Tab is intentionally left to the ordinary Qt handling.
    QTest.keyClick(timeline, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
    assert selection(window) == (3, 0)
    # One remaining narration is both ends; selecting it never creates an edit.
    p = Project(width=320, height=180, assets=p.assets)
    p.tracks[3].clips = [Clip(asset=0, start=20, length=12)]
    window.replace(p)
    window.select(3, 0)
    timeline.setFocus()
    press(window)
    press(window, backward=True)
    assert timeline.hasFocus() and selection(window) == (3, 0) and not window.history.past
