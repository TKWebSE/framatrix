"""SubRip timing, project history, and real Qt dialog round trips."""

import pytest
from PySide6.QtWidgets import QApplication

from fmx import srt, storage
from fmx.model import Clip, History, Project, Track
from fmx.srt_dialog import SrtDialog
from tests.test_ui import choose, click, settle

pytest_plugins = ["tests.test_ui"]

TIMING = "00:00:00,500 --> 00:00:01,500"
SOURCE = f"1\r\n{TIMING}\r\n海を見に\r\n行こう。\r\n\r\n2\r\n00:00:02,000 --> 00:00:03,100\r\n到着！"


@pytest.mark.parametrize("fps", [1, 23, 24, 25, 29, 30, 50, 60])
def test_exact_frame_roundtrip(fps):
    p = Project(fps=fps)
    for start in [0, 1, fps * 60 - 1, fps * 3600 + 17, 86400 * fps - 1]:
        draft, _ = srt.preview([Clip(start=start, length=1, text="一コマ")], fps)
        (cue,) = srt.parse(draft.encode(), p)
        assert (cue.start, cue.end, cue.text) == (start, start + 1, "一コマ")


def test_stable_duplicates_overlaps_gaps_bom_and_short_intervals():
    text = f"\n\n7\n{TIMING}\n先\n \n\n7\n{TIMING}\n後\n\n00:00:00.001 --> 00:00:00.002\n短"
    clips = srt.parse(text.encode("utf-8-sig"), Project(fps=25))
    assert [(c.text, c.start, c.end) for c in clips] == [("短", 0, 1), ("先", 13, 38), ("後", 13, 38)]
    draft, summary = srt.preview(clips, 25)
    assert "重なり 1" in summary
    assert srt.parse(draft.encode(), Project(fps=25)) == clips


@pytest.mark.parametrize(
    "text",
    [
        "",
        "  \n",
        "1\n時刻なし",
        TIMING,
        TIMING + "\n\0",
        TIMING + "\n" + "字" * 4097,
        TIMING + "\n本文\n2\n" + TIMING + "\n次",
        "00:60:00,000 --> 01:01:01,000\n時刻",
        "00:00:02,000 --> 00:00:01,000\n逆",
        "00:00:02,000 --> 00:00:02,000\n同時",
        "23:59:59,999 --> 24:00:00,000\n丸め",
        "00:00:01,000 --> 24:00:00,001\n超過",
    ],
)
def test_rejects_invalid_drafts(text):
    with pytest.raises(ValueError):
        srt.parse(text.encode(), Project())


def test_limits_and_hidden_captions():
    p = Project()
    with pytest.raises(ValueError, match="UTF-8"):
        srt.parse(b"\xff", p)
    with pytest.raises(ValueError, match="MiB"):
        srt.parse(b"x" * (srt.MAX_BYTES + 1), p)
    with pytest.raises(ValueError, match="2000"):
        srt.parse((TIMING + "\n字\n\n").encode() * 2001, p)
    (long,) = srt.parse((TIMING + "\n" + "字" * 4096).encode(), p)
    assert len(long.text) == 4096
    p.tracks[0].clips = [long, Clip(text="非表示", muted=True)]
    p.tracks.append(Track("subtitle", "予備", [Clip(text="予備")], True))
    assert srt.visible(p) == [long]
    with pytest.raises(ValueError, match="空行"):
        srt.preview([Clip(text="上\n\n下")], 30)


def test_unsavable_import_is_one_atomic_history_edit(monkeypatch):
    p = Project()
    history = History(p)
    monkeypatch.setattr(storage, "MAX_BYTES", len(storage.project_bytes(p)))
    with pytest.raises(ValueError):
        history.apply(lambda work: srt.insert(work, srt.parse(SOURCE.encode(), work)))
    assert history.project is p and not history.past


def open_srt(window):
    click(window, "srt", wait=False)
    dialog = QApplication.activeModalWidget()
    assert isinstance(dialog, SrtDialog)
    return dialog


def test_editor_import_cancel_edit_undo_save_reopen_and_export(window, tmp_path, monkeypatch):
    path = tmp_path / "日本語.srt"
    original = SOURCE.encode("utf-8-sig")
    path.write_bytes(original)
    click(window, "addText")
    previous = window.project
    choose(monkeypatch, "getOpenFileName", path)
    dialog = open_srt(window)
    click(dialog, "srtPick", wait=False)
    assert "海を見に" in dialog.view.toPlainText() and window.project == previous
    click(dialog, "srtClose", wait=False)
    assert window.project == previous
    dialog = open_srt(window)
    click(dialog, "srtPick", wait=False)
    click(dialog, "srtCommit", wait=False)
    settle(window)
    assert window.project.tracks[1:] == previous.tracks
    assert window.current.text == "海を見に\n行こう。" and window.frame == 15
    click(window, "undo")
    assert window.project == previous
    click(window, "redo")
    window.select(0, 0)
    window.inspector.controls["text"].setPlainText("編集した字幕")
    click(window, "applyClip")
    saved = tmp_path / "検証.fmx"
    choose(monkeypatch, "getSaveFileName", saved)
    click(window, "saveAs")
    choose(monkeypatch, "getOpenFileName", saved)
    click(window, "openProject")
    assert window.project.tracks[0].clips[0].text == "編集した字幕"
    dialog = open_srt(window)
    dialog.mode.setCurrentIndex(1)
    assert "字幕を入力" in dialog.draft
    dialog.track.setCurrentIndex(1)
    assert "字幕を入力" not in dialog.draft
    choose(monkeypatch, "getSaveFileName", path)
    click(dialog, "srtCommit", wait=False)
    assert "同名" in dialog.summary.text() and path.read_bytes() == original
    choose(monkeypatch, "getSaveFileName", tmp_path / "書き出し")
    click(dialog, "srtCommit", wait=False)
    result = tmp_path / "書き出し.srt"
    assert result.read_bytes().startswith(b"\xef\xbb\xbf1\r\n")
    assert srt.read(result, window.project) == window.project.tracks[0].clips
    assert path.read_bytes() == original and window.project == window.saved
