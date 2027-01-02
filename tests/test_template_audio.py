"""Template audio uses only generated test noise."""

import json

import pytest

from fmx import background_audio as bg
from fmx import manga, presets, render, storage, story, voicevox
from fmx.model import resize
from tests.media import channels, rms
from tests.test_manga import draft  # noqa: F401
from tests.test_story import example  # noqa: F401
from tests.test_ui import click, wait_until

pytest_plugins = ["tests.test_ui", "tests.test_voicevox_ui"]


def test_manga_single(draft, noise, tmp_path):  # noqa: F811
    before = noise[0].read_bytes()
    settings = bg.Background(str(noise[0]))
    p, path = manga.build(
        draft,
        tmp_path,
        voicevox.Engine(),
        lambda _: None,
        direction="landscape",
        background=bg.snapshot(settings),
    )
    assert storage.load(path) == p
    tracks = {t.kind: t.clips for t in p.tracks}
    assert not tracks["overlay"] and not tracks["se"] and not tracks["narration"]
    assert tracks["video"] and tracks["subtitle"] and p.duration == 60 * p.fps
    (clip,) = tracks["bgm"]
    assert clip.volume == 0.15 and clip.length == 2 * p.fps
    assert noise[0].read_bytes() == before


def test_story_loop(example, noise, tmp_path):  # noqa: F811
    profiles, script = example
    selection = bg.snapshot(bg.Background(str(noise[0]), 20, True))
    p, path = story.build(
        script, profiles, tmp_path, voicevox.Engine(), lambda _: None, silent=True, background=selection
    )
    assert storage.load(path) == p
    clips = next(t.clips for t in p.tracks if t.kind == "bgm")
    assert [(c.start, c.length) for c in clips] == [(0, 60), (60, 60), (120, 30)]
    resize(p, 180, 320)
    out = tmp_path / "物語.mp4"
    render.render(p, out)
    left, right = channels(out)
    assert rms(left, 4.4) > 100 and rms(right, 4.4) < 10


def test_changed_bgm(draft, noise, tmp_path):  # noqa: F811
    selection = bg.snapshot(bg.Background(str(noise[0])))
    noise[0].write_bytes(b"changed")
    with pytest.raises(ValueError):
        manga.build(draft, tmp_path, voicevox.Engine(), lambda _: None, background=selection)
    assert not list(tmp_path.glob("FMX-manga-*"))


def test_presets_both(window, engine, noise):
    click(window, "autoGenerate")
    for name in ("manga", "story"):
        d = window.manga_dialog
        wait_until(lambda d=d: d.job is None)
        assert d.music.value == bg.Background()
        setting = bg.Background(str(noise[0]), 23, True)
        d.music.restore(setting)
        with pytest.raises(ValueError):
            d.music.confirmed(lambda _: False)
        assert d.music.confirmed(lambda _: True)[0] == setting
        p = presets.Preset(presets.identifier(), "例", name, **d.capture_preset(False))
        raw = presets.to_bytes((p,))
        legacy = json.loads(raw)
        del legacy["presets"][0]["background"]
        d.apply_preset(presets.from_bytes(json.dumps(legacy).encode())[0])
        assert d.music.confirmed(lambda _: True) is None
        d.apply_preset(presets.from_bytes(raw)[0])
        assert d.music.value == setting
        if name == "manga":
            d.template.setCurrentIndex(1)
        else:
            d.reject()
