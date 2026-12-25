"""Protect existing files without looking through an untrusted project's source links."""

import json
import os
from dataclasses import asdict
from pathlib import Path

import pytest

from fmx import storage
from fmx.model import Asset, Project


@pytest.mark.parametrize("suffix", [".fmx", ".mp4"])
@pytest.mark.parametrize("kind", ["file_link", "parent_link", "mock_junction"])
def test_overwrite_never_stats_through_source_link(tmp_path, monkeypatch, suffix, kind):
    # Every target and every link is local. No share or network mount is needed.
    real = tmp_path / "real"
    real.mkdir()
    media = real / "image.png"
    media.write_bytes(b"media")
    target_info = media.stat()
    alias = tmp_path / "alias"
    try:
        if kind == "file_link":
            source = tmp_path / "alias.png"
            source.symlink_to(media)
        elif kind == "parent_link":
            alias.symlink_to(real, target_is_directory=True)
            source = alias / media.name
        else:
            # Simulate a Windows junction even if local symlink privileges are unavailable.
            source = media
            original = Path.is_junction
            monkeypatch.setattr(Path, "is_junction", lambda self: self == real or original(self))
    except OSError as exc:
        pytest.skip(f"Cannot create local link: {exc}")

    document = tmp_path / "edit.fmx"
    p = Project(assets=[Asset(str(source), "image", 0, 320, 180)])
    document.write_text(json.dumps(asdict(p)), encoding="utf-8")
    output = document.with_suffix(suffix)
    if suffix == ".mp4":
        output.write_bytes(b"existing export")
    before = output.read_bytes()

    # Observe real stat results, not just an attempted call. lstat on a link is safe.
    hits = []
    original_stat = Path.stat

    def observe(path, *, follow_symlinks=True):
        result = original_stat(path, follow_symlinks=follow_symlinks)
        if path == source and follow_symlinks and os.path.samestat(result, target_info):
            hits.append(path.name)
        return result

    monkeypatch.setattr(Path, "stat", observe)
    loaded = storage.load(document)
    assert not storage.available(source)
    assert not hits, "loading the project followed its source link"
    refused = False
    try:
        if suffix == ".fmx":
            storage.save(loaded, output, overwrite=True)
        else:
            with storage.output(loaded, output, ".mp4", overwrite=True) as partial:
                partial.write_bytes(b"new export")
    except ValueError:
        refused = True
    assert not hits, f"stat reached the source target {len(hits)} times during overwrite"
    assert refused and output.read_bytes() == before
    assert media.read_bytes() == b"media"


def test_unknown_local_source_identity_does_not_authorize_overwrite(tmp_path, monkeypatch):
    source = tmp_path / "original.png"
    source.write_bytes(b"protected")
    output = tmp_path / "existing.fmx"
    output.write_bytes(b"prior contents")
    p = Project(assets=[Asset(str(source), "image", 0, 320, 180)])
    original_stat = Path.stat

    def denied(path, *, follow_symlinks=True):
        if path == source and follow_symlinks:
            raise PermissionError("identity check denied")
        return original_stat(path, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "stat", denied)
    with pytest.raises((PermissionError, ValueError)):
        storage.save(p, output, overwrite=True)
    assert output.read_bytes() == b"prior contents"
    assert source.read_bytes() == b"protected"


def test_missing_local_source_still_allows_project_save(tmp_path):
    source = tmp_path / "missing.png"
    output = tmp_path / "existing.fmx"
    p = Project(assets=[Asset(str(source), "image", 0, 320, 180)])
    storage.save(p, output)
    p.background = "#ffffff"
    storage.save(p, output, overwrite=True)
    assert storage.load(output) == p
    assert not source.exists()
