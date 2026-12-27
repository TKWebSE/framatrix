"""Talking character pictures (立ち絵): lip sync, blinks and short motion presets.

Every value is worked out per frame from the project alone, so still frames, playback
proxies and MP4 export draw exactly the same picture. FRAMATRIX ships no character art:
users import their own transparent PNGs (base, mouth open, eyes closed, both) and record
the artist's terms in the asset credits.
"""

import math
from array import array
from dataclasses import dataclass, field

# Motion kinds and their names in the inspector. Order is the menu order.
MOTIONS = {
    "jump": "ジャンプ",
    "bounce": "バウンス",
    "pop": "ポップ（表情の切り替えに）",
    "spin": "回転",
    "enter_left": "左から登場",
    "enter_right": "右から登場",
    "exit_left": "左へ退場",
    "exit_right": "右へ退場",
}
# Kinds whose effect lasts after they end (or before they start, for an entrance).
LASTING = ("spin", "enter_left", "enter_right", "exit_left", "exit_right")
DEFAULTS = dict(
    jump=dict(length=12, power=8.0, turn=0.0),
    bounce=dict(length=24, power=5.0, turn=0.0),
    pop=dict(length=8, power=8.0, turn=0.0),
    spin=dict(length=18, power=0.0, turn=360.0),
    enter_left=dict(length=15, power=0.0, turn=0.0),
    enter_right=dict(length=15, power=0.0, turn=0.0),
    exit_left=dict(length=15, power=0.0, turn=0.0),
    exit_right=dict(length=15, power=0.0, turn=0.0),
)
MAX_MOTIONS = 64

# Lip sync reads the narration at this rate. Loudness only, never content.
SAMPLE_RATE = 8000
# A frame opens the mouth when it is voiced and close to the loudest frame nearby, so the
# mouth flaps with the syllables instead of staying open for a whole sentence.
NEIGHBOURS = 3
OPEN_RATIO = 0.6
BLINK_SECONDS = 0.12
# Narration is decoded in blocks of this many frames of each narration clip.
BLOCK = 64


@dataclass
class Motion:
    kind: str = "jump"
    frame: int = 0  # Clip-local start frame. May lie outside the clip after a split.
    length: int = 12
    power: float = 8.0  # Percent: of the frame height (jump, bounce) or of the size (pop).
    turn: float = 0.0  # Degrees (spin).


@dataclass
class Portrait:
    # Asset indices of image variants with the same size as the clip's own image, which
    # shows the eyes open and the mouth closed. None means "keep the base picture".
    mouth_open: int | None = None
    eyes_closed: int | None = None
    eyes_closed_mouth_open: int | None = None
    lip_sync: bool = True
    voice: str = ""  # Name of the narration track to follow. Empty follows every one.
    level: float = -40.0  # dBFS. Quieter narration keeps the mouth closed.
    blink_every: float = 4.0  # Average seconds between blinks. 0 turns blinking off.
    blink_seed: int = 0  # Changes the blink timing without changing its rhythm.
    motions: list[Motion] = field(default_factory=list)


def variants(portrait):
    return [
        i
        for i in (portrait.mouth_open, portrait.eyes_closed, portrait.eyes_closed_mouth_open)
        if i is not None
    ]


def pictures(c):
    """Every asset a clip may show, base first, without duplicates."""
    found = [c.asset]
    if c.portrait is not None:
        found += [i for i in variants(c.portrait) if i not in found]
    return found


def picture(c, talking, blinking):
    """Asset to show for the mouth and eye state. Missing variants fall back gracefully."""
    pt = c.portrait
    if pt is None:
        return c.asset
    if talking and blinking and pt.eyes_closed_mouth_open is not None:
        return pt.eyes_closed_mouth_open
    if talking and pt.mouth_open is not None:
        return pt.mouth_open
    if blinking and pt.eyes_closed is not None:
        return pt.eyes_closed
    return c.asset


def lip_syncs(pt):
    return pt.lip_sync and (pt.mouth_open is not None or pt.eyes_closed_mouth_open is not None)


# ---------------------------------------------------------------- blinks


