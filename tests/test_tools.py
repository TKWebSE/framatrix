"""Finding FFmpeg on PATH, and saying why it was not found (issue #12)."""

import os

import pytest

from fmx import media

NAME = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"


def link(target, alias, directory=False):
    try:
        alias.symlink_to(target, target_is_directory=directory)
    except OSError as error:
        pytest.skip(f"Cannot create symlink: {error}")


@pytest.fixture
def real_tool(tmp_path):
    folder = tmp_path / "real bin"
    folder.mkdir()
    tool = folder / NAME
    tool.write_text("tool", encoding="ascii")
    tool.chmod(0o700)
    return tool


def test_linked_executable_is_named_in_the_error(tmp_path, real_tool, monkeypatch):
    links = tmp_path / "Links"
    links.mkdir()
    link(real_tool, links / NAME)
    monkeypatch.setenv("PATH", str(links))
    with pytest.raises(RuntimeError, match="リンク") as error:
        media.executable("ffmpeg")
    assert str(links / NAME) in str(error.value)
    assert "bin フォルダ" in str(error.value)


def test_linked_folder_is_named_but_not_followed(tmp_path, real_tool, monkeypatch):
    alias = tmp_path / "alias bin"
    link(real_tool.parent, alias, directory=True)
    monkeypatch.setenv("PATH", str(alias))
    with pytest.raises(RuntimeError, match="リンク") as error:
        media.executable("ffmpeg")
    assert str(alias) in str(error.value)


def test_real_folder_after_a_link_still_wins(tmp_path, real_tool, monkeypatch):
    links = tmp_path / "Links"
    links.mkdir()
    link(real_tool, links / NAME)
    monkeypatch.setenv("PATH", os.pathsep.join([str(links), str(real_tool.parent)]))
    assert media.executable("ffmpeg") == str(real_tool)


def test_missing_tool_explains_path(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(RuntimeError, match="bin フォルダ"):
        media.executable("ffmpeg")
