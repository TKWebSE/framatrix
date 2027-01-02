"""Optional VOICEVOX character images. UI-only, memory-only, only verified official loopback resources."""

import base64
import binascii
import hashlib
import re
import struct
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from threading import Lock
from time import monotonic
from urllib.parse import urlencode
from uuid import UUID

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QImageReader, QPainter, QPixmap

from . import voicevox

# Older engines can ignore the URL format parameter and return base64 samples.
# Keep the response cap for compatibility; do not fetch voice samples by URL.
ART_RESPONSE = 16 * 1024**2
ART_TOTAL = 128 * 1024**2
ART_SECONDS = 20
ART_WORKERS = 8
ART_PIXMAPS = 256
ART_REQUEST_SECONDS = 2
PNG_LIMIT = 3 * 1024**2
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


@dataclass(frozen=True)
class VoiceChoice:
    name: str
    style: str
    key: int
    icon: QImage | None = None
    portrait: QImage | None = None
    uuid: str | None = None
    prefetched: bool = False
    issue: str = ""


def speaker_uuid(value):
    if not isinstance(value, str) or len(value) != 36:
        return None
    try:
        return str(UUID(value)) if str(UUID(value)) == value.lower() else None
    except ValueError:
        return None


def png_pixels_only(raw):
    """Strip ancillary metadata (e.g. compressed text/profile); reject animations."""
    offset = 8
    kept = [raw[:8]]
    for _ in range(4096):
        if offset + 12 > len(raw):
            return None
        length = struct.unpack_from(">I", raw, offset)[0]
        kind = raw[offset + 4 : offset + 8]
        end = offset + 12 + length
        if end > len(raw) or kind in (b"acTL", b"fcTL", b"fdAT"):
            return None
        if kind in (b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND"):
            kept.append(raw[offset:end])
        elif not kind[:1].islower():
            return None
        offset = end
        if kind == b"IEND":
            return b"".join(kept) if length == 0 and offset == len(raw) else None
    return None


def image(value, size):
    """Only ordinary PNG base64, no URLs, SVG, data URIs or excessive allocations."""
    if not isinstance(value, str) or not 0 < len(value) <= (PNG_LIMIT + 2) // 3 * 4:
        return None
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error):
        return None
    return decode_png(raw, size)


def decode_png(raw, size):
    if not (33 <= len(raw) <= PNG_LIMIT and raw.startswith(PNG_SIGNATURE + b"\0\0\0\rIHDR")):
        return None
    width, height = struct.unpack_from(">II", raw, 16)
    if not (0 < width <= 4096 and 0 < height <= 4096 and width * height <= 8 * 1024**2):
        return None
    raw = png_pixels_only(raw)
    if raw is None:
        return None
    buffer = QBuffer()
    buffer.setData(QByteArray(raw))
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer, b"png")
    if reader.size() != QSize(width, height):
        return None
    reader.setScaledSize(QSize(width, height).scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio))
    result = reader.read()
    if result.isNull() or result.width() > size or result.height() > size:
        return None
    return result


def images(info, keys, deadline=float("inf"), reader=None):
    if not isinstance(info, dict):
        return Artwork({key: (None, None) for key in keys}, dict.fromkeys(keys, BAD_IMAGE))

    def read(value, size):
        if reader is None:
            return image(value, size), ""
        return reader.load(value, size)

    portrait, shared_issue = read(info.get("portrait"), 256)
    issues = dict.fromkeys(keys, shared_issue)
    records = info.get("style_infos")
    valid = {}
    if isinstance(records, list) and len(records) <= 1024:
        counts = Counter(r["id"] for r in records if isinstance(r, dict) and type(r.get("id")) is int)
        for record in records:
            if monotonic() >= deadline:
                break
            if (
                not isinstance(record, dict)
                or type(record.get("id")) is not int
                or record["id"] not in keys
                or counts[record["id"]] != 1
            ):
                continue
            icon, icon_issue = read(record.get("icon"), 96)
            specific, portrait_issue = read(record.get("portrait"), 256)
            # Keep errors even when alternate pixels are available. A transport
            # failure is retryable and must not be masked by a validation warning.
            problems = (icon_issue, portrait_issue, shared_issue)
            issues[record["id"]] = next(
                (x for x in problems if x and x != BAD_IMAGE),
                BAD_IMAGE if any(problems) else "",
            )
            valid[record["id"]] = (icon or specific or portrait, specific or portrait or icon)
    return Artwork({key: valid.get(key, (portrait, portrait)) for key in keys}, issues)


