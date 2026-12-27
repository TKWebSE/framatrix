"""Talking character pictures: lip sync, blinks, motion presets, files, credits and the inspector."""

import json
import math
import wave
from array import array
from dataclasses import replace

import pytest
from PySide6.QtGui import QColor, QImage

from fmx import credits
from fmx.media import probe
from fmx.model import Clip, History, Project, Track, retime, split, trim, validate
from fmx.portrait import (
    Motion,
    Portrait,
    blinking,
    drop_asset,
    movement,
    offstage,
    picture,
)
from fmx.render import frame, render
from fmx.storage import NEWEST, load, project_bytes, save
from tests.media import rgb_frames

COLOURS = ("red", "lime", "blue", "yellow")
NAMES = ("base", "mouth", "eyes", "both")


@pytest.fixture
def faces(tmp_path):
    """Four flat test pictures standing in for user-supplied variants. No character art."""
    paths = []
    for name, colour in zip(NAMES, COLOURS, strict=True):
        image = QImage(90, 90, QImage.Format.Format_ARGB32)
        image.fill(QColor(colour))
        path = tmp_path / f"立ち絵 {name}.png"
        assert image.save(str(path))
        paths.append(path)
    return paths


@pytest.fixture
def speech(tmp_path):
    """1 s silence, 1 s of a syllable-like pulsing tone, 1 s silence (synthetic, not a voice)."""
    path = tmp_path / "合成ナレーション.wav"
    rate = 24_000
    samples = array("h")
    for n in range(rate * 3):
        t = n / rate
        loud = 1 <= t < 2
        value = 12_000 * math.sin(2 * math.pi * 220 * t) * (0.5 + 0.5 * math.sin(2 * math.pi * 4 * t))
        samples.append(int(value) if loud else 0)
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        out.writeframes(samples.tobytes())
    return path


def scene(faces, speech, **options):
    p = Project(width=320, height=180, assets=[probe(path) for path in (*faces, speech)])
    pt = Portrait(mouth_open=1, eyes_closed=2, eyes_closed_mouth_open=3, blink_every=0)
    for name, value in options.items():
        setattr(pt, name, value)
    p.tracks[1].clips.append(Clip(asset=0, length=90, portrait=pt))
    p.tracks[3].clips.append(Clip(asset=4, length=90))
    validate(p)
    return p


def colour(image, x=160, y=90):
    c = image.pixelColor(x, y)
    return c.red(), c.green(), c.blue()


RED, LIME, BLUE, YELLOW = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)


def test_pictures_fall_back_when_a_variant_is_missing():
    c = Clip(asset=0, portrait=Portrait(mouth_open=1))
    assert picture(c, talking=False, blinking=False) == 0
    assert picture(c, talking=True, blinking=False) == 1
    assert picture(c, talking=False, blinking=True) == 0
    assert picture(c, talking=True, blinking=True) == 1
    c.portrait = Portrait(mouth_open=1, eyes_closed=2, eyes_closed_mouth_open=3)
    assert picture(c, True, True) == 3
    assert picture(c, False, True) == 2


def test_blinks_are_repeatable_spaced_and_follow_the_timeline():
    pt = Portrait(eyes_closed=2, blink_every=4.0, blink_seed=7)
    closed = [n for n in range(30 * 120) if blinking(pt, n, 30)]
    assert closed == [n for n in range(30 * 120) if blinking(pt, n, 30)]
    starts = [n for n in closed if n - 1 not in closed]
    assert 22 <= len(starts) <= 38  # About one blink every 4 seconds over 2 minutes.
    assert all(b - a >= 30 for a, b in zip(starts, starts[1:], strict=False))
    assert all(sum(n + i in closed for i in range(4)) == 4 for n in starts)  # 0.12 s at 30 fps.
    other = Portrait(eyes_closed=2, blink_every=4.0, blink_seed=8)
    assert closed != [n for n in range(30 * 120) if blinking(other, n, 30)]
    assert not any(blinking(replace(pt, blink_every=0), n, 30) for n in range(900))
    assert not any(blinking(replace(pt, eyes_closed=None), n, 30) for n in range(900))


def test_motion_presets():
    height = 1000
    pt = Portrait(motions=[Motion("jump", 10, 10, power=10)])
    assert movement(pt, 9, height).lift == 0
    assert movement(pt, 14, height).lift == pytest.approx(100)  # Top of the arc, 10 % of the height.
    assert movement(pt, 19, height).lift == 0
    assert movement(pt, 20, height).lift == 0
    spin = Portrait(motions=[Motion("spin", 0, 10, turn=90)])
    assert movement(spin, -1, height).turn == 0
    assert movement(spin, 9, height).turn == pytest.approx(90)
    assert movement(spin, 50, height).turn == pytest.approx(90)  # Keeps its final angle.
    enter = Portrait(motions=[Motion("enter_left", 5, 10)])
    assert movement(enter, 0, height).side == -1
    assert -1 < movement(enter, 8, height).side < 0
    assert movement(enter, 14, height).side == 0
    leave = Portrait(motions=[Motion("exit_right", 5, 10)])
    assert movement(leave, 4, height).side == 0
    assert movement(leave, 15, height).side == 1
    pop = Portrait(motions=[Motion("pop", 0, 4, power=10)])
    assert movement(pop, 1, height).grow == pytest.approx(1.1)
    assert movement(pop, 3, height).grow == pytest.approx(1)
    both = Portrait(motions=[Motion("jump", 0, 10, power=10), Motion("bounce", 0, 12, power=5)])
    assert movement(both, 4, height).lift > movement(pt, 14, height).lift * 0.9
    assert offstage(-1, 100, 50, 1000) == -650  # Centre ends 50 px left of the frame.
    assert offstage(1, 100, 50, 1000) == 450  # Centre ends 50 px right of the frame.


