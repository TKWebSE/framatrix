"""Timeline edits performed inside one History.apply transaction."""

from copy import deepcopy
from dataclasses import dataclass, replace

from . import storage
from .model import Asset, Clip, require, transition_covered, trim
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
        end = max(c.end for _, c in self.items)
        # One shared translation preserves sync. Never pull other tracks into the original.
        if len(self.tracks) > 1:
            return end
        # An incoming transition needs a lower clip beneath its first frames.
        first = self.start
        overlap = max(c.transition for _, c in self.items if c.start == first)
        return end - overlap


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


def plan_duplicate(p, copied):
    """Return a proposed copy and how many unsupported transitions need consent to cut."""
    if len(copied.tracks) == 1 or not any(c.transition for _, c in copied.items):
        return copied, 0
    delta = copied.duplicate_at - copied.start
    lower = {lane: list(p.tracks[lane].clips) for lane in copied.tracks}
    items = []
    cuts = 0
    for lane, clip in copied.items:
        shifted = replace(clip, start=clip.start + delta)
        if clip.transition and not transition_covered(shifted, lower[lane]):
            clip = replace(clip, transition=0, transition_gain=0.0, transition_max=1.0)
            cuts += 1
        items.append((lane, clip))
        lower[lane].append(shifted)
    return replace(copied, items=tuple(items)), cuts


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


def ripple_prompt(p, start, end):
    count = 0
    transition = bgm = False
    for track in p.tracks:
        for clip in track.clips:
            if clip.start < end and start < clip.end:
                count += 1
                bgm |= track.kind == "bgm"
                transition |= bool(clip.transition and start < clip.start + clip.transition)
    lines = [
        f"全トラックで {start} f から {end} f の直前まで（{end - start} f）を詰めて削除しますか？",
        f"非表示・ミュートを含む {count} 件が削除または短縮され、後続のクリップが前に移動します。",
    ]
    if transition:
        lines.append("切り替え区間を含みます。切り替えの途中で映像が飛ぶことがあります。")
    if bgm:
        lines.append("BGM も同じ区間が削除され、つなぎ目で音が飛ぶことがあります。")
    return "\n".join(lines)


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
