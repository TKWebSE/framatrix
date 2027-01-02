"""Issue #39: exercise the editor and real local files with a loopback talk engine."""

import io
import json
import wave
from copy import deepcopy
from itertools import pairwise
from pathlib import Path
from threading import Event

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QContextMenuEvent, QDragEnterEvent, QDropEvent, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QMessageBox, QPlainTextEdit

from fmx import credits, storage
from tests.test_ui import choose, click, settle, wait_until
from tests.test_voicevox_ui import TEST_UUID, dummy_png

pytest_plugins = ["tests.test_ui", "tests.test_voicevox_ui"]

TITLE = "星を拾う庭"
GENRE = "冒険"
LINK = "https://example.com/book/123?ref=abc&src=movie"
WORK = "https://example.com/work/123"
LINES = (
    "星の落とし物を探そう。",
    "冒険漫画、星を拾う庭。",
    "地図を頼りに、小さな庭へ。そこに落ちていたのは、夜空から消えた星でした。",
    "夜空を描く色に注目。",
    "詳しくは動画の説明欄のURLから。",
)


@pytest.fixture
def output(tmp_path, monkeypatch):
    folder = tmp_path / "動画の保存先"
    folder.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_a, **_kw: str(folder))
    return folder


@pytest.fixture
def manga(window, engine):
    click(window, "autoGenerate")
    d = window.manga_dialog
    assert d and d.isVisible()
    wait_until(lambda: d.job is None)
    assert d.catalog_ready
    try:
        d.title.setText(TITLE)
        d.genre.setText(GENRE)
        # The work name follows into the script, the optional genre never does (#140).
        assert TITLE in d.lines[1].toPlainText() and GENRE not in d.lines[1].toPlainText()
        for field, text in zip(d.lines, LINES, strict=True):
            field.setPlainText(text)
        yield d
    finally:
        engine.release.set()
        wait_until(lambda: window.manga_dialog is None or d.job is None)
        if window.manga_dialog is not None:
            click(d, "cancelManga", wait=False)


def add_image(dialog, monkeypatch, path, *, append=False):
    count = len(dialog.images)
    choose(monkeypatch, "getOpenFileNames", path)
    QTest.mouseDClick(dialog.slots[count if append else 0], Qt.MouseButton.LeftButton)
    wait_until(lambda: dialog.job is None)
    assert len(dialog.images) == (count + 1 if append else 1), dialog.status.text()
    assert Path(dialog.images[-1]) == path


def load_voice(d, engine):
    assert d.catalog_ready and d.styles.count() == 2, d.status.text()
    QTest.keyClick(d.styles, Qt.Key.Key_End)
    assert "小声" in d.styles.currentText()
    assert d.styles.itemIcon(1).pixmap(36).toImage().pixelColor(18, 18).green() == 200
    d.speed.setValue(1.1)
    assert engine.calls == [
        ("GET", "/engine_manifest", {}, b""),
        ("GET", "/speakers", {}, b""),
        ("GET", "/speaker_info", {"speaker_uuid": [TEST_UUID], "resource_format": ["url"]}, b""),
    ]


def generate(w, d):
    click(d, "generateManga", wait=False)
    wait_until(lambda: w.manga_dialog is None or d.job is None)
    assert w.manga_dialog is None, d.status.text()
    settle(w)
    assert w.path and w.path.is_file(), w.status.text()
    assert storage.load(w.path) == w.project
    assert (w.project.width, w.project.height, w.project.fps, w.project.duration) == (1080, 1920, 30, 1800)
    return (w.path.parent / "説明欄.txt").read_text(encoding="utf-8-sig")


def clips(project, kind):
    return [c for t in project.tracks if t.kind == kind and not t.muted for c in t.clips]


