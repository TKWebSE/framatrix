"""In-process drags carry no path or asset id supplied by another process."""

from secrets import token_hex

from PySide6.QtCore import QMimeData, Qt
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import QListWidget

FORMAT = "application/x-framatrix-asset"


class AssetList(QListWidget):
    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.active = None
        self.setDragEnabled(True)

    def startDrag(self, actions):
        project = self.editor.project
        rows = self.selectedIndexes()
        if self.active or len(rows) != 1:
            return
        index = rows[0].row()
        if not 0 <= index < len(project.assets):
            return
        drag = QDrag(self)
        mime = QMimeData()
        token = token_hex(16).encode()
        mime.setData(FORMAT, token)
        drag.setMimeData(mime)
        self.active = (token, project, index, project.assets[index])
        try:
            drag.exec(Qt.DropAction.CopyAction)
        finally:
            self.active = None
            self.editor.timeline.set_placement(None)

    def index_for(self, event):
        if self.active and event.source() is self:
            mime = event.mimeData()
            token, project, index, asset = self.active
            if (
                mime.hasFormat(FORMAT)
                and mime.data(FORMAT) == token
                and not mime.hasUrls()
                and event.possibleActions() & Qt.DropAction.CopyAction
                and project is self.editor.project
                and index < len(project.assets)
                and project.assets[index] is asset
            ):
                return index
        return None
