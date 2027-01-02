"""Managed project creation and narration use only synthetic temporary folders."""

# Ruff F811: imported pytest fixtures are injected by parameter name.
# ruff: noqa: F811
from pathlib import Path
from threading import Event

import pytest
from PySide6.QtWidgets import QFileDialog, QMessageBox

from fmx import export_path, media, project_folder, render, storage
from fmx.model import Clip, Project
from fmx.modes import ModeDialog
from tests.test_ui import choose, click, dialogs, new_project, settle, wait_until, window  # noqa: F401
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


def test_distinct_marker_ids_and_pinned_marker_exchange(tmp_path):
    path, _ = project_folder.create(tmp_path, "a", Project())
    other, _ = project_folder.create(tmp_path, "b", Project())
    area = project_folder.for_project(path)
    marker = path.parent / project_folder.MARKER
    assert marker.read_bytes() != (other.parent / project_folder.MARKER).read_bytes()
    old = marker.with_name("marker-original")
    marker.rename(old)
    marker.write_bytes(old.read_bytes())
    with pytest.raises(ValueError, match="変更"):
        area.check()


@pytest.mark.parametrize("which", ["root", "marker", "audio", "exports"])
def test_open_editor_does_not_reacquire_another_area(window, tmp_path, still, monkeypatch, dialogs, which):
    path, rev = project_folder.create(tmp_path, "a", Project())
    root = path.parent
    window.replace(Project(), path, rev)
    pinned = window.managed_area
    click(window, "addText")
    before = window.project
    if which == "root":
        other, _ = project_folder.create(tmp_path, "b", Project(width=720, height=1280))
        root.rename(tmp_path / "a-old")
        other.parent.rename(root)
    elif which == "marker":
        marker = root / project_folder.MARKER
        marker.rename(root / "marker-old")
    else:
        folder = root / ("exports" if which == "exports" else "assets/audio")
        folder.rename(folder.with_name(folder.name + "-old"))
        folder.mkdir()
    files_before = {x.relative_to(root): x.read_bytes() for x in root.rglob("*") if x.is_file()}
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_kw: pytest.fail("must refuse"))
    window.save()
    window.import_paths([str(still)])
    window.export()
    settle(window)
    assert len(dialogs) == 3 and all("変更" in msg for msg in dialogs)
    assert window.project == before and window.managed_area is pinned
    assert {x.relative_to(root): x.read_bytes() for x in root.rglob("*") if x.is_file()} == files_before


def test_voice_generation_after_managed_root_swap_never_prompts_or_sends(
    editor, engine, audition, tmp_path, monkeypatch
):
    path, rev = project_folder.create(tmp_path, "a", editor.project)
    editor.replace(editor.project, path, rev)
    d = prepare(editor, engine)
    root = path.parent
    other, _ = project_folder.create(tmp_path, "b", Project())
    root.rename(tmp_path / "a-old")
    other.parent.rename(root)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_kw: pytest.fail("must refuse"))
    click(d, "generateVoice", wait=False)
    assert d.job is None and "変更" in d.status.text()
    assert all(call[0] == "GET" for call in engine.calls)
    assert not list((root / "assets/audio").iterdir()) and not editor.project.assets


def test_voice_managed_marker_removed_during_synthesis_aborts_before_publish(editor, engine, tmp_path):
    path, rev = project_folder.create(tmp_path, "a", editor.project)
    editor.replace(editor.project, path, rev)
    d = prepare(editor, engine)
    engine.release.clear()
    click(d, "generateVoice", wait=False)
    wait_until(engine.entered.is_set)
    marker = path.parent / project_folder.MARKER
    marker.rename(marker.with_name("marker-old"))
    engine.release.set()
    wait_until(lambda: d.job is None)
    assert editor.voice_dialog is d and "変更" in d.status.text()
    assert not list((path.parent / "assets/audio").iterdir()) and not editor.project.assets