def test_narrated_scenes_credits_and_reopen(window, manga, engine, output, still, monkeypatch):
    d = manga
    d.work_url.setText(WORK)
    d.referral.setText(LINK)
    d.cover.setChecked(True)
    add_image(d, monkeypatch, still)
    second = still.with_name("青い画像.png")
    image = QImage(180, 320, QImage.Format.Format_RGB32)
    image.fill(QColor("blue"))
    assert image.save(str(second))
    originals = {p: p.read_bytes() for p in (still, second)}
    add_image(d, monkeypatch, second, append=True)
    # A referral link is a rewarded introduction, so the advert label is forced on (#136).
    assert d.advert.isChecked() and not d.advert.isEnabled()
    assert d.generate.isEnabled()  # Automatic catalog is already ready without a click.
    load_voice(d, engine)
    description = generate(window, d)
    p = window.project
    assert output in window.path.parents
    queries = [params for _, path, params, _ in engine.calls if path == "/audio_query"]
    synthesis = [
        (params, json.loads(body)) for _, path, params, body in engine.calls if path == "/synthesis"
    ]
    assert [params["text"][0] for params in queries] == list(LINES)
    assert len(synthesis) == len(queries) == 5
    for params, (voice, body) in zip(queries, synthesis, strict=True):
        assert params["speaker"] == voice["speaker"] == ["42"]
        assert body["speedScale"] == 1.1

    audio = clips(p, "narration")
    lane, captions = next(
        (i, t.clips) for i, t in enumerate(p.tracks) if t.kind == "subtitle" and t.name == "字幕"
    )
    assert len(captions) > len(LINES)
    headers = [c for c in clips(p, "subtitle") if c not in captions]
    assert any("広告" in c.text and c.length == 1800 for c in headers)
    assert any(c.text == TITLE for c in headers)
    assert any("説明欄" in c.text and "URLから" in c.text and c.end == 1800 for c in headers)
    assert "URL" in captions[-1].text
    shots = clips(p, "video")
    assert len(audio) == len(shots) == 5
    assert len({c.asset for c in shots}) == 2
    assert all(c.cover and len(c.keys) >= 2 for c in shots)
    # Adding images no longer asks for a checkbox, so they stay unconfirmed until export (#138).
    assert not any(p.assets[c.asset].credit.confirmed for c in shots)
    assert shots[0].start == 0 and shots[-1].end == 1800
    assert all(a.end == b.start for a, b in pairwise(shots))
    for text, voice, shot in zip(LINES, audio, shots, strict=True):
        assert shot.start == voice.start < voice.end <= shot.end
        assert voice.length == 30 and voice.speed == 1 and not voice.muted
        asset = p.assets[voice.asset]
        assert asset.audio and Path(asset.path).read_bytes() == engine.wav
        parts = [c for c in captions if shot.start <= c.start < shot.end]
        assert parts[0].start == voice.start and parts[-1].end == voice.end
        assert all(a.end == b.start for a, b in pairwise(parts))
        assert "".join(c.text for c in parts).replace("\n", "") == text

    for text in (description, credits.report(p)[0]):
        assert all(term in text for term in ("広告", "アフィリエイト", TITLE, GENRE, LINK, WORK))
        assert text.count("VOICEVOX:テスト話者") == 1
        assert str(output) not in text and still.name not in text
    assert {path: path.read_bytes() for path in originals} == originals

    # Select a generated caption on the actual timeline and edit it in the inspector.
    before = deepcopy(p)
    caption = captions[0]
    assert window.current is caption and window.frame == 0
    timeline = window.timeline
    QTest.mouseClick(
        timeline.viewport(), Qt.MouseButton.LeftButton, pos=timeline.rect(lane, caption).center()
    )
    assert window.current == caption
    window.findChild(QPlainTextEdit, "text").setPlainText("星を探しに。")
    click(window, "applyClip")
    assert window.current.text == "星を探しに。"
    edited = deepcopy(window.project)
    click(window, "undo")
    assert window.project == before
    click(window, "redo")
    assert window.project == edited
    project_path = window.path
    click(window, "save")
    click(window, "undo")
    assert window.project != edited
    choose(monkeypatch, "getOpenFileName", project_path)
    click(window, "openProject")
    assert window.project == edited
    assert credits.report(window.project) == credits.report(before)
    assert len(engine.calls) == 18
    assert sum(path == "/engine_manifest" for _, path, _, _ in engine.calls) == 6


