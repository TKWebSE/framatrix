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
        True,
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
    template, path = manga.build(draft, tmp_path, voicevox.Engine(), lambda _: None)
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
