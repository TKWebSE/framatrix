"""Frame accuracy, transactional history and .fmx round trips."""

from copy import deepcopy

import pytest

from fmx.model import (
    Asset,
    Clip,
    History,
    Key,
    Project,
    Track,
    pose,
    retime,
    snap,
    split,
    trim,
    validate,
)
from fmx.storage import load, save


def test_default_project_and_track_operations():
    p = Project()
    assert (p.width, p.height, p.fps, p.duration) == (1920, 1080, 30, 0)
    assert [t.kind for t in p.tracks] == ["subtitle", "overlay", "video", "narration", "bgm"]
    history = History(p)
    lane = Track("subtitle", "別の字幕", [Clip(start=11, length=3, text="文字")])
    history.apply(lambda p: p.tracks.append(lane))
    history.apply(lambda p: p.tracks.insert(0, p.tracks.pop()))
    history.apply(lambda p: setattr(p.tracks[0], "muted", True))
    assert len(history.project.tracks) == 6
    assert history.project.tracks[0].clips[0].text == "文字"
    assert history.project.tracks[0].muted
    assert history.project.duration == 14
    history.apply(lambda p: p.tracks.pop(0))
    assert history.project == Project()
    history.undo()
    assert history.project.tracks[0].muted
    history.undo()
    assert not history.project.tracks[0].muted
    history.redo()
    assert history.project.tracks[0].muted
    history.redo()
    assert history.project == Project()


def test_move_snap_undo_redo_and_branch():
    history = History(Project())
    history.apply(lambda p: p.tracks[0].clips.append(Clip(text="移動")))
    assert snap(38, [40, 37, 5], 2) == 37
    assert snap(39, [], 2) == 39
    assert snap(35, [40, 31], 2) == 35
    history.apply(lambda p: setattr(p.tracks[0].clips[0], "start", snap(38, [40], 2)))
    assert history.project.duration == 130
    before = deepcopy(history.project)
    with pytest.raises(ValueError):
        history.apply(lambda p: setattr(p.tracks[0].clips[0], "start", -1))
    assert history.project == before
    history.undo()
    assert history.project.duration == 90
    history.redo()
    assert history.project == before
    history.undo()
    history.apply(lambda p: p.tracks[0].clips.clear())
    history.redo()
    assert history.project.duration == 0


@pytest.mark.parametrize("speed", [0.5, 1, 1.25, 2])
def test_split_trim_preserve_source_time_and_interpolated_pose(speed):
    keys = [Key(3, -15, 9, 1, 0.5), Key(89, 45, 99, 2, 1)]
    clip = Clip(asset=0, start=15, length=90, offset=1.5, speed=speed, keys=keys)
    original = deepcopy(clip)
    left, right = split(clip, 41, 30)
    middle = trim(clip, 11, 12, 30)
    assert clip == original
    assert (left.start, left.length, left.offset) == (15, 41, 1.5)
    assert (right.start, right.length) == (56, 49)
    assert right.offset == pytest.approx(1.5 + speed * 41 / 30)
    assert (middle.start, middle.length) == (26, 67)
    assert middle.offset == pytest.approx(1.5 + speed * 11 / 30)
    assert all(c.asset == 0 and c.speed == speed for c in (left, right, middle))

    def values(k):
        return k.x, k.y, k.scale, k.opacity

    assert values(pose(clip, 0)) == values(keys[0])
    assert values(pose(clip, 46)) == pytest.approx((15, 54, 1.5, 0.75))
    for part in (left, right, middle):
        for n in range(part.length):
            expected = pose(clip, n + part.start - clip.start)
            assert values(pose(part, n)) == pytest.approx(values(expected))


def test_edit_boundaries():
    clip = Clip(asset=0, length=12)
    for frame in (-1, 0, 12, 13):
        with pytest.raises(ValueError):
            split(clip, frame, 30)
    for left, right in ((-1, 2), (0, -1), (6, 6), (7, 9)):
        with pytest.raises(ValueError):
            trim(clip, left, right, 30)
    assert trim(clip, 0, 11, 30).length == 1
    assert split(clip, 1, 30)[0].length == 1


@pytest.mark.parametrize(
    "change",
    [
        {"start": -1},
        {"length": 0},
        {"length": 61},
        {"speed": 0},
        {"offset": -1},
        {"offset": 0.01},
        {"speed": 2},
        {"fade_in": 61},
        {"fade_out": -1},
        {"transition": 1},
        {"keys": [Key(61, 0, 0, 1, 1)]},
        {"asset": 1},
    ],
)
def test_reject_invalid_clip(tmp_path, change):
    asset = Asset(str(tmp_path / "clip.mp4"), "video", 2, 320, 180)
    p = Project(assets=[asset])
    c = Clip(asset=0, length=60)
    p.tracks[2].clips.append(c)
    validate(p)
    for k, v in change.items():
        setattr(c, k, v)
    with pytest.raises(ValueError):
        validate(p)


def test_round_trip_preserves_effects_and_missing_media(tmp_path):
    asset = Asset(str(tmp_path / "未接続.mp4"), "video", 10, 320, 180, True)
    path = tmp_path / "編集中 01.fmx"
    p = Project(width=1080, height=1920, fps=24, assets=[asset], background="#123456")
    p.tracks[2].clips.extend(
        [
            Clip(asset=0, start=0, length=52),
            Clip(
                asset=0,
                start=48,
                length=24,
                transition=4,
                offset=1,
                speed=0.5,
                rotation=15,
                opacity=0.7,
                cover=True,
                brightness=0.2,
                contrast=1.2,
                saturation=0.8,
                volume=0.7,
                fade_out=5,
                keys=[Key(0, 0, 0, 1, 1), Key(20, 10, -30, 1.4, 0.2)],
            ),
        ]
    )
    p.tracks[0].clips.append(Clip(text="見出し\n日本語", size=48, outline=2, box=False))
    save(p, path)
    restored = load(path)
    assert restored == p
    assert restored is not p
    restored.tracks[0].clips[0].text = "更新"
    assert restored != p
    save(restored, path, overwrite=True)
    assert load(path) == restored
    path.write_text('{"version":1,', encoding="utf-8")
    with pytest.raises(ValueError):
        load(path)


def test_retime_retains_duration_and_keyframe_spacing():
    p = Project()
    p.tracks[0].clips.append(
        Clip(
            text="字幕",
            start=15,
            length=60,
            fade_in=10,
            fade_out=5,
            keys=[Key(0, 0, 0, 1, 1), Key(30, 1, 1, 1.5, 0.75)],
        )
    )
    retime(p, 24)
    validate(p)
    c = p.tracks[0].clips[0]
    assert (p.fps, c.start, c.length, c.fade_in, c.fade_out) == (24, 12, 48, 8, 4)
    assert [key.frame for key in c.keys] == [0, 24]
    assert p.duration / p.fps == 2.5


def test_reject_transition_longer_than_overlap():
    p = Project()
    p.tracks[0].clips.extend(
        [
            Clip(text="前", length=60),
            Clip(text="後", start=55, length=40, transition=5),
        ]
    )
    validate(p)
    p.tracks[0].clips[1].transition = 6
    with pytest.raises(ValueError):
        validate(p)