def test_silent_needs_images_but_no_checkbox(window, manga, engine, output, still, monkeypatch):
    d = manga
    d.silent.setChecked(True)
    assert not d.generate.isEnabled()
    assert not hasattr(d, "confirmed") and not hasattr(d, "edit_scene")
    add_image(d, monkeypatch, still)
    assert d.generate.isEnabled() and not d.advert.isChecked() and d.advert.isEnabled()
    assert not list(output.iterdir())
    d.cover.setChecked(True)
    assert d.generate.isEnabled()
    d.cover.setChecked(False)
    d.genre.clear()  # The genre is optional (#140).
    assert d.generate.isEnabled()
    for value in ("http://example.com/abc", "https://127.0.0.1/private"):
        d.referral.setText(value)
        assert not d.generate.isEnabled() and d.advert.isChecked() and not d.advert.isEnabled()
    d.referral.clear()
    # Removing the link returns to the user's own choice (#136).
    assert not d.advert.isChecked() and d.advert.isEnabled()
    for script in (" ", "猫" * 101):
        d.lines[0].setPlainText(script)
        assert not d.generate.isEnabled()
    d.lines[0].setPlainText("猫\n" * 20)
    description = generate(window, d)
    shots = clips(window.project, "video")
    # The generated project always opens at the start (#135).
    assert len(shots) == 5 and window.frame == 0
    assert window.current.start == window.frame
    assert window.project.tracks[window.lane].name == "字幕"
    assert window.inspector.controls["text"].toPlainText() == window.current.text
    assert window.inspector.controls["text"].isVisible()
    assert window.project == window.saved and not window.history.past
    assert not clips(window.project, "narration")
    captions = clips(window.project, "subtitle")
    assert all(len(c.text.splitlines()) <= 2 for c in captions)
    assert sum(c.text.count("猫") for c in captions) == 20
    assert all(not c.cover for c in clips(window.project, "video"))
    assert not list(output.rglob("*.wav")) and all(call[0] == "GET" for call in engine.calls)
    assert "VOICEVOX" not in description and TITLE in description
    # Not an advert: no on-screen label and no advertising header or placeholder (#136).
    assert "広告" not in description and "紹介URL未入力" not in description
    assert not any("広告" in c.text for c in captions)

    # #138: the one confirmation happens just before export, for every unconfirmed image at once.
    prompts = []
    images = [a for a in window.project.assets if a.image_digest]
    assert images and not any(a.credit.confirmed for a in images)
    monkeypatch.setattr(window, "ask", lambda text: prompts.append(text) or False)
    monkeypatch.setattr(window, "destination", lambda *_: pytest.fail("asked for a destination"))
    window.export()
    assert len(prompts) == 1 and "未確認" in prompts[0] and still.name in prompts[0]
    assert not any(a.credit.confirmed for a in window.project.assets if a.image_digest)
    monkeypatch.setattr(window, "ask", lambda text: prompts.append(text) or True)
    monkeypatch.setattr(window, "destination", lambda *_: None)
    window.export()
    assert all(a.credit.confirmed for a in window.project.assets if a.image_digest)
    click(window, "undo")
    assert not any(a.credit.confirmed for a in window.project.assets if a.image_digest)


@pytest.mark.parametrize("during_synthesis", [False, True])
def test_image_changed_after_preview_requires_reselection(
    window, manga, engine, output, still, monkeypatch, during_synthesis
):
    d = manga
    add_image(d, monkeypatch, still)
    load_voice(d, engine)
    replacement = QImage(str(still))
    replacement.fill(QColor("blue"))
    if during_synthesis:
        engine.release.clear()
        try:
            click(d, "generateManga", wait=False)
            wait_until(engine.entered.is_set, timeout=10)
            assert replacement.save(str(still))
        finally:
            engine.release.set()
    else:
        assert replacement.save(str(still))
        click(d, "generateManga", wait=False)
    wait_until(lambda: window.manga_dialog is None or d.job is None)
    assert window.manga_dialog is d and window.path is None
    assert not d.generate.isEnabled() and not d.images
    assert not list(output.iterdir())
    if not during_synthesis:
        assert engine.calls == [
            ("GET", "/engine_manifest", {}, b""),
            ("GET", "/speakers", {}, b""),
            ("GET", "/speaker_info", {"speaker_uuid": [TEST_UUID], "resource_format": ["url"]}, b""),
        ]