def _unit(seed, slot):
    """splitmix64 of (seed, slot) as a number in [0, 1). Same on every machine."""
    z = (seed * 0x9E3779B97F4A7C15 + slot * 0xBF58476D1CE4E5B9 + 0x94D049BB133111EB) % 2**64
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) % 2**64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) % 2**64
    return (z ^ (z >> 31)) / 2**64


def blinking(pt, frame, fps):
    """Blinks follow the timeline frame, so splitting or trimming a clip keeps them in place."""
    if pt is None or pt.blink_every <= 0 or (pt.eyes_closed is None and pt.eyes_closed_mouth_open is None):
        return False
    closed = max(1, round(BLINK_SECONDS * fps))
    period = max(4 * closed, round(pt.blink_every * fps))
    slot = frame // period
    start = slot * period + round((0.25 + 0.5 * _unit(pt.blink_seed, slot)) * (period - closed))
    return start <= frame < start + closed


# ---------------------------------------------------------------- lip sync


def voices(p, pt):
    """Narration clips that drive the mouth: unmuted, audible, on the chosen track(s)."""
    for track in p.tracks:
        if track.kind != "narration" or track.muted or (pt.voice and track.name != pt.voice):
            continue
        for c in track.clips:
            if c.asset is not None and not c.muted and c.volume > 0 and p.assets[c.asset].audio:
                yield c


def levels(p, pt, a, b, decode, weight):
    """Linear RMS loudness of the chosen narration for timeline frames a .. b-1.

    decode(asset, start_seconds, seconds) returns mono float samples at SAMPLE_RATE.
    weight(clip, local_frame) is the clip's volume and fade at that frame. Audio is read in
    blocks fixed to each narration clip, so a frame measures the same samples however the
    timeline is cut into still frames, proxy segments or a full export.
    """
    result = [0.0] * (b - a)
    for v in voices(p, pt):
        first, last = max(a, v.start), min(b, v.end)
        step = v.speed / p.fps  # Source seconds per timeline frame.
        blocks = {}
        for n in range(first, last):
            local = n - v.start
            block, inside = divmod(local, BLOCK)
            if block not in blocks:
                frames = min(BLOCK, v.length - block * BLOCK)
                blocks[block] = decode(p.assets[v.asset], v.offset + block * BLOCK * step, frames * step)
            samples = blocks[block]
            chunk = samples[round(inside * step * SAMPLE_RATE) : round((inside + 1) * step * SAMPLE_RATE)]
            if chunk:
                value = math.sqrt(sum(s * s for s in chunk) / len(chunk)) * weight(v, local)
                result[n - a] = max(result[n - a], value)
    return result


def mouths(p, pt, a, b, decode, weight):
    """Open (True) or closed mouth for timeline frames a .. b-1. Silence keeps it closed."""
    if not lip_syncs(pt):
        return [False] * (b - a)
    lo = max(0, a - NEIGHBOURS)
    loud = levels(p, pt, lo, b + NEIGHBOURS, decode, weight)
    threshold = 10 ** (pt.level / 20)
    result = []
    for n in range(a, b):
        i = n - lo
        value = loud[i]
        peak = max(loud[max(0, i - NEIGHBOURS) : i + NEIGHBOURS + 1])
        result.append(value >= threshold and value >= OPEN_RATIO * peak)
    return result


