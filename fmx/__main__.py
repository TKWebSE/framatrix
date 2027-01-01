import sys
from pathlib import Path

from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication

from . import fonts
from .ui import MainWindow


def main():
    if sys.platform == "win32":
        import ctypes

        # Keep the editor separate from other Python applications on the taskbar.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TKWebSE.FRAMATRIX.Desktop")
    app = QApplication([sys.argv[0]])
    app.setApplicationName("FRAMATRIX")
    assets = Path(__file__).with_name("assets")
    icon = QIcon(str(assets / "FRAMATRIX.ico"))
    icon.addFile(str(assets / "FRAMATRIX-icon.png"))
    app.setWindowIcon(icon)
    app.setStyle("Fusion")
    QLocale.setDefault(QLocale(QLocale.Language.Japanese))
    translator = QTranslator(app)
    if translator.load("qtbase_ja", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(translator)
    font = QFont()
    font.setFamilies(["Yu Gothic UI", "Meiryo", "Noto Sans CJK JP"])
    app.setFont(font)
    # Register the bundled caption fonts on the GUI thread before any preview or export.
    fonts.load()
    window = MainWindow()
    window.showMaximized()
    window.prepare_voice()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
