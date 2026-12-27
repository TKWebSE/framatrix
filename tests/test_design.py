"""Design-token contrast and real desktop layout/operation regression checks."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from fmx.controls import ToolbarLayout, ToolbarRow
from fmx.ui import MainWindow
from fmx.workbench_style import ICONS, TRACK_STYLE
from fmx.workbench_style import TOKENS as T
from tests.test_ui import settle


def contrast(first, second):
    def luminance(value):
        srgb = [int(value[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in srgb]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    bright, dark = sorted([luminance(first), luminance(second)], reverse=True)
    return (bright + 0.05) / (dark + 0.05)


def test_editor_text_tokens_have_readable_contrast():
    for foreground, background in [
        ("text", "canvas"),
        ("text", "panel"),
        ("text", "control"),
        ("text", "inset"),
        ("muted", "panel"),
        ("muted", "header"),
        ("accent", "accent_tone"),
        ("accent_ink", "accent"),
        ("danger", "control"),
        ("text", "progress"),
        ("text", "clip_muted"),
    ]:
        assert contrast(T[foreground], T[background]) >= 4.5, (foreground, background)
    for mark, tone, _ in TRACK_STYLE.values():
        assert contrast(T["text"], tone) >= 4.5
        assert contrast(mark, tone) >= 3
    assert contrast(T["focus"], T["control"]) >= 3
    assert all(Path(path).is_file() for path in ICONS.values())


def test_toolbars_reflow_without_clipping_and_edit_at_small_width(app, monkeypatch):
    window = MainWindow()
    monkeypatch.setattr(window, "discard", lambda: True)
    window.show()
    names = [
        "newProject",
        "openProject",
        "save",
        "saveAs",
        "demo",
        "exportVideo",
        "importMedia",
        "home",
        "previous",
        "play",
        "next",
        "end",
        "undo",
        "redo",
        "addText",
        "splitClip",
        "deleteClip",
        "addTrack",
        "trackUp",
        "trackDown",
        "removeTrack",
        "applyClip",
    ]
    try:
        for width, height in [(1440, 900), (1024, 720), (800, 650)]:
            window.resize(width, height)
            QTest.qWait(40)
            QApplication.processEvents()
            for name in names:
                button = window.findChild(QPushButton, name)
                assert button is not None and button.isVisible(), name
                assert button.accessibleName(), name
                assert button.parentWidget().rect().contains(button.geometry()), (name, width)
            for toolbar in window.findChildren(ToolbarRow):
                layout = toolbar.layout()
                assert isinstance(layout, ToolbarLayout)
                widgets = [layout.itemAt(i).widget() for i in range(layout.count())]
                shown = [w for w in widgets if w and w.isVisible()]
                for i, left in enumerate(shown):
                    for right in shown[i + 1 :]:
                        assert not left.geometry().intersects(right.geometry()), (
                            left.objectName(),
                            right.objectName(),
                            width,
                        )
                assert toolbar.height() >= layout.heightForWidth(toolbar.width())
        window.quality.setCurrentIndex(3)
        QTest.qWait(40)
        assert window.bitrate.isVisible()
        assert window.bitrate.parentWidget().rect().contains(window.bitrate.geometry())
        # Use the actual controls after reflow rather than testing just style data.
        QTest.mouseClick(window.findChild(QPushButton, "addText"), Qt.MouseButton.LeftButton)
        settle(window)
        window.seek(10)
        settle(window)
        QTest.mouseClick(window.findChild(QPushButton, "splitClip"), Qt.MouseButton.LeftButton)
        settle(window)
        assert [clip.length for clip in window.project.tracks[0].clips] == [10, 80]
    finally:
        window.close()
        app.processEvents()


def test_editor_fits_a_small_800x650_window_with_every_feature(app):
    # Media tools added after the redesign (VOICEVOX, AI footage) must not force the
    # window to grow past a small laptop screen. The media panel scrolls instead.
    window = MainWindow()
    window.show()
    try:
        window.resize(800, 650)
        QTest.qWait(40)
        QApplication.processEvents()
        assert window.width() <= 800 and window.height() <= 650
        for name in ["importMedia", "editCredits", "relink", "removeMedia", "addClip", "voicevox", "scene"]:
            button = window.findChild(QPushButton, name)
            assert button is not None and not button.isHidden(), name
            assert button.width() >= button.minimumSizeHint().width(), name
    finally:
        window.close()
        app.processEvents()
