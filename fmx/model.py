"""Version 1 timeline. All timeline positions are integral frames, out points exclusive."""

import math
import re
from bisect import bisect_right
from copy import deepcopy
from dataclasses import dataclass, field, replace

from . import portrait as portraits
from .fonts import KEYS as FONT_KEYS
from .portrait import Portrait


@dataclass(frozen=True)
class Credit:
    author: str = ""
    source: str = ""
    terms: str = ""
    conditions: str = ""
    notice: str = ""
    parent_id: str = ""
    confirmed: bool = False


@dataclass(frozen=True)
class Speech:
    script: str
    speaker: str
    uuid: str | None
    style: str
    key: int
    tuning: str = ""


@dataclass
class Asset:
    path: str
    kind: str
    duration: float
    width: int = 0
    height: int = 0
    audio: bool = False
    credit: Credit = field(default_factory=Credit)
    image_digest: str = ""
    speech: Speech | None = None


@dataclass
class Key:
    frame: int
    x: float
    y: float
    scale: float
    opacity: float


# How a clip with a transition enters over the preceding shot. Labels are shown in the inspector.
TRANSITIONS = {
    "dissolve": "ディゾルブ（重ねて徐々に）",
    "dip_black": "暗転（黒をはさむ）",
    "dip_white": "ホワイトアウト（白をはさむ）",
    "wipe_from_left": "ワイプ（左から）",
    "wipe_from_right": "ワイプ（右から）",
    "wipe_from_top": "ワイプ（上から）",
    "wipe_from_bottom": "ワイプ（下から）",
    "slide_from_right": "スライドイン（右から）",
    "slide_from_left": "スライドイン（左から）",
    "slide_from_bottom": "スライドイン（下から）",
    "slide_from_top": "スライドイン（上から）",
    "zoom_in": "ズームイン（小さく現れる）",
    "zoom_out": "ズームアウト（大きく現れる）",
    "iris": "円形に広がる",
}

# How a caption appears and leaves. "" keeps the plain cut of older files.
CAPTION_MOTIONS = {
    "": "なし",
    "typewriter": "1文字ずつ",
    "fade": "ふわっと",
    "pop": "ポップ（弾む）",
    "rise": "下から",
}


@dataclass
class Clip:
    asset: int | None = None
    start: int = 0
    length: int = 90
    offset: float = 0.0
    speed: float = 1.0
    text: str = ""
    x: float = 0
    y: float = 0
    scale: float = 1.0
    rotation: float = 0
    opacity: float = 1.0
    cover: bool = False
    brightness: float = 0
    contrast: float = 1.0
    saturation: float = 1.0
    volume: float = 1.0
    muted: bool = False
    fade_in: int = 0
    fade_out: int = 0
    transition: int = 0
    size: int = 72
    color: str = "#ffffff"
    outline: int = 3
    box: bool = True
    # Caption style, version 3 of the file format. Defaults draw exactly like version 1.
    font: str = ""
    outline_color: str = "#000000"
    shadow: int = 0
    shadow_color: str = "#000000"
    glow: int = 0
    glow_color: str = "#ffffff"
    box_color: str = "#000000"
    keys: list[Key] = field(default_factory=list)
    # Preserve gain at cuts through partial fades.
    in_gain: float = 0.0
    out_gain: float = 0.0
    in_max: float = 1.0
    out_max: float = 1.0
    transition_gain: float = 0.0
    transition_max: float = 1.0
    # Version 4 of the file format. The default is the dissolve that older files describe.
    transition_kind: str = "dissolve"
    # Talking character picture (立ち絵), version 5 of the file format. None for every other clip.
    portrait: Portrait | None = None
    # Version 6. Caption entrance and exit, and how many frames each takes.
    text_in: str = ""
    text_out: str = ""
    text_frames: int = 12

    @property
    def end(self):
        return self.start + self.length


@dataclass
class Track:
    kind: str
    name: str
    clips: list[Clip] = field(default_factory=list)
    muted: bool = False


TITLES = dict(
    subtitle="字幕",
    overlay="オーバーレイ",
    video="映像",
    narration="ナレーション",
    bgm="BGM",
    se="SE（効果音）",
)
KINDS = dict(
    subtitle=("text",),
    video=("image", "video"),
    overlay=("image", "video"),
    narration=("audio",),
    bgm=("audio",),
    se=("audio",),
)


@dataclass(frozen=True)
class Promotion:
    title: str
    genre: str
    work_url: str
    referral: str
    # Files from before the switch always showed the advertising label. Keep that for them.
    advert: bool = True


