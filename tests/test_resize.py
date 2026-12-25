"""Changing the frame size keeps subtitles readable (issue #3)."""

from fmx.model import Clip, Project, resize, validate


def test_aspect_round_trips_keep_subtitle_size():
    p = Project()
    p.tracks[0].clips.append(Clip(text="字幕", size=72, outline=3))
    for _ in range(3):
        resize(p, 1080, 1920)
        resize(p, 1920, 1080)
    c = p.tracks[0].clips[0]
    assert (c.size, c.outline) == (72, 3)
    resize(p, 1280, 720)  # A smaller frame still shrinks text in proportion.
    assert (c.size, c.outline) == (48, 2)
    validate(p)
