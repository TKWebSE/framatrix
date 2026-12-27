"""Caption motion: entrance and exit drawn by the one compositor, saved as version 6."""

import json
from dataclasses import replace

import pytest
from PySide6.QtGui import QColor

from fmx import storage
from fmx.media import probe as import_asset
from fmx.model import CAPTION_MOTIONS, Clip, Project, retime, split, validate
from fmx.render import frame, motion, render
from tests.media import rgb_frames

from .test_ui import click, dialogs, settle, window  # noqa: F401

W, H = 320, 180


def project(**motion_fields):
    """A white caption with no outline or band on a blue background, 60 frames long."""
    p = Project(width=W, height=H, background="#0000ff")
    caption = Clip(text="字幕アニメ", length=60, size=40, outline=0, box=False, color="#ffffff")
    p.tracks[0].clips = [replace(caption, **motion_fields)]
    return p


def white(image):
    found = []
    for y in range(image.height()):
        for x in range(image.width()):
            c = QColor(image.pixel(x, y))
            # The background is pure blue, so any red and green is the caption.
            if c.red() > 100 and c.green() > 100:
                found.append((x, y))
    return found


def centre_y(points):
    return sum(y for _, y in points) / len(points)


def test_motion_phases_and_halves():
    c = Clip(text="字幕", length=60, text_in="fade", text_out="rise", text_frames=10)
    assert motion(c, 0) == ("in", "fade", 0.1)
    assert motion(c, 9) == ("in", "fade", 1.0)
    assert motion(c, 10) is None and motion(c, 49) is None
    assert motion(c, 50) == ("out", "rise", 1.0)
    assert motion(c, 59) == ("out", "rise", 0.1)
    # Entrance and exit longer than the clip share it.
    short = replace(c, length=8)
    assert motion(short, 3) == ("in", "fade", 1.0)
    assert motion(short, 4) == ("out", "rise", 1.0)
    assert motion(Clip(text="字幕", length=60), 0) is None


def test_typewriter_reveals_letters_in_place(app):
    p = project(text_in="typewriter", text_frames=10)
    first, half, full = (white(frame(p, n)) for n in (0, 4, 30))
    assert 0 < len(first) < len(half) < len(full)
    # Letters keep the place they have in the whole caption.
    assert min(x for x, _ in first) == min(x for x, _ in full)
    assert max(x for x, _ in first) < max(x for x, _ in full)


def test_typewriter_band_keeps_its_size(app):
    p = project(text_in="typewriter", text_frames=10, box=True, box_color="#ff0000")
    early, late = frame(p, 0), frame(p, 30)
    # The band reaches the right side of the whole caption from the first letter.
    x = max(x for x, _ in white(late))
    assert QColor(early.pixel(x, 90)).red() > QColor(early.pixel(x, 90)).blue()


def test_fade_rise_and_pop_settle_on_the_plain_caption(app):
    still = white(frame(project(), 30))
    for kind in ("fade", "rise", "pop"):
        p = project(text_in=kind, text_out=kind, text_frames=12)
        assert white(frame(p, 30)) == still, kind
        assert len(white(frame(p, 0))) < len(still), kind
    rising = white(frame(project(text_in="rise", text_frames=12), 6))
    assert centre_y(rising) > centre_y(still)
    popping = white(frame(project(text_in="pop", text_frames=12), 1))
    assert max(x for x, _ in popping) - min(x for x, _ in popping) < (
        max(x for x, _ in still) - min(x for x, _ in still)
    )


def test_exit_mirrors_the_entrance(app):
    p = project(text_out="typewriter", text_frames=10)
    assert len(white(frame(p, 59))) < len(white(frame(p, 50)))


def test_export_matches_the_preview(app, tmp_path):
    p = project(text_in="typewriter", text_frames=20)
    path = tmp_path / "1文字ずつ.mp4"
    render(p, path)
    frames = rgb_frames(path, W, H, [2, 40])

    def bright(raw):
        return sum(1 for i in range(0, len(raw), 3) if min(raw[i : i + 3]) > 200)

    assert 0 < bright(frames[2]) < bright(frames[40])


@pytest.mark.parametrize(
    "change, message",
    [
        (dict(text_in="spin"), "字幕の動き"),
        (dict(text_out=None), "字幕の動き"),
        (dict(text_frames=0), "動きの長さ"),
        (dict(text_frames=601), "動きの長さ"),
        (dict(text_frames=2.5), "動きの長さ"),
    ],
)
def test_validation(change, message):
    with pytest.raises(ValueError, match=message):
        validate(project(**change))


def test_only_captions_move(app, still):
    p = Project(width=W, height=H, assets=[import_asset(still)])
    p.tracks[2].clips = [Clip(asset=0, length=30, text_in="fade")]
    with pytest.raises(ValueError, match="字幕クリップにだけ"):
        validate(p)


def test_split_enters_and_leaves_once():
    c = Clip(text="字幕", length=60, text_in="pop", text_out="fade")
    head, tail = split(c, 30, 30)
    assert (head.text_in, head.text_out) == ("pop", "")
    assert (tail.text_in, tail.text_out) == ("", "fade")


def test_retime_keeps_the_speed_in_seconds():
    p = project(text_in="fade", text_frames=12)
    retime(p, 60)
    assert p.tracks[0].clips[0].text_frames == 24


def test_saves_as_version_6_and_plain_captions_stay_older(tmp_path):
    path = tmp_path / "字幕.fmx"
    storage.save(project(), path)
    raw = json.loads(path.read_bytes())
    assert raw["version"] == 1
    assert not {"text_in", "text_out", "text_frames"} & raw["tracks"][0]["clips"][0].keys()
    moving = project(text_in="typewriter", text_out="fade", text_frames=18)
    storage.save(moving, path, overwrite=True)
    raw = json.loads(path.read_bytes())
    assert raw["version"] == 6
    clip = raw["tracks"][0]["clips"][0]
    assert (clip["text_in"], clip["text_out"], clip["text_frames"]) == ("typewriter", "fade", 18)
    loaded = storage.load(path)
    assert loaded == moving and loaded.version == 1


def test_every_motion_has_a_label():
    assert CAPTION_MOTIONS[""] == "なし"
    assert len(CAPTION_MOTIONS) == 5


def test_inspector_sets_the_motion(window):  # noqa: F811
    w = window
    click(w, "addText")
    controls = w.inspector.controls
    entrance, leaving = controls["text_in"], controls["text_out"]
    assert entrance.count() == leaving.count() == len(CAPTION_MOTIONS)
    assert entrance.currentData() == ""
    entrance.setCurrentIndex(entrance.findData("typewriter"))
    leaving.setCurrentIndex(leaving.findData("rise"))
    controls["text_frames"].setValue(20)
    click(w, "applyClip")
    settle(w)
    c = w.current
    assert (c.text_in, c.text_out, c.text_frames) == ("typewriter", "rise", 20)
    click(w, "undo")
    assert w.project.tracks[0].clips[0].text_in == ""
