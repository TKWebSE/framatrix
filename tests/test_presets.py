"""Template presets (#144): validation, name conflicts and non-destructive storage."""

from dataclasses import replace

import pytest

from fmx import characters, presets


def manga(name="縦の漫画紹介", **changes):
    preset = presets.Preset(
        presets.identifier(),
        name,
        "manga",
        voice=characters.Voice("話者A", "ノーマル", 3),
        speed=1.1,
        character_id=characters.identifier(),
    )
    return replace(preset, **changes)


CONTENT = {
    "title": "作品",
    "genre": "",
    "lines": ["一", "二", "三", "四", "五"],
    "work_url": "https://example.com/work",
    "referral": "",
}


def test_roundtrip_and_template_filter(tmp_path):
    path = tmp_path / "presets.json"
    story = presets.Preset(presets.identifier(), "物語の型", "story", content={"title": "題", "theme": ""})
    saved = presets.save((manga(content=CONTENT), story), path)
    assert presets.load(path) == saved
    assert [p.name for p in presets.for_template(saved, "manga")] == ["縦の漫画紹介"]
    assert presets.load(tmp_path / "missing.json") == ()


def test_names_rename_duplicate_delete():
    first = manga()
    library = presets.put((), first)
    with pytest.raises(ValueError, match="既に"):
        presets.put(library, manga())
    # The same name is fine for another template.
    library = presets.put(library, presets.Preset(presets.identifier(), first.name, "story"))
    library = presets.rename(library, first.id, "横の漫画紹介")
    library = presets.duplicate(library, first.id, "横の漫画紹介 2")
    assert [p.name for p in library] == ["横の漫画紹介", "縦の漫画紹介", "横の漫画紹介 2"]
    assert library[2].id != first.id and library[2].voice == first.voice
    library = presets.delete(library, first.id)
    assert first.id not in {p.id for p in library}


@pytest.mark.parametrize(
    "changes",
    [
        {"name": ""},
        {"template": "other"},
        {"direction": "square"},
        {"speed": 2.0},
        {"content": {**CONTENT, "lines": ["一"]}},
        {"content": {**CONTENT, "work_url": "http://127.0.0.1/"}},
        {"content": {**CONTENT, "referral": "https://example.com/ref"}},
    ],
)
def test_reject_invalid(changes):
    with pytest.raises(ValueError):
        presets.put((), manga(**changes))


def test_save_keeps_backup_and_never_overwrites_a_damaged_file(tmp_path):
    path = tmp_path / "presets.json"
    presets.save((manga(),), path)
    first = path.read_bytes()
    presets.save((manga("別の名前"),), path)
    assert (tmp_path / "presets.json.bak").read_bytes() == first
    path.write_bytes(b"{broken")
    with pytest.raises(ValueError):
        presets.load(path)
    assert not list(tmp_path.glob(".*.tmp"))
