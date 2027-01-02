"""Local-only template validation and filesystem boundaries."""

from dataclasses import replace

import pytest

from fmx import credits, manga, render, storage, voicevox
from fmx.model import check_public_url


@pytest.fixture
def draft(still):
    return manga.Draft(
        "空の庭",
        "物語",
        manga.DEFAULT_LINES,
        (str(still),),
        "",
        "",
        None,
        "",
        1,
        False,
        (manga.image_digest(still),),
    )


@pytest.mark.parametrize(
    "url",
    [
        "file:///x",
        "http://example.org",
        "https://user@example.com",
        "https://127.0.0.1",
        "https://localhost",
        "https://service.local",
        "https://[::1]/",
        "https://server",
        "https://0x7f000001",
        "https://example.org:8000",
        "https://example.org\n",
        "https://example.org/" + "a" * 2048,
    ],
)
def test_reject_unsafe_display_link(url):
    with pytest.raises(ValueError):
        check_public_url(url)


def test_readable_lines():
    for text in [*manga.DEFAULT_LINES, "詳しくは動画の説明欄のURLから。"]:
        rows = manga._wrap(text, 13)
        assert "".join(rows) == text
        assert all(len(row) <= 13 for row in rows)
        if "URL" in text:
            assert "URL" in "\n".join(rows)


def test_saved_draft_protects_images(draft, tmp_path, still):
    template, path = manga.build(replace(draft, advert=True), tmp_path, voicevox.Engine(), lambda _: None)
    saved = storage.load(path)
    assert saved == template
    assert "紹介URL未入力" in credits.report(saved)[0]
    assert saved.assets[0].image_digest == draft.digests[0]
    target = tmp_path / "out.mp4"
    target.write_bytes(b"original")
    saved.assets[0].credit = replace(saved.assets[0].credit, confirmed=False)
    with pytest.raises(ValueError, match=f"素材 1「{still.name}」.*再確認"):
        render.render(saved, target, overwrite=True)
    still.write_bytes(still.read_bytes() + b"changed")
    with pytest.raises(ValueError, match=f"素材 1「{still.name}」.*画像が変更"):
        render.render(template, target, overwrite=True)
    assert target.read_bytes() == b"original"


def test_cleanup_on_cancel_and_racing_file(tmp_path, draft, monkeypatch):
    before = set(tmp_path.iterdir())
    engine = voicevox.Engine()
    monkeypatch.setattr(manga.os, "fsync", lambda _: engine.cancel())
    with pytest.raises(voicevox.VoiceError, match="中止"):
        manga.build(draft, tmp_path, engine, lambda _: None)
    assert set(tmp_path.iterdir()) == before

    def race(_):
        target = next(tmp_path.glob("FMX-manga-*")) / "project.fmx"
        target.write_bytes(b"other")

    monkeypatch.setattr(manga.os, "fsync", race)
    with pytest.raises(FileExistsError):
        manga.build(draft, tmp_path, voicevox.Engine(), lambda _: None)
    (folder,) = set(tmp_path.iterdir()) - before
    assert list(folder.iterdir()) == [folder / "project.fmx"]
    assert (folder / "project.fmx").read_bytes() == b"other"


def test_shots_reuse_verified_image_even_if_original_changes(draft, tmp_path, still, app):
    from PySide6.QtGui import QColor, QImage

    from fmx.model import Clip
    from tests.media import rgb_frames

    project, _ = manga.build(draft, tmp_path, voicevox.Engine(), lambda _: None)
    project.assets[0].credit = replace(project.assets[0].credit, confirmed=True)
    project.width, project.height = 160, 90
    project.tracks = [project.tracks[2]]
    project.tracks[0].clips = [Clip(start=n, asset=0, length=10) for n in (0, 10, 20)]
    target = tmp_path / "shots.mp4"
    original = still.read_bytes()

    def change(percent):
        if percent == 9:
            replacement = QImage(320, 180, QImage.Format.Format_RGB32)
            replacement.fill(QColor("blue"))
            assert replacement.save(str(still))
        if percent == 66:
            still.write_bytes(original)

    render.render(project, target, progress=change)
    assert rgb_frames(target, 160, 90, [15])[15][3 * (45 * 160 + 80)] > 200


