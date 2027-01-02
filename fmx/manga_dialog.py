"""Manual, local manga template. Only the selected narration goes to VOICEVOX."""

from PySide6.QtCore import QMimeData, QSignalBlocker, QSize, Qt
from PySide6.QtGui import QDrag, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import auto_layout, export_path, storage, voice_art, voice_start, voicevox
from .controls import button, combo, label, row, spin
from .manga import DEFAULT_LINES, FPS, Draft, ImageChanged, build, image_digest, scene_lengths
from .model import check_public_url, require
from .voice_dialog import initial_style

FORMATS = {".png": b"png", ".jpg": b"jpeg", ".jpeg": b"jpeg", ".webp": b"webp", ".bmp": b"bmp"}
SCENES = ("冒頭", "作品紹介", "あらすじ", "見どころ", "締め")
FETCH = "話者を取得"
ART = "選択した話者画像を取得"
PREVIEW = "画像を確認"
GENERATE = "プロジェクトを生成"
IMAGE_FILTER = "画像 (*.png *.jpg *.jpeg *.webp *.bmp)"
SLOT_MIME = "application/x-framatrix-manga-slot"


def previews(paths, engine, report):
    """Decode only known raster formats on the worker. Create QPixmaps on the GUI thread."""
    require(1 <= len(paths) <= 5, "画像は合計1〜5枚で選択してください。")
    result = []
    for i, path in enumerate(paths, 1):
        engine.checkpoint()
        path = storage.local(path)
        fmt = FORMATS.get(path.suffix.lower())
        require(fmt and path.is_file(), f"{i}枚目は使用できません。ローカルの画像を選択してください。")
        digest = image_digest(path)
        require(not any(digest == entry[2] for entry in result), "同じ内容の画像は重複登録できません。")
        reader = QImageReader(str(path), fmt)
        reader.setAutoDetectImageFormat(False)
        reader.setAutoTransform(True)
        size = reader.size()
        w, h = size.width(), size.height()
        require(
            0 < w <= 16384 and 0 < h <= 16384 and w * h <= 40_000_000,
            f"{i}枚目の画像を確認できません。画像形式と解像度を確認してください。",
        )
        if w > 360 or h > 640:
            scaled = size.scaled(360, 640, Qt.AspectRatioMode.KeepAspectRatio)
            scaled.setWidth(max(1, scaled.width()))
            scaled.setHeight(max(1, scaled.height()))
            reader.setScaledSize(scaled)
        image = reader.read()
        require(not image.isNull(), f"{i}枚目の画像を読み込めません。")
        require(
            image_digest(path) == digest, "読み込み中に素材が変更されました。画像を選び直してください。"
        )
        result.append((str(path), image, digest))
        report(100 * i // len(paths))
    engine.checkpoint()
    return result


def field(name, caption, text=""):
    edit = QLineEdit(text)
    edit.setObjectName(name)
    edit.setAccessibleName(caption)
    edit.setAcceptDrops(False)
    return edit


def panel():
    frame = QFrame()
    frame.setObjectName("panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(14, 12, 14, 12)
    layout.setSpacing(8)
    return frame, layout


class ImageStrip(QWidget):
    """Drop zone for local images; internal drags identify their actual source widget."""

    def __init__(self, dialog):
        super().__init__()
        self.dialog = dialog
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event):
        self.dialog.image_drop(event, None)

    dragMoveEvent = dragEnterEvent

    def dropEvent(self, event):
        self.dialog.image_drop(event, None, dropped=True)


class ImageSlot(QLabel):
    def __init__(self, dialog, index):
        super().__init__("＋")
        self.dialog, self.index = dialog, index
        self.press = None
        self.setObjectName(f"mangaImageSlot{index + 1}")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFixedSize(45, 80)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAcceptDrops(True)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.press = None
            self.dialog.choose_slot(self.index)
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        if self.index >= len(self.dialog.images) or self.dialog.job:
            return
        menu = QMenu(self)
        remove = menu.addAction("一覧から外す（元ファイルは残す）")
        if menu.exec(event.globalPos()) is remove:
            self.dialog.remove_image(self.index)
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Delete:
            if not event.isAutoRepeat():
                self.dialog.remove_image(self.index)
            event.accept()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            if not event.isAutoRepeat():
                self.dialog.choose_slot(self.index)
            event.accept()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.press = event.position().toPoint()
            self.setFocus()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self.press = None
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event):
        if (
            self.press is not None
            and event.buttons() & Qt.MouseButton.LeftButton
            and self.index < len(self.dialog.images)
            and not self.dialog.job
            and (event.position().toPoint() - self.press).manhattanLength()
            >= QApplication.startDragDistance()
        ):
            self.press = None
            mime = QMimeData()
            mime.setData(SLOT_MIME, b"slot")
            drag = QDrag(self)
            drag.setMimeData(mime)
            if not self.pixmap().isNull():
                drag.setPixmap(self.pixmap())
            drag.exec(Qt.DropAction.MoveAction)
        else:
            super().mouseMoveEvent(event)

    def dragEnterEvent(self, event):
        self.dialog.image_drop(event, self.index)

    dragMoveEvent = dragEnterEvent

    def dropEvent(self, event):
        self.dialog.image_drop(event, self.index, dropped=True)


