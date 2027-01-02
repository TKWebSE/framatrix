"""Qt startDrag and editor handlers, with only the native drag loop replaced."""

from PySide6.QtCore import QMimeData, QPoint, Qt
from PySide6.QtGui import QDrag, QDropEvent

from fmx import storage
from fmx.asset_list import FORMAT
from tests.test_ui import settle

pytest_plugins = ["tests.test_ui"]
COPY = Qt.DropAction.CopyAction


def simulate(w, monkeypatch, lane, frame, action):
    t = w.timeline
    point = t.viewport().mapTo(w, QPoint(t.horizontal(frame), t.vertical(lane) + 17))
    calls = []

    class LocalDrop(QDropEvent):
        def source(self):
            return w.assets

    def run(drag, allowed):
        assert allowed == COPY
        e = LocalDrop(
            point, COPY, drag.mimeData(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
        )
        calls.append(True)
        w.dragEnterEvent(e)
        action(e)
        return e.dropAction()

    monkeypatch.setattr(QDrag, "exec", run)
    w.assets.startDrag(COPY)
    assert calls and w.assets.active is None and t.placement is None


def test_preview_snap_scroll_and_history(window, monkeypatch, noise, tmp_path):
    w = window
    w.import_paths([str(noise[0])])
    settle(w)
    t = w.timeline
    t.zoom = 10
    t.bounds()
    t.horizontalScrollBar().setValue(400)
    t.verticalScrollBar().setValue(t.verticalScrollBar().maximum())
    t.zoom = 5
    t.bounds()
    t.horizontalScrollBar().setValue(100)
    t.follow(61)

    def place(event):
        w.dragMoveEvent(event)
        assert event.isAccepted() and event.dropAction() == COPY
        lane, c = t.placement
        assert (lane, c.start, c.length) == (5, 61, 60)
        w.dropEvent(event)
        assert event.isAccepted() and w.current == c

    simulate(w, monkeypatch, 5, 60, place)
    settle(w)
    before = w.project
    assert w.frame == 61 and len(before.assets) == 1
    w.undo()
    assert not w.project.duration
    w.redo()
    settle(w)
    assert w.project == before
    path = tmp_path / "音源の配置.fmx"
    storage.save(before, path)
    assert storage.load(path) == before and noise[0].exists()


def test_cancel_invalid_stale(window, monkeypatch, still):
    w = window
    w.import_paths([str(still)])
    settle(w)
    original = w.project

    def reject(event):
        w.dropEvent(event)
        assert not event.isAccepted()

    simulate(w, monkeypatch, 3, 20, reject)
    simulate(w, monkeypatch, -1, 20, reject)
    simulate(w, monkeypatch, 1, -10, reject)

    def cancel(event):
        w.dragMoveEvent(event)
        assert w.timeline.placement and event.isAccepted()

    simulate(w, monkeypatch, 1, 20, cancel)
    mime = QMimeData()
    mime.setData(FORMAT, b"forged")
    reject(
        QDropEvent(QPoint(120, 230), COPY, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    )
    assert w.project is original and not w.project.duration

    def stale(event):
        w.undo()
        reject(event)

    simulate(w, monkeypatch, 2, 20, stale)
    assert not w.project.assets
    w.redo()
    simulate(w, monkeypatch, 2, 20, w.dropEvent)
    settle(w)
    assert w.current.start == 20 and w.current.length == 90 and w.lane == 2
