"""Generic character library and short-story interface. No remote AI or image retrieval."""

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import auto_layout, characters, export_path, story, voice_art, voice_start, voicevox
from .controls import button, combo, label, row
from .drop_files import FileDrop
from .manga_dialog import FORMATS
from .model import require

PICK = "画像 (*.png *.jpg *.jpeg *.webp *.bmp)"
JSON = "JSON (*.json)"
NO_LINK = QFileDialog.Option.DontResolveSymlinks
ERRORS = (ValueError, OSError, RuntimeError, voicevox.VoiceError)


def field(name, text="", limit=100):
    item = QLineEdit(text)
    item.setObjectName(name)
    item.setMaxLength(limit)
    item.setAcceptDrops(False)
    return item


def paragraph(name, text="", read_only=False):
    item = QPlainTextEdit(text)
    item.setObjectName(name)
    item.setReadOnly(read_only)
    item.setTabChangesFocus(True)
    item.setAcceptDrops(False)
    item.viewport().setAcceptDrops(False)
    return item


def hint(text):
    item = label(text, "hint")
    item.setWordWrap(True)
    return item


def checkbox(text, name, checked=False):
    item = QCheckBox(text)
    item.setObjectName(name)
    item.setChecked(checked)
    return item


def review_image(path):
    with characters.image_snapshot(path) as (local, digest, snapshot):
        reader = QImageReader(str(snapshot), FORMATS[local.suffix.lower()])
        reader.setAutoDetectImageFormat(False)
        reader.setAutoTransform(True)
        size = reader.size()
        width, height = size.width(), size.height()
        require(
            0 < width <= 16384 and 0 < height <= 16384 and width * height <= 40_000_000,
            "画像形式と解像度を確認してください。",
        )
        if width > 360 or height > 640:
            scaled = size.scaled(360, 640, Qt.AspectRatioMode.KeepAspectRatio)
            scaled.setWidth(max(1, scaled.width()))
            scaled.setHeight(max(1, scaled.height()))
            reader.setScaledSize(scaled)
        image = reader.read()
        require(not image.isNull(), "画像を読み込めません。")
    require(characters.storage.image_digest(local) == digest, "画像が読み込み中に変更されました。")
    return str(local), image, digest


def pick_image(parent, expression, path=None):
    if path is None:
        path, _ = QFileDialog.getOpenFileName(
            parent, "利用が許可されたローカル画像を選択", "", PICK, options=NO_LINK
        )
    if not path:
        return None
    local, image, digest = review_image(path)
    return characters.ImageRef(expression, local, digest), image


def error_text(error):
    return (
        str(error)
        if isinstance(error, (ValueError, voicevox.VoiceError))
        else "処理できませんでした。ファイルを確認してください。"
    )


def finish_buttons(dialog, layout, save, name):
    layout.addWidget(
        row(None, button("キャンセル", "cancel" + name, dialog.reject), button("確定", "save" + name, save))
    )
    for item in dialog.findChildren(QPushButton):
        item.setAutoDefault(False)


