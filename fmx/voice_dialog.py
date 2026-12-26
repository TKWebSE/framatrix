"""Local talk generation. The window-modal dialog owns its worker until completion."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from . import voicevox
from .controls import button, combo, label, row
from .model import Credit

TERMS = "https://voicevox.hiroshiba.jp/term/"


class VoiceDialog(QDialog):
    def __init__(self, editor, worker):
        super().__init__(editor)
        self.editor, self.worker = editor, worker
        self.job = None
        self.setWindowTitle("VOICEVOX  •  ナレーション")
        self.resize(550, 510)
        layout = QVBoxLayout(self)
        layout.setSpacing(9)
        self.script = QPlainTextEdit()
        self.script.setAcceptDrops(False)
        self.script.viewport().setAcceptDrops(False)
        self.script.setObjectName("script")
        self.script.setPlaceholderText("読み上げる台本を入力してください")
        self.count = label("", "hint")
        layout.addWidget(row(label("台本", "panelTitle"), None, self.count))
        layout.addWidget(self.script)
        self.load = button("話者を取得", "loadSpeakers", self.fetch)
        self.styles = combo([], "voiceStyle")
        self.styles.setMinimumContentsLength(16)
        self.styles.setSizeAdjustPolicy(self.styles.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        layout.addWidget(row(label("話者 / スタイル"), self.styles, None, self.load))
        self.credit = QLineEdit()
        self.credit.setObjectName("credit")
        self.credit.setReadOnly(True)
        self.copy = button(
            "コピー", "copyVoice", lambda: QApplication.clipboard().setText(self.credit.text())
        )
        layout.addWidget(row(label("クレジット"), self.credit, self.copy))
        layout.addWidget(label("公開時は VOICEVOX の使用を明記し、各話者の利用規約も確認してください。"))
        for title, url in (
            ("ソフトウェア利用規約", TERMS),
            ("公式入手先・話者情報", "https://voicevox.hiroshiba.jp/"),
        ):
            link = label(f"{title}    {url}", "hint")
            link.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(
                row(
                    link,
                    None,
                    button("URL をコピー", "copyURL", lambda u=url: QApplication.clipboard().setText(u)),
                )
            )
        layout.addWidget(
            label(
                "接続先はこの PC の 127.0.0.1:50021 のみ。生成時に台本がエンジンに渡り、\nエンジン側のアクセスログに残る場合があります。",
                "hint",
            )
        )
        self.status = label("公式版を起動し「話者を取得」を押してください。", "voiceStatus")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.generate = button("生成して WAV を保存・配置", "generateVoice", self.create)
        self.cancel = button("閉じる", "cancelVoice", self.reject)
        layout.addWidget(
            row(label(f"再生位置   {editor.frame} f", "hint"), None, self.cancel, self.generate)
        )
        for item in self.findChildren(QPushButton):
            item.setAutoDefault(False)
        self.styles.currentIndexChanged.connect(self.update_controls)
        self.script.textChanged.connect(self.update_controls)
        self.update_controls()

    def update_controls(self):
        idle = self.job is None
        self.load.setEnabled(idle)
        self.script.setReadOnly(not idle)
        self.styles.setEnabled(idle and bool(self.styles.count()))
        self.cancel.setText("閉じる" if idle else "中止")
        text = self.script.toPlainText()
        self.count.setText(f"{len(text)} / {voicevox.MAX_TEXT} 文字")
        data = self.styles.currentData()
        self.credit.setText(f"VOICEVOX:{data[0]}" if data else "")
        self.copy.setEnabled(bool(data))
        self.generate.setEnabled(idle and bool(data) and voicevox.valid_script(text))

    def run(self, kind, action):
        self.job = self.worker(kind, action)
        self.status.setText(kind + "中…")
        self.update_controls()
        self.job.finished.connect(self.worker_done)
        self.job.start()

    def fetch(self):
        self.styles.clear()
        self.engine = voicevox.Engine()
        self.run("話者を取得", lambda stop, report: self.engine.speakers())

    def create(self):
        filename, _ = QFileDialog.getSaveFileName(
            self,
            "ナレーションを新しい WAV に保存",
            "",
            "WAV (*.wav)",
            options=QFileDialog.Option.DontConfirmOverwrite | QFileDialog.Option.DontResolveSymlinks,
        )
        if not filename:
            return
        if not Path(filename).suffix:
            filename += ".wav"
        self.engine = voicevox.Engine()
        args = (
            self.engine,
            self.editor.project,
            self.editor.frame,
            self.editor.lane,
            self.script.toPlainText(),
            self.styles.currentData()[1],
            filename,
            Credit(notice=self.credit.text(), terms=TERMS, source="https://voicevox.hiroshiba.jp/"),
        )
        self.run("音声を生成", lambda stop, report: voicevox.generate(*args))

    def worker_done(self):
        job, self.job = self.job, None
        job.wait()
        job.deleteLater()
        self.update_controls()
        if job.error:
            self.status.setText(
                str(job.error)
                if isinstance(job.error, voicevox.VoiceError)
                else "処理できませんでした。VOICEVOX と保存先を確認してください。"
            )
        elif job.kind == "話者を取得":
            for who, style, key in job.result:
                self.styles.addItem(f"{who}  /  {style}", (who, key))
            self.status.setText("話者を選んで、生成ボタンから新しい WAV の保存先を指定してください。")
        else:
            place, selection = job.result
            if self.editor.edit(place, selection):
                self.editor.assets.setCurrentRow(len(self.editor.project.assets) - 1)
                self.editor.message(f"ナレーションを配置しました    クレジット   {self.credit.text()}")
            self.accept()

    def reject(self):
        if self.job:
            self.status.setText("中止しています…")
            self.engine.cancel()
        else:
            super().reject()
