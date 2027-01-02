"""A redirected, missing or protected Videos folder must never be created by the dialog."""

import os
import re
from pathlib import Path

import pytest
from PySide6.QtWidgets import QFileDialog

from fmx import export_path
from tests.media import probe
from tests.test_security_ui import editor  # noqa: F401
from tests.test_ui import click


def test_redirected_movies_is_used_for_project_and_mp4(editor, tmp_path, monkeypatch):  # noqa: F811
    folder = tmp_path / "移動したビデオ"
    folder.mkdir()
    manual = tmp_path / "別の場所.mp4"
    monkeypatch.setattr(export_path, "movies_folder", lambda: str(folder))
    prompts = []
    replies = iter(["", "", str(manual)])

    def choose(parent, title, initial, pattern, *, options):
        prompts.append(initial)
        return next(replies), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    click(editor, "saveAs")
    click(editor, "exportVideo")
    assert not manual.exists() and not list(folder.iterdir())
    click(editor, "exportVideo")
    assert Path(prompts[0]).parent == folder
    assert re.fullmatch(r"\d{6}_\d{4}_無題プロジェクト\.fmx", Path(prompts[0]).name)
    for proposal in prompts[1:]:
        assert Path(proposal).parent == folder
        assert re.fullmatch(r"\d{8}_\d{6}(_\d{3,})?\.mp4", Path(proposal).name)
    assert probe(manual)[0]["codec_name"] == "h264" and not list(folder.iterdir())
    assert editor.path is None


@pytest.mark.parametrize("reason", ["empty", "missing", "file", "denied", "lookup", "network", "link"])
def test_problem_falls_back_to_home(tmp_path, monkeypatch, reason):
    folder = tmp_path / "Videos"
    home = tmp_path / "Home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))

    def lookup():
        if reason == "lookup":
            raise OSError("unavailable")
        if reason == "network":
            return r"\\example.invalid\share\videos"
        return "" if reason == "empty" else str(folder)

    monkeypatch.setattr(export_path, "movies_folder", lookup)
    if reason == "file":
        folder.write_bytes(b"keep")
    if reason == "denied":
        folder.mkdir()
        monkeypatch.setattr(export_path, "accessible", lambda _, *, writing: not writing)
    if reason == "link":
        try:
            folder.symlink_to(home, target_is_directory=True)
        except OSError:
            pytest.skip("symlink not supported")
    if reason == "network":
        monkeypatch.setattr(
            export_path,
            "accessible",
            lambda *a, **kw: pytest.fail("network lookup") if kw["writing"] else True,
        )
    assert export_path.initial_folder() == home
    assert not list(home.iterdir())
    if reason == "file":
        assert folder.read_bytes() == b"keep"
    if reason == "missing":
        assert not folder.exists()


@pytest.mark.parametrize("denied", [False, True])
def test_no_safe_starting_directory(tmp_path, monkeypatch, denied):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "missing"))
    if denied:
        monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
        monkeypatch.setattr(export_path, "accessible", lambda _, *, writing: False)
    monkeypatch.setattr(export_path, "movies_folder", lambda: "")
    with pytest.raises(ValueError, match="ホーム"):
        export_path.initial_folder()
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(os.name != "nt", reason="Windows known folder and ACL APIs")
def test_windows_known_folder_on_runner(tmp_path):
    from PySide6.QtCore import QStandardPaths

    # Compare with Qt on the disposable CI profile. Redirection and missing directories
    # are simulated separately, without changing the runner's shell settings.
    name = export_path.movies_folder()
    assert name and Path(name).is_absolute()
    assert Path(name) == Path(
        QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MoviesLocation)
    )
    assert export_path.accessible(tmp_path, writing=True)
    assert export_path.accessible(tmp_path, writing=False)
    assert not list(tmp_path.iterdir())
