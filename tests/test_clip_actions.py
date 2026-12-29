"""Frame-exact editing, real editor actions and proxy/export checks with synthetic media."""

from copy import deepcopy

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from fmx import clip_actions as actions
from fmx import storage
from fmx.model import Clip, History, Key, Project, Track, pose
from fmx.portrait import Motion
from fmx.preview import ProxyCache
from fmx.render import render
from tests.media import channels, probe, rgb_frames, rms
from tests.test_portrait import LIME, RED, faces, mouth_track, scene, speech  # noqa: F401
from tests.test_ui import choose, click, dialogs, settle, window  # noqa: F401


def test_copy_preserves_layers_and_transitions_and_never_shares_edits():
    p = Project()
    p.tracks[0].clips = [
        Clip(text="背景", length=32),
        Clip(text="手前", start=20, length=30, transition=12, transition_kind="iris", text_in="pop"),
    ]
    h = History(p)
    group = actions.capture(p, [(0, 1), (0, 0)])
    single = actions.capture(p, [(0, 1)])
    assert single.duplicate_at == 38
    h.apply(lambda w: actions.place(w, single, single.duplicate_at))
    assert h.project.tracks[0].clips[2].transition == 12
    h.undo()
    with pytest.raises(ValueError, match="切り替え"):
        h.apply(lambda w: actions.place(w, single, 90))
    assert h.project == p and not h.past and h.future
    h.apply(lambda w: actions.place(w, group, 90))
    assert [(c.start, c.text) for c in h.project.tracks[0].clips[2:]] == [(90, "背景"), (110, "手前")]
    assert h.project.tracks[0].clips[-1].transition_kind == "iris"
    assert h.project.tracks[0].clips[-1].text_in == "pop"
    assert not h.future


def test_reject_stale_copy_and_out_of_bounds_atomically(faces, speech, monkeypatch):  # noqa: F811
    p = scene(faces, speech)
    group = actions.capture(p, {(1, 0), (3, 0)})
    for case in ("variant", "track", "canvas", "day", "size"):
        work = deepcopy(p)
        if case == "variant":
            work.assets[1].path = str(faces[-1])
        if case == "track":
            work.tracks[3].name = "別の声"
        if case == "canvas":
            work.width += 2
        if case == "size":
            monkeypatch.setattr(storage, "MAX_BYTES", len(storage.project_bytes(work)))
        h = History(work)
        before = deepcopy(work)
        with pytest.raises(ValueError):
            h.apply(
                lambda w, case=case: actions.place(w, group, 86400 * p.fps - 1 if case == "day" else 90)
            )
        assert h.project == before and not h.past


def test_ripple_preserves_local_times_across_cut_and_roundtrip(tmp_path, faces, speech):  # noqa: F811
    p = scene(faces, speech, voice="ナレーション", motions=[Motion("jump", 52, 20)])
    caption = Clip(start=30, length=15, text="ここを削除")
    p.tracks[0].clips = [caption, Clip(start=45, length=15, text="次の字幕")]
    art = p.tracks[1].clips[0]
    art.keys = [Key(0, 1, 2, 1, 1), Key(89, 90, 91, 2, 0.5)]
    art.fade_in = 60
    p.tracks[4].muted = True
    p.tracks[4].clips = [Clip(asset=4, start=20, length=15), Clip(asset=4, start=35, length=30, speed=1.5)]
    p.tracks.append(
        Track("subtitle", "補足", [Clip(length=90, text="継続", text_in="pop", text_out="fade")])
    )
    h = History(p)
    h.apply(lambda w: actions.ripple(w, 30, 45))
    cut = h.project
    assert cut.duration == 75 and cut.tracks[0].clips[0].start == 30
    left, right = cut.tracks[1].clips
    assert left.end == right.start == 30
    assert right.portrait.motions[0].frame == 7 and right.portrait.voice == "ナレーション"
    assert pose(right, 0).x == pytest.approx(pose(art, 45).x)
    assert left.in_max == 0.5 and right.in_gain == 0.75
    assert cut.tracks[3].clips[1].offset == 1.5
    assert [(c.start, c.end, c.offset) for c in cut.tracks[4].clips] == [(20, 30, 0), (30, 50, 0.5)]
    assert [(c.text_in, c.text_out) for c in cut.tracks[5].clips] == [("pop", ""), ("", "fade")]
    path = tmp_path / "作品.fmx"
    storage.save(cut, path)
    assert storage.load(path) == cut
    h.undo()
    assert h.project == p
    h.redo()
    assert h.project == cut


