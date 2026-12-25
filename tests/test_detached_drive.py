"""A project whose sources sit on a detached drive still opens, edits and saves (issue #2)."""

import os
import types

import pytest

from fmx import storage
from fmx.model import Asset, Clip, History, Project

DETACHED = "D:\\" if os.name == "nt" else "/mnt/detached-usb/"


def project_on_detached_drive():
    p = Project(width=160, height=90)
    p.assets.append(Asset(DETACHED + "素材.png", "image", 0, 320, 180))
    p.tracks[2].clips.append(Clip(asset=0, length=12))
    return p


@pytest.fixture
def detached(monkeypatch):
    """Make every path under DETACHED behave like a removed drive."""
    real = storage.check_drive

    def check_drive(path):
        if str(path).startswith(DETACHED):
            raise ValueError("ローカルドライブを指定してください")
        return real(path)

    monkeypatch.setattr(storage, "check_drive", check_drive)


def test_open_edit_and_save_with_detached_source(tmp_path, detached):
    project = tmp_path / "編集.fmx"
    storage.save(project_on_detached_drive(), project)
    p = storage.load(project)
    assert not storage.available(p.assets[0].path)  # Shown as missing, so it can be relinked.
    history = History(p)
    history.apply(lambda work: setattr(work.tracks[2].clips[0], "length", 20))
    storage.save(history.project, project, overwrite=True)
    assert storage.load(project).tracks[2].clips[0].length == 20


def test_destination_check_still_protects_sources(tmp_path):
    source = tmp_path / "source.png"
    source.write_bytes(b"x")
    alias = tmp_path / "alias.png"
    try:
        alias.symlink_to(source)
    except OSError:
        alias = None
    p = Project(width=160, height=90, assets=[Asset(str(source), "image", 0, 320, 180)])
    with pytest.raises(ValueError):
        storage._destination(p, source, ".png")
    if alias is not None:  # Linked sources are rejected before following the link.
        p.assets[0].path = str(alias)
        with pytest.raises(ValueError):
            storage._destination(p, source, ".png")


@pytest.mark.skipif(os.name != "nt", reason="Windows drive types")
def test_windows_drive_type_one_only_fails_when_opening_the_file(tmp_path, monkeypatch):
    import ctypes

    real = ctypes.windll.kernel32.GetDriveTypeW

    def drive_type(anchor):
        return 1 if anchor.upper().startswith(DETACHED[0]) else real(anchor)

    kernel32 = types.SimpleNamespace(GetDriveTypeW=drive_type)
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(kernel32=kernel32))
    if tmp_path.anchor.upper().startswith(DETACHED[0]):
        pytest.skip("Temporary folder is on the simulated drive")
    project = tmp_path / "編集.fmx"
    storage.save(project_on_detached_drive(), project)
    p = storage.load(project)
    assert not storage.available(p.assets[0].path)
    History(p).apply(lambda work: setattr(work.tracks[2].clips[0], "length", 20))
    with pytest.raises(ValueError, match="ローカルドライブ"):
        storage.local(p.assets[0].path)
