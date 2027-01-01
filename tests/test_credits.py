"""Attribution for visible and audible material. No automatic clipboard or file writes."""

import json
from dataclasses import asdict, replace

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from fmx import credits, storage
from fmx.model import Asset, Clip, Credit, Key, Project, Promotion, Track
from tests.test_ui import choose, click, import_image

pytest_plugins = ["tests.test_ui"]

DETAILS = Credit(
    author="作者",
    source="https://example.invalid/info",
    terms="https://example.invalid/license",
    conditions="非公開メモ",
    notice="立ち絵\nテスト用",
    parent_id="nc123",
    confirmed=True,
)


def test_used_only_with_font_sound_and_duplicates(tmp_path):
    p = Project(font_credit=Credit(notice="書体"), tracks=[])
    p.assets = [
        Asset(str(tmp_path / f"{i}.wav"), "audio", 2, audio=True, credit=Credit(notice=notice))
        for i, notice in enumerate(["BGM", "BGM", "未配置", "無音", "効果音", "無効"])
    ]
    p.assets.append(Asset(str(tmp_path / "secret.png"), "image", 0, 90, 90, credit=DETAILS))
    p.tracks = [
        Track("narration", "声", [Clip(asset=3, volume=0), Clip(asset=3, muted=True)]),
        Track("bgm", "BGM", [Clip(asset=i, length=30) for i in [0, 0, 1, 4]]),
        Track("bgm", "非表示", [Clip(asset=5)], muted=True),
        Track("subtitle", "字幕", [Clip(text="一"), Clip(text="二")]),
        Track("overlay", "絵", [Clip(asset=6, opacity=0), Clip(asset=6, muted=True)]),
    ]
    text, warnings = credits.report(p)
    assert (
        text
        == "BGM\n\n効果音\n\n書体\n\n立ち絵\nテスト用\n作者\nhttps://example.invalid/info\n親作品 ID  nc123"
    )
    assert len(warnings) == 4
    p.tracks[-1].clips[1].keys = [Key(0, 0, 0, 1, 0)]
    p.tracks[-2].muted = True
    assert credits.report(p)[0] == "BGM\n\n効果音"


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://www.amazon.co.jp/dp/B000000000?tag=test-22", True),
        ("https://amazon.co.jp/dp/B000000000", True),
        ("https://AMZN.to/abc", True),
        ("https://amzn.asia/d/abc", True),
        ("https://www.amazon.co.jp.example.com/dp/B000000000", False),
        ("https://notamazon.co.jp/", False),
        ("https://example.com/?next=https://amzn.to/abc", False),
        ("", False),
    ],
)
def test_amazon_link_adds_the_associate_wording(url, expected):
    text, warnings = credits.report(Project(promotion=Promotion("作品", "物語", "", url)))
    assert text.count("Amazonのアソシエイトとして、") == expected
    assert text.count("公開者名未入力・公開前に差し替え") == expected
    assert text.count("は適格販売により収入を得ています。") == expected
    assert sum("Amazon" in warning for warning in warnings) == expected


def test_credit_file_roundtrip_and_legacy(tmp_path):
    p = Project(assets=[Asset(str(tmp_path / "sound.wav"), "audio", 1, audio=True)])
    path = tmp_path / "既存.fmx"
    storage.save(p, path)
    raw = json.loads(path.read_bytes())
    assert "font_credit" not in raw and "credit" not in raw["assets"][0]
    assert storage.load(path) == p
    p.font_credit = DETAILS
    p.assets[0].credit = replace(DETAILS, notice="効果音")
    storage.save(p, path, overwrite=True)
    assert storage.load(path) == p


@pytest.mark.parametrize(
    "change",
    [
        {"confirmed": 1},
        {"terms": "javascript:alert(1)"},
        {"source": "file:///a"},
        {"source": "https://me@example.invalid"},
        {"terms": "http://host:65536"},
        {"conditions": "a" * 2001},
        {"parent_id": "a\nb"},
        {"notice": "x\u202e"},
        {"extra": 1},
    ],
)
def test_malformed_credit_fails_closed(tmp_path, change):
    doc = asdict(Project())
    doc["font_credit"].update(change)
    path = tmp_path / "bad.fmx"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError):
        storage.load(path)