def test_tampered_project_cannot_allocate_unlimited_snapshots(draft, tmp_path):
    template, _ = manga.build(draft, tmp_path, voicevox.Engine(), lambda _: None)
    template.assets *= 6
    with pytest.raises(ValueError, match="5枚"):
        storage.project_bytes(template)


def test_advert_label_only_for_adverts(draft, tmp_path):
    """#136: plain introductions carry no advertising label; rewarded ones always do."""
    plain, path = manga.build(draft, tmp_path, voicevox.Engine(), lambda _: None)
    texts = [c.text for t in plain.tracks for c in t.clips]
    assert not any("広告" in text for text in texts)
    report, warnings = credits.report(plain)
    assert (
        report.startswith("【作品情報】")
        and "広告" not in report
        and "紹介 URL が未入力です" not in warnings
    )
    assert storage.load(path).promotion.advert is False
    assert not plain.assets[0].credit.confirmed  # #138: never recorded as confirmed without a person
    ad, _ = manga.build(replace(draft, advert=True), tmp_path, voicevox.Engine(), lambda _: None)
    assert any("広告" in c.text for t in ad.tracks for c in t.clips)
    assert "【広告・アフィリエイト】" in credits.report(ad)[0]
    referral = replace(draft, referral="https://example.com/ref")
    with pytest.raises(ValueError, match="広告"):
        manga.build(referral, tmp_path, voicevox.Engine(), lambda _: None)


def test_genre_is_optional_and_never_spoken(draft, tmp_path):
    """#140: the genre is optional metadata; the script does not announce it."""
    assert not any("ジャンルは" in line for line in manga.DEFAULT_LINES)
    project, _ = manga.build(replace(draft, genre=""), tmp_path, voicevox.Engine(), lambda _: None)
    assert project.promotion.genre == ""
    assert "『空の庭』" in credits.report(project)[0]


def test_older_promotion_keeps_its_advert_label(draft, tmp_path):
    import json

    project, path = manga.build(replace(draft, advert=True), tmp_path, voicevox.Engine(), lambda _: None)
    record = json.loads(path.read_bytes())
    # Labelled promotions are written exactly as older builds wrote them.
    assert "advert" not in record["promotion"]
    assert storage.load(path).promotion.advert is True


def test_character_from_shared_library_over_every_scene(draft, tmp_path, still):
    """#148: a registered character is added over the template's own scenes, not as new scenes."""
    from fmx import characters

    ref = characters.ImageRef("標準", str(still), storage.image_digest(still))
    hero = characters.Character(characters.identifier(), "案内役", "", (ref,), False, "自作のキャラ")
    project, path = manga.build(replace(draft, character=hero), tmp_path, voicevox.Engine(), lambda _: None)
    assert storage.load(path) == project
    overlays = [t for t in project.tracks if t.kind == "overlay"]
    assert [t.name for t in overlays] == ["キャラ: 案内役"]
    (clip,) = overlays[0].clips
    assert clip.start == 0 and clip.length == manga.TOTAL
    asset = project.assets[clip.asset]
    assert asset.image_digest == ref.digest and asset.credit.notice == "自作のキャラ"
    assert not asset.credit.confirmed
    shots = [c for t in project.tracks if t.kind == "video" for c in t.clips]
    assert len(shots) == 5 and all(c.asset != clip.asset for c in shots)
    many = replace(draft, character=hero, images=draft.images * 5, digests=draft.digests * 5)
    with pytest.raises(ValueError, match="4枚"):
        manga.build(many, tmp_path, voicevox.Engine(), lambda _: None)
