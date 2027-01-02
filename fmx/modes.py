"""Project presets. A saved project's aspect ratio determines its current mode."""

from math import gcd

from PySide6.QtCore import QPointF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QLineEdit, QToolButton, QVBoxLayout

from . import project_folder
from .controls import button, label, row
from .model import Project

WIDE = "通常の横動画"
SHORT = "ショート動画"


def mode_name(project):
    w, h = project.width, project.height
    divisor = gcd(w, h)
    ratio = f"{w // divisor}:{h // divisor}"
    name = {"16:9": WIDE, "9:16": SHORT, "1:1": "正方形"}.get(ratio, "カスタム")
    return f"{name}  {ratio}"


def over_short_limit(project):
    return project.width * 16 == project.height * 9 and project.duration > 180 * project.fps


def _icon(width, height):
    """Draw the two canvases at their real proportions, with room for high DPI."""
    pixmap = QPixmap(288, 224)
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(2)
    q = QPainter(pixmap)
    q.setRenderHint(QPainter.RenderHint.Antialiasing)
    q.translate(72, 56)
    wide = width > height
    w, h = (128, 72) if wide else (54, 96)
    accent = QColor("#64deca" if wide else "#ffc779")
    q.setPen(QPen(accent, 2))
    q.setBrush(QColor("#1d403e" if wide else "#49392c"))
    q.drawRoundedRect(-w // 2, -h // 2, w, h, 6, 6)
    q.setBrush(accent)
    q.setPen(Qt.PenStyle.NoPen)
    q.drawPolygon(QPolygonF([QPointF(-6, -10), QPointF(10, 0), QPointF(-6, 10)]))
    q.end()
    return QIcon(pixmap)


class ModeDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("modeDialog")
        self.setWindowTitle("新規プロジェクト")
        self.setStyleSheet("""
            QToolButton {
                background: #1b202a; border: 2px solid #323d50; border-radius: 10px;
                padding: 14px 18px; font-size: 15px; font-weight: bold;
            }
            QToolButton:focus, QToolButton:hover { background: #232d39; border-color: #64deca; }
            QToolButton#shortVideo:focus, QToolButton#shortVideo:hover { border-color: #ffc779; }
            QLabel#modeTitle { font-weight: bold; font-size: 18px; }
        """)
        self.project = None
        self.parent_folder = QLineEdit()
        self.parent_folder.setObjectName("projectParent")
        self.parent_folder.setReadOnly(True)
        self.parent_folder.setAccessibleName("保存先の親フォルダ")
        try:
            self.parent_folder.setText(str(project_folder.initial_folder()))
        except (OSError, ValueError):
            pass  # The user may still explicitly choose a valid local directory.
        self.name = QLineEdit(project_folder.initial_name())
        self.name.setObjectName("projectName")
        self.name.setAccessibleName("プロジェクト名")
        self.name.setMaxLength(80)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(16)
        layout.addWidget(label("動画のモードを選択", "modeTitle"))
        layout.addWidget(label("プロジェクトフォルダ"))
        layout.addWidget(row(self.parent_folder, button("参照", "browseProjectFolder", self.browse)))
        layout.addWidget(row(label("プロジェクト名"), self.name))
        layout.addWidget(label("選んだ場所に新規フォルダを作成し、素材と動画をまとめます。", "hint"))
        choices = QHBoxLayout()
        choices.setSpacing(14)
        for name, key, w, h in (
            (WIDE, "wideVideo", 1920, 1080),
            (SHORT, "shortVideo", 1080, 1920),
        ):
            project = Project.fresh(width=w, height=h, fps=30)
            choice = QToolButton()
            choice.setObjectName(key)
            choice.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            choice.setIcon(_icon(w, h))
            choice.setIconSize(QSize(144, 112))
            choice.setText(f"{mode_name(project)}\n{w} × {h}  ·  30 fps")
            choice.setAccessibleName(f"{name}  {w} × {h}  30 fps")
            choice.setCursor(Qt.CursorShape.PointingHandCursor)
            choice.setMinimumSize(222, 194)
            choice.clicked.connect(lambda checked=False, p=project: self.choose(p))
            choices.addWidget(choice)
        layout.addLayout(choices)
        footer = QHBoxLayout()
        footer.addWidget(label("画面比と FPS は後から変更できます。", "hint"))
        footer.addStretch()
        cancel = button("キャンセル", "cancelMode", self.reject)
        cancel.setAutoDefault(False)
        footer.addWidget(cancel)
        layout.addLayout(footer)

    def browse(self):
        selected = QFileDialog.getExistingDirectory(
            self,
            "プロジェクトの保存先を選択",
            self.parent_folder.text(),
            options=QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontResolveSymlinks,
        )
        if selected:
            self.parent_folder.setText(selected)

    def choose(self, project):
        self.project = project
        self.accept()