class ProfileEditor(QDialog):
    def __init__(self, parent, profile, voices, choices=()):
        super().__init__(parent)
        self.setWindowTitle("キャラクターの登録・編集")
        self.resize(720, 575)
        self.profile, self.result_profile = profile, None
        self.images = list(profile.images) if profile else []
        self.name = field("characterName", profile.name if profile else "", 40)
        self.persona = paragraph("characterPersona", profile.persona if profile else "")
        self.persona.setMaximumHeight(95)
        self.notice = paragraph("characterNotice", profile.notice if profile else "")
        self.notice.setMaximumHeight(78)
        self.notice_value = self.notice.toPlainText()
        self.voice = combo([], "characterVoice")
        self.voice.addItem("未設定（無音用）", None)
        self.voice.setIconSize(QSize(36, 36))
        self.voice.setMinimumHeight(44)
        fallback = QIcon(voice_art.fallback_icon())
        icons = {choice.key: QIcon(QPixmap.fromImage(choice.icon)) for choice in choices if choice.icon}
        for who, style, key in voices:
            self.voice.addItem(
                icons.get(key, fallback), f"{who} / {style}", characters.Voice(who, style, key)
            )
        if profile and profile.voice is not None:
            found = self.voice.findData(profile.voice)
            if found < 0:
                self.voice.addItem(
                    fallback, f"{profile.voice.name} / {profile.voice.style}（未確認）", profile.voice
                )
                found = self.voice.count() - 1
            self.voice.setCurrentIndex(found)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.addRow("名前", self.name)
        form.addRow("性格・口調・設定", self.persona)
        form.addRow("画像クレジット", self.notice)
        form.addRow("VOICEVOX話者", self.voice)
        layout.addLayout(form)
        self.images_list = QListWidget()
        self.images_list.setObjectName("characterImages")
        self.variant = field("characterExpression", "", 30)
        self.variant.setPlaceholderText("表情名（例: 笑顔）")
        self.thumb = label("プレビュー", "hint")
        self.thumb.setFixedSize(90, 100)
        imgs = QHBoxLayout()
        imgs.addWidget(self.images_list, 1)
        imgs.addWidget(self.thumb)
        layout.addLayout(imgs, 1)
        layout.addWidget(
            row(
                button("標準画像を選択", "characterBaseImage", lambda: self.choose("標準")),
                self.variant,
                button(
                    "表情を追加・差替",
                    "characterVariantImage",
                    lambda: self.choose(self.variant.text().strip()),
                ),
                button("選択画像を確認", "characterReviewImage", self.review_image),
                button("表情を外す", "characterRemoveVariant", self.remove),
            )
        )
        # An earlier confirmation stays recorded only while the images and the credit text
        # stay the same. Adding an image never asks for a checkbox; it records "unconfirmed".
        self.rights = bool(profile and profile.confirmed)
        self.notice.textChanged.connect(self.notice_changed)
        layout.addWidget(hint("画像はコピーせず、元のローカルパスとSHA-256を記録。標準＋3表情まで。"))
        self.status = hint("")
        layout.addWidget(self.status)
        self.base_drop = FileDrop(
            self.findChild(QPushButton, "characterBaseImage"),
            FORMATS,
            lambda p: self.choose("標準", p),
            self.status.setText,
        )
        self.variant_drop = FileDrop(
            self.findChild(QPushButton, "characterVariantImage"),
            FORMATS,
            lambda p: self.choose(self.variant.text().strip(), p),
            self.status.setText,
        )
        finish_buttons(self, layout, self.save, "Character")
        self.refresh()

    def notice_changed(self):
        text = self.notice.toPlainText()
        if text != self.notice_value:
            self.rights = False
            self.notice_value = text

    def refresh(self):
        self.images_list.clear()
        for ref in self.images:
            self.images_list.addItem(f"{ref.expression} | {ref.path} | SHA-256 {ref.digest[:12]}…")

    def choose(self, expression, path=None):
        try:
            characters.plain(expression, 30)
            require(expression == "標準" or self.images, "まず標準画像を選んでください。")
            index = next((i for i, ref in enumerate(self.images) if ref.expression == expression), None)
            require(index is not None or len(self.images) < characters.MAX_VARIANTS, "合計4表情までです。")
            result = pick_image(self, expression, path)
            if result is None:
                return
            ref, image = result
            if index is None:
                self.images.append(ref)
            else:
                self.images[index] = ref
            self.rights = False
            self.thumb.setPixmap(QPixmap.fromImage(image).scaledToHeight(96))
            self.refresh()
        except ERRORS as error:
            self.status.setText(error_text(error))
            return False

    def review_image(self):
        index = self.images_list.currentRow()
        if not 0 <= index < len(self.images):
            self.status.setText("確認する画像を選んでください。")
            return
        ref = self.images[index]
        try:
            path, image, digest = review_image(ref.path)
            require(path == ref.path and digest == ref.digest, "画像が変更されました。選び直してください。")
            self.thumb.setPixmap(QPixmap.fromImage(image).scaledToHeight(96))
            self.status.setText("登録時の画像と一致しました。")
        except ERRORS as error:
            self.rights = False
            self.status.setText(error_text(error))

    def remove(self):
        i = self.images_list.currentRow()
        if i <= 0:
            self.status.setText("標準画像は削除できません。選び直してください。")
            return
        self.images.pop(i)
        self.rights = False
        self.thumb.setText("プレビュー")
        self.refresh()

    def save(self):
        profile = characters.Character(
            self.profile.id if self.profile else characters.identifier(),
            self.name.text().strip(),
            self.persona.toPlainText().strip(),
            tuple(self.images),
            self.rights,
            self.notice.toPlainText(),
            self.voice.currentData(),
        )
        try:
            characters.save_profile(self.parent().profiles, profile)
        except ERRORS as error:
            self.status.setText(error_text(error))
            return
        self.result_profile = profile
        self.accept()


