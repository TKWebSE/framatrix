from fmx import media, storage
from fmx.model import Clip, Project
from fmx.render import render
from tests.media import channels, rms
from tests.test_ui import click

pytest_plugins = ["tests.test_ui"]


def test_default_and_legacy_se(window):
    assert window.project.tracks[-1].kind == "se"
    window.replace(Project())
    assert not any(t.kind == "se" for t in window.project.tracks)
    window.kind.setCurrentIndex(window.kind.count() - 1)
    click(window, "addTrack")
    assert window.project.tracks[0].kind == "se"
    click(window, "undo")
    assert not any(t.kind == "se" for t in window.project.tracks)


def test_se_mix(app, tmp_path, noise):
    p = Project.fresh(width=320, height=180, assets=list(map(media.probe, noise)))
    p.tracks[4].clips = [Clip(asset=0, length=45, volume=0.4)]
    p.tracks[5].clips = [Clip(asset=1, start=x, length=12, fade_in=2, volume=0.7) for x in (6, 25)]
    path = tmp_path / "効果音.fmx"
    storage.save(p, path)
    assert storage.load(path) == p
    for mute in (False, True):
        p.tracks[5].muted = mute
        out = tmp_path / f"効果音{mute}.mp4"
        render(p, out)
        left, right = channels(out)
        assert rms(left, 0.6) > 100 and rms(right, 0.65) < 30
        for at in (0.35, 1.0):
            assert (rms(right, at) > 100) is not mute
