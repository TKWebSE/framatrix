"""User template presets (#144): reusable generation settings, stored locally as one JSON file.

A preset keeps settings such as orientation, voice and character. The script, the work's
name and its links are only kept when the user asks for them, so they do not leak into an
unrelated video. Images are never part of a preset.
"""

import os
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from uuid import uuid4

from . import auto_layout, background_audio, characters, voicevox
from .model import check_public_url, require

SCHEMA = "framatrix.preset/v1"
MAX_PRESETS = 50
TEMPLATES = ("manga", "story")
MANGA_CONTENT = ("title", "genre", "lines", "work_url", "referral")
STORY_CONTENT = ("title", "theme")


@dataclass(frozen=True)
class Preset:
    id: str
    name: str
    template: str
    direction: str = auto_layout.PORTRAIT
    silent: bool = False
    voice: characters.Voice | None = None
    speed: float = 1.0
    advert: bool = False
    cover: bool = False
    character_id: str | None = None
    # The script and the work's details, only when the user chose to include them.
    content: dict | None = None
    background: background_audio.Background = background_audio.Background()


def identifier():
    return str(uuid4())


def check_content(template, content):
    if content is None:
        return
    fields = MANGA_CONTENT if template == "manga" else STORY_CONTENT
    require(type(content) is dict and set(content) == set(fields), "プリセットの台本項目が不正です。")
    characters.plain(content["title"], 40, optional=True)
    if template == "manga":
        characters.plain(content["genre"], 16, optional=True)
        lines = content["lines"]
        require(type(lines) is list and len(lines) == 5, "台本は5場面です。")
        for line in lines:
            require(type(line) is str and len(line) <= 100, "台本の各場面は100文字以内です。")
        check_public_url(content["work_url"])
        check_public_url(content["referral"])
    else:
        characters.plain(content["theme"], 200, optional=True)


def check_preset(p):
    require(type(p) is Preset)
    characters.identity(p.id)
    characters.plain(p.name, 40)
    require(p.template in TEMPLATES, "テンプレートの種類が不正です。")
    auto_layout.dimensions(p.direction)
    for flag in (p.silent, p.advert, p.cover):
        require(type(flag) is bool)
    require(type(p.speed) in (int, float) and 0.8 <= p.speed <= 1.2, "話速は0.8〜1.2倍です。")
    if p.voice is not None:
        require(type(p.voice) is characters.Voice)
        voicevox.name(p.voice.name)
        voicevox.name(p.voice.style)
        voicevox.check_id(p.voice.key)
    if p.character_id is not None:
        characters.identity(p.character_id)
    background_audio.validate(p.background)
    check_content(p.template, p.content)
    if p.content and p.template == "manga":
        require(
            p.advert or not p.content["referral"], "紹介リンクを含めるときは広告・PRをオンにしてください。"
        )
    return p


def validate(presets):
    require(type(presets) is tuple and len(presets) <= MAX_PRESETS, "プリセットは50件までです。")
    ids, names = set(), set()
    for p in presets:
        check_preset(p)
        name = (p.template, characters.normalized(p.name))
        require(p.id not in ids, "プリセットIDが重複しています。")
        require(name not in names, f"「{p.name}」という名前のプリセットは既にあります。")
        ids.add(p.id)
        names.add(name)
    return presets


def put(presets, preset):
    """Add a new preset or replace the one with the same ID."""
    result = tuple(preset if p.id == preset.id else p for p in presets)
    if not any(p.id == preset.id for p in presets):
        result += (preset,)
    return validate(result)


def rename(presets, key, name):
    return put(presets, replace(find(presets, key), name=name))


def duplicate(presets, key, name):
    return put(presets, replace(find(presets, key), id=identifier(), name=name))


def delete(presets, key):
    find(presets, key)
    return validate(tuple(p for p in presets if p.id != key))


def find(presets, key):
    found = next((p for p in presets if p.id == key), None)
    require(found is not None, "プリセットが見つかりません。")
    return found


def for_template(presets, template):
    return tuple(p for p in presets if p.template == template)


def to_bytes(presets):
    validate(presets)
    return characters.encode({"schema": SCHEMA, "presets": [asdict(p) for p in presets]})


def from_bytes(raw):
    obj = characters.keys(characters.decode(raw), ("schema", "presets"))
    require(obj["schema"] == SCHEMA and type(obj["presets"]) is list, "プリセットの形式が不正です。")
    result = []
    for item in obj["presets"]:
        require(type(item) is dict)
        if "background" in item:
            fields = characters.keys(item["background"], ("path", "volume", "loop"))
            item["background"] = background_audio.Background(**fields)
        else:
            item["background"] = background_audio.Background()
        characters.keys(item, tuple(Preset.__dataclass_fields__))
        item["voice"] = characters.voice_from_json(item["voice"])
        result.append(Preset(**item))
    return validate(tuple(result))


def default_path():
    from PySide6.QtCore import QStandardPaths

    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
    require(bool(base), "プリセットの保存先が見つかりません。")
    return Path(base) / "FRAMATRIX" / "presets.json"


def load(path=None):
    path = Path(path or default_path())
    if not path.exists():
        return ()
    require(path.is_file(), "プリセットのファイルが不正です。")
    with path.open("rb") as stream:
        return from_bytes(stream.read(characters.MAX_JSON + 1))


def save(presets, path=None):
    """Write atomically. Keep the previous file as presets.json.bak so one bad save is recoverable."""
    path = Path(path or default_path())
    data = to_bytes(presets)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with partial.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists():
            backup = path.with_name(path.name + ".bak")
            backup.write_bytes(path.read_bytes())
        os.replace(partial, path)
    finally:
        if partial.exists():
            partial.unlink()
    require(path.read_bytes() == data, "プリセットを保存できませんでした。")
    return presets
