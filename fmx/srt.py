"""Bounded, local SubRip interchange. Timeline intervals are half-open."""

import os
import re

from . import storage
from .model import Clip, Track, require

MAX_BYTES = 2 * 1024 * 1024
MAX_CUES = 2000
STAMP = r"([0-9]{2}):([0-5][0-9]):([0-5][0-9])[,.]([0-9]{3})"
TIMING = re.compile(rf"{STAMP}[ \t]*-->[ \t]*{STAMP}")


def _ms(h, m, s, ms):
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms)


def timestamp(frame, fps):
    # Round absolute boundaries, never accumulate rounded clip lengths.
    seconds, ms = divmod((frame * 1000 + fps // 2) // fps, 1000)
    minutes, sec = divmod(seconds, 60)
    hours, minute = divmod(minutes, 60)
    return f"{hours:02}:{minute:02}:{sec:02},{ms:03}"


def _check_text(text, n):
    require(0 < len(text) <= 4096, f"字幕 {n} の本文は1〜4096文字にしてください。")
    require("\0" not in text, f"字幕 {n} に無効な文字があります。")
    for line in text.split("\n"):
        require(line.strip(), f"字幕 {n} に空行があります。字幕を分割してください。")
        require(
            not TIMING.fullmatch(line.strip()),
            f"字幕 {n} の途中に時刻行があります。空行で区切ってください。",
        )


def parse(data, project):
    require(len(data) <= MAX_BYTES, "SRT は 2 MiB 以下にしてください。")
    try:
        text = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError as error:
        raise ValueError("UTF-8 の SRT を選択してください。BOM 付きにも対応しています。") from error
    require(text.strip(), "SRT に字幕がありません。")
    fps = project.fps
    clips = []
    for block in re.split(r"\n(?:[ \t]*\n)+", text.strip("\n")):
        if not block.strip():
            continue
        n = len(clips) + 1
        require(n <= MAX_CUES, f"一度に取り込める字幕は {MAX_CUES} 件までです。")
        timing, _, body = block.partition("\n")
        if re.fullmatch(r"[0-9]+", timing.strip()):
            timing, _, body = body.partition("\n")
        match = TIMING.fullmatch(timing.strip())
        require(match, f"字幕 {n} の時刻を確認してください。例  00:00:01,000 --> 00:00:03,000")
        fields = match.groups()
        start_ms, end_ms = _ms(*fields[:4]), _ms(*fields[4:])
        require(start_ms < end_ms <= 86_400_000, f"字幕 {n} の終了は開始より後、24時間以内にしてください。")
        start = (start_ms * fps + 500) // 1000
        end = (end_ms * fps + 500) // 1000
        require(start < 86400 * fps, f"字幕 {n} の開始が丸め後に24時間以上になります。")
        _check_text(body, n)
        clips.append(
            Clip(
                start=start,
                length=max(1, end - start),
                text=body,
                size=max(12, round(min(project.width, project.height) / 15)),
                y=project.height * 0.32,
            )
        )
    return sorted(clips, key=lambda clip: clip.start)


def read(path, project):
    path = storage.local(path)
    require(path.suffix.lower() == ".srt" and path.is_file(), "ローカルの SRT ファイルを選択してください。")
    with path.open("rb") as source:
        return parse(source.read(MAX_BYTES + 1), project)


def insert(project, clips, name="SRT 字幕"):
    require(len(project.tracks) < 256, "トラック数の上限に達しています。")
    project.tracks.insert(0, Track("subtitle", name, clips))
    storage.project_bytes(project)  # Reject an unsavable edit inside History.apply.


def visible(project, lane=None):
    clips = []
    for index, track in enumerate(project.tracks):
        if lane is not None and lane != index:
            continue
        if track.kind == "subtitle" and not track.muted:
            clips.extend(c for c in track.clips if not c.muted)
            require(len(clips) <= MAX_CUES, f"字幕は {MAX_CUES} 件までです。トラックを選んでください。")
    return sorted(clips, key=lambda c: c.start)


def preview(clips, fps):
    require(clips, "対象の字幕がありません。")
    entries = []
    overlaps = last = size = 0
    for n, clip in enumerate(clips, 1):
        text = clip.text.replace("\r\n", "\n").replace("\r", "\n")
        _check_text(text, n)
        overlaps += clip.start < last
        last = max(last, clip.end)
        timing = f"{timestamp(clip.start, fps)} --> {timestamp(clip.end, fps)}"
        entry = f"{n}\n{timing}\n{text}\n\n"
        size += len(entry.replace("\n", "\r\n").encode("utf-8"))
        require(size + 3 <= MAX_BYTES, "SRT 書き出しは 2 MiB 以下にしてください。")
        entries.append(entry)
    summary = f"{len(clips)} 件　{fps} fps　最終時刻 {timestamp(last, fps)}"
    if overlaps:
        summary += f"　重なり {overlaps} 件（重複も保持）"
    return "".join(entries), summary


def write(project, path, text):
    data = text.replace("\n", "\r\n").encode("utf-8-sig")
    require(len(data) <= MAX_BYTES, "SRT 書き出しは 2 MiB 以下にしてください。")
    with storage.output(project, path, ".srt", False) as partial:
        with storage.scratch_writer(partial) as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
