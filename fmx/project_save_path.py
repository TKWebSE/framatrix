"""Read-only editable project save names; actual writes stay in storage.save."""

import re
import unicodedata
from datetime import datetime
from pathlib import Path, PureWindowsPath

from .model import require

UNTITLED = "無題プロジェクト"


def safe_name(value):
    if not isinstance(value, str):
        return UNTITLED
    text = unicodedata.normalize("NFC", value)
    # Avoid nesting our own earlier timestamp on successive Save As dialogs.
    text = re.sub(r"^\d{6}_\d{4}_", "", text)
    if re.fullmatch(r"Project-\d{8}-\d{6}(?:-\d{3})?", text):
        return UNTITLED
    text = "".join("_" if ord(c) < 32 or c in '<>:"/\\|?*' else c for c in text)
    text = text.strip(" ._")
    # Keep the complete filename short, including UTF-16 surrogate pairs on Windows.
    shortened = ""
    units = 0
    for char in text:
        size = 2 if ord(char) > 0xFFFF else 1
        if units + size > 56:
            break
        shortened += char
        units += size
    text = shortened.rstrip(" ._")
    if not text or PureWindowsPath(text).is_reserved() or any(0xD800 <= ord(c) <= 0xDFFF for c in text):
        return UNTITLED
    return text


def project_name(project, path):
    if project.promotion is not None:
        return project.promotion.title
    if path is not None:
        path = Path(path)
        return path.parent.name if path.name.casefold() == "project.fmx" else path.stem
    return UNTITLED


def suggest_fmx(folder, name, *, now=None):
    folder = Path(folder)
    stamp = (datetime.now() if now is None else now).strftime("%y%m%d_%H%M")
    name = safe_name(name)
    for i in range(1000):
        suffix = f"_{i:03d}" if i else ""
        path = folder / f"{stamp}_{name}{suffix}.fmx"
        try:
            path.lstat()  # Skip existing files, directories and broken links.
        except FileNotFoundError:
            return str(path)
    require(False, "同名の候補が多すぎます。別のプロジェクト名または保存先を指定してください。")
