"""Exercise user entry point and real image pickers with synthetic local files."""

from pathlib import Path

from PySide6.QtCore import QRect, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QFileDialog

from fmx import export_path, project_folder, storage
from fmx.story_dialog import ProfileEditor, SceneEditor, StoryDialog
from tests.test_ui import choose, click, settle, wait_until

pytest_plugins = ["tests.test_ui", "tests.test_voicevox_ui"]


def synthetic(path, color):
    img = QImage(64, 80, QImage.Format.Format_ARGB32)
    img.fill(QColor(color))
    assert img.save(str(path))
    return path


def modal(parent, control, cls, action):
    errors = []

    def operate():
        dlg = QApplication.activeModalWidget()
        try:
            assert isinstance(dlg, cls)
            action(dlg)
        except BaseException as exc:
            errors.append(exc)
            if dlg is not None:
                dlg.reject()

    QTimer.singleShot(0, operate)
    click(parent, control, wait=False)
    if errors:
        raise errors[0]


def register(dialog, monkeypatch, name, path, voice_index=0):
    def fill(d):
        d.name.setText(name)
        d.persona.setPlainText("短編のキャラ")
        d.voice.setCurrentIndex(voice_index)
        if voice_index:
            assert not d.voice.itemIcon(voice_index).isNull()
        choose(monkeypatch, "getOpenFileName", path)
        click(d, "characterBaseImage", wait=False)
        assert not d.confirmed.isChecked()
        d.confirmed.setChecked(True)
        click(d, "saveCharacter", wait=False)

    modal(dialog, "newStoryCharacter", ProfileEditor, fill)


def add_scene(dialog, monkeypatch, actor, companion, bg=None):
    def fill(d):
        d.actor.setCurrentIndex(actor)
        d.companion.setCurrentIndex(companion)
        d.line.setPlainText("こんにちは。")
        d.seconds.setValue(2)
        if bg is not None:
            choose(monkeypatch, "getOpenFileName", bg)
            click(d, "storyBackground", wait=False)
            d.bg_rights.setChecked(True)
        click(d, "saveStoryScene", wait=False)

    modal(dialog, "newStoryScene", SceneEditor, fill)


def test_generic_short_story_from_main_window(window, monkeypatch, tmp_path, engine):
    a = synthetic(tmp_path / "A.png", "red")
    b = synthetic(tmp_path / "B.png", "blue")
    bg = synthetic(tmp_path / "BG.png", "green")
    managed_path, revision = project_folder.create(tmp_path, "original", window.project)
    original = managed_path.read_bytes()
    window.replace(window.project, managed_path, revision)
    managed = window.managed_area
    assert managed is not None
    marker = managed_path.parent / project_folder.MARKER
    original_marker = marker.read_bytes()
    click(window, "autoGenerate")
    manga = window.manga_dialog
    wait_until(lambda: manga.job is None)
    manga.template.setCurrentIndex(1)
    d = window.manga_dialog
    wait_until(lambda: d.job is None)
    assert isinstance(d, StoryDialog) and d.profile_list.count() == 0
    register(d, monkeypatch, "キャラA", a)
    register(d, monkeypatch, "キャラB", b)
    assert len(d.profiles) == 2
    ids = [p.id for p in d.profiles]
    d.profile_list.setCurrentRow(0)

    def rename(p):
        p.name.setText("キャラA改")
        click(p, "saveCharacter", wait=False)

    modal(d, "editStoryCharacter", ProfileEditor, rename)
    assert d.profiles[0].id == ids[0] and d.profiles[0].name == "キャラA改"
    d.tabs.setCurrentIndex(1)
    add_scene(d, monkeypatch, 0, 2, bg)
    add_scene(d, monkeypatch, 1, 0)
    assert d.scene_list.count() == 2 and not d.generate.isEnabled()
    d.confirmed.setChecked(True)
    assert d.generate.isEnabled()
    folder = tmp_path / "generated"
    folder.mkdir()
    videos = tmp_path / "Videos"
    videos.mkdir()
    monkeypatch.setattr(export_path, "initial_folder", lambda: videos)
    before = d.draft()
    calls = []
    monkeypatch.setattr(
        QFileDialog,
        "getExistingDirectory",
        lambda _owner, _title, initial, **kw: calls.append(initial) or "",
    )
    click(d, "generateStory", wait=False)
    assert calls == [str(videos)] and d.draft() == before and d.job is None
    assert not list(videos.iterdir()) and managed_path.read_bytes() == original
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **kw: str(folder))
    click(d, "generateStory", wait=False)
    wait_until(lambda: window.manga_dialog is None or d.job is None)
    assert window.manga_dialog is None, d.status.text()
    settle(window)
    assert window.path and folder in Path(window.path).parents
    assert storage.load(window.path) == window.project
    # Auto-generation remains a standalone output, not an implicit migration
    # or attachment to the previously open managed project.
    assert window.managed_area is None
    current_revision = storage.project_revision(window.path)
    assert window.file_revision.digest == current_revision.digest
    storage.unchanged(window.file_revision.stat, current_revision.stat)
    assert not (window.path.parent / project_folder.MARKER).exists()
    assert managed_path.read_bytes() == original and marker.read_bytes() == original_marker
    managed.check()
    assert set(p.id for p in window.story_profiles) == set(ids)
    assert {t.name for t in window.project.tracks} >= {
        "キャラ: キャラA改",
        "キャラ: キャラB",
        "字幕",
        "背景",
    }
    # Existing manga template is still the default and library survives reopening.
    click(window, "autoGenerate")
    assert window.manga_dialog.template.currentIndex() == 0
    wait_until(lambda: window.manga_dialog.job is None)
    window.manga_dialog.template.setCurrentIndex(1)
    wait_until(lambda: window.manga_dialog.job is None)
    assert len(window.manga_dialog.profiles) == 2
    window.manga_dialog.template.setCurrentIndex(0)
    wait_until(lambda: window.manga_dialog.job is None)
    assert window.manga_dialog.template.currentIndex() == 0
    window.manga_dialog.reject()