@dataclass
class Project:
    version: int = 1
    width: int = 1920
    height: int = 1080
    fps: int = 30
    background: str = "#101218"
    assets: list[Asset] = field(default_factory=list)
    tracks: list[Track] = field(
        default_factory=lambda: [Track(k, v) for k, v in TITLES.items() if k != "se"]
    )

    font_credit: Credit = field(default_factory=Credit)
    promotion: Promotion | None = None

    @classmethod
    def fresh(cls, **kwargs):
        """New editor projects include SE. Leave existing five-lane layouts intact."""
        return cls(tracks=[Track(k, v) for k, v in TITLES.items()], **kwargs)

    @property
    def duration(self):
        return max((c.end for t in self.tracks for c in t.clips), default=0)


def require(ok, reason="プロジェクトの形式が不正です"):
    if not ok:
        raise ValueError(reason)


def number(n, low, high, integer=False, name="数値", unit=""):
    require(
        type(n) in ((int,) if integer else (int, float)) and low <= n <= high,
        f"{name}が範囲外です（{_show(low)} 〜 {_show(high)}{unit}）",
    )


def _show(n):
    return f"{n:g}" if type(n) is float else str(n)


def string(value, limit):
    require(type(value) is str and len(value) <= limit and "\0" not in value)
    value.encode("utf-8")


def check_color(color):
    require(
        type(color) is str and re.fullmatch("#[a-fA-F0-9]{6}", color), "色は #RRGGBB で入力してください"
    )