def resource_path(value):
    """Allow only the Engine's exact content-addressed local PNG endpoint."""
    if not isinstance(value, str):
        return None
    prefix = f"http://127.0.0.1:{voicevox.PORT}"
    if not value.startswith(prefix):
        return None
    path = value[len(prefix) :]
    return path if re.fullmatch(r"/_resources/[0-9a-f]{64}", path) else None


class ArtBudget:
    """Shared deadline and byte budget; reserve response limits before concurrent GETs."""

    def __init__(self, deadline):
        self.deadline = deadline
        self.remaining = ART_TOTAL
        self.lock = Lock()

    def reserve(self, limit):
        with self.lock:
            limit = min(limit, self.remaining)
            if limit <= 0 or monotonic() >= self.deadline:
                raise voicevox.VoiceError(voicevox.INVALID)
            self.remaining -= limit
            return limit

    def release(self, unused):
        with self.lock:
            self.remaining += unused


NO_IMAGE = "画像がありません"
BAD_IMAGE = "画像の形式・サイズ・ハッシュを確認できません"
RETRY_IMAGE = "画像の取得に失敗しました"


def reason(error):
    if str(error) == voicevox.INVALID:
        return BAD_IMAGE
    if str(error) == voicevox.TIMEOUT_MSG:
        return "画像の取得がタイムアウトしました"
    return RETRY_IMAGE


class ArtReader:
    """Per-group cache; each worker owns its own cancellable Engine connection."""

    def __init__(self, engine, budget):
        self.engine = engine
        self.budget = budget
        self.cache = {}

    def request(self, path, *, png=False):
        self.engine.checkpoint()
        seconds = min(ART_REQUEST_SECONDS, self.budget.deadline - monotonic())
        if seconds <= 0:
            raise voicevox.VoiceError(voicevox.INVALID)
        limit = self.budget.reserve(PNG_LIMIT if png else ART_RESPONSE)
        # Failed responses conservatively consume their reserved budget.
        raw = self.engine._request(
            "GET",
            path,
            timeout=seconds,
            **({"png_limit": limit} if png else {"max_json": limit}),
        )
        self.budget.release(limit - len(raw))
        return raw

    def load(self, value, size):
        path = resource_path(value)
        if path is None:
            result = image(value, size)
            return result, BAD_IMAGE if result is None and value is not None else ""
        key = (path, size)
        if key in self.cache:
            return self.cache[key]
        try:
            raw = self.request(path, png=True)
            result = (
                decode_png(raw, size) if hashlib.sha256(raw).hexdigest() == path.rsplit("/", 1)[1] else None
            )
            issue = BAD_IMAGE if result is None else ""
        except voicevox.VoiceError as error:
            self.engine.checkpoint()
            issue = reason(error)
            result = None
        self.cache[key] = result, issue
        return result, issue


class Artwork(dict):
    """Keep a safe failure category alongside optional pixels, never the response."""

    def __init__(self, pairs, issues):
        super().__init__(pairs)
        self.issues = issues


def group_art(engine, budget, uuid, keys, prefer=None):
    reader = ArtReader(engine, budget)
    query = urlencode({"speaker_uuid": uuid, "resource_format": "url"})
    try:
        raw = reader.request("/speaker_info?" + query)
        info = voicevox.decode(raw)
        # Initial URL-mode lookup only needs the first style. Old base64
        # replies already contain the artwork, so retain it without extra GETs.
        if prefer in keys and isinstance(info, dict) and resource_path(info.get("portrait")):
            keys = {prefer}
        return images(info, keys, budget.deadline, reader)
    except voicevox.VoiceError as error:
        engine.checkpoint()
        return Artwork({key: (None, None) for key in keys}, dict.fromkeys(keys, reason(error)))