def samples_from(raw):
    data = array("f")
    data.frombytes(raw[: len(raw) // 4 * 4])
    return data


# ---------------------------------------------------------------- motion


def _ease_out(t):
    return 1 - (1 - t) ** 3


def _ease_in(t):
    return t**3


def _ease_in_out(t):
    return 4 * t**3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


@dataclass
class Movement:
    lift: float = 0.0  # Pixels up (project scale).
    turn: float = 0.0  # Extra degrees.
    grow: float = 1.0  # Extra scale factor.
    side: float = 0.0  # -1 fully out to the left, +1 fully out to the right.


def movement(pt, n, height):
    """Combined motion at clip-local frame n. Independent of keyframes, mouth and blinks."""
    result = Movement()
    if pt is None:
        return result
    for m in pt.motions:
        t = (n - m.frame + 1) / m.length  # 1 on the motion's last frame.
        during = m.frame <= n < m.frame + m.length
        after = n >= m.frame + m.length
        if m.kind == "jump" and during:
            result.lift += m.power / 100 * height * 4 * t * (1 - t)
        elif m.kind == "bounce" and during:
            result.lift += m.power / 100 * height * abs(math.sin(3 * math.pi * t)) * (1 - t)
        elif m.kind == "pop" and during:
            result.grow *= 1 + m.power / 100 * math.sin(math.pi * t)
        elif m.kind == "spin":
            result.turn += m.turn * (1 if after else _ease_in_out(t) if during else 0)
        elif m.kind.startswith("enter_"):
            away = 0 if after else 1 - _ease_out(t) if during else 1
            result.side += away * (-1 if m.kind == "enter_left" else 1)
        elif m.kind.startswith("exit_"):
            away = 1 if after else _ease_in(t) if during else 0
            result.side += away * (-1 if m.kind == "exit_left" else 1)
    result.side = max(-1.0, min(1.0, result.side))
    return result


def offstage(side, x, reach, width):
    """Horizontal shift that moves a picture centred at x (offset from the middle) off-screen."""
    if side < 0:
        return side * (width / 2 + x + reach)
    if side > 0:
        return side * (width / 2 - x + reach)
    return 0.0


# ---------------------------------------------------------------- editing helpers


def shift(pt, left, length):
    """Trim support: keep motions in place on the timeline, drop transient ones that fall off."""
    if pt is None:
        return None
    kept = []
    for m in pt.motions:
        frame = m.frame - left
        if m.kind not in LASTING and (frame + m.length <= 0 or frame >= length):
            continue
        kept.append(Motion(m.kind, frame, m.length, m.power, m.turn))
    return Portrait(**{**vars(pt), "motions": kept})


def retime(pt, ratio):
    if pt is not None:
        for m in pt.motions:
            m.frame = round(m.frame * ratio)
            m.length = max(1, round(m.length * ratio))


def drop_asset(p, index):
    """Follow the library when an asset is removed: forget it, renumber the rest."""
    for track in p.tracks:
        for c in track.clips:
            pt = c.portrait
            if pt is None:
                continue
            for name in ("mouth_open", "eyes_closed", "eyes_closed_mouth_open"):
                value = getattr(pt, name)
                if value == index:
                    setattr(pt, name, None)
                elif value is not None and value > index:
                    setattr(pt, name, value - 1)


def check(p, track, c, number, require, string):
    """Validate a clip's portrait. model.validate passes its own helpers to avoid an import cycle."""
    pt = c.portrait
    require(type(pt) is Portrait, "立ち絵の設定が不正です")
    base = p.assets[c.asset] if c.asset is not None else None
    require(
        base is not None and base.kind == "image" and track.kind in ("video", "overlay"),
        "立ち絵は映像・オーバーレイトラックの画像クリップに設定してください",
    )
    for name, title in (
        ("mouth_open", "口開き"),
        ("eyes_closed", "目閉じ"),
        ("eyes_closed_mouth_open", "目閉じ・口開き"),
    ):
        value = getattr(pt, name)
        if value is None:
            continue
        number(value, 0, len(p.assets) - 1, True, f"{title}の画像の番号")
        other = p.assets[value]
        require(other.kind == "image", f"{title}には画像を選んでください")
        require(
            (other.width, other.height) == (base.width, base.height),
            f"{title}の画像は基本の画像と同じ大きさ（{base.width}×{base.height}）にしてください",
        )
    require(type(pt.lip_sync) is bool)
    string(pt.voice, 128)
    number(pt.level, -80, -5, name="口を開く音量", unit=" dBFS")
    number(pt.blink_every, 0, 60, name="まばたきの間隔", unit=" 秒")
    number(pt.blink_seed, 0, 2**31 - 1, True, "まばたきの並び")
    require(type(pt.motions) is list and len(pt.motions) <= MAX_MOTIONS, "動きは64個までです")
    limit = 86400 * p.fps
    for m in pt.motions:
        require(type(m) is Motion and type(m.kind) is str and m.kind in MOTIONS, "動きの種類が不正です")
        number(m.frame, -limit, limit, True, "動きの開始", " f")
        number(m.length, 1, limit, True, "動きの長さ", " f")
        number(m.power, 0, 100, name="動きの強さ", unit=" %")
        number(m.turn, -3600, 3600, name="回転量", unit="°")
