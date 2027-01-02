"""Minimal VOICEVOX talk client. No endpoint setting, proxies or redirects.

A rejected response logs the name of the failed check to stderr for developers. Scripts,
request URLs and response data never reach the log.
"""

import json
import logging
import os
import re
import struct
from contextlib import closing, suppress
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from socket import SHUT_RDWR
from threading import Event, Timer
from unicodedata import category
from urllib.parse import urlencode

from . import storage
from .model import Asset, Clip, Credit, History, Track, require

PORT = 50021
TIMEOUT = 60
MAX_TEXT = 300
MAX_JSON = 1024**2
RATE = 24000
MAX_WAV = 44 + 2 * RATE * 180
INVALID = "VOICEVOX の応答が不正か、上限を超えています。"
OFFLINE = "VOICEVOX に接続できません。公式版を起動し、127.0.0.1:50021 を確認してください。"
TIMEOUT_MSG = "VOICEVOX がタイムアウトしました。台本を短くして再試行してください。"


log = logging.getLogger(__name__)


class VoiceError(Exception):
    """Only fixed messages may reach the UI. Never print engine data or request URLs."""


class Refused(VoiceError):
    """No listener, distinct from an existing service sending a bad response."""


def check(condition, reason="unexpected JSON structure or value"):
    """Reasons are fixed text and checked numbers, never text taken from the engine."""
    if not condition:
        log.warning("VOICEVOX response rejected: %s", reason)
        raise VoiceError(INVALID)


def unique(pairs):
    result = dict(pairs)
    check(len(result) == len(pairs), "duplicate JSON key")
    return result


def decode(data):
    try:
        return json.loads(
            data.decode("utf-8"),
            object_pairs_hook=unique,
            parse_constant=lambda _: check(False, "NaN or Infinity in JSON"),
        )
    except (ValueError, RecursionError):
        log.warning("VOICEVOX response rejected: not valid UTF-8 JSON")
        raise VoiceError(INVALID) from None


def name(value):
    check(isinstance(value, str) and 0 < len(value) <= 80 and value.strip())
    check(not any(category(ch).startswith("C") for ch in value))
    return value


def check_id(value):
    check(type(value) is int and 0 <= value <= 2**31 - 1)


def styles(data):
    check(isinstance(data, list) and len(data) <= 512)
    result = []
    seen = set()
    for speaker in data:
        check(isinstance(speaker, dict) and isinstance(speaker.get("styles"), list))
        who = name(speaker.get("name"))
        for style in speaker["styles"]:
            check(isinstance(style, dict))
            if style.get("type", "talk") not in ("talk", "streaming_talk"):
                continue
            key = style.get("id")
            check_id(key)
            check(key not in seen and len(seen) < 1024)
            seen.add(key)
            result.append((who, name(style.get("name")), key))
    if not result:
        raise VoiceError("使用できるトーク話者がありません。VOICEVOX の設定を確認してください。")
    return result


def numeric(obj, key, low, high):
    value = obj.get(key)
    check(type(value) in (int, float) and low <= value <= high, f"{key} is missing or outside {low}-{high}")
    return value


def mora(raw):
    check(isinstance(raw, dict))
    result = {
        "text": name(raw.get("text")),
        "vowel": name(raw.get("vowel")),
        "vowel_length": numeric(raw, "vowel_length", 0, 5),
        "pitch": numeric(raw, "pitch", 0, 20),
        "consonant": None,
        "consonant_length": None,
    }
    if raw.get("consonant") is not None:
        result["consonant"] = name(raw["consonant"])
        result["consonant_length"] = numeric(raw, "consonant_length", 0, 5)
    else:
        check(raw.get("consonant_length") is None)
    return result


def query_body(obj, speed=None):
    """Rebuild only synthesis fields, excluding arbitrary metadata and kana."""
    check(isinstance(obj, dict))
    phrases = obj.get("accent_phrases")
    check(isinstance(phrases, list) and 0 < len(phrases) <= 1024)
    checked = []
    count = 0
    for phrase in phrases:
        check(isinstance(phrase, dict))
        moras = phrase.get("moras")
        accent = phrase.get("accent")
        question = phrase.get("is_interrogative", False)
        pause = phrase.get("pause_mora")
        check(isinstance(moras, list) and type(accent) is int and 1 <= accent <= len(moras))
        count += len(moras)
        check(count <= 2048 and type(question) is bool)
        checked.append(
            dict(
                moras=[mora(m) for m in moras],
                accent=accent,
                pause_mora=None if pause is None else mora(pause),
                is_interrogative=question,
            )
        )
    body = {
        "accent_phrases": checked,
        "speedScale": numeric(obj, "speedScale", 0.5, 2),
        "pitchScale": numeric(obj, "pitchScale", -0.15, 0.15),
        "intonationScale": numeric(obj, "intonationScale", 0, 2),
        "volumeScale": numeric(obj, "volumeScale", 0, 2),
        "prePhonemeLength": numeric(obj, "prePhonemeLength", 0, 3),
        "postPhonemeLength": numeric(obj, "postPhonemeLength", 0, 3),
        "outputSamplingRate": RATE,
        "outputStereo": False,
    }
    check(type(obj.get("outputStereo")) is bool)
    check(type(obj.get("outputSamplingRate")) is int and 8000 <= obj["outputSamplingRate"] <= 96000)
    if speed is not None:
        check(type(speed) in (int, float) and 0.8 <= speed <= 1.2)
        body["speedScale"] = speed
    if obj.get("pauseLength") is not None:
        body["pauseLength"] = numeric(obj, "pauseLength", 0, 5)
    if "pauseLengthScale" in obj:
        body["pauseLengthScale"] = numeric(obj, "pauseLengthScale", 0, 3)
    data = json.dumps(body, ensure_ascii=False).encode()
    check(len(data) <= MAX_JSON)
    return data


