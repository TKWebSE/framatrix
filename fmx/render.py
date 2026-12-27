"""One compositor for still frames, playback proxies and MP4 export."""

import math
import re
import subprocess
import tempfile
import time
from collections import OrderedDict
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from threading import Event, Lock, Thread

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QImage, QPainter, QPainterPath, QPen

from . import fonts, media, storage
from . import portrait as portraits
from .model import number, pose, require, validate


class Cancelled(Exception):
    pass


def _check(cancel):
    if cancel and cancel.is_set():
        raise Cancelled("処理をキャンセルしました")


class Process:
    """Stream raw frames without buffering entire movies or blocking on stderr."""

    def __init__(self, args, cancel, writing=False):
        _check(cancel)
        self.log = tempfile.TemporaryFile()
        try:
            self.proc = subprocess.Popen(
                [
                    media.executable("ffmpeg"),
                    "-nostdin",
                    "-hide_banner",
                    "-xerror",
                    "-filter_threads",
                    "1",
                    "-filter_complex_threads",
                    "1",
                    *args,
                ],
                stdin=subprocess.PIPE if writing else subprocess.DEVNULL,
                stdout=subprocess.DEVNULL if writing else subprocess.PIPE,
                stderr=self.log,
                creationflags=media.FLAGS,
            )
        except BaseException:
            self.log.close()
            raise
        self.cancel = cancel
        self.active = time.monotonic()
        self.stop = Event()
        self.watcher = Thread(target=self._watch, daemon=True)
        self.watcher.start()

    def _watch(self):
        while not self.stop.wait(0.1):
            if (self.cancel and self.cancel.is_set()) or time.monotonic() - self.active > 120:
                if self.proc.poll() is None:
                    self.proc.kill()
                return

    def detail(self):
        self.log.seek(max(0, self.log.seek(0, 2) - 4096))
        return self.log.read().decode("utf-8", "replace")

    def close(self):
        self.stop.set()
        self.watcher.join()
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        if self.proc.stdout:
            self.proc.stdout.close()
        if self.proc.stdin:
            try:
                self.proc.stdin.close()
            except BrokenPipeError:
                pass
        self.log.close()


def _filters(c):
    if (c.brightness, c.contrast, c.saturation) == (0, 1, 1):
        return []
    return [
        "format=yuva444p",
        f"eq=brightness={c.brightness}:contrast={c.contrast}:saturation={c.saturation}",
    ]


class Source(Process):
    def __init__(self, a, c, fps, local_frame, cancel):
        self.w, self.h = a.width, a.height
        self.still = a.kind == "image"
        self.previous = None
        args = ["-v", "error", "-threads", "1"]
        filters = _filters(c)
        if not self.still:
            # Keep the frame spanning a fractional seek. Compensate for two
            # roundings to microseconds (input seek and time-base conversion).
            target = round((c.offset + local_frame * c.speed / fps) * 1_000_000)
            seek = max(target - 1_000_000, 0)
            args += ["-ss", f"{seek / 1e6:.6f}"]
            filters += [
                "settb=AVTB",
                f"setpts=(PTS-{target - seek + 2})/{c.speed}",
                f"fps={fps}:start_time=0:round=up",
            ]
        filters += [f"scale={self.w}:{self.h}", "format=bgra"]
        args += [
            *media.input_args(a.path),
            "-map",
            "0:V:0",
            "-an",
            "-sn",
            "-dn",
            "-vf",
            ",".join(filters),
            "-threads",
            "1",
            "-f",
            "rawvideo",
            "pipe:1",
        ]
        super().__init__(args, cancel)

    def next_image(self):
        if self.still and self.previous is not None:
            return self.previous
        self.active = time.monotonic()
        data = self.proc.stdout.read(self.w * self.h * 4)
        _check(self.cancel)
        if len(data) != self.w * self.h * 4:
            if not data and self.proc.wait() == 0 and self.previous is not None:
                # The final source frame can straddle an output frame boundary.
                return self.previous
            raise RuntimeError("映像のデコードに失敗しました " + self.detail()[-400:])
        self.previous = QImage(data, self.w, self.h, QImage.Format.Format_ARGB32).copy()
        return self.previous


