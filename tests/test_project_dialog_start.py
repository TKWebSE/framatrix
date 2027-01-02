"""Project Save/Open start at Videos, never the process working folder."""

from pathlib import Path

import pytest
from PySide6.QtWidgets import QFileDialog, QMessageBox

from fmx import export_path, project_folder, storage
from fmx.model import Project
from tests.test_ui import click, dialogs, window  # noqa: F401

# ruff: noqa: F811


def setup_folders(tmp_path, monkeypatch):
    videos = tmp_path / "リダイレクトした ビデオ"
    home = tmp_path / "安全なホーム"
    workdir = tmp_path / "D開発フォルダ"
    for folder in (videos, home, workdir):
        folder.mkdir()
    monkeypatch.setattr(export_path, "movies_folder", lambda: str(videos))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.chdir(workdir)
    return videos, home, workdir


def choose(monkeypatch, results):
    seen = []
    answers = iter(results)

    def dialog(parent, title, initial, pattern, *, options):
        # Exercise Qt's real directory initialization (without a native popup).
        picker = QFileDialog(parent, title, initial, pattern)
        picker.setOption(QFileDialog.Option.DontUseNativeDialog)
        initial_path = Path(initial)
        folder = initial_path.parent if initial_path.suffix == ".fmx" else initial_path
        assert Path(picker.directory().absolutePath()) == folder
        assert options & QFileDialog.Option.DontResolveSymlinks
        if initial_path.suffix == ".fmx":
            assert [Path(name) for name in picker.selectedFiles()] == [initial_path]
        seen.append((title, folder))
        picker.deleteLater()
        return str(next(answers)), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", dialog)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", dialog)
    return seen


def test_first_save_save_as_and_open_start_in_redirected_videos(window, tmp_path, monkeypatch):
    videos, home, workdir = setup_folders(tmp_path, monkeypatch)
    seen = choose(monkeypatch, ["", "", ""])
    p = window.project
    for name in ("save", "saveAs", "openProject"):
        click(window, name)
    assert [folder for _, folder in seen] == [videos] * 3
    assert window.path is None and window.project is p and window.saved is p
    assert not list(videos.iterdir()) and not list(home.iterdir()) and not list(workdir.iterdir())


@pytest.mark.parametrize("reason", ["missing", "file", "network", "link", "acl"])
def test_unsafe_or_unavailable_videos_uses_home_for_both(window, tmp_path, monkeypatch, reason):
    videos, home, workdir = setup_folders(tmp_path, monkeypatch)
    videos.rmdir()
    if reason == "file":
        videos.write_text("keep")
    if reason == "network":
        monkeypatch.setattr(export_path, "movies_folder", lambda: r"\\example.invalid\share\Videos")
    if reason == "link":
        try:
            videos.symlink_to(home, target_is_directory=True)
        except OSError:
            pytest.skip("symlink unavailable")
    if reason == "acl":
        videos.mkdir()
        real = export_path.accessible
        monkeypatch.setattr(
            export_path, "accessible", lambda p, writing: p != videos and real(p, writing=writing)
        )
    seen = choose(monkeypatch, ["", ""])
    click(window, "save")
    click(window, "openProject")
    assert [folder for _, folder in seen] == [home, home]
    assert not list(home.iterdir()) and not list(workdir.iterdir())
    if reason == "file":
        assert videos.read_text() == "keep"


def test_read_only_videos_allowed_for_open_but_not_initial_save(window, tmp_path, monkeypatch):
    videos, home, _ = setup_folders(tmp_path, monkeypatch)
    real = export_path.accessible
    monkeypatch.setattr(
        export_path,
        "accessible",
        lambda p, writing: (p != videos or not writing) and real(p, writing=writing),
    )
    seen = choose(monkeypatch, ["", ""])
    click(window, "save")
    click(window, "openProject")
    assert [folder for _, folder in seen] == [home, videos]