def test_split_and_trim_keep_motions_on_the_timeline():
    c = Clip(
        asset=0,
        start=100,
        length=100,
        portrait=Portrait(
            motions=[Motion("jump", 10, 10), Motion("enter_left", 0, 15), Motion("exit_right", 80, 15)]
        ),
    )
    first, second = split(c, 50, 30)
    assert [m.kind for m in first.portrait.motions] == ["jump", "enter_left", "exit_right"]
    assert [(m.kind, m.frame) for m in second.portrait.motions] == [("enter_left", -50), ("exit_right", 30)]
    for n in range(100):
        whole = movement(c.portrait, n, 1080)
        half, local = (first, n) if n < 50 else (second, n - 50)
        assert movement(half.portrait, local, 1080) == whole
    assert trim(c, 0, 0, 30).portrait == c.portrait
    assert c.portrait.motions[0].frame == 10  # The original is not changed.


def test_retime_and_drop_asset():
    p = Project(fps=30, assets=[])
    c = Clip(start=0, length=60, portrait=Portrait(motions=[Motion("jump", 30, 12)]))
    p.tracks[1].clips.append(c)
    retime(p, 60)
    assert (c.portrait.motions[0].frame, c.portrait.motions[0].length) == (60, 24)
    c.portrait = Portrait(mouth_open=1, eyes_closed=2, eyes_closed_mouth_open=3)
    drop_asset(p, 2)
    assert (c.portrait.mouth_open, c.portrait.eyes_closed, c.portrait.eyes_closed_mouth_open) == (
        1,
        None,
        2,
    )


def test_validation(faces, speech):
    p = scene(faces, speech)
    for change, message in (
        (lambda p: setattr(p.tracks[1].clips[0].portrait, "mouth_open", 4), "画像を選んで"),
        (lambda p: setattr(p.tracks[1].clips[0].portrait, "level", 0), "口を開く音量"),
        (lambda p: p.tracks[1].clips[0].portrait.motions.append(Motion("fly", 0, 5)), "動きの種類"),
        (lambda p: p.tracks[1].clips[0].portrait.motions.append(Motion("jump", 0, 5, power=500)), "強さ"),
        (lambda p: setattr(p.tracks[3].clips[0], "portrait", Portrait()), "画像クリップ"),
    ):
        history = History(p)
        with pytest.raises(ValueError, match=message):
            history.apply(change)
        assert history.project == p
    small = QImage(40, 40, QImage.Format.Format_ARGB32)
    small.fill(QColor("white"))
    path = faces[0].with_name("小さい.png")
    small.save(str(path))
    p.assets.append(probe(path))
    with pytest.raises(ValueError, match="同じ大きさ（90×90）"):
        History(p).apply(lambda p: setattr(p.tracks[1].clips[0].portrait, "eyes_closed", 5))


def test_file_round_trip_and_version(tmp_path, faces, speech):
    p = scene(faces, speech, voice="ナレーション", motions=[Motion("bounce", 5, 20, power=4)])
    path = tmp_path / "立ち絵.fmx"
    save(p, path)
    record = json.loads(path.read_text("utf-8"))
    assert record["version"] == 5
    assert record["tracks"][1]["clips"][0]["portrait"]["motions"][0]["kind"] == "bounce"
    assert "portrait" not in record["tracks"][3]["clips"][0]
    assert load(path) == p
    plain = Project()
    assert json.loads(project_bytes(plain))["version"] == 1
    record["version"] = 3
    old = tmp_path / "古い版.fmx"
    old.write_text(json.dumps(record, ensure_ascii=False), "utf-8")
    assert load(old) == p  # Older numbers are read; only the writer picks the number.
    record["version"] = NEWEST + 1
    newer = tmp_path / "新しい版.fmx"
    newer.write_text(json.dumps(record, ensure_ascii=False), "utf-8")
    with pytest.raises(ValueError, match="新しい版"):
        load(newer)
    record["version"] = 5
    record["tracks"][1]["clips"][0]["portrait"]["extra"] = 1
    odd = tmp_path / "余計な項目.fmx"
    odd.write_text(json.dumps(record, ensure_ascii=False), "utf-8")
    with pytest.raises(ValueError):
        load(odd)


def mouth_track(p, frames):
    return [colour(frame(p, n)) for n in frames]


