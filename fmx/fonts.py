"""Caption fonts bundled with FRAMATRIX and the system fallback.

Every bundled face is licensed under the SIL Open Font License 1.1. Its license text sits
next to the font file in fmx/assets/fonts. The fonts are used as they are, never modified.
Qt is imported lazily so the timeline model can check keys without a GUI.
Projects store the stable key below, not a family name, so a file stays portable.
"""

from dataclasses import dataclass
from pathlib import Path
from threading import Lock

FOLDER = Path(__file__).with_name("assets") / "fonts"
# The original caption look: the installed Japanese UI font, drawn bold.
SYSTEM = ["Yu Gothic UI", "Meiryo", "Noto Sans CJK JP", "Noto Sans JP"]


@dataclass(frozen=True)
class Face:
    key: str
    label: str
    file: str = ""
    weight: int = 400
    author: str = ""


FACES = (
    Face("", "標準（游ゴシック・太字）"),
    Face(
        "dela-gothic-one",
        "Dela Gothic One — 極太ゴシック",
        "DelaGothicOne/DelaGothicOne-Regular.ttf",
        author="The Dela Gothic Project Authors",
    ),
    Face(
        "zen-kaku-gothic-new-black",
        "Zen Kaku Gothic New Black — 太いゴシック",
        "ZenKakuGothicNew/ZenKakuGothicNew-Black.ttf",
        900,
        "The Zen Kaku Gothic Project Authors",
    ),
    Face(
        "zen-maru-gothic-black",
        "Zen Maru Gothic Black — 丸ゴシック",
        "ZenMaruGothic/ZenMaruGothic-Black.ttf",
        900,
        "The Zen Maru Gothic Project Authors",
    ),
    Face(
        "zen-old-mincho-bold",
        "Zen Old Mincho Bold — 明朝",
        "ZenOldMincho/ZenOldMincho-Bold.ttf",
        700,
        "The Zen Old Mincho Project Authors",
    ),
    Face(
        "reggae-one",
        "Reggae One — 力強い見出し",
        "ReggaeOne/ReggaeOne-Regular.ttf",
        author="The Reggae Project Authors",
    ),
    Face(
        "rocknroll-one",
        "RocknRoll One — ポップ",
        "RocknRollOne/RocknRollOne-Regular.ttf",
        author="The RocknRoll Project Authors",
    ),
    Face(
        "yusei-magic",
        "Yusei Magic — 手書きマーカー",
        "YuseiMagic/YuseiMagic-Regular.ttf",
        author="The Yusei Magic Project Authors",
    ),
    Face(
        "dotgothic16",
        "DotGothic16 — ドット",
        "DotGothic16/DotGothic16-Regular.ttf",
        author="The DotGothic16 Project Authors",
    ),
)
KEYS = frozenset(face.key for face in FACES)
_BY_KEY = {face.key: face for face in FACES}
_families = {}
_lock = Lock()


def load():
    """Register the bundled files once. A missing or broken file falls back to the system font."""
    from PySide6.QtGui import QFontDatabase

    with _lock:
        for face in FACES:
            if face.file and face.key not in _families:
                ident = QFontDatabase.addApplicationFont(str(FOLDER / face.file))
                names = QFontDatabase.applicationFontFamilies(ident) if ident >= 0 else []
                _families[face.key] = names[0] if names else None
        return dict(_families)


def available(key):
    """True if the face can draw now. The system face is always available."""
    return not key or load().get(key) is not None


def caption_font(key, size):
    from PySide6.QtGui import QFont

    font = QFont()
    family = load().get(key) if key else None
    if family:
        face = _BY_KEY[key]
        # The system fonts after it only fill characters the face lacks.
        font.setFamilies([family, *SYSTEM])
        font.setWeight(QFont.Weight(face.weight))
    else:
        font.setFamilies(SYSTEM)
        font.setBold(True)
    font.setPixelSize(size)
    return font


def label(key):
    face = _BY_KEY.get(key)
    return face.label if face else key