def test_refuse_to_discard_current_edit(window, engine, output, still, monkeypatch):
    click(window, "addText")
    before = deepcopy(window.project)
    click(window, "autoGenerate")
    d = window.manga_dialog
    wait_until(lambda: d.job is None)
    add_image(d, monkeypatch, still)
    d.silent.setChecked(True)
    with monkeypatch.context() as patch:
        patch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.No)
        click(d, "generateManga", wait=False)
        wait_until(lambda: window.manga_dialog is None or d.job is None)
    assert window.manga_dialog is None
    assert window.project == before and window.path is None and all(c[0] == "GET" for c in engine.calls)
    (generated,) = output.rglob("*.fmx")
    assert storage.load(generated).duration == 1800


@pytest.mark.parametrize("case", ["cancel", "invalid", "too_long"])
def test_interrupted_engine_does_not_publish(window, manga, engine, output, still, monkeypatch, case):
    d = manga
    original = still.read_bytes()
    before = deepcopy(window.project)
    add_image(d, monkeypatch, still)
    load_voice(d, engine)
    if case == "cancel":
        engine.release.clear()
    elif case == "invalid":
        engine.wav = b"not a WAV"
    else:
        # Five 13-second readings must fail rather than forcing up the playback speed.
        data = io.BytesIO()
        with wave.open(data, "wb") as wav:
            wav.setparams((1, 2, 24000, 0, "NONE", ""))
            wav.writeframes(bytes(13 * 24000 * 2))
        engine.wav = data.getvalue()
    try:
        click(d, "generateManga", wait=False)
        wait_until(engine.entered.is_set, timeout=10)
        if case == "cancel":
            assert not d.generate.isEnabled()
            click(d, "cancelManga", wait=False)
    finally:
        engine.release.set()
    wait_until(lambda: window.manga_dialog is None or d.job is None)
    assert window.project == before and window.path is None
    assert still.read_bytes() == original
    assert not list(output.iterdir())
    assert engine.calls[-1][1] == "/synthesis"
    if case != "cancel":
        assert d.generate.isEnabled()
        assert ("60秒" if case == "too_long" else "不正") in d.status.text()


def test_another_editor_saves_during_discard_question(window, dialogs, output, still, monkeypatch, engine):
    click(window, "addText")
    before = deepcopy(window.project)
    click(window, "autoGenerate")
    d = window.manga_dialog
    wait_until(lambda: d.job is None)
    add_image(d, monkeypatch, still)
    d.silent.setChecked(True)

    def confirm(*_):
        (path,) = output.rglob("*.fmx")
        edited = storage.load(path)
        clips(edited, "subtitle")[0].text = "別の編集"
        storage.save(edited, path, overwrite=True)
        return QMessageBox.StandardButton.Yes

    with monkeypatch.context() as patch:
        patch.setattr(QMessageBox, "question", confirm)
        click(d, "generateManga", wait=False)
        wait_until(lambda: window.manga_dialog is None or d.job is None)
    assert window.manga_dialog is None
    assert window.project == before and window.path is None and window.project != window.saved
    assert dialogs and "変更" in dialogs[-1]
    (generated,) = output.rglob("*.fmx")
    assert clips(storage.load(generated), "subtitle")[0].text == "別の編集"


def test_storyboard_follows_reviewed_image_order_and_silent_timing(
    window, manga, output, still, monkeypatch
):
    d = manga
    d.silent.setChecked(True)
    add_image(d, monkeypatch, still)
    second = still.with_name("青.png")
    image = QImage(90, 160, QImage.Format.Format_RGB32)
    image.fill(QColor("blue"))
    assert image.save(str(second))
    add_image(d, monkeypatch, second, append=True)
    original = d.draft()
    click(d, "mangaSwap1", wait=False)
    assert d.draft().lines == original.lines
    assert d.images == original.images[::-1] and d.digests == original.digests[::-1]
    for i, shot in enumerate(d.shots):
        pix = shot.pixmap().toImage()
        assert pix.pixelColor(0, 0) == QColor("blue" if i % 2 == 0 else "red")
    d.lines[0].clear()
    assert not d.generate.isEnabled() and d.durations[0].text() == "— 秒"
    d.lines[0].setPlainText("旅のはじまり。" * 8)
    times = [label.text() for label in d.durations]
    generate(window, d)
    project = window.project
    shots = clips(project, "video")
    assert times == [f"{clip.length / project.fps:.1f} 秒" for clip in shots]
    assert [Path(project.assets[c.asset].path) for c in shots] == [second, still, second, still, second]