def catalog(engine, report=lambda _: None, max_groups=None):
    """Validated names survive optional-image failures; parallel local GETs are bounded."""
    data = voicevox.decode(engine._request("GET", "/speakers"))
    choices = voicevox.styles(data)
    groups = [(speaker_uuid(s.get("speaker_uuid")), s) for s in data]
    counts = Counter(uuid for uuid, _ in groups)
    art = {}
    issues = {}
    talk_keys = {key for _, _, key in choices}
    jobs = []
    remaining = ART_PIXMAPS
    for uuid, speaker in groups:
        engine.checkpoint()
        if uuid is None or counts[uuid] != 1:
            continue
        keys = {
            s["id"]
            for s in speaker["styles"]
            if type(s.get("id")) is int
            and s["id"] in talk_keys
            and s.get("type", "talk") in ("talk", "streaming_talk")
        }
        keys = set(sorted(keys)[:remaining])
        if keys:
            jobs.append(
                (
                    uuid,
                    keys,
                    next(
                        s["id"] for s in speaker["styles"] if type(s.get("id")) is int and s["id"] in keys
                    ),
                )
            )
            remaining -= len(keys)
        if not remaining:
            break
    uuids = {key: uuid for uuid, keys, _ in jobs for key in keys}
    if max_groups is not None:
        jobs = jobs[:max_groups]
    if jobs:
        budget = ArtBudget(monotonic() + ART_SECONDS)
        # Share only the cancellation flag, never a socket. In-flight children
        # have at most ART_REQUEST_SECONDS left after explicit cancellation.
        with ThreadPoolExecutor(max_workers=min(ART_WORKERS, len(jobs))) as pool:
            futures = []
            for uuid, keys, first in jobs:
                child = voicevox.Engine()
                child.stopped = engine.stopped
                if max_groups is None:
                    futures.append(pool.submit(group_art, child, budget, uuid, keys))
                else:
                    futures.append(pool.submit(group_art, child, budget, uuid, keys, first))
            for done, future in enumerate(as_completed(futures), 1):
                engine.checkpoint()
                result = future.result()
                art.update(result)
                for key, (icon, portrait) in result.items():
                    issue = result.issues.get(key, "")
                    if icon is None and portrait is None:
                        issues[key] = issue or NO_IMAGE
                    elif issue:
                        issues[key] = issue
                report(done * 100 // len(jobs))
    engine.checkpoint()
    return [
        VoiceChoice(
            who,
            style,
            key,
            *art.get(key, (None, None)),
            uuids.get(key),
            key in art and issues.get(key) in (None, BAD_IMAGE, NO_IMAGE),
            issues.get(key, NO_IMAGE if key not in uuids else ""),
        )
        for who, style, key in choices
    ]


def selected_art(engine, choice):
    # Only this chosen style's visual resources, with a separate bounded budget.
    if choice.uuid is None:
        return choice
    art = group_art(engine, ArtBudget(monotonic() + 6), choice.uuid, {choice.key})
    icon, portrait = art.get(choice.key, (None, None))
    issue = art.issues.get(choice.key) or ("" if portrait or icon else NO_IMAGE)
    return replace(choice, icon=icon or choice.icon, portrait=portrait or choice.portrait, issue=issue)


def update_icon(combo, choices, result):
    for index, choice in enumerate(choices):
        if choice.key == result.key:
            choices[index] = result
            if result.icon is not None:
                combo.setItemIcon(index, QIcon(QPixmap.fromImage(result.icon)))
            break


def fallback_icon():
    """Neutral person glyph; not a character illustration or external asset."""
    result = QPixmap(96, 96)
    result.fill(QColor("#252c37"))
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#9caabd"))
    painter.drawEllipse(34, 16, 28, 28)
    painter.drawRoundedRect(22, 49, 52, 30, 14, 14)
    painter.end()
    return result


def populate(combo, choices):
    """GUI thread: associate every icon with its validated style ID."""
    fallback = QIcon(fallback_icon())
    for choice in choices:
        icon = QIcon(QPixmap.fromImage(choice.icon)) if choice.icon is not None else fallback
        combo.addItem(icon, f"{choice.name}  /  {choice.style}", (choice.name, choice.key))


def microphone():
    """An original, local-only button glyph. No microphone access."""
    from PySide6.QtGui import QPen

    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    ink = QColor("#7de0ce")
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(ink)
    painter.drawRoundedRect(22, 4, 20, 34, 10, 10)
    painter.setPen(QPen(ink, 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawArc(13, 9, 38, 38, 180 * 16, 180 * 16)
    painter.drawLine(32, 47, 32, 58)
    painter.drawLine(22, 58, 42, 58)
    painter.end()
    return QIcon(pixmap)


def button_key(choice):
    if choice is None or choice.icon is None or not choice.uuid:
        return None
    img = choice.icon.convertToFormat(QImage.Format.Format_RGBA8888)
    return (choice.uuid, choice.key, img.size(), hashlib.sha256(img.constBits()).digest())
