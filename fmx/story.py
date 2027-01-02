"""Generic local short-story template. Character IDs reference fixed reviewed image bytes."""

import os
import stat
from contextlib import suppress
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import mkdtemp

from . import auto_layout, characters, credits, media, storage, voice_start, voicevox
from .characters import ImageRef
from .manga import _captions, _wrap
from .model import Asset, Clip, Credit, Project, Track, require, validate

SCHEMA = "framatrix.story/v1"
FPS = 30
MAX_SCENES = 6
MAX_IMAGES = 5


@dataclass(frozen=True)
class Scene:
    speaker_id: str
    expression: str
    line: str
    seconds: int
    companion_id: str | None = None
    background: ImageRef | None = None
    background_confirmed: bool = False


@dataclass(frozen=True)
class Draft:
    title: str
    theme: str
    scenes: tuple[Scene, ...]


def chosen_expression(profile, expression):
    ref = next((i for i in profile.images if i.expression == expression), None)
    require(ref is not None, "登録済みの表情を選んでください。")
    return ref


def check_draft(draft, profiles, *, ready=False, silent=True):
    characters.validate_library(profiles)
    catalog = {p.id: p for p in profiles}
    require(type(draft) is Draft)
    characters.plain(draft.title, 40)
    characters.plain(draft.theme, 200, optional=True)
    require(type(draft.scenes) is tuple and 1 <= len(draft.scenes) <= MAX_SCENES, "場面は1〜6件です。")
    images = set()
    for i, scene in enumerate(draft.scenes, 1):
        require(type(scene) is Scene)
        characters.identity(scene.speaker_id)
        require(scene.speaker_id in catalog, f"場面{i}のキャラクターが見つかりません。")
        p = catalog[scene.speaker_id]
        ref = chosen_expression(p, scene.expression)
        images.add((ref.path, ref.digest, p.notice))
        require(
            voicevox.valid_script(scene.line) and len(scene.line) <= 100, f"場面{i}は台本1〜100文字です。"
        )
        require(type(scene.seconds) is int and 2 <= scene.seconds <= 20, f"場面{i}は2〜20秒です。")
        if ready:
            require(silent or p.voice is not None, f"場面{i}の話者を登録するか無音を選んでください。")
        if scene.companion_id is not None:
            characters.identity(scene.companion_id)
            require(
                scene.companion_id in catalog and scene.companion_id != scene.speaker_id,
                "同席キャラが不正です。",
            )
            c = catalog[scene.companion_id]
            ref = c.images[0]
            images.add((ref.path, ref.digest, c.notice))
        require(type(scene.background_confirmed) is bool)
        if scene.background is not None:
            characters.check_image(scene.background)
            require(scene.background.expression == "背景")
            images.add((scene.background.path, scene.background.digest, ""))
    require(len(images) <= MAX_IMAGES, "短編テンプレートの使用画像は5種までです。")
    return catalog


def script_bytes(draft, profiles):
    check_draft(draft, profiles)
    return characters.encode({"schema": SCHEMA, **asdict(draft)})


def load_script(path, profiles):
    raw = characters.keys(characters.read_json(path), ("schema", "title", "theme", "scenes"))
    require(raw["schema"] == SCHEMA and type(raw["scenes"]) is list)
    require(1 <= len(raw["scenes"]) <= MAX_SCENES)
    scenes = []
    for obj in raw["scenes"]:
        characters.keys(
            obj,
            (
                "speaker_id",
                "expression",
                "line",
                "seconds",
                "companion_id",
                "background",
                "background_confirmed",
            ),
        )
        require(type(obj["background_confirmed"]) is bool)
        bg = None if obj["background"] is None else characters.image_from_json(obj["background"])
        scenes.append(
            Scene(
                obj["speaker_id"],
                obj["expression"],
                obj["line"],
                obj["seconds"],
                obj["companion_id"],
                bg,
                False,
            )
        )
    draft = Draft(raw["title"], raw["theme"], tuple(scenes))
    check_draft(draft, profiles)
    return draft


def prompt_text(title, theme, profiles):
    characters.plain(title, 40)
    characters.plain(theme, 200, optional=True)
    characters.validate_library(profiles)
    require(profiles, "先にキャラクターを登録してください。")
    data = [
        {"id": p.id, "name": p.name, "persona": p.persona, "expressions": [i.expression for i in p.images]}
        for p in profiles
    ]
    sample = Draft(title, theme, (Scene(profiles[0].id, "標準", "セリフ", 6),))
    return (
        "登録済みキャラクターの短編台本を UTF-8 JSON で提案してください。1〜6場面、2〜20秒/場面、"
        "100文字以内/セリフ。speaker_idとexpressionは登録済みID/表情、companion_idは別IDかnull。"
        "background=null、background_confirmed=falseのまま。固有名から外見を生成しません。\n"
        + characters.encode({"characters": data}).decode("utf-8")
        + "\n出力形式：\n"
        + script_bytes(sample, profiles).decode("utf-8")
    )


