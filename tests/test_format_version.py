"""Format 2 only for files that use the newer fields; a newer file gets an actionable message."""

import json
from dataclasses import asdict, replace

import pytest

from fmx import storage
from fmx.model import Asset, Credit, Project, Promotion

PROMO = Promotion("作品", "ジャンル", "https://example.invalid/work", "")


def plain(tmp_path):
    return Project(assets=[Asset(str(tmp_path / "a.wav"), "audio", 1, audio=True)])


def original_bytes(p):
    """The schema before attribution existed, written the way format 1 has always been."""
    record = asdict(p)
    for key in ("font_credit", "promotion"):
        del record[key]
    for obj in record["assets"]:
        del obj["image_digest"], obj["credit"]
    return json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")


def test_plain_project_stays_byte_identical_format_1(tmp_path):
    p = plain(tmp_path)
    path = tmp_path / "plain.fmx"
    storage.save(p, path)
    assert path.read_bytes() == original_bytes(p)
    assert json.loads(path.read_bytes())["version"] == 1
    assert storage.load(path) == p


@pytest.mark.parametrize(
    "change",
    [
        lambda p: setattr(p, "font_credit", Credit(notice="書体")),
        lambda p: setattr(p.assets[0], "credit", Credit(notice="効果音")),
        lambda p: setattr(p, "promotion", PROMO),
    ],
)
def test_newer_fields_are_saved_as_format_2_and_read_back(tmp_path, change):
    p = plain(tmp_path)
    change(p)
    path = tmp_path / "new.fmx"
    storage.save(p, path)
    assert json.loads(path.read_bytes())["version"] == 2
    loaded = storage.load(path)
    assert loaded == p and loaded.version == 1  # Format is a file detail, not model state.
    # Removing the newer fields writes format 1 again, identical to the original schema.
    storage.save(Project(assets=[replace(a, credit=Credit()) for a in p.assets]), path, overwrite=True)
    assert path.read_bytes() == original_bytes(plain(tmp_path))


def test_image_digest_alone_needs_format_2(tmp_path):
    p = Project(assets=[Asset(str(tmp_path / "a.png"), "image", 0, 90, 90, image_digest="a" * 64)])
    path = tmp_path / "digest.fmx"
    storage.save(p, path)
    assert json.loads(path.read_bytes())["version"] == 2
    assert storage.load(path) == p


def test_format_1_with_newer_fields_still_opens(tmp_path):
    # Builds between #40 and format 2 wrote credits with version 1.
    p = plain(tmp_path)
    p.font_credit = Credit(notice="書体")
    path = tmp_path / "interim.fmx"
    doc = json.loads(storage.project_bytes(p))
    doc["version"] = 1
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    assert storage.load(path) == p


@pytest.mark.parametrize("extra", [{}, {"future_field": [1, 2]}])
def test_newer_format_names_the_reason(tmp_path, extra):
    doc = json.loads(storage.project_bytes(Project()))
    doc.update(version=3, **extra)
    path = tmp_path / "future.fmx"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError, match="新しい版の FRAMATRIX"):
        storage.load(path)


@pytest.mark.parametrize("version", [0, -1, "2", 2.0, True, None])
def test_bad_version_is_rejected(tmp_path, version):
    doc = json.loads(storage.project_bytes(Project()))
    doc["version"] = version
    path = tmp_path / "bad.fmx"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError) as error:
        storage.load(path)
    assert "新しい版" not in str(error.value)


def test_missing_version_is_rejected(tmp_path):
    doc = json.loads(storage.project_bytes(Project()))
    del doc["version"]
    path = tmp_path / "none.fmx"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError, match="不正"):
        storage.load(path)
