"""Text to picture to short footage. The dialog owns its worker until completion."""

import random
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, Qt, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from . import comfyui
from .controls import button, combo, label, row, spin

GUIDE = (
    "2段階で作ります。① 文章 → 画像（SDXL Turbo）　② 画像 → 約2〜4秒の無音動画（Stable Video Diffusion）\n"
    "②は画像をゆるやかに動かすだけで、演技や口パクの指示はできません。文字や顔は崩れることがあります。"
)
REQUEST = (
    "次の場面を、画像生成モデル（SDXL Turbo）向けの英語の指示に直してください。"
    "英文だけを500文字以内で返してください。\n\n"
)
# Seconds measured on an RTX 3080 (10 GB) at 512 x 320, including the first model load.
STAGES = {
    1: ("ComfyUI とモデルを確認中", 0),
    2: ("① 画像を生成中", 60),
    3: ("② 画像を動画にしています", 116),
}


class SceneDialog(QDialog):
    def __init__(self, editor, worker):
        super().__init__(editor)
        self.editor, self.worker = editor, worker
        self.job = None
        self.engine = comfyui.Engine()
        self.still = self.footage = None
        self.stage = 0
        self.setWindowTitle("ComfyUI  •  AI 映像素材")
        self.resize(860, 640)
        layout = QVBoxLayout(self)
        layout.setSpacing(9)
        layout.addWidget(label(GUIDE, "hint"))
        body = QHBoxLayout()
        body.setSpacing(14)
        layout.addLayout(body, 1)
        left = QVBoxLayout()
        body.addLayout(left, 1)

        self.text = self.editor_box("sceneText", "場面の文章（日本語でも英語でも入力できます）")
        self.count = label("", "hint")
        left.addWidget(row(label("場面の文章", "panelTitle"), None, self.count))
        left.addWidget(self.text)
        self.english = self.editor_box("sceneEnglish", "翻訳した英語を貼り付けて、内容を確認してください")
        self.ask = button("翻訳の依頼文をコピー", "copyTranslation", self.copy_request)
        self.translation = label(
            "画像モデルは日本語を理解できません。英語に直した文だけを送ります。\n"
            "翻訳は自動では行いません。依頼文を ChatGPT や Claude などに貼り付けて使えます。",
            "hint",
        )
        self.translation_title = row(label("モデルに送る英語", "panelTitle"), None, self.ask)
        for widget in (self.translation_title, self.translation, self.english):
            left.addWidget(widget)

        self.sizes = combo([name for name, _, _ in comfyui.SIZES], "sceneSize")
        project = editor.project
        self.sizes.setCurrentIndex(
            0 if project.width > project.height else 2 if project.width == project.height else 3
        )
        self.sizes.setMinimumWidth(215)
        self.length = combo([name for name, _ in comfyui.LENGTHS], "sceneLength")
        self.motion = combo([name for name, _ in comfyui.MOTIONS], "sceneMotion")
        self.motion.setCurrentIndex(1)
        self.seed = spin("sceneSeed", 0, 2**31 - 1)
        self.shuffle = button("変える", "shuffleSeed", self.new_seed, "別の結果にする")
        self.new_seed()
        left.addWidget(row(label("サイズ", "hint"), self.sizes, None))
        left.addWidget(
            row(label("長さ", "hint"), self.length, label("動き", "hint"), self.motion, None),
        )
        left.addWidget(row(label("seed", "hint"), self.seed, self.shuffle, None))
        self.review = QCheckBox("画像を確認してから動画にする")
        self.review.setObjectName("sceneReview")
        self.review.setChecked(True)
        left.addWidget(self.review)

        right = QVBoxLayout()
        body.addLayout(right)
        self.screen = label("", "scenePreview")
        self.screen.setFixedSize(400, 320)
        self.screen.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.screen.setStyleSheet("background:#151921; border-radius:6px; color:#69768b;")
        self.screen.setAccessibleName("生成結果のプレビュー")
        self.caption = label("", "hint")
        self.pick = button("自分の画像を使う…", "pickImage", self.choose_image)
        self.place_still = button("静止画として配置…", "placeStill", lambda: self.save(self.still))
        right.addWidget(self.screen)
        right.addWidget(self.caption)
        right.addWidget(row(self.pick, self.place_still, None))
        right.addStretch()

        self.state = label("", "hint")
        self.state.setWordWrap(True)
        layout.addWidget(self.state)
        layout.addWidget(
            label(
                "接続先はこの PC の 127.0.0.1:8188 のみ。英語の指示と画像が ComfyUI に渡り、終了するまで"
                "一時フォルダに残ります。\nモデルは同梱していません。商用利用の条件は "
                "https://stability.ai/license で自分で確認してください。",
                "hint",
            )
        )
        self.status = label("ComfyUI を起動してから始めてください。", "sceneStatus")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.cancel = button("閉じる", "cancelScene", self.reject)
        self.make_image = button("", "makeImage", self.create)
        self.make_video = button("② この画像を動画にする", "makeVideo", self.animate)
        self.place = button("MP4 に保存して配置…", "placeScene", lambda: self.save(self.footage))
        layout.addWidget(
            row(
                label(f"再生位置   {editor.frame} f", "hint"),
                None,
                self.cancel,
                self.make_image,
                self.make_video,
                self.place,
            )
        )
        for item in self.findChildren(QPushButton):
            item.setAutoDefault(False)

        self.clock = QElapsedTimer()
        self.ticker = QTimer(self)
        self.ticker.setInterval(500)
        self.ticker.timeout.connect(self.tick)
        self.film = QTimer(self)
        self.film.timeout.connect(self.next_frame)
        self.images, self.shown = [], 0
        self.text.textChanged.connect(self.update_controls)
        self.english.textChanged.connect(self.update_controls)
        self.review.toggled.connect(self.update_controls)
        self.show_result()

    def editor_box(self, name, hint):
        box = QPlainTextEdit()
        box.setObjectName(name)
        box.setPlaceholderText(hint)
        box.setAcceptDrops(False)
        box.viewport().setAcceptDrops(False)
        box.setMinimumHeight(64)
        return box

    def new_seed(self):
        self.seed.setValue(random.randrange(2**31))

    def prompt(self):
        """The exact text that will be sent, always visible in one of the two boxes."""
        text = self.text.toPlainText()
        return self.english.toPlainText() if comfyui.japanese(text) else text

    def copy_request(self):
        QApplication.clipboard().setText(REQUEST + self.text.toPlainText())
        self.status.setText("依頼文をコピーしました。返ってきた英文を下の欄に貼り付けてください。")

    def update_controls(self):
        idle = self.job is None
        translate = comfyui.japanese(self.text.toPlainText())
        for widget in (self.translation_title, self.translation, self.english):
            widget.setVisible(translate)
        prompt = self.prompt()
        self.count.setText(f"{len(prompt)} / {comfyui.MAX_PROMPT} 文字")
        for box in (self.text, self.english):
            box.setReadOnly(not idle)
        for widget in (
            self.sizes,
            self.length,
            self.motion,
            self.seed,
            self.shuffle,
            self.review,
            self.pick,
            self.ask,
        ):
            widget.setEnabled(idle)
        self.make_image.setText("① 画像を生成" if self.review.isChecked() else "①② 画像と動画を続けて生成")
        self.make_image.setEnabled(idle and comfyui.valid_prompt(prompt))
        self.make_video.setEnabled(idle and self.still is not None)
        self.place_still.setEnabled(idle and self.still is not None)
        self.place.setEnabled(idle and self.footage is not None)
        self.cancel.setText("閉じる" if idle else "中止")
        # Highlight only the next step; the earlier steps stay available for another try.
        step = self.place if self.footage else self.make_video if self.still else self.make_image
        for widget in (self.make_image, self.make_video, self.place):
            widget.setProperty("next", widget is step)
            widget.style().unpolish(widget)
            widget.style().polish(widget)

    def show_result(self):
        """Loop the generated frames, or show the picture that the next step will use."""
        self.film.stop()
        data = self.footage.frames if self.footage else [self.still.png] if self.still else []
        self.images = [
            QPixmap.fromImage(QImage.fromData(png, "PNG")).scaled(
                self.screen.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            for png in data
        ]
        self.shown = 0
        if not self.images:
            self.screen.setText("ここに画像と動画が表示されます")
            self.caption.setText("")
        else:
            self.screen.setPixmap(self.images[0])
            size = f"{self.still.width} × {self.still.height}"
            if self.footage:
                seconds = comfyui.FRAMES / self.footage.fps
                self.caption.setText(f"② 動画  {size}   {seconds:.1f} 秒   無音   未保存")
                self.film.start(1000 // self.footage.fps)
            else:
                self.caption.setText(f"① 画像  {size}   未保存")
        self.update_controls()

    def next_frame(self):
        self.shown = (self.shown + 1) % len(self.images)
        self.screen.setPixmap(self.images[self.shown])

    def run(self, kind, action):
        self.engine = comfyui.Engine()
        self.stage = 0
        self.job = self.worker(kind, action)
        self.job.percent.connect(self.advance)
        self.job.finished.connect(self.worker_done)
        self.clock.start()
        self.ticker.start()
        self.status.setText("準備中…")
        self.update_controls()
        self.job.start()

    def advance(self, stage):
        self.stage = stage
        self.clock.restart()
        self.tick()

    def tick(self):
        if self.job is None or self.stage not in STAGES or self.engine.stopped.is_set():
            return
        title, usual = STAGES[self.stage]
        guide = f"（RTX 3080・512×320 の実測で約 {usual} 秒）" if usual else ""
        self.status.setText(f"{title}…  {self.clock.elapsed() // 1000} 秒{guide}")

    def settings(self):
        _, width, height = comfyui.SIZES[self.sizes.currentIndex()]
        return dict(
            size=(width, height),
            seed=self.seed.value(),
            fps=comfyui.LENGTHS[self.length.currentIndex()][1],
            motion=comfyui.MOTIONS[self.motion.currentIndex()][1],
        )

    def create(self):
        prompt, chosen, review = self.prompt(), self.settings(), self.review.isChecked()

        def work(stop, report):
            engine = self.engine
            report(1)
            status = engine.inspect()
            report(2)
            still = engine.still(status, prompt, *chosen["size"], chosen["seed"])
            if review:
                return status, still, None, None
            report(3)
            # Keep a finished picture even if the second stage fails.
            try:
                footage = engine.footage(status, still, chosen["seed"], chosen["fps"], chosen["motion"])
            except comfyui.ComfyError as error:
                return status, still, None, error
            return status, still, footage, None

        self.still = self.footage = None
        self.show_result()
        self.run("生成", work)

    def animate(self):
        still, chosen = self.still, self.settings()

        def work(stop, report):
            engine = self.engine
            report(1)
            status = engine.inspect()
            report(3)
            return (
                status,
                still,
                engine.footage(status, still, chosen["seed"], chosen["fps"], chosen["motion"]),
                None,
            )

        self.run("生成", work)

    def choose_image(self):
        filename, _ = QFileDialog.getOpenFileName(
            self,
            "動画にする画像を選ぶ",
            "",
            "画像 (*.png *.jpg *.jpeg *.webp *.bmp)",
            options=QFileDialog.Option.DontResolveSymlinks,
        )
        if not filename:
            return
        try:
            still = comfyui.load_still(filename, *self.settings()["size"])
        except comfyui.ComfyError as error:
            self.status.setText(str(error))
            return
        self.still, self.footage = still, None
        self.status.setText("選んだ画像の中央を切り抜いて使います。元のファイルは変更しません。")
        self.show_result()

    def save(self, item):
        video = isinstance(item, comfyui.Footage)
        ext = ".mp4" if video else ".png"
        filename, _ = QFileDialog.getSaveFileName(
            self,
            "動画を新しい MP4 に保存（元画像も同じ名前の PNG で残します）"
            if video
            else "画像を新しい PNG に保存",
            "",
            f"{ext[1:].upper()} (*{ext})",
            options=QFileDialog.Option.DontConfirmOverwrite | QFileDialog.Option.DontResolveSymlinks,
        )
        if not filename:
            return
        if not Path(filename).suffix:
            filename += ext
        place = self.editor.project, self.editor.frame, self.editor.lane, item, filename
        self.run("保存", lambda stop, report: comfyui.publish(self.engine, *place))
        self.status.setText("保存中…")

    def worker_done(self):
        job, self.job = self.job, None
        self.ticker.stop()
        job.wait()
        job.deleteLater()
        self.update_controls()
        if job.error:
            self.status.setText(
                str(job.error)
                if isinstance(job.error, comfyui.ComfyError)
                else "処理できませんでした。ComfyUI と保存先を確認してください。"
            )
        elif job.kind == "保存":
            place, selection = job.result
            if self.editor.edit(place, selection):
                self.editor.assets.setCurrentRow(
                    self.editor.project.tracks[selection[0]].clips[selection[1]].asset
                )
                self.editor.message("AI 映像素材を配置しました。利用条件は「クレジット」で確認してください")
            self.accept()
        else:
            status, self.still, self.footage, problem = job.result
            self.state.setText(status.notes())
            self.show_result()
            if problem:
                self.status.setText(f"画像はできましたが、動画にできませんでした。{problem}")
            elif self.footage:
                self.status.setText("できました。保存するまでファイルは残りません。")
            else:
                self.status.setText(
                    "画像を確認してください。違うときは「変える」で seed を変えて①をやり直すか、自分の画像に差し替えられます。"
                )

    def reject(self):
        if self.job:
            self.status.setText("中止しています…")
            self.engine.cancel()
        else:
            self.film.stop()
            super().reject()
