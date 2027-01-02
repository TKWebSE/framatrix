"""Register, open and manage template presets (#144). Works the same for every template."""

from PySide6.QtWidgets import QCheckBox, QDialog, QInputDialog, QListWidget, QVBoxLayout

from . import presets
from .controls import button, label, row
from .story_dialog import ERRORS, error_text, hint

NAMES = {"manga": "漫画紹介", "story": "物語（短編）"}


class PresetDialog(QDialog):
    """`capture(include)` returns the current settings; `apply(preset)` restores them."""

    def __init__(self, host, template, capture, apply, ask, path=None):
        super().__init__(host)
        self.template, self.capture, self.apply, self.ask, self.path = template, capture, apply, ask, path
        self.applied = None
        self.setWindowTitle(f"プリセット（{NAMES[template]}）  •  FRAMATRIX")
        self.resize(560, 460)
        layout = QVBoxLayout(self)
        layout.addWidget(label(f"{NAMES[template]}のプリセット", "panelTitle"))
        self.list = QListWidget()
        self.list.setObjectName("presetList")
        layout.addWidget(self.list, 1)
        self.include = QCheckBox("台本・作品名・URLも含める（画像は含めません）")
        self.include.setObjectName("presetIncludeContent")
        layout.addWidget(self.include)
        layout.addWidget(hint("BGM 設定にはローカル音源のパスも含まれます。"))
        layout.addWidget(
            row(
                button("開く", "presetOpen", self.open_selected),
                button("新規登録", "presetNew", self.add),
                button("上書き更新", "presetUpdate", self.update_selected),
            )
        )
        layout.addWidget(
            row(
                button("名前変更", "presetRename", self.rename),
                button("複製", "presetDuplicate", self.duplicate),
                button("削除", "presetDelete", self.delete),
                None,
                button("閉じる", "presetClose", self.reject),
            )
        )
        self.status = hint("現在の設定を名前を付けて登録し、次の動画の初期値として開けます。")
        self.status.setObjectName("presetStatus")
        layout.addWidget(self.status)
        self.all, self.broken = (), False
        try:
            self.all = presets.load(self.path)
        except ERRORS as error:
            # Never overwrite a file we cannot read. The user can fix or move it first.
            self.broken = True
            self.status.setText("プリセットのファイルを読めません。上書きしません: " + error_text(error))
        self.list.itemDoubleClicked.connect(lambda _: self.open_selected())
        self.refresh()

    def shown(self):
        return presets.for_template(self.all, self.template)

    def refresh(self, key=None):
        self.list.clear()
        for p in self.shown():
            extra = "  ·  台本あり" if p.content else ""
            self.list.addItem(p.name + extra)
        keys = [p.id for p in self.shown()]
        if keys:
            self.list.setCurrentRow(keys.index(key) if key in keys else 0)

    def selected(self):
        i = self.list.currentRow()
        shown = self.shown()
        return shown[i] if 0 <= i < len(shown) else None

    def ask_name(self, title, text=""):
        name, ok = QInputDialog.getText(self, title, "プリセット名（40文字まで）", text=text)
        return name.strip() if ok and name.strip() else None

    def store(self, updated, message, key=None):
        if self.broken:
            return
        try:
            self.all = presets.save(updated, self.path)
        except ERRORS as error:
            self.status.setText(error_text(error))
            return
        self.refresh(key)
        self.status.setText(message)

    def settings(self, key, name):
        fields = self.capture(self.include.isChecked())
        return presets.Preset(key, name, self.template, **fields)

    def add(self):
        name = self.ask_name("プリセットを新規登録")
        if name:
            try:
                preset = self.settings(presets.identifier(), name)
                self.store(presets.put(self.all, preset), f"「{name}」を登録しました。", preset.id)
            except ERRORS as error:
                self.status.setText(error_text(error))

    def update_selected(self):
        p = self.selected()
        if p and self.ask(f"「{p.name}」を現在の設定で上書きしますか？"):
            try:
                self.store(presets.put(self.all, self.settings(p.id, p.name)), "上書きしました。", p.id)
            except ERRORS as error:
                self.status.setText(error_text(error))

    def rename(self):
        p = self.selected()
        name = p and self.ask_name("名前を変更", p.name)
        if name:
            try:
                self.store(presets.rename(self.all, p.id, name), "名前を変更しました。", p.id)
            except ERRORS as error:
                self.status.setText(error_text(error))

    def duplicate(self):
        p = self.selected()
        name = p and self.ask_name("複製", p.name + " のコピー")
        if name:
            try:
                updated = presets.duplicate(self.all, p.id, name)
                self.store(updated, "複製しました。", updated[-1].id)
            except ERRORS as error:
                self.status.setText(error_text(error))

    def delete(self):
        p = self.selected()
        if p and self.ask(f"プリセット「{p.name}」を削除しますか？作った動画は変わりません。"):
            try:
                self.store(presets.delete(self.all, p.id), "削除しました。")
            except ERRORS as error:
                self.status.setText(error_text(error))

    def open_selected(self):
        p = self.selected()
        if p is None:
            return
        try:
            self.applied = p
            self.note = self.apply(p)
        except ERRORS as error:
            self.status.setText(error_text(error))
            return
        self.accept()
