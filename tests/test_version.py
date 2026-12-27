"""Only files that need the newer schema carry its number, and unknown numbers say so."""

import json

import pytest

from fmx import storage
from fmx.model import Asset, Clip, Credit, Project, Promotion

DIGEST = "ab" * 32


def with_image(tmp_path, **details):
    asset = Asset(str(tmp_path / "絵.png"), "image", 0, 32, 32, **details)
    return Project(assets=[asset])


def written(project, path):
    storage.save(project, path)
    return json.loads(path.read_bytes())


def test_plain_project_keeps_the_original_schema(tmp_path):
    p = with_image(tmp_path)
    p.tracks[0].clips.append(Clip(text="字幕"))
    raw = written(p, tmp_path / "plain.fmx")
    # The key order is part of the byte-for-byte compatibility with older builds.
    assert list(raw) == ["version", "width", "height", "fps", "background", "assets", "tracks"]
    assert list(raw["assets"][0]) == ["path", "kind", "duration", "width", "height", "audio"]
    assert raw["version"] == 1
    assert storage.load(tmp_path / "plain.fmx") == p


@pytest.mark.parametrize("feature", ["asset credit", "font credit", "promotion", "digest"])
def test_newer_feature_raises_only_the_file_version(tmp_path, feature):
    p = with_image(tmp_path)
    if feature == "asset credit":
        p.assets[0].credit = Credit(author="作者")
    elif feature == "font credit":
        p.font_credit = Credit(confirmed=True)
    elif feature == "promotion":
        p.promotion = Promotion("作品", "物語", "", "")
    else:
        p.assets[0].image_digest = DIGEST
    path = tmp_path / "new.fmx"
    assert written(p, path)["version"] == 2
    loaded = storage.load(path)
    assert loaded == p and loaded.version == 1
    # Removing the feature makes the file readable by older builds again.
    plain = with_image(tmp_path)
    storage.save(plain, path, overwrite=True)
    assert json.loads(path.read_bytes())["version"] == 1


def test_files_written_before_the_number_changed_still_open(tmp_path):
    p = with_image(tmp_path, credit=Credit(author="作者"))
    path = tmp_path / "between.fmx"
    raw = written(p, path)
    raw["version"] = 1
    path.write_text(json.dumps(raw), encoding="utf-8")
    assert storage.load(path) == p


def test_unknown_newer_version_asks_for_an_update(tmp_path):
    path = tmp_path / "future.fmx"
    raw = written(Project(), path)
    # A later schema will have fields that this build does not know.
    raw.update(version=storage.NEWEST + 1, markers=[])
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="新しい版.*更新してください"):
        storage.load(path)


@pytest.mark.parametrize("version", [0, -1, True, 2.0, "2", None])
def test_invalid_version_is_still_rejected(tmp_path, version):
    path = tmp_path / "invalid.fmx"
    raw = written(Project(), path)
    raw["version"] = version
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="未対応"):
        storage.load(path)
