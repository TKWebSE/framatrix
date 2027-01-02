"""Managed project creation and narration use only synthetic temporary folders."""

# Ruff F811: imported pytest fixtures are injected by parameter name.
# ruff: noqa: F811
from pathlib import Path
from threading import Event

import pytest
from PySide6.QtWidgets import QFileDialog, QMessageBox

from fmx import export_path, media, project_folder, storage
from fmx.model import Project
from fmx.modes import ModeDialog
from tests.test_ui import click, dialogs, new_project, settle, wait_until, window  # noqa: F401
from tests.test_voicevox_ui import audition, editor, engine, prepare  # noqa: F401


def test_new_project_folder_defaults_to_known_videos_and_browse(app, tmp_path, monkeypatch):
    videos = tmp_path / "Videos"
    videos.mkdir()
    alternative = tmp_path / "Other"
    alternative.mkdir()
    monkeypatch.setattr(export_path, "movies_folder", lambda: str(videos))
    dlg = ModeDialog(None)
    assert dlg.parent_folder.text() == str(videos)
    seen = []

    def browse(_parent, _title, selected, **_kw):
        seen.append(selected)
        return str(alternative)

    monkeypatch.setattr(QFileDialog, "getExistingDirectory", browse)
    dlg.browse()
    assert seen == [str(videos)] and dlg.parent_folder.text() == str(alternative)
    dlg.reject()
    assert not list(videos.iterdir()) and not list(alternative.iterdir())


def test_create_project_collision_preserves_existing(tmp_path):
    old = tmp_path / "demo"
    old.mkdir()
    sentinel = old / "project.fmx"
    sentinel.write_bytes(b"do not touch")
    path, revision = project_folder.create(tmp_path, "demo", Project(width=1080, height=1920))
    assert path.parent.name == "demo-002" and sentinel.read_bytes() == b"do not touch"
    assert storage.load_with_revision(path)[1].digest == revision.digest
    assert storage.load(path).height == 1920
    area = project_folder.for_project(path)
    assert area is not None
    for folder in project_folder.FOLDERS:
        assert area.directory(folder).is_dir()
    assert project_folder.for_project(sentinel) is None


@pytest.mark.parametrize("name", ["", "..", ".", "a/b", "a\\b", "CON", "COM1", "bad.", "bad ", "a:b"])
def test_name_rejects_reserved_or_escaped_name_without_writes(tmp_path, name):
    with pytest.raises(ValueError):
        project_folder.create(tmp_path, name, Project())
    assert not list(tmp_path.iterdir())


def test_managed_projects_keep_old_file_and_audio_on_collision_or_invalid_folder(tmp_path):
    path, _ = project_folder.create(tmp_path, "demo", Project())
    area = project_folder.for_project(path)
    first, owner = area.new_file("audio", ".wav", "narration")
    first.write_bytes(b"original")
    second, _ = area.new_file("audio", ".wav", "narration")
    assert first != second and not second.exists()
    old_dir = first.parent
    old_dir.rename(old_dir.with_name("original-audio"))
    old_dir.mkdir()
    with pytest.raises(ValueError):
        area.guard(first, owner)
    assert (old_dir.with_name("original-audio") / first.name).read_bytes() == b"original"


def test_marker_missing_or_invalid_never_upgrades_existing(tmp_path):
    path = tmp_path / "project.fmx"
    storage.save(Project(), path)
    assert project_folder.for_project(path) is None
    marker = tmp_path / project_folder.MARKER
    marker.write_bytes(b"bad")
    with pytest.raises(ValueError):
        project_folder.for_project(path)
    assert marker.read_bytes() == b"bad"


def test_copy_asset_keeps_source_and_existing_copy(tmp_path, still):
    project_path, _ = project_folder.create(tmp_path, "demo", Project())
    area = project_folder.for_project(project_path)
    original = still.read_bytes()
    first = project_folder.copy_asset(area, Project(), media.probe(still), Event())
    second = project_folder.copy_asset(area, Project(), media.probe(still), Event())
    a, b = Path(first.path), Path(second.path)
    assert a.parent == b.parent == project_path.parent / "assets/images"
    assert a != b and a.read_bytes() == b.read_bytes() == still.read_bytes() == original
    assert project_folder.copy_asset(area, Project(), first, Event()) == first


def test_new_real_ui_save_and_import_reference_or_copy(window, tmp_path, still, monkeypatch):
    new_project(window, "wideVideo")
    path = window.path
    area = project_folder.for_project(path)
    assert area is not None
    assert storage.load(path) == window.project == window.saved
    original = still.read_bytes()
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.No)
    window.import_paths([str(still)])
    settle(window)
    assert Path(window.project.assets[0].path) == still
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    window.import_paths([str(still)])
    settle(window)
    copied = Path(window.project.assets[1].path)
    assert copied.parent == area.directory("assets/images") and copied.read_bytes() == original
    click(window, "save")
    assert storage.load(path) == window.project
    click(window, "undo")
    assert still.read_bytes() == copied.read_bytes() == original


def test_managed_preview_no_file_confirmed_audio_no_dialog_and_unique(
    editor, engine, audition, tmp_path, monkeypatch
):
    path, revision = project_folder.create(tmp_path, "demo", editor.project)
    editor.replace(editor.project, path, revision)
    audio_folder = path.parent / "assets/audio"
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *_a, **_kw: pytest.fail("unexpected save dialog")
    )
    d = prepare(editor, engine)
    click(d, "playVoice", wait=False)
    wait_until(lambda: d.preview is not None)
    click(d, "stopVoice", wait=False)
    assert not list(audio_folder.iterdir()) and not editor.project.assets
    click(d, "generateVoice", wait=False)
    wait_until(lambda: editor.voice_dialog is None)
    settle(editor)
    first = Path(editor.project.assets[0].path)
    assert first.parent == audio_folder and first.read_bytes() == engine.wav
    engine.calls.clear()
    d = prepare(editor, engine)
    click(d, "generateVoice", wait=False)
    wait_until(lambda: editor.voice_dialog is None)
    settle(editor)
    second = Path(editor.project.assets[1].path)
    assert second.parent == audio_folder and second != first
    assert first.read_bytes() == second.read_bytes() == engine.wav
    click(editor, "save")
    assert storage.load(path) == editor.project
    click(editor, "undo")
    assert first.read_bytes() == second.read_bytes() == engine.wav