def check_public_url(value):
    """Validate plain display text. There are no network adapters or link handlers."""
    from urllib.parse import urlsplit

    string(value, 2048)
    if not value:
        return
    error = "公開用の HTTPS URL を入力してください。内部アドレスは使えません。"
    require(all(c.isprintable() and not c.isspace() and c != "\\" for c in value), error)
    try:
        parts = urlsplit(value)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        raise ValueError(error) from None
    labels = host.split(".")
    require(
        parts.scheme == "https"
        and port in (None, 443)
        and parts.username is None
        and len(host) <= 253
        and len(labels) > 1
        and re.fullmatch("[a-z]{2,63}", labels[-1])
        and all(re.fullmatch("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)
        and labels[-1]
        not in ("localhost", "local", "lan", "internal", "home", "intranet", "arpa", "corp", "onion"),
        error,
    )


def validate_promotion(promo):
    require(type(promo) is Promotion and type(promo.advert) is bool)
    string(promo.title, 24)
    require(
        promo.title.strip() and promo.title.replace("　", " ").isprintable(), "作品名を入力してください。"
    )
    # The genre is optional metadata. It is never read aloud on its own.
    string(promo.genre, 16)
    require(
        not promo.genre or promo.genre.replace("　", " ").isprintable(), "ジャンルに制御文字は使えません。"
    )
    check_public_url(promo.work_url)
    check_public_url(promo.referral)
    # A referral link is a rewarded introduction. It must never be published as non-advertising.
    require(promo.advert or not promo.referral, "紹介リンクがあるときは広告・PRとして表示してください。")


def validate_credit(c):
    from urllib.parse import urlsplit

    require(type(c) is Credit and type(c.confirmed) is bool)
    for value, limit in (
        (c.author, 160),
        (c.source, 1024),
        (c.terms, 1024),
        (c.conditions, 2000),
        (c.notice, 2000),
        (c.parent_id, 128),
    ):
        string(value, limit)
        require(all(ch.isprintable() or ch in "　\n" for ch in value), "クレジットに制御文字は使えません")
    for value in (c.source, c.terms):
        if value:
            try:
                url = urlsplit(value)
                port = url.port
            except ValueError:
                raise ValueError("出典または規約の URL が不正です") from None
            require(
                url.scheme in ("http", "https")
                and port != 0
                and url.hostname
                and url.username is None
                and not any(ch.isspace() or ch == "\\" for ch in value),
                "出典と規約には http または https の URL を指定してください",
            )
    require(
        all("\n" not in v for v in (c.author, c.parent_id)), "作者名と親作品 ID は1行で入力してください"
    )


def transition_covered(c, lower_clips):
    """A transition needs continuous coverage by earlier layers on the same track."""
    boundary = c.start
    for lower in sorted(lower_clips, key=lambda shot: shot.start):
        if lower.start > boundary:
            break
        boundary = max(boundary, lower.end)
        if boundary >= c.start + c.transition:
            return True
    return False


def validate(p):
    from .storage import MEDIA, check_path

    require(type(p.version) is int and p.version == 1, "未対応のプロジェクトバージョンです")
    for dim in (p.width, p.height):
        number(dim, 64, 3840, True, "解像度")
        require(dim % 2 == 0, "解像度は偶数で指定してください")
    number(p.fps, 1, 60, True, "FPS")
    check_color(p.background)
    require(type(p.tracks) is list and len(p.tracks) <= 256)
    require(type(p.assets) is list and len(p.assets) <= 5000)
    if p.promotion is not None:
        validate_promotion(p.promotion)
    validate_credit(p.font_credit)
    require(sum(bool(a.image_digest) for a in p.assets) <= 5, "テンプレートの確認済み画像は5枚までです")
    for a in p.assets:
        validate_credit(a.credit)
        if a.speech is not None:
            from . import voicevox
            from .voice_art import speaker_uuid

            v = a.speech
            require(type(v) is Speech and a.kind == "audio" and a.audio and voicevox.valid_script(v.script))
            require(v.uuid is None or (type(v.uuid) is str and speaker_uuid(v.uuid) == v.uuid))
            try:
                voicevox.name(v.speaker)
                voicevox.name(v.style)
                voicevox.check_id(v.key)
                require(type(v.tuning) is str and v.tuning.isascii())
                if v.tuning:
                    from .accent import check_data

                    check_data(v.tuning)
            except voicevox.VoiceError as error:
                raise ValueError("ナレーションの編集情報が不正です") from error
        string(a.image_digest, 64)
        require(not a.image_digest or (a.kind == "image" and re.fullmatch("[0-9a-f]{64}", a.image_digest)))
        string(a.path, 4096)
        require(check_path(a.path).suffix.lower() in MEDIA, "非対応の素材形式です")
        require(a.kind in ("image", "video", "audio") and type(a.audio) is bool)
        for d in (a.width, a.height):
            number(d, 0 if a.kind == "audio" else 1, 16384, True, "素材の解像度")
        number(a.duration, 0 if a.kind == "image" else 1e-6, 86400 * 7, name="素材の長さ", unit=" 秒")
    for track in p.tracks:
        require(type(track.kind) is str and track.kind in KINDS and type(track.muted) is bool)
        string(track.name, 128)
        require(type(track.clips) is list and len(track.clips) <= 10000)
        for c in track.clips:
            number(c.start, 0, 86400 * p.fps, True, "開始", " f")
            number(c.length, 1, 86400 * p.fps - c.start, True, "長さ", " f")
            number(c.speed, 0.25, 4, name="速度", unit=" 倍")
            number(c.offset, 0, 86400 * 7, name="素材内の開始", unit=" 秒")
            string(c.text, 4096)
            if c.asset is None:
                kind = "text"
            else:
                number(c.asset, 0, len(p.assets) - 1, True, "素材の番号")
                a = p.assets[c.asset]
                kind = a.kind
                if kind != "image":
                    require(
                        c.offset + c.length * c.speed / p.fps <= a.duration + 1e-6,
                        "素材の長さを超えています。尺・素材内の開始・速度を確認してください",
                    )
            require(kind in KINDS[track.kind], "トラックと素材の種類が合いません")
            for v in (c.cover, c.muted, c.box):
                require(type(v) is bool)
            number(c.rotation, -360, 360, name="回転", unit="°")
            number(c.brightness, -1, 1, name="明るさ")
            for v, name in ((c.contrast, "コントラスト"), (c.saturation, "彩度"), (c.volume, "音量")):
                number(v, 0, 4, name=name)
            for v, name in (
                (c.fade_in, "フェードイン"),
                (c.fade_out, "フェードアウト"),
                (c.transition, "切り替えの長さ"),
            ):
                number(v, 0, c.length, True, name, " f（クリップの長さまで）")
            for v in (c.in_gain, c.out_gain, c.in_max, c.out_max, c.transition_gain, c.transition_max):
                number(v, 0, 1, name="フェードの途中値")
            require(
                type(c.transition_kind) is str and c.transition_kind in TRANSITIONS,
                "切り替えの種類が見つかりません",
            )
            for v in (c.text_in, c.text_out):
                require(type(v) is str and v in CAPTION_MOTIONS, "字幕の動きが見つかりません")
                require(not v or c.asset is None, "字幕の動きは字幕クリップにだけ付けられます")
            number(c.text_frames, 1, 600, True, "動きの長さ", " f")
            number(c.size, 6, 600, True, "文字サイズ")
            number(c.outline, 0, 40, True, "縁取り")
            number(c.shadow, 0, 40, True, "影の距離")
            number(c.glow, 0, 60, True, "光彩の広さ")
            require(type(c.font) is str and c.font in FONT_KEYS, "フォントが見つかりません")
            for v in (c.color, c.outline_color, c.shadow_color, c.glow_color, c.box_color):
                check_color(v)
            require(type(c.keys) is list and len(c.keys) <= 4096)
            prev = -1
            for k in c.keys:
                number(k.frame, prev + 1, c.length - 1, True, "キーフレームの位置", " f")
                prev = k.frame
            for k in [c, *c.keys]:
                number(k.x, -16384, 16384, name="位置 X")
                number(k.y, -16384, 16384, name="位置 Y")
                number(k.scale, 0.01, 10, name="拡大率")
                number(k.opacity, 0, 1, name="不透明度")
            if c.portrait is not None:
                portraits.check(p, track, c, number, require, string)
        # A transition overlays a preceding shot, without consuming hidden source handles.
        for i, c in enumerate(track.clips):
            if c.transition:
                require(
                    transition_covered(c, track.clips[:i]),
                    "切り替えの長さだけ同じトラックで先に配置したクリップと重ねてください。"
                    "複製・貼り付けでは切り替え元も一緒に選択してください。",
                )


def pose(c, local_frame):
    if not c.keys:
        return Key(local_frame, c.x, c.y, c.scale, c.opacity)
    i = bisect_right(c.keys, local_frame, key=lambda k: k.frame)
    if not i or i == len(c.keys):
        return replace(c.keys[0 if not i else -1], frame=local_frame)
    a, b = c.keys[i - 1 : i + 1]
    t = (local_frame - a.frame) / (b.frame - a.frame)
    return Key(
        local_frame, *(getattr(a, k) * (1 - t) + getattr(b, k) * t for k in ("x", "y", "scale", "opacity"))
    )


def snap(frame, points, threshold):
    near = min(points, key=lambda pt: abs(frame - pt), default=frame)
    return near if abs(near - frame) <= threshold else frame


def trim(c, left, right, fps):
    for n in (left, right):
        number(n, 0, c.length - 1, True, "トリム量", " f")
    length = c.length - left - right
    require(length > 0 and fps > 0, "トリム後の尺を1フレーム以上残してください")
    keys = []
    if c.keys:
        times = {k.frame for k in c.keys if left <= k.frame < left + length}
        if left:
            times.add(left)
        if right:
            times.add(left + length - 1)
        keys = [replace(pose(c, t), frame=t - left) for t in sorted(times)]
    result = replace(
        c,
        start=c.start + left,
        length=length,
        keys=keys,
        offset=c.offset + left * c.speed / fps,
        portrait=portraits.shift(c.portrait, left, length),
    )
    for side, cut in (("in", left), ("out", right), ("transition", left)):
        name = side if side == "transition" else "fade_" + side
        fade = getattr(c, name)
        remaining = min(length, max(0, fade - cut))
        setattr(result, name, remaining)
        if remaining:
            g, top = getattr(c, side + "_gain"), getattr(c, side + "_max")
            setattr(result, side + "_gain", g + (top - g) * (cut / fade))
            setattr(result, side + "_max", g + (top - g) * ((cut + remaining) / fade))
    return result


def split(c, local_frame, fps):
    number(local_frame, 1, c.length - 1, True, "分割位置（クリップ先頭からのフレーム）", " f")
    head, tail = trim(c, 0, c.length - local_frame, fps), trim(c, local_frame, 0, fps)
    # A caption enters once and leaves once, not again at the cut.
    head.text_out = tail.text_in = ""
    return head, tail


def retime(p, fps):
    ratio = fps / p.fps
    for track in p.tracks:
        for c in track.clips:
            new_start = round(c.start * ratio)
            length = max(1, round(c.end * ratio) - new_start)
            if c.asset is not None and (a := p.assets[c.asset]).kind != "image":
                length = min(length, math.floor((a.duration - c.offset) * fps / c.speed + 1e-6))
            require(length > 0, "変更先のFPSでは1フレーム未満になる素材があります")
            c.start, c.length = new_start, length
            for attr in ("fade_in", "fade_out", "transition"):
                setattr(c, attr, min(length, round(getattr(c, attr) * ratio)))
            c.text_frames = min(600, max(1, round(c.text_frames * ratio)))
            mapped = {}
            for key in c.keys:
                key.frame = min(length - 1, round(key.frame * ratio))
                mapped[key.frame] = key
            c.keys = list(mapped.values())
            portraits.retime(c.portrait, ratio)
    p.fps = fps


def resize(p, width, height):
    """Change the frame size. Text scales with the short side, so 16:9 <-> 9:16 keeps its size."""
    factor = min(width, height) / min(p.width, p.height)
    for t in p.tracks:
        for c in t.clips:
            for k in [c, *c.keys]:
                k.x *= width / p.width
                k.y *= height / p.height
            c.size = min(600, max(6, round(c.size * factor)))
            c.outline = min(40, round(c.outline * factor))
            c.shadow = min(40, round(c.shadow * factor))
            c.glow = min(60, round(c.glow * factor))
    p.width, p.height = width, height


class History:
    def __init__(self, project):
        validate(project)
        self.project = project
        self.past = []
        self.future = []

    def apply(self, fn):
        work = deepcopy(self.project)
        fn(work)
        validate(work)
        if work != self.project:
            self.past = self.past[-99:] + [self.project]
            self.project = work
            self.future.clear()

    def undo(self):
        if self.past:
            self.future.append(self.project)
            self.project = self.past.pop()

    def redo(self):
        if self.future:
            self.past.append(self.project)
            self.project = self.future.pop()
