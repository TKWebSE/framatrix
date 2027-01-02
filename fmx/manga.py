"""Local, permission-gated manga presentation. No scraping or remote assets."""

import os
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from tempfile import mkdtemp

from . import auto_layout, characters, credits, media, storage, voice_start, voicevox
from .model import (
    Asset,
    Clip,
    Credit,
    Key,
    Project,
    Promotion,
    Track,
    require,
    validate,
    validate_promotion,
)

DEFAULT_LINES = (
    "もしも、夜空の星を手紙にして、大切な人に届けられたら。あなたは誰に、何を伝えますか。",
    "『星を届ける夜』。夜空から降る星を届ける、配達人の物語です。",
    "舞台は、夜になると小さな星が降ってくる港町。配達人のユイは、宛先の消えた星を一つ拾います。手がかりは、遠くの灯台を描いた古い切手だけ。",
    "見どころは、旅の途中で出会う人たちの記憶が、一枚の絵のようにつながっていくところ。最初のページに描かれた灯台にも、ぜひ注目してください。",
    "この星が最後に誰のもとへ届くのか。物語の続きも気になりますね。詳しくは動画の説明欄のURLから。",
)
FPS = 30
TOTAL = 60 * FPS


@dataclass(frozen=True)
class Draft:
    title: str
    genre: str
    lines: tuple[str, ...]
    images: tuple[str, ...]
    work_url: str
    referral: str
    style_id: int | None
    speaker: str
    speed: float
    cover: bool
    digests: tuple[str, ...] = ()
    # Only paid, rewarded or sponsored introductions carry the on-screen and description label.
    advert: bool = False
    # A character from the shared library shown over every scene (#148). Scenes stay as they are.
    character: characters.Character | None = None


class ImageChanged(ValueError):
    pass


def image_digest(path):
    try:
        return storage.image_digest(path)
    except (ValueError, OSError):
        raise ImageChanged("32 MiB 以下のローカル画像を選び直してください。") from None


def _verify_images(draft):
    if len(draft.images) != len(draft.digests):
        raise ImageChanged("画像を選び直してください。")
    for path, digest in zip(draft.images, draft.digests, strict=True):
        if image_digest(path) != digest:
            raise ImageChanged("確認後に素材が変更されました。画像を選び直してください。")


def _images(draft, engine):
    limit = 4 if draft.character is not None else 5
    require(1 <= len(draft.images) <= limit, f"使用できる画像を1〜{limit}枚選んでください。")
    _verify_images(draft)
    result = []
    for raw, digest in zip(draft.images, draft.digests, strict=True):
        engine.checkpoint()
        path = storage.local(raw)
        require(
            path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
            and path.is_file()
            and path.stat().st_size <= 32 * 1024**2,
            "32 MiB 以下のローカル画像を選んでください。",
        )
        asset = media.probe(path)
        require(asset.kind == "image", "静止画を指定してください。")
        # Decode one frame with the same file-only input restrictions as export.
        media.run("ffmpeg", ["-xerror", *media.input_args(path), "-frames:v", "1", "-f", "null", "-"])
        # The user chose the file, but nobody confirmed its terms here. Record it as unconfirmed;
        # the credits dialog is where a person confirms the source and the conditions.
        asset.credit = Credit()
        asset.image_digest = digest
        result.append(asset)
    return result


def _character(draft):
    """The chosen character's standard picture, checked against the registered bytes."""
    if draft.character is None:
        return None
    from . import story  # story imports this module

    profile = draft.character
    characters.check_character(profile)
    return story.image_asset(profile.images[0], profile.notice, profile.confirmed)