def test_ripple_through_transition_keeps_progress():
    p = Project()
    p.tracks[0].clips = [
        Clip(text="先", length=50),
        Clip(text="後", start=20, length=60, transition=30, transition_kind="iris"),
    ]
    h = History(p)
    h.apply(lambda w: actions.ripple(w, 30, 40))
    first, second = h.project.tracks[0].clips[-2:]
    assert first.transition == second.transition == 10
    assert first.transition_max == pytest.approx(1 / 3)
    assert second.transition_gain == pytest.approx(2 / 3)
    assert second.transition_kind == "iris"


def test_paired_copy_ripple_and_mp4_agree_with_preview(app, tmp_path, faces, speech):  # noqa: F811
    p = scene(faces, speech, voice="ナレーション")
    h = History(p)
    copied = actions.capture(p, {(1, 0), (3, 0)})
    h.apply(lambda w: actions.place(w, copied, 90))
    h.apply(lambda w: actions.ripple(w, 0, 15))
    result = h.project
    assert result.duration == 165
    pt = result.tracks[1].clips[1].portrait
    assert pt == copied.items[0][1].portrait and pt is not copied.items[0][1].portrait
    sample = [0, 15, 16, 18, 20, 23, 33, 43, 74]
    frames = sample + [n + 90 for n in sample]
    expected = mouth_track(result, frames)
    assert set(expected) == {RED, LIME} and expected[: len(sample)] == expected[len(sample) :]
    proxy, movie = tmp_path / "preview.mp4", tmp_path / "export.mp4"
    cache = ProxyCache(tmp_path)
    cache.render(result, proxy, 320)
    cache.clear()
    render(result, movie)
    for path in (proxy, movie):
        video, audio = probe(path)
        assert int(video["nb_frames"]) == 165
        assert abs(float(audio["duration"]) - 5.5) < 0.05
        sound, _ = channels(path)
        assert rms(sound, 0.1) < 10 and rms(sound, 0.7) > 100
        assert rms(sound, 2.7) < 10 and rms(sound, 3.7) > 100
        pixels = rgb_frames(path, 320, 180, frames)
        i = (90 * 320 + 160) * 3
        for n, color in zip(frames, expected, strict=True):
            assert (pixels[n][i + 1] > 128) == (color == LIME), n


def test_real_group_shortcuts_cancel_and_save(window, tmp_path, monkeypatch):  # noqa: F811
    p = Project(width=320, height=180)
    p.tracks[0].clips = [Clip(text="先頭", start=5, length=15)]
    p.tracks.append(Track("subtitle", "別の字幕", [Clip(text="続き", start=12, length=20)]))
    p.tracks.insert(1, p.tracks.pop())
    window.replace(p)
    settle(window)
    tl = window.timeline
    ctrl = Qt.KeyboardModifier.ControlModifier
    left = Qt.MouseButton.LeftButton
    first = tl.rect(0, p.tracks[0].clips[0]).center()
    second = tl.rect(1, p.tracks[1].clips[0]).center()
    QTest.mouseClick(tl.viewport(), left, pos=first)
    QTest.mouseClick(tl.viewport(), left, ctrl, second)
    assert window.clip_selection() == {(0, 0), (1, 0)}
    QTest.keyClick(tl, Qt.Key.Key_C, ctrl)
    QTest.mouseClick(tl.viewport(), left, pos=QPoint(tl.horizontal(45), 12))
    QTest.keyClick(tl, Qt.Key.Key_V, ctrl)
    settle(window)
    assert window.clip_selection() == {(0, 1), (1, 1)}
    assert [t.clips[1].start for t in window.project.tracks[:2]] == [45, 52]
    QTest.keyClick(tl, Qt.Key.Key_D, ctrl)
    settle(window)
    assert [t.clips[2].start for t in window.project.tracks[:2]] == [72, 79]
    assert len(window.history.past) == 2
    click(window, "undo")
    before = window.project
    QTest.mouseClick(tl.viewport(), left, pos=first)
    with monkeypatch.context() as patch:
        patch.setattr(window, "ask", lambda *_: False)
        QTest.keyClick(tl, Qt.Key.Key_Delete, Qt.KeyboardModifier.ShiftModifier)
    assert window.project == before and window.history.future
    QTest.keyClick(tl, Qt.Key.Key_Delete, Qt.KeyboardModifier.ShiftModifier)
    settle(window)
    assert window.project.tracks[0].clips[0].start == 30 and window.current is None
    assert window.project.tracks[1].clips[0].start == 5 and window.frame == 5
    edited = window.project
    click(window, "undo")
    assert window.project == before
    click(window, "redo")
    assert window.project == edited
    file = tmp_path / "編集.fmx"
    choose(monkeypatch, "getSaveFileName", file)
    click(window, "saveAs")
    choose(monkeypatch, "getOpenFileName", file)
    click(window, "openProject")
    assert window.project == edited and window.copied_clips is None


