"""Japanese inspector and common desktop controls."""

from copy import deepcopy
from dataclasses import replace

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpacerItem,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import fonts
from .model import CAPTION_MOTIONS, TRANSITIONS, Key, pose, require, trim
from .workbench_style import TOKENS


def label(text, name=""):
    widget = QLabel()
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setText(text)
    widget.setObjectName(name)
    return widget


def button(text, name, fn, tip=""):
    # Text triangles avoid OS emoji rendering inside transport controls.
    b = QPushButton(text.replace("▶", "▷").replace("◀", "◁"))
    b.setObjectName(name)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.clicked.connect(lambda checked=False: fn())
    b.setToolTip(tip or text)
    b.setAccessibleName(tip or text.strip())
    if name in ("deleteClip", "removeTrack", "removeMedia", "cancelJob"):
        b.setProperty("tone", "danger")
    return b


class ToolbarLayout(QLayout):
    """Reflow long tool rows without hiding actions or rebuilding controls.

    A stretch marks a related right-hand group. Keep groups together when they
    fit a line; otherwise wrap individual controls in their original order.
    """

    def __init__(self, parent):
        super().__init__(parent)
        self.items = []
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(4)

    def addItem(self, item):
        self.items.append(item)

    def count(self):
        return len(self.items)

    def itemAt(self, index):
        return self.items[index] if 0 <= index < len(self.items) else None

    def takeAt(self, index):
        return self.items.pop(index) if 0 <= index < len(self.items) else None

    def hasHeightForWidth(self):
        return True

    def expandingDirections(self):
        return Qt.Orientation.Horizontal

    def minimumSize(self):
        size = QSize()
        for item in self.items:
            if not item.isEmpty():
                size = size.expandedTo(item.minimumSize())
        return size

    def sizeHint(self):
        sizes = [item.sizeHint() for item in self.items if not item.isEmpty()]
        return QSize(
            sum(s.width() for s in sizes) + max(0, len(sizes) - 1) * self.spacing(),
            max((s.height() for s in sizes), default=0),
        )

    def heightForWidth(self, width):
        return self.arrange(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self.arrange(rect, False)

    def arrange(self, rect, measure):
        available = max(1, rect.width())
        gap = self.spacing()
        groups = [[]]
        for item in self.items:
            if item.spacerItem() is not None:
                groups.append([])
            elif not item.isEmpty():
                size = item.sizeHint().expandedTo(item.minimumSize()).boundedTo(item.maximumSize())
                groups[-1].append((item, size))

        lines = []
        line = []
        used = 0
        count = 0
        for i, group in enumerate(groups):
            if not group:
                continue
            width = sum(min(available, size.width()) for _, size in group) + gap * (len(group) - 1)
            if i and count and width <= available and used + gap + width > available:
                lines.append(line)
                line, used, count = [], 0, 0
            if i:
                line.append(None)
            for item, size in group:
                width = min(available, size.width())
                if count and used + gap + width > available:
                    lines.append(line)
                    line, used, count = [None] if i else [], 0, 0
                used += (gap if count else 0) + width
                count += 1
                line.append((item, width, size.height()))
        if count:
            lines.append(line)

        y = rect.y()
        for line in lines:
            members = [member for member in line if member is not None]
            height = max(member[2] for member in members)
            occupied = sum(member[1] for member in members) + gap * (len(members) - 1)
            spare = max(0, available - occupied)
            x = rect.x()
            placed = False
            for member in line:
                if member is None:
                    x += spare
                    spare = 0
                    continue
                item, width, item_height = member
                if placed:
                    x += gap
                if not measure:
                    item.setGeometry(QRect(x, y + (height - item_height) // 2, width, item_height))
                x += width
                placed = True
            y += height + gap
        return max(0, y - rect.y() - gap)


class ToolbarRow(QWidget):
    """Honor the flow height when nested in Qt splitters, which may ignore hFW."""

    def sync_height(self):
        layout = self.layout()
        if layout is not None and self.width() > 0:
            needed = layout.heightForWidth(self.width())
            if self.minimumHeight() != needed or self.maximumHeight() != needed:
                self.setFixedHeight(needed)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.sync_height()

    def event(self, event):
        handled = super().event(event)
        if event.type() == QEvent.Type.LayoutRequest:
            self.sync_height()
        return handled


def row(*items, wrap=False):
    """A horizontal row. Long rows, or `wrap` ones, flow onto more lines when narrow."""
    if wrap or len(items) >= 7:
        widget = ToolbarRow()
        layout = ToolbarLayout(widget)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        policy.setHeightForWidth(True)
        widget.setSizePolicy(policy)
        for item in items:
            if item is None:
                layout.addItem(QSpacerItem(0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum))
            else:
                layout.addWidget(item)
    else:
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        for item in items:
            if item is None:
                layout.addStretch()
            else:
                layout.addWidget(item)
    return widget


def combo(options, name):
    widget = QComboBox()
    widget.setObjectName(name)
    widget.setAccessibleName(
        {
            "quality": "書き出し画質",
            "resolution": "プロジェクト解像度",
            "fps": "フレームレート",
            "previewSize": "プレビュー画質",
            "trackKind": "追加するトラックの種類",
            "keys": "キーフレームへ移動",
            "font": "字幕のフォント",
            "captionPreset": "字幕のスタイル",
            "transition_kind": "切り替えの種類",
            "text_in": "字幕の登場の動き",
            "text_out": "字幕の退場の動き",
        }.get(name, name)
    )
    widget.addItems(options)
    return widget


def spin(name, low, high, step=1, digits=0):
    w = QDoubleSpinBox() if digits else QSpinBox()
    w.setObjectName(name)
    if name in ("frame", "bitrate"):
        w.setAccessibleName({"frame": "再生位置（フレーム）", "bitrate": "書き出しビットレート"}[name])
    if digits:
        w.setDecimals(digits)
    w.setRange(low, high)
    w.setSingleStep(step)
    w.setKeyboardTracking(False)
    return w


class Screen(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(240, 120)
        self.setAccessibleName("映像プレビュー")
        self.setAccessibleDescription("現在の再生位置を表示")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.image = QImage()

    def display(self, image):
        self.image = image
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(TOKENS["preview"]))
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
            # A quiet editing empty-state, not an ornamental brand animation.
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            x, y = self.width() / 2, self.height() / 2 - 24
            p.setPen(QPen(QColor(TOKENS["muted_mark"]), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(x - 27, y - 16, 54, 34), 4, 4)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(TOKENS["accent"]))
            p.drawPolygon(QPolygonF([QPointF(x - 4, y - 7), QPointF(x + 10, y + 1), QPointF(x - 4, y + 9)]))
            p.setPen(QColor(TOKENS["text"]))
            p.drawText(
                QRect(8, int(y + 27), self.width() - 16, 28),
                Qt.AlignmentFlag.AlignCenter,
                "プレビューする素材がありません",
            )
            p.setPen(QColor(TOKENS["muted"]))
            p.drawText(
                QRect(8, int(y + 52), self.width() - 16, 24),
                Qt.AlignmentFlag.AlignCenter,
                "素材を追加して編集を開始",
            )

        p.end()


# Ready-made caption looks. Choosing one only fills the inputs; size and text stay as they are.
PRESETS = {
    "シンプル（白・黒縁）": dict(
        font="", color="#ffffff", outline=3, outline_color="#000000", shadow=0, glow=0, box=False
    ),
    "バラエティ（黄色・極太）": dict(
        font="dela-gothic-one",
        color="#ffe14d",
        outline=6,
        outline_color="#1a1a1a",
        shadow=5,
        shadow_color="#000000",
        glow=0,
        box=False,
    ),
    "ネオン（光る文字）": dict(
        font="zen-maru-gothic-black",
        color="#ffffff",
        outline=2,
        outline_color="#00e5ff",
        shadow=0,
        glow=18,
        glow_color="#00e5ff",
        box=False,
    ),
    "やわらか（丸ゴシック）": dict(
        font="zen-maru-gothic-black",
        color="#ffffff",
        outline=5,
        outline_color="#ff6f9f",
        shadow=3,
        shadow_color="#7a2848",
        glow=0,
        box=False,
    ),
    "シネマ（明朝・影）": dict(
        font="zen-old-mincho-bold",
        color="#f5efe3",
        outline=0,
        shadow=3,
        shadow_color="#000000",
        glow=0,
        box=False,
    ),
    "ゲーム（ドット・帯）": dict(
        font="dotgothic16",
        color="#ffffff",
        outline=3,
        outline_color="#1b2a6b",
        shadow=0,
        glow=0,
        box=True,
        box_color="#101030",
    ),
}


class Inspector(QWidget):
    apply = Signal(str)
    seek = Signal(int)

    def __init__(self):
        super().__init__()
        self.controls = {}
        self.setMinimumWidth(198)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.title = label("クリップを選択", "panelTitle")
        layout.addWidget(self.title)
        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        layout.addWidget(self.tabs)

        def page(title):
            child = QWidget()
            form = QFormLayout(child)
            form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            form.setVerticalSpacing(4)
            form.setHorizontalSpacing(8)
            form.setContentsMargins(4, 8, 4, 8)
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
        put("切り替え  f", "transition", 0, 5184000)
        kinds = combo([], "transition_kind")
        for key, title in TRANSITIONS.items():
            kinds.addItem(title, key)
        kinds.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        kinds.setMinimumContentsLength(8)
        put("切り替えの種類", "transition_kind", widget=kinds)
        hint = label(
            "0 でカット。先行クリップと重ねる長さをフレーム単位で指定し、種類を選びます。"
            "音声はどの種類でも後のクリップがフェードインします。",
            "hint",
        )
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
        typeface = combo([], "font")
        for face in fonts.FACES:
            typeface.addItem(face.label, face.key)
            # The list shows each face in its own lettering.
            typeface.setItemData(
                typeface.count() - 1, fonts.caption_font(face.key, 15), Qt.ItemDataRole.FontRole
            )
        put("フォント", "font", widget=typeface)
        self.presets = combo(["スタイルを選ぶ…", *PRESETS], "captionPreset")
        for box in (typeface, self.presets):
            # Long names would otherwise widen the narrow inspector and add a side scroll bar.
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(8)
        self.presets.activated.connect(self.use_preset)
        form.addRow("スタイル", self.presets)
        put("サイズ  px", "size", 6, 600)
        put("文字色", "color", widget=QLineEdit())
        put("縁取り  px", "outline", 0, 40)
        put("縁取りの色", "outline_color", widget=QLineEdit())
        put("影  px", "shadow", 0, 40)
        put("影の色", "shadow_color", widget=QLineEdit())
        put("光彩  px", "glow", 0, 60)
        put("光彩の色", "glow_color", widget=QLineEdit())
        put("背景", "box", widget=QCheckBox("帯を表示"))
        put("帯の色", "box_color", widget=QLineEdit())
        for key, title in (("text_in", "登場"), ("text_out", "退場")):
            moves = combo([], key)
            for name, text in CAPTION_MOTIONS.items():
                moves.addItem(text, name)
            put(title, key, widget=moves)
        put("動きの長さ  f", "text_frames", 1, 600)
        hint = label(
            "色は #RRGGBB。0 px の効果は描きません。スタイルは入力欄に値を入れるだけなので、"
            "「変更を適用」で反映します。登場と退場の動きは「動きの長さ」で速さを決めます。"
            "同梱フォントは SIL OFL 1.1 で商用の動画にも使えます。",
            "hint",
        )
        hint.setWordWrap(True)
        form.addRow(hint)
        form = page("色・音")
        put("明るさ", "brightness", -1, 1, 0.05, 2)
        put("コントラスト", "contrast", 0, 4, 0.05, 2)
        put("彩度", "saturation", 0, 4, 0.05, 2)
        form.addRow(button("色をリセット", "resetColor", self.reset_color))
        put("音量  ×", "volume", 0, 4, 0.05, 2)
        put("音声", "muted", widget=QCheckBox("ミュート"))
        self.commit = button("変更を適用", "applyClip", lambda: self.apply.emit("apply"))
        layout.addWidget(self.commit)

    def use_preset(self, index):
        if index > 0:
            for name, value in PRESETS[self.presets.itemText(index)].items():
                w = self.controls[name]
                if isinstance(w, QCheckBox):
                    w.setChecked(value)
                elif isinstance(w, QLineEdit):
                    w.setText(value)
                elif isinstance(w, QComboBox):
                    w.setCurrentIndex(w.findData(value))
                else:
                    w.setValue(value)
        self.presets.setCurrentIndex(0)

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
            elif isinstance(w, QComboBox):
                w.setCurrentIndex(w.findData(value))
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
            elif isinstance(w, QComboBox):
                data = w.currentData()
                require(
                    data is not None,
                    "フォントを選んでください" if name == "font" else "種類を選んでください",
                )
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
