"""Shared character settings, independent of any template. Nothing is copied or uploaded."""

from PySide6.QtWidgets import QDialog, QFileDialog, QListWidget, QVBoxLayout

from . import characters
from .controls import button, label, row
from .story_dialog import ERRORS, JSON, NO_LINK, ProfileEditor, error_text, hint, paragraph


class CharacterDialog(QDialog):
    """Register and edit the session's characters once, then pick them in any template."""

    def __init__(self, host, editor, voices=(), choices=()):
        super().__init__(host)
        self.editor = editor
        self.voices, self.choices = tuple(voices), tuple(choices)
        self.profiles = editor.story_profiles
        self.setWindowTitle("キャラクター設定  •  FRAMATRIX")
        self.resize(720, 560)
        layout = QVBoxLayout(self)
        self.profile_list = QListWidget()
        self.profile_list.setObjectName("characterProfiles")
        layout.addWidget(
            row(
                label("登録済みキャラクター", "panelTitle"),
                None,
                button("JSONを開く", "characterOpenLibrary", self.open_library),
                button("別名JSON保存", "characterSaveLibrary", self.save_library),
            )
        )
        layout.addWidget(self.profile_list, 1)
        self.details = paragraph("characterDetails", read_only=True)
        self.details.setMaximumHeight(130)
        layout.addWidget(self.details)
        layout.addWidget(
            row(
                button("＋ 新規登録", "characterNew", lambda: self.edit_profile(False)),
                button("編集", "characterEdit", lambda: self.edit_profile(True)),
                button("登録を外す", "characterDelete", self.remove_profile),
                None,
                button("閉じる", "characterClose", self.accept),
            )
        )
        self.status = hint(
            "ここで登録したキャラは、漫画紹介や物語など各テンプレートの画面で選べます。"
            if self.voices
            else "話者は各テンプレートの画面で VOICEVOX を取得してから選べます。"
        )
        self.status.setObjectName("characterStatus")
        layout.addWidget(self.status)
        self.profile_list.currentRowChanged.connect(self.show_profile)
        self.refresh()

    def refresh(self):
        row_index = self.profile_list.currentRow()
        self.profile_list.clear()
        for p in self.profiles:
            voice = f"{p.voice.name} / {p.voice.style}" if p.voice else "話者なし"
            self.profile_list.addItem(f"{p.name}  ·  表情 {len(p.images)}  ·  {voice}")
        if self.profiles:
            self.profile_list.setCurrentRow(min(max(row_index, 0), len(self.profiles) - 1))
        else:
            self.details.clear()

    def show_profile(self, i):
        if not 0 <= i < len(self.profiles):
            self.details.clear()
            return
        p = self.profiles[i]
        lines = [f"性格・口調: {p.persona}", f"クレジット: {p.notice}"]
        lines.extend(f"{r.expression}: {r.path}" for r in p.images)
        self.details.setPlainText("\n".join(lines))

    def set_profiles(self, profiles):
        self.profiles = characters.validate_library(profiles)
        self.editor.story_profiles = self.profiles
        self.refresh()

    def edit_profile(self, existing):
        index = self.profile_list.currentRow()
        if existing and not 0 <= index < len(self.profiles):
            return
        if not existing and len(self.profiles) >= characters.MAX_PROFILES:
            self.status.setText("16人まで登録できます。")
            return
        dialog = ProfileEditor(self, self.profiles[index] if existing else None, self.voices, self.choices)
        if dialog.exec():
            self.set_profiles(characters.save_profile(self.profiles, dialog.result_profile))
            self.status.setText("登録しました。次回も使うには「別名JSON保存」で保存します。")
        dialog.deleteLater()

    def remove_profile(self):
        index = self.profile_list.currentRow()
        if 0 <= index < len(self.profiles):
            p = self.profiles[index]
            if self.editor.ask(f"{p.name} の登録を外しますか？画像・既存プロジェクトは変更しません。"):
                self.set_profiles(characters.delete_profile(self.profiles, p.id))
                self.status.setText("登録を外しました。")

    def open_library(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "キャラクターライブラリを選択", "", JSON, options=NO_LINK
        )
        if path:
            try:
                profiles = characters.load_library(path)
                if self.profiles and not self.editor.ask(
                    "登録一覧を読み込んだ一覧に切り替えますか？既存ファイルは変更しません。"
                ):
                    return
                self.set_profiles(profiles)
                self.status.setText("読み込みました。画像は生成前に照合します。")
            except ERRORS as error:
                self.status.setText(error_text(error))

    def save_library(self):
        path, _ = QFileDialog.getSaveFileName(
            self,
            "新規キャラクターライブラリJSON",
            "",
            JSON,
            options=NO_LINK | QFileDialog.Option.DontConfirmOverwrite,
        )
        if not path:
            return
        try:
            data = characters.library_bytes(self.profiles)
            characters.write_new(path if path.lower().endswith(".json") else path + ".json", data)
            self.status.setText("新しいJSONを保存しました。元ファイルは変更していません。")
        except ERRORS as error:
            self.status.setText(error_text(error))