def verify(ref):
    path = storage.local(ref.path)
    require(
        storage.image_digest(path) == ref.digest, "確認後に画像が変更されました。素材を選び直してください。"
    )
    return path


def image_asset(ref, notice, confirmed=False):
    with characters.image_snapshot(ref.path) as (path, digest, snapshot):
        require(digest == ref.digest, "確認後に画像が変更されました。素材を選び直してください。")
        asset = media.probe(snapshot)
        require(asset.kind == "image", "静止画を指定してください。")
        media.run("ffmpeg", ["-xerror", *media.input_args(snapshot), "-frames:v", "1", "-f", "null", "-"])
    verify(ref)
    asset.path = str(path)
    # Record a confirmation only where the user made one for this exact image and credit.
    asset.credit = Credit(notice=notice, confirmed=confirmed is True)
    asset.image_digest = ref.digest
    return asset


def visuals(draft, catalog, engine):
    assets, refs, indexes = [], [], {}

    def add(ref, notice="", confirmed=False):
        engine.checkpoint()
        key = (ref.path, ref.digest, notice)
        if key not in indexes:
            indexes[key] = len(assets)
            assets.append(image_asset(ref, notice, confirmed))
            refs.append(ref)
        return indexes[key]

    shots = []
    for scene in draft.scenes:
        p = catalog[scene.speaker_id]
        main = add(chosen_expression(p, scene.expression), p.notice, p.confirmed)
        side = None
        if scene.companion_id is not None:
            c = catalog[scene.companion_id]
            side = add(c.images[0], c.notice, c.confirmed)
        back = (
            add(scene.background, "", scene.background_confirmed) if scene.background is not None else None
        )
        shots.append((main, side, back))
    return assets, refs, shots