def test_typing_keeps_shortcuts_and_single_paste_targets_compatible_track(window):  # noqa: F811
    p = Project()
    p.tracks[0].clips = [Clip(text="字幕")]
    p.tracks.append(Track("subtitle", "別トラック"))
    window.replace(p)
    window.select(0, 0)
    edit = window.inspector.controls["text"]
    edit.setFocus()
    edit.selectAll()
    ctrl = Qt.KeyboardModifier.ControlModifier
    QTest.keyClick(edit, Qt.Key.Key_C, ctrl)
    assert window.copied_clips is None
    QTest.keyClick(edit, Qt.Key.Key_D, ctrl)
    assert window.project == p and not window.history.past
    window.copy_clips()
    window.select(1, -1)
    window.paste_clips()
    assert not window.history.past
    window.select(5, -1)
    window.seek(70)
    window.paste_clips()
    assert window.current.text == "字幕" and window.current.start == 70
    assert QApplication.clipboard().text() == "字幕"


def test_multitrack_duplicate_confirm_cancel_and_roundtrip(window, faces, speech, tmp_path, monkeypatch):  # noqa: F811
    p = scene(faces, speech)
    p.tracks[1].clips.clear()
    p.tracks[2].clips = [
        Clip(asset=0, length=42),
        Clip(asset=1, start=30, length=90, transition=12, transition_kind="iris"),
    ]
    p.tracks[3].clips[0].start = 30
    p.tracks[0].clips = [Clip(start=35, length=70, text="字幕")]
    window.replace(p)
    settle(window)
    tl = window.timeline
    ctrl = Qt.KeyboardModifier.ControlModifier
    for lane, index in [(2, 1), (3, 0), (0, 0)]:
        point = tl.rect(lane, p.tracks[lane].clips[index]).center()
        QTest.mouseClick(tl.viewport(), Qt.MouseButton.LeftButton, ctrl, point)
    selection = {(2, 1), (3, 0), (0, 0)}
    assert window.clip_selection() == selection
    prompts = []
    with monkeypatch.context() as patch:
        patch.setattr(window, "ask", lambda msg: prompts.append(msg) or False)
        QTest.keyClick(tl, Qt.Key.Key_D, ctrl)
    assert "切り替え元も一緒に選択" in prompts[0]
    assert window.project == p and not window.history.past and window.clip_selection() == selection
    QTest.keyClick(tl, Qt.Key.Key_D, ctrl)
    settle(window)
    edited = window.project
    assert window.frame == 120 and window.clip_selection() == {(2, 2), (3, 1), (0, 1)}
    assert [edited.tracks[i].clips[-1].start for i in (2, 3, 0)] == [120, 120, 125]
    assert [c.transition for c in edited.tracks[2].clips] == [0, 12, 0]
    assert edited.tracks[3].clips[0].end == edited.tracks[3].clips[1].start
    assert edited.duration == 210 and len(window.history.past) == 1
    click(window, "undo")
    assert window.project == p
    click(window, "redo")
    assert window.project == edited
    path = tmp_path / "複製.fmx"
    choose(monkeypatch, "getSaveFileName", path)
    click(window, "saveAs")
    choose(monkeypatch, "getOpenFileName", path)
    click(window, "openProject")
    assert window.project == edited


