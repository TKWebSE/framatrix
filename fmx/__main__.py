import sys

from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from .ui import MainWindow


def main():
    app = QApplication([sys.argv[0]])
    app.setApplicationName("FRAMATRIX")
    app.setStyle("Fusion")
    QLocale.setDefault(QLocale(QLocale.Language.Japanese))
    translator = QTranslator(app)
    if translator.load("qtbase_ja", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(translator)
    font = QFont()
    font.setFamilies(["Yu Gothic UI", "Meiryo", "Noto Sans CJK JP"])
    app.setFont(font)
    window = MainWindow()
    window.showMaximized()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