def test_manual_folder_choice_persists_for_existing_project(window, tmp_path, monkeypatch):
    videos, _, workdir = setup_folders(tmp_path, monkeypatch)
    target = workdir / "chosen.fmx"
    other = videos / "different.fmx"
    seen = choose(monkeypatch, [target, "", "", other])
    click(window, "addText")
    click(window, "save")
    assert window.path == target and storage.load(target) == window.project
    click(window, "addText")
    click(window, "save")  # No dialog for normal save.
    assert len(seen) == 1 and storage.load(target) == window.project
    before = target.read_bytes()
    click(window, "saveAs")  # Cancel.
    click(window, "openProject")  # Cancel.
    click(window, "saveAs")  # Explicit different location.
    assert [folder for _, folder in seen] == [videos, workdir, workdir, workdir]
    assert window.path == other and target.read_bytes() == before
    assert storage.load(other) == window.project


def test_managed_and_invalid_management_initial_folder_behavior(window, tmp_path, monkeypatch):
    videos, _, workdir = setup_folders(tmp_path, monkeypatch)
    path, revision = project_folder.create(workdir, "managed", Project())
    window.replace(Project(), path, revision)
    area = window.managed_area
    seen = choose(monkeypatch, ["", "", workdir / "recover.fmx"])
    click(window, "addText")
    click(window, "save")
    assert not seen and window.managed_area is area and storage.load(path) == window.project
    click(window, "saveAs")
    assert seen[-1][1] == path.parent
    (path.parent / project_folder.MARKER).rename(path.parent / "marker-backup")
    click(window, "addText")
    before = path.read_bytes()
    click(window, "save")
    assert len(seen) == 1 and window.managed_area is area and path.read_bytes() == before
    click(window, "saveAs")
    assert window.managed_area is area and window.path == path and seen[-1][1] == videos
    click(window, "saveAs")
    assert seen[-1][1] == videos and window.managed_area is None
    assert path.read_bytes() == before and storage.load(window.path) == window.project


def test_invalid_or_cancelled_open_does_not_replace_work(window, tmp_path, monkeypatch, dialogs):
    videos, _, _ = setup_folders(tmp_path, monkeypatch)
    invalid = videos / "bad.fmx"
    invalid.write_bytes(b"not project")
    seen = choose(monkeypatch, ["", invalid])
    click(window, "addText")
    edited = window.project
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    click(window, "openProject")
    assert not seen and window.project is edited
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    click(window, "openProject")
    click(window, "openProject")
    assert [folder for _, folder in seen] == [videos, videos] and dialogs
    assert window.project is edited and window.path is None and invalid.read_bytes() == b"not project"


def test_actual_non_windows_qstandardpaths_resolution(tmp_path, monkeypatch):
    import os

    from PySide6.QtCore import QStandardPaths

    if os.name == "nt":
        pytest.skip("Qt MoviesLocation fallback used outside Windows")
    monkeypatch.setattr(QStandardPaths, "writableLocation", lambda location: str(tmp_path))
    assert export_path.movies_folder() == str(tmp_path)
    assert project_folder.dialog_start(writing=True) == tmp_path
    assert project_folder.dialog_start(writing=False) == tmp_path


def test_missing_current_and_no_safe_folder_does_not_fall_back_to_cwd(
    window, tmp_path, monkeypatch, dialogs
):
    videos, home, workdir = setup_folders(tmp_path, monkeypatch)
    current = tmp_path / "old"
    current.mkdir()
    path = current / "file.fmx"
    revision = storage.save(Project(), path)
    window.replace(Project(), path, revision)
    current.rename(tmp_path / "old-renamed")
    seen = choose(monkeypatch, ["", ""])
    click(window, "saveAs")
    click(window, "openProject")
    assert [folder for _, folder in seen] == [videos, videos]
    videos.rmdir()
    home.rmdir()
    click(window, "saveAs")
    click(window, "openProject")
    assert len(seen) == 2 and "ホーム" in dialogs[-1]
    assert window.path == path and window.project == Project() and not list(workdir.iterdir())
