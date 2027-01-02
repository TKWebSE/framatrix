"""Character library and short-story data boundaries and editable project output."""

import json
from dataclasses import replace

import pytest
from PySide6.QtGui import QColor, QImage

from fmx import characters, render, storage, story, voice_start, voicevox
from fmx.model import resize
from tests.test_voicevox_ui import signal_wav


def image(path, color, expression="標準"):
    img = QImage(64, 80, QImage.Format.Format_ARGB32)
    img.fill(QColor(color))
    assert img.save(str(path))
    return characters.ImageRef(expression, str(path), storage.image_digest(path))


@pytest.fixture
def example(tmp_path, app):
    a = characters.Character(
        characters.identifier(),
        "キャラA",
        "案内役",
        (image(tmp_path / "a.png", "#f03020"), image(tmp_path / "a_happy.png", "#ffa500", "笑顔")),
        True,
        "A: 自作",
        characters.Voice("話者A", "通常", 13),
    )
    b = characters.Character(
        characters.identifier(),
        "キャラB",
        "相棒",
        (image(tmp_path / "b.png", "#2040f0"),),
        True,
        "B: 自作",
        characters.Voice("話者B", "通常", 42),
    )
    bg = image(tmp_path / "bg.png", "#203020", "背景")
    draft = story.Draft(
        "星の道",
        "冒険",
        (
            story.Scene(a.id, "笑顔", "こんにちは。", 2, b.id, bg, True),
            story.Scene(b.id, "標準", "行こう。", 3),
        ),
    )
    return (a, b), draft


def test_library_roundtrip_identity_and_no_overwrite(example, tmp_path, monkeypatch):
    (a, b), _ = example
    path = tmp_path / "library.json"
    characters.write_new(path, characters.library_bytes((a, b)))
    original = path.read_bytes()
    monkeypatch.setattr(storage, "image_digest", lambda *_: pytest.fail("JSON import must not open images"))
    assert characters.load_library(path) == (a, b)
    edited = replace(a, name="キャラC")
    result = characters.save_profile((a, b), edited)
    assert result == (edited, b) and result[0].id == a.id
    assert characters.delete_profile(result, a.id) == (b,)
    assert path.read_bytes() == original
    with pytest.raises(ValueError, match="上書き"):
        characters.write_new(path, characters.library_bytes(result))
    with pytest.raises(ValueError, match="重複"):
        characters.save_profile((a, b), replace(a, name="キャラＢ"))
    with pytest.raises(ValueError):
        characters.validate_library((a, replace(b, id=a.id)))


@pytest.mark.parametrize(
    "bad",
    [b'{"schema":1,"schema":2}', b"not JSON", b" " * 262145, b'{"x":NaN}'],
    ids=["duplicate-key", "invalid-json", "oversize", "nonfinite"],
)
def test_reject_bad_json(bad):
    with pytest.raises(ValueError):
        characters.decode(bad)


def test_json_rejects_unknown_paths_and_draft_ids(example, tmp_path):
    profiles, draft = example
    path = tmp_path / "bad.json"
    raw = json.loads(characters.library_bytes(profiles))
    raw["characters"][0]["images"][0]["path"] = "//server/share/a.png"
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError):
        characters.load_library(path)
    with pytest.raises(ValueError):
        story.check_draft(
            replace(draft, scenes=(replace(draft.scenes[0], speaker_id=characters.identifier()),)), profiles
        )
    with pytest.raises(ValueError):
        story.check_draft(replace(draft, scenes=(replace(draft.scenes[0], expression="未登録"),)), profiles)