def test_manga_wrong_server_before_load_and_after_selection(manga, engine, output, still, monkeypatch):
    d = manga
    add_image(d, monkeypatch, still)
    original = engine.manifest
    previous = d.styles.currentData()
    engine.calls.clear()
    engine.manifest = {}
    click(d, "loadSpeakers", wait=False)
    wait_until(lambda: d.job is None)
    assert not d.catalog_ready and not d.generate.isEnabled()
    assert d.styles.currentData() == previous and engine.calls == [("GET", "/engine_manifest", {}, b"")]
    assert "再取得" in d.voice_status.text()
    engine.manifest = original
    engine.calls.clear()
    click(d, "loadSpeakers", wait=False)
    wait_until(lambda: d.job is None)
    load_voice(d, engine)
    engine.manifest = {}
    click(d, "generateManga", wait=False)
    wait_until(lambda: d.job is None)
    assert engine.calls[-1][1] == "/engine_manifest"
    assert not any(call[0] == "POST" for call in engine.calls)
    assert not list(output.iterdir())


def test_manga_landscape_direction_and_crop_preview(window, manga, output, still, monkeypatch):
    d = manga
    assert d.direction.currentData() == "portrait"
    d.cover.setChecked(True)
    add_image(d, monkeypatch, still)
    assert d.slots[0].pixmap().height() > d.slots[0].pixmap().width()
    d.direction.setCurrentIndex(1)
    assert d.direction.currentData() == "landscape"
    assert d.slots[0].pixmap().width() > d.slots[0].pixmap().height()
    d.cover.setChecked(False)
    d.silent.setChecked(True)
    assert d.grab().save(str(output / "manga-direction-ui.png"))
    click(d, "generateManga", wait=False)
    wait_until(lambda: window.manga_dialog is None or d.job is None)
    assert window.manga_dialog is None, d.status.text()
    settle(window)
    assert (window.project.width, window.project.height, window.project.duration) == (1920, 1080, 1800)
    assert storage.load(window.path) == window.project


def test_slot_replace_cancel_failure_and_keyboard(manga, still, monkeypatch):
    d = manga
    add_image(d, monkeypatch, still)
    blue = still.with_name("blue.png")
    green = still.with_name("green.png")
    for path, color in ((blue, "blue"), (green, "green")):
        image = QImage(90, 160, QImage.Format.Format_RGB32)
        image.fill(QColor(color))
        assert image.save(str(path))
    add_image(d, monkeypatch, blue, append=True)
    before = d.draft()
    originals = {p: p.read_bytes() for p in (still, blue, green)}

    # Cancel an occupied slot via keyboard, then fail the asynchronous replacement.
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **kw: ("", ""))
    QTest.keyClick(d.slots[0], Qt.Key.Key_Return)
    assert d.draft() == before
    broken = still.with_name("broken.png")
    broken.write_bytes(b"not an image")
    choose(monkeypatch, "getOpenFileName", broken)
    QTest.keyClick(d.slots[0], Qt.Key.Key_Space)
    wait_until(lambda: d.job is None)
    assert d.draft() == before
    assert "画像" in d.status.text()

    # Same-content duplicate is rejected without clearing the prior confirmation.
    duplicate = still.with_name("duplicate.png")
    duplicate.write_bytes(still.read_bytes())
    choose(monkeypatch, "getOpenFileNames", duplicate)
    QTest.mouseDClick(d.slots[2], Qt.MouseButton.LeftButton)
    wait_until(lambda: d.job is None)
    assert d.draft() == before and "重複" in d.status.text()

    # Replace only slot 2; scene mapping and confirmation update on success.
    choose(monkeypatch, "getOpenFileName", green)
    QTest.mouseDClick(d.slots[1], Qt.MouseButton.LeftButton)
    wait_until(lambda: d.job is None)
    assert d.images == (str(still), str(green))
    assert d.digests[0] == before.digests[0] and d.digests[1] != before.digests[1]
    assert d.shots[1].pixmap().toImage().pixelColor(0, 0) == QColor("green")
    assert originals == {p: p.read_bytes() for p in originals}


