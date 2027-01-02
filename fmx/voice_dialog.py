"""Local talk generation. The window-modal dialog owns its worker until completion."""

import os
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from . import accent, export_path, voice_art, voice_filename, voice_start, voicevox
from .accent_dialog import AccentDialog
from .controls import button, combo, label, row
from .model import Credit, Speech
from .voice_preview import AudioPreview

TERMS = "https://voicevox.hiroshiba.jp/term/"
PREVIEW = "試聴音声を生成"
CONFIRM = (
    "生成した音声は「利用条件が未確認」で登録します。話者ごとの規約を確認したら、\n"
    "素材一覧で音声を選び「クレジット」の確認欄にチェックを入れてください。"
)


def initial_style(choices, previous):
    for i, choice in enumerate(choices):
        if (choice.uuid, choice.name, choice.key) == previous:
            return i
    for who in ("ずんだもん", "春日部つむぎ", choices[0].name):
        matches = [i for i, c in enumerate(choices) if c.name == who]
        if matches:
            return next(
                (i for i in matches if choices[i].style in ("ノーマル", "通常", "標準")), matches[0]
            )


class VoiceDialog(QDialog):
    def __init__(self, editor, worker, target=None):
        super().__init__(editor)
        self.editor, self.worker = editor, worker
        self.tuning = ""
        self.tuned_for = None
        self.accent_dialog = None
        self.target = target
        self.source = editor.project
        self.previous = None
        self.job = None
        self.preview = None
        self.close_after_preview = False
        self.setWindowTitle("VOICEVOX  •  ナレーション")
        self.resize(760, 620)
        layout = QVBoxLayout(self)
        layout.setSpacing(9)
        self.script = QPlainTextEdit()
        self.script.setAcceptDrops(False)
        self.script.viewport().setAcceptDrops(False)
        self.script.setObjectName("script")
        self.script.setPlaceholderText("読み上げる台本を入力してください")
        self.count = label("", "hint")
        self.script.setAccessibleName("読み上げる台本")
        self.script.setTabChangesFocus(True)
        self.script.setMinimumHeight(135)
        self.script.setStyleSheet("QPlainTextEdit {font-size: 16px; padding: 12px;}")
        self.load = button("話者を再取得", "loadSpeakers", self.fetch)
        self.styles = combo([], "voiceStyle")
        self.styles.setMinimumContentsLength(16)
        self.styles.setIconSize(QSize(40, 40))
        self.styles.setMaxVisibleItems(8)
        self.styles.setMinimumHeight(48)
        self.styles.setSizeAdjustPolicy(self.styles.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.portrait = button("", "voicePortrait", self.pick_style, "話者とスタイルを選択")
        self.portrait.setIconSize(QSize(96, 108))
        self.portrait.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.portrait.setFixedSize(112, 128)
        self.speaker_name = label("話者を選択", "voiceName")
        self.speaker_name.setWordWrap(True)
        self.speaker_style = label("画像がない場合も音声選択できます", "hint")
        self.speaker_style.setWordWrap(True)
        details = QVBoxLayout()
        details.addWidget(row(self.speaker_name, self.speaker_style, None))
        details.addWidget(self.styles)
        self.service = editor.voice_service
        self.settings = button("自動準備を設定", "voiceSettings", self.configure)
        details.addWidget(row(self.load, None, self.settings))
        selection = QHBoxLayout()
        selection.addWidget(self.portrait)
        selection.addLayout(details, 1)

        layout.addLayout(selection)
        self.choices = []
        self.attempted = set()
        self.fallback = voice_art.fallback_icon()
        self.preview_index = -2
        self.terms = QDialog(self)
        self.terms.setWindowTitle("VOICEVOX の利用条件と表記")
        legal = QVBoxLayout(self.terms)
        self.credit = QLineEdit()
        self.credit.setObjectName("credit")
        self.credit.setReadOnly(True)
        self.copy = button(
            "コピー", "copyVoice", lambda: QApplication.clipboard().setText(self.credit.text())
        )
        legal.addWidget(row(label("クレジット"), self.credit, self.copy))
        legal.addWidget(label("公開時は VOICEVOX の使用を明記し、各話者の利用規約も確認してください。"))
        legal.addWidget(label(CONFIRM, "confirmGuide"))
        for title, url in (
            ("ソフトウェア利用規約", TERMS),
            ("公式入手先・話者情報", "https://voicevox.hiroshiba.jp/"),
        ):
            link = label(f"{title}    {url}", "hint")
            link.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            legal.addWidget(
                row(
                    link,
                    None,
                    button("URL をコピー", "copyURL", lambda u=url: QApplication.clipboard().setText(u)),
                )
            )
        legal.addWidget(
            label(
                "接続先はこの PC の 127.0.0.1:50021 のみ。生成時に台本がエンジンに渡り、\nエンジン側のアクセスログに残る場合があります。",
                "hint",
            )
        )
        self.use_icon = QCheckBox("この画像の利用条件を確認し、ナレーションボタンに表示する")
        self.use_icon.toggled.connect(self.toggle_icon)
        legal.addWidget(self.use_icon)
        legal.addWidget(row(None, button("閉じる", "closeTerms", self.terms.accept)))
        self.status = label("公式版を確認中…", "voiceStatus")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.accent_button = button("アクセント編集", "accent", self.analyze)
        self.play_voice = button(
            "▷ 試聴再生", "playVoice", self.play_preview, "選んだ話者で台本を試聴（保存・配置なし）"
        )
        self.stop_voice = button("■ 停止", "stopVoice", self.stop_preview, "試聴の生成・再生を停止")
        layout.addWidget(
            row(
                label("台本", "panelTitle"),
                None,
                self.count,
                self.accent_button,
                self.play_voice,
                self.stop_voice,
            )
        )
        layout.addWidget(self.script, 1)
        caution = label(
            "台本と話者をプロジェクトに保存します。WAV 名とエンジンログにも残るため機密情報は入力しないでください。",
            "hint",
        )
        caution.setWordWrap(True)
        layout.addWidget(caution)
        self.rules = button("利用条件", "voiceTerms", self.terms.open)

        self.generate = button("生成して WAV を保存・配置", "generateVoice", self.create)
        if target is not None:
            c = self.source.tracks[target[0]].clips[target[1]]
            old = self.source.assets[c.asset].speech
            self.previous = (old.uuid, old.speaker, old.key)
            self.script.setPlainText(old.script)
            self.tuned_for = self.previous
            self.tuning = old.tuning
            self.setWindowTitle("ナレーションを再編集")
            self.generate.setText("変更を適用")
            summary = label(
                f"元の音声　{old.speaker} / {old.style}　{c.start} f　新しい WAV でこのクリップだけを更新します。",
                "hint",
            )
            summary.setWordWrap(True)
            layout.addWidget(summary)
        self.cancel = button("閉じる", "cancelVoice", self.reject)
        layout.addWidget(
            row(self.rules, label(f"{editor.frame} f", "hint"), None, self.cancel, self.generate)
        )
        for item in self.findChildren(QPushButton):
            item.setAutoDefault(False)
        self.setTabOrder(self.portrait, self.styles)
        self.setTabOrder(self.styles, self.load)
        self.setTabOrder(self.load, self.settings)
        self.setTabOrder(self.settings, self.script)
        self.setTabOrder(self.script, self.play_voice)
        self.setTabOrder(self.play_voice, self.stop_voice)
        self.setTabOrder(self.stop_voice, self.rules)
        self.setTabOrder(self.rules, self.cancel)
        self.setTabOrder(self.cancel, self.generate)
        self.styles.currentIndexChanged.connect(self.selection_changed)
        self.script.textChanged.connect(self.script_changed)
        self.update_controls()

    def open(self):
        super().open()
        if self.service.job:
            self.status.setText("公式エンジンを準備中…")
            self.styles.setPlaceholderText("起動待ち")
            self.update_controls()
        else:
            self.fetch()
        self.script.setFocus()

    def ready(self):
        self.update_controls()
        if self.service.error:
            self.styles.setPlaceholderText("未接続")
            self.status.setText(self.service.error)
        else:
            self.fetch()

    def configure(self):
        if self.service.approved:
            try:
                voice_start.save_setting(None)
            except voicevox.VoiceError as e:
                self.status.setText(str(e))
                return
            self.service.approved = None
            self.status.setText("自動準備を解除しました。起動中の音声処理は継続します。")
            self.update_controls()
            return
        if os.name != "nt":
            self.status.setText("自動準備は Windows 版で利用できます。")
            return
        filename, _ = QFileDialog.getOpenFileName(
            self,
            "確認済みの公式 VOICEVOX ENGINE を選択",
            "",
            "エンジン (run.exe)",
            options=QFileDialog.Option.DontResolveSymlinks,
        )
        if filename:
            self.engine = voicevox.Engine()
            self.run("実行ファイルを確認", lambda *_: voice_start.fingerprint(filename, self.engine))

    def approve(self, pair):
        if not self.editor.ask(
            "公式配布元から入手し、フォルダー全体を信頼できる場合のみ許可してください。"
            "署名や配布元は自動検証できません。今後、アプリ起動時に必要ならこのファイルを起動しますか？"
            f"\n{pair[0]}\nSHA-256  {pair[1]}"
        ):
            self.status.setText("登録を取り消しました。")
            return
        try:
            voice_start.save_setting(pair)
        except voicevox.VoiceError as e:
            self.status.setText(str(e))
            return
        self.service.approved = pair
        self.fetch()

    def toggle_icon(self, checked):
        self.editor.approved_art = self.art_key if checked else None
        self.sync_icon()

    def sync_icon(self):
        index = self.styles.currentIndex()
        choice = self.choices[index] if 0 <= index < len(self.choices) else None
        self.art_key = voice_art.button_key(choice)
        enabled = self.art_key is not None and self.art_key == self.editor.approved_art
        self.use_icon.blockSignals(True)
        self.use_icon.setChecked(enabled)
        self.use_icon.setEnabled(self.art_key is not None)
        self.use_icon.blockSignals(False)
        icon = QIcon(QPixmap.fromImage(choice.icon)) if enabled else self.editor.voice_symbol
        self.editor.voice_button.setIcon(icon)

    def pick_style(self):
        if self.styles.isEnabled():
            self.styles.setFocus()
            self.styles.showPopup()

    def update_controls(self):
        idle = self.job is None
        self.load.setEnabled(idle and self.preview is None and not self.service.job)
        self.settings.setEnabled(self.load.isEnabled())
        self.settings.setText("自動準備を解除" if self.service.approved else "自動準備を設定")
        self.script.setReadOnly(
            not idle and self.job.kind in ("音声を生成", "読みを解析", "アクセントを調整")
        )
        self.styles.setEnabled(idle and bool(self.styles.count()))
        self.portrait.setEnabled(self.styles.isEnabled())
        self.cancel.setText("閉じる" if idle else "中止")
        text = self.script.toPlainText()
        self.count.setText(f"{len(text)} / {voicevox.MAX_TEXT} 文字")
        data = self.styles.currentData()
        index = self.styles.currentIndex()
        # Update only on selection changes, not every script keystroke.
        if self.preview_index != index:
            self.preview_index = index
            self.sync_icon()
            choice = self.choices[index] if 0 <= index < len(self.choices) else None
            picture = QPixmap.fromImage(choice.portrait) if choice and choice.portrait else self.fallback
            self.portrait.setIcon(QIcon(picture))
            self.portrait.setAccessibleName("話者とスタイルを選択 " + self.styles.currentText())
            self.speaker_name.setText(choice.name if choice else "話者を選択")
            self.speaker_style.setText(choice.style if choice else "画像無しでも選択できます")
        self.credit.setText(f"VOICEVOX:{data[0]}" if data else "")
        self.copy.setEnabled(bool(data))
        self.rules.setEnabled(idle and self.preview is None)
        can_generate = idle and self.preview is None and bool(data) and voicevox.valid_script(text)
        self.generate.setEnabled(can_generate)
        self.play_voice.setEnabled(can_generate)
        self.accent_button.setEnabled(can_generate)
        self.accent_button.setText("アクセント編集済" if self.tuning else "アクセント編集")
        self.stop_voice.setEnabled(
            self.preview is not None
            or (not idle and self.job.kind == PREVIEW and not self.engine.stopped.is_set())
        )

    def run(self, kind, action):
        self.job = self.worker(kind, action)
        self.status.setText(kind + "中…")
        self.update_controls()
        if kind == "話者を取得":
            self.job.percent.connect(self.art_progress)
        self.job.finished.connect(self.worker_done)
        self.job.start()

    def art_progress(self, value):
        if self.job is not None and self.job.kind == "話者を取得":
            self.status.setText(f"話者画像を取得中… {value}%")

    def show_art_status(self):
        index = self.styles.currentIndex()
        if 0 <= index < len(self.choices):
            issue = self.choices[index].issue
            try:
                managed = self.editor.managed() is not None
            except (ValueError, OSError) as error:
                self.status.setText(str(error) + " 試聴のみできます。")
                return
            self.status.setText(
                f"{issue}。音声は選べます。「話者を再取得」で再試行できます。"
                if issue
                else (
                    "確定した WAV はプロジェクト内の assets/audio に保存されます。"
                    if managed
                    else "台本を入力し、生成ボタンから新しい WAV の保存先を指定してください。"
                )
            )

    def selection_changed(self):
        self.stop_preview()
        self.update_controls()
        index = self.styles.currentIndex()
        if self.job is not None or not 0 <= index < len(self.choices):
            return
        choice = self.choices[index]
        self.previous = self.editor.last_voice = (choice.uuid, choice.name, choice.key)
        if self.tuned_for != self.previous:
            self.tuning = ""
            self.update_controls()
        self.show_art_status()
        if choice.uuid is None or choice.key in self.attempted:
            return
        self.attempted.add(choice.key)
        self.engine = voicevox.Engine()
        self.run("選択した話者画像を取得", lambda stop, report: voice_art.selected_art(self.engine, choice))

    def fetch(self):
        if self.job is not None:
            return
        self.styles.setPlaceholderText("話者を取得中…")
        self.choices = []
        self.attempted.clear()
        self.styles.clear()
        self.engine = voicevox.Engine()

        def catalog(stop, report):
            self.service.prepare(self.engine)
            return voice_art.catalog(self.engine, report)

        self.run("話者を取得", catalog)
        if self.service.approved:
            self.status.setText("公式エンジンを準備して話者を取得中…")

    def analyze(self):
        engine = self.engine = voicevox.Engine()
        style = self.styles.currentData()[1]
        script = self.script.toPlainText()

        def query(*_):
            voice_start.verify(engine)
            return engine.analyze(script, style, strict=True)

        self.run("読みを解析", query)

    def apply_accent(self, d):
        if d.rows == d.defaults:
            self.tuning = ""
            self.update_controls()
            self.show_art_status()
            return
        base, old, rows = d.base, d.old, d.rows
        style = self.styles.currentData()[1]
        engine = self.engine = voicevox.Engine()

        def adjust(*_):
            voice_start.verify(engine)
            return accent.adjust(engine, style, base, old, rows)

        self.run("アクセントを調整", adjust)

    def script_changed(self):
        self.tuning = ""
        self.stop_preview()
        self.update_controls()

    def play_preview(self):
        data = self.styles.currentData()
        text = self.script.toPlainText()
        if self.job is not None or self.preview is not None or not data or not voicevox.valid_script(text):
            return
        self.engine = engine = voicevox.Engine()
        style_id = data[1]

        tuning = self.tuning

        def synthesize(stop, report):
            voice_start.verify(engine)
            return (
                engine.synthesize(text, style_id, tuning=tuning)
                if tuning
                else engine.synthesize(text, style_id)
            )

        self.run(PREVIEW, synthesize)

    def stop_preview(self):
        if self.job is not None and self.job.kind == PREVIEW:
            self.engine.cancel()
            self.status.setText("試聴音声の生成を停止中…")
            self.update_controls()
        if self.preview is not None:
            self.finish_preview(self.preview, "試聴を停止しました。")

    def finish_preview(self, preview, message):
        if self.preview is not preview:
            return  # A previously stopped player's queued signals do not own the dialog.
        self.preview = None
        preview.stop()
        self.status.setText(message)
        self.update_controls()

    def start_preview(self, wav):
        try:
            voicevox.duration(wav)
            preview = AudioPreview(self)
            self.preview = preview
            preview.finished.connect(lambda message, current=preview: self.finish_preview(current, message))
            self.status.setText("試聴中…")
            self.update_controls()
            preview.play(wav)
        except Exception:
            if self.preview is not None:
                self.finish_preview(
                    self.preview, "試聴を再生できませんでした。音声出力先を確認してください。"
                )
            else:
                self.status.setText("試聴を再生できませんでした。音声出力先を確認してください。")

    def create(self):
        if self.preview is not None:
            return
        guard = None
        try:
            area = self.editor.managed()
            if area is not None:
                folder = area.directory("assets/audio")
                owner = dict(area.dirs)["assets/audio"]
                path = voice_filename.suggest(
                    folder,
                    self.styles.currentData()[0],
                    self.script.toPlainText(),
                    self.editor.project.assets,
                )
                area.guard(path, owner)
                filename = str(path)

                def guard():
                    area.guard(path, owner)
            else:
                filename, _ = QFileDialog.getSaveFileName(
                    self,
                    "ナレーションを新しい WAV に保存",
                    str(
                        voice_filename.suggest(
                            export_path.initial_folder(),
                            self.styles.currentData()[0],
                            self.script.toPlainText(),
                            self.editor.project.assets,
                        )
                    ),
                    "WAV (*.wav)",
                    options=QFileDialog.Option.DontConfirmOverwrite
                    | QFileDialog.Option.DontResolveSymlinks,
                )
                if not filename:
                    return
                if not Path(filename).suffix:
                    filename += ".wav"
        except (OSError, ValueError) as error:
            self.status.setText(str(error))
            return
        self.engine = voicevox.Engine()
        args = (
            self.engine,
            self.editor.project,
            self.editor.frame if self.target is None else self.editor.current.start,
            self.editor.lane,
            self.script.toPlainText(),
            self.styles.currentData()[1],
            filename,
            Credit(notice=self.credit.text(), terms=TERMS, source="https://voicevox.hiroshiba.jp/"),
        )

        choice = self.choices[self.styles.currentIndex()]
        speech = Speech(
            self.script.toPlainText(), choice.name, choice.uuid, choice.style, choice.key, self.tuning
        )
        target = self.target
        if self.source is not self.editor.project:
            self.status.setText("編集中のプロジェクトが変わりました。開き直してください。")
            return

        def generate(stop, report):
            voice_start.verify(self.engine)
            return voicevox.generate(*args, guard=guard, speech=speech, target=target)

        self.run("音声を生成", generate)

    def worker_done(self):
        job, self.job = self.job, None
        job.wait()
        job.deleteLater()
        self.update_controls()
        if job.kind == PREVIEW:
            if self.engine.stopped.is_set() or self.editor.close_after_dialog or self.close_after_preview:
                self.status.setText("試聴を停止しました。")
                if self.close_after_preview or self.editor.close_after_dialog:
                    super().reject()
            elif job.error:
                self.status.setText(
                    str(job.error)
                    if isinstance(job.error, voicevox.VoiceError)
                    else "試聴音声の生成に失敗しました。VOICEVOX を確認してください。"
                )
            else:
                self.start_preview(job.result)
            return
        if job.error:
            if not self.choices:
                self.styles.setPlaceholderText("未取得 ・ 話者を再取得してください")
            message = (
                str(job.error)
                if isinstance(job.error, voicevox.VoiceError)
                else "処理できませんでした。VOICEVOX と保存先を確認してください。"
            )
            if message == voicevox.OFFLINE:
                message += " 起動後に「話者を再取得」を押してください。入手先は「利用条件」にあります。"
            self.status.setText(message)
        elif job.kind in ("読みを解析", "アクセントを調整"):
            if self.engine.stopped.is_set() or self.editor.close_after_dialog:
                self.status.setText("中止しました。")
                return
            self.show_art_status()
            if job.kind == "読みを解析":
                d = self.accent_dialog = AccentDialog(self, job.result, self.tuning)
                d.accepted.connect(lambda: self.apply_accent(d))
                d.finished.connect(d.deleteLater)
                d.open()
            else:
                self.tuning = job.result
                self.tuned_for = self.previous
                self.update_controls()
                self.status.setText("アクセントを適用しました。試聴して確認してください。")
        elif job.kind == "実行ファイルを確認":
            # GUI cancellation can arrive after hashing finished but before result delivery.
            if self.engine.stopped.is_set() or self.editor.close_after_dialog:
                self.status.setText("登録を中止しました。")
            else:
                self.approve(job.result)
        elif job.kind == "話者を取得":
            self.choices = job.result
            self.attempted.update(c.key for c in self.choices if c.prefetched)
            self.styles.blockSignals(True)
            voice_art.populate(self.styles, self.choices)
            self.styles.setCurrentIndex(
                initial_style(self.choices, self.previous or getattr(self.editor, "last_voice", None))
                if self.target is None
                else next(
                    (i for i, c in enumerate(self.choices) if (c.uuid, c.name, c.key) == self.previous), -1
                )
            )
            self.styles.blockSignals(False)
            self.preview_index = -2
            self.show_art_status()
            self.selection_changed()
            if self.styles.currentIndex() < 0:
                self.status.setText("元の話者を利用できません。変更先を選択してください。")
        elif job.kind == "選択した話者画像を取得":
            voice_art.update_icon(self.styles, self.choices, job.result)
            self.preview_index = -2
            self.update_controls()
            self.show_art_status()
        else:
            if self.editor.project is not self.source:
                self.status.setText("プロジェクトが変更されたため、新しい音声を配置しませんでした。")
                return
            place, selection = job.result
            if self.editor.edit(place, selection):
                self.editor.assets.setCurrentRow(len(self.editor.project.assets) - 1)
                self.editor.message(f"ナレーションを配置しました    クレジット   {self.credit.text()}")
            self.accept()

    def reject(self):
        if self.job is not None and self.job.kind == PREVIEW:
            self.close_after_preview = True
            self.stop_preview()
            return
        self.stop_preview()
        if self.job:
            self.status.setText("中止しています…")
            self.engine.cancel()
        else:
            super().reject()