def test_duplicate_requires_same_track_source_and_keeps_supported_transitions():
    p = Project()
    p.tracks[0].clips = [
        Clip(text="元", length=18),
        Clip(text="先頭", start=10, length=18, transition=8),
        Clip(text="続き", start=24, length=12, transition=4),
    ]
    p.tracks.append(
        Track("subtitle", "別", [Clip(text="長い", start=10, length=40), Clip(text="下地", start=50)])
    )
    copied = actions.capture(p, {(0, 1), (0, 2), (5, 0)})
    proposed, count = actions.plan_duplicate(p, copied)
    assert count == 1 and proposed.duplicate_at == 50
    assert copied.items[0][1].transition == 8
    h = History(p)
    with pytest.raises(ValueError, match="切り替え元も一緒に選択"):
        h.apply(lambda w: actions.place(w, copied, 50))
    assert not h.past
    h.apply(lambda w: actions.place(w, proposed, 50))
    assert [(c.start, c.transition) for c in h.project.tracks[0].clips[-2:]] == [(50, 0), (64, 4)]
    # Selecting the original lower layer, or existing coverage on the destination lane, suffices.
    full = actions.capture(p, {(0, 0), (0, 1), (0, 2), (5, 0)})
    assert actions.plan_duplicate(p, full) == (full, 0)
    p.tracks[0].clips.extend([Clip(start=50, length=4), Clip(start=54, length=4)])
    assert actions.plan_duplicate(p, copied) == (copied, 0)


def test_ctrl_click_removes_primary_and_last_selection(window):  # noqa: F811
    p = Project()
    p.tracks[0].clips = [Clip(text="一", length=20), Clip(text="二", start=20, length=20)]
    window.replace(p)
    settle(window)
    tl = window.timeline
    for index, expected in [(0, 0), (1, 1), (1, 0), (0, -1)]:
        point = tl.rect(0, p.tracks[0].clips[index]).center()
        QTest.mouseClick(
            tl.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, point
        )
        assert window.index == expected
    assert not window.clip_selection() and window.current is None and not window.history.past


def test_removed_base_asset_cannot_paste_reindexed_media(window, dialogs, faces, speech):  # noqa: F811
    p = scene(faces, speech)
    p.tracks[1].clips[0].portrait = None
    window.replace(p)
    window.select(1, 0)
    window.copy_clips()
    window.assets.setCurrentRow(0)
    click(window, "removeMedia")
    after = window.project
    assert after.assets[0] == p.assets[1] and not after.tracks[1].clips
    window.paste_clips()
    assert "参照素材" in dialogs[-1]
    assert window.project == after and len(window.history.past) == 1 and faces[0].is_file()


def test_ripple_warns_only_for_affected_transitions_and_bgm(window, faces, speech, monkeypatch):  # noqa: F811
    p = scene(faces, speech)
    p.tracks[0].clips = [Clip(text="切る", start=20, length=5)]
    p.tracks[1].clips.append(Clip(asset=1, start=15, length=55, transition=20))
    p.tracks[4].clips = [Clip(asset=4, length=80)]
    p.tracks[4].muted = True
    window.replace(p)
    window.select(0, 0)
    prompts = []
    monkeypatch.setattr(window, "ask", lambda msg: prompts.append(msg) or False)
    window.ripple_delete()
    assert "切り替え" in prompts[0] and "BGM" in prompts[0] and "ミュート" in prompts[0]
    assert window.project == p and not window.history.past
    quiet = actions.ripple_prompt(p, 80, 90)
    assert "切り替え" not in quiet and "BGM" not in quiet
    only_music = actions.ripple_prompt(p, 35, 40)
    assert "切り替え" not in only_music and "BGM" in only_music