def test_managed_confirmed_voice_cancel_has_no_file(editor, engine, tmp_path):
    path, rev = project_folder.create(tmp_path, "a", editor.project)
    editor.replace(editor.project, path, rev)
    d = prepare(editor, engine)
    engine.release.clear()
    click(d, "generateVoice", wait=False)
    wait_until(engine.entered.is_set)
    d.reject()
    engine.release.set()
    wait_until(lambda: d.job is None)
    assert not list((path.parent / "assets/audio").iterdir()) and not editor.project.assets


def tiny_project():
    p = Project(width=640, height=360)
    p.tracks[0].clips = [Clip(text="Sample", length=6)]
    return p


def test_managed_export_uses_exports_directory_and_cancel_creates_no_file(window, tmp_path, monkeypatch):
    p = tiny_project()
    path, rev = project_folder.create(tmp_path, "a", p)
    window.replace(p, path, rev)
    folder = path.parent / "exports"
    proposals = []

    def cancel_dialog(_parent, _title, initial, _pattern, **_kw):
        proposals.append(Path(initial))
        return "", ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", cancel_dialog)
    click(window, "exportVideo")
    assert proposals[0].parent == folder and not list(folder.iterdir())
    out = folder / "test.mp4"
    choose(monkeypatch, "getSaveFileName", out)
    click(window, "exportVideo")
    assert media.inspect(out)["streams"][0]["codec_name"] == "h264"


@pytest.mark.parametrize("stage", ["dialog", "publish"])
def test_managed_export_rejects_child_exchange(window, tmp_path, monkeypatch, dialogs, stage):
    p = tiny_project()
    path, rev = project_folder.create(tmp_path, "a", p)
    window.replace(p, path, rev)
    folder = path.parent / "exports"
    renamed = path.parent / "exports-old"
    out = folder / "test.mp4"

    def swap():
        folder.rename(renamed)
        folder.mkdir()

    if stage == "dialog":

        def choose_and_swap(_parent, _title, initial, _pattern, **_kw):
            assert Path(initial).parent == folder
            swap()
            return str(out), ""

        monkeypatch.setattr(QFileDialog, "getSaveFileName", choose_and_swap)
    else:
        verify = render._verify

        def verify_then_swap(*args):
            verify(*args)
            swap()

        monkeypatch.setattr(render, "_verify", verify_then_swap)
        choose(monkeypatch, "getSaveFileName", out)
    click(window, "exportVideo")
    assert dialogs and "変更" in dialogs[-1]
    assert renamed.is_dir() and not out.exists() and not (renamed / "test.mp4").exists()


def test_save_as_explicitly_leaves_management_but_never_adopts_another_marker(
    window, tmp_path, monkeypatch, dialogs
):
    path, rev = project_folder.create(tmp_path, "a", Project())
    other, _ = project_folder.create(tmp_path, "b", Project(width=720, height=1280))
    before = other.read_bytes()
    window.replace(Project(), path, rev)
    pinned = window.managed_area
    click(window, "addText")
    choose(monkeypatch, "getSaveFileName", other)
    click(window, "saveAs")
    assert window.path == path and window.managed_area is pinned and other.read_bytes() == before
    assert dialogs and "別の管理プロジェクト" in dialogs[-1]
    standalone = tmp_path / "recover.fmx"
    choose(monkeypatch, "getSaveFileName", standalone)
    click(window, "saveAs")
    assert window.path == standalone and window.managed_area is None
    assert storage.load(standalone) == window.project and other.read_bytes() == before


def test_creation_rejects_parent_exchange_before_write(tmp_path, monkeypatch):
    parent = tmp_path / "Videos"
    parent.mkdir()
    moved = tmp_path / "Videos-old"
    save = storage.save

    def save_after_exchange(*args, **kwargs):
        parent.rename(moved)
        parent.mkdir()
        return save(*args, **kwargs)

    monkeypatch.setattr(storage, "save", save_after_exchange)
    with pytest.raises(ValueError, match="変更"):
        project_folder.create(parent, "a", Project())
    assert not list(parent.iterdir())
    assert not (moved / "a/project.fmx").exists() and not (moved / "a/.fmx-managed").exists()


