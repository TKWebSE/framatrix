"""Semantic desktop design tokens; see DESIGN.md. Values are not media colors."""

from pathlib import Path
from string import Template

# Neutral surfaces and restrained semantic accents. All dimensions are logical Qt units.
TOKENS = {
    "canvas": "#111214",
    "panel": "#1B1D21",
    "raised": "#22252A",
    "inset": "#141619",
    "control": "#282C31",
    "hover": "#34393F",
    "pressed": "#41474E",
    "hover_edge": "#819A94",
    "control_press": "#20242A",
    "press_edge": "#63887E",
    "accent_press": "#78BFA9",
    "accent_tone_hover": "#344C42",
    "accent_tone_press": "#1D302A",
    "danger_press": "#382326",
    "border": "#393E45",
    "line": "#30343A",
    "grid": "#32363C",
    "text": "#F0F2F4",
    "muted": "#B0B8C2",
    "disabled": "#858E99",
    "accent": "#9BE5CD",
    "accent_hover": "#B7F3E1",
    "accent_ink": "#123126",
    "accent_tone": "#263E37",
    "accent_border": "#597F73",
    "focus": "#A7D9FF",
    "danger": "#FFB2A8",
    "danger_tone": "#462B2D",
    "playhead": "#FF8478",
    "key": "#F6CC85",
    "clip_muted": "#3A3E44",
    "muted_mark": "#949EAB",
    "row_alt": "#191B1F",
    "row_selected": "#292F35",
    "header": "#24272C",
    "preview": "#0C0D0F",
    "progress": "#266B5B",
    # Dark glass: a faint top sheen, a lit top edge and a shaded bottom edge give
    # thickness without transparency, blur or shaders (see DESIGN.md, 12/27).
    "canvas_hi": "#15171A",
    "canvas_lo": "#0D0E10",
    "panel_hi": "#282C33",
    "panel_lo": "#17191C",
    "panel_edge": "#565E68",
    "glass_hi": "#41474F",
    "glass_lo": "#212429",
    "edge_light": "#6C7480",
    "edge_shade": "#0E1012",
    "well_top": "#1C1F23",
    "well_edge": "#3A3F46",
    "hover_hi": "#515861",
    "hover_lo": "#2C3036",
    "press_top": "#181B1F",
    "accent_hi": "#D2F8EB",
    "accent_lo": "#86D1B8",
    "accent_glint": "#E9FFF8",
    "accent_hover_hi": "#E3FCF3",
    "accent_tone_hi": "#30493F",
    "accent_tone_lo": "#22372F",
}

# Clip sheen: QColor.lighter/darker factors for the top and bottom of each clip.
GLASS_LIFT, GLASS_SHADE = 124, 114

# Marker, tonal clip fill and border: the track name remains the semantic label.
TRACK_STYLE = {
    "subtitle": ("#F3C581", "#493D2C", "#98794D"),
    "overlay": ("#C2AAF3", "#3E3653", "#8A75B8"),
    "video": ("#99CBF4", "#294052", "#648AAE"),
    "narration": ("#A2E1D3", "#2D4845", "#66958A"),
    "se": ("#FFD09D", "#503C2D", "#B28560"),
    "bgm": ("#B3DEA0", "#344832", "#7A9E6C"),
}

ICON_FOLDER = Path(__file__).parent.resolve() / "icons"
ICONS = {
    "arrow_up": (ICON_FOLDER / "chevron-up.svg").as_posix(),
    "arrow_down": (ICON_FOLDER / "chevron-down.svg").as_posix(),
    "check": (ICON_FOLDER / "check.svg").as_posix(),
}

