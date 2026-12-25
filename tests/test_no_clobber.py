"""Check publication of new projects or videos when hard links are unavailable."""

import errno
import os
import sys
from pathlib import Path

import pytest

from fmx import storage
from fmx.model import Clip, Project

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Windows already uses exclusive os.rename")


def no_links(*_):
    raise OSError(errno.EOPNOTSUPP, "hard links not supported")


@pytest.mark.parametrize("fail_commit", [False, True])
def test_no_unowned_placeholder_is_replaced_or_deleted(tmp_path, monkeypatch, fail_commit):
    """Model another local save taking the name immediately after reservation closes."""
    target = tmp_path / "作品.fmx"
    other = tmp_path / "別の空ファイル"
    other.touch()
    original = other.stat()
    real_open, real_close, real_replace = os.open, os.close, os.replace
    reservation = None
    changed = False

    def observe_open(path, flags, *args, **kwargs):
        nonlocal reservation
        fd = real_open(path, flags, *args, **kwargs)
        if Path(path) == target and flags & os.O_EXCL:
            reservation = fd
        return fd

    def on_close(fd):
        nonlocal reservation, changed
        real_close(fd)
        if fd == reservation:
            reservation = None
            real_replace(other, target)
            changed = True

    def on_replace(src, dst):
        if fail_commit and dst == target:
            raise PermissionError("simulated failure")
        return real_replace(src, dst)

    project = Project()
    project.tracks[0].clips.append(Clip(text="字幕"))
    with monkeypatch.context() as patch:
        patch.setattr(os, "link", no_links)
        patch.setattr(os, "open", observe_open)
        patch.setattr(os, "close", on_close)
        patch.setattr(os, "replace", on_replace)
        try:
            storage.save(project, target)
        except (OSError, ValueError):
            assert changed
    if changed:
        assert target.exists(), "cleanup removed the other file"
        assert os.path.samestat(original, target.stat()), "commit overwrote the other file"
    else:
        assert storage.load(target) == project
        assert os.path.samestat(original, other.stat())
    assert not list(tmp_path.glob(".fmx-*"))


@pytest.mark.parametrize("data", [b"", b"existing"])
def test_other_writer_wins_before_fallback(tmp_path, monkeypatch, data):
    target = tmp_path / "同名.mp4"

    def create_between_attempts(src, dst):
        assert dst == target
        target.write_bytes(data)
        no_links()

    monkeypatch.setattr(os, "link", create_between_attempts)
    with pytest.raises(FileExistsError), storage.output(Project(), target, ".mp4", False) as partial:
        partial.write_bytes(b"new video")
    assert target.read_bytes() == data
    assert list(tmp_path.iterdir()) == [target]


def test_no_atomic_operation_does_not_publish(tmp_path, monkeypatch):
    target = tmp_path / "中止.fmx"
    monkeypatch.setattr(os, "link", no_links)
    monkeypatch.setattr(sys, "platform", "no_atomic_rename")
    with pytest.raises(OSError, match="安全な新規保存"):
        storage.save(Project(), target)
    assert not list(tmp_path.iterdir())
