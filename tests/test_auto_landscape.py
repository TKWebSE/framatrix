"""Both existing auto-generated templates preserve assets and support wide outputs."""

from copy import deepcopy
from dataclasses import replace

import pytest
from PySide6.QtGui import QColor, QImage

from fmx import auto_layout, characters, manga, media, render, storage, story, voicevox
from fmx.model import trim


def image(tmp_path, name, width, height, color):
    path = tmp_path / f"{name}.png"
    img = QImage(width, height, QImage.Format.Format_RGB32)
    img.fill(QColor(color))
    assert img.save(str(path))
    return path


def story_inputs(tmp_path):
    refs = [
        image(tmp_path, "tall", 90, 450, "red"),
        image(tmp_path, "wide", 450, 90, "blue"),
        image(tmp_path, "bg", 90, 450, "#345678"),
    ]
    a, b = [
        characters.Character(
            characters.identifier(),
            name,
            "",
            (characters.ImageRef("標準", str(path), storage.image_digest(path)),),
            True,
        )
        for name, path in zip(("赤い役", "青い役"), refs[:2], strict=True)
    ]
    bg = characters.ImageRef("背景", str(refs[2]), storage.image_digest(refs[2]))
    return (a, b), story.Draft(
        "星の冒険" * 10,
        "",
        (story.Scene(a.id, "標準", "これから出発しましょう。" * 8, 2, b.id, bg, True),),
    )


def manga_inputs(tmp_path):
    images = [
        image(tmp_path, "tall", 90, 450, "red"),
        image(tmp_path, "wide", 450, 90, "blue"),
    ]
    return manga.Draft(
        "星の冒険" * 6,
        "冒険",
        manga.DEFAULT_LINES,
        tuple(map(str, images)),
        "",
        "",
        None,
        "",
        1,
        False,
        tuple(storage.image_digest(p) for p in images),
    )


def assert_mp4_size(project, tmp_path, name):
    # Keep actual dimensions and geometry; shorten the sample to 8 frames.
    short = deepcopy(project)
    for asset in short.assets:
        # Exporting asks the user to confirm unconfirmed images once (#138); do that here.
        asset.credit = replace(asset.credit, confirmed=True)
    for track in short.tracks:
        track.clips = [c for c in track.clips if c.start < 8]
        track.clips = [trim(c, 0, c.end - 8, short.fps) if c.end > 8 else c for c in track.clips]
    out = tmp_path / f"{name}.mp4"
    render.render(short, out)
    asset = media.probe(out)
    assert (asset.width, asset.height) == (project.width, project.height)


@pytest.mark.parametrize("direction", [auto_layout.PORTRAIT, auto_layout.LANDSCAPE])
def test_genuine_story_preview_saved_and_mp4_same_dimensions(app, tmp_path, direction):
    profiles, draft = story_inputs(tmp_path)
    originals = {ref.path: storage.image_digest(ref.path) for p in profiles for ref in p.images}
    p, path = story.build(
        draft,
        profiles,
        tmp_path,
        voicevox.Engine(),
        lambda _: None,
        silent=True,
        direction=direction,
    )
    assert (p.width, p.height) == auto_layout.dimensions(direction)
    assert p == storage.load(path)
    assert story.load_script(path.parent / "story.json", profiles) == replace(
        draft, scenes=(replace(draft.scenes[0], background_confirmed=False),)
    )
    assert all(storage.image_digest(p) == digest for p, digest in originals.items())
    frame = render.frame(p, 0)
    assert (frame.width(), frame.height()) == (p.width, p.height)
    if direction == auto_layout.LANDSCAPE:
        # Two extremely different aspect ratios are still centered in their own regions.
        assert frame.pixelColor(510, 540) == QColor("red")
        assert frame.pixelColor(1410, 540) == QColor("blue")
        assert frame.pixelColor(510, 215) != QColor("red")
        assert frame.pixelColor(960, 540) == QColor("#345678")
        assert frame.save(str(tmp_path / "story-landscape-preview.png"))
        for t in p.tracks:
            if t.kind == "overlay":
                for c in t.clips:
                    a = p.assets[c.asset]
                    native = min(p.width / a.width, p.height / a.height)
                    assert a.width * native * c.scale <= 820.001
                    assert a.height * native * c.scale <= 590.001
            elif t.name == "字幕":
                assert all(c.y == 412 and max(map(len, c.text.splitlines())) <= 26 for c in t.clips)
    assert_mp4_size(p, tmp_path, "story")


@pytest.mark.parametrize("direction", [auto_layout.PORTRAIT, auto_layout.LANDSCAPE])
def test_genuine_manga_preview_saved_and_mp4_same_dimensions(app, tmp_path, direction):
    draft = manga_inputs(tmp_path)
    p, path = manga.build(draft, tmp_path, voicevox.Engine(), lambda _: None, direction=direction)
    assert p == storage.load(path)
    assert (p.width, p.height) == auto_layout.dimensions(direction)
    frame = render.frame(p, 0)
    assert (frame.width(), frame.height()) == (p.width, p.height)
    if direction == auto_layout.LANDSCAPE:
        assert frame.pixelColor(960, 540) == QColor("red")
        assert frame.pixelColor(960, 200) != QColor("red")
        assert frame.save(str(tmp_path / "manga-landscape-preview.png"))
        for c in p.tracks[2].clips:
            a = p.assets[c.asset]
            native = min(p.width / a.width, p.height / a.height)
            for k in c.keys:
                assert a.width * native * k.scale <= 1680.001
                assert a.height * native * k.scale <= 590.001
    assert_mp4_size(p, tmp_path, "manga")
    assert all(
        storage.image_digest(path) == digest
        for path, digest in zip(draft.images, draft.digests, strict=True)
    )


def test_unknown_direction_creates_nothing(app, tmp_path):
    draft = manga_inputs(tmp_path)
    before = set(tmp_path.iterdir())
    with pytest.raises(ValueError, match="向き"):
        manga.build(draft, tmp_path, voicevox.Engine(), lambda _: None, direction="square")
    assert set(tmp_path.iterdir()) == before
