"""Exercise the real application startup in a fresh Qt process."""

import os
import runpy
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon, QImage
from PySide6.QtWidgets import QApplication, QMainWindow


def test_icon_assets(app):
    assets = Path(__file__).resolve().parents[1] / "fmx" / "assets"
    png = QImage(str(assets / "FRAMATRIX-icon.png"))
    assert png.width() == png.height() == 1254 and png.hasAlphaChannel()
    ico = QIcon(str(assets / "FRAMATRIX.ico"))
    sizes = [16, 24, 32, 48, 64, 128, 256]
    assert sorted((s.width(), s.height()) for s in ico.availableSizes()) == [(n, n) for n in sizes]
    for n in sizes:
        assert not ico.pixmap(n, n).isNull()


def test_editor_inherits_application_icon(tmp_path):
    root = Path(__file__).resolve().parents[1]
    subprocess.run(
        [sys.executable, str(Path(__file__).resolve())],
        env={**os.environ, "PYTHONPATH": str(root)},
        cwd=tmp_path,
        check=True,
        timeout=30,
    )


if __name__ == "__main__":
    from unittest.mock import Mock

    from fmx import voice_start

    # This subprocess has no pytest fixtures. Never consult a real registration.
    voice_start.read_setting = lambda: None
    voice_start.launch = Mock(side_effect=AssertionError("unexpected engine startup"))
    execute = QApplication.exec

    def inspect_window(app):
        app.processEvents()
        editor = next(w for w in app.topLevelWidgets() if isinstance(w, QMainWindow))
        assert not editor.voice_service.approved and not editor.voice_service.job
        voice_start.launch.assert_not_called()
        assert editor.isVisible() and "FRAMATRIX" in editor.windowTitle()
        for icon in (app.windowIcon(), editor.windowIcon(), editor.windowHandle().icon()):
            assert not icon.pixmap(32, 32).isNull()
            assert any(s.width() == 1254 for s in icon.availableSizes())
        if app.platformName() == "windows":
            import ctypes
            from ctypes import wintypes

            send = ctypes.windll.user32.SendMessageW
            send.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
            send.restype = wintypes.HICON
            assert send(int(editor.winId()), 0x007F, 0, 0)  # WM_GETICON, ICON_SMALL (title bar)
        QTimer.singleShot(0, editor.close)
        return execute()

    QApplication.exec = inspect_window
    runpy.run_module("fmx", run_name="__main__")
