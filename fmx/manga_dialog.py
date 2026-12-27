"""Manual, local manga template. Only the selected narration goes to VOICEVOX."""

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImageReader, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import storage, voice_art, voicevox
from .controls import button, combo, label, row, spin
from .manga import DEFAULT_LINES, Draft, ImageChanged, build, image_digest
from .model import check_public_url, require

FORMATS = {".png": b"png", ".jpg": b"jpeg", ".jpeg": b"jpeg", ".webp": b"webp", ".bmp": b"bmp"}
SCENES = ("冒頭", "作品紹介", "あらすじ", "見どころ", "締め")
FETCH = "話者を取得"
PREVIEW = "画像を確認"
GENERATE = "プロジェクトを生成"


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


class MangaDialog(QDialog):
    def __init__(self, editor, worker):
        super().__init__(editor)
        self.worker = worker
        self.job = self.result_project = None
        self.images = self.digests = ()
        self.thumbnails = []
        self.setWindowTitle("自動生成モード  •  FRAMATRIX")
        self.resize(970, 640)
        self.setStyleSheet("""
            QLabel#scene { color:#9fb5c8; font-size:12px; font-weight:bold; }
            QLabel#thumb { color:#77899f; background:#10151e; border-radius:4px; }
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
        self.template = combo(["漫画紹介（縦型／約60秒）"], "mangaTemplate")
        content.addWidget(
            row(
                label("自動生成モード", "logo"),
                None,
                label("テンプレート  ", "hint"),
                self.template,
                label("   9:16    1080 × 1920", "clock"),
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
        self.title.textChanged.connect(self.update_intro)
        self.genre.textChanged.connect(self.update_intro)
        for edit in [*self.lines, self.work_url, self.referral]:
            edit.textChanged.connect(self.update_controls)
        self.cover.toggled.connect(self.update_previews)
        self.confirmed.toggled.connect(self.update_controls)
        self.silent.toggled.connect(self.update_controls)
        self.styles.currentIndexChanged.connect(self.selection_changed)
        self.update_controls()

    def script_panel(self):
        frame, layout = panel()
        self.count = label("", "hint")
        layout.addWidget(row(label("作品と台本", "panelTitle"), None, self.count))
        layout.addWidget(
            label("初期内容は架空の作例です。紹介する作品に合わせて編集してください。", "hint")
        )
        self.title = field("mangaTitle", "作品名", "星を届ける夜")
        self.genre = field("mangaGenre", "ジャンル", "ファンタジー")
        layout.addWidget(row(label("作品名"), self.title, label("  ジャンル"), self.genre))
        self.lines = []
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
            grid.addWidget(label(f"0{i + 1}   {scene}", "scene"), i, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(edit, i, 1)
            grid.setRowStretch(i, (2, 1, 3, 3, 2)[i])
            self.lines.append(edit)
        layout.addLayout(grid, 1)
        layout.addWidget(label("作品名・ジャンルを変更すると、02 の文章を自動で更新します。", "hint"))
        return frame

    def settings_panel(self):
        frame, layout = panel()
        self.pick = button("画像を選択", "mangaImages", self.choose_images)
        self.add = button("＋ 追加", "mangaAdd", lambda: self.choose_images(True))
        layout.addWidget(row(label("画像   1〜5枚", "panelTitle"), None, self.add, self.pick))
        self.slots = []
        strip = QHBoxLayout()
        for i in range(5):
            slot = label(f"0{i + 1}", "thumb")
            slot.setAlignment(Qt.AlignmentFlag.AlignCenter)
            slot.setFixedSize(45, 80)
            strip.addWidget(slot)
            self.slots.append(slot)
        layout.addLayout(strip)
        self.confirmed = QCheckBox("画像の利用・加工許諾を確認した")
        self.confirmed.setObjectName("mangaConfirmed")
        self.cover = QCheckBox("画面に合わせて切り抜く")
        self.cover.setObjectName("mangaCover")
        layout.addWidget(row(self.confirmed, None, self.cover))
        layout.addStretch()
        self.silent = QCheckBox("無音の下書きにする")
        self.silent.setObjectName("mangaSilent")
        layout.addWidget(row(label("ナレーション", "panelTitle"), None, self.silent))
        self.load = button(FETCH, "loadSpeakers", self.fetch)
        self.styles = combo([], "mangaStyle")
        self.choices = []
        self.attempted = set()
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
        note = label(
            "生成時に台本をこの PC の VOICEVOX に渡します。エンジンのログに残る場合があります。"
            "音声は「利用条件が未確認」で登録します。話者ごとの規約を確認したら、"
            "生成後に素材の「クレジット」で確認欄にチェックを入れてください。",
            "hint",
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch()
        layout.addWidget(row(label("動画の説明欄", "panelTitle"), None, label("広告表記あり", "hint")))
        self.work_url = field("mangaURL", "作品ページ URL")
        self.referral = field("mangaReferral", "紹介 URL")
        links = QGridLayout()
        for i, (name, edit) in enumerate((("作品ページ", self.work_url), ("紹介リンク", self.referral))):
            edit.setPlaceholderText("https://   （任意）")
            links.addWidget(label(name), i, 0)
            links.addWidget(edit, i, 1)
        layout.addLayout(links)
        note = label(
            "サイトからの自動取得は未対応です。URL は説明欄にのみ使い、空欄は入力用の目印で示します。",
            "hint",
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        return frame

    def update_intro(self):
        self.lines[1].setPlainText(
            f"『{self.title.text().strip()}』。ジャンルは{self.genre.text().strip()}です。"
        )

    def set_previews(self, entries):
        self.images = tuple(path for path, _, _ in entries)
        self.thumbnails = [image for _, image, _ in entries]
        self.digests = tuple(digest for _, _, digest in entries)
        self.update_previews()

    def update_previews(self):
        self.confirmed.setChecked(False)
        for i, slot in enumerate(self.slots):
            if i >= len(self.thumbnails):
                slot.setText(f"0{i + 1}")
                continue
            image = self.thumbnails[i]
            if self.cover.isChecked():
                w, h = image.width(), image.height()
                cw, ch = max(1, min(w, h * 9 // 16)), max(1, min(h, w * 16 // 9))
                image = image.copy((w - cw) // 2, (h - ch) // 2, cw, ch)
            slot.setPixmap(
                QPixmap.fromImage(image).scaled(
                    slot.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        self.update_controls()

    def draft(self):
        voice = None if self.silent.isChecked() else self.styles.currentData()
        return Draft(
            title=self.title.text().strip(),
            genre=self.genre.text().strip(),
            lines=tuple(edit.toPlainText().strip() for edit in self.lines),
            images=self.images,
            confirmed=self.confirmed.isChecked(),
            work_url=self.work_url.text().strip(),
            referral=self.referral.text().strip(),
            style_id=voice[1] if voice else None,
            speaker=voice[0] if voice else "",
            speed=self.speed.value(),
            cover=self.cover.isChecked(),
            digests=self.digests,
        )

    def issue(self, draft):
        if not 1 <= len(draft.title) <= 24 or not 1 <= len(draft.genre) <= 16:
            return "作品名は1〜24文字、ジャンルは1〜16文字で入力してください。"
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
        if not draft.confirmed:
            return "選択した画像の利用条件と加工できる範囲を確認してください。"
        if not self.silent.isChecked() and draft.style_id is None:
            return "VOICEVOX を起動して「話者を取得」を押してください。"
        return ""

    def update_controls(self):
        draft = self.draft()
        issue = self.issue(draft)
        self.count.setText(f"全 {sum(map(len, draft.lines))} 文字   •   各場面 100文字まで")
        self.form.setEnabled(self.job is None)
        self.pick.setText("選び直す" if self.images else "画像を選択")
        self.add.setEnabled(0 < len(self.images) < 5)
        self.confirmed.setEnabled(bool(self.images))
        self.load.setEnabled(not self.silent.isChecked())
        self.styles.setEnabled(self.load.isEnabled() and bool(self.styles.count()))
        self.speed.setEnabled(self.load.isEnabled())
        self.generate.setEnabled(self.job is None and not issue)
        self.cancel.setText("中止" if self.job else "閉じる")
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
        self.job.finished.connect(self.worker_done)
        self.job.start()

    def choose_images(self, append=False):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "利用が許可された画像を選択",
            "",
            "画像 (*.png *.jpg *.jpeg *.webp *.bmp)",
            options=QFileDialog.Option.DontResolveSymlinks,
        )
        if paths:
            self.confirmed.setChecked(False)
            selected = (self.images if append else ()) + tuple(paths)
            self.run(PREVIEW, lambda stop, report: previews(selected, self.engine, report))

    def selection_changed(self):
        self.update_controls()
        index = self.styles.currentIndex()
        if self.job is not None or self.silent.isChecked() or not 0 <= index < len(self.choices):
            return
        choice = self.choices[index]
        if choice.uuid is None or choice.key in self.attempted or (choice.icon and choice.portrait):
            return
        self.attempted.add(choice.key)
        self.run("選択した話者画像を取得", lambda stop, report: voice_art.selected_art(self.engine, choice))

    def fetch(self):
        self.choices = []
        self.attempted.clear()
        self.styles.clear()
        self.run(FETCH, lambda stop, report: voice_art.catalog(self.engine, report, max_groups=2))

    def create(self):
        draft = self.draft()
        if self.issue(draft):
            return
        folder = QFileDialog.getExistingDirectory(
            self,
            "新しいプロジェクトフォルダーを作成する場所",
            options=QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontResolveSymlinks,
        )
        if folder:
            self.run(GENERATE, lambda stop, report: build(draft, folder, self.engine, report))

    def worker_done(self):
        job, self.job = self.job, None
        job.wait()
        job.deleteLater()
        if job.error:
            if job.kind == GENERATE and isinstance(job.error, ImageChanged):
                self.set_previews([])
            self.update_controls()
            self.status.setText(
                str(job.error)
                if isinstance(job.error, (voicevox.VoiceError, ValueError))
                else "処理できませんでした。画像と保存先、空き容量を確認してください。"
            )
        elif job.kind == PREVIEW:
            self.set_previews(job.result)
        elif job.kind == FETCH:
            self.choices = job.result
            self.attempted.update(c.key for c in self.choices if c.prefetched)
            self.styles.blockSignals(True)
            voice_art.populate(self.styles, self.choices)
            self.styles.setCurrentIndex(0)
            self.styles.blockSignals(False)
            self.selection_changed()
        elif job.kind == "選択した話者画像を取得":
            voice_art.update_icon(self.styles, self.choices, job.result)
            self.update_controls()
        else:
            self.result_project = job.result
            self.accept()

    def reject(self):
        if self.job:
            self.status.setText("中止しています…")
            self.engine.cancel()
        else:
            super().reject()
