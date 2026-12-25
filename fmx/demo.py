"""An editable, silent miniature scene. All artwork is constructed locally."""

from pathlib import Path
from random import Random
from tempfile import mkdtemp

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPolygonF

from . import storage
from .model import Asset, Clip, Key, Project, Track


def landscape(path, night=False):
    image = QImage(1920, 1080, QImage.Format.Format_RGB32)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    rng = Random(378)
    sky = QLinearGradient(0, 0, 0, 742)
    colors = ("#0c1939", "#3b4c89", "#9272a7") if night else ("#302958", "#cc6076", "#ffb777")
    for position, color in zip((0, 0.57, 1), colors, strict=True):
        sky.setColorAt(position, QColor(color))
    p.fillRect(0, 0, 1920, 1080, sky)
    if night:
        for _ in range(340):
            r = rng.uniform(0.6, 2.3)
            p.setBrush(QColor(255, 246, 220, rng.randint(60, 235)))
            p.drawEllipse(QPointF(rng.randrange(1920), rng.randrange(620)), r, r)
    p.setBrush(QColor("#f0e5db" if night else "#ffdc9e"))
    p.drawEllipse(QPointF(1410, 312 if night else 438), 107 if night else 174, 107 if night else 174)
    for x, y, width in [(75, 235, 390), (1280, 383, 560), (1040, 466, 440), (120, 545, 560)]:
        for i in range(6):
            p.fillRect(
                x + rng.randrange(-105, 105),
                y + i * 7,
                rng.randrange(60, width),
                3 + i,
                QColor(255, 215, 207, 28),
            )
    for y, color in [
        (515, "#64476c" if not night else "#384372"),
        (610, "#493960" if not night else "#292955"),
        (695, "#282745" if not night else "#141e3b"),
    ]:
        points = [QPointF(x, y + rng.randrange(-68, 67)) for x in range(0, 2100, 120)]
        points += [QPointF(2040, 900), QPointF(0, 900)]
        p.setBrush(QColor(color))
        p.drawPolygon(QPolygonF(points))
    lake = QLinearGradient(0, 744, 0, 1080)
    lake.setColorAt(0, QColor("#50538c" if night else "#eb8b87"))
    lake.setColorAt(1, QColor("#0c1937" if night else "#633f67"))
    p.fillRect(0, 744, 1920, 336, lake)
    for _ in range(1000):
        x, y = rng.randrange(1920), rng.randrange(744, 1080)
        p.fillRect(x, y, rng.randrange(10, 100), 2, QColor(28, 32, 70, 34))
    for _ in range(140):
        x, y = rng.gauss(1400, 110), rng.randrange(746, 1080)
        p.fillRect(int(x), y, rng.randrange(12, 90), 3, QColor(255, 227, 192, 64))
    p.end()
    if not image.save(str(path)):
        raise OSError("サンプル画像を保存できません")


def train(path):
    image = QImage(1920, 1080, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    q = QPainter(image)
    q.setRenderHint(QPainter.RenderHint.Antialiasing)
    q.setPen(Qt.PenStyle.NoPen)
    for x in range(170, 1700, 264):
        q.setBrush(QColor("#17243b"))
        q.drawRoundedRect(x, 810, 257, 87, 17, 17)
        q.fillRect(x, 873, 257, 7, QColor("#dd655a"))
        q.fillRect(x + 75, 801, 117, 12, QColor("#17243b"))
        for i in range(8):
            q.fillRect(x + 13 + 30 * i, 831, 21, 28, QColor("#ffe3ac" if i % 3 else "#f3b27c"))
    q.end()
    if not image.save(str(path)):
        raise OSError("サンプル画像を保存できません")


def bridge(path):
    image = QImage(1920, 1080, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    q = QPainter(image)
    ink = QColor("#121b34")
    q.fillRect(0, 892, 1920, 28, ink)
    q.fillRect(0, 953, 1920, 12, ink)
    q.fillRect(0, 897, 1920, 3, QColor("#3d3a57"))
    for x in range(0, 1921, 240):
        q.fillRect(x - 16, 911, 32, 169, ink)
        q.fillRect(x - 28, 966, 56, 14, ink)
        q.setPen(Qt.PenStyle.NoPen)
        q.setBrush(ink)
        for dx in range(0, 240, 60):
            left = x + dx
            right = left + 60
            y = 915 if dx % 120 else 960
            y2 = 960 if dx % 120 else 915
            q.drawPolygon(
                QPolygonF(
                    [
                        QPointF(left - 7, y),
                        QPointF(right - 7, y2),
                        QPointF(right + 7, y2),
                        QPointF(left + 7, y),
                    ]
                )
            )
    q.end()
    if not image.save(str(path)):
        raise OSError("サンプル画像を保存できません")


def create(directory):
    root = Path(mkdtemp(prefix="FMX-", dir=storage.local(directory)))
    files = [root / name for name in ("夕暮れ.png", "夜空.png", "列車.png", "鉄橋.png")]
    landscape(files[0])
    landscape(files[1], night=True)
    train(files[2])
    bridge(files[3])
    p = Project(background="#111a32", assets=[Asset(str(f), "image", 0, 1920, 1080) for f in files])
    p.tracks[2].clips = [
        Clip(asset=0, length=510, keys=[Key(0, 0, 0, 1, 1), Key(509, -28, 0, 1.055, 1)]),
        Clip(
            asset=1,
            start=390,
            length=510,
            transition=120,
            fade_out=45,
            keys=[Key(0, -28, 0, 1.055, 1), Key(509, 0, 0, 1, 1)],
        ),
    ]
    p.tracks[1].clips = [
        Clip(asset=2, start=15, length=462, keys=[Key(0, -1780, 0, 1, 1), Key(461, 1780, 0, 1, 1)]),
        Clip(asset=2, start=545, length=340, keys=[Key(0, 1780, 0, 1, 1), Key(339, -1780, 0, 1, 1)]),
    ]
    for start, length, text in [
        (0, 251, "夕暮れの旅"),
        (277, 283, "街に灯りがともる頃"),
        (609, 260, "夜空を渡る"),
    ]:
        p.tracks[0].clips.append(
            Clip(
                start=start,
                length=length,
                text=text,
                size=96,
                outline=0,
                box=False,
                fade_out=22,
                color="#fff6e4",
                keys=[
                    Key(0, -410, -65, 0.95, 0.1),
                    Key(30, -410, -108, 1, 1),
                    Key(length - 1, -410, -108, 1.04, 1),
                ],
            )
        )
    p.tracks.insert(2, Track("overlay", "鉄橋", [Clip(asset=3, length=900, fade_out=45)]))
    p.tracks.insert(
        1,
        Track(
            "subtitle",
            "見出し",
            [
                Clip(
                    text="F R A M A T R I X     /     0 1",
                    size=33,
                    outline=0,
                    box=False,
                    x=-410,
                    y=-225,
                    length=880,
                    fade_out=35,
                    color="#ffdcab",
                )
            ],
        ),
    )
    path = root / "夕暮れの旅.fmx"
    storage.save(p, path)
    return path
