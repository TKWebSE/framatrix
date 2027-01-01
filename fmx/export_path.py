"""Editable MP4 suggestions. Only storage.output may commit the chosen destination."""

from datetime import datetime
from pathlib import Path, PureWindowsPath
from threading import Lock

from PySide6.QtWidgets import QFileDialog

from . import storage
from .model import require


def initial_folder():
    # Supplying a basename alone resets Qt's last directory to the working directory.
    folder = QFileDialog().directory().absolutePath()
    try:
        path = storage.local(folder)
        if path.is_dir():
            return path
    except (ValueError, OSError):
        pass
    return storage.local(Path.cwd())


class Suggestions:
    """Share a same-second sequence across editor windows without creating placeholder files."""

    def __init__(self):
        self.lock = Lock()
        self.last = None
        self.index = 0

    def next(self, folder):
        with self.lock:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            if self.last != (folder, stamp):
                self.last = folder, stamp
                self.index = 0
            while True:
                suffix = f"_{self.index:03d}" if self.index else ""
                self.index += 1
                path = folder / f"{stamp}{suffix}.mp4"
                try:
                    path.lstat()  # Also skip broken links and directories with this name.
                except FileNotFoundError:
                    return str(path)


suggestions = Suggestions()


def suggest_mp4():
    return suggestions.next(initial_folder())


def mp4_destination(name):
    # Check the raw selection before adding an extension could mask a trailing dot/space.
    path = storage.check_path(name)
    require(
        not name.endswith(("/", "\\", ".", " "))
        and not any(c in path.name for c in '<>:"/\\|?*')
        and not PureWindowsPath(path.name).is_reserved()
        and path.name.lower() != ".mp4",
        "動画名に予約名・使用できない文字・末尾の空白やピリオドは使えません",
    )
    return storage.local(path if path.suffix else name + ".mp4")