# Layers of a glow. Each is drawn faintly, so the overlap is bright near the text and fades out.
GLOW_STEPS = 8
GLOW_ALPHA = 40


def _caption(q, c, shown=None):
    """Draw the caption centred on the origin. `shown` keeps only that many leading characters,
    each in the place it has in the whole text, so a typed caption never shifts sideways."""
    font = fonts.caption_font(c.font, c.size)
    metrics = QFontMetricsF(font)
    text = QPainterPath()
    whole = QPainterPath()
    lines = c.text.split("\n")
    y = -len(lines) * metrics.height() / 2 + metrics.ascent()
    left = len(c.text) if shown is None else shown
    for line in lines:
        x = -metrics.horizontalAdvance(line) / 2
        whole.addText(x, y, font, line)
        if left > 0:
            text.addText(x, y, font, line[:left])
        left -= len(line)
        y += metrics.height()

    def pen(color, width):
        result = QPen(color, width)
        result.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        result.setCapStyle(Qt.PenCapStyle.RoundCap)
        return result

    if c.box:
        pad = c.size / 5
        band = QColor(c.box_color)
        band.setAlpha(175)
        # The band keeps the size of the whole caption while letters are typed.
        q.fillRect(whole.boundingRect().adjusted(-pad, -pad, pad, pad), band)
    if c.glow:
        light = QColor(c.glow_color)
        light.setAlpha(GLOW_ALPHA)
        for step in range(GLOW_STEPS, 0, -1):
            q.strokePath(text, pen(light, 2 * (c.outline + c.glow * step / GLOW_STEPS)))
    if c.shadow:
        dark = QColor(c.shadow_color)
        q.save()
        q.translate(c.shadow, c.shadow)
        if c.outline:
            q.strokePath(text, pen(dark, 2 * c.outline))
        q.fillPath(text, dark)
        q.restore()
    if c.outline:
        q.strokePath(text, pen(QColor(c.outline_color), 2 * c.outline))
    q.fillPath(text, QColor(c.color))


def _ramp(count, elapsed, base, top):
    return base + (top - base) * min(1, elapsed / count)


def gain(c, n, transition=True):
    """Opacity and volume factor of fades. Only a dissolve fades the picture in by itself."""
    result = 1.0
    for count, elapsed, base, top in (
        (c.fade_in, n, c.in_gain, c.in_max),
        (c.fade_out, c.length - n, c.out_gain, c.out_max),
        (c.transition if transition else 0, n, c.transition_gain, c.transition_max),
    ):
        if count:
            result *= _ramp(count, elapsed, base, top)
    return result


def progress(c, n):
    """How far the transition has come at local frame n, 0 to 1, or None outside it."""
    if not c.transition or n >= c.transition:
        return None
    return _ramp(c.transition, n, c.transition_gain, c.transition_max)


def _ease(t):
    return t * t * (3 - 2 * t)


def _back(t):
    """Ease out with a small overshoot, so a caption pops slightly past full size."""
    u = t - 1
    return 1 + 2.70158 * u**3 + 1.70158 * u**2


def motion(c, n):
    """How a caption looks at local frame n while it enters or leaves.

    Returns (phase, kind, t): phase "in" or "out", t from just above 0 to 1, where 1 is fully
    shown. Outside the motion, or with none set, returns None. If entrance and exit together
    are longer than the clip, each gets half of it.
    """
    if c.asset is not None:
        return None
    frames = c.text_frames
    if c.text_in and c.text_out:
        frames = min(frames, c.length / 2)
    frames = min(frames, c.length)
    if c.text_in and n < frames:
        return "in", c.text_in, (n + 1) / frames
    if c.text_out and c.length - n <= frames:
        return "out", c.text_out, (c.length - n) / frames
    return None


def _letters(c):
    return len(c.text) - c.text.count("\n")