def synthesize(draft, catalog, engine, report, silent):
    if silent:
        return []
    result = []
    for i, scene in enumerate(draft.scenes, 1):
        voice = catalog[scene.speaker_id].voice
        voice_start.verify(engine)
        available = set(engine.speakers())
        require(
            (voice.name, voice.style, voice.key) in available, f"場面{i}の話者・スタイルが変わりました。"
        )
        engine.checkpoint()
        voice_start.verify(engine)
        wav = engine.synthesize(scene.line, voice.key)
        require(
            0.2 <= voicevox.duration(wav) <= scene.seconds,
            f"場面{i}の音声が指定尺に収まりません。秒数を調整してください。",
        )
        result.append(wav)
        report(20 + 60 * i // len(draft.scenes))
    return result


def compose(draft, catalog, assets, shots, audio, root, *, direction=auto_layout.PORTRAIT):
    width, height = auto_layout.dimensions(direction)
    landscape = direction == auto_layout.LANDSCAPE
    project = Project(width=width, height=height, fps=FPS, assets=assets, background="#101a30")
    ids = list(dict.fromkeys(key for s in draft.scenes for key in (s.speaker_id, s.companion_id) if key))
    actors = {key: Track("overlay", "キャラ: " + catalog[key].name) for key in ids}
    voices = {key: Track("narration", "音声: " + catalog[key].name) for key in ids}
    title, subtitles, background = (
        Track("subtitle", "題名"),
        Track("subtitle", "字幕"),
        Track("video", "背景"),
    )
    project.tracks = [title, subtitles, *actors.values(), background, *voices.values(), Track("bgm", "BGM")]
    total = sum(s.seconds for s in draft.scenes) * FPS
    title.clips.append(
        Clip(
            text="\n".join(_wrap(draft.title, 20 if landscape else 15)),
            length=total,
            y=-414 if landscape else -750,
            size=48 if landscape else 58,
            box=False,
        )
    )
    outputs, start = [], 0
    for i, (scene, (main, side, back)) in enumerate(zip(draft.scenes, shots, strict=True)):
        length = scene.seconds * FPS
        if landscape:
            slot = (820, 590) if side is not None else (1560, 590)
            main_scale = auto_layout.fit_scale(assets[main], (width, height), slot)
            main_x, main_y = (-450 if side is not None else 0), 0
            side_scale = (
                auto_layout.fit_scale(assets[side], (width, height), slot) if side is not None else 0
            )
            side_x = 450
        else:
            main_scale, side_scale = (0.46 if side is not None else 0.76), 0.46
            main_x, main_y, side_x = (-255 if side is not None else 0), 80, 255
        actors[scene.speaker_id].clips.append(
            Clip(
                asset=main,
                start=start,
                length=length,
                x=main_x,
                y=main_y,
                scale=main_scale,
            )
        )
        if side is not None:
            actors[scene.companion_id].clips.append(
                Clip(asset=side, start=start, length=length, x=side_x, y=main_y, scale=side_scale)
            )
        if back is not None:
            background.clips.append(Clip(asset=back, start=start, length=length, cover=True))
        if audio:
            data = audio[i]
            path = root / f"voice-{i + 1:02}.wav"
            spoken = (len(data) - 44) * FPS // (2 * voicevox.RATE)
            voice = catalog[scene.speaker_id].voice
            credit = Credit(
                notice=f"VOICEVOX:{voice.name}",
                source="https://voicevox.hiroshiba.jp/",
                terms="https://voicevox.hiroshiba.jp/term/",
            )
            voices[scene.speaker_id].clips.append(
                Clip(asset=len(project.assets), start=start, length=spoken)
            )
            project.assets.append(
                Asset(str(path), "audio", voicevox.duration(data), audio=True, credit=credit)
            )
            outputs.append((path, data))
        _captions(
            subtitles,
            catalog[scene.speaker_id].name + "： " + scene.line,
            start,
            length,
            landscape=landscape,
        )
        start += length
    validate(project)
    return project, outputs


def build(
    draft, profiles, folder, engine, report, *, silent, direction=auto_layout.PORTRAIT, background=None
):
    auto_layout.dimensions(direction)
    require(type(silent) is bool)
    catalog = check_draft(draft, profiles, ready=True, silent=silent)
    parent = storage.local(folder)
    parent_owner = characters.directory_identity(parent)
    assets, refs, shots = visuals(draft, catalog, engine)
    report(15)
    audio = synthesize(draft, catalog, engine, report, silent)
    for ref in refs:
        engine.checkpoint()
        verify(ref)
    require(characters.same_directory(parent, parent_owner), "保存先が変更されました。")
    root = Path(mkdtemp(prefix="FMX-story-", dir=parent))
    root_owner = characters.directory_identity(root)
    created = []

    def owned():
        return characters.same_directory(parent, parent_owner) and characters.same_directory(
            root, root_owner
        )

    def check_owner():
        require(owned(), "生成先フォルダーが変更されました。")

    try:
        check_owner()
        project, outputs = compose(draft, catalog, assets, shots, audio, root, direction=direction)
        path = root / "project.fmx"
        from .background_audio import place

        place(project, background)
        text, warnings = credits.report(project)
        if warnings:
            text += f"\n\n【下書き】公開前のクレジット等の要確認: {len(warnings)} 件。"
        used = {key for s in draft.scenes for key in (s.speaker_id, s.companion_id) if key}
        snapshot = tuple(p for p in profiles if p.id in used)
        outputs.extend(
            [
                (root / "story.json", script_bytes(draft, profiles)),
                (root / "characters.json", characters.library_bytes(snapshot)),
                (root / "説明欄.txt", text.encode("utf-8")),
                (path, storage.project_bytes(project)),
            ]
        )

        for target, data in outputs:
            engine.checkpoint()
            check_owner()
            initial = None
            try:
                with storage.local(target).open("xb") as out:
                    initial = os.fstat(out.fileno())
                    out.write(data)
                    out.flush()
                    os.fsync(out.fileno())
            finally:
                # Windows can finalize timestamps after close. Record only the same
                # regular file and only if both original directories remain.
                if initial is not None and owned():
                    with suppress(OSError, ValueError):
                        now = target.lstat()
                        if stat.S_ISREG(now.st_mode) and os.path.samestat(initial, now):
                            created.append((target, now))
            check_owner()
        engine.checkpoint()
        check_owner()
        report(100)
        check_owner()
        return project, path
    except Exception:
        # Never traverse a renamed or substituted parent/root.
        for target, before in reversed(created):
            if not owned():
                break
            with suppress(OSError, ValueError):
                now = storage.local(target).lstat()
                storage.unchanged(before, now)
                if stat.S_ISREG(now.st_mode) and now.st_ctime_ns == before.st_ctime_ns and owned():
                    target.unlink()
        if owned():
            with suppress(OSError, ValueError):
                root.rmdir()

        raise