class SceneEditor(QDialog):
    def __init__(self, parent, current):
        super().__init__(parent)
        self.setWindowTitle("場面を編集")
        self.resize(690, 510)
        self.result_scene = None
        self.background = current.background if current else None
        self.actor = combo([], "storyActor")
        self.companion = combo([], "storyCompanion")
        self.companion.addItem("なし", None)
        for p in parent.profiles:
            self.actor.addItem(p.name, p.id)
            self.companion.addItem(p.name, p.id)
        self.expression = combo([], "storyExpression")
        self.actor.currentIndexChanged.connect(self.expressions)
        if current:
            self.actor.setCurrentIndex(self.actor.findData(current.speaker_id))
            self.companion.setCurrentIndex(self.companion.findData(current.companion_id))
        self.expressions()
        if current:
            self.expression.setCurrentIndex(self.expression.findData(current.expression))
        self.seconds = QSpinBox()
        self.seconds.lineEdit().setAcceptDrops(False)
        self.seconds.setObjectName("storySeconds")
        self.seconds.setRange(2, 20)
        self.seconds.setValue(current.seconds if current else 7)
        self.seconds.setSuffix(" 秒")
        self.line = paragraph("storyLine", current.line if current else "")
        self.bg_name = hint(self.background.path if self.background else "背景色のみ")
        self.bg_confirmed = bool(current and current.background_confirmed)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.addRow("話すキャラ", self.actor)
        form.addRow("表情", self.expression)
        form.addRow("同席キャラ（標準表情、発話なし）", self.companion)
        form.addRow("秒数（2〜20秒）", self.seconds)
        layout.addLayout(form)
        layout.addWidget(
            row(
                label("背景"),
                None,
                button("画像を選択", "storyBackground", self.choose_bg),
                button("背景を外す", "storyRemoveBackground", self.clear_bg),
            )
        )
        layout.addWidget(self.bg_name)
        layout.addWidget(label("セリフ（1〜100文字）"))
        layout.addWidget(self.line, 1)
        self.status = hint("")
        layout.addWidget(self.status)
        self.bg_drop = FileDrop(
            self.findChild(QPushButton, "storyBackground"),
            FORMATS,
            self.set_background,
            self.status.setText,
        )
        finish_buttons(self, layout, self.save, "StoryScene")

    def expressions(self):
        self.expression.clear()
        p = next((p for p in self.parent().profiles if p.id == self.actor.currentData()), None)
        if p:
            for ref in p.images:
                self.expression.addItem(ref.expression, ref.expression)

    def choose_bg(self):
        self.set_background(None)

    def set_background(self, path):
        try:
            picked = pick_image(self, "背景", path)
            if picked:
                self.background, _ = picked
                self.bg_name.setText(self.background.path)
                self.bg_confirmed = False
        except ERRORS as error:
            self.status.setText(error_text(error))
            return False

    def clear_bg(self):
        self.background = None
        self.bg_name.setText("背景色のみ")
        self.bg_confirmed = False

    def save(self):
        scene = story.Scene(
            self.actor.currentData(),
            self.expression.currentData(),
            self.line.toPlainText(),
            self.seconds.value(),
            self.companion.currentData(),
            self.background,
            self.bg_confirmed,
        )
        try:
            story.check_draft(story.Draft("場面", "", (scene,)), self.parent().profiles)
        except ERRORS as error:
            self.status.setText(error_text(error))
            return
        self.result_scene = scene
        self.accept()