STYLE = Template("""
QWidget { background: transparent; color: $text; font-size: 10pt; }
QMainWindow, QDialog { background: $canvas; }
QMenu#clipMenu { background: $raised; color: $text; border: 1px solid $border; padding: 4px; }
QMenu#clipMenu::item { padding: 6px 16px; border-radius: 3px; }
QMenu#clipMenu::item:disabled { color: $disabled; }
QMenu#clipMenu::item:selected { background: $accent_tone; color: $accent; }
QToolTip, QComboBox QAbstractItemView {
  background: $raised; color: $text; border: 1px solid $border;
  selection-background-color: $accent_tone; selection-color: $text;
}
QWidget#panel { background: $panel; border: 1px solid $line; border-radius: 6px; }
QLabel#logo { color: $text; font-weight: 700; font-size: 14pt; letter-spacing: 1px; }
QLabel#panelTitle { color: $text; font-weight: 700; font-size: 11pt; padding: 0; }
QLabel#hint { color: $muted; font-size: 9pt; }
QLabel#clock {
  color: $accent; font-family: Consolas, "DejaVu Sans Mono", monospace;
  font-weight: bold; font-size: 10pt;
}
QPushButton, QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit {
  background: $control; border: 1px solid $border; padding: 5px 8px; border-radius: 4px;
  selection-color: $text; selection-background-color: $accent_tone;
}
QPushButton { min-height: 16px; }
QPushButton:enabled:hover {
  background: $hover; border-color: $hover_edge;
}
/* Preserve the same total padding and hit area: the text sinks by 1 logical px. */
QPushButton:enabled:pressed {
  background: $control_press; border-color: $press_edge;
  padding: 6px 8px 4px 8px;
}
QLineEdit:enabled:hover, QSpinBox:enabled:hover, QDoubleSpinBox:enabled:hover,
QComboBox:enabled:hover, QPlainTextEdit:enabled:hover { border-color: $hover_edge; }
QComboBox:enabled:hover { background: $hover; }
QComboBox:enabled:on { background: $control_press; border-color: $accent; }
QPushButton:enabled:focus, QComboBox:enabled:focus, QLineEdit:enabled:focus, QSpinBox:enabled:focus,
QDoubleSpinBox:enabled:focus, QPlainTextEdit:enabled:focus, QCheckBox:enabled:focus {
  border: 1px solid $focus;
}
QCheckBox { border: 1px solid transparent; padding: 2px; spacing: 6px; }
QCheckBox::indicator {
  width: 14px; height: 14px; border-radius: 3px; border: 1px solid $muted_mark;
  background: $inset;
}
QCheckBox::indicator:checked {
  background: $accent; border-color: $accent; image: url("$check");
}
QCheckBox::indicator:enabled:hover { border-color: $accent; }
QCheckBox::indicator:checked:enabled:hover { background: $accent_hover; }
QCheckBox::indicator:enabled:pressed { background: $control_press; border-color: $press_edge; }
QCheckBox::indicator:checked:enabled:pressed { background: $accent_press; border-color: $accent; }
QCheckBox::indicator:disabled { background: $control; border-color: $border; }
QPushButton#generateVoice:enabled, QPushButton#exportVideo:enabled, QPushButton#play:enabled {
  background: $accent; color: $accent_ink; font-weight: bold; border-color: $accent;
}
QPushButton#generateVoice:enabled:hover, QPushButton#exportVideo:enabled:hover,
QPushButton#play:enabled:hover {
  background: $accent_hover; border-color: $accent_hover;
}
QPushButton#generateVoice:enabled:pressed, QPushButton#exportVideo:enabled:pressed,
QPushButton#play:enabled:pressed {
  background: $accent_press; border-color: $accent_ink; padding: 6px 8px 4px 8px;
}
QPushButton#generateVoice:enabled:focus, QPushButton#exportVideo:enabled:focus, QPushButton#play:enabled:focus {
  border-color: $accent_ink;
}
QPushButton#importMedia:enabled, QPushButton#applyClip:enabled {
  color: $accent; background: $accent_tone; border-color: $accent_border; font-weight: 600;
}
QPushButton#importMedia:enabled:hover, QPushButton#applyClip:enabled:hover {
  background: $accent_tone_hover; border-color: $accent;
}
QPushButton#importMedia:enabled:pressed, QPushButton#applyClip:enabled:pressed {
  background: $accent_tone_press; border-color: $accent_border; padding: 6px 8px 4px 8px;
}
QPushButton#importMedia:enabled:focus, QPushButton#applyClip:enabled:focus { border-color: $focus; }
QPushButton[tone="danger"]:enabled { color: $danger; }
QPushButton[tone="danger"]:enabled:hover { background: $danger_tone; border-color: $danger; }
QPushButton[tone="danger"]:enabled:pressed { background: $danger_press; border-color: $danger; }
QPushButton[tone="danger"]:enabled:focus { border-color: $focus; }
QPushButton:disabled, QTabBar::tab:disabled, QComboBox:disabled,
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QCheckBox:disabled {
  color: $disabled; background: $panel; border-color: $line;
}
QComboBox, QSpinBox, QDoubleSpinBox { padding-right: 22px; }
QComboBox::drop-down { border: 0; width: 20px; subcontrol-origin: padding; }
QComboBox::down-arrow { image: url("$arrow_down"); width: 12px; height: 12px; }
QSpinBox::up-button, QDoubleSpinBox::up-button {
  subcontrol-origin: border; subcontrol-position: top right; width: 20px; border: 0;
}
QSpinBox::down-button, QDoubleSpinBox::down-button {
  subcontrol-origin: border; subcontrol-position: bottom right; width: 20px; border: 0;
}
QSpinBox::up-button:enabled:hover, QDoubleSpinBox::up-button:enabled:hover,
QSpinBox::down-button:enabled:hover, QDoubleSpinBox::down-button:enabled:hover { background: $hover; }
QSpinBox::up-button:enabled:pressed, QDoubleSpinBox::up-button:enabled:pressed,
QSpinBox::down-button:enabled:pressed, QDoubleSpinBox::down-button:enabled:pressed { background: $control_press; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url("$arrow_up"); width: 11px; height: 11px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url("$arrow_down"); width: 11px; height: 11px; }
QListWidget { border: 1px solid $line; background: $inset; outline: 0; border-radius: 4px; }
QListWidget:focus { border-color: $focus; }
QListWidget::item {
  padding: 7px 8px; border-bottom: 1px solid $line; border-left: 2px solid transparent;
}
QListWidget::item:hover { background: $raised; border-left-color: $hover_edge; }
QListWidget::item:selected { background: $accent_tone; color: $text; border-left-color: $accent; }
QTabWidget::pane, QScrollArea, QAbstractScrollArea#timeline { border: 0; }
QTabBar::tab { padding: 7px 8px; color: $muted; border-bottom: 2px solid $line; }
QTabBar::tab:enabled:hover { color: $text; background: $raised; border-bottom-color: $hover_edge; }
QTabBar::tab:enabled:pressed { background: $control_press; }
QTabBar::tab:selected { color: $accent; border-bottom-color: $accent; font-weight: bold; }
QTabBar::tab:focus { border-bottom-color: $focus; }
QSlider::groove:horizontal { background: $border; height: 4px; border-radius: 2px; }
QSlider::handle:horizontal { background: $accent; margin: -5px 0; width: 14px; border-radius: 7px; }
QSlider::handle:horizontal:enabled:hover { background: $accent_hover; }
QSlider::handle:horizontal:enabled:pressed { background: $accent_press; }
QSlider:focus::handle { border: 2px solid $focus; }
QProgressBar { background: $control; color: $text; border: 1px solid $border; border-radius: 4px; text-align: center; }
QProgressBar::chunk { background: $progress; }
QScrollBar:vertical, QScrollBar:horizontal { background: $inset; height: 10px; width: 10px; }
QScrollBar::handle { background: $pressed; border-radius: 3px; min-height: 20px; min-width: 20px; }
QScrollBar::handle:hover { background: $muted_mark; }
QScrollBar::handle:pressed { background: $accent_border; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QSplitter::handle { background: $canvas; }
QSplitter::handle:hover { background: $hover_edge; }
QSplitter::handle:pressed { background: $accent_border; }
""").substitute(TOKENS, **ICONS)

