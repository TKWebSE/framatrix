"""A scratch folder that cannot be removed at once is retried later (issue #31)."""

import os
import shutil

import pytest

from fmx import storage


def test_locked_scratch_folder_is_retried(tmp_path, monkeypatch):
    real = shutil.rmtree

    def locked(path, ignore_errors=False, **kwargs):
        if ignore_errors:
            return
        raise PermissionError("locked by another process")

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "rmtree", locked)
        with storage._scratch(tmp_path) as folder:
            (folder / "result.mp4").write_bytes(b"partial")
        assert folder.exists()
        assert storage.sweep() == [folder]
    monkeypatch.setattr(shutil, "rmtree", real)
    assert storage.sweep() == []
    assert not folder.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows file attributes")
def test_scratch_folder_is_hidden_on_windows(tmp_path):
    with storage._scratch(tmp_path) as folder:
        assert os.stat(folder).st_file_attributes & 0x2
