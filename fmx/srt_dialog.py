"""Review a local subtitle draft before committing it to the timeline or disk."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFileDialog, QPlainTextEdit, QPushButton, QTabBar, QVBoxLayout

from . import srt
from .controls import button, combo, label, row

FILTER = "SubRip 字幕 (*.srt)"


class SrtDialog(QDialog):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.project = editor.project
        self.clips = []
        self.draft = ""
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("SRT 字幕  •  FRAMATRIX")
        self.resize(650, 480)
        layout = QVBoxLayout(self)
        self.mode = QTabBar()
        self.mode.setObjectName("srtMode")
        self.mode.addTab("取り込み")
        self.mode.addTab("書き出し")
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
        layout.addWidget(self.view)
        self.commit = button("", "srtCommit", self.submit)
        layout.addWidget(row(None, button("閉じる", "srtClose", self.reject), self.commit))
        for action in self.findChildren(QPushButton):
            action.setAutoDefault(False)
        self.mode.currentChanged.connect(self.refresh)
        self.track.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def choose(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "字幕を取り込む", "", FILTER, options=QFileDialog.Option.DontResolveSymlinks
        )
        if not path:
            return
        self.clips = []
        self.filename.setText("")
        try:
            self.clips = srt.read(path, self.project)
            name = Path(path).name
            self.filename.setText(
                self.filename.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, 220)
            )
        except (ValueError, OSError) as error:
            self.refresh()
            self.summary.setText(str(error))
            return
        self.refresh()

    def refresh(self):
        importing = self.mode.currentIndex() == 0
        self.pick.setVisible(importing)
        self.filename.setVisible(importing)
        self.track.setVisible(not importing)
        self.commit.setText("新しい字幕トラックに追加" if importing else "SRT を新規保存")
        self.commit.setAccessibleName(self.commit.text())
        self.commit.setToolTip(self.commit.text())
        self.note.setText(
            "UTF-8（BOM 可） • 開始・終了を最も近いフレームに合わせ、最低1フレーム表示します。"
            "現在の動画より後の字幕は作品の長さを延ばします。"
            if importing
            else "表示中の字幕の時刻と本文を UTF-8（BOM 付き）で保存します。装飾・位置は含みません。既存ファイルは上書きしません。"
        )
        self.draft = ""
        try:
            clips = self.clips if importing else srt.visible(self.project, self.track.currentData())
            if importing and not clips:
                summary = "取り込み前の確認"
            else:
                self.draft, summary = srt.preview(clips, self.project.fps)
        except ValueError as error:
            summary = str(error)
        self.summary.setText(summary)
        self.view.setPlaceholderText(
            "SRT を選ぶと、追加する時刻と本文を確認できます。" if importing else ""
        )
        self.view.setPlainText(self.draft)
        self.commit.setEnabled(bool(self.draft))

    def submit(self):
        if not self.draft or self.project is not self.editor.project:
            self.summary.setText("編集中の作品を確認して開き直してください。")
            return
        if self.mode.currentIndex() == 0:
            if not self.editor.edit(lambda work: srt.insert(work, self.clips), (0, 0), self.clips[0].start):
                return
            self.editor.timeline.verticalScrollBar().setValue(0)
            self.editor.message(f"字幕 {len(self.clips)} 件を新しいトラックに追加しました")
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