def duration(wav):
    # Official Engine emits a canonical PCM16 mono file. Reject extra chunks,
    # trailing bytes, malformed block sizes and truncated or empty sample data.
    length = len(wav) - 44
    check(0 < length <= MAX_WAV - 44 and length % 2 == 0, f"WAV size {len(wav)} bytes")
    for (field, expected), actual in zip(
        (
            ("RIFF id", b"RIFF"),
            ("RIFF size", length + 36),
            ("WAVE and fmt ids", b"WAVEfmt "),
            ("fmt chunk size", 16),
            ("format tag", 1),
            ("channels", 1),
            ("sample rate", RATE),
            ("byte rate", RATE * 2),
            ("block align", 2),
            ("bits per sample", 16),
            ("data id", b"data"),
            ("data size", length),
        ),
        struct.unpack("<4sI8sIHHIIHH4sI", wav[:44]),
        strict=True,
    ):
        found = f" is {actual}, expected {expected}" if type(actual) is int else ""
        check(actual == expected, f"WAV header: {field}{found or ' differs'}")
    return length / (RATE * 2)


def valid_script(text):
    return (
        isinstance(text, str)
        and 0 < len(text) <= MAX_TEXT
        and bool(text.strip())
        and all(c in "\n\t" or category(c) not in ("Cc", "Cs") for c in text)
    )


class Engine:
    """One cancellable task. Interrupt even a trickling HTTP response at the deadline."""

    def __init__(self):
        self.stopped = Event()
        self.sock = None

    def interrupt(self):
        sock = self.sock
        if sock is not None:
            with suppress(OSError):
                sock.shutdown(SHUT_RDWR)

    def cancel(self):
        self.stopped.set()
        self.interrupt()

    def checkpoint(self):
        if self.stopped.is_set():
            raise VoiceError("中止しました。")

    def _request(
        self, method, path, body=None, *, audio=False, max_json=MAX_JSON, timeout=None, png_limit=None
    ):
        timeout = TIMEOUT if timeout is None else min(timeout, TIMEOUT)
        self.checkpoint()
        expired = Event()

        def expire():
            expired.set()
            self.interrupt()

        timer = Timer(timeout, expire)
        timer.start()
        try:
            with closing(HTTPConnection("127.0.0.1", PORT, timeout=min(5, timeout))) as client:
                try:
                    client.connect()
                except ConnectionRefusedError:
                    raise Refused(OFFLINE) from None
                self.sock = client.sock
                self.checkpoint()
                self.sock.settimeout(timeout)
                headers = {"Content-Type": "application/json"} if body else {}
                client.request(method, path, body, headers)
                with client.getresponse() as response:
                    if response.status != 200:
                        log.warning("VOICEVOX answered HTTP %d", response.status)
                        raise VoiceError("VOICEVOX が処理できませんでした。話者と台本を確認してください。")
                    expected = (
                        "audio/wav"
                        if audio
                        else "image/png"
                        if png_limit is not None
                        else "application/json"
                    )
                    mime = response.headers.get_content_type()
                    shown = (
                        mime if re.fullmatch(r"[a-z0-9.+-]{1,40}/[a-z0-9.+-]{1,40}", mime) else "invalid"
                    )
                    check(mime == expected, f"Content-Type is {shown}, expected {expected}")
                    for header in ("Transfer-Encoding", "Content-Encoding"):
                        check(not response.headers.get_all(header), f"{header} is present")
                    sizes = response.headers.get_all("Content-Length", [])
                    check(len(sizes) == 1, f"{len(sizes)} Content-Length headers")
                    check(
                        sizes[0].isascii() and sizes[0].isdigit() and len(sizes[0]) <= 9,
                        "Content-Length is not a short decimal number",
                    )
                    size = int(sizes[0])
                    limit = MAX_WAV if audio else png_limit if png_limit is not None else max_json
                    check(0 < size <= limit, f"Content-Length {size}, limit {limit}")
                    data = response.read(size)
                    check(len(data) == size, f"received {len(data)} of {size} bytes")
                    return data
        except TimeoutError:
            raise VoiceError(TIMEOUT_MSG) from None
        except (HTTPException, OSError):
            raise VoiceError(OFFLINE) from None
        finally:
            timer.cancel()
            timer.join()
            self.sock = None
            self.checkpoint()
            if expired.is_set():
                raise VoiceError(TIMEOUT_MSG) from None

    def speakers(self):
        return styles(decode(self._request("GET", "/speakers")))

    def analyze(self, text, style_id, *, speed=None, strict=False):
        if not valid_script(text):
            raise VoiceError(f"台本は1〜{MAX_TEXT}文字で入力してください。")
        check_id(style_id)
        params = urlencode({"text": text, "speaker": style_id})
        raw = decode(self._request("POST", "/audio_query?" + params))
        body = query_body(raw, speed)
        if strict:
            from .accent import check_duration

            verified = decode(body)
            check(raw.keys() <= verified.keys() | {"kana", "pauseLength"})
            for p in raw["accent_phrases"]:
                check(p.keys() <= {"moras", "accent", "pause_mora", "is_interrogative"})
                for m in [*p["moras"], p.get("pause_mora")]:
                    if m is not None:
                        check(
                            m.keys()
                            <= {"text", "consonant", "consonant_length", "vowel", "vowel_length", "pitch"}
                        )
            check_duration(verified)
        return body

    def synthesize(self, text, style_id, *, speed=None, tuning=""):
        body = self.analyze(text, style_id, speed=speed, strict=bool(tuning))
        if tuning:
            from .accent import apply

            body = apply(body, tuning)
        wav = self._request("POST", f"/synthesis?speaker={style_id}", body, audio=True)
        duration(wav)
        return wav