def _typed(c, t):
    """Leading characters of the text (newlines included) that show at progress t."""
    want = min(_letters(c), max(1, round(t * _letters(c) + 0.4999)))
    count = 0
    for i, ch in enumerate(c.text):
        if ch != "\n":
            count += 1
            if count == want:
                return i + 1
    return len(c.text)


DIPS = {"dip_black": "#000000", "dip_white": "#ffffff"}
# Wipes: the way the edge travels. Slides: where the incoming shot starts, in frame sizes.
WIPES = {
    "wipe_from_left": (1, 0),
    "wipe_from_right": (-1, 0),
    "wipe_from_top": (0, 1),
    "wipe_from_bottom": (0, -1),
}
SLIDES = {
    "slide_from_right": (1, 0),
    "slide_from_left": (-1, 0),
    "slide_from_bottom": (0, 1),
    "slide_from_top": (0, -1),
}


def _paint(q, p, c, n, image):
    k = pose(c, n)
    kind = c.transition_kind
    t = progress(c, n)
    if kind == "dissolve" or t is None:
        kind, t = "dissolve", 1.0
    e = _ease(t)
    opacity = k.opacity * gain(c, n, transition=kind == "dissolve")
    scale = k.scale
    dx = dy = 0.0
    move = portraits.movement(c.portrait, n, p.height)
    shown = None
    moving = motion(c, n)
    if moving:
        phase, style, m = moving
        lift = c.size * k.scale
        if style == "typewriter":
            shown = _typed(c, m)
        elif style == "fade":
            opacity *= _ease(m)
            # Drifts up into place, and on out keeps drifting up as it fades.
            dy += (1 - _ease(m)) * lift * (0.3 if phase == "in" else -0.3)
        elif style == "pop":
            scale *= max(0.01, 0.3 + 0.7 * _back(m))
            opacity *= min(1.0, 3 * m)
        elif style == "rise":
            opacity *= _ease(m)
            dy += (1 - _ease(m)) * lift * 1.2
    q.save()
    try:
        if kind in DIPS:
            # The colour rises over the outgoing picture, then clears from the incoming one.
            if t < 0.5:
                opacity = 0.0
        elif kind in WIPES:
            ux, uy = WIPES[kind]
            w, h = p.width, p.height
            x = 0 if ux >= 0 else w * (1 - e)
            y = 0 if uy >= 0 else h * (1 - e)
            q.setClipRect(QRectF(x, y, w * e if ux else w, h * e if uy else h))
        elif kind in SLIDES:
            ux, uy = SLIDES[kind]
            dx += ux * p.width * (1 - e)
            dy += uy * p.height * (1 - e)
        elif kind == "zoom_in":
            scale *= 0.6 + 0.4 * e
            opacity *= t
        elif kind == "zoom_out":
            scale *= 1.4 - 0.4 * e
            opacity *= t
        elif kind == "iris":
            radius = e * (p.width**2 + p.height**2) ** 0.5 / 2
            circle = QPainterPath()
            circle.addEllipse(QPointF(p.width / 2, p.height / 2), radius, radius)
            q.setClipPath(circle)
        if move.side and image is not None:
            # Far enough that even a rotated picture is fully outside the frame.
            factor = (max if c.cover else min)(p.width / image.width(), p.height / image.height())
            reach = math.hypot(image.width(), image.height()) * factor * scale * move.grow / 2
            dx += portraits.offstage(move.side, k.x + dx, reach, p.width)
        q.save()
        q.translate(p.width / 2 + k.x + dx, p.height / 2 + k.y + dy - move.lift)
        q.rotate(c.rotation + move.turn)
        q.scale(scale * move.grow, scale * move.grow)
        q.setOpacity(opacity)
        if image is None:
            _caption(q, c, shown)
        else:
            factor = (max if c.cover else min)(p.width / image.width(), p.height / image.height())
            w, h = image.width() * factor, image.height() * factor
            q.drawImage(QRectF(-w / 2, -h / 2, w, h), image)
        q.restore()
        if kind in DIPS:
            # Covers everything below this clip, so the cut sits hidden inside the colour.
            veil = QColor(DIPS[kind])
            veil.setAlphaF(max(0.0, min(1.0, 1 - abs(2 * t - 1))))
            q.setOpacity(1.0)
            q.fillRect(QRectF(0, 0, p.width, p.height), veil)
    finally:
        q.restore()


