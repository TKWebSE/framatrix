"""QTest runs the actual window, background jobs, project I/O and encoders."""

from copy import deepcopy
from pathlib import Path
from time import monotonic, sleep

import pytest
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QSlider,
    QSpinBox,
    QTabWidget,
)

from fmx import ui
from fmx.timeline import Timeline
from fmx.ui import MainWindow
from tests.media import probe


def wait_until(condition, timeout=90):
    deadline = monotonic() + timeout
    while not condition():
        assert monotonic() < deadline, "Timed out waiting for the editor"
        QApplication.processEvents()
        sleep(0.01)


def button(window, name):
    widget = window.findChild(QAbstractButton, name)
    assert widget and widget.isVisible() and widget.isEnabled(), name
    return widget


def settle(window):
    wait_until(lambda: window.job is None and not window.timer.isActive() and not window.pending)


def click(window, name, *, wait=True):
    QTest.mouseClick(button(window, name), Qt.MouseButton.LeftButton)
    if wait:
        settle(window)


@pytest.fixture
def dialogs(monkeypatch):
    messages = []
    for fn in ("warning", "critical", "information"):
        monkeypatch.setattr(
            QMessageBox,
            fn,
            lambda owner, title, message, *a, **kw: (
                messages.append(str(message)) or QMessageBox.StandardButton.Ok
            ),
        )
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.Yes)
    return messages


@pytest.fixture
def window(app, dialogs, tmp_path):
    w = MainWindow()
    # Existing tests stub the choice, not the new rendered three-button dialog.
    # Dedicated save-close tests restore MainWindow.ask_unsaved and exercise real buttons.
    w.ask_unsaved = lambda: "discard" if w.ask("未保存の変更を破棄しますか？") else "cancel"
    w.test_project_parent = tmp_path
    w.resize(1440, 960)
    w.show()
    settle(w)
    yield w
    settle(w)
    w.close()
    app.processEvents()


def choose(monkeypatch, method, path):
    selection = [str(path)] if method == "getOpenFileNames" else str(path)
    monkeypatch.setattr(QFileDialog, method, lambda *a, **kw: (selection, ""))


def new_project(w, option="wideVideo"):
    chosen = []

    def decide():
        dialog = QApplication.activeModalWidget()
        if dialog is not None:
            target = dialog.findChild(QAbstractButton, option)
            if target and target.isVisible():
                chosen.append(option)
                dialog.parent_folder.setText(str(w.test_project_parent))
                QTest.mouseClick(target, Qt.MouseButton.LeftButton)
            else:
                dialog.reject()

    QTimer.singleShot(0, decide)
    click(w, "newProject")
    assert chosen == [option]


def import_image(w, monkeypatch, still):
    choose(monkeypatch, "getOpenFileNames", still)
    click(w, "importMedia")
    assets = w.findChild(QListWidget, "assets")
    assert assets.count() == 1
    assert still.name in assets.item(0).text()
    assets.setCurrentRow(0)
    click(w, "addClip")
    assert w.project.duration > 0


def test_ui_edit_reopen_and_render(window, dialogs, monkeypatch, tmp_path, still):
    w = window
    import_image(w, monkeypatch, still)
    total = w.project.duration
    spin = w.findChild(QSpinBox, "frame")
    spin.setValue(12)
    settle(w)
    assert w.frame == 12
    click(w, "splitClip")
    assert [c.length for c in w.project.tracks[1].clips] == [12, total - 12]
    click(w, "undo")
    assert [c.length for c in w.project.tracks[1].clips] == [total]
    click(w, "redo")
    assert len(w.project.tracks[1].clips) == 2
    click(w, "home")
    click(w, "addText")
    w.findChild(QPlainTextEdit, "text").setPlainText("日本語テスト")
    click(w, "applyClip")
    assert w.project.tracks[0].clips[0].text == "日本語テスト"
    project = deepcopy(w.project)
    path = tmp_path / "編集.fmx"
    choose(monkeypatch, "getSaveFileName", path)
    click(w, "saveAs")
    assert path.exists()
    new_project(w)
    assert w.project.duration == 0
    choose(monkeypatch, "getOpenFileName", path)
    click(w, "openProject")
    assert w.project == project
    click(w, "end")
    assert w.frame == project.duration - 1
    click(w, "home")
    assert w.frame == 0

    out = tmp_path / "完成.mp4"
    choose(monkeypatch, "getSaveFileName", out)
    click(w, "exportVideo")
    assert out.exists(), dialogs
    video, _ = probe(out)
    assert int(video["nb_frames"]) == project.duration
    assert (video["width"], video["height"]) == (project.width, project.height)


