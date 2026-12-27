"""Bundled caption fonts and text effects: licence files, drawing, schema and the inspector."""

import json
from dataclasses import replace

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QColor, QImage, QPainter, QRawFont

from fmx import fonts, render, storage
from fmx.controls import PRESETS
from fmx.model import Clip, Project, resize, validate

from .test_ui import click, dialogs, settle, window  # noqa: F401

SAMPLE = "字幕テスト！漢字ひらがなカタカナ ABC 123、「」ー…"


def draw(c, size=(640, 240)):
    image = QImage(*size, QImage.Format.Format_ARGB32)
    image.fill(QColor("#336699"))
    q = QPainter(image)
    q.setRenderHint(QPainter.RenderHint.Antialiasing)
    q.translate(size[0] / 2, size[1] / 2)
    render._caption(q, c)
    q.end()
    return image


def pixels(image, colour, tolerance=40):
    target = QColor(colour)
    found = []
    for y in range(0, image.height(), 2):
        for x in range(0, image.width(), 2):
            p = image.pixelColor(x, y)
            if (
                abs(p.red() - target.red())
                + abs(p.green() - target.green())
                + abs(p.blue() - target.blue())
                <= tolerance
            ):
                found.append(QPoint(x, y))
    return found


@pytest.mark.parametrize("face", fonts.FACES[1:], ids=lambda f: f.key)
def test_every_bundled_font_loads_ships_its_licence_and_draws_japanese(app, face):
    path = fonts.FOLDER / face.file
    licence = (path.parent / "OFL.txt").read_text(encoding="utf-8")
    assert "SIL Open Font License, Version 1.1" in licence
    assert face.author in licence.splitlines()[0]
    assert fonts.available(face.key)
    raw = QRawFont(str(path), 48)
    assert all(raw.supportsCharacter(ord(ch)) for ch in SAMPLE if not ch.isspace())
    plain = Clip(text="字幕 ABC", outline=0, box=False)
    # The face really replaces the default lettering.
    assert draw(replace(plain, font=face.key)) != draw(plain)


def test_every_font_file_in_the_folder_is_listed_with_its_licence():
    shipped = {p.relative_to(fonts.FOLDER).as_posix() for p in fonts.FOLDER.rglob("*.ttf")}
    assert shipped == {face.file for face in fonts.FACES if face.file}
    for folder in fonts.FOLDER.iterdir():
        assert sorted(p.name for p in folder.iterdir() if p.suffix != ".ttf") == ["OFL.txt"]
    assert len(fonts.KEYS) == len(fonts.FACES)


def test_effects_draw_in_their_own_colours(app):
    base = Clip(text="光", size=120, outline=0, box=False, color="#ffffff")
    assert not pixels(draw(base), "#ff00ff")
    outline = draw(replace(base, outline=6, outline_color="#ff00ff"))
    assert pixels(outline, "#ff00ff")
    shadow = draw(replace(base, shadow=12, shadow_color="#00ff00"))
    green = pixels(shadow, "#00ff00")
    white = pixels(shadow, "#ffffff")
    assert green and white
    # The shadow falls below and to the right of the letter.
    assert max(p.x() for p in green) > max(p.x() for p in white)
    assert max(p.y() for p in green) > max(p.y() for p in white)
    # The glow lights up background around the letter that is untouched without it.
    glow = draw(replace(base, glow=30, glow_color="#ffff00"))
    background = len(pixels(draw(base), "#336699", tolerance=20))
    assert len(pixels(glow, "#336699", tolerance=20)) < background
    band = draw(replace(base, box=True, box_color="#ff0000"))
    assert band.pixelColor(320 - 70, 120).red() > band.pixelColor(320 - 70, 120).blue()


def test_unstyled_captions_still_draw_as_before(app):
    # Version 1 look: bold system font, black outline and black band.
    c = Clip(text="字幕\n日本語")
    styled_as_default = replace(c, font="", outline_color="#000000", box_color="#000000")
    assert draw(c) == draw(styled_as_default)