def external_drop(widget, urls, actions=Qt.DropAction.CopyAction | Qt.DropAction.MoveAction):
    mime = QMimeData()
    mime.setUrls(urls)
    enter = QDragEnterEvent(
        QPoint(10, 10), actions, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    )
    QApplication.sendEvent(widget, enter)
    drop = QDropEvent(
        QPointF(10, 10), actions, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    )
    if enter.isAccepted():
        QApplication.sendEvent(widget, drop)
    return enter, drop


def test_external_drop_copy_and_internal_reorder(manga, still):
    d = manga
    blue = still.with_name("blue.png")
    image = QImage(90, 160, QImage.Format.Format_RGB32)
    image.fill(QColor("blue"))
    assert image.save(str(blue))
    original = still.read_bytes(), blue.read_bytes()
    enter, drop = external_drop(d.slots[0], [QUrl.fromLocalFile(str(still)), QUrl.fromLocalFile(str(blue))])
    assert enter.isAccepted() and drop.isAccepted() and drop.dropAction() == Qt.DropAction.CopyAction
    wait_until(lambda: d.job is None)
    assert d.images == (str(still), str(blue))
    before = d.draft()

    # The internal drag uses an owned slot object, never a foreign MIME index.
    class Drag:
        def __init__(self, source):
            self.origin = source
            self.mime = QMimeData()
            self.mime.setData("application/x-framatrix-manga-slot", b"slot")
            self.accepted = False

        def source(self):
            return self.origin

        def mimeData(self):
            return self.mime

        def setDropAction(self, action):
            self.action = action

        def ignore(self):
            self.accepted = False

        def accept(self):
            self.accepted = True

    forged = Drag(None)
    d.image_drop(forged, 1, dropped=True)
    assert not forged.accepted and d.draft() == before
    actual = Drag(d.slots[0])
    d.image_drop(actual, 1, dropped=True)
    assert actual.accepted and actual.action == Qt.DropAction.MoveAction
    assert d.images == before.images[::-1] and d.digests == before.digests[::-1]
    assert d.draft().lines == before.lines
    assert d.shots[0].pixmap().toImage().pixelColor(0, 0) == QColor("blue")

    reordered = d.draft()
    for urls, actions in (
        ([QUrl("https://example.invalid/image.png")], Qt.DropAction.CopyAction),
        ([QUrl.fromLocalFile(str(still))] * 4, Qt.DropAction.CopyAction),
        ([QUrl.fromLocalFile(str(still))], Qt.DropAction.MoveAction),
    ):
        enter, _ = external_drop(d.slots[2], urls, actions)
        assert not enter.isAccepted() and d.draft() == reordered
    enter, drop = external_drop(d.slots[2], [QUrl.fromLocalFile(str(still))])
    assert enter.isAccepted() and drop.isAccepted()
    wait_until(lambda: d.job is None)
    assert d.draft() == reordered and "重複" in d.status.text()
    assert (still.read_bytes(), blue.read_bytes()) == original


def test_generation_default_videos_cancel_no_mutation(manga, still, monkeypatch, tmp_path):
    from fmx import export_path

    d = manga
    d.silent.setChecked(True)
    add_image(d, monkeypatch, still)
    videos = tmp_path / "Videos"
    videos.mkdir()
    monkeypatch.setattr(export_path, "initial_folder", lambda: videos)
    calls = []
    monkeypatch.setattr(
        QFileDialog,
        "getExistingDirectory",
        lambda _owner, _title, initial, **kw: calls.append(initial) or "",
    )
    before = d.draft()
    click(d, "generateManga", wait=False)
    assert calls == [str(videos)] and d.draft() == before and d.job is None
    assert not list(videos.iterdir())


def test_preview_cancel_keeps_reviewed_image_and_permission(manga, still, monkeypatch):
    from fmx import manga_dialog

    d = manga
    add_image(d, monkeypatch, still)
    before = d.draft()
    entered, release = Event(), Event()
    selected = still.with_name("selected.png")
    image = QImage(64, 80, QImage.Format.Format_RGB32)
    image.fill(QColor("blue"))
    assert image.save(str(selected))
    real = manga_dialog.previews

    def held(paths, engine, report):
        result = real(paths, engine, report)
        entered.set()
        assert release.wait(5)
        # Even a worker that finished decoding before cancellation must not commit.
        return result

    monkeypatch.setattr(manga_dialog, "previews", held)
    choose(monkeypatch, "getOpenFileName", selected)
    try:
        QTest.mouseDClick(d.slots[0], Qt.MouseButton.LeftButton)
        wait_until(entered.is_set)
        assert not d.form.isEnabled() and not d.generate.isEnabled()
        click(d, "cancelManga", wait=False)
    finally:
        release.set()
    wait_until(lambda: d.job is None)
    assert d.draft() == before and "中止" in d.status.text()
    assert selected.is_file()


