"""A frame-addressed, scrollable timeline with fixed track headers."""

import math
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygon
from PySide6.QtWidgets import QAbstractScrollArea

from .model import snap
from .workbench_style import TOKENS as T
from .workbench_style import TRACK_STYLE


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
        self.setAccessibleName("タイムライン")
        self.setAccessibleDescription("左右キーでフレーム移動。クリップはドラッグで移動・トリム。")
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
        p.fillRect(0, 0, w, h, QColor(T["inset"]))
        p.fillRect(0, 0, w, self.top, QColor(T["header"]))
        fps = self.project.fps
        visible = [
            (i, track, self.vertical(i))
            for i, track in enumerate(self.project.tracks)
            if self.vertical(i) + self.row >= self.top and self.vertical(i) <= h
        ]

        # Subtle horizontal track rhythm. Draw behind the ruler so major
        # time divisions remain visible even on a selected lane.
        p.setClipRect(0, self.top, w, max(0, h - self.top))
        for i, _, y in visible:
            fill = T["row_selected"] if self.lane == i else T["row_alt"] if i % 2 else T["inset"]
            p.fillRect(0, y, w, self.row, QColor(fill))
            p.fillRect(0, y, w, 1, QColor(T["line"]))
        p.setClipping(False)

        step = (
            next(
                (n for n in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1200) if n * fps * self.zoom >= 68),
                3600,
            )
            * fps
        )
        p.setClipRect(self.left, 0, max(0, w - self.left), h)
        for f in range(math.ceil(self.at(self.left) / step) * step, self.at(w) + 1, step):
            x = self.horizontal(f)
            p.fillRect(x, 24, 1, h - 24, QColor(T["grid"]))
            sec = f // fps
            self.label(p, QRect(x + 5, 0, 70, 25), f"{sec // 60:02}:{sec % 60:02}", T["muted"])
            for k in range(1, 5):
                p.fillRect(x + round(k * step * self.zoom / 5), 24, 1, 5, QColor(T["muted_mark"]))
        p.setClipping(False)

        # The clip canvas is clipped to the right of the fixed track headers.
        p.setClipRect(self.left, self.top, max(0, w - self.left), max(0, h - self.top))
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        for i, track, _ in visible:
            mark, tone, border = TRACK_STYLE[track.kind]
            if track.muted:
                mark, tone, border = T["muted_mark"], T["clip_muted"], T["border"]
            for j, c in enumerate(track.clips):
                r = self.rect(i, c)
                if r.right() < self.left or r.left() > w:
                    continue
                chosen = (i, j) == (self.lane, self.clip)
                p.setBrush(QColor(tone))
                p.setPen(QPen(QColor(T["text"] if chosen else border), 2 if chosen else 1))
                p.drawRoundedRect(r, 4, 4)
                # Rounded shape and a type-colour marker; the selected outline
                # and two visible trim grips are not distinguished by hue alone.
                if r.width() > 7:
                    p.fillRect(r.x() + 3, r.y() + 4, 3, r.height() - 8, QColor(mark))
                if chosen and r.width() > 27:
                    for x in (r.left() + 8, r.right() - 6):
                        p.fillRect(x, r.center().y() - 5, 1, 10, QColor(T["text"]))
                name = (
                    c.text.replace("\n", " ")
                    if c.asset is None
                    else Path(self.project.assets[c.asset].path).name
                )
                self.label(
                    p, r.adjusted(14 if chosen else 10, 0, -9 if chosen else -5, -2), name, T["text"]
                )
                for k in c.keys:
                    x = self.horizontal(c.start + k.frame)
                    if self.left <= x <= w:
                        y = r.bottom() - 4
                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(QColor(T["key"]))
                        p.drawPolygon(
                            QPolygon(
                                [QPoint(x, y - 3), QPoint(x + 3, y), QPoint(x, y + 3), QPoint(x - 3, y)]
                            )
                        )
        p.setClipping(False)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        # Header is separated from media content; the original track mute
        # hitbox (left 31px) and lane coordinates remain unchanged.
        p.setClipRect(0, self.top, self.left, max(0, h - self.top))
        for i, track, y in visible:
            mark = T["muted_mark"] if track.muted else TRACK_STYLE[track.kind][0]
            p.fillRect(
                0,
                y + 1,
                self.left,
                self.row - 1,
                QColor(T["row_selected"] if self.lane == i else T["panel"]),
            )
            if self.lane == i:
                p.fillRect(0, y + 1, 2, self.row - 2, QColor(T["accent"]))
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setPen(QPen(QColor(mark), 1))
            p.setBrush(Qt.BrushStyle.NoBrush if track.muted else QColor(mark))
            p.drawEllipse(13, y + 14, 10, 10)
            if track.muted:
                self.label(p, QRect(self.left - 36, y, 31, self.row), "OFF", T["muted"], True)
            self.label(
                p,
                QRect(32, y, self.left - (72 if track.muted else 37), self.row),
                track.name,
                T["muted"] if track.muted else T["text"],
            )
        p.setClipping(False)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.fillRect(self.left - 1, 0, 1, h, QColor(T["border"]))
        p.fillRect(0, self.top - 1, w, 1, QColor(T["border"]))
        p.fillRect(0, 0, self.left - 1, self.top - 1, QColor(T["header"]))
        self.label(
            p,
            QRect(12, 0, self.left - 20, self.top),
            f"トラック  {len(self.project.tracks):02}",
            T["muted"],
        )

        x = self.horizontal(self.head)
        if self.left <= x <= w:
            p.setClipRect(self.left, 0, max(0, w - self.left), h)
            p.fillRect(x, 21, 2, h, QColor(T["playhead"]))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(T["playhead"]))
            p.drawPolygon(
                QPolygon(
                    [
                        QPoint(x - 5, 19),
                        QPoint(x + 6, 19),
                        QPoint(x + 6, 24),
                        QPoint(x + 1, 29),
                        QPoint(x - 5, 24),
                    ]
                )
            )
            p.setClipping(False)
        if self.drag and self.drag[0] != "seek":
            mode, lane, j, _, other, pos = self.drag
            c = self.project.tracks[lane].clips[j]
            left = c.start if mode == "right" else pos
            right = c.end if mode == "left" else pos if mode == "right" else pos + c.length
            p.setClipRect(self.left, self.top, max(0, w - self.left), max(0, h - self.top))
            p.setPen(QPen(QColor(T["accent"]), 2, Qt.PenStyle.DashLine))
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