def test_editor_explicit_copy_and_relink(window, still, monkeypatch, tmp_path):
    w = window
    w.replace(Project(width=160, height=90))
    import_image(w, monkeypatch, still)
    assert not w.show_notes.isVisible()
    copied = []
    monkeypatch.setattr(QApplication.clipboard(), "setText", copied.append)

    def fill():
        dialog = QApplication.activeModalWidget()
        dialog.media.fields["notice"].setPlainText("オリジナル画像")
        dialog.media.fields["conditions"].setPlainText("非公開メモ")
        dialog.media.confirmed.setChecked(True)
        dialog.apply()

    QTimer.singleShot(0, fill)
    click(w, "editCredits")
    credit = w.project.assets[0].credit
    assert credit.confirmed and credit.notice == "オリジナル画像"
    click(w, "undo")
    assert w.project.assets[0].credit == Credit()
    click(w, "redo")
    assert w.project.assets[0].credit == credit
    target = tmp_path / "movie.mp4"
    choose(monkeypatch, "getSaveFileName", target)
    click(w, "exportVideo")
    assert target.is_file() and w.show_notes.isVisible() and not copied
    assert not (tmp_path / "credits.txt").exists()

    def copy():
        dialog = QApplication.activeModalWidget()
        click(dialog, "copyCredits", wait=False)
        dialog.reject()

    QTimer.singleShot(0, copy)
    click(w, "exportCredits")
    assert copied == ["オリジナル画像"]
    choose(monkeypatch, "getOpenFileName", still)
    click(w, "relink")
    assert w.project.assets[0].credit == replace(credit, confirmed=False)
    assert not w.show_notes.isVisible()
    failed = tmp_path / "missing" / "failed.mp4"
    choose(monkeypatch, "getSaveFileName", failed)
    click(w, "exportVideo")
    assert not failed.exists() and not w.show_notes.isVisible() and copied == ["オリジナル画像"]


def test_replaced_audio_cannot_bypass_attribution(tmp_path, noise):
    from fmx import media, render

    asset = media.probe(noise[0])
    asset.audio = False
    asset.credit = DETAILS
    p = Project(width=160, height=90, assets=[asset])
    p.tracks[3].clips.append(Clip(asset=0, length=30))
    path = tmp_path / "out.mp4"
    with pytest.raises(ValueError, match="再リンク"):
        render.render(p, path)
    assert not path.exists()


def test_overview_all_assets_without_selection(window, tmp_path, monkeypatch):
    a = [
        Asset(
            str(tmp_path / f"local{i}.wav"),
            "audio",
            1,
            audio=True,
            credit=replace(DETAILS, notice=f"VOICEVOX:話者{i}", confirmed=(i == 0)),
        )
        for i in range(4)
    ]
    p = Project(assets=a)
    p.tracks[3].clips = [
        Clip(asset=i, start=30 * k, length=30, muted=i == 2) for k, i in enumerate((0, 0, 1, 2))
    ]
    window.replace(p)
    window.assets.setCurrentRow(-1)
    copied = []
    monkeypatch.setattr(QApplication.clipboard(), "setText", copied.append)

    def inspect():
        d = QApplication.activeModalWidget()
        try:
            assert d.tabs.currentIndex() == 0
            assert d.summary.inventory.toPlainText().count(".wav") == 2
            assert "未確認" in d.summary.issues.toPlainText()
            assert not copied
            click(d, "copyCredits", wait=False)
            d.tabs.setCurrentIndex(1)
            assert d.media.confirmed.isChecked()
            d.media.fields["notice"].setPlainText("VOICEVOX:更新")
            assert not d.media.confirmed.isChecked()
            d.selector.setCurrentIndex(1)
            d.media.fields["author"].setText("別の作者")
            d.tabs.setCurrentIndex(0)
            assert "未反映" in d.status.text()
            click(d, "copyCredits", wait=False)
            d.apply()
        finally:
            if d.isVisible():
                d.reject()

    QTimer.singleShot(0, inspect)
    click(window, "editCredits")
    assert len(copied) == 2
    assert copied[0].count("VOICEVOX:話者0") == 1 and "VOICEVOX:話者1" in copied[0]
    assert "VOICEVOX:更新" in copied[1] and "別の作者" in copied[1]
    for text in copied:
        assert "nc123" in text and DETAILS.source in text
        for hidden in (DETAILS.terms, DETAILS.conditions, "local", "未確認", "話者2", "話者3"):
            assert hidden not in text
    assert credits.report(window.project)[0] == copied[1]
    click(window, "undo")
    assert credits.report(window.project)[0] == copied[0]
