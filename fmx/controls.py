"""Japanese inspector and common desktop controls."""

from copy import deepcopy
from dataclasses import replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .model import Key, pose, require, trim


def label(text, name=""):
    widget = QLabel()
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setText(text)
    widget.setObjectName(name)
    return widget


def button(text, name, fn, tip=""):
    b = QPushButton(text)
    b.setObjectName(name)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.clicked.connect(lambda checked=False: fn())
    b.setToolTip(tip or text)
    return b


def row(*items):
    widget = QWidget()
    layout = QHBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(5)
    for item in items:
        if item is None:
            layout.addStretch()
        else:
            layout.addWidget(item)
    return widget


def combo(options, name):
    widget = QComboBox()
    widget.setObjectName(name)
    widget.addItems(options)
    return widget


def spin(name, low, high, step=1, digits=0):
    w = QDoubleSpinBox() if digits else QSpinBox()
    w.setObjectName(name)
    if digits:
        w.setDecimals(digits)
    w.setRange(low, high)
    w.setSingleStep(step)
    w.setKeyboardTracking(False)
    return w


class Screen(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(240, 145)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.image = QImage()

    def display(self, image):
        self.image = image
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0c0e13"))
        if not self.image.isNull():
            size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(
                (self.width() - size.width()) // 2,
                (self.height() - size.height()) // 2,
                self.image.scaled(
                    size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
                ),
            )
        else:
            for i in range(9):
                color = ("#2d3d46", "#3d837e", "#59deca")[(i % 3 + i // 3) // 2]
                p.fillRect(
                    self.width() // 2 - 25 + i % 3 * 18,
                    self.height() // 2 - 46 + i // 3 * 18,
                    14,
                    14,
                    QColor(color),
                )
            p.setPen(QColor("#adb6c7"))
            p.drawText(
                self.rect().adjusted(0, 70, 0, 0),
                Qt.AlignmentFlag.AlignCenter,
                "素材を追加して、編集を始めましょう",
            )
        p.end()


class Inspector(QWidget):
    apply = Signal(str)
    seek = Signal(int)

    def __init__(self):
        super().__init__()
        self.controls = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.title = label("クリップを選択", "panelTitle")
        layout.addWidget(self.title)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)

        def page(title):
            child = QWidget()
            form = QFormLayout(child)
            form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            form.setVerticalSpacing(6)
            form.setContentsMargins(3, 7, 4, 5)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(child)
            self.tabs.addTab(scroll, title)
            return form

        def put(title, key, *args, widget=None):
            w = spin(key, *args) if widget is None else widget
            w.setObjectName(key)
            self.controls[key] = w
            form.addRow(title, w)
            return w

        form = page("時間")
        put("開始  f", "start", 0, 5184000)
        put("長さ  f", "length", 1, 5184000)
        put("素材内  秒", "offset", 0, 604800, 0.1, 6)
        put("再生速度  ×", "speed", 0.25, 4, 0.05, 3)
        put("フェードイン  f", "fade_in", 0, 5184000)
        put("フェードアウト  f", "fade_out", 0, 5184000)
        put("ディゾルブ  f", "transition", 0, 5184000)
        hint = label("0 でカット。先行クリップと重ねる長さをフレーム単位で指定します。", "hint")
        hint.setWordWrap(True)
        form.addRow(hint)
        form = page("変形")
        put("位置 X", "x", -16384, 16384, 1, 2)
        put("位置 Y", "y", -16384, 16384, 1, 2)
        put("拡大率  ×", "scale", 0.01, 10, 0.05, 3)
        put("不透明度", "opacity", 0, 1, 0.05, 3)
        put("回転  °", "rotation", -360, 360, 1, 2)
        put("表示", "cover", widget=QCheckBox("切り抜いて埋める"))
        self.keylist = combo([], "keys")
        self.keylist.activated.connect(self.jump)
        form.addRow("キーへ移動", self.keylist)
        form.addRow(
            row(
                button("◆ キーを記録", "setKey", lambda: self.apply.emit("set")),
                button("削除", "removeKey", lambda: self.apply.emit("remove")),
            )
        )
        hint = label("1 で不透明。位置・拡大率・透明度は現在位置にキーを記録して直線補間します。", "hint")
        hint.setWordWrap(True)
        form.addRow(hint)
        form = page("字幕")
        put("テキスト", "text", widget=QPlainTextEdit()).setFixedHeight(86)
        put("サイズ  px", "size", 6, 600)
        put("文字色", "color", widget=QLineEdit())
        put("縁取り  px", "outline", 0, 40)
        put("背景", "box", widget=QCheckBox("黒帯を表示"))
        form = page("色・音")
        put("明るさ", "brightness", -1, 1, 0.05, 2)
        put("コントラスト", "contrast", 0, 4, 0.05, 2)
        put("彩度", "saturation", 0, 4, 0.05, 2)
        form.addRow(button("色をリセット", "resetColor", self.reset_color))
        put("音量  ×", "volume", 0, 4, 0.05, 2)
        put("音声", "muted", widget=QCheckBox("ミュート"))
        self.commit = button("変更を適用", "applyClip", lambda: self.apply.emit("apply"))
        layout.addWidget(self.commit)

    def reset_color(self):
        for name, val in (("brightness", 0), ("contrast", 1), ("saturation", 1)):
            self.controls[name].setValue(val)

    def jump(self, index):
        if index >= 0:
            self.seek.emit(self.keylist.itemData(index))

    def update_pose(self, c, frame):
        value = pose(c, frame - c.start)
        for name in ("x", "y", "scale", "opacity"):
            self.controls[name].setValue(getattr(value, name))
        self.keylist.setCurrentIndex(self.keylist.findData(frame))

    def show_clip(self, c, frame, name="", switch=False):
        self.title.setText("クリップの設定" if c else "クリップを選択")
        self.title.setToolTip(name)
        self.tabs.setEnabled(c is not None)
        self.commit.setEnabled(c is not None)
        if not c:
            return
        if switch:
            self.tabs.setCurrentIndex(2 if c.asset is None else 0)
        self.tabs.setTabEnabled(2, c.asset is None)
        self.keylist.clear()
        for k in c.keys:
            self.keylist.addItem(f"{c.start + k.frame} f", c.start + k.frame)
        for field, w in self.controls.items():
            value = getattr(c, field)
            if isinstance(w, QCheckBox):
                w.setChecked(value)
            elif isinstance(w, QPlainTextEdit):
                w.setPlainText(value)
            elif isinstance(w, QLineEdit):
                w.setText(value)
            else:
                w.setValue(value)
        self.update_pose(c, frame)

    def read(self, c, frame, action):
        value = deepcopy(c)
        for name, w in self.controls.items():
            if isinstance(w, QCheckBox):
                data = w.isChecked()
            elif isinstance(w, QPlainTextEdit):
                data = w.toPlainText()
            elif isinstance(w, QLineEdit):
                data = w.text()
            else:
                data = w.value()
                if abs(data - getattr(c, name)) < 0.00000051:
                    data = getattr(c, name)
            setattr(value, name, data)
        for name, side in (("fade_in", "in"), ("fade_out", "out"), ("transition", "transition")):
            if getattr(value, name) != getattr(c, name):
                setattr(value, side + "_gain", 0)
                setattr(value, side + "_max", 1)
        if 0 < value.length < c.length and any(k.frame >= value.length for k in c.keys):
            # Shortening by number trims the right edge exactly like dragging it.
            value.keys = trim(
                replace(value, length=c.length, keys=c.keys), 0, c.length - value.length, 1
            ).keys
        n = frame - value.start
        if action != "apply":
            require(0 <= n < value.length, "再生ヘッドをこのクリップ上に移動してください")
            value.keys = [k for k in value.keys if k.frame != n]
            if action == "set":
                value.keys.append(Key(n, value.x, value.y, value.scale, value.opacity))
                value.keys.sort(key=lambda k: k.frame)
        return value