def test_new_window_has_no_file_revision(window):
    assert window.path is None and window.file_revision is None


def test_ui_relink(window, monkeypatch, still, tmp_path):
    w = window
    import_image(w, monkeypatch, still)
    path = tmp_path / "リンク.fmx"
    choose(monkeypatch, "getSaveFileName", path)
    click(w, "saveAs")
    new_project(w)
    renamed = still.rename(tmp_path / "新しい名前.png")
    choose(monkeypatch, "getOpenFileName", path)
    click(w, "openProject")
    assets = w.findChild(QListWidget, "assets")
    assert assets.count() == 1
    missing = assets.item(0).text()
    assets.setCurrentRow(0)
    choose(monkeypatch, "getOpenFileName", renamed)
    click(w, "relink")
    assert Path(w.project.assets[0].path) == renamed
    assert "欠損" in missing and "欠損" not in assets.item(0).text()
    assert w.project.tracks[1].clips[0].asset == 0
    click(w, "removeMedia")
    assert not w.project.assets and w.project.duration == 0
    assert renamed.is_file()


def test_split_outside_clip_explains_where_to_put_the_head(window, dialogs, monkeypatch, still):
    import_image(window, monkeypatch, still)
    lane = next(n for n, t in enumerate(window.project.tracks) if t.clips)
    window.select(lane, 0)
    clip = window.current
    before = window.project
    for head in (clip.start, clip.end + 5):
        window.frame = head
        window.cut()
        assert window.project is before
        assert "再生ヘッド" in window.status.text()
    assert not dialogs
    window.frame = clip.start + 1
    window.cut()
    assert len(window.project.tracks[lane].clips) == 2


def test_ui_invalid_media_overwrite_refusal_and_cancel(window, dialogs, monkeypatch, tmp_path, still):
    w = window
    broken = tmp_path / "壊れた.mp4"
    broken.write_bytes(b"invalid")
    choose(monkeypatch, "getOpenFileNames", broken)
    click(w, "importMedia")
    assert not w.project.assets
    assert dialogs
    assert broken.read_bytes() == b"invalid"
    import_image(w, monkeypatch, still)
    same = tmp_path / "既存.mp4"
    same.write_bytes(b"preserve")
    choose(monkeypatch, "getSaveFileName", same)
    with monkeypatch.context() as patch:
        patch.setattr(QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.No)
        click(w, "exportVideo")
    assert same.read_bytes() == b"preserve"
    new = tmp_path / "中断.mp4"
    choose(monkeypatch, "getSaveFileName", new)
    click(w, "exportVideo", wait=False)
    assert w.job is not None
    click(w, "cancelJob")
    assert not new.exists() and same.read_bytes() == b"preserve"
    new_project(w)
    assert w.project.duration == 0