def scene_lengths(lines, frames):
    # No time compression. Allocate room for reading and rests after each utterance.
    minimum = [max(n + 6, 60, len(line) * 3) for line, n in zip(lines, frames, strict=True)]
    spare = TOTAL - sum(minimum)
    require(spare >= 0, "60秒に収まりません。台本を短くして再生成してください。")
    weight = sum(map(len, lines))
    lengths = [n + spare * len(line) // weight for n, line in zip(minimum, lines, strict=True)]
    lengths[-1] += TOTAL - sum(lengths)
    return lengths


def _wrap(text, width):
    """Balance line lengths, preferring punctuation and keeping short Latin words intact."""
    # Find the cheapest suffix for each possible break. The script is at most 100 characters.
    best = {len(text): (0, [])}
    for start in reversed(range(len(text))):
        choices = []
        for end in range(start + 1, min(start + width, len(text)) + 1):
            cost, rows = best[end]
            cost += (width - (end - start)) ** 2 + 15
            if end < len(text):
                left, right = text[end - 1], text[end]
                if right in "。！？、』」）" or left in "『「（":
                    cost += 150
                if left in "。！？、":
                    cost -= 28
                if left.isascii() and left.isalnum() and right.isascii() and right.isalnum():
                    cost += 100
            choices.append((cost, [text[start:end], *rows]))
        best[start] = min(choices)
    return best[0][1]


def _captions(track, line, start, span, *, landscape=False):
    rows = _wrap(" ".join(line.split()), 26 if landscape else 13)
    groups = ["\n".join(rows[i : i + 2]) for i in range(0, len(rows), 2)]
    weight = sum(map(len, groups))
    elapsed = 0
    for i, part in enumerate(groups):
        offset = i + (span - len(groups)) * elapsed // weight
        elapsed += len(part)
        track.clips.append(
            Clip(
                text=part,
                start=start + offset,
                length=i + 1 + (span - len(groups)) * elapsed // weight - offset,
                y=412 if landscape else 505,
                size=50 if landscape else 61,
                outline=3,
            )
        )


def _compose(draft, project, root, audio, character=None):
    titles, subtitles, pictures, voices = (
        Track("subtitle", "作品名・案内"),
        Track("subtitle", "字幕"),
        Track("video", "紹介画像"),
        Track("narration", "ナレーション"),
    )
    landscape = project.width > project.height
    actor = []
    if character is not None:
        # One editable overlay over all scenes; the scene structure of the template is unchanged.
        actor = [Track("overlay", "キャラ: " + draft.character.name)]
        scale = auto_layout.fit_scale(character, (project.width, project.height), (440, 560))
        actor[0].clips.append(
            Clip(
                asset=len(project.assets),
                length=TOTAL,
                x=700 if landscape else 300,
                y=230 if landscape else 560,
                scale=scale if landscape else 0.42,
            )
        )
        project.assets.append(character)
    project.tracks = [titles, subtitles, *actor, pictures, voices, Track("bgm", "BGM")]
    if project.promotion.advert:
        titles.clips.append(
            Clip(
                text="PR  /  広告",
                length=TOTAL,
                y=-468 if landscape else -794,
                x=-765 if landscape else -333,
                size=32 if landscape else 37,
                color="#ffdf84",
            )
        )
    frames = [(len(data) - 44) * FPS // (voicevox.RATE * 2) for data in audio] or [0] * 5
    lengths = scene_lengths(draft.lines, frames)
    image_count = len(project.assets) - (character is not None)
    start = 0
    for i, (line, length) in enumerate(zip(draft.lines, lengths, strict=True)):
        # Fit leaves the whole page visible. Only animate a crop with explicit permission.
        zoom = 1.065 if draft.cover else 0.96
        pan = (-22 if i % 2 else 22) if draft.cover else 0
        keys = [Key(0, -pan, 0, zoom, 1), Key(length - 1, pan, 0, zoom + 0.04, 1)]
        if landscape and not draft.cover:
            scale = auto_layout.fit_scale(
                project.assets[i % image_count], (project.width, project.height), (1680, 590)
            )
            keys = [Key(0, 0, 0, scale * 0.95, 1), Key(length - 1, 0, 0, scale, 1)]
        if i % 2:
            keys[0].scale, keys[1].scale = keys[1].scale, keys[0].scale
        pictures.clips.append(
            Clip(asset=i % image_count, start=start, length=length, cover=draft.cover, keys=keys)
        )
        if landscape:
            headline = "詳しくは説明欄のURLから" if i == 4 else "\n".join(_wrap(draft.title, 24))
        else:
            headline = "詳しくは説明欄の\nURLから" if i == 4 else "\n".join(_wrap(draft.title, 12))
        titles.clips.append(
            Clip(
                text=headline,
                start=start,
                length=length,
                size=52 if landscape else 69,
                y=-365 if landscape else -596,
                color="#ffdf84" if i == 4 else "#ffffff",
            )
        )
        _captions(subtitles, line, start, frames[i] or length, landscape=landscape)
        if audio:
            path = root / f"voice-{i + 1:02}.wav"
            credit = Credit(
                notice=f"VOICEVOX:{draft.speaker}",
                source="https://voicevox.hiroshiba.jp/",
                terms="https://voicevox.hiroshiba.jp/term/",
            )
            voices.clips.append(Clip(asset=len(project.assets), start=start, length=frames[i]))
            project.assets.append(
                Asset(str(path), "audio", voicevox.duration(audio[i]), audio=True, credit=credit)
            )
        start += length
    validate(project)


def build(draft, folder, engine, report, *, direction=auto_layout.PORTRAIT, background=None):
    """Finish validation and synthesis before creating a unique private output folder."""
    width, height = auto_layout.dimensions(direction)
    parent = storage.local(folder)
    require(parent.is_dir(), "ローカルの保存先フォルダを選んでください。")
    require(type(draft.advert) is bool)
    promotion = Promotion(draft.title, draft.genre, draft.work_url, draft.referral, draft.advert)
    validate_promotion(promotion)
    require(
        len(draft.lines) == 5
        and all(voicevox.valid_script(line) and len(line) <= 100 for line in draft.lines),
        "台本の各場面に1〜100文字を入力してください。",
    )
    require(type(draft.cover) is bool)
    require(type(draft.speed) in (float, int) and 0.8 <= draft.speed <= 1.2, "話速は0.8〜1.2倍です。")
    images = _images(draft, engine)
    character = _character(draft)
    project = Project(
        width=width, height=height, fps=FPS, assets=images, promotion=promotion, background="#101a30"
    )
    audio = []
    report(10)
    if draft.style_id is not None:
        voicevox.name(draft.speaker)
        for i, line in enumerate(draft.lines):
            engine.checkpoint()
            voice_start.verify(engine)
            wav = engine.synthesize(line, draft.style_id, speed=draft.speed)
            require(voicevox.duration(wav) >= 0.2, "音声が短すぎます。台本を確認してください。")
            audio.append(wav)
            require(
                sum(len(data) - 44 for data in audio) <= 60 * voicevox.RATE * 2,
                "音声が60秒を超えました。台本を短くしてください。",
            )
            report(20 + 14 * i)

    engine.checkpoint()
    _verify_images(draft)
    root = Path(mkdtemp(prefix="FMX-manga-", dir=storage.local(parent)))
    created = []
    try:
        _compose(draft, project, root, audio, character)
        from .background_audio import place

        place(project, background)
        text, warnings = credits.report(project)
        if warnings:
            text += (
                f"\n\n【下書き】公開前にアプリでクレジット等の要確認 {len(warnings)} 件を確認してください。"
            )
        path = root / "project.fmx"
        outputs = [(root / f"voice-{i + 1:02}.wav", data) for i, data in enumerate(audio)]
        outputs.extend(
            [(root / "説明欄.txt", text.encode("utf-8")), (path, storage.project_bytes(project))]
        )
        for target, data in outputs:
            engine.checkpoint()
            with storage.local(target).open("xb") as out:
                try:
                    out.write(data)
                    out.flush()
                    os.fsync(out.fileno())
                finally:
                    created.append((target, os.fstat(out.fileno())))
        engine.checkpoint()
        report(100)
        return project, path
    except Exception:
        # Do not recursively remove unexpected files, or follow substituted paths.
        for target, before in reversed(created):
            with suppress(OSError, ValueError):
                storage.unchanged(before, storage.local(target).stat())
                target.unlink()
        with suppress(OSError, ValueError):
            storage.local(root).rmdir()
        raise