def generate(
    engine,
    project,
    frame,
    lane,
    text,
    style_id,
    filename,
    credit=None,
    *,
    guard=None,
    speech=None,
    target=None,
):
    """Validate the complete edit before publishing a new file. Never overwrite."""
    try:
        path = storage.local(filename)
        require(path.suffix.lower() == ".wav", "保存先には .wav を指定してください。")
        require(not path.exists(), "同名ファイルがあります。別の名前を指定してください。")
        require(all(Path(a.path) != path for a in project.assets), "既存素材と別の名前を指定してください。")
        if guard is not None:
            guard()
        wav = (
            engine.synthesize(text, style_id, tuning=speech.tuning)
            if speech and speech.tuning
            else engine.synthesize(text, style_id)
        )
        seconds = duration(wav)
        length = (len(wav) - 44) * project.fps // (2 * RATE)
        require(0 < length <= 86400 * project.fps - frame, "音声の長さが配置できる範囲を超えています。")
        if target is not None:
            lane, index = target
            require(project.tracks[lane].kind == "narration" and speech is not None)
        elif not (0 <= lane < len(project.tracks) and project.tracks[lane].kind == "narration"):
            lane = next(
                (i for i, t in enumerate(project.tracks) if t.kind == "narration"), len(project.tracks)
            )

        def place(p):
            if lane == len(p.tracks):
                p.tracks.append(Track("narration", "ナレーション"))
            clips = p.tracks[lane].clips
            if target is None:
                clips.append(Clip(asset=len(p.assets), start=frame, length=length))
            else:
                clip = clips[index]
                old = p.assets[clip.asset]
                require(old.speech is not None)
                untrimmed = not clip.offset and clip.length == int(old.duration * p.fps / clip.speed + 1e-6)
                if untrimmed:
                    end = clip.start + int(seconds * p.fps / clip.speed + 1e-6)
                    require(
                        not any(clip.end <= other.start < end for other in clips),
                        "長くなった音声が次のクリップに重なります。先に間隔を広げてください。",
                    )
                    clip.length = end - clip.start
                require(
                    clip.offset + clip.length * clip.speed / p.fps <= seconds + 1e-6
                    and max(clip.fade_in, clip.fade_out) <= clip.length,
                    "トリムまたはフェードが新しい音声より長いため変更できません。",
                )
                clip.asset = len(p.assets)
            p.assets.append(
                Asset(str(path), "audio", seconds, audio=True, credit=credit or Credit(), speech=speech)
            )

        trial = History(project)
        trial.apply(place)
        engine.checkpoint()
        if guard is not None:
            guard()
        with storage.output(project, path, ".wav", False, guard=guard) as partial:
            with storage.scratch_writer(partial) as out:
                out.write(wav)
                out.flush()
                os.fsync(out.fileno())
            engine.checkpoint()
            if guard is not None:
                guard()
        return place, target if target is not None else (lane, len(trial.project.tracks[lane].clips) - 1)
    except FileExistsError:
        raise VoiceError("保存中に同名ファイルが作成されました。別の名前を指定してください。") from None
    except OSError:
        raise VoiceError("WAV を保存できません。場所、空き容量、書き込み権限を確認してください。") from None
    except ValueError as error:
        raise VoiceError(str(error)) from None