def test_validation_names_bad_styles():
    for change, message in (
        (dict(font="comic-sans"), "フォント"),
        (dict(outline_color="black"), "#RRGGBB"),
        (dict(shadow_color="#12345"), "#RRGGBB"),
        (dict(glow_color="#gggggg"), "#RRGGBB"),
        (dict(box_color=""), "#RRGGBB"),
        (dict(shadow=41), "影の距離"),
        (dict(glow=61), "光彩の広さ"),
        (dict(glow=1.5), "光彩の広さ"),
    ):
        p = Project()
        p.tracks[0].clips.append(Clip(text="字幕", **change))
        with pytest.raises(ValueError, match=message):
            validate(p)


def test_style_saves_as_version_3_and_plain_files_stay_unchanged(tmp_path):
    plain = Project()
    plain.tracks[0].clips.append(Clip(text="字幕"))
    path = tmp_path / "plain.fmx"
    storage.save(plain, path)
    raw = json.loads(path.read_bytes())
    assert raw["version"] == 1
    assert "font" not in raw["tracks"][0]["clips"][0]
    styled = Project()
    styled.tracks[0].clips.append(
        Clip(text="字幕", font="dela-gothic-one", shadow=4, glow=10, glow_color="#00e5ff")
    )
    path = tmp_path / "styled.fmx"
    storage.save(styled, path)
    raw = json.loads(path.read_bytes())
    assert raw["version"] == 3
    clip = raw["tracks"][0]["clips"][0]
    assert (clip["font"], clip["shadow"], clip["glow"], clip["glow_color"]) == (
        "dela-gothic-one",
        4,
        10,
        "#00e5ff",
    )
    # Unchanged style items stay out of the file.
    assert "outline_color" not in clip and "box_color" not in clip
    loaded = storage.load(path)
    assert loaded == styled and loaded.version == 1


def test_unknown_font_in_a_file_is_refused(tmp_path):
    p = Project()
    p.tracks[0].clips.append(Clip(text="字幕", font="dotgothic16"))
    path = tmp_path / "font.fmx"
    storage.save(p, path)
    raw = json.loads(path.read_bytes())
    raw["tracks"][0]["clips"][0]["font"] = "../../evil.ttf"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="フォント"):
        storage.load(path)


def test_resize_scales_shadow_and_glow():
    p = Project()
    p.tracks[0].clips.append(Clip(text="字幕", outline=3, shadow=6, glow=30))
    resize(p, 1280, 720)
    c = p.tracks[0].clips[0]
    assert (c.outline, c.shadow, c.glow) == (2, 4, 20)
    resize(p, 3840, 2160)
    validate(p)
    assert (c.shadow, c.glow) == (12, 60)
    resize(p, 1920, 1080)
    c.glow = 60
    resize(p, 3840, 2160)  # Larger frames stop at each effect's upper limit.
    validate(p)
    assert (c.shadow, c.glow) == (12, 60)


def test_presets_use_known_fonts_and_valid_values():
    for name, values in PRESETS.items():
        p = Project()
        p.tracks[0].clips.append(Clip(text=name, **values))
        validate(p)


def test_inspector_picks_font_preset_and_effects(window):  # noqa: F811
    w = window
    click(w, "addText")
    controls = w.inspector.controls
    typeface = controls["font"]
    assert typeface.count() == len(fonts.FACES)
    assert typeface.currentData() == ""
    presets = w.inspector.presets
    index = presets.findText("ネオン（光る文字）")
    presets.setCurrentIndex(index)
    presets.activated.emit(index)
    assert presets.currentIndex() == 0
    assert typeface.currentData() == "zen-maru-gothic-black"
    assert controls["glow"].value() == 18
    # Choosing a style only fills the inputs; nothing changes until it is applied.
    assert w.current.font == "" and w.current.glow == 0
    controls["shadow"].setValue(7)
    controls["shadow_color"].setText("#112233")
    click(w, "applyClip")
    settle(w)
    c = w.current
    assert (c.font, c.glow, c.glow_color, c.shadow, c.shadow_color) == (
        "zen-maru-gothic-black",
        18,
        "#00e5ff",
        7,
        "#112233",
    )
    click(w, "undo")
    assert w.project.tracks[0].clips[0].font == ""
