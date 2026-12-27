"""Transition kinds: wipe, slide, zoom, dip and iris drawn by the one compositor, saved as version 4."""

import json

import pytest
from PySide6.QtGui import QColor, QImage

from fmx import storage
from fmx.controls import Inspector
from fmx.media import probe as import_asset
from fmx.model import TRANSITIONS, Clip, Project, split, validate
from fmx.render import frame, render
from tests.media import rgb_frames

W, H = 320, 180


@pytest.fixture
def blue(tmp_path):
    path = tmp_path / "青い 画像.png"
    image = QImage(W, H, QImage.Format.Format_RGB32)
    image.fill(QColor("blue"))
    assert image.save(str(path))
    return path


def project(blue, still, kind, length=30):
    """Blue for 60 frames, then red enters at frame 30 over `length` frames."""
    p = Project(width=W, height=H, assets=[import_asset(blue), import_asset(still)])
    p.tracks[2].clips = [
        Clip(asset=0, length=60),
        Clip(asset=1, start=30, length=60, transition=length, transition_kind=kind),
    ]
    return p


def at(image, x, y):
    c = QColor(image.pixel(x, y))
    return c.red(), c.green(), c.blue()


def red(rgb):
    return rgb[0] > 200 and rgb[2] < 50


def blue_(rgb):
    return rgb[2] > 200 and rgb[0] < 50


def test_every_kind_is_valid_and_ends_on_the_incoming_shot(app, blue, still):
    for kind in TRANSITIONS:
        p = project(blue, still, kind)
        validate(p)
        assert blue_(at(frame(p, 29), 160, 90)), kind
        end = frame(p, 60)
        for x, y in ((5, 5), (160, 90), (314, 174)):
            assert red(at(end, x, y)), kind


@pytest.mark.parametrize(
    "kind, shown, hidden",
    [
        ("wipe_from_left", (10, 90), (310, 90)),
        ("wipe_from_right", (310, 90), (10, 90)),
        ("wipe_from_top", (160, 10), (160, 170)),
        ("wipe_from_bottom", (160, 170), (160, 10)),
        ("slide_from_right", (310, 90), (10, 90)),
        ("slide_from_left", (10, 90), (310, 90)),
        ("slide_from_bottom", (160, 170), (160, 10)),
        ("slide_from_top", (160, 10), (160, 170)),
        ("iris", (160, 90), (5, 5)),
    ],
)
def test_halfway_shows_part_of_each_shot(app, blue, still, kind, shown, hidden):
    image = frame(project(blue, still, kind), 45)
    assert red(at(image, *shown))
    assert blue_(at(image, *hidden))


def test_slide_moves_the_shot_while_a_wipe_uncovers_it(app, blue, still):
    # A quarter of the way, both show red on the right, but only the slide moves it.
    wipe = frame(project(blue, still, "wipe_from_right"), 37)
    slide = frame(project(blue, still, "slide_from_right"), 37)
    assert red(at(wipe, 314, 90)) and red(at(slide, 314, 90))
    assert blue_(at(wipe, 160, 90)) and blue_(at(slide, 160, 90))


@pytest.mark.parametrize("kind, value", [("dip_black", 0), ("dip_white", 255)])
def test_dip_passes_through_a_plain_colour(app, blue, still, kind, value):
    p = project(blue, still, kind)
    middle = frame(p, 45)
    for x, y in ((5, 5), (160, 90), (314, 174)):
        assert all(abs(v - value) < 12 for v in at(middle, x, y))
    # Before the middle only the outgoing shot shows through the colour, after it only the incoming.
    early, late = at(frame(p, 37), 160, 90), at(frame(p, 53), 160, 90)
    assert early[0] < 140 and early[2] > early[0] + 20
    assert late[2] < 140 and late[0] > late[2] + 20


@pytest.mark.parametrize("kind", ["zoom_in", "zoom_out"])
def test_zoom_blends_and_changes_size(app, blue, still, kind):
    image = frame(project(blue, still, kind), 45)
    r, g, b = at(image, 160, 90)
    assert 60 < r < 200 and 60 < b < 200
    corner = at(image, 5, 5)
    # Zooming in starts small, so the corner keeps the outgoing shot; zooming out covers it.
    if kind == "zoom_in":
        assert blue_(corner)
    else:
        assert 60 < corner[0] < 200


def test_dissolve_is_unchanged(app, blue, still):
    r, g, b = at(frame(project(blue, still, "dissolve"), 45), 5, 5)
    assert 100 < r < 155 and 100 < b < 155


def test_split_inside_a_wipe_keeps_its_position(app, blue, still):
    p = project(blue, still, "wipe_from_left")
    before = frame(p, 45)
    left, right = split(p.tracks[2].clips[1], 10, p.fps)
    assert right.transition_kind == "wipe_from_left"
    p.tracks[2].clips[1:] = [left, right]
    validate(p)
    assert frame(p, 45) == before


def test_export_matches_preview(app, tmp_path, blue, still):
    p = project(blue, still, "wipe_from_left")
    path = tmp_path / "ワイプ.mp4"
    render(p, path)
    image = rgb_frames(path, W, H, [45])[45]

    def pixel(x, y):
        i = (y * W + x) * 3
        return tuple(image[i : i + 3])

    assert red(pixel(10, 90)) and blue_(pixel(310, 90))


def test_saves_as_version_4_and_plain_dissolves_stay_older(tmp_path, blue, still):
    p = project(blue, still, "dissolve")
    path = tmp_path / "plain.fmx"
    storage.save(p, path)
    raw = json.loads(path.read_bytes())
    assert raw["version"] == 1
    assert "transition_kind" not in raw["tracks"][2]["clips"][1]
    p.tracks[2].clips[1].transition_kind = "iris"
    storage.save(p, path, overwrite=True)
    raw = json.loads(path.read_bytes())
    assert raw["version"] == 4
    assert raw["tracks"][2]["clips"][1]["transition_kind"] == "iris"
    loaded = storage.load(path)
    assert loaded == p and loaded.version == 1


@pytest.mark.parametrize("kind", ["", "spin", 3, None])
def test_unknown_kind_is_rejected(blue, still, kind):
    p = project(blue, still, "dissolve")
    p.tracks[2].clips[1].transition_kind = kind
    with pytest.raises(ValueError, match="切り替えの種類"):
        validate(p)


def test_inspector_reads_the_kind(app):
    inspector = Inspector()
    kinds = inspector.controls["transition_kind"]
    assert kinds.count() == len(TRANSITIONS)
    c = Clip(start=30, length=60, transition=30, transition_kind="slide_from_left")
    inspector.show_clip(c, 40)
    assert kinds.currentData() == "slide_from_left"
    kinds.setCurrentIndex(kinds.findData("dip_black"))
    assert inspector.read(c, 40, "apply").transition_kind == "dip_black"
