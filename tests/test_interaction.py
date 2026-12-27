"""Actual Qt pointer and keyboard state changes must not alter edit semantics."""

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QEnterEvent, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from fmx.model import Clip, Project
from fmx.timeline import Timeline
from fmx.ui import MainWindow
from fmx.workbench_style import TOKENS as T
from tests.test_design import contrast
from tests.test_ui import settle


def pixel(widget, x, y):
    pix = widget.grab()
    factor = pix.devicePixelRatio()
    return pix.toImage().pixelColor(round(x * factor), round(y * factor)).name().upper()


def point_move(widget, point=None):
    """QTest then deliver the equivalent Qt pointer event explicitly.

    Hosted Windows has no interactive desktop, and offscreen Qt can omit a
    no-button Enter/Move after QTest moves the virtual cursor. Deliver the
    native Qt event to the real widget, not its implementation or model.
    """
    point = point if point is not None else widget.rect().center()
    QTest.mouseMove(widget, point)
    QTest.qWait(20)
    local = QPointF(point)
    scene = QPointF(widget.mapTo(widget.window(), point))
    global_pos = QPointF(widget.mapToGlobal(point))
    if not widget.underMouse():
        # QWidget's native dispatch normally sets WA_UnderMouse before Enter.
        widget.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, True)
        QApplication.sendEvent(widget, QEnterEvent(local, scene, global_pos))
    QApplication.sendEvent(
        widget,
        QMouseEvent(
            QEvent.Type.MouseMove,
            local,
            scene,
            global_pos,
            Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        ),
    )
    widget.update()
    QTest.qWait(20)


def move_away(widget, target):
    point_move(target)
    # Some virtual platforms retain both widgets' native underMouse state
    # after moving across them. Deliver the matching leave only in that case.
    if widget.underMouse() and target.underMouse():
        widget.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, False)
        QApplication.sendEvent(widget, QEvent(QEvent.Type.Leave))
        widget.update()
        QTest.qWait(20)


