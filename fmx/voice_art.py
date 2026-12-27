"""Optional VOICEVOX character images. UI-only, memory-only, only verified official loopback resources."""

import base64
import binascii
import hashlib
import re
import struct
from collections import Counter
from dataclasses import dataclass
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
ART_SECONDS = 16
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


def images(info, keys, deadline=float("inf"), load=image):
    if not isinstance(info, dict):
        return {}
    portrait = load(info.get("portrait"), 256)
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
            icon = load(record.get("icon"), 96)
            specific = load(record.get("portrait"), 256)
            valid[record["id"]] = (icon or specific or portrait, specific or portrait or icon)
    return {key: valid.get(key, (portrait, portrait)) for key in keys}


def resource_path(value):
    """Allow only the Engine's exact content-addressed local PNG endpoint."""
    if not isinstance(value, str):
        return None
    prefix = f"http://127.0.0.1:{voicevox.PORT}"
    if not value.startswith(prefix):
        return None
    path = value[len(prefix) :]
    return path if re.fullmatch(r"/_resources/[0-9a-f]{64}", path) else None


class ArtReader:
    """Per-fetch byte/time limits and deduplicated resized images, no disk cache."""

    def __init__(self, engine, deadline):
        self.engine = engine
        self.deadline = deadline
        self.total = 0
        self.cache = {}

    def request(self, path, *, png=False):
        seconds = min(ART_REQUEST_SECONDS, self.deadline - monotonic())
        remaining = ART_TOTAL - self.total
        if seconds <= 0 or remaining <= 0:
            raise voicevox.VoiceError(voicevox.INVALID)
        raw = self.engine._request(
            "GET",
            path,
            timeout=seconds,
            **(
                {"png_limit": min(PNG_LIMIT, remaining)}
                if png
                else {"max_json": min(ART_RESPONSE, remaining)}
            ),
        )
        self.total += len(raw)
        return raw

    def load(self, value, size):
        path = resource_path(value)
        if path is None:
            return image(value, size)
        key = (path, size)
        if key in self.cache:
            return self.cache[key]
        try:
            raw = self.request(path, png=True)
            # The official Engine uses a SHA-256 of the resource as its ID.
            result = (
                decode_png(raw, size) if hashlib.sha256(raw).hexdigest() == path.rsplit("/", 1)[1] else None
            )
        except voicevox.VoiceError:
            self.engine.checkpoint()
            result = None
        self.cache[key] = result
        return result


def catalog(engine):
    """Validated text choices survive all optional-image errors."""
    data = voicevox.decode(engine._request("GET", "/speakers"))
    choices = voicevox.styles(data)
    groups = [(speaker_uuid(s.get("speaker_uuid")), s) for s in data]
    counts = Counter(uuid for uuid, _ in groups)
    art = {}
    deadline = monotonic() + ART_SECONDS
    reader = ArtReader(engine, deadline)
    talk_keys = {key for _, _, key in choices}
    for uuid, speaker in groups:
        engine.checkpoint()
        remaining = deadline - monotonic()
        if remaining <= 0 or ART_TOTAL - reader.total <= 0:
            break
        if uuid is None or counts[uuid] != 1:
            continue
        keys = {
            s["id"]
            for s in speaker["styles"]
            if type(s.get("id")) is int
            and s["id"] in talk_keys
            and s.get("type", "talk") in ("talk", "streaming_talk")
        }
        if not keys:
            continue
        keys = set(sorted(keys)[: max(0, ART_PIXMAPS - len(art))])
        if not keys:
            break
        # URL metadata is small; only fetch validated portrait/icon resources.
        # Old engines may return ordinary base64, supported without extra GETs.
        query = urlencode({"speaker_uuid": uuid, "resource_format": "url"})
        try:
            raw = reader.request("/speaker_info?" + query)
            art.update(images(voicevox.decode(raw), keys, deadline, reader.load))
        except voicevox.VoiceError:
            # Failed artwork is nonfatal, but explicit cancellation is not.
            engine.checkpoint()
    engine.checkpoint()
    return [VoiceChoice(who, style, key, *art.get(key, (None, None))) for who, style, key in choices]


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
