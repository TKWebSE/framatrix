"""Qt event routing from the media list through the normal import worker."""

from pathlib import Path
from threading import Event, current_thread, main_thread

import pytest
from PySide6.QtCore import QMimeData, QPoint, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QWidget

from fmx import media
from fmx.ui import MainWindow
from tests.test_ui import click, settle, wait_until

COPY = Qt.DropAction.CopyAction
MOVE = Qt.DropAction.MoveAction


@pytest.fixture
def editor(app, monkeypatch):
    warnings = []
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda _w, _title, text: warnings.append(text) or QMessageBox.StandardButton.Ok,
    )
    w = MainWindow()
    w.ask_unsaved = lambda: "discard"
    w.resize(1440, 960)
    w.show()
    app.processEvents()
    yield w, warnings
    settle(w)
    w.close()
    app.processEvents()


def files(*paths):
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    return mime


def send(w, cls, mime, actions=COPY | MOVE, *, target=None):
    # Shift proposes a move. A source must only ever receive CopyAction.
    event = cls(QPoint(12, 12), actions, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier)
    QApplication.sendEvent(target if target is not None else w.assets.viewport(), event)
    return event


def drop(w, mime, *, target=None):
    for cls in (QDragEnterEvent, QDragMoveEvent, QDropEvent):
        event = send(w, cls, mime, target=target)
        assert event.isAccepted() and event.dropAction() == COPY


def test_drop_local_batch_is_one_edit(editor, still, footage, noise):
    w, warnings = editor
    still = still.rename(still.with_name("画像 #1 & 50%.PNG"))
    paths = [footage, still, noise[0]]
    originals = [p.read_bytes() for p in paths]
    drop(w, files(*paths))
    settle(w)
    assert not warnings
    assert [Path(a.path) for a in w.project.assets] == paths
    assert [a.kind for a in w.project.assets] == ["video", "image", "audio"]
    assert w.assets.count() == 3 and w.project.duration == 0
    click(w, "undo")
    assert w.assets.count() == 0 and not w.project.assets
    click(w, "redo")
    assert w.assets.count() == 3
    click(w, "addClip")
    assert w.current.asset == 0
    assert [p.read_bytes() for p in paths] == originals


@pytest.mark.parametrize(
    "url",
    [
        "https://example.invalid/clip.mp4",
        "file://server.invalid/share/clip.mp4",
        "file:////server.invalid/share/clip.mp4",
        "file:relative.mp4",
        "file:///tmp/clip.mp4?name=test",
        "file:///tmp/clip.mp4#offset",
        "file:///tmp/movie.lnk",
    ],
)
def test_reject_nonlocal_or_ambiguous_drop_before_probe(editor, still, monkeypatch, url):
    w, warnings = editor
    calls = []
    monkeypatch.setattr(media, "probe", calls.append)
    mime = files(still)
    mime.setUrls([*mime.urls(), QUrl(url)])
    assert not send(w, QDragEnterEvent, mime).isAccepted()
    # Revalidate the data at drop even if the drag started with a valid local file.
    assert send(w, QDragEnterEvent, files(still)).isAccepted()
    assert not send(w, QDropEvent, mime).isAccepted()
    assert w.job is None and not calls and not w.project.assets
    assert not warnings


def test_reject_move_only_text_and_modal_drop(editor, still):
    w, _ = editor
    mime = QMimeData()
    mime.setText(str(still))
    assert not send(w, QDragEnterEvent, mime).isAccepted()
    assert not send(w, QDragEnterEvent, files(still), MOVE).isAccepted()
    dialog = QDialog(w)
    dialog.open()
    try:
        assert not send(w, QDragEnterEvent, files(still)).isAccepted()
    finally:
        dialog.close()
    assert w.job is None and not w.project.assets


@pytest.mark.parametrize("bad_source", ["damaged", "missing", "directory", "link"])
def test_one_bad_file_rejects_entire_drop(editor, tmp_path, still, bad_source):
    w, warnings = editor
    bad = tmp_path / "無効.png"
    if bad_source == "damaged":
        bad.write_bytes(b"invalid image")
    elif bad_source == "directory":
        bad.mkdir()
    elif bad_source == "link":
        try:
            bad.symlink_to(still)
        except OSError as exc:
            pytest.skip(f"Cannot create link: {exc}")
    before = w.project
    drop(w, files(still, bad))
    settle(w)
    assert warnings and w.project is before and not w.history.past
    assert not w.project.assets and still.is_file()
    if bad_source == "link":
        assert "リンク" in warnings[0]
    drop(w, files(still))
    settle(w)
    assert len(w.project.assets) == 1


def test_busy_and_cancelled_drop_do_not_commit(editor, still, monkeypatch):
    w, warnings = editor
    started, release = Event(), Event()
    probe = media.probe
    calls = []

    def inspect(path):
        calls.append((Path(path), current_thread() is main_thread()))
        started.set()
        if not release.wait(15):
            raise TimeoutError("Waiting for cancellation")
        return probe(path)

    monkeypatch.setattr(media, "probe", inspect)
    drop(w, files(still, still))
    try:
        wait_until(started.is_set, timeout=10)
        assert not send(w, QDragEnterEvent, files(still)).isAccepted()
        click(w, "cancelJob", wait=False)
    finally:
        release.set()
    settle(w)
    assert calls == [(still, False)]
    assert not w.project.assets and not w.history.past and not warnings
    assert "中止" in w.status.text() and still.is_file()


def test_editor_fields_never_accept_an_explorer_move(editor, still):
    w, warnings = editor
    click(w, "addText")
    text = w.inspector.controls["text"]
    color = w.inspector.controls["color"]
    assert w.acceptDrops()
    assert not any(child.acceptDrops() for child in w.findChildren(QWidget))
    original = text.toPlainText(), color.text(), w.background.text()
    mime = files(still)
    mime.setText(str(still))
    for target in (text, text.viewport(), color, w.background):
        assert target.isVisible()
        assert not send(w, QDragEnterEvent, mime, MOVE, target=target).isAccepted()
        drop(w, mime, target=target)
        settle(w)
        assert (text.toPlainText(), color.text(), w.background.text()) == original
    assert not warnings and still.is_file()
    assert len(w.project.assets) == 4


def test_refused_drag_gives_its_reason_once(editor, tmp_path, still, monkeypatch):
    w, warnings = editor
    bad = files(tmp_path / "資料.pdf")
    shown = []
    message = w.message
    monkeypatch.setattr(w, "message", lambda text: shown.append(text) or message(text))
    # Qt offers a refused drag again as a new enter on every mouse move.
    for _ in range(20):
        assert not send(w, QDragEnterEvent, bad).isAccepted()
    assert shown == ["非対応の素材形式です: 資料.pdf"] == [w.status.text()]
    # Qt never delivers the drop of a refused drag, so waiting for it would hide the reason.
    assert not send(w, QDropEvent, bad).isAccepted()
    assert len(shown) == 1
    # A delivered drop always answers, even if the status already shows the same text.
    assert send(w, QDragEnterEvent, files(still)).isAccepted()
    assert not send(w, QDropEvent, bad).isAccepted()
    assert len(shown) == 2
    # A different file, or the same one after another message, gives its own reason.
    send(w, QDragEnterEvent, files(tmp_path / "別.txt"))
    message("別の操作")
    send(w, QDragEnterEvent, bad)
    assert shown[2:] == ["非対応の素材形式です: 別.txt", "非対応の素材形式です: 資料.pdf"]
    assert not warnings and not w.project.assets
