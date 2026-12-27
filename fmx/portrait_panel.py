"""Inspector page for talking character pictures (立ち絵)."""

from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QListWidget,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from . import portrait
from .controls import button, combo, label, row, spin
from .model import require

VARIANTS = (
    ("mouth_open", "口開き"),
    ("eyes_closed", "目閉じ"),
    ("eyes_closed_mouth_open", "目閉じ・口開き"),
)
ALL_NARRATION = "すべてのナレーション"


class PortraitPanel(QScrollArea):
    """Edits one image clip's portrait. Emits an action; the window applies it as one undo step."""

    apply = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("portraitPanel")
        self.setWidgetResizable(True)
        body = QWidget()
        outer = QVBoxLayout(body)
        outer.setContentsMargins(4, 8, 4, 8)
        outer.setSpacing(6)
        self.notice = label("映像・オーバーレイトラックの画像クリップを選ぶと設定できます。", "hint")
        self.notice.setWordWrap(True)
        outer.addWidget(self.notice)
        self.enabled = QCheckBox("このクリップを立ち絵にする")
        self.enabled.setObjectName("portraitOn")
        outer.addWidget(self.enabled)
        self.form_host = QWidget()
        form = QFormLayout(self.form_host)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setVerticalSpacing(4)
        form.setHorizontalSpacing(8)
        form.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.form_host)

        def picker(name, title):
            w = combo([], name)
            w.setAccessibleName(title)
            w.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            w.setMinimumContentsLength(8)
            return w

        self.base = picker("portraitBase", "基本の画像（目開き・口閉じ）")
        form.addRow("基本（表情）", self.base)
        self.pickers = {}
        for name, title in VARIANTS:
            self.pickers[name] = picker(name, f"{title}の画像")
            form.addRow(title, self.pickers[name])
        self.lip = QCheckBox("ナレーションに合わせて口パク")
        self.lip.setObjectName("lipSync")
        form.addRow(self.lip)
        self.voice = picker("voiceTrack", "口パクに使うナレーショントラック")
        form.addRow("声", self.voice)
        self.level = spin("lipLevel", -80, -5, 1, 1)
        self.level.setSuffix(" dBFS")
        form.addRow("口を開く音量", self.level)
        self.blink = spin("blinkEvery", 0, 60, 0.5, 1)
        self.blink.setSuffix(" 秒")
        form.addRow("まばたき間隔", self.blink)
        self.seed = spin("blinkSeed", 0, 9999)
        form.addRow("まばたきの並び", self.seed)
        hint = label(
            "差分は基本と同じ大きさの透過 PNG を素材に取り込んで選びます。口パクは音量から毎回同じ結果に"
            "なり、無音は閉口です。まばたき間隔 0 で止まります。表情を変えるときは「分割」して後半の"
            "基本画像を選び直し、必要ならポップを付けます。",
            "hint",
        )
        hint.setWordWrap(True)
        form.addRow(hint)

        form.addRow(label("動き", "panelTitle"))
        self.motions = QListWidget()
        self.motions.setObjectName("motions")
        self.motions.setAccessibleName("立ち絵の動き")
        self.motions.setMinimumHeight(72)
        self.motions.currentRowChanged.connect(self.pick_motion)
        form.addRow(self.motions)
        self.kind = combo(list(portrait.MOTIONS.values()), "motionKind")
        self.kind.setAccessibleName("動きの種類")
        self.kind.activated.connect(self.motion_defaults)
        form.addRow("種類", self.kind)
        self.start = spin("motionStart", 0, 5184000)
        self.start.setSuffix(" f")
        form.addRow("開始", self.start)
        self.length = spin("motionLength", 1, 5184000)
        self.length.setSuffix(" f")
        form.addRow("長さ", self.length)
        self.power = spin("motionPower", 0, 100, 1, 1)
        self.power.setSuffix(" %")
        form.addRow("強さ", self.power)
        self.turn = spin("motionTurn", -3600, 3600, 15, 1)
        self.turn.setSuffix(" °")
        form.addRow("回転量", self.turn)
        form.addRow(
            row(
                button("＋ 再生位置に追加", "addMotion", lambda: self.apply.emit("add")),
                button("更新", "updateMotion", lambda: self.apply.emit("update")),
                button("削除", "removeMotion", lambda: self.apply.emit("remove")),
                wrap=True,
            )
        )
        hint = label(
            "開始はタイムラインのフレーム。強さはジャンプ・バウンスが画面の高さ、ポップが大きさに"
            "対する %。回転量は回転だけに使います。登場・退場は画面の外まで動きます。",
            "hint",
        )
        hint.setWordWrap(True)
        form.addRow(hint)
        terms = label(
            "立ち絵はキャラクターの公式ガイドラインと、絵の作者の規約の両方に従います。素材一覧の"
            "「クレジット」で差分ごとに作者名・規約を記録してください。音声（VOICEVOX:話者名）と"
            "イラストの表記は別です。FRAMATRIX は立ち絵素材を同梱していません。",
            "hint",
        )
        terms.setWordWrap(True)
        outer.addWidget(terms)
        self.commit = button("立ち絵を適用", "applyPortrait", lambda: self.apply.emit("apply"))
        outer.addWidget(self.commit)
        outer.addStretch()
        self.setWidget(body)
        self.enabled.toggled.connect(self.form_host.setEnabled)
        self.clip = None
        self.show_clip(None, None, None)

    # ------------------------------------------------------------ display

    def show_clip(self, project, track, c):
        usable = (
            c is not None
            and track is not None
            and track.kind in ("video", "overlay")
            and c.asset is not None
            and project.assets[c.asset].kind == "image"
        )
        self.clip = c if usable else None
        self.notice.setVisible(not usable)
        for w in (self.enabled, self.form_host, self.commit):
            w.setEnabled(usable)
        if not usable:
            return
        images = [
            (i, f"{i + 1}. {Path(a.path).name}") for i, a in enumerate(project.assets) if a.kind == "image"
        ]
        self.base.clear()
        for i, name in images:
            self.base.addItem(name, i)
        self.base.setCurrentIndex(self.base.findData(c.asset))
        pt = c.portrait or portrait.Portrait()
        for name, w in self.pickers.items():
            w.clear()
            w.addItem("なし（基本のまま）", -1)
            for i, title in images:
                w.addItem(title, i)
            value = getattr(pt, name)
            w.setCurrentIndex(max(0, w.findData(-1 if value is None else value)))
        self.voice.clear()
        self.voice.addItem(ALL_NARRATION, "")
        for name in dict.fromkeys(t.name for t in project.tracks if t.kind == "narration"):
            self.voice.addItem(name, name)
        if pt.voice and self.voice.findData(pt.voice) < 0:
            self.voice.addItem(f"{pt.voice}（見つかりません）", pt.voice)
        self.voice.setCurrentIndex(self.voice.findData(pt.voice))
        self.lip.setChecked(pt.lip_sync)
        self.level.setValue(pt.level)
        self.blink.setValue(pt.blink_every)
        self.seed.setValue(pt.blink_seed)
        self.enabled.setChecked(c.portrait is not None)
        self.form_host.setEnabled(c.portrait is not None)
        current = self.motions.currentRow()
        self.motions.clear()
        for m in pt.motions:
            self.motions.addItem(self.describe(c, m))
        if pt.motions:
            self.motions.setCurrentRow(min(max(current, 0), len(pt.motions) - 1))
        else:
            self.motion_defaults()

    def describe(self, c, m):
        detail = f"{m.turn:g}°" if m.kind == "spin" else f"{m.power:g}%" if m.power else ""
        return f"{c.start + m.frame} f  {portrait.MOTIONS[m.kind]}  {m.length} f  {detail}".rstrip()

    def pick_motion(self, index):
        if self.clip is None or self.clip.portrait is None:
            return
        motions = self.clip.portrait.motions
        if 0 <= index < len(motions):
            m = motions[index]
            self.kind.setCurrentIndex(list(portrait.MOTIONS).index(m.kind))
            self.start.setValue(max(0, self.clip.start + m.frame))
            self.length.setValue(m.length)
            self.power.setValue(m.power)
            self.turn.setValue(m.turn)

    def motion_defaults(self, *_):
        values = portrait.DEFAULTS[list(portrait.MOTIONS)[self.kind.currentIndex()]]
        self.length.setValue(values["length"])
        self.power.setValue(values["power"])
        self.turn.setValue(values["turn"])

    # ------------------------------------------------------------ editing

    def motion(self, c):
        kind = list(portrait.MOTIONS)[self.kind.currentIndex()]
        return portrait.Motion(
            kind, self.start.value() - c.start, self.length.value(), self.power.value(), self.turn.value()
        )

    def read(self, c, frame, action):
        """Return the edited clip. Raises ValueError with a message for the status line."""
        value = deepcopy(c)
        if action != "apply" and not self.enabled.isChecked():
            self.enabled.setChecked(True)
        if not self.enabled.isChecked():
            value.portrait = None
            return value
        pt = value.portrait or portrait.Portrait()
        base = self.base.currentData()
        require(base is not None, "基本の画像を選んでください")
        value.asset = base
        for name, w in self.pickers.items():
            data = w.currentData()
            setattr(pt, name, None if data is None or data < 0 else data)
        pt.lip_sync = self.lip.isChecked()
        pt.voice = self.voice.currentData() or ""
        pt.level = self.level.value()
        pt.blink_every = self.blink.value()
        pt.blink_seed = self.seed.value()
        index = self.motions.currentRow()
        if action == "add":
            require(0 <= frame - value.start < value.length, "再生ヘッドをこのクリップ上に移動してください")
            self.start.setValue(frame)
            pt.motions.append(self.motion(value))
            pt.motions.sort(key=lambda item: item.frame)
        elif action in ("update", "remove"):
            require(0 <= index < len(pt.motions), "一覧から動きを選んでください")
            if action == "remove":
                pt.motions.pop(index)
            else:
                pt.motions[index] = self.motion(value)
                pt.motions.sort(key=lambda item: item.frame)
        value.portrait = pt
        return value
