"""File drops on material selectors use the picker validation and preserve original bytes."""

from PySide6.QtCore import QMimeData, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent

from fmx.background_audio import Background, Settings
from fmx.story_dialog import ProfileEditor, SceneEditor
from tests.test_drop import COPY, MOVE, files, send
from tests.test_srt import SOURCE, open_srt
from tests.test_ui import button, click

pytest_plugins = ["tests.test_ui"]


def drop(w, target, path, success=True):
    mime = files(path)
    original = target.styleSheet()
    enter = send(w, QDragEnterEvent, mime, target=target)
    assert enter.isAccepted() and enter.dropAction() == COPY and original != target.styleSheet()
    result = send(w, QDropEvent, mime, target=target)
    assert result.isAccepted() == success
    assert target.styleSheet() == original
    if success:
        assert result.dropAction() == COPY


def test_still_copy_and_validation(window, still, tmp_path):
    before = still.read_bytes()
    click(window, "scene")
    d = window.scene_dialog
    drop(window, d.pick, still)
    previous = d.still
    assert previous and not d.text.acceptDrops()
    remote = QMimeData()
    remote.setUrls([QUrl("https://example.invalid/a.png")])
    for mime, actions in [
        (remote, COPY),
        (files(still, still), COPY),
        (files(still), MOVE),
        (files(tmp_path / "p.exe"), COPY),
    ]:
        assert not send(window, QDragEnterEvent, mime, actions, target=d.pick).isAccepted()
    bad = tmp_path / "invalid.png"
    bad.write_bytes(b"bad")
    drop(window, d.pick, bad, False)
    assert d.still is previous and still.read_bytes() == before
    d.reject()


def test_characters_and_background(window, still):
    d = ProfileEditor(window, None, ())
    d.show()
    drop(window, button(d, "characterBaseImage"), still)
    d.rights = True
    d.variant.setText("笑顔")
    drop(window, button(d, "characterVariantImage"), still)
    assert [r.expression for r in d.images] == ["標準", "笑顔"] and not d.rights
    d.reject()
    window.profiles = []
    scene = SceneEditor(window, None)
    scene.show()
    drop(window, button(scene, "storyBackground"), still)
    assert scene.background.path == str(still) and not scene.bg_confirmed
    scene.reject()


def test_bgm_and_subtitles(window, noise, tmp_path):
    dlg = Settings(window, Background())
    dlg.show()
    drop(window, dlg.choose, noise[0])
    assert dlg.path == str(noise[0]) and dlg.player is None
    dlg.reject()
    path = tmp_path / "テスト.srt"
    path.write_bytes(SOURCE.encode("utf-8-sig"))
    d = open_srt(window)
    drop(window, d.pick, path)
    original = d.view.toPlainText()
    bad = tmp_path / "empty.srt"
    bad.write_bytes(b"")
    drop(window, d.pick, bad, False)
    assert "海を見に" in original == d.view.toPlainText() and not window.project.duration
    d.reject()