class MangaDialog(QDialog):
    def __init__(self, editor, worker):
        super().__init__(editor)
        self.worker = worker
        self.template_switch = None
        self.job = self.result_project = None
        self.images = self.digests = ()
        self.thumbnails = []
        self.setWindowTitle("自動生成モード  •  FRAMATRIX")
        self.resize(1060, 700)
        self.setStyleSheet("""
            QLabel#duration { color:#80e4cc; font-size:13px; font-weight:bold; }
            QLabel#scene { color:#e6edf3; font-size:12px; font-weight:bold; }
            QLabel#thumb { color:#77899f; background:#10151e; border-radius:4px; }
            QLabel[objectName^="mangaImageSlot"] {
                color:#9eced0; background:#10151e; border:1px solid #55677b; border-radius:4px;
            }
            QLabel[objectName^="mangaImageSlot"]:focus { border:2px solid #64deca; }
            QPlainTextEdit { padding:2px 7px; }
            QLineEdit:focus, QPlainTextEdit:focus { border-color:#64deca; }
            QPushButton#generateManga:enabled {
                background:#64deca; color:#0c2526; font-weight:bold; border:1px solid #64deca;
            }
            QPushButton#generateManga:hover:enabled { background:#8df2db; }
        """)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        self.form = QWidget()
        content = QVBoxLayout(self.form)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(10)
        self.template = combo(["漫画紹介（約60秒）", "物語（短編）"], "mangaTemplate")
        self.direction = auto_layout.direction_combo(combo, "mangaDirection")
        content.addWidget(
            row(
                label("自動生成モード", "logo"),
                None,
                label("テンプレート  ", "hint"),
                self.template,
                label("動画の向き", "hint"),
                self.direction,
                button("プリセット…", "mangaPresets", self.open_presets),
            )
        )
        columns = QHBoxLayout()
        columns.setSpacing(10)
        columns.addWidget(self.script_panel(), 11)
        columns.addWidget(self.settings_panel(), 10)
        content.addLayout(columns)
        layout.addWidget(self.form)
        self.status = label("", "mangaStatus")
        self.status.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setFixedWidth(95)
        self.progress.hide()
        self.cancel = button("閉じる", "cancelManga", self.reject)
        self.generate = button("保存先を選んで生成", "generateManga", self.create)
        footer = row(self.status, self.progress, self.cancel, self.generate)
        footer.layout().setStretch(0, 1)
        layout.addWidget(footer)
        for item in self.findChildren(QPushButton):
            item.setAutoDefault(False)
        self.intro_title = self.title.text().strip()
        self.title.textChanged.connect(self.update_intro)
        for edit in [*self.lines, self.work_url, self.referral]:
            edit.textChanged.connect(self.update_controls)
        self.cover.toggled.connect(self.update_previews)
        self.direction.currentIndexChanged.connect(self.update_previews)
        self.silent.toggled.connect(self.update_controls)
        self.advert.toggled.connect(self.choose_advert)
        self.character.currentIndexChanged.connect(self.character_changed)
        self.styles.currentIndexChanged.connect(self.selection_changed)
        self.template.currentIndexChanged.connect(self.switch_template)
        self.paint_previews()

    def switch_template(self, index):
        if index != 1 or self.job:
            return
        changed = (
            self.images
            or tuple(edit.toPlainText() for edit in self.lines) != DEFAULT_LINES
            or self.title.text() != "星を届ける夜"
            or self.genre.text() != "ファンタジー"
            or self.work_url.text()
            or self.referral.text()
        )
        if changed and not self.parent().ask(
            "別テンプレートに切り替えますか？編集中の内容は保存されません。"
        ):
            self.template.blockSignals(True)
            self.template.setCurrentIndex(0)
            self.template.blockSignals(False)
            return
        self.template_switch = "story"
        self.reject()

    def script_panel(self):
        frame, layout = panel()
        self.count = label("", "hint")
        layout.addWidget(row(label("ストーリーボード", "panelTitle"), None, self.count))
        layout.addWidget(label("初期内容は架空の作例です。各場面の台本は100文字までです。", "hint"))
        self.title = field("mangaTitle", "作品名", "星を届ける夜")
        self.genre = field("mangaGenre", "ジャンル（任意）", "ファンタジー")
        self.genre.setPlaceholderText("任意")
        layout.addWidget(row(label("作品名"), self.title, label("  ジャンル"), self.genre))
        self.lines = []
        self.shots = []
        self.durations = []
        self.sources = []
        grid = QGridLayout()
        grid.setSpacing(8)
        for i, (scene, line) in enumerate(zip(SCENES, DEFAULT_LINES, strict=True)):
            edit = QPlainTextEdit()
            edit.setObjectName(f"mangaLine{i + 1}")
            edit.setAccessibleName(scene)
            edit.setAcceptDrops(False)
            edit.viewport().setAcceptDrops(False)
            edit.setTabChangesFocus(True)
            edit.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            edit.setPlainText(line)
            edit.document().setDocumentMargin(3)
            edit.setMinimumHeight(44)
            shot = label("＋", "thumb")
            shot.setFixedSize(36, 64)
            shot.setAlignment(Qt.AlignmentFlag.AlignCenter)
            shot.setAccessibleName(f"{scene}のプレビュー")
            self.shots.append(shot)
            duration = label("", "duration")
            source = label("画像なし", "hint")
            self.durations.append(duration)
            self.sources.append(source)
            details = QVBoxLayout()
            details.setSpacing(2)
            details.addWidget(label(f"0{i + 1}  {scene}", "scene"))
            details.addWidget(duration)
            details.addWidget(source)
            grid.addWidget(shot, i, 0)
            grid.addLayout(details, i, 1)
            grid.addWidget(edit, i, 2)
            grid.setColumnStretch(2, 1)
            grid.setRowStretch(i, 1)
            self.lines.append(edit)
        layout.addLayout(grid, 1)
        layout.addWidget(label("作品名・ジャンルを変更すると、02 の文章を自動で更新します。", "hint"))
        return frame

    def settings_panel(self):
        frame, layout = panel()
        layout.addWidget(row(label("画像   1〜5枚", "panelTitle"), None))
        hint = label(
            "空き枠：ダブルクリックで追加 ／ 画像：ダブルクリックで差替\n"
            "ドロップで追加・ドラッグで並替 ／ 右クリック・Deleteで一覧から外す",
            "hint",
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.slots = []
        self.swaps = []
        self.image_strip = ImageStrip(self)
        strip = QHBoxLayout(self.image_strip)
        strip.setContentsMargins(0, 0, 0, 0)
        strip.setSpacing(4)
        for i in range(5):
            if i:
                swap = button(
                    "⇄",
                    f"mangaSwap{i}",
                    lambda n=i: self.swap_images(n),
                    f"画像{i}と画像{i + 1}を入れ替える",
                )
                swap.setFixedWidth(32)
                swap.setStyleSheet("padding:0; font-size:17px;")
                self.swaps.append(swap)
                strip.addWidget(swap)
            slot = ImageSlot(self, i)
            strip.addWidget(slot)
            self.slots.append(slot)
        layout.addWidget(self.image_strip)
        self.cover = QCheckBox("画面に合わせて切り抜く")
        self.cover.setObjectName("mangaCover")
        layout.addWidget(row(None, self.cover))
        layout.addStretch()
        # #148: pick a character from the shared settings; the five scenes stay as they are.
        self.character = combo([], "mangaCharacter")
        self.character.setAccessibleName("出演キャラ")
        self.characters_button = button("キャラ設定…", "mangaCharacters", self.open_characters)
        layout.addWidget(row(label("出演キャラ", "panelTitle"), None))
        layout.addWidget(row(self.character, self.characters_button))
        self.fill_characters()
        self.silent = QCheckBox("音声合成なし")
        self.silent.setObjectName("mangaSilent")
        from .background_audio import Panel

        self.music = Panel(self)
        layout.addWidget(row(label("ナレーション", "panelTitle"), None, self.silent, self.music))
        self.load = button(FETCH, "loadSpeakers", self.fetch)
        self.styles = combo([], "mangaStyle")
        self.choices = []
        self.attempted = set()
        self.catalog_ready = False
        self.catalog_error = ""
        self.close_after_catalog = False
        self.voice_opened = False
        self.styles.setPlaceholderText("VOICEVOX の話者 / スタイル")
        self.styles.setMinimumContentsLength(12)
        self.styles.setIconSize(QSize(36, 36))
        self.styles.setMinimumHeight(44)
        self.styles.setMaxVisibleItems(8)
        self.styles.setSizeAdjustPolicy(self.styles.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.speed = spin("mangaSpeed", 0.8, 1.2, 0.05, 2)
        self.speed.setValue(1.0)
        self.speed.setSuffix(" 倍")
        self.speed.lineEdit().setAcceptDrops(False)
        self.speed.setAcceptDrops(False)
        layout.addWidget(row(self.styles, self.load, label(" 話速"), self.speed))
        self.voice_status = label("話者を取得する準備中…", "hint")
        self.voice_status.setWordWrap(True)
        self.voice_status.setAccessibleName("話者取得状況")
        layout.addWidget(self.voice_status)
        note = label(
            "生成時に台本をこの PC の VOICEVOX に渡します。エンジンのログに残る場合があります。"
            "音声は「利用条件が未確認」で登録します。話者ごとの規約を確認したら、"
            "生成後に素材の「クレジット」で確認欄にチェックを入れてください。",
            "hint",
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch()
        self.advert_choice = False
        self.advert = QCheckBox("広告・PR（報酬つきの紹介）")
        self.advert.setObjectName("mangaAdvert")
        self.advert.setToolTip(
            "広告・PR・アフィリエイトの紹介のときだけオンにします。動画の「PR / 広告」表示と説明欄の広告表記が付きます。"
        )
        layout.addWidget(row(label("動画の説明欄", "panelTitle"), None, self.advert))
        self.work_url = field("mangaURL", "作品ページ URL")
        self.referral = field("mangaReferral", "紹介 URL")
        links = QGridLayout()
        for i, (name, edit) in enumerate((("作品ページ", self.work_url), ("紹介リンク", self.referral))):
            edit.setPlaceholderText("https://   （任意）")
            links.addWidget(label(name), i, 0)
            links.addWidget(edit, i, 1)
        layout.addLayout(links)
        return frame

    def open(self):
        super().open()
        if not self.voice_opened:
            self.voice_opened = True
            self.fetch()

    def update_intro(self, title):
        # Follow a renamed work only where the script still quotes the previous name.
        # Never rewrite what the user typed around it, and never insert the genre.
        old, new = f"『{self.intro_title}』", f"『{title.strip()}』"
        self.intro_title = title.strip()
        edit = self.lines[1]
        text = edit.toPlainText()
        if old != new and text.count(old) == 1:
            edit.setPlainText(text.replace(old, new))

    def set_previews(self, entries):
        previous = (self.images, self.digests)
        self.images = tuple(path for path, _, _ in entries)
        self.thumbnails = [image for _, image, _ in entries]
        self.digests = tuple(digest for _, _, digest in entries)
        if previous != (self.images, self.digests):
            self.update_previews()
        else:
            self.paint_previews()

    def swap_images(self, right):
        if self.job or not 0 < right < len(self.images):
            return
        # Only the order changes. Keep the exact reviewed bytes with their paths.
        entries = list(zip(self.images, self.thumbnails, self.digests, strict=True))
        entries[right - 1], entries[right] = entries[right], entries[right - 1]
        self.images, self.thumbnails, self.digests = zip(*entries, strict=True)
        self.paint_previews()

    def remove_image(self, index):
        if self.job or not 0 <= index < len(self.images):
            return
        entries = list(zip(self.images, self.thumbnails, self.digests, strict=True))
        entries.pop(index)
        self.set_previews(entries)
        self.slots[min(index, len(entries))].setFocus()

    def move_image(self, source, target):
        if self.job or not (0 <= source < len(self.images) and 0 <= target < len(self.images)):
            return
        entries = list(zip(self.images, self.thumbnails, self.digests, strict=True))
        entries.insert(target, entries.pop(source))
        self.images, self.thumbnails, self.digests = zip(*entries, strict=True)
        self.paint_previews()

    def update_previews(self):
        self.paint_previews()

    def paint_previews(self):
        width, height = auto_layout.dimensions(self.direction.currentData())
        for i, swap in enumerate(self.swaps, 1):
            swap.setEnabled(i < len(self.images))
        for i, slot in enumerate(self.slots):
            if i >= len(self.thumbnails):
                slot.setText("＋")
                slot.setAccessibleName(f"空き枠 {i + 1} 画像を追加")
                slot.setAccessibleDescription("Enter または Space で画像を追加します。")
                slot.setToolTip("ダブルクリック / Enter / Space で画像を追加")
                continue
            slot.setAccessibleName(f"画像 {i + 1} を差し替える")
            slot.setAccessibleDescription(
                "Enter または Space で差替。画像の間の入替ボタンでも並べ替えできます。"
            )
            slot.setToolTip("ダブルクリック / Enter / Space で差替、ドラッグで並べ替え")
            image = self.thumbnails[i]
            if self.cover.isChecked():
                w, h = image.width(), image.height()
                cw, ch = max(1, min(w, h * width // height)), max(1, min(h, w * height // width))
                image = image.copy((w - cw) // 2, (h - ch) // 2, cw, ch)
            slot.setPixmap(
                QPixmap.fromImage(image).scaled(
                    slot.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        for i, shot in enumerate(self.shots):
            if not self.images:
                shot.setText("＋")
                self.sources[i].setText("画像なし")
                continue
            source = i % len(self.images)
            self.sources[i].setText(f"画像 {source + 1}")
            image = self.slots[source].pixmap()
            shot.setPixmap(
                image.scaled(
                    shot.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        self.update_controls()

    def draft(self):
        voice = None if self.silent.isChecked() or not self.catalog_ready else self.styles.currentData()
        return Draft(
            title=self.title.text().strip(),
            genre=self.genre.text().strip(),
            lines=tuple(edit.toPlainText().strip() for edit in self.lines),
            images=self.images,
            advert=self.advert.isChecked(),
            character=self.profile(),
            work_url=self.work_url.text().strip(),
            referral=self.referral.text().strip(),
            style_id=voice[1] if voice else None,
            speaker=voice[0] if voice else "",
            speed=self.speed.value(),
            cover=self.cover.isChecked(),
            digests=self.digests,
        )

    def issue(self, draft):
        if not 1 <= len(draft.title) <= 24 or len(draft.genre) > 16:
            return "作品名は1〜24文字、ジャンルは16文字以内で入力してください。"
        for i, line in enumerate(draft.lines):
            if not 1 <= len(line) <= 100:
                return f"0{i + 1} {SCENES[i]}の文章は1〜100文字で入力してください。"
        try:
            check_public_url(draft.work_url)
            check_public_url(draft.referral)
        except ValueError as error:
            return str(error)
        if not draft.images:
            return "利用が許可された画像を1〜5枚選択してください。"
        if draft.character is not None and len(draft.images) > 4:
            return "出演キャラを使う場合、紹介画像は4枚までです。"
        if not self.silent.isChecked() and draft.style_id is None:
            if self.job and self.job.kind == FETCH:
                return "VOICEVOX の話者・画像を取得中です。"
            return "VOICEVOX を起動して「話者を再取得」を押してください。"
        return ""

    def profile(self):
        key = self.character.currentData()
        return next((p for p in getattr(self.parent(), "story_profiles", ()) if p.id == key), None)

    def fill_characters(self):
        key = self.character.currentData()
        with QSignalBlocker(self.character):
            self.character.clear()
            self.character.addItem("なし", None)
            for p in getattr(self.parent(), "story_profiles", ()):
                self.character.addItem(p.name, p.id)
            self.character.setCurrentIndex(max(0, self.character.findData(key)))

    def open_characters(self):
        from .character_dialog import CharacterDialog  # story_dialog imports this module

        voices = tuple((c.name, c.style, c.key) for c in self.choices) if self.catalog_ready else ()
        dialog = CharacterDialog(self, self.parent(), voices, self.choices if self.catalog_ready else ())
        dialog.exec()
        dialog.deleteLater()
        self.fill_characters()
        self.character_changed()

    def character_changed(self, *_):
        p = self.profile()
        if p is not None and p.voice is not None and self.catalog_ready:
            # Use the character's registered voice when the running engine offers it.
            for i in range(self.styles.count()):
                choice = self.styles.itemData(i)
                if choice and (choice[0], choice[1]) == (p.voice.name, p.voice.key):
                    self.styles.setCurrentIndex(i)
                    break
        self.update_controls()

    def open_presets(self):
        from .preset_dialog import PresetDialog  # story_dialog imports this module

        if self.job:
            return
        dialog = PresetDialog(self, "manga", self.capture_preset, self.apply_preset, self.parent().ask)
        if dialog.exec() and dialog.applied is not None:
            self.status.setText(dialog.note)
        dialog.deleteLater()

    def capture_preset(self, include):
        from . import characters

        voice = None
        data = self.styles.currentData() if self.catalog_ready else None
        choice = next((c for c in self.choices if data and (c.name, c.key) == data), None)
        if choice is not None:
            voice = characters.Voice(choice.name, choice.style, choice.key)
        content = None
        if include:
            content = {
                "title": self.title.text().strip(),
                "genre": self.genre.text().strip(),
                "lines": [edit.toPlainText().strip() for edit in self.lines],
                "work_url": self.work_url.text().strip(),
                "referral": self.referral.text().strip(),
            }
        return {
            "direction": self.direction.currentData(),
            "background": self.music.value,
            "silent": self.silent.isChecked(),
            "voice": voice,
            "speed": round(self.speed.value(), 2),
            "advert": self.advert.isChecked(),
            "cover": self.cover.isChecked(),
            "character_id": self.character.currentData(),
            "content": content,
        }

    def apply_preset(self, p):
        """Restore the saved defaults. Say plainly what could not be restored."""
        missing = []
        self.music.restore(p.background)
        self.direction.setCurrentIndex(max(0, self.direction.findData(p.direction)))
        self.silent.setChecked(p.silent)
        self.speed.setValue(p.speed)
        self.cover.setChecked(p.cover)
        self.advert_choice = p.advert
        self.fill_characters()
        found = self.character.findData(p.character_id) if p.character_id else 0
        if found < 0:
            missing.append("キャラ（キャラ設定に登録がありません）")
            found = 0
        self.character.setCurrentIndex(found)
        if p.voice is not None:
            index = next(
                (
                    i
                    for i in range(self.styles.count())
                    if self.styles.itemData(i) == (p.voice.name, p.voice.key)
                ),
                -1,
            )
            if index < 0:
                missing.append(f"話者（{p.voice.name} / {p.voice.style} が現在の一覧にありません）")
            else:
                self.styles.setCurrentIndex(index)
        if p.content is not None:
            self.title.setText(p.content["title"])
            self.genre.setText(p.content["genre"])
            for edit, text in zip(self.lines, p.content["lines"], strict=True):
                edit.setPlainText(text)
            self.work_url.setText(p.content["work_url"])
            self.referral.setText(p.content["referral"])
        self.update_controls()
        note = f"プリセット「{p.name}」を開きました。"
        return note + ("反映できなかった項目: " + "、".join(missing) if missing else "")

    def choose_advert(self, checked):
        if not self.referral.text().strip():
            self.advert_choice = checked
        self.update_controls()

    def update_controls(self):
        # A referral link is a paid or rewarded introduction: show it as an advert while the link
        # is there, and go back to the user's own choice once the link is removed.
        forced = bool(self.referral.text().strip())
        if self.advert.isChecked() != (forced or self.advert_choice):
            with QSignalBlocker(self.advert):
                self.advert.setChecked(forced or self.advert_choice)
        draft = self.draft()
        issue = self.issue(draft)
        valid = all(1 <= len(line) <= 100 for line in draft.lines)
        lengths = scene_lengths(draft.lines, [0] * len(SCENES)) if valid else []
        timing = "音声合成なし 60秒" if self.silent.isChecked() else "尺は目安・音声生成後に確定"
        self.count.setText(f"{timing}   •   全 {sum(map(len, draft.lines))} 文字")
        for i, duration in enumerate(self.durations):
            duration.setText(f"{lengths[i] / FPS:.1f} 秒" if valid else "— 秒")
            duration.setToolTip(f"{lengths[i]} フレーム（{FPS} fps）" if valid else "各場面 1〜100文字")
        fetching = self.job is not None and self.job.kind in (FETCH, ART)
        self.form.setEnabled(self.job is None or fetching)
        self.template.setEnabled(self.job is None)
        self.image_strip.setEnabled(self.job is None)
        self.advert.setEnabled(self.job is None and not draft.referral)
        self.cover.setEnabled(self.job is None)
        self.direction.setEnabled(self.job is None)
        self.load.setEnabled(self.job is None)
        self.styles.setEnabled(self.job is None and not self.silent.isChecked() and self.catalog_ready)
        self.speed.setEnabled(self.job is None and not self.silent.isChecked())
        self.generate.setEnabled(self.job is None and not issue)
        self.cancel.setText("中止" if self.job and self.job.kind not in (FETCH, ART) else "閉じる")
        self.progress.setVisible(self.job is not None)
        if not self.job:
            self.status.setText(issue or "選択した保存先に新しいフォルダーを作成します。")

    def run(self, kind, action):
        self.engine = voicevox.Engine()
        self.job = self.worker(kind, action)
        self.status.setText(kind + "中…")
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.update_controls()
        self.job.percent.connect(self.progress.setValue)
        if kind == FETCH:
            self.job.percent.connect(self.catalog_progress)
        self.job.finished.connect(self.worker_done)
        self.job.start()

    def choose_slot(self, index):
        if self.job:
            return
        if index < len(self.images):
            path, _ = QFileDialog.getOpenFileName(
                self,
                f"画像 {index + 1} を差し替える",
                "",
                IMAGE_FILTER,
                options=QFileDialog.Option.DontResolveSymlinks,
            )
            if path:
                selected = list(self.images)
                selected[index] = path
                self.load_images(selected)
        else:
            paths, _ = QFileDialog.getOpenFileNames(
                self,
                "利用が許可された画像を追加",
                "",
                IMAGE_FILTER,
                options=QFileDialog.Option.DontResolveSymlinks,
            )
            if paths:
                self.load_images((*self.images, *paths))

    def load_images(self, selected):
        if self.job:
            return
        if not 1 <= len(selected) <= 5:
            self.status.setText("画像は合計1〜5枚で選択してください。")
            return
        # Commit paths, digests, previews and permissions only on successful decoding.
        self.run(PREVIEW, lambda stop, report: previews(selected, self.engine, report))

    def image_drop(self, event, index, *, dropped=False):
        event.ignore()
        if self.job:
            return
        source = event.source()
        if event.mimeData().hasFormat(SLOT_MIME):
            if source not in self.slots or source.index >= len(self.images):
                return
            target = min(index if index is not None else len(self.images) - 1, len(self.images) - 1)
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()
            if dropped:
                self.move_image(source.index, target)
            return
        if not event.mimeData().hasUrls() or not event.possibleActions() & Qt.DropAction.CopyAction:
            return
        urls = event.mimeData().urls()
        paths = tuple(url.toLocalFile() for url in urls if url.isLocalFile() and not url.host())
        if len(paths) != len(urls) or not paths or len(self.images) + len(paths) > 5:
            self.status.setText("ローカル画像を合計1〜5枚まで追加できます。")
            return
        # A drop never authorizes moving or deleting Explorer files. Full path, byte
        # and format checks happen in previews; no partial update on failure.
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        if dropped:
            self.load_images((*self.images, *paths))

    def catalog_progress(self, value):
        if self.job and self.job.kind == FETCH:
            self.voice_status.setText(f"話者画像を取得中… {value}%")

    def show_catalog_status(self):
        if self.catalog_error:
            self.voice_status.setText(self.catalog_error)
            return
        if not self.catalog_ready:
            return
        count = sum(choice.icon is not None for choice in self.choices)
        status = f"{len(self.choices)} スタイル取得済み・画像 {count}件"
        index = self.styles.currentIndex()
        if 0 <= index < len(self.choices):
            choice = self.choices[index]
            if choice.issue:
                status += " ／ " + choice.issue + "（画像なしでも音声選択可・再取得できます）"
        self.voice_status.setText(status)

    def selection_changed(self):
        self.update_controls()
        index = self.styles.currentIndex()
        if self.job is not None or not self.catalog_ready or not 0 <= index < len(self.choices):
            return
        choice = self.choices[index]
        self.parent().last_voice = (choice.uuid, choice.name, choice.key)
        self.show_catalog_status()
        if self.silent.isChecked() or choice.uuid is None or choice.key in self.attempted:
            return
        self.attempted.add(choice.key)
        self.run(ART, lambda stop, report: voice_art.selected_art(self.engine, choice))

    def fetch(self):
        if self.job:
            return
        self.catalog_ready = False
        self.catalog_error = ""
        self.load.setText("話者を再取得")
        self.styles.setPlaceholderText("話者を取得中…")
        self.voice_status.setText("話者・画像を取得中…")

        def load(stop, report):
            voice_start.verify(self.engine)
            return voice_art.catalog(self.engine, report)

        self.run(FETCH, load)

    def create(self):
        draft = self.draft()
        if self.job or self.issue(draft):
            return
        try:
            background = self.music.confirmed(self.parent().ask)
            initial = export_path.initial_folder()
        except (OSError, ValueError) as error:
            self.status.setText(str(error))
            return
        folder = QFileDialog.getExistingDirectory(
            self,
            "新しいプロジェクトフォルダーを作成する場所",
            str(initial),
            options=QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontResolveSymlinks,
        )
        if folder:
            direction = self.direction.currentData()
            self.run(
                GENERATE,
                lambda stop, report: build(
                    draft, folder, self.engine, report, direction=direction, background=background
                ),
            )

    def worker_done(self):
        job, self.job = self.job, None
        job.wait()
        job.deleteLater()
        if job.kind in (FETCH, ART) and (
            self.close_after_catalog or self.engine.stopped.is_set() or self.parent().close_after_dialog
        ):
            self.catalog_error = "話者取得を中止しました。"
            self.update_controls()
            self.show_catalog_status()
            if self.close_after_catalog:
                super().reject()
            return
        if job.error:
            if job.kind == FETCH:
                self.catalog_error = str(job.error) + " 「話者を再取得」で再試行してください。"
                self.styles.setPlaceholderText("話者未取得")
                self.show_catalog_status()
            if job.kind == GENERATE and isinstance(job.error, ImageChanged):
                self.set_previews([])
            self.update_controls()
            self.status.setText(
                str(job.error)
                if isinstance(job.error, (voicevox.VoiceError, ValueError))
                else "処理できませんでした。画像と保存先、空き容量を確認してください。"
            )
        elif job.kind == PREVIEW:
            if self.engine.stopped.is_set():
                self.update_controls()
                self.status.setText("画像の確認を中止しました。")
            else:
                self.set_previews(job.result)
        elif job.kind == FETCH:
            self.choices = job.result
            self.attempted = {c.key for c in self.choices if c.prefetched}
            self.styles.blockSignals(True)
            self.styles.clear()
            voice_art.populate(self.styles, self.choices)
            self.styles.setCurrentIndex(
                initial_style(self.choices, getattr(self.parent(), "last_voice", None))
            )
            self.styles.blockSignals(False)
            self.catalog_ready = True
            self.selection_changed()
        elif job.kind == ART:
            voice_art.update_icon(self.styles, self.choices, job.result)
            self.update_controls()
            self.show_catalog_status()
        else:
            self.result_project = job.result
            self.accept()

    def reject(self):
        if self.job:
            if self.job.kind in (FETCH, ART):
                self.close_after_catalog = True
            self.status.setText("中止しています…")
            self.engine.cancel()
        else:
            super().reject()