def test_ui_timeline_drag_snap_trim_and_toggle(window, monkeypatch, still):
    w = window
    import_image(w, monkeypatch, still)
    timeline = w.findChild(Timeline, "timeline")
    viewport = timeline.viewport()
    left = Qt.MouseButton.LeftButton

    def selected():
        return w.project.tracks[1].clips[0]

    def drag(from_frame, delta):
        start = QPoint(timeline.horizontal(from_frame), timeline.vertical(1) + timeline.row // 2)
        end = start + QPoint(round(delta * timeline.zoom), 0)
        QTest.mousePress(viewport, left, pos=start)
        QTest.mouseMove(viewport, end, delay=10)
        QTest.mouseRelease(viewport, left, pos=end)
        settle(w)

    length = selected().length
    QTest.mouseClick(viewport, left, pos=QPoint(timeline.horizontal(30), 12))
    settle(w)
    assert w.frame == 30
    drag(10, 29)
    assert (selected().start, selected().length) == (30, length)
    drag(30, 5)
    assert (selected().start, selected().length) == (35, length - 5)
    drag(selected().end - 1, -10)
    assert selected().length == length - 15
    click(w, "undo")
    assert selected().length == length - 5
    QTest.mouseClick(viewport, left, pos=QPoint(18, timeline.vertical(1) + timeline.row // 2))
    settle(w)
    assert w.project.tracks[1].muted


def select_tab(w, name):
    tabs = w.findChild(QTabWidget)
    index = next(i for i in range(tabs.count()) if tabs.tabText(i) == name)
    bar = tabs.tabBar()
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(index).center())
    assert tabs.currentIndex() == index


def test_shortening_by_number_trims_keyframes(window, dialogs, monkeypatch, still):
    from fmx.model import Key

    import_image(window, monkeypatch, still)
    lane = next(n for n, t in enumerate(window.project.tracks) if t.clips)
    window.select(lane, 0)

    def keys(p):
        c = p.tracks[lane].clips[0]
        c.length = 90
        c.keys = [Key(10, 0, 0, 1, 1), Key(80, 40, 0, 2, 0.5)]

    assert window.edit(keys, (lane, 0))
    window.inspector.controls["length"].setValue(60)
    window.apply_clip("apply")
    c = window.project.tracks[lane].clips[0]
    assert not dialogs
    assert c.length == 60
    assert [k.frame for k in c.keys] == [10, 59]


def test_ui_keyframes_play_pause_and_preview_invalidation(window, dialogs, monkeypatch, still):
    w = window
    w.audio.setMuted(True)  # Exercise the real media player without device playback.
    import_image(w, monkeypatch, still)
    select_tab(w, "変形")
    scale = w.findChild(QDoubleSpinBox, "scale")
    opacity = w.findChild(QDoubleSpinBox, "opacity")
    head = w.findChild(QSpinBox, "frame")
    for pos, size, alpha in [(0, 0.6, 0.25), (60, 1, 0.95)]:
        head.setValue(pos)
        settle(w)
        scale.setValue(size)
        opacity.setValue(alpha)
        click(w, "setKey")
    assert [k.frame for k in w.current.keys] == [0, 60]
    head.setValue(30)
    settle(w)
    assert (scale.value(), opacity.value()) == pytest.approx((0.8, 0.6))
    assert w.screen.image.width() == 640
    assert 140 < w.screen.image.pixelColor(320, 180).red() < 180

    click(w, "home")
    click(w, "play")
    assert w.proxy and w.proxy.exists(), (dialogs, w.status.text())
    wait_until(lambda: w.player.isPlaying() and w.frame >= 3, timeout=10)
    click(w, "play")
    paused = w.frame
    assert not w.player.isPlaying()
    QTest.qWait(200)
    assert w.frame == paused
    assert "dBFS" in w.peak.text()
    assert int(probe(w.proxy)[0]["width"]) == 640
    click(w, "end")
    assert w.frame == 89
    # Consecutive seeks used to hang the native player on the second call.
    for pos in (60, 0, 75, 33, 64, 15):
        head.setValue(pos)
    settle(w)
    assert w.frame == 15
    assert 95 < w.screen.image.pixelColor(320, 180).red() < 145
    click(w, "play")
    wait_until(lambda: w.player.isPlaying() and w.frame >= 18, timeout=10)
    click(w, "play")
    assert not w.player.isPlaying()
    head.setValue(60)
    click(w, "removeKey")
    assert w.proxy is None
    assert [k.frame for k in w.current.keys] == [0]
    assert w.screen.image.pixelColor(320, 180).red() < 90

    select_tab(w, "色・音")
    w.findChild(QDoubleSpinBox, "saturation").setValue(0)
    click(w, "applyClip")
    assert w.current.saturation == 0
    click(w, "resetColor")
    click(w, "applyClip")
    assert w.current.saturation == 1
    assert not dialogs


@pytest.mark.parametrize("zoom", [0, 2])
def test_timeline_arrows_step_one_frame(window, zoom):
    click(window, "addText")
    window.findChild(QSlider, "zoom").setValue(zoom)
    timeline = window.timeline
    QTest.mouseClick(
        timeline.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(timeline.horizontal(10), 12)
    )
    assert QApplication.focusWidget() is timeline
    assert window.frame == 10
    for key, expected in ((Qt.Key.Key_Right, 11), (Qt.Key.Key_Left, 10), (Qt.Key.Key_Left, 9)):
        QTest.keyClick(timeline, key)
        assert window.frame == timeline.head == window.position.value() == expected
        assert timeline.horizontalScrollBar().value() == 0


def test_single_key_shortcuts_yield_to_typing(window, dialogs, monkeypatch, still):
    import_image(window, monkeypatch, still)
    lane = next(n for n, t in enumerate(window.project.tracks) if t.clips)
    window.select(lane, 0)
    window.audio.setMuted(True)
    window.timeline.setFocus()
    QTest.keyClick(window.timeline, Qt.Key.Key_Space)
    settle(window)
    wait_until(lambda: window.player.isPlaying() and window.frame >= 2, timeout=10)
    window.timeline.setFocus()
    QTest.keyClick(window.timeline, Qt.Key.Key_Space)
    assert not window.player.isPlaying()
    # Typing in a field keeps its keys.
    field = window.findChild(QSpinBox)
    field.setFocus()
    QTest.keyClick(field, Qt.Key.Key_Delete)
    assert window.project.tracks[lane].clips
    window.timeline.setFocus()
    QTest.keyClick(window.timeline, Qt.Key.Key_Delete)
    assert not window.project.tracks[lane].clips
    assert not dialogs


def test_space_plays_after_clicking_a_button_or_check_box(window, dialogs, monkeypatch, still):
    # Issue #29: a clicked button keeps focus, and Qt buttons press themselves on Space.
    # Real playback is covered above; counting calls here keeps the native player out of it.
    import_image(window, monkeypatch, still)
    lane = next(n for n, t in enumerate(window.project.tracks) if t.clips)
    window.select(lane, 0)
    plays = []
    monkeypatch.setattr(window, "play", lambda: plays.append(QApplication.focusWidget()))
    delete = window.findChild(QAbstractButton, "deleteClip")
    snap = window.snap
    snapping = snap.isChecked()
    targets = (delete, snap, window.findChild(QListWidget, "assets"))
    for widget in targets:
        widget.setFocus()
        QTest.keyClick(widget, Qt.Key.Key_Space)
    assert plays == list(targets)
    assert window.project.tracks[lane].clips, "Space pressed the delete button"
    assert snap.isChecked() == snapping, "Space toggled the snap check box"
    assert not dialogs


def test_ui_manage_tracks_zoom_and_retime(window):
    w = window
    click(w, "addTrack")
    assert len(w.project.tracks) == 7 and w.project.tracks[0].kind == "video"
    click(w, "trackDown")
    assert w.project.tracks[1].kind == "video"
    click(w, "trackUp")
    click(w, "removeTrack")
    assert len(w.project.tracks) == 6 and w.project.tracks[0].kind == "subtitle"
    click(w, "addText")
    assert w.current.length == 90
    zoom = w.findChild(QSlider, "zoom")
    before = w.timeline.zoom
    QTest.keyClick(zoom, Qt.Key.Key_Right)
    assert w.timeline.zoom > before
    fps = w.findChild(QComboBox, "fps")
    QTest.keyClick(fps, Qt.Key.Key_Home)
    settle(w)
    assert w.project.fps == 24 and w.current.length == 72
    click(w, "deleteClip")
    assert w.project.duration == 0


def test_sample_project(window, monkeypatch, tmp_path):
    w = window
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **kw: str(tmp_path))
    assert w.findChild(QAbstractButton, "demo") is None
    w.sample()  # Development fixture remains callable; no user-facing toolbar action.
    settle(w)
    assert w.project.duration == 900 and len(w.project.assets) == 4
    assert not w.screen.image.isNull() and w.current.text == "夕暮れの旅"
    assert w.path.parent.parent == tmp_path and w.path.is_file()
    assert w.project == w.saved


def test_edits_do_not_recheck_every_source(window, monkeypatch, still):
    from fmx import storage

    import_image(window, monkeypatch, still)
    checks = []
    real = storage.available
    monkeypatch.setattr(storage, "available", lambda path: checks.append(path) or real(path))
    lane = next(n for n, t in enumerate(window.project.tracks) if t.clips)
    for length in (40, 50, 60):
        window.edit(lambda p, n=length: setattr(p.tracks[lane].clips[0], "length", n))
    assert not checks
    still.rename(still.with_name("移動した.png"))
    window.list_assets(recheck=True)  # As when the window becomes active again.
    assert checks and "欠損" in window.findChild(QListWidget, "assets").item(0).text()


@pytest.mark.parametrize(
    ("option", "mode", "width", "height"),
    [("wideVideo", "通常の横動画  16:9", 1920, 1080), ("shortVideo", "ショート動画  9:16", 1080, 1920)],
)
def test_new_project_mode_save_reopen_and_mp4(window, monkeypatch, tmp_path, option, mode, width, height):
    w = window
    new_project(w, option)
    assert (w.project.width, w.project.height, w.project.fps) == (width, height, 30)
    assert w.mode.text() == mode and w.mode.isVisible()
    click(w, "addText")
    w.inspector.controls["length"].setValue(6)
    click(w, "applyClip")
    assert (w.screen.image.width(), w.screen.image.height()) == (width // 3, height // 3)
    path = tmp_path / "動画.fmx"
    choose(monkeypatch, "getSaveFileName", path)
    click(w, "saveAs")
    saved = deepcopy(w.project)
    new_project(w, "wideVideo" if option == "shortVideo" else "shortVideo")
    assert w.mode.text() != mode
    choose(monkeypatch, "getOpenFileName", path)
    click(w, "openProject")
    assert w.mode.text() == mode and w.project == saved and w.project.version == 1
    out = tmp_path / "動画.mp4"
    choose(monkeypatch, "getSaveFileName", out)
    click(w, "exportVideo")
    video, _ = probe(out)
    assert (video["width"], video["height"]) == (width, height)
    assert video["avg_frame_rate"] == "30/1" and int(video["nb_frames"]) == 6


def test_new_project_cancel_and_keep_changes(window, monkeypatch):
    w = window
    click(w, "addText")
    previous = w.project
    prompts = []
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args: prompts.append(args[2]) or QMessageBox.StandardButton.No
    )
    # The unsaved edit is settled first. A refusal never reaches the mode choice.
    monkeypatch.setattr(ui, "ModeDialog", lambda *_: pytest.fail("mode offered before the question"))
    click(w, "newProject")
    assert w.project is previous and w.current.text and len(prompts) == 1
    monkeypatch.undo()
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args: prompts.append(args[2]) or QMessageBox.StandardButton.Yes
    )
    new_project(w, "cancelMode")
    assert w.project is previous and w.history.past and len(prompts) == 2
    new_project(w, "shortVideo")
    assert w.project.height == 1920 and not w.project.duration and len(prompts) == 3