def dimensions(p, width):
    if width is None:
        return p.width, p.height
    width = min(p.width, width)
    return width, max(2, round(width * p.height / p.width / 2) * 2)


def _pcm(path, start, seconds, cancel):
    """Mono float samples of one narration block, for mouth movement only."""
    reader = Process(
        [
            "-v",
            "error",
            "-threads",
            "1",
            "-ss",
            f"{start:.9f}",
            "-t",
            f"{seconds:.9f}",
            *media.input_args(path),
            "-map",
            "0:a:0",
            "-vn",
            "-sn",
            "-dn",
            "-ac",
            "1",
            "-ar",
            str(portraits.SAMPLE_RATE),
            "-f",
            "f32le",
            "pipe:1",
        ],
        cancel,
    )
    try:
        limit = (math.ceil(seconds * portraits.SAMPLE_RATE) + portraits.SAMPLE_RATE) * 4
        data = reader.proc.stdout.read(limit)
        result = reader.proc.wait()
        _check(cancel)
        require(result == 0, "ナレーションの音量を読めませんでした " + reader.detail()[-400:])
    finally:
        reader.close()
    return portraits.samples_from(data)


class _Lips:
    """Mouth states of talking characters, worked out per block of timeline frames."""

    frames = 64

    def __init__(self, p, cancel):
        self.p, self.cancel = p, cancel
        self.states = {}
        self.audio = OrderedDict()

    def open(self, c, index):
        if not portraits.lip_syncs(c.portrait):
            return False
        block = index // self.frames
        key = id(c), block
        if key not in self.states:
            if len(self.states) > 4096:
                self.states.clear()
            start = block * self.frames
            self.states[key] = portraits.mouths(
                self.p,
                c.portrait,
                start,
                start + self.frames,
                self.decode,
                lambda voice, n: voice.volume * gain(voice, n),
            )
        return self.states[key][index - block * self.frames]

    def decode(self, asset, start, seconds):
        key = asset.path, round(start * 1e9), round(seconds * 1e9)
        samples = self.audio.get(key)
        if samples is None:
            samples = self.audio[key] = _pcm(asset.path, start, seconds, self.cancel)
            while len(self.audio) > 64:
                self.audio.popitem(last=False)
        else:
            self.audio.move_to_end(key)
        return samples


def _lip_assets(p, index):
    """Narration read by talking characters shown at a paused frame (all of it for export)."""
    found = set()
    for t in p.tracks:
        if t.muted:
            continue
        for c in t.clips:
            if c.portrait is None or not portraits.lip_syncs(c.portrait):
                continue
            if index is not None and not c.start <= index < c.end:
                continue
            lo = 0 if index is None else index - portraits.BLOCK - portraits.NEIGHBOURS - _Lips.frames
            hi = (
                p.duration
                if index is None
                else index + portraits.BLOCK + portraits.NEIGHBOURS + _Lips.frames
            )
            found |= {v.asset for v in portraits.voices(p, c.portrait) if v.start < hi and v.end > lo}
    return found