@pytest.mark.parametrize("loss", ["rename", "marker", "replaced"])
def test_invalid_management_allows_only_explicit_new_standalone_recovery(
    window, tmp_path, monkeypatch, dialogs, still, loss
):
    path, rev = project_folder.create(tmp_path, "a", Project())
    window.replace(Project(), path, rev)
    pinned = window.managed_area
    source = path.parent / "assets/images" / "source.png"
    source.write_bytes(still.read_bytes())
    window.import_paths([str(source)])
    wait_until(lambda: window.job is None)
    click(window, "addText")
    edited = window.project
    old_data = path.read_bytes()
    source_data = source.read_bytes()
    root = path.parent
    old = root
    if loss == "marker":
        (root / project_folder.MARKER).rename(root / ".marker-backup")
    else:
        old = root.with_name("a-old")
        root.rename(old)
        if loss == "replaced":
            replacement, _ = project_folder.create(tmp_path, "a", Project(width=720, height=1280))
            replacement_data = replacement.read_bytes()

    click(window, "save")
    assert window.project is edited and window.saved != edited
    assert window.path == path and window.managed_area is pinned

    # Cancel leaves all in-memory and disk state unchanged.
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: ("", ""))
    click(window, "saveAs")
    assert window.path == path and window.managed_area is pinned and window.project is edited

    # Even after the original vanished, it is not an acceptable destination.
    choose(monkeypatch, "getSaveFileName", path)
    click(window, "saveAs")
    assert window.path == path and window.managed_area is pinned and window.project is edited

    # Reject a newly named file in a known managed location or its moved root.
    other, _ = project_folder.create(tmp_path, "b", Project())
    other_data = other.read_bytes()
    for target in (other, other.parent / "new.fmx", old / "new.fmx"):
        choose(monkeypatch, "getSaveFileName", target)
        click(window, "saveAs")
        assert window.path == path and window.managed_area is pinned and window.project is edited
        assert not (target.parent / "new.fmx").exists()

    existing = tmp_path / "existing.fmx"
    storage.save(Project(), existing)
    existing_data = existing.read_bytes()
    choose(monkeypatch, "getSaveFileName", existing)
    click(window, "saveAs")
    assert existing.read_bytes() == existing_data and window.path == path

    recovered = tmp_path / "rescued.fmx"
    choose(monkeypatch, "getSaveFileName", recovered)
    click(window, "saveAs")
    assert window.managed_area is None and window.path == recovered and window.saved is edited
    assert storage.load(recovered) == edited
    assert (old / path.name).read_bytes() == old_data
    assert (old / "assets/images/source.png").read_bytes() == source_data
    assert other.read_bytes() == other_data
    if loss == "replaced":
        assert replacement.read_bytes() == replacement_data
    assert "再リンク" in window.status.text()


def test_recovery_destination_identity_and_late_marker_are_rechecked(tmp_path):
    path, _ = project_folder.create(tmp_path, "a", Project())
    area = project_folder.for_project(path)
    path.parent.rename(tmp_path / "a-old")
    target = tmp_path / "dest"
    target.mkdir()
    result = target / "recover.fmx"
    guard = project_folder.recovery_guard(area, result)
    target.rename(tmp_path / "dest-old")
    target.mkdir()
    with pytest.raises(ValueError, match="変更"):
        storage.save(Project(), result, guard=guard)
    assert not result.exists()
    guard = project_folder.recovery_guard(area, result)
    (target / project_folder.MARKER).write_bytes(b"new owner")
    with pytest.raises(ValueError, match="別の管理"):
        storage.save(Project(), result, guard=guard)
    assert not result.exists()
