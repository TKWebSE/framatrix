"""New saves work where hard links are not supported, e.g. exFAT USB drives (issue #10)."""

import errno
import os

import pytest

from fmx.model import Clip, Project
from fmx.storage import load, save


@pytest.mark.parametrize("code", [errno.EPERM, errno.EOPNOTSUPP])
def test_new_save_without_hard_links(tmp_path, monkeypatch, code):
    def no_links(*_):
        raise OSError(code, "hard links not supported")

    monkeypatch.setattr(os, "link", no_links)
    p = Project()
    p.tracks[0].clips.append(Clip(text="字幕"))
    path = tmp_path / "usb.fmx"
    save(p, path)
    assert load(path) == p
    assert sorted(x.name for x in tmp_path.iterdir()) == ["usb.fmx"]
    with pytest.raises(FileExistsError):
        save(p, path)