@contextmanager
def compositor(p, width=None, cancel=None):
    w, h = dimensions(p, width)
    layers = [
        c
        for track in reversed(p.tracks)
        if not track.muted
        for c in track.clips
        if c.asset is None or p.assets[c.asset].kind != "audio"
    ]
    decoders = {}
    talk = _Lips(p, cancel)

    def shown(c, index):
        if c.portrait is None:
            return c.asset
        return portraits.picture(c, talk.open(c, index), portraits.blinking(c.portrait, index, p.fps))

    def draw(index):
        _check(cancel)
        active = [c for c in layers if c.start <= index < c.end]
        # A character keeps its variants open while it is on screen, so lip sync and blinks
        # do not restart a decoder every few frames. Variants are still images, read once.
        sources = {(id(c), i) for c in active if c.asset is not None for i in portraits.pictures(c)}
        for key in decoders.keys() - sources:
            decoders.pop(key).close()
        chosen = {id(c): shown(c, index) for c in active if c.asset is not None}
        area = sum(p.assets[i].width * p.assets[i].height for i in chosen.values())
        require(len(chosen) <= 16 and area <= 48_000_000, "同時に重なる映像が多すぎます")
        canvas = QImage(w, h, QImage.Format.Format_RGB32)
        canvas.fill(QColor(p.background))
        q = QPainter(canvas)
        try:
            q.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
            q.scale(w / p.width, h / p.height)
            for c in active:
                n = index - c.start
                image = None
                if c.asset is not None:
                    key = id(c), chosen[id(c)]
                    if key not in decoders:
                        decoders[key] = Source(p.assets[key[1]], c, p.fps, n, cancel)
                    image = decoders[key].next_image()
                _paint(q, p, c, n, image)
        finally:
            q.end()
        return canvas

    try:
        yield draw
    finally:
        for reader in decoders.values():
            reader.close()


_probes = OrderedDict()
_probes_lock = Lock()


