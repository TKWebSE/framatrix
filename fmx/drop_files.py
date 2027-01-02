"""Copy-only, single local file targets. Native dialogs remain available."""

from PySide6.QtCore import QEvent, QObject, Qt

from . import storage

IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


class FileDrop(QObject):
    def __init__(self, widget, extensions, accept, error):
        super().__init__(widget)
        self.extensions = extensions
        self.accept = accept
        self.error = error
        widget.setAcceptDrops(True)
        widget.setToolTip("クリックで選択、または PC 内の対応ファイルを1件ドロップ")
        widget.installEventFilter(self)
        self.original = None

    def path(self, event):
        urls = event.mimeData().urls()
        if len(urls) != 1 or not event.possibleActions() & Qt.DropAction.CopyAction:
            raise ValueError("対応するファイルを1件だけ指定してください。")
        url = urls[0]
        if (
            not url.isValid()
            or not url.isLocalFile()
            or url.authority()
            or url.hasQuery()
            or url.hasFragment()
        ):
            raise ValueError("PC 内のファイルだけを使用できます。")
        path = storage.check_path(url.toLocalFile())
        if path.suffix.lower() not in self.extensions:
            raise ValueError("この欄には対応していない形式です。")
        return path

    def eventFilter(self, widget, event):
        kind = event.type()
        if kind not in (
            QEvent.Type.DragEnter,
            QEvent.Type.DragMove,
            QEvent.Type.DragLeave,
            QEvent.Type.Drop,
        ):
            return False
        if kind in (QEvent.Type.DragLeave, QEvent.Type.Drop) and self.original is not None:
            widget.setStyleSheet(self.original)
            self.original = None
        if kind == QEvent.Type.DragLeave:
            return True
        event.ignore()
        if not widget.isEnabled() or not widget.isVisible():
            return True
        try:
            path = self.path(event)
            if kind == QEvent.Type.Drop:
                path = storage.local(path)
                if not path.is_file():
                    raise ValueError("ファイルを確認してください。")
                if self.accept(path) is False:
                    return True
            elif self.original is None:
                self.original = widget.styleSheet()
                widget.setStyleSheet(self.original + " border:2px solid #49D7C2;")
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        except (ValueError, OSError):
            self.error("PC内の対応ファイルを1件だけ指定してください。")
        return True