def test_narrated_story_ui_uses_selected_character_voice(window, monkeypatch, tmp_path, engine):
    a = synthetic(tmp_path / "A.png", "red")
    b = synthetic(tmp_path / "B.png", "blue")
    click(window, "autoGenerate")
    wait_until(lambda: window.manga_dialog.job is None)
    window.manga_dialog.template.setCurrentIndex(1)
    d = window.manga_dialog
    wait_until(lambda: d.job is None)
    assert d.voice_ready and len(d.voices) == 2
    assert all(c[0] == "GET" for c in engine.calls)
    register(d, monkeypatch, "キャラA", a, voice_index=1)
    register(d, monkeypatch, "キャラB", b, voice_index=2)
    assert [p.voice.key for p in d.profiles] == [13, 42]
    d.tabs.setCurrentIndex(1)
    add_scene(d, monkeypatch, 0, 0)
    add_scene(d, monkeypatch, 1, 0)
    d.silent.setChecked(False)
    d.confirmed.setChecked(True)
    folder = tmp_path / "narrated"
    folder.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **kw: str(folder))
    click(d, "generateStory", wait=False)
    wait_until(lambda: window.manga_dialog is None or d.job is None)
    assert window.manga_dialog is None, d.status.text()
    settle(window)
    queries = [params for _, path, params, _ in engine.calls if path == "/audio_query"]
    assert [p["speaker"] for p in queries] == [["13"], ["42"]]
    assert all(p["text"] == ["こんにちは。"] for p in queries)
    assert len([a for a in window.project.assets if a.kind == "audio"]) == 2


def test_long_multiline_credit_survives_library_editor(window, monkeypatch, tmp_path, engine):
    from dataclasses import replace

    from fmx import characters

    a = synthetic(tmp_path / "A.png", "red")
    click(window, "autoGenerate")
    wait_until(lambda: window.manga_dialog.job is None)
    window.manga_dialog.template.setCurrentIndex(1)
    d = window.manga_dialog
    wait_until(lambda: d.job is None)
    register(d, monkeypatch, "キャラA", a)
    notice = "前半" * 600 + "\n" + "後半" * 300
    profile = replace(d.profiles[0], notice=notice, confirmed=True)
    path = tmp_path / "library.json"
    characters.write_new(path, characters.library_bytes((profile,)))
    d.set_profiles(())
    choose(monkeypatch, "getOpenFileName", path)
    click(d, "openCharacterLibrary", wait=False)
    d.profile_list.setCurrentRow(0)

    def rename(p):
        assert p.notice.toPlainText() == notice
        p.name.setText("キャラ改")
        assert p.confirmed.isChecked()
        click(p, "saveCharacter", wait=False)

    modal(d, "editStoryCharacter", ProfileEditor, rename)
    assert d.profiles[0].notice == notice and d.profiles[0].confirmed

    def edit(p):
        p.notice.setPlainText(notice + "追加")
        assert not p.confirmed.isChecked()
        click(p, "saveCharacter", wait=False)

    d.profile_list.setCurrentRow(0)
    modal(d, "editStoryCharacter", ProfileEditor, edit)
    assert d.profiles[0].notice == notice + "追加" and not d.profiles[0].confirmed
    out = tmp_path / "library-new.json"
    choose(monkeypatch, "getSaveFileName", out)
    click(d, "saveCharacterLibrary", wait=False)
    assert characters.load_library(out) == d.profiles

    def too_long(p):
        p.notice.setPlainText("a" * 2001)
        click(p, "saveCharacter", wait=False)
        assert p.result_profile is None
        p.reject()

    d.profile_list.setCurrentRow(0)
    modal(d, "editStoryCharacter", ProfileEditor, too_long)
    assert characters.load_library(out) == d.profiles
    d.reject()