def _probe(path, cached):
    """Paused seeks reuse ffprobe results while the file keeps its identity, size and time."""
    if not cached:
        return media.probe(path)
    try:
        info = media.source(path).stat()
    except (FileNotFoundError, NotADirectoryError):  # Removed after the check.
        raise ValueError(f"素材が見つかりません: {path}\n移動した場合は再リンクしてください") from None
    key = (path, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    with _probes_lock:
        hit = _probes.get(key)
        if hit is not None:
            _probes.move_to_end(key)
            return replace(hit)
    asset = media.probe(path)
    with _probes_lock:
        _probes[key] = replace(asset)
        while len(_probes) > 256:
            _probes.popitem(last=False)
    return asset


def _refresh(p, cancel, index=None, scratch=None):
    # A still frame (index given) may reuse probes. Export (index None) always probes again.
    used = {
        i
        for t in p.tracks
        if not t.muted
        for c in t.clips
        if c.asset is not None and (index is None or c.start <= index < c.end)
        for i in portraits.pictures(c)
    } | _lip_assets(p, index)
    missing = []
    for i in sorted(used):
        _check(cancel)
        asset = p.assets[i]
        path = asset.path
        if asset.image_digest:
            who = f"素材 {i + 1}「{Path(path).name}」"
            # Repeated shots must reuse the same verified bytes throughout a full render.
            snapshot = scratch / f"scene-{i}{Path(path).suffix}" if scratch else None
            require(
                storage.image_digest(path, snapshot) == asset.image_digest,
                f"{who}: 確認後に画像が変更されました。元の画像に戻すか、再生成してください。",
            )
            if snapshot:
                require(
                    asset.credit.confirmed,
                    f"{who}: 画像の利用条件を再確認してください。"
                    "一覧で選び「クレジット」の確認欄にチェックを入れると書き出せます。",
                )
                path = str(snapshot)
        try:
            current = _probe(path, cached=index is not None)
        except ValueError as error:
            missing.append((p.assets[i].path, error))
            continue
        require(current.kind == p.assets[i].kind, "素材の種類が変わりました。再リンクしてください")
        require(current.audio == p.assets[i].audio, "素材の音声の有無が変わりました。再リンクしてください")
        p.assets[i] = current
    if len(missing) == 1:
        raise missing[0][1]
    if missing:  # List them all, so they can be fixed in one go before exporting.
        paths = "\n".join(path for path, _ in missing[:10])
        more = f"\nほか {len(missing) - 10} 件" if len(missing) > 10 else ""
        raise ValueError(
            f"開けない素材が {len(missing)} 件あります。接続や場所を確かめるか、再リンクしてください\n{paths}{more}"
        )
    validate(p)


def frame(project, index, width=None, cancel=None):
    project = deepcopy(project)
    validate(project)
    _refresh(project, cancel, index)
    number(index, 0, max(0, project.duration - 1), True, "表示位置", " f")
    with compositor(project, width, cancel) as draw:
        return draw(index)


class _StillCancel:
    """A persistent decoder watches only the cancellation event of its current job."""

    event = None

    def is_set(self):
        event = self.event
        return event is not None and event.is_set()


def _still_identity(p, index):
    # Include active clip indices as well as a fresh identity check of every source.
    # Even replacing a file with the same name and dimensions must drop the decoder.
    signature = []
    for lane, t in enumerate(p.tracks):
        if t.muted:
            continue
        for slot, c in enumerate(t.clips):
            if c.asset is not None and c.start <= index < c.end:
                for i in portraits.pictures(c):
                    signature.append(_identity_of(p, lane, slot, i))
    # Narration that moves a character's mouth on this frame.
    for i in sorted(_lip_assets(p, index)):
        signature.append(_identity_of(p, -1, -1, i))
    return tuple(signature)


def _identity_of(p, lane, slot, i):
    asset = p.assets[i]
    info = media.source(asset.path).stat()
    return (
        lane,
        slot,
        asset.path,
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


class StillRenderer:
    """Window-owned, short-lived decoder session for consecutive paused frames.

    Only the single still-frame worker calls frame(); the window closes the
    session after the worker has stopped, on edit/close or after ten seconds idle.
    Export and standalone frame() retain their independent rendering paths.
    """

    idle_seconds = 10

    def __init__(self):
        self.cancel = _StillCancel()
        self.context = self.draw = self.project = self.identity = None
        self.width = self.index = self.image = None
        self.used = 0

    def close(self):
        context, self.context = self.context, None
        self.draw = self.project = self.identity = None
        self.width = self.index = self.image = None
        if context is not None:
            context.__exit__(None, None, None)

    def frame(self, project, index, width=None, cancel=None):
        self.cancel.event = cancel
        try:
            _check(cancel)
            p = deepcopy(project)
            validate(p)
            identity = _still_identity(p, index)
            _refresh(p, cancel, index)
            number(index, 0, max(0, p.duration - 1), True, "表示位置", " f")
            reuse = (
                self.context is not None
                and p == self.project
                and width == self.width
                and identity == self.identity
                and index in (self.index, self.index + 1)
                and time.monotonic() - self.used < self.idle_seconds
            )
            if not reuse:
                self.close()
                context = compositor(p, width, self.cancel)
                self.draw = context.__enter__()
                self.context = context
                self.project, self.identity, self.width = p, identity, width
            if not reuse or index != self.index:
                self.image = self.draw(index)
                self.index = index
            _check(cancel)
            require(
                _still_identity(p, index) == identity,
                "表示中に素材が変更されました。もう一度シークしてください",
            )
            self.used = time.monotonic()
            return QImage(self.image)
        except BaseException:
            self.close()
            raise
        finally:
            self.cancel.event = None


def _sound(p):
    inputs, graph, pads = [], [], []
    samples = round(p.duration * 48000 / p.fps)
    graph.append(f"anullsrc=r=48000:cl=stereo,atrim=end_sample={samples}[base]")
    for t in p.tracks:
        for c in t.clips:
            if t.muted or c.muted or c.asset is None or not p.assets[c.asset].audio:
                continue
            i = len(pads) + 1
            require(i <= 64, "音声付きクリップは64個までです")
            a = p.assets[c.asset]
            inputs += [
                "-threads",
                "1",
                "-ss",
                f"{c.offset:.9f}",
                "-t",
                f"{c.length * c.speed / p.fps:.9f}",
                *media.input_args(a.path),
            ]
            filters = [
                "aresample=48000:first_pts=0",
                "aformat=sample_fmts=fltp:channel_layouts=stereo",
                "asetpts=PTS-STARTPTS",
            ]
            if c.speed != 1:
                filters += [f"asetrate={round(48000 * c.speed)}", "aresample=48000"]
            length = round(c.length * 48000 / p.fps)
            filters += [f"atrim=end_sample={length}", f"volume={c.volume}"]
            for direction, count, low, high in (
                ("in", c.fade_in, c.in_gain, c.in_max),
                ("out", c.fade_out, c.out_gain, c.out_max),
                ("in", c.transition, c.transition_gain, c.transition_max),
            ):
                if count:
                    ns = round(count * 48000 / p.fps)
                    ss = length - ns if direction == "out" else 0
                    filters.append(f"afade=t={direction}:ss={ss}:ns={ns}:silence={low}:unity={high}")
            filters.append(f"adelay={round(c.start * 48000 / p.fps)}S:all=1")
            pads.append(f"[sound{i}]")
            graph.append(f"[{i}:a:0]" + ",".join(filters) + pads[-1])
    mix = "[base]" + "".join(pads) + f"amix=inputs={1 + len(pads)}:duration=first:normalize=0"
    graph.append(mix + ",alimiter=limit=0.95:level=0:latency=1,volumedetect[mix]")
    return [*inputs, "-filter_complex", ";".join(graph), "-map", "0:v:0", "-map", "[mix]"]


def _verify(path, p, w, h):
    streams = media.inspect(path)["streams"]
    video, audio = streams
    require(
        video["codec_name"] == "h264"
        and audio["codec_name"] == "aac"
        and (video["width"], video["height"]) == (w, h)
        and int(video["nb_frames"]) == p.duration
        and Fraction(video["avg_frame_rate"]) == p.fps
        and abs(float(audio["duration"]) - p.duration / p.fps) <= 1 / p.fps + 0.001,
        "出力映像の長さ、形式、または音声の同期を確認できませんでした",
    )


def render(project, path, *, overwrite=False, cancel=None, progress=None, crf=20, bitrate=0, width=None):
    """Return the mixed audio peak (dBFS) on successful, verified completion."""
    p = deepcopy(project)
    validate(p)
    require(p.duration, "タイムラインにクリップがありません")
    number(crf, 0, 51, True, "画質（CRF）")
    if bitrate != 0:
        number(bitrate, 100, 100000, True, "ビットレート", " kbps")
    w, h = dimensions(p, width)
    _check(cancel)
    with storage.output(project, path, ".mp4", overwrite) as partial:
        _refresh(p, cancel, scratch=partial.parent)
        encoders = media.run("ffmpeg", ["-encoders"])
        require(
            b" libx264 " in encoders and b" aac " in encoders,
            "この FFmpeg では libx264 / AAC が利用できません",
        )
        rate = ["-b:v", f"{bitrate}k"] if bitrate else ["-crf", str(crf)]
        args = [
            "-nostats",
            "-f",
            "rawvideo",
            "-pixel_format",
            "bgra",
            "-video_size",
            f"{w}x{h}",
            "-framerate",
            str(p.fps),
            "-i",
            "pipe:0",
            *_sound(p),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "veryfast" if not width else "ultrafast",
            "-threads",
            "3",
            *rate,
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            "-n",
            str(partial),
        ]
        encoder = Process(args, cancel, writing=True)
        try:
            last = -1
            with compositor(p, width, cancel) as draw:
                for n in range(p.duration):
                    image = draw(n)
                    encoder.active = time.monotonic()
                    encoder.proc.stdin.write(image.constBits())
                    percent = (n + 1) * 99 // p.duration
                    if progress and percent > last:
                        last = percent
                        progress(last)
            encoder.proc.stdin.close()
            result = encoder.proc.wait()
            _check(cancel)
            require(result == 0, "エンコード失敗 " + encoder.detail()[-500:])
            peak = re.search(r"max_volume: ([-.\d]+) dB", encoder.detail())
        except BrokenPipeError as exc:
            _check(cancel)
            raise RuntimeError("エンコード失敗 " + encoder.detail()[-500:]) from exc
        finally:
            encoder.close()
        _verify(partial, p, w, h)
        _check(cancel)
    if progress:
        progress(100)
    return float(peak.group(1)) if peak else None