def test_remove_reviewed_slot_preserves_files_and_script(manga, still, monkeypatch):
    d = manga
    add_image(d, monkeypatch, still)
    second = still.with_name("blue.png")
    image = QImage(90, 160, QImage.Format.Format_RGB32)
    image.fill(QColor("blue"))
    assert image.save(str(second))
    add_image(d, monkeypatch, second, append=True)
    originals = {p: p.read_bytes() for p in (still, second)}
    before = d.draft()

    # Remove by keyboard; retain remaining reviewed tuple and all script text.
    QTest.keyClick(d.slots[0], Qt.Key.Key_Delete)
    assert d.images == (str(second),) and d.digests == (before.digests[1],)
    assert d.draft().lines == before.lines
    assert all(shot.pixmap().toImage().pixelColor(0, 0) == QColor("blue") for shot in d.shots)
    assert d.slots[1].text() == "＋"
    assert originals == {p: p.read_bytes() for p in originals}

    # Last removal clears preview/state without closing the template.
    QTest.keyClick(d.slots[0], Qt.Key.Key_Delete)
    assert not d.images and not d.digests
    assert d.draft().lines == before.lines and not d.generate.isEnabled()
    assert all(shot.text() == "＋" for shot in d.shots)
    assert originals == {p: p.read_bytes() for p in originals}


def test_remove_context_cancel_then_confirm(manga, still, monkeypatch):
    d = manga
    add_image(d, monkeypatch, still)
    before = d.draft()

    def menu(action):
        def select():
            popup = QApplication.activePopupWidget()
            assert (
                isinstance(popup, QMenu) and popup.actions()[0].text() == "一覧から外す（元ファイルは残す）"
            )
            if action == "cancel":
                QTest.keyClick(popup, Qt.Key.Key_Escape)
            else:
                popup.setActiveAction(popup.actions()[0])
                QTest.keyClick(popup, Qt.Key.Key_Return)

        QTimer.singleShot(0, select)
        slot = d.slots[0]
        pos = slot.rect().center()
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pos, slot.mapToGlobal(pos))
        QApplication.sendEvent(slot, event)

    menu("cancel")
    assert d.draft() == before
    menu("remove")
    assert not d.images and still.is_file()
    assert d.draft().lines == before.lines


def test_automatic_full_catalog_and_previous_selection(window, engine):
    from uuid import UUID

    for group in range(3):
        uuid = str(UUID(int=100 + group))
        keys = (100 + group * 2, 101 + group * 2)
        engine.speakers.append(
            {
                "name": f"話者{group}",
                "speaker_uuid": uuid,
                "styles": [{"name": "標準", "id": keys[0]}, {"name": "小声", "id": keys[1]}],
            }
        )
        engine.extra_art[uuid] = {
            "portrait": dummy_png((25, 50, 75)),
            "style_infos": [{"id": key, "icon": dummy_png((key, 30, 50))} for key in keys],
        }
    click(window, "autoGenerate")
    d = window.manga_dialog
    wait_until(lambda: d.job is None)
    assert d.catalog_ready and d.styles.count() == 8
    assert sum(c[1] == "/speaker_info" for c in engine.calls) == 4
    assert all(c[0] == "GET" for c in engine.calls)
    for i in range(2, 8):
        assert d.styles.itemIcon(i).pixmap(36).toImage().pixelColor(18, 18).red() == 98 + i
    d.styles.setCurrentIndex(7)
    chosen = d.styles.currentData()
    d.reject()
    engine.calls.clear()
    click(window, "autoGenerate")
    d = window.manga_dialog
    wait_until(lambda: d.job is None)
    assert d.styles.currentData() == chosen and sum(c[1] == "/speaker_info" for c in engine.calls) == 4
    d.reject()


