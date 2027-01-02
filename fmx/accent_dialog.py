from copy import deepcopy

from PySide6.QtWidgets import QDialog, QDoubleSpinBox, QSpinBox, QVBoxLayout

from . import accent, voicevox
from .controls import button, combo, label, row


class AccentDialog(QDialog):
    def __init__(self, parent, base, saved):
        super().__init__(parent)
        self.setWindowTitle("アクセント編集")
        self.resize(530, 290)
        self.base = base
        data = voicevox.decode(base)
        self.phrases = data["accent_phrases"]
        self.defaults = accent.rows_of(data)
        self.rows = deepcopy(self.defaults)
        layout = QVBoxLayout(self)
        if saved:
            try:
                accent.apply(base, saved)
                self.rows = accent.check_data(saved)[1]
            except voicevox.VoiceError:
                layout.addWidget(label("読みが変わったため、再解析した初期値を表示しています。"))
        self.old = deepcopy(self.rows)
        self.phrase = combo([], "accentPhrase")
        self.phrase.addItems(
            [f"{i + 1}　" + "".join(m["text"] for m in p["moras"])[:36] for i, p in enumerate(self.phrases)]
        )
        self.mora = combo([], "accentMora")
        self.nucleus = QSpinBox()
        self.pitch = QDoubleSpinBox()
        self.pitch.setRange(0, 20)
        self.pitch.setDecimals(4)
        self.pitch.setSingleStep(0.1)
        self.pause = QDoubleSpinBox()
        self.pause.setRange(0, 5)
        self.pause.setDecimals(3)
        self.pause.setSingleStep(0.05)
        layout.addWidget(row(label("句"), self.phrase))
        layout.addWidget(
            row(label("アクセント核"), self.nucleus, None, label("句の後の間（秒）"), self.pause)
        )
        layout.addWidget(row(label("モーラ"), self.mora, None, label("高さ"), self.pitch))
        hint = label(
            "アクセント核を変えて適用すると、その句の高さをローカルで再計算します。同時に指定した高さは維持します。",
            "hint",
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addWidget(
            row(
                button("初期値に戻す", "resetAccent", self.reset),
                None,
                button("取消", "cancelAccent", self.reject),
                button("適用", "applyAccent", self.accept),
            )
        )
        self.phrase.currentIndexChanged.connect(self.refresh)
        self.mora.currentIndexChanged.connect(self.show_pitch)
        self.nucleus.valueChanged.connect(lambda x: self.rows[self.phrase.currentIndex()].__setitem__(0, x))
        self.pause.valueChanged.connect(lambda x: self.rows[self.phrase.currentIndex()].__setitem__(1, x))
        self.pitch.valueChanged.connect(self.change_pitch)
        self.refresh()

    def reset(self):
        self.rows = deepcopy(self.defaults)
        self.refresh()

    def change_pitch(self, x):
        self.rows[self.phrase.currentIndex()][2][self.mora.currentIndex()] = x

    def show_pitch(self):
        i = self.mora.currentIndex()
        if i >= 0:
            self.pitch.blockSignals(True)
            self.pitch.setValue(self.rows[self.phrase.currentIndex()][2][i])
            self.pitch.blockSignals(False)

    def refresh(self):
        i = self.phrase.currentIndex()
        n, pause, notes = self.rows[i]
        self.mora.clear()
        self.mora.addItems([f"{j + 1}　{m['text']}" for j, m in enumerate(self.phrases[i]["moras"])])
        for spin in (self.nucleus, self.pause):
            spin.blockSignals(True)
        self.nucleus.setRange(1, len(notes))
        self.nucleus.setValue(n)
        self.pause.setValue(pause)
        for spin in (self.nucleus, self.pause):
            spin.blockSignals(False)
