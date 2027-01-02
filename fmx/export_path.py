"""Editable MP4 suggestions. Only storage.output may commit the chosen destination."""

import os
from datetime import datetime
from pathlib import Path, PureWindowsPath
from threading import Lock

from PySide6.QtCore import QStandardPaths

from . import storage
from .model import require


def movies_folder():
    if os.name != "nt":
        return QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MoviesLocation)

    import ctypes
    from uuid import UUID

    # FOLDERID_Videos. Resolve redirection without creating or probing the target.
    videos = UUID("18989b1d-99b5-455b-841c-ab7c74e4ddfc")
    guid = (ctypes.c_ubyte * 16).from_buffer_copy(videos.bytes_le)
    path = ctypes.c_void_p()
    try:
        result = ctypes.windll.shell32.SHGetKnownFolderPath(
            ctypes.byref(guid),
            0x4000,
            None,
            ctypes.byref(path),  # KF_FLAG_DONT_VERIFY
        )
        return ctypes.wstring_at(path) if result == 0 and path.value else ""
    finally:
        if path.value:
            ctypes.windll.ole32.CoTaskMemFree(path)


def accessible(folder, *, writing):
    if not folder.is_dir():
        return False
    if os.name != "nt":
        return os.access(folder, os.R_OK | os.X_OK | (os.W_OK if writing else 0))

    import ctypes
    from ctypes import wintypes

    # os.access(W_OK) does not check directory ACLs on Windows. Request list,
    # add-file and add-subdirectory (the export scratch folder) on an existing
    # directory handle. Do not follow a reparse point or write a test file.
    kernel = ctypes.WinDLL("kernel32")
    open_dir = kernel.CreateFileW
    open_dir.restype = wintypes.HANDLE
    open_dir.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    access = 0x0001 | (0x0002 | 0x0004 if writing else 0)
    handle = open_dir(str(folder), access, 7, None, 3, 0x02000000 | 0x00200000, None)
    if handle == wintypes.HANDLE(-1).value:
        return False
    kernel.CloseHandle(wintypes.HANDLE(handle))
    return True


def initial_folder(*, writing=True):
    # Check the path and local drive first, before any filesystem lookup.
    try:
        folder = storage.local(movies_folder())
        if accessible(folder, writing=writing):
            return folder
    except (OSError, ValueError):
        pass
    # A browsable home is still a safe starting point on a read-only profile.
    # The user can navigate to a writable folder in the save dialog.
    try:
        home = storage.local(Path.home())
        if accessible(home, writing=False):
            return home
    except (OSError, ValueError, RuntimeError):
        pass
    raise ValueError("ビデオとホームフォルダーを利用できません。保存先の接続と権限を確認してください。")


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


def suggest_mp4(folder=None):
    return suggestions.next(initial_folder() if folder is None else folder)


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