def test_story_landscape_selection_reuses_library_and_script(window, monkeypatch, tmp_path, engine):
    a = synthetic(tmp_path / "A.png", "#dd6633")
    b = synthetic(tmp_path / "B.png", "#4455cc")
    click(window, "autoGenerate")
    wait_until(lambda: window.manga_dialog.job is None)
    window.manga_dialog.template.setCurrentIndex(1)
    d = window.manga_dialog
    wait_until(lambda: d.job is None)
    assert d.direction.currentData() == "portrait"
    register(d, monkeypatch, "キャラA", a)
    register(d, monkeypatch, "キャラB", b)
    d.tabs.setCurrentIndex(1)
    add_scene(d, monkeypatch, 0, 2)
    d.confirmed.setChecked(True)
    before = d.draft()
    d.direction.setCurrentIndex(1)
    assert d.direction.currentData() == "landscape" and not d.confirmed.isChecked()
    assert d.draft() == before and len(d.profiles) == 2
    d.confirmed.setChecked(True)
    assert d.grab(QRect(0, 0, d.width(), 220)).save(str(tmp_path / "story-direction-ui.png"))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_a, **_kw: str(tmp_path))
    click(d, "generateStory", wait=False)
    wait_until(lambda: window.manga_dialog is None or d.job is None)
    assert window.manga_dialog is None, d.status.text()
    settle(window)
    assert (window.project.width, window.project.height) == (1920, 1080)
    assert storage.load(window.path) == window.project


def test_story_catalog_failure_stale_voice_and_retry_gate(window, monkeypatch, tmp_path, engine):
    actor = synthetic(tmp_path / "actor.png", "red")
    click(window, "autoGenerate")
    wait_until(lambda: window.manga_dialog.job is None)
    window.manga_dialog.template.setCurrentIndex(1)
    d = window.manga_dialog
    wait_until(lambda: d.job is None)
    register(d, monkeypatch, "キャラA", actor, voice_index=1)
    d.tabs.setCurrentIndex(1)
    add_scene(d, monkeypatch, 0, 0)
    d.silent.setChecked(False)
    d.confirmed.setChecked(True)
    assert d.voice_ready and d.generate.isEnabled()
    profiles, draft = d.profiles, d.draft()
    monkeypatch.setattr(
        QFileDialog,
        "getExistingDirectory",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("stale voice cannot choose destination")),
    )
    original = engine.manifest
    d.tabs.setCurrentIndex(0)
    engine.manifest = {}
    click(d, "storyLoadVoices", wait=False)
    wait_until(lambda: d.job is None)
    assert not d.voice_ready and not d.generate.isEnabled()
    d.create()
    d.silent.setChecked(True)
    assert d.generate.isEnabled()  # Silent authoring needs no current engine.
    d.silent.setChecked(False)
    assert not d.generate.isEnabled()

    engine.manifest = original
    original_style = engine.speakers[0]["styles"][0]["name"]
    engine.speakers[0]["styles"][0]["name"] = "異なるスタイル"
    click(d, "storyLoadVoices", wait=False)
    wait_until(lambda: d.job is None)
    assert d.voice_ready and not d.generate.isEnabled()
    assert "現在の一覧にありません" in d.status.text()
    d.create()
    assert d.profiles == profiles and d.draft() == draft and d.confirmed.isChecked()
    engine.speakers[0]["styles"][0]["name"] = original_style
    click(d, "storyLoadVoices", wait=False)
    wait_until(lambda: d.job is None)
    assert d.voice_ready and d.generate.isEnabled()
    assert d.profiles == profiles and d.draft() == draft
    assert all(call[0] == "GET" for call in engine.calls)
    d.reject()
