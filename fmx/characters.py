"""Explicit, local character manifest; fixed ID, reviewed image paths, no automatic content reads."""

import json
import os
import re
import stat
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import gettempdir
from unicodedata import normalize
from uuid import UUID, uuid4

from . import storage, voicevox
from .model import Credit, Project, require, validate_credit

SCHEMA = "framatrix.characters/v1"
MAX_JSON = 256 * 1024
MAX_PROFILES = 16
MAX_VARIANTS = 4
FORMATS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


@dataclass(frozen=True)
class ImageRef:
    expression: str
    path: str
    digest: str


@dataclass(frozen=True)
class Voice:
    name: str
    style: str
    key: int


@dataclass(frozen=True)
class Character:
    id: str
    name: str
    persona: str
    images: tuple[ImageRef, ...]
    confirmed: bool
    notice: str = ""
    voice: Voice | None = None


def identifier():
    return str(uuid4())


def identity(value):
    try:
        require(type(value) is str and str(UUID(value)) == value, "キャラクターIDが不正です。")
    except (TypeError, ValueError, AttributeError):
        raise ValueError("キャラクターIDが不正です。") from None


def plain(value, limit, *, optional=False, multiline=False):
    require(type(value) is str and len(value) <= limit, "入力が長すぎるか形式が不正です。")
    require(optional or bool(value.strip()), "必須項目を入力してください。")
    require(all(c.isprintable() or (multiline and c in "\n\t") for c in value), "制御文字は使えません。")


def normalized(value):
    return normalize("NFKC", value).strip().casefold()


def check_image(ref):
    require(type(ref) is ImageRef)
    plain(ref.expression, 30)
    plain(ref.path, 4096)
    require(storage.check_path(ref.path).suffix.lower() in FORMATS, "ローカルの静止画を指定してください。")
    require(
        type(ref.digest) is str and re.fullmatch("[0-9a-f]{64}", ref.digest), "画像の照合値が不正です。"
    )


def check_character(p):
    require(type(p) is Character)
    identity(p.id)
    plain(p.name, 40)
    plain(p.persona, 1000, optional=True, multiline=True)
    validate_credit(Credit(notice=p.notice))
    require(type(p.confirmed) is bool)
    require(type(p.images) is tuple and 1 <= len(p.images) <= MAX_VARIANTS, "画像は1〜4枚です。")
    names = set()
    for ref in p.images:
        check_image(ref)
        key = normalized(ref.expression)
        require(key not in names, "表情名が重複しています。")
        names.add(key)
    require(p.images[0].expression == "標準", "最初の表情は標準画像です。")
    if p.voice is not None:
        require(type(p.voice) is Voice)
        voicevox.name(p.voice.name)
        voicevox.name(p.voice.style)
        voicevox.check_id(p.voice.key)


def validate_library(profiles):
    require(type(profiles) is tuple and len(profiles) <= MAX_PROFILES, "キャラクターは16人までです。")
    ids, names = set(), set()
    for p in profiles:
        check_character(p)
        name = normalized(p.name)
        require(p.id not in ids and name not in names, "IDまたはキャラクター名が重複しています。")
        ids.add(p.id)
        names.add(name)
    return profiles


def save_profile(profiles, profile):
    check_character(profile)
    result = tuple(profile if p.id == profile.id else p for p in profiles)
    if not any(p.id == profile.id for p in profiles):
        result += (profile,)
    return validate_library(result)


def delete_profile(profiles, key):
    identity(key)
    require(any(p.id == key for p in profiles), "キャラクターが見つかりません。")
    return validate_library(tuple(p for p in profiles if p.id != key))


def keys(obj, expected):
    require(type(obj) is dict and set(obj) == set(expected), "JSON の項目が不正です。")
    return obj


def image_from_json(raw):
    return ImageRef(**keys(raw, ("expression", "path", "digest")))


def voice_from_json(raw):
    return None if raw is None else Voice(**keys(raw, ("name", "style", "key")))


def decode(raw):
    require(type(raw) is bytes and 0 < len(raw) <= MAX_JSON, "JSON は256 KiB 以下です。")

    def pairs(items):
        result = dict(items)
        require(len(result) == len(items), "JSON の項目が重複しています。")
        return result

    def reject(_):
        raise ValueError("JSON の数値が不正です。")

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=reject)
    except (UnicodeError, RecursionError, json.JSONDecodeError):
        raise ValueError("UTF-8 の JSON を指定してください。") from None


def encode(value):
    raw = (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    require(len(raw) <= MAX_JSON, "JSON は256 KiB 以下です。")
    return raw


def read_json(path):
    path = storage.local(path)
    require(path.suffix.lower() == ".json" and path.is_file(), "ローカルのJSONを選んでください。")
    with path.open("rb") as stream:
        return decode(stream.read(MAX_JSON + 1))


def directory_identity(path):
    info = storage.local(path).lstat()
    require(stat.S_ISDIR(info.st_mode), "ローカルの保存先を選んでください。")
    return info


def same_directory(path, before):
    try:
        return os.path.samestat(before, directory_identity(path))
    except (OSError, ValueError):
        return False


@contextmanager
def image_snapshot(path):
    """Use one bounded byte snapshot for digest and image decoding."""
    path = storage.local(path)
    require(path.suffix.lower() in FORMATS, "ローカルの静止画を指定してください。")
    with storage._scratch(storage.local(Path(gettempdir()))) as folder:
        snapshot = folder / ("image" + path.suffix.lower())
        digest = storage.image_digest(path, snapshot)
        yield path, digest, snapshot


def write_new(path, raw):
    path = storage.local(path)
    require(
        path.suffix.lower() == ".json" and path.parent.is_dir(), "ローカルのJSON保存先を選んでください。"
    )
    require(not path.exists(), "既存ファイルは上書きしません。新しい名前を指定してください。")
    owner = directory_identity(path.parent)
    with storage.output(Project(), path, ".json", False) as partial:
        require(same_directory(path.parent, owner), "保存先が変更されました。")
        with storage.scratch_writer(partial) as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        require(same_directory(path.parent, owner), "保存先が変更されました。")
    return path


def library_bytes(profiles):
    validate_library(profiles)
    return encode({"schema": SCHEMA, "characters": [asdict(p) for p in profiles]})


def load_library(path):
    raw = keys(read_json(path), ("schema", "characters"))
    require(raw["schema"] == SCHEMA and type(raw["characters"]) is list)
    require(len(raw["characters"]) <= MAX_PROFILES)
    profiles = []
    for obj in raw["characters"]:
        keys(obj, ("id", "name", "persona", "images", "confirmed", "notice", "voice"))
        require(type(obj["images"]) is list and 1 <= len(obj["images"]) <= MAX_VARIANTS)
        profiles.append(
            Character(
                obj["id"],
                obj["name"],
                obj["persona"],
                tuple(image_from_json(i) for i in obj["images"]),
                obj["confirmed"],
                obj["notice"],
                voice_from_json(obj["voice"]),
            )
        )
    # Only manifest metadata is imported; paths are not opened until explicit generation.
    return validate_library(tuple(profiles))