def test_real_button_hover_press_focus_and_single_click(app, monkeypatch):
    window = MainWindow()
    monkeypatch.setattr(window, "discard", lambda: True)
    # The offscreen platform exposes an 800px physical screen; at 150% the
    # virtual pointer has 533 logical px. Keep tested controls on that screen.
    window.move(0, 0)
    window.resize(800, 650)
    window.show()
    try:
        widget = window.findChild(QPushButton, "addText")
        geometry = widget.geometry()
        normal = window.screen
        move_away(widget, normal)
        window.timeline.setFocus()
        QTest.qWait(20)
        assert pixel(widget, 4, widget.height() // 2) == T["control"]
        point_move(widget)
        assert widget.underMouse()
        assert pixel(widget, 4, widget.height() // 2) == T["hover"]
        assert pixel(widget, widget.width() // 2, 0) == T["hover_edge"]
        QTest.mousePress(widget, Qt.MouseButton.LeftButton, pos=widget.rect().center())
        QTest.qWait(20)
        assert widget.isDown() and window.project.duration == 0
        assert pixel(widget, 4, widget.height() // 2) == T["control_press"]
        assert widget.geometry() == geometry
        QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=widget.rect().center())
        settle(window)
        assert len(window.project.tracks[0].clips) == 1
        assert not widget.isDown() and widget.geometry() == geometry
        move_away(widget, normal)
        widget.setFocus()
        QTest.qWait(20)
        assert widget.hasFocus()
        assert pixel(widget, widget.width() // 2, 0) == T["focus"]
        point_move(widget)
        assert pixel(widget, widget.width() // 2, 0) == T["focus"]
    finally:
        window.close()
        QApplication.processEvents()


def test_hover_trim_move_and_release_do_not_edit_timeline(app, monkeypatch):
    window = MainWindow()
    monkeypatch.setattr(window, "discard", lambda: True)
    # The offscreen platform exposes an 800px physical screen; at 150% the
    # virtual pointer has 533 logical px. Keep tested controls on that screen.
    window.move(0, 0)
    window.resize(800, 650)
    window.show()
    try:
        QTest.mouseClick(window.findChild(QPushButton, "addText"), Qt.MouseButton.LeftButton)
        settle(window)
        timeline = window.timeline
        c = window.project.tracks[0].clips[0]
        window.select(0, -1)
        before = window.project
        rect = timeline.rect(0, c)
        edge = QPoint(rect.left() + 1, rect.center().y())
        middle = rect.center()
        point_move(timeline.viewport(), edge)
        assert timeline.hover == ("left", 0, 0)
        assert timeline.viewport().cursor().shape() == Qt.CursorShape.SizeHorCursor
        point_move(timeline.viewport(), middle)
        assert timeline.hover == ("move", 0, 0)
        assert timeline.viewport().cursor().shape() == Qt.CursorShape.OpenHandCursor
        assert window.project is before and timeline.clip == -1
        QTest.mousePress(timeline.viewport(), Qt.MouseButton.LeftButton, pos=middle)
        assert timeline.drag is not None
        assert timeline.viewport().cursor().shape() == Qt.CursorShape.ClosedHandCursor
        QTest.mouseRelease(timeline.viewport(), Qt.MouseButton.LeftButton, pos=middle)
        settle(window)
        assert timeline.drag is None and window.project is before
        assert timeline.viewport().cursor().shape() == Qt.CursorShape.OpenHandCursor
        point_move(timeline.viewport(), QPoint(18, timeline.top + 18))
        assert timeline.hover == ("mute", 0, -1)
        assert not window.project.tracks[0].muted
        other = window.findChild(QPushButton, "addText")
        move_away(timeline.viewport(), other)
        assert timeline.hover is None
    finally:
        window.close()
        QApplication.processEvents()


def test_hover_hit_testing_matches_prior_pixel_rects_and_shift_cycle(app):
    timeline = Timeline()
    p = Project()
    p.tracks[0].clips = [
        Clip(text="one", start=3, length=15),
        Clip(text="two", start=5, length=33),
        Clip(text="three", start=8, length=1),
    ]
    timeline.resize(640, 340)
    timeline.show()
    timeline.sync(p, 0, 1)
    try:
        for zoom in (0.375, 3, 12):
            timeline.zoom = zoom
            timeline.bounds()
            for scroll in (0, 21):
                timeline.horizontalScrollBar().setValue(scroll)
                for mod in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier):
                    order = [2, 1, 0] if mod == Qt.KeyboardModifier.NoModifier else [0, 2, 1]
                    for y in (timeline.top + 3, timeline.top + 4, timeline.top + 20, timeline.top + 35):
                        for x in range(timeline.left, timeline.left + 200):
                            expected = None
                            for j in order:
                                r = timeline.rect(0, p.tracks[0].clips[j])
                                if r.contains(x, y):
                                    edge = min(6, r.width() // 4)
                                    mode = (
                                        "left"
                                        if x - r.left() < edge
                                        else "right"
                                        if r.right() - x < edge
                                        else "move"
                                    )
                                    expected = mode, j
                                    break
                            assert timeline.clip_at(0, x, y, mod) == expected
    finally:
        timeline.close()


def test_interaction_contrast():
    for fg, bg in [
        ("text", "hover"),
        ("text", "control_press"),
        ("accent_ink", "accent_press"),
        ("accent_ink", "accent_hover"),
        ("accent", "accent_tone_hover"),
        ("accent", "accent_tone_press"),
        ("danger", "danger_tone"),
        ("danger", "danger_press"),
    ]:
        assert contrast(T[fg], T[bg]) >= 4.5
    assert contrast(T["hover_edge"], T["control"]) >= 3


def test_primary_button_press_and_snap_checkbox(app, monkeypatch):
    window = MainWindow()
    monkeypatch.setattr(window, "discard", lambda: True)
    # The offscreen platform exposes an 800px physical screen; at 150% the
    # virtual pointer has 533 logical px. Keep tested controls on that screen.
    window.move(0, 0)
    window.resize(800, 650)
    window.show()
    try:
        play = window.findChild(QPushButton, "play")
        move_away(play, window.screen)
        assert pixel(play, 4, play.height() // 2) == T["accent"]
        point_move(play)
        assert pixel(play, 4, play.height() // 2) == T["accent_hover"]
        QTest.mousePress(play, Qt.MouseButton.LeftButton, pos=play.rect().center())
        QTest.qWait(20)
        assert pixel(play, 4, play.height() // 2) == T["accent_press"]
        assert window.job is None
        QTest.mouseRelease(play, Qt.MouseButton.LeftButton, pos=play.rect().center())
        assert window.job is None
        assert window.snap.isChecked() and window.timeline.snapping
        QTest.mouseClick(window.snap, Qt.MouseButton.LeftButton, pos=QPoint(7, window.snap.height() // 2))
        assert not window.snap.isChecked() and not window.timeline.snapping
    finally:
        window.close()
        QApplication.processEvents()


def test_hover_caches_only_visible_geometry_and_rebuilds_on_view_change(app):
    timeline = Timeline()
    p = Project()
    p.tracks[0].clips = [Clip(text=str(i), start=i * 12, length=10) for i in range(10000)]
    timeline.resize(640, 340)
    timeline.show()
    timeline.sync(p, 0, -1)
    try:
        x, y = timeline.left + 4, timeline.top + 18
        assert timeline.hover_at(x, y, Qt.KeyboardModifier.NoModifier) == ("left", 0, 0)
        visible = timeline._hit_entries
        assert 0 < len(visible) < 100
        for _ in range(12):
            assert timeline.hover_at(x, y, Qt.KeyboardModifier.NoModifier) == ("left", 0, 0)
            assert timeline._hit_entries is visible
        timeline.horizontalScrollBar().setValue(36)
        assert timeline.hover_at(x, y, Qt.KeyboardModifier.NoModifier) == ("left", 0, 1)
        assert timeline._hit_entries is not visible
        timeline.horizontalScrollBar().setValue(0)
        p.tracks[0].clips[0].start = 2
        timeline.sync(p, 0, -1)
        assert timeline.hover_at(x, y, Qt.KeyboardModifier.NoModifier) == ("seek", -1, -1)
    finally:
        timeline.close()
