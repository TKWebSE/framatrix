"""Review a local subtitle draft before committing it to the timeline or disk."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFileDialog, QPlainTextEdit, QPushButton, QTabBar, QVBoxLayout

from . import srt, transcribe
from .controls import button, combo, label, row
from .drop_files import FileDrop

FILTER = "SubRip 字幕 (*.srt)"
IMPORT, EXPORT, AUTO = range(3)


class SrtDialog(QDialog):
    def __init__(self, editor, worker=None):
        super().__init__(editor)
        self.editor = editor
        self.worker = worker
        self.job = None
        self.project = editor.project
        self.clips = []
        self.heard = []  # Clips made by the last transcription.
        self.draft = ""
        self.model = getattr(editor, "whisper_model", None) or transcribe.default_model()
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("SRT 字幕  •  FRAMATRIX")
        self.resize(650, 480)
        layout = QVBoxLayout(self)
        self.mode = QTabBar()
        self.mode.setObjectName("srtMode")
        self.mode.addTab("取り込み")
        self.mode.addTab("書き出し")
        self.mode.addTab("自動文字起こし")
        self.mode.setExpanding(False)
        self.mode.setAccessibleName("字幕の操作")
        self.pick = button("SRT を選択", "srtPick", self.choose)
        self.filename = label("", "hint")
        self.filename.setMaximumWidth(220)
        self.track = combo(["すべての字幕トラック"], "srtTrack")
        self.track.setAccessibleName("書き出す字幕トラック")
        for i, track in enumerate(self.project.tracks):
            if track.kind == "subtitle" and not track.muted:
                self.track.addItem(f"{i + 1}　{track.name}", i)
        layout.addWidget(
            row(label("SRT 字幕", "panelTitle"), self.mode, self.pick, self.filename, self.track, None)
        )
        # Automatic transcription: what to listen to, the model and the language.
        self.source = combo([], "srtSource")
        self.source.setAccessibleName("文字起こしする音声")
        lane, index = editor.lane, editor.index
        tracks = self.project.tracks
        if 0 <= lane < len(tracks) and 0 <= index < len(tracks[lane].clips):
            self.source.addItem("選択中のクリップ", (lane, index))
        if 0 <= lane < len(tracks):
            self.source.addItem(f"選択中のトラック全体（{tracks[lane].name}）", (lane, -1))
        self.language = combo([], "srtLanguage")
        self.language.setAccessibleName("話している言語")
        for key, title in transcribe.LANGUAGES.items():
            self.language.addItem(title, key)
        self.choose_model = button("モデルを選択", "srtModel", self.pick_model)
        self.model_name = label("", "hint")
        self.model_name.setMaximumWidth(200)
        self.start = button("文字起こしを開始", "srtTranscribe", self.listen)
        self.auto = row(self.source, self.language, self.choose_model, self.model_name, None, self.start)
        layout.addWidget(self.auto)
        self.note = label("", "hint")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.summary = label("", "clock")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.view = QPlainTextEdit()
        self.view.setObjectName("srtPreview")
        self.view.setAccessibleName("字幕の下書き")
        self.view.setReadOnly(True)
        self.view.setAcceptDrops(False)
        self.view.viewport().setAcceptDrops(False)
        self.file_drop = FileDrop(self.pick, {".srt"}, self.load_srt, self.summary.setText)
        layout.addWidget(self.view)
        self.close_button = button("閉じる", "srtClose", self.reject)
        self.commit = button("", "srtCommit", self.submit)
        layout.addWidget(row(None, self.close_button, self.commit))
        for action in self.findChildren(QPushButton):
            action.setAutoDefault(False)
        self.mode.currentChanged.connect(self.refresh)
        self.track.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def choose(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "字幕を取り込む", "", FILTER, options=QFileDialog.Option.DontResolveSymlinks
        )
        if path:
            self.load_srt(path)

    def load_srt(self, path):
        if self.job or self.mode.currentIndex() != IMPORT:
            return False
        try:
            self.clips = srt.read(path, self.project)
            name = Path(path).name
            self.filename.setText(
                self.filename.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, 220)
            )
        except (ValueError, OSError) as error:
            self.refresh()
            self.summary.setText(str(error))
            return False
        self.refresh()

    def pick_model(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "whisper.cpp のモデルを選ぶ",
            str(Path(self.model).parent) if self.model else "",
            "whisper.cpp モデル (*.bin)",
            options=QFileDialog.Option.DontResolveSymlinks,
        )
        if not path:
            return
        try:
            self.model = str(transcribe.check_model(path))
        except (ValueError, OSError) as error:
            self.refresh()
            self.summary.setText(str(error))
            return
        self.editor.whisper_model = self.model
        self.refresh()

    def listen(self):
        data = self.source.currentData()
        if self.job or not self.model or data is None or self.worker is None:
            return
        lane, index = data
        language = self.language.currentData()
        model, project = self.model, self.project

        def action(stop, report):
            return transcribe.transcribe(project, lane, index, model, language, stop, report)

        self.heard = []
        self.job = self.worker("文字起こし", action)
        self.job.percent.connect(self.progress)
        self.job.finished.connect(self.heard_back)
        self.job.start()
        self.refresh()
        self.summary.setText("文字起こし中…  音声の長さとモデルにより数分かかります。")

    def progress(self, value):
        if self.job is not None and not self.job.stop.is_set():
            self.summary.setText(f"文字起こし中… {value}%")

    def heard_back(self):
        job, self.job = self.job, None
        job.wait()
        job.deleteLater()
        if job.stop.is_set():
            super().reject()
            return
        error = job.error
        if error is None:
            self.heard = job.result
        self.refresh()
        if error is not None:
            self.summary.setText(str(error))

    def refresh(self):
        mode = self.mode.currentIndex()
        busy = self.job is not None
        self.mode.setEnabled(not busy)
        self.pick.setVisible(mode == IMPORT)
        self.filename.setVisible(mode == IMPORT)
        self.track.setVisible(mode == EXPORT)
        self.auto.setVisible(mode == AUTO)
        if self.model:
            name = Path(self.model).name
            self.model_name.setText(
                self.model_name.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, 200)
            )
            self.model_name.setToolTip(self.model)
        else:
            self.model_name.setText("モデル未選択")
        for widget in (self.source, self.language, self.choose_model):
            widget.setEnabled(not busy)
        self.start.setEnabled(not busy and bool(self.model) and self.source.count() > 0)
        self.close_button.setText("中止" if busy else "閉じる")
        self.commit.setText("SRT を新規保存" if mode == EXPORT else "新しい字幕トラックに追加")
        self.commit.setAccessibleName(self.commit.text())
        self.commit.setToolTip(self.commit.text())
        if mode == AUTO and not self.source.count():
            note = "先にタイムラインで音声のあるクリップかトラックを選んでから開いてください。"
        else:
            note = {
                IMPORT: "UTF-8（BOM 可） • 開始・終了を最も近いフレームに合わせ、最低1フレーム表示します。"
                "現在の動画より後の字幕は作品の長さを延ばします。",
                EXPORT: "表示中の字幕の時刻と本文を UTF-8（BOM 付き）で保存します。装飾・位置は含みません。"
                "既存ファイルは上書きしません。",
                AUTO: "この PC の whisper.cpp（whisper-cli）とモデルで、音声を字幕の下書きにします。"
                "音声は外部に送りません。結果を確認してから追加してください。",
            }[mode]
        if mode == AUTO and not self.model:
            note += "whisper.cpp とモデルの入れ方は docs/AUTO_SUBTITLES.md にあります。"
        self.note.setText(note)
        self.draft = ""
        try:
            if mode == EXPORT:
                self.draft, summary = srt.preview(
                    srt.visible(self.project, self.track.currentData()), self.project.fps
                )
            else:
                clips = self.clips if mode == IMPORT else self.heard
                if clips:
                    self.draft, summary = srt.preview(clips, self.project.fps)
                else:
                    summary = "取り込み前の確認" if mode == IMPORT else "文字起こし前の確認"
        except ValueError as error:
            summary = str(error)
        self.summary.setText(summary)
        self.view.setPlaceholderText(
            {
                IMPORT: "SRT を選ぶと、追加する時刻と本文を確認できます。",
                EXPORT: "",
                AUTO: "文字起こしが終わると、追加する時刻と本文を確認できます。",
            }[mode]
        )
        self.view.setPlainText(self.draft)
        self.commit.setEnabled(bool(self.draft) and not busy)

    def submit(self):
        if not self.draft or self.job or self.project is not self.editor.project:
            self.summary.setText("編集中の作品を確認して開き直してください。")
            return
        mode = self.mode.currentIndex()
        if mode in (IMPORT, AUTO):
            clips, name = (self.clips, "SRT 字幕") if mode == IMPORT else (self.heard, "自動字幕")
            if not self.editor.edit(lambda work: srt.insert(work, clips, name), (0, 0), clips[0].start):
                return
            self.editor.timeline.verticalScrollBar().setValue(0)
            self.editor.message(f"字幕 {len(clips)} 件を新しいトラックに追加しました")
        else:
            name, _ = QFileDialog.getSaveFileName(
                self,
                "SRT を新規保存",
                "",
                FILTER,
                options=QFileDialog.Option.DontConfirmOverwrite | QFileDialog.Option.DontResolveSymlinks,
            )
            if not name:
                return
            path = Path(name if Path(name).suffix else name + ".srt")
            try:
                srt.write(self.project, path, self.draft)
            except FileExistsError:
                self.summary.setText("同名のファイルがあります。別の名前で保存してください。")
                return
            except (ValueError, OSError) as error:
                self.summary.setText(str(error))
                return
            self.editor.message(f"SRT を保存しました    {path}")
        self.accept()

    def reject(self):
        if self.job:
            self.job.stop.set()
            self.summary.setText("中止しています…")
            return
        super().reject()