def test_script_roundtrip_background_recheck_and_prompt_has_no_paths(example, tmp_path):
    profiles, draft = example
    path = tmp_path / "script.json"
    characters.write_new(path, story.script_bytes(draft, profiles))
    reread = story.load_script(path, profiles)
    assert reread == replace(
        draft, scenes=(replace(draft.scenes[0], background_confirmed=False), draft.scenes[1])
    )
    with pytest.raises(ValueError, match="背景"):
        story.check_draft(reread, profiles, ready=True)
    prompt = story.prompt_text(draft.title, draft.theme, profiles)
    assert all(p.id in prompt and p.persona in prompt for p in profiles)
    assert all(ref.path not in prompt and ref.digest not in prompt for p in profiles for ref in p.images)


def test_scene_generation_fixed_assets_and_separate_tracks(example, tmp_path):
    profiles, draft = example
    originals = {ref.path: storage.image_digest(ref.path) for p in profiles for ref in p.images}
    before = set(tmp_path.iterdir())
    with pytest.raises(ValueError, match="確認"):
        story.build(
            draft, profiles, tmp_path, voicevox.Engine(), lambda _: None, confirmed=False, silent=True
        )
    assert set(tmp_path.iterdir()) == before
    project, path = story.build(
        draft, profiles, tmp_path, voicevox.Engine(), lambda _: None, confirmed=True, silent=True
    )
    assert storage.load(path) == project and project.promotion is None
    assert (project.width, project.height, project.duration) == (1080, 1920, 150)
    tracks = {t.name: t for t in project.tracks}
    assert any(t.kind == "subtitle" and t.clips for t in project.tracks)
    a, b = profiles
    assert project.assets[tracks["キャラ: キャラA"].clips[0].asset].path == a.images[1].path
    assert [c.start for c in tracks["キャラ: キャラB"].clips] == [0, 60]
    assert project.assets[tracks["背景"].clips[0].asset].path == draft.scenes[0].background.path
    assert all(a.image_digest and a.credit.confirmed for a in project.assets)
    assert characters.load_library(path.parent / "characters.json") == profiles
    assert story.load_script(path.parent / "story.json", profiles).scenes[0].background_confirmed is False
    assert all(storage.image_digest(p) == digest for p, digest in originals.items())
    # Output editable project actually renders with the existing export path.
    resize(project, 180, 320)
    out = tmp_path / "story.mp4"
    render.render(project, out)
    assert out.is_file() and out.stat().st_size > 1024


def test_missing_or_swapped_images_refused_before_output(example, tmp_path):
    profiles, draft = example
    a, b = profiles
    from pathlib import Path

    src = Path(a.images[1].path)
    original = src.read_bytes()
    src.write_bytes(Path(b.images[0].path).read_bytes())
    before = set(tmp_path.iterdir())
    with pytest.raises(ValueError, match="変更"):
        story.build(
            draft, profiles, tmp_path, voicevox.Engine(), lambda _: None, confirmed=True, silent=True
        )
    assert set(tmp_path.iterdir()) == before
    src.write_bytes(original)
    src.unlink()
    with pytest.raises((OSError, ValueError)):
        story.build(
            draft, profiles, tmp_path, voicevox.Engine(), lambda _: None, confirmed=True, silent=True
        )
    assert not list(tmp_path.glob("FMX-story-*"))


def test_synthesis_metadata_and_per_speaker_audio(example, tmp_path, monkeypatch):
    profiles, draft = example

    class Engine(voicevox.Engine):
        requests = []

        def speakers(self):
            return [("話者A", "通常", 13), ("話者B", "通常", 42)]

        def synthesize(self, text, style_id):
            self.requests.append((text, style_id))
            return signal_wav()

    e = Engine()
    verified = []
    monkeypatch.setattr(voice_start, "verify", lambda engine: verified.append(engine))
    project, path = story.build(draft, profiles, tmp_path, e, lambda _: None, confirmed=True, silent=False)
    assert e.requests == [("こんにちは。", 13), ("行こう。", 42)] and len(verified) >= 2
    audio = [a for a in project.assets if a.kind == "audio"]
    assert len(audio) == 2 and all(not a.credit.confirmed for a in audio)
    assert {a.credit.notice for a in audio} == {"VOICEVOX:話者A", "VOICEVOX:話者B"}
    assert len([t for t in project.tracks if t.kind == "narration" and t.clips]) == 2
    assert all((path.parent / f"voice-{i:02}.wav").is_file() for i in (1, 2))
    with pytest.raises(ValueError, match="変わりました"):
        story.build(
            draft,
            (replace(profiles[0], voice=characters.Voice("違う声", "通常", 13)), profiles[1]),
            tmp_path,
            e,
            lambda _: None,
            confirmed=True,
            silent=False,
        )


