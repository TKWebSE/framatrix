"""Compatibility export for feature branches that still edit the old QSS."""

from .workbench_style import STYLE as STYLE

# Preserve the old literal until the already-open feature PRs are integrated.
# All live styling is the semantic token stylesheet exported above.
_LEGACY_STYLE = """
QWidget { background: transparent; color: #e6ebf5; font-size: 13px; }
QMainWindow, QDialog, QToolTip, QComboBox QAbstractItemView { background: #101218; }
QWidget#panel { background: #191d26; border: 1px solid #292e38; border-radius: 8px; }
QLabel#logo { color:#66e3cd; font-weight: 900; letter-spacing: 2px; font-size: 19px; }
QLabel#panelTitle { font-weight: bold; font-size: 14px; padding: 1px; }
QLabel#hint { color:#98a6bb; font-size:12px; }
QLabel#clock { color:#65dfcd; font-family: Consolas, monospace; font-weight: bold; font-size:14px; }
QPushButton, QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit {
  background:#262d39; border:1px solid #343e4f; padding:5px 7px; border-radius:5px;
  selection-color: #eafaf8; selection-background-color: #327168;
}
QCheckBox::indicator { width:12px; height:12px; border-radius:3px; border:1px solid #68788b; }
QCheckBox::indicator:checked { background:#63ddc8; border:1px solid #63ddc8; }
QPushButton:hover, QComboBox:hover { background:#343e50; }
QPushButton:pressed { background:#364e5c; }
QPushButton:disabled, QTabBar::tab:disabled { color:#69768b; }
QPushButton#generateVoice:enabled, QPushButton[next="true"]:enabled, QPushButton#exportVideo, QPushButton#applyClip:enabled, QPushButton#play {
  background:#64deca; color:#0c2526; font-weight:bold; border:1px solid #64deca;
}
QPushButton#exportVideo:hover, QPushButton#applyClip:hover, QPushButton#play:hover { background:#8df2db; }
QPushButton#importMedia { color:#66e3cd; border:1px solid #3d776e; background:#213336; }
QPushButton#cancelJob { color:#ff9f92; }
QListWidget { border:0; background:#151921; outline:0; border-radius:4px; }
QListWidget::item { padding:8px; border-bottom:1px solid #272f39; }
QListWidget::item:selected { background:#23403f; color:#85ebd4; }
QTabWidget::pane, QScrollArea, QAbstractScrollArea#timeline { border:0; }
QTabBar::tab { padding:7px 9px; color:#acb4c5; border-bottom:2px solid #2c333e; }
QTabBar::tab:selected { color:#64deca; border-bottom-color:#64deca; }
QSlider::groove:horizontal { background:#353e4b; height:4px; border-radius:2px; }
QSlider::handle:horizontal { background:#7ad6cd; margin:-4px 0; width:12px; border-radius:6px; }
QProgressBar { background:#262e39; border:0; border-radius:4px; text-align:center; }
QProgressBar::chunk { background:#298776; }
QScrollBar:vertical, QScrollBar:horizontal { background:#13171f; height:12px; width:12px; }
QScrollBar::handle { background:#384253; border-radius:4px; min-height:14px; min-width:14px; }
QScrollBar::add-line, QScrollBar::sub-line { width:0; height:0; }
QSplitter::handle { background:#101218; }
"""