def test_lip_sync_follows_the_narration_and_matches_export(app, tmp_path, faces, speech):
    p = scene(faces, speech)
    still = mouth_track(p, range(90))
    assert set(still[:27]) == {RED}  # Silence (and the frames around it) keeps the mouth closed.
    assert set(still[63:]) == {RED}
    talking = still[30:60]
    assert talking.count(LIME) >= 8 and talking.count(RED) >= 4  # It flaps, not a held-open mouth.
    out = tmp_path / "口パク.mp4"
    render(p, out)
    exported = rgb_frames(out, 320, 180, list(range(90)))
    for n in range(90):
        i = (90 * 320 + 160) * 3
        r, g, b = exported[n][i : i + 3]
        assert (r > 128, g > 128) == (still[n][0] > 128, still[n][1] > 128), n


def test_lip_sync_options(app, faces, speech):
    voiced = range(30, 60)
    p = scene(faces, speech, lip_sync=False)
    assert set(mouth_track(p, voiced)) == {RED}
    p = scene(faces, speech, voice="別の声")
    assert set(mouth_track(p, voiced)) == {RED}
    p = scene(faces, speech, voice="ナレーション")
    assert LIME in mouth_track(p, voiced)
    p = scene(faces, speech, level=-5)
    assert set(mouth_track(p, voiced)) == {RED}  # The tone never reaches -5 dBFS.
    p = scene(faces, speech)
    p.tracks[3].muted = True
    assert set(mouth_track(p, voiced)) == {RED}
    p = scene(faces, speech)
    p.tracks[3].clips[0].volume = 0
    assert set(mouth_track(p, voiced)) == {RED}
    p = scene(faces, speech)
    p.tracks.insert(0, Track("narration", "ナレーション 2", [Clip(asset=4, start=0, length=90, offset=0)]))
    p.tracks[2].clips[0].portrait.voice = "ナレーション 2"
    assert LIME in mouth_track(p, voiced)


def test_blinks_and_motion_render(app, faces, speech):
    p = scene(faces, speech, lip_sync=False, blink_every=1.0)
    pt = p.tracks[1].clips[0].portrait
    closed = [n for n in range(90) if blinking(pt, n, 30)]
    assert closed
    for n in range(90):
        assert colour(frame(p, n)) == (BLUE if n in closed else RED), n
    p = scene(faces, speech, lip_sync=False, motions=[Motion("enter_left", 10, 10)])
    background = colour(frame(p, 0))
    assert background != RED
    image = frame(p, 0)
    assert all(colour(image, x, 90) == background for x in range(0, 320, 8))  # Waiting off-screen.
    assert colour(frame(p, 25)) == RED
    p = scene(faces, speech, lip_sync=False, motions=[Motion("jump", 0, 10, power=40)])
    assert colour(frame(p, 9), 160, 170) == RED  # Landed on the last frame.
    assert colour(frame(p, 4), 160, 170) == background  # Lifted by up to 40 % of the height.
    assert colour(frame(p, 4), 160, 20) == RED


def test_credits_cover_every_variant(faces, speech):
    p = scene(faces, speech)
    names = [title for title, _ in credits.used(p)]
    assert names == [
        "素材 1  立ち絵 base.png",
        "素材 2  立ち絵 mouth.png",
        "素材 3  立ち絵 eyes.png",
        "素材 4  立ち絵 both.png",
        "素材 5  合成ナレーション.wav",
    ]


def test_inspector_page(app, tmp_path, faces, speech):
    from fmx.ui import MainWindow

    w = MainWindow()
    p = scene(faces, speech)
    p.tracks[1].clips[0].portrait = None
    w.replace(p)
    w.select(1, 0)
    w.inspector.tabs.setCurrentWidget(w.portraits)
    assert not w.inspector.commit.isVisibleTo(w.inspector)
    page = w.portraits
    assert page.enabled.isEnabled() and not page.enabled.isChecked()
    page.enabled.setChecked(True)
    page.pickers["mouth_open"].setCurrentIndex(page.pickers["mouth_open"].findData(1))
    page.apply.emit("apply")
    assert w.project.tracks[1].clips[0].portrait == Portrait(mouth_open=1)
    w.seek(20)
    page.kind.setCurrentIndex(0)
    page.motion_defaults()
    page.apply.emit("add")
    assert w.project.tracks[1].clips[0].portrait.motions == [Motion("jump", 20, 12, 8.0, 0.0)]
    assert page.motions.count() == 1
    page.motions.setCurrentRow(0)
    page.power.setValue(20)
    page.apply.emit("update")
    assert w.project.tracks[1].clips[0].portrait.motions[0].power == 20
    page.apply.emit("remove")
    assert w.project.tracks[1].clips[0].portrait.motions == []
    w.undo()
    assert len(w.project.tracks[1].clips[0].portrait.motions) == 1
    w.select(3, 0)
    assert not page.enabled.isEnabled()  # Audio clips cannot be characters.
    w.select(1, 0)
    page.enabled.setChecked(False)
    page.apply.emit("apply")
    assert w.project.tracks[1].clips[0].portrait is None
    w.close()
