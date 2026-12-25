"""A frame-addressed, scrollable timeline with fixed track headers."""

import math
from pathlib import Path

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractScrollArea

from .model import snap

COLORS = {
    "subtitle": "#ffc779",
    "overlay": "#ac9afe",
    "video": "#5bb3f8",
    "narration": "#50d3bc",
    "bgm": "#8ecc90",
}


def timecode(frame, fps):
    seconds, f = divmod(frame, fps)
    return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}:{f:02}"


class Timeline(QAbstractScrollArea):
    selected = Signal(int, int)
    seek = Signal(int)
    toggle = Signal(int)
    edited = Signal(int, int, int, int, str)
    left, top, row = 146, 32, 39

    def __init__(self):
        super().__init__()
        self.setObjectName("timeline")
        self.project = None
        self.lane, self.clip, self.head = -1, -1, 0
        self.zoom = 3.0
        self.snapping = True
        self.drag = None
        self.setMinimumHeight(166)
        self.setMouseTracking(True)
        self.setToolTip(
            "目盛りをクリックして移動。クリップ中央で移動、両端でトリム。左端の丸で表示・消音を切替。"
        )

    def sync(self, project, lane, clip):
        if project is not self.project:
            self.drag = None
        self.project, self.lane, self.clip = project, lane, clip
        self.bounds()
        self.viewport().update()

    def bounds(self):
        if self.project is None:
            return
        area = self.viewport().size()
        for bar, length, window in (
            (
                self.horizontalScrollBar(),
                (self.project.duration + self.project.fps * 8) * self.zoom,
                area.width() - self.left,
            ),
            (self.verticalScrollBar(), len(self.project.tracks) * self.row, area.height() - self.top),
        ):
            bar.setPageStep(max(1, window))
            bar.setRange(0, max(0, int(length - window)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.bounds()

    def scrollContentsBy(self, dx, dy):
        self.viewport().update()

    def horizontal(self, f):
        return self.left + round(f * self.zoom) - self.horizontalScrollBar().value()

    def vertical(self, lane):
        return self.top + lane * self.row - self.verticalScrollBar().value()

    def at(self, x):
        return max(0, round((x - self.left + self.horizontalScrollBar().value()) / self.zoom))

    def follow(self, index, move=True):
        self.head = index
        x = self.horizontal(index)
        if move and (x < self.left or x > self.viewport().width() - 12):
            self.horizontalScrollBar().setValue(round(index * self.zoom) - 36)
        self.viewport().update()

    def rect(self, i, c):
        return QRect(
            self.horizontal(c.start),
            self.vertical(i) + 4,
            max(3, round(c.length * self.zoom) - 1),
            self.row - 8,
        )

    def label(self, p, rect, text, color, center=False):
        p.setPen(QColor(color))
        flags = Qt.AlignmentFlag.AlignVCenter | (
            Qt.AlignmentFlag.AlignHCenter if center else Qt.AlignmentFlag.AlignLeft
        )
        p.drawText(
            rect, flags, p.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, max(0, rect.width()))
        )

    def paintEvent(self, event):
        if self.project is None:
            return
        p = QPainter(self.viewport())
        w, h = self.viewport().width(), self.viewport().height()
        p.fillRect(0, 0, w, h, QColor("#12151b"))
        fps = self.project.fps
        step = (
            next(
                (n for n in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1200) if n * fps * self.zoom >= 68),
                3600,
            )
            * fps
        )
        for f in range(math.ceil(self.at(self.left) / step) * step, self.at(w) + 1, step):
            x = self.horizontal(f)
            p.fillRect(x, 26, 1, h, QColor("#30353e"))
            sec = f // fps
            self.label(p, QRect(x + 4, 0, 72, 27), f"{sec // 60:02}:{sec % 60:02}", "#929cae")
            for k in range(1, 5):
                p.fillRect(x + round(k * step * self.zoom / 5), 23, 1, 5, QColor("#424c5e"))
        self.label(p, QRect(14, 0, 125, 30), f"TRACKS   {len(self.project.tracks):02}", "#8591a5")
        p.setClipRect(0, self.top, w, h)
        for i, track in enumerate(self.project.tracks):
            y = self.vertical(i)
            if y + self.row < self.top or y > h:
                continue
            color = QColor(COLORS[track.kind])
            if track.muted:
                color = QColor("#7d8793")
            if self.lane == i:
                p.fillRect(0, y, w, self.row, QColor("#202733"))
            p.fillRect(0, y, w, 1, QColor("#2a303a"))
            for j, c in enumerate(track.clips):
                r = self.rect(i, c)
                if r.right() < self.left or r.left() > w:
                    continue
                chosen = (i, j) == (self.lane, self.clip)
                p.setBrush(color.darker(210 if chosen else 280))
                p.setPen(QPen(QColor("white") if chosen else color.darker(136), 2 if chosen else 1))
                p.drawRoundedRect(r, 4, 4)
                p.fillRect(r.x() + 2, r.y() + 3, 3, r.height() - 6, color)
                name = (
                    c.text.replace("\n", " ")
                    if c.asset is None
                    else Path(self.project.assets[c.asset].path).name
                )
                self.label(p, r.adjusted(9, 0, -5, -2), name, "#f4f6fc")
                for k in c.keys:
                    p.fillRect(
                        self.horizontal(c.start + k.frame) - 1, r.bottom() - 3, 4, 4, QColor("#ffdc76")
                    )
            p.fillRect(
                0, y + 1, self.left, self.row - 1, QColor("#282f3b" if self.lane == i else "#1b2029")
            )
            p.setPen(color)
            p.setBrush(Qt.BrushStyle.NoBrush if track.muted else color)
            p.drawEllipse(14, y + 15, 10, 10)
            self.label(
                p,
                QRect(34, y, self.left - 39, self.row),
                track.name,
                "#8d96a4" if track.muted else "#e5eaf1",
            )
        p.setClipping(False)
        x = self.horizontal(self.head)
        if x >= self.left:
            p.fillRect(x, 20, 2, h, QColor("#ff7869"))
            p.fillRect(x - 4, 19, 10, 9, QColor("#ff7869"))
        if self.drag and self.drag[0] != "seek":
            mode, lane, j, _, other, pos = self.drag
            c = self.project.tracks[lane].clips[j]
            left = c.start if mode == "right" else pos
            right = c.end if mode == "left" else pos if mode == "right" else pos + c.length
            p.setPen(QPen(QColor("#63e3cb"), 2, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(
                self.horizontal(left),
                self.vertical(other) + 3,
                round((right - left) * self.zoom),
                self.row - 6,
            )
        p.end()

    def lane_at(self, y):
        return (y - self.vertical(0)) // self.row

    def keyPressEvent(self, event):
        # Let the editor step frames instead of scrolling the viewport by one pixel.
        if event.modifiers() == Qt.KeyboardModifier.NoModifier and event.key() in (
            Qt.Key.Key_Left,
            Qt.Key.Key_Right,
        ):
            event.ignore()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, e):
        x, y = e.position().toPoint().toTuple()
        lane = self.lane_at(y)
        if y >= self.top and 0 <= lane < len(self.project.tracks):
            if x < self.left:
                self.selected.emit(lane, -1)
                if x < 31:
                    self.toggle.emit(lane)
                return
            clips = self.project.tracks[lane].clips
            order = list(reversed(range(len(clips))))
            if (
                e.modifiers() & Qt.KeyboardModifier.ShiftModifier
                and lane == self.lane
                and self.clip in order
            ):
                pivot = order.index(self.clip) + 1
                order = order[pivot:] + order[:pivot]
            for i in order:
                c = clips[i]
                r = self.rect(lane, c)
                if r.contains(x, y):
                    self.selected.emit(lane, i)
                    edge = min(6, r.width() // 4)
                    mode = "left" if x - r.left() < edge else "right" if r.right() - x < edge else "move"
                    self.drag = (mode, lane, i, x, lane, c.end if mode == "right" else c.start)
                    return
            self.selected.emit(lane, -1)
        if x >= self.left:
            self.drag = ("seek",)
            self.seek.emit(self.at(x))

    def mouseMoveEvent(self, e):
        x, y = e.position().toPoint().toTuple()
        if not self.drag:
            return
        if self.drag[0] == "seek":
            self.seek.emit(self.at(x))
            return
        mode, lane, j, origin, _, _ = self.drag
        c = self.project.tracks[lane].clips[j]
        other = min(len(self.project.tracks) - 1, max(0, self.lane_at(y))) if mode == "move" else lane
        pos = (c.end if mode == "right" else c.start) + round((x - origin) / self.zoom)
        if self.snapping:
            points = {0, self.head}
            for t in self.project.tracks:
                for a in t.clips:
                    if a is not c:
                        points.update((a.start, a.end))
            if mode == "move":
                points |= {f - c.length for f in points}
            pos = snap(pos, points, 7 / self.zoom)
        if mode != "move":
            pos = max(c.start + (mode == "right"), min(c.end - (mode == "left"), pos))
        self.drag = (mode, lane, j, origin, other, max(0, pos))
        self.viewport().update()

    def mouseReleaseEvent(self, e):
        drag, self.drag = self.drag, None
        if drag and drag[0] != "seek":
            mode, lane, j, origin, other, pos = drag
            if abs(e.position().x() - origin) >= 2 or other != lane:
                self.edited.emit(lane, j, other, pos, mode)
        self.viewport().update()
