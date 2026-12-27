"""A scratch folder that cannot be removed at once is retried later (issue #31)."""

import os
from pathlib import Path

import pytest

from fmx import storage
from fmx.model import Asset, Project


@pytest.fixture
def leftover(tmp_path, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", locked)
        patch.setattr(storage.time, "sleep", lambda _: None)
        with storage._scratch(tmp_path) as folder:
            with storage.scratch_writer(folder / "result.mp4") as stream:
                stream.write(b"partial")
        assert folder.exists()
        assert storage.sweep() == [folder]
    yield folder
    storage.sweep()


def test_locked_scratch_folder_is_retried(leftover):
    assert storage.sweep() == []
    assert not leftover.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows file attributes")
def test_scratch_folder_is_hidden_on_windows(tmp_path):
    with storage._scratch(tmp_path) as folder:
        assert os.stat(folder).st_file_attributes & 0x2


def test_next_save_protects_new_source_in_locked_folder(tmp_path, leftover, still):
    source = leftover / "original.png"
    source.write_bytes(still.read_bytes())
    project = Project(assets=[Asset(str(source), "image", 0, 320, 180)])
    target = tmp_path / "project.fmx"
    storage.save(project, target)
    assert storage.load(target) == project
    assert source.read_bytes() == still.read_bytes()
    assert not (leftover / "result.mp4").exists()


@pytest.mark.parametrize("case", ["replaced", "edited", "folder", "source", "destination"])
def test_sweep_abandons_reused_paths(leftover, tmp_path, case):
    item = leftover / "result.mp4"
    if case == "folder":
        leftover.rename(tmp_path / "moved")
        leftover.mkdir()
    if case == "replaced":
        item.rename(tmp_path / "old")
    if case in ("replaced", "edited", "folder"):
        item.write_bytes(b"private file")
    if case == "source":
        project = Project(assets=[Asset(str(item), "video", 2, 320, 180)])
        storage.save(project, tmp_path / "work.fmx")
    if case == "destination":
        with pytest.raises(FileExistsError), storage.output(Project(), item, ".mp4", False):
            pytest.fail("existing destination was deleted")
    assert storage.sweep() == []
    assert item.read_bytes() == (b"partial" if case in ("source", "destination") else b"private file")


def test_new_files_and_subdirectories_are_never_swept(leftover):
    extra = leftover / "frame-01.png"
    extra.write_bytes(b"original")
    nested = leftover / "other"
    nested.mkdir()
    (nested / "original").touch()
    assert storage.sweep() == []
    assert extra.read_bytes() == b"original"
    assert (nested / "original").is_file()


def test_unregistered_frame_before_initial_cleanup_is_not_owned(tmp_path, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(storage.time, "sleep", lambda _: None)
        with storage._scratch(tmp_path) as folder:
            foreign = folder / "frame-88.png"
            foreign.write_bytes(b"original")
            with storage.scratch_writer(folder / "frame-01.png") as stream:
                stream.write(b"temporary")
            patch.setattr(Path, "unlink", locked)
    assert storage.sweep() == []
    assert foreign.read_bytes() == b"original"
    assert not (folder / "frame-01.png").exists()


def locked(path):
    raise PermissionError("locked")


def test_own_ffmpeg_output_that_grows_after_cancel_is_removed(tmp_path, monkeypatch):
    # On Windows a killed FFmpeg's output can still grow after the process was reaped.
    with (
        pytest.raises(RuntimeError),
        storage.output(Project(), tmp_path / "out.mp4", ".mp4", False) as partial,
    ):
        partial.write_bytes(b"x" * 48)  # Stands in for FFmpeg's own -n output.
        folder = partial.parent
        real = storage._record_temporary

        def record_then_grow(path, initial=None, external=False):
            real(path, initial, external)
            with path.open("ab") as late:
                late.write(b"y" * 900)

        monkeypatch.setattr(storage, "_record_temporary", record_then_grow)
        raise RuntimeError("cancelled")
    assert not folder.exists()
    assert storage.sweep() == []


def test_edited_ffmpeg_output_in_leftover_is_kept(tmp_path, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", locked)
        patch.setattr(storage.time, "sleep", lambda _: None)
        with (
            pytest.raises(RuntimeError),
            storage.output(Project(), tmp_path / "out.mp4", ".mp4", False) as partial,
        ):
            partial.write_bytes(b"partial")
            folder = partial.parent
            raise RuntimeError("cancelled")
        assert storage.sweep() == [folder]
    with partial.open("ab") as edit:
        edit.write(b" and the user's own edit")
    assert storage.sweep() == []
    assert partial.read_bytes() == b"partial and the user's own edit"


def test_pending_delete_folder_is_retried(tmp_path, monkeypatch):
    real = Path.rmdir
    calls = []

    def pending(path):
        calls.append(path)
        if len(calls) == 1:
            raise OSError(storage.errno.ENOTEMPTY, "directory not empty")
        real(path)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rmdir", pending)
        patch.setattr(storage.time, "sleep", lambda _: None)
        with storage._scratch(tmp_path) as folder:
            with storage.scratch_writer(folder / "frame-01.png") as stream:
                stream.write(b"temporary")
        storage.sweep()
    assert not folder.exists()
