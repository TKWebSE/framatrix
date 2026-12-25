"""Range errors say which value is wrong (issue #5)."""

import re

import pytest

from fmx.model import Clip, Key, Project, split, validate


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("length", 0, "長さが範囲外です"),
        ("speed", 5.0, "速度が範囲外です（0.25 〜 4 倍）"),
        ("fade_in", 200, "フェードインが範囲外です"),
        ("size", 2, "文字サイズが範囲外です"),
    ],
)
def test_range_errors_name_the_value(field, value, message):
    p = Project()
    p.tracks[0].clips.append(Clip(text="字幕", length=90))
    setattr(p.tracks[0].clips[0], field, value)
    with pytest.raises(ValueError, match=re.escape(message)):
        validate(p)


def test_split_and_keyframe_errors_are_named():
    with pytest.raises(ValueError, match="分割位置"):
        split(Clip(length=90), 0, 30)
    p = Project()
    p.tracks[0].clips.append(Clip(text="字幕", length=60, keys=[Key(10, 0, 0, 1, 1), Key(80, 0, 0, 1, 1)]))
    with pytest.raises(ValueError, match="キーフレームの位置"):
        validate(p)