def test_mode_tracks_custom_settings_and_history(window):
    w = window
    new_project(w, "shortVideo")
    click(w, "addText")
    for combo, value, mode in (
        (w.fps, "24", "ショート動画  9:16"),
        (w.sizes, "720 × 1280", "ショート動画  9:16"),
        (w.sizes, "720 × 720", "正方形  1:1"),
        (w.sizes, "1280 × 720", "通常の横動画  16:9"),
    ):
        combo.setCurrentText(value)
        combo.activated.emit(combo.currentIndex())
        settle(w)
        assert w.mode.text() == mode and w.project.fps == 24 and w.project.duration == 72
    click(w, "undo")
    assert "正方形" in w.mode.text()
    click(w, "redo")
    assert "横動画" in w.mode.text()


def test_short_duration_is_advisory_even_for_export(window, monkeypatch, tmp_path):
    from fmx.model import Clip, Project

    w = window
    # Use a small, valid saved project to exercise the entire three-minute export.
    p = Project(width=90, height=160, fps=1)
    p.tracks[0].clips.append(Clip(text="旅", size=12, length=180))
    w.replace(p)
    w.select(0, 0)
    assert not w.short_notice.isVisible()
    w.inspector.controls["length"].setValue(181)
    click(w, "applyClip")
    assert w.short_notice.isVisible() and "3分" in w.short_notice.text()
    click(w, "undo")
    assert not w.short_notice.isVisible()
    click(w, "redo")
    assert w.short_notice.isVisible()
    out = tmp_path / "3分超.mp4"
    choose(monkeypatch, "getSaveFileName", out)
    click(w, "exportVideo")
    video, _ = probe(out)
    assert int(video["nb_frames"]) == 181 and float(video["duration"]) == 181
    assert w.project.duration == 181 and w.short_notice.isVisible()
    w.sizes.setCurrentText("1280 × 720")
    w.sizes.activated.emit(w.sizes.currentIndex())
    settle(w)
    assert w.project.duration == 181 and not w.short_notice.isVisible()
