"""Readable suggestions only. The exclusive WAV transaction still owns publication."""

import unicodedata
from datetime import datetime

from . import storage
from .model import require


def component(text, fallback):
    cleaned = "".join(
        " " if c in '<>:"/\\|?*.' or unicodedata.category(c).startswith("C") else c
        for c in unicodedata.normalize("NFC", text)
    )
    return "_".join(cleaned.split())[:16].rstrip("_") or fallback


def suggest(folder, speaker, script, assets=(), now=None):
    folder = storage.local(folder)
    reserved = {a.path.casefold() for a in assets}
    prefix = (now or datetime.now()).strftime("%y%m%d_%H%M_")
    first, second = component(speaker, "話者"), component(script, "音声")
    for index in range(1, 1001):
        suffix = (f"_{index:02}" if index > 1 else "") + ".wav"
        while True:
            path = folder / (prefix + first + "_" + second + suffix)
            if len(str(path).encode("utf-16-le")) <= 2 * 250:
                break
            require(max(len(first), len(second)) > 1, "保存先が長すぎます。短い場所を指定してください。")
            if len(first) > len(second):
                first = first[:-1]
            else:
                second = second[:-1]
        if str(path).casefold() in reserved:
            continue
        try:
            path.lstat()
        except FileNotFoundError:
            return storage.local(path)
    raise ValueError("同名の音声が多すぎます。別の保存先を選んでください。")
