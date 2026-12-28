"""Timeline edits performed inside one History.apply transaction."""

from copy import deepcopy
from dataclasses import dataclass

from . import storage
from .model import Asset, Clip, require, trim
from .portrait import pictures


@dataclass(frozen=True)
class ClipCopy:
    items: tuple[tuple[int, Clip], ...]
    tracks: dict[int, tuple[str, str]]
    sources: dict[int, Asset]
    canvas: tuple[int, int, int]

    @property
    def start(self):
        return min(c.start for _, c in self.items)

    @property
    def duplicate_at(self):
        # An incoming transition needs a lower clip beneath its first frames.
        first = self.start
        overlap = max(c.transition for _, c in self.items if c.start == first)
        return max(c.end for _, c in self.items) - overlap


def capture(p, selection):
    require(selection, "コピーするクリップを選択してください")
    items = []
    tracks = {}
    sources = {}
    # Preserve drawing order even when clips were selected in reverse.
    for lane, index in sorted(selection):
        track = p.tracks[lane]
        clip = track.clips[index]
        items.append((lane, deepcopy(clip)))
        tracks[lane] = (track.kind, track.name)
        for ref in pictures(clip):
            if ref is not None:
                sources[ref] = deepcopy(p.assets[ref])
    return ClipCopy(tuple(items), tracks, sources, (p.width, p.height, p.fps))


def place(p, copied, start, lane=-1):
    """Append independent clips and return their new selection coordinates."""
    require(
        copied.canvas == (p.width, p.height, p.fps), "画面サイズまたは FPS の変更後はコピーし直してください"
    )
    for ref, source in copied.sources.items():
        require(ref < len(p.assets) and p.assets[ref] == source, "参照素材の変更後はコピーし直してください")
    delta = start - copied.start
    placed = []
    for original, snapshot in copied.items:
        target = lane if lane >= 0 and len(copied.items) == 1 else original
        require(target < len(p.tracks), "貼り付け先のトラックがありません")
        track = p.tracks[target]
        kind, name = copied.tracks[original]
        if len(copied.items) > 1 or lane < 0:
            require(
                (track.kind, track.name) == (kind, name), "トラック構成の変更後はコピーし直してください"
            )
        require(track.kind == kind, "同じ種類のトラックを選択してください")
        clip = deepcopy(snapshot)
        clip.start += delta
        placed.append((target, len(track.clips)))
        track.clips.append(clip)
    storage.project_bytes(p)  # Check transitions, timeline limits and saveability before committing.
    return placed


def ripple(p, start, end):
    """Remove [start, end) from every lane, including hidden and muted tracks."""
    require(0 <= start < end <= p.duration, "削除区間が範囲外です")
    for track in p.tracks:
        kept = []
        for clip in track.clips:
            if clip.end <= start:
                kept.append(clip)
            elif clip.start >= end:
                clip.start -= end - start
                kept.append(clip)
            else:
                # Use original local times on both sides, including audio offsets,
                # fade gain, key interpolation and portrait motion origins.
                if clip.start < start:
                    left = trim(clip, 0, clip.end - start, p.fps)
                    if clip.end > end:
                        left.text_out = ""
                    kept.append(left)
                if clip.end > end:
                    right = trim(clip, end - clip.start, 0, p.fps)
                    right.start = start
                    if clip.start < start:
                        right.text_in = ""
                    kept.append(right)
        track.clips = kept
    storage.project_bytes(p)