def test_auto_catalog_late_result_after_close_is_not_applied(window, engine, monkeypatch):
    from fmx import voice_art

    entered, release = Event(), Event()
    real = voice_art.catalog

    def delayed(*args, **kwargs):
        result = real(*args, **kwargs)
        entered.set()
        assert release.wait(5)
        return result

    monkeypatch.setattr(voice_art, "catalog", delayed)
    click(window, "autoGenerate", wait=False)
    d = window.manga_dialog
    try:
        wait_until(entered.is_set)
        assert d.lines[0].isEnabled() and not d.generate.isEnabled()
        d.fetch()  # Repeated retry while busy is ignored.
        d.reject()
    finally:
        release.set()
    wait_until(lambda: window.manga_dialog is None)
    assert all(c[0] == "GET" for c in engine.calls)
    assert sum(c[1] == "/speakers" for c in engine.calls) == 1


def test_catalog_missing_optional_image_keeps_valid_style(window, engine):
    from uuid import UUID

    uuid = str(UUID(int=999))
    engine.speakers.append(
        {
            "name": "画像なし話者",
            "speaker_uuid": uuid,
            "styles": [{"name": "標準", "id": 99}],
        }
    )
    engine.extra_art[uuid] = None
    click(window, "autoGenerate")
    d = window.manga_dialog
    wait_until(lambda: d.job is None)
    assert d.catalog_ready and d.styles.count() == 3
    d.styles.setCurrentIndex(2)
    wait_until(lambda: d.job is None)
    assert d.styles.currentData() == ("画像なし話者", 99)
    assert not d.styles.itemIcon(2).isNull() and "再取得" in d.voice_status.text()
    assert not any(c[0] == "POST" for c in engine.calls)
    d.reject()


def test_character_from_shared_settings(window, manga, output, still, monkeypatch):
    """#148: characters are set up once in the shared screen and picked in the existing template."""
    from fmx import characters
    from fmx.character_dialog import CharacterDialog

    d = manga
    ref = characters.ImageRef("標準", str(still), storage.image_digest(still))
    hero = characters.Character(characters.identifier(), "案内役", "", (ref,), False, "自作")
    window.story_profiles = (hero,)
    settings = CharacterDialog(d, window)
    assert settings.profile_list.count() == 1
    settings.reject()
    settings.deleteLater()
    d.fill_characters()
    assert [d.character.itemText(i) for i in range(d.character.count())] == ["なし", "案内役"]
    d.character.setCurrentIndex(1)
    d.silent.setChecked(True)
    add_image(d, monkeypatch, still)
    assert d.draft().character == hero and d.generate.isEnabled()
    generate(window, d)
    overlays = [t for t in window.project.tracks if t.kind == "overlay"]
    assert [t.name for t in overlays] == ["キャラ: 案内役"] and overlays[0].clips[0].length == 1800
    assert len(clips(window.project, "video")) == 5


def test_preset_register_and_open(window, manga, still, monkeypatch, tmp_path):
    """#144: save the current settings under a name, then restore them as new defaults."""
    from PySide6.QtWidgets import QInputDialog

    from fmx import presets
    from fmx.preset_dialog import PresetDialog

    d = manga
    path = tmp_path / "presets.json"
    names = iter(["縦・無音", "縦・無音 2"])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (next(names), True))
    d.silent.setChecked(True)
    d.cover.setChecked(True)
    d.direction.setCurrentIndex(1)
    dialog = PresetDialog(d, "manga", d.capture_preset, d.apply_preset, lambda _: True, path)
    dialog.include.setChecked(False)
    dialog.add()
    (saved,) = presets.load(path)
    assert (saved.name, saved.direction, saved.silent, saved.cover) == ("縦・無音", "landscape", True, True)
    assert saved.content is None  # The script is only kept when asked for.
    dialog.duplicate()
    assert [p.name for p in presets.load(path)] == ["縦・無音", "縦・無音 2"]
    dialog.reject()
    dialog.deleteLater()

    d.silent.setChecked(False)
    d.cover.setChecked(False)
    d.direction.setCurrentIndex(0)
    before = d.draft().lines
    note = d.apply_preset(saved)
    assert "縦・無音" in note
    assert d.silent.isChecked() and d.cover.isChecked() and d.direction.currentData() == "landscape"
    assert d.draft().lines == before