def test_cancel_output_cleans_only_own_files(example, tmp_path, monkeypatch):
    profiles, draft = example
    before = set(tmp_path.iterdir())
    e = voicevox.Engine()
    monkeypatch.setattr(story.os, "fsync", lambda _: e.cancel())
    with pytest.raises(voicevox.VoiceError):
        story.build(draft, profiles, tmp_path, e, lambda _: None, confirmed=True, silent=True)
    assert set(tmp_path.iterdir()) == before


def test_new_json_write_failure_and_racing_destination(example, tmp_path, monkeypatch):
    profiles, _ = example
    data = characters.library_bytes(profiles)
    path = tmp_path / "new.json"
    before = set(tmp_path.iterdir())

    def fail(_):
        raise OSError("sample write failure")

    monkeypatch.setattr(characters.os, "fsync", fail)
    with pytest.raises(OSError, match="sample"):
        characters.write_new(path, data)
    assert set(tmp_path.iterdir()) == before

    def race(_):
        path.write_bytes(b"another writer")

    monkeypatch.setattr(characters.os, "fsync", race)
    with pytest.raises(FileExistsError):
        characters.write_new(path, data)
    assert path.read_bytes() == b"another writer"
    assert set(tmp_path.iterdir()) == before | {path}


@pytest.mark.parametrize("replace_parent", [False, True])
def test_replaced_output_directory_is_never_cleaned(example, tmp_path, replace_parent):
    profiles, draft = example
    parent = tmp_path / "out"
    parent.mkdir()
    moved = tmp_path / "moved"
    replacement = []

    class Swap(voicevox.Engine):
        def checkpoint(self):
            roots = list(parent.glob("FMX-story-*"))
            if not replacement and roots and (roots[0] / "story.json").is_file():
                root = roots[0]
                if replace_parent:
                    parent.rename(moved)
                    parent.mkdir()
                else:
                    root.rename(moved)
                root.mkdir()
                replacement.append(root)
                self.cancel()
            super().checkpoint()

    with pytest.raises(voicevox.VoiceError):
        story.build(draft, profiles, parent, Swap(), lambda _: None, confirmed=True, silent=True)
    assert len(replacement) == 1 and replacement[0].is_dir()
    assert not list(replacement[0].iterdir())
    original = moved / replacement[0].name if replace_parent else moved
    assert (original / "story.json").is_file()


def test_image_metadata_and_decode_use_hash_snapshot(example, monkeypatch):
    from pathlib import Path

    profiles, _ = example
    ref = profiles[0].images[0]
    source = Path(ref.path)
    original = source.read_bytes()
    probe = story.media.probe
    observed = []

    def inspect(path):
        assert Path(path) != source
        assert Path(path).read_bytes() == original
        observed.append(Path(path))
        return probe(path)

    monkeypatch.setattr(story.media, "probe", inspect)
    assert story.image_asset(ref, "sample").path == ref.path
    assert observed and not observed[-1].exists()

    def replace_source(path):
        asset = inspect(path)
        source.write_bytes(Path(profiles[1].images[0].path).read_bytes())
        return asset

    monkeypatch.setattr(story.media, "probe", replace_source)
    with pytest.raises(ValueError, match="変更"):
        story.image_asset(ref, "sample")
    assert not observed[-1].exists()