class StoryDialog(QDialog):
    def __init__(self, editor, worker):
        super().__init__(editor)
        self.editor, self.worker = editor, worker
        self.job = self.result_project = self.template_switch = None
        self.profiles = editor.story_profiles
        self.voices, self.scenes = (), ()
        self.voice_choices = ()
        self.voice_ready = False
        self.voice_opened = False
        self.close_after_catalog = False
        self.setWindowTitle("自動生成モード  •  物語（短編）")
        self.resize(950, 710)
        layout = QVBoxLayout(self)
        self.form = QWidget()
        content = QVBoxLayout(self.form)
        content.setContentsMargins(0, 0, 0, 0)
        self.template = combo(["漫画紹介（約60秒）", "物語（短編）"], "storyTemplate")
        self.direction = auto_layout.direction_combo(combo, "storyDirection")
        self.template.setCurrentIndex(1)
        content.addWidget(
            row(
                label("自動生成モード", "logo"),
                None,
                label("テンプレート"),
                self.template,
                label("動画の向き"),
                self.direction,
                button("プリセット…", "storyPresets", self.open_presets),
            )
        )
        content.addWidget(hint("キャラクター素材を固定して使用。AI台本自動生成・画像生成は未接続です。"))
        self.tabs = QTabWidget()
        self.tabs.setObjectName("storyTabs")
        self.tabs.addTab(self.library_panel(), "キャラクターライブラリ")
        self.tabs.addTab(self.story_panel(), "物語・台本")
        content.addWidget(self.tabs)
        self.tabs.setCurrentIndex(1 if self.profiles else 0)
        layout.addWidget(self.form, 1)
        self.status = hint("")
        self.status.setObjectName("storyStatus")
        self.progress = QProgressBar()
        self.progress.setFixedWidth(110)
        self.cancel = button("閉じる", "cancelStory", self.reject)
        self.generate = button("保存先を選んで生成", "generateStory", self.create)
        footer = row(self.status, self.progress, self.cancel, self.generate)
        footer.layout().setStretch(0, 1)
        layout.addWidget(footer)
        self.template.currentIndexChanged.connect(self.switch_template)
        self.title.textChanged.connect(self.update_controls)
        self.theme.textChanged.connect(self.update_controls)
        self.silent.toggled.connect(self.update_controls)
        for item in self.findChildren(QPushButton):
            item.setAutoDefault(False)
        self.refresh()

    def library_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.profile_list = QListWidget()
        self.profile_list.setObjectName("storyProfiles")
        layout.addWidget(
            row(
                label("登録済みキャラクター", "panelTitle"),
                None,
                button("JSONを開く", "openCharacterLibrary", self.open_library),
                button("別名JSON保存", "saveCharacterLibrary", self.save_library),
            )
        )
        layout.addWidget(self.profile_list, 1)
        self.profile_details = paragraph("storyCharacterDetails", read_only=True)
        self.profile_details.setMaximumHeight(150)
        layout.addWidget(self.profile_details)
        self.profile_list.currentRowChanged.connect(self.show_profile)
        layout.addWidget(
            row(
                button("＋ 新規登録", "newStoryCharacter", lambda: self.edit_profile(False)),
                button("編集", "editStoryCharacter", lambda: self.edit_profile(True)),
                button("登録を外す", "deleteStoryCharacter", self.remove_profile),
                None,
                button("公式VOICEVOX話者を再取得", "storyLoadVoices", self.fetch_voices),
            )
        )
        self.voice_status = hint("話者を取得する準備中…")
        self.voice_status.setAccessibleName("話者取得状況")
        layout.addWidget(self.voice_status)
        layout.addWidget(
            hint(
                "固定IDで管理。登録はこのアプリ中に保持、別名保存すると次回も再利用できます。"
                "登録を外しても画像・以前のJSON・既存プロジェクトは削除しません。"
            )
        )
        return panel

    def story_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.title = field("storyTitle", "短い物語", 40)
        self.theme = field("storyTheme", "", 200)
        form = QFormLayout()
        form.addRow("題名", self.title)
        form.addRow("テーマ", self.theme)
        layout.addLayout(form)
        layout.addWidget(
            row(
                label("場面（1〜6件）", "panelTitle"),
                None,
                button("台本JSONを開く", "openStoryScript", self.open_script),
                button("台本JSON保存", "saveStoryScript", self.save_script),
                button("AI用プロンプト", "storyPrompt", self.prompt),
            )
        )
        self.scene_list = QListWidget()
        self.scene_list.setObjectName("storyScenes")
        layout.addWidget(self.scene_list, 1)
        layout.addWidget(
            row(
                button("＋ 場面", "newStoryScene", lambda: self.edit_scene(False)),
                button("編集", "editStoryScene", lambda: self.edit_scene(True)),
                button("↑", "moveStorySceneUp", lambda: self.move_scene(-1)),
                button("↓", "moveStorySceneDown", lambda: self.move_scene(1)),
                button("場面を外す", "deleteStoryScene", self.remove_scene),
            )
        )
        self.asset_paths = paragraph("storyAssetPaths", read_only=True)
        self.asset_paths.setMaximumHeight(100)
        layout.addWidget(label("使用予定の画像パス（生成時にSHA-256を照合）"))
        layout.addWidget(self.asset_paths)
        self.silent = checkbox("音声合成なし（OFFで公式VOICEVOXへ台本を送信）", "storySilent", True)
        from .background_audio import Panel

        self.music = Panel(self)
        layout.addWidget(row(self.silent, None, self.music))
        layout.addWidget(
            hint(
                "使用画像は5種まで、2〜20秒/場面。画像と音声の利用条件は生成後に「クレジット」で確認します。"
            )
        )
        return panel

    def draft(self):
        return story.Draft(self.title.text().strip(), self.theme.text().strip(), self.scenes)

    def refresh(self):
        self.profile_list.blockSignals(True)
        self.profile_list.clear()
        for p in self.profiles:
            self.profile_list.addItem(
                f"{p.name}  •  {len(p.images)}表情  •  {p.voice.name if p.voice else '音声未設定'}"
            )
        self.profile_list.blockSignals(False)
        if self.profiles:
            self.profile_list.setCurrentRow(0)
        else:
            self.show_profile(-1)
        catalog = {p.id: p for p in self.profiles}
        self.scene_list.clear()
        paths = []
        for i, scene in enumerate(self.scenes, 1):
            p = catalog.get(scene.speaker_id)
            self.scene_list.addItem(
                f"{i:02d}  {scene.seconds}秒  {p.name if p else '未登録'} / {scene.expression}  •  {scene.line[:65]}"
            )
            if p:
                paths.extend(
                    f"{p.name}/{r.expression}: {r.path}"
                    for r in p.images
                    if r.expression == scene.expression
                )
            c = catalog.get(scene.companion_id)
            if c:
                paths.append(f"{c.name}/標準: {c.images[0].path}")
            if scene.background:
                paths.append(f"背景: {scene.background.path}")
        self.asset_paths.setPlainText("\n".join(dict.fromkeys(paths)))
        self.update_controls()

    def show_profile(self, i):
        if not 0 <= i < len(self.profiles):
            self.profile_details.clear()
            return
        p = self.profiles[i]
        lines = [f"固定ID: {p.id}", f"性格・口調: {p.persona}", f"クレジット: {p.notice}"]
        lines.extend(f"{r.expression}: {r.path}  SHA-256 {r.digest}" for r in p.images)
        self.profile_details.setPlainText("\n".join(lines))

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
        dialog = ProfileEditor(
            self,
            self.profiles[index] if existing else None,
            self.voices if self.voice_ready else (),
            self.voice_choices if self.voice_ready else (),
        )
        if dialog.exec():
            self.set_profiles(characters.save_profile(self.profiles, dialog.result_profile))
            self.status.setText("登録しました。ライブラリを別名保存できます。")
        dialog.deleteLater()

    def remove_profile(self):
        index = self.profile_list.currentRow()
        if 0 <= index < len(self.profiles):
            p = self.profiles[index]
            if self.editor.ask(f"{p.name} の登録を外しますか？画像・既存プロジェクトは変更しません。"):
                self.set_profiles(characters.delete_profile(self.profiles, p.id))
                self.status.setText("登録を外しました。台本で使っている場合は場面を選び直してください。")

    def open_library(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "キャラクターライブラリを選択", "", JSON, options=NO_LINK
        )
        if path:
            try:
                profiles = characters.load_library(path)
                if self.profiles and not self.editor.ask(
                    "セッションの登録一覧を読み込んだ一覧に切り替えますか？既存ファイルは変更しません。"
                ):
                    return
                self.set_profiles(profiles)
                self.status.setText("読み込みました。画像は生成前に確認・照合します。")
            except ERRORS as error:
                self.status.setText(error_text(error))

    def save_file(self, title, data):
        path, _ = QFileDialog.getSaveFileName(
            self, title, "", JSON, options=NO_LINK | QFileDialog.Option.DontConfirmOverwrite
        )
        if path:
            characters.write_new(path if path.lower().endswith(".json") else path + ".json", data)
            self.status.setText("新しいJSONを保存しました。元ファイルは変更していません。")

    def save_library(self):
        try:
            self.save_file("新規キャラクターライブラリJSON", characters.library_bytes(self.profiles))
        except ERRORS as error:
            self.status.setText(error_text(error))

    def edit_scene(self, existing):
        index = self.scene_list.currentRow()
        if not self.profiles:
            self.status.setText("先にキャラクターを登録してください。")
            self.tabs.setCurrentIndex(0)
            return
        if existing and not 0 <= index < len(self.scenes):
            return
        if not existing and len(self.scenes) >= story.MAX_SCENES:
            self.status.setText("6場面まで追加できます。")
            return
        dialog = SceneEditor(self, self.scenes[index] if existing else None)
        if dialog.exec():
            scenes = list(self.scenes)
            if existing:
                scenes[index] = dialog.result_scene
            else:
                scenes.append(dialog.result_scene)
            self.scenes = tuple(scenes)
            self.refresh()
        dialog.deleteLater()

    def move_scene(self, delta):
        i = self.scene_list.currentRow()
        j = i + delta
        if 0 <= i < len(self.scenes) and 0 <= j < len(self.scenes):
            scenes = list(self.scenes)
            scenes[i], scenes[j] = scenes[j], scenes[i]
            self.scenes = tuple(scenes)
            self.refresh()
            self.scene_list.setCurrentRow(j)

    def remove_scene(self):
        i = self.scene_list.currentRow()
        if 0 <= i < len(self.scenes):
            self.scenes = self.scenes[:i] + self.scenes[i + 1 :]
            self.refresh()

    def open_script(self):
        path, _ = QFileDialog.getOpenFileName(self, "台本JSONを選択", "", JSON, options=NO_LINK)
        if path:
            try:
                draft = story.load_script(path, self.profiles)
                if self.scenes and not self.editor.ask(
                    "この台本に切り替えますか？既存ファイルは変更しません。"
                ):
                    return
                self.title.setText(draft.title)
                self.theme.setText(draft.theme)
                self.scenes = draft.scenes
                self.refresh()
                self.status.setText("台本を読み込みました。")
            except ERRORS as error:
                self.status.setText(error_text(error))

    def save_script(self):
        try:
            self.save_file("新規台本JSON", story.script_bytes(self.draft(), self.profiles))
        except ERRORS as error:
            self.status.setText(error_text(error))

    def prompt(self):
        try:
            text = story.prompt_text(self.title.text().strip(), self.theme.text().strip(), self.profiles)
        except ERRORS as error:
            self.status.setText(error_text(error))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("台本の提案用プロンプト（自動送信なし）")
        dialog.resize(650, 520)
        layout = QVBoxLayout(dialog)
        layout.addWidget(hint("キャラ設定を含みます。外部AIへ渡す前に内容を確認してください。"))
        layout.addWidget(paragraph("storyPromptText", text, read_only=True), 1)
        layout.addWidget(
            row(
                None,
                button("コピー", "copyStoryPrompt", lambda: QApplication.clipboard().setText(text)),
                button("閉じる", "closeStoryPrompt", dialog.accept),
            )
        )
        dialog.exec()
        dialog.deleteLater()

    def issue(self):
        try:
            draft = self.draft()
            silent = self.silent.isChecked()
            catalog = story.check_draft(draft, self.profiles, ready=True, silent=silent)
            if not silent:
                require(self.voice_ready, "VOICEVOX の話者を取得してから生成してください。")
                available = set(self.voices)
                for i, scene in enumerate(draft.scenes, 1):
                    voice = catalog[scene.speaker_id].voice
                    require(
                        voice is not None and (voice.name, voice.style, voice.key) in available,
                        f"場面{i}の話者・スタイルが現在の一覧にありません。キャラクター編集で選び直してください。",
                    )
        except ERRORS as error:
            return error_text(error)
        return ""

    def update_controls(self):
        idle = self.job is None
        self.form.setEnabled(idle)
        self.progress.setVisible(not idle)
        self.cancel.setText("閉じる" if idle or self.job.kind == "話者取得" else "中止")
        issue = self.issue()
        self.generate.setEnabled(idle and not issue)
        if idle:
            self.status.setText(issue or "選択した保存先に新しい物語プロジェクトを生成します。")

    def run(self, kind, action):
        self.engine = voicevox.Engine()
        self.job = self.worker(kind, action)
        self.progress.setValue(0)
        self.update_controls()
        self.status.setText(kind + "中…")
        self.job.percent.connect(self.progress.setValue)
        if kind == "話者取得":
            self.job.percent.connect(self.catalog_progress)
        self.job.finished.connect(self.worker_done)
        self.job.start()

    def open(self):
        super().open()
        if not self.voice_opened:
            self.voice_opened = True
            self.fetch_voices()

    def catalog_progress(self, value):
        if self.job and self.job.kind == "話者取得":
            self.voice_status.setText(f"話者画像を取得中… {value}%")

    def fetch_voices(self):
        if self.job:
            return
        self.voice_ready = False
        self.voice_status.setText("話者・画像を取得中…")

        def load(stop, report):
            voice_start.verify(self.engine)
            return voice_art.catalog(self.engine, report)

        self.run("話者取得", load)

    def create(self):
        if self.job or self.issue():
            return
        try:
            background = self.music.confirmed(self.editor.ask)
            initial = export_path.initial_folder()
        except (OSError, ValueError) as error:
            self.status.setText(str(error))
            return
        folder = QFileDialog.getExistingDirectory(
            self, "新規物語プロジェクトを作るフォルダー", str(initial), options=NO_LINK
        )
        if folder:
            draft, profiles = self.draft(), self.profiles
            silent = self.silent.isChecked()
            direction = self.direction.currentData()
            self.run(
                "物語生成",
                lambda stop, report: story.build(
                    draft,
                    profiles,
                    folder,
                    self.engine,
                    report,
                    silent=silent,
                    direction=direction,
                    background=background,
                ),
            )

    def worker_done(self):
        job, self.job = self.job, None
        job.wait()
        job.deleteLater()
        self.update_controls()
        if job.kind == "話者取得" and (
            self.close_after_catalog or self.engine.stopped.is_set() or self.editor.close_after_dialog
        ):
            self.voice_status.setText("話者取得を中止しました。")
            if self.close_after_catalog:
                super().reject()
            return
        if job.error:
            self.status.setText(error_text(job.error))
            if job.kind == "話者取得":
                self.voice_status.setText(
                    error_text(job.error) + " 「公式VOICEVOX話者を再取得」で再試行できます。"
                )
        elif self.engine.stopped.is_set() or self.editor.close_after_dialog:
            if job.kind == "物語生成":
                self.status.setText(f"生成済みプロジェクトを保持しました: {job.result[1]}")
            else:
                self.status.setText("中止しました。")
        elif job.kind == "話者取得":
            self.voice_choices = tuple(job.result)
            self.voices = tuple((c.name, c.style, c.key) for c in self.voice_choices)
            self.voice_ready = True
            self.update_controls()
            count = sum(c.icon is not None for c in self.voice_choices)
            self.voice_status.setText(
                f"{len(self.voices)} スタイル取得済み・画像 {count}件。画像なしでも選択可。"
            )
            if not self.issue():
                self.status.setText(f"{len(self.voices)} スタイル取得済み。キャラクター編集で選べます。")
        else:
            self.result_project = job.result
            self.accept()

    def open_presets(self):
        from .preset_dialog import PresetDialog

        if self.job:
            return
        dialog = PresetDialog(self, "story", self.capture_preset, self.apply_preset, self.editor.ask)
        if dialog.exec() and dialog.applied is not None:
            self.status.setText(dialog.note)
        dialog.deleteLater()

    def capture_preset(self, include):
        content = {"title": self.title.text().strip(), "theme": self.theme.text().strip()}
        return {
            "direction": self.direction.currentData(),
            "background": self.music.value,
            "silent": self.silent.isChecked(),
            "content": content if include else None,
        }

    def apply_preset(self, p):
        # Scenes and characters stay as they are; each character keeps its own voice.
        self.music.restore(p.background)
        self.direction.setCurrentIndex(max(0, self.direction.findData(p.direction)))
        self.silent.setChecked(p.silent)
        if p.content is not None:
            self.title.setText(p.content["title"])
            self.theme.setText(p.content["theme"])
        self.update_controls()
        return f"プリセット「{p.name}」を開きました。"

    def switch_template(self, index):
        if index != 0 or self.job:
            return
        if self.scenes and not self.editor.ask(
            "別テンプレートに切り替えますか？編集中の台本はJSONに保存してください。"
        ):
            self.template.blockSignals(True)
            self.template.setCurrentIndex(1)
            self.template.blockSignals(False)
            return
        self.template_switch = "manga"
        self.reject()

    def reject(self):
        if self.job:
            if self.job.kind == "話者取得":
                self.close_after_catalog = True
            self.status.setText("中止しています…")
            self.engine.cancel()
        else:
            super().reject()