# Layered after STYLE: same selectors win by order, so states keep their specificity.
GLASS = Template("""
QMainWindow, QDialog {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 $canvas_hi, stop:1 $canvas_lo);
}
QWidget#panel {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 $panel_hi, stop:0.16 $panel, stop:1 $panel_lo);
  border-top-color: $panel_edge;
}
QPushButton, QComboBox {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
    stop:0 $glass_hi, stop:0.42 $control, stop:0.58 $control, stop:1 $glass_lo);
  border-top-color: $edge_light; border-bottom-color: $edge_shade;
}
QLineEdit, QSpinBox, QDoubleSpinBox, QPlainTextEdit {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 $well_top, stop:0.35 $control, stop:1 $control);
  border-top-color: $edge_shade; border-bottom-color: $well_edge;
}
QPushButton:enabled:hover, QComboBox:enabled:hover {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
    stop:0 $hover_hi, stop:0.42 $hover, stop:0.58 $hover, stop:1 $hover_lo);
  border-color: $hover_edge;
}
QPushButton:enabled:pressed, QComboBox:enabled:on {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 $press_top, stop:0.4 $control_press, stop:1 $control_press);
}
QPushButton#generateVoice:enabled, QPushButton#exportVideo:enabled, QPushButton#play:enabled {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
    stop:0 $accent_hi, stop:0.42 $accent, stop:0.58 $accent, stop:1 $accent_lo);
  border-top-color: $accent_glint; border-bottom-color: $accent_press;
}
QPushButton#generateVoice:enabled:hover, QPushButton#exportVideo:enabled:hover,
QPushButton#play:enabled:hover {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
    stop:0 $accent_hover_hi, stop:0.42 $accent_hover, stop:0.58 $accent_hover, stop:1 $accent);
  border-color: $accent_hover; border-top-color: $accent_glint;
}
QPushButton#generateVoice:enabled:pressed, QPushButton#exportVideo:enabled:pressed,
QPushButton#play:enabled:pressed {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 $accent_ink, stop:0.3 $accent_press, stop:1 $accent_press);
}
QPushButton#importMedia:enabled, QPushButton#applyClip:enabled {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
    stop:0 $accent_tone_hi, stop:0.5 $accent_tone, stop:1 $accent_tone_lo);
  border-top-color: $accent; border-bottom-color: $edge_shade;
}
QPushButton#importMedia:enabled:pressed, QPushButton#applyClip:enabled:pressed {
  background: $accent_tone_press; border-top-color: $edge_shade;
}
QCheckBox::indicator {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 $well_top, stop:1 $inset);
}
QCheckBox::indicator:checked {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 $accent_hi, stop:1 $accent);
}
QListWidget::item:selected {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 $accent_tone_hi, stop:1 $accent_tone);
}
QTabBar::tab:selected {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 transparent, stop:1 $accent_tone);
}
QSlider::groove:horizontal {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 $edge_shade, stop:1 $border);
}
QSlider::handle:horizontal {
  background: qradialgradient(cx:0.5, cy:0.5, radius:0.6, fx:0.4, fy:0.3,
    stop:0 $accent_glint, stop:0.45 $accent, stop:1 $accent_press);
}
QSlider::handle:horizontal:enabled:hover {
  background: qradialgradient(cx:0.5, cy:0.5, radius:0.6, fx:0.4, fy:0.3,
    stop:0 $accent_glint, stop:0.5 $accent_hover, stop:1 $accent);
}
QProgressBar::chunk {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 $accent_border, stop:1 $progress);
}
QScrollBar::handle {
  background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 $hover_hi, stop:1 $pressed);
}
/* The keyboard focus ring stays on top of every glass edge, hovered or not. */
QPushButton:enabled:focus, QComboBox:enabled:focus, QLineEdit:enabled:focus, QSpinBox:enabled:focus,
QDoubleSpinBox:enabled:focus, QPlainTextEdit:enabled:focus { border: 1px solid $focus; }
QPushButton#generateVoice:enabled:focus, QPushButton#exportVideo:enabled:focus, QPushButton#play:enabled:focus {
  border-color: $accent_ink;
}
""").substitute(TOKENS)

STYLE += GLASS
