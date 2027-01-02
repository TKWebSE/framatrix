"""A frame-addressed, scrollable timeline with fixed track headers."""

import math
from itertools import chain
from pathlib import Path

from PySide6.QtCore import QEvent, QLine, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPolygon
from PySide6.QtWidgets import QAbstractScrollArea

from .model import KINDS, Clip, snap
from .overview import Overview
from .workbench_style import GLASS_LIFT, GLASS_SHADE, TRACK_STYLE
from .workbench_style import TOKENS as T

GLINT = QColor(255, 255, 255, 48)  # The top-edge highlight of a glass clip.
NAME_BACKING = QColor(12, 14, 20, 170)


def timecode(frame, fps):
    seconds, f = divmod(frame, fps)
    return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}:{f:02}"


def asset_clip(project, index, start):
    asset = project.assets[index]
    length = 3 * project.fps if asset.kind == "image" else int(asset.duration * project.fps + 1e-6)
    return Clip(asset=index, start=start, length=length)


class Timeline(QAbstractScrollArea):
    edit_speech = Signal(int, int)
    selected = Signal(int, int)
    extend_selection = Signal(int, int)
    seek = Signal(int)
    toggle = Signal(int)
    edited = Signal(int, int, int, int, str)
    left, top, row = 146, 32, 39

    def __init__(self):
        super().__init__()
        self.setObjectName("timeline")
        self.setAccessibleName("タイムライン")
        self.setAccessibleDescription(
            "左右キーでフレーム移動。ナレーションの単一選択中は Tab で次、Shift+Tab で前。クリップはドラッグで移動・トリム。"
        )
        self.placement = None
        self.project = None
        self.extra = set()
        self.lane, self.clip, self.head = -1, -1, 0
        self.zoom = 3.0
        self.snapping = True
        self.drag = None
        self.hover = None
        self._hit_key = None
        self._hit_entries = ()
        # Waveforms and small pictures of the sources, made in the background.
        self.overview = Overview()
        self.overview.ready.connect(self.viewport().update)
        self.show_overview = True
        self.setMinimumHeight(150)  # Ruler and three track rows.
        self.setMouseTracking(True)
        self.setToolTip(
            "Ctrl＋クリックでコピーするクリップを複数選択。ナレーションの単一選択中は Tab で次、Shift+Tab で前。目盛りをクリックして移動。クリップ中央で移動、両端でトリム。左端の丸で表示・消音を切替。"
        )

    def sync(self, project, lane, clip):
        if project is not self.project:
            self.drag = None
            self.placement = None
            self.overview.forget()
        self.extra.clear()
        self.project, self.lane, self.clip = project, lane, clip
        self.bounds()
        self.viewport().update()

    def bounds(self):
        if self.project is None:
            return
        self._hit_key = None
        self.set_hover(None)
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
        # Existing hover geometry is no longer valid after scrolling.
        if dx:
            self._hit_key = None
        self.set_hover(None, repaint=False)
        self.viewport().update()

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.Leave and hasattr(self, "hover"):
            self.set_hover(None)
        return super().viewportEvent(event)

    def leaveEvent(self, event):
        # Platform styles can deliver Leave to the scroll area itself as
        # well as to its viewport.
        if hasattr(self, "hover"):
            self.set_hover(None)
        super().leaveEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange and not self.isEnabled() and hasattr(self, "hover"):
            self.set_hover(None)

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
                chosen = (i, j) == (self.lane, self.clip) or (i, j) in self.extra
                held = self.drag and self.drag[0] != "seek" and self.drag[1:3] == (i, j)
                hot = self.hover is not None and self.hover[1:] == (i, j)
                fill = QColor(tone)
                if held:
                    fill = fill.darker(119)
                elif hot:
                    fill = fill.lighter(112)
                # Dark glass: a lit top and a shaded bottom give the clip thickness.
                sheen = QLinearGradient(0, r.top(), 0, r.bottom())
                sheen.setColorAt(0, fill.lighter(GLASS_LIFT))
                sheen.setColorAt(0.5, fill)
                sheen.setColorAt(1, fill.darker(GLASS_SHADE))
                p.setBrush(sheen)
                edge = T["text"] if chosen else mark if hot else border
                p.setPen(QPen(QColor(edge), 2 if chosen or hot else 1))
                p.drawRoundedRect(r, 4, 4)
                if r.width() > 12:
                    p.fillRect(r.left() + 4, r.top() + 2, r.width() - 8, 1, GLINT)
                name = (
                    c.text.replace("\n", " ")
                    if c.asset is None
                    else Path(self.project.assets[c.asset].path).name
                )
                if (
                    self.show_overview
                    and c.asset is not None
                    and self.draw_overview(p, r, c, mark, track.muted)
                ):
                    # A dark backing keeps the name readable over pictures and waves.
                    p.save()
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(NAME_BACKING)
                    width = min(r.width() - 12, p.fontMetrics().horizontalAdvance(name) + 10)
                    p.drawRoundedRect(QRect(r.left() + 7, r.center().y() - 9, width, 18), 3, 3)
                    p.restore()
                # Rounded shape and a type-colour marker; the selected outline
                # and two visible trim grips are not distinguished by hue alone.
                if r.width() > 7:
                    p.fillRect(r.x() + 3, r.y() + 4, 3, r.height() - 8, QColor(mark))
                if (chosen or hot) and r.width() > 27:
                    for x in (r.left() + 8, r.right() - 6):
                        p.fillRect(x, r.center().y() - 5, 1, 10, QColor(T["text"]))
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
            header_hot = self.hover in (("track", i, -1), ("mute", i, -1))
            fill = T["row_selected"] if self.lane == i else T["panel"]
            p.fillRect(
                0, y + 1, self.left, self.row - 1, QColor(fill).lighter(114) if header_hot else QColor(fill)
            )
            if self.lane == i:
                p.fillRect(0, y + 1, 2, self.row - 2, QColor(T["accent"]))
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setPen(QPen(QColor(mark), 1))
            p.setBrush(Qt.BrushStyle.NoBrush if track.muted else QColor(mark))
            p.drawEllipse(13, y + 14, 10, 10)
            if self.hover == ("mute", i, -1):
                p.setPen(QPen(QColor(T["hover_edge"]), 1))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(10, y + 11, 16, 16)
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
        if self.placement:
            lane, c = self.placement
            r = self.rect(lane, c)
            p.setClipRect(self.left, self.top, max(0, w - self.left), max(0, h - self.top))
            p.setPen(QPen(QColor(T["accent"]), 2, Qt.PenStyle.DashLine))
            p.fillRect(r, QColor(24, 120, 110, 165))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(r)
            p.drawText(
                r.adjusted(6, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, timecode(c.start, self.project.fps)
            )
        p.end()

    def set_placement(self, target):
        if self.placement != target:
            self.placement = target
            self.viewport().update()

    def place_at(self, index, point):
        x, y = point.toTuple()
        lane = self.lane_at(y)
        project = self.project
        if (
            x < self.left
            or y < self.top
            or not self.viewport().rect().contains(point)
            or not 0 <= lane < len(project.tracks)
        ):
            return None
        asset = project.assets[index]
        if asset.kind not in KINDS[project.tracks[lane].kind]:
            return None
        c = asset_clip(project, index, self.at(x))
        if self.snapping:
            c.start = self.snapped(c.start, c, True)
        if c.length < 1 or c.end > 86400 * project.fps:
            return None
        return lane, c

    def snapped(self, pos, c, moving):
        points = {0, self.head}
        for t in self.project.tracks:
            for a in t.clips:
                if a is not c:
                    points.update((a.start, a.end))
        if moving:
            points |= {f - c.length for f in points}
        return max(0, snap(pos, points, 7 / self.zoom))

    def draw_overview(self, p, r, c, mark, muted):
        """Small pictures of a video or image and the waveform of its sound, inside the clip."""
        a = self.project.assets[c.asset]
        area = r.adjusted(8, 3, -3, -3)
        left, right = max(area.left(), self.left), min(area.right(), self.viewport().width())
        if right <= left or area.height() < 8:
            return False
        scale = c.speed / self.project.fps / self.zoom

        def seconds(x):
            return c.offset + (x - r.left()) * scale

        p.save()
        p.setClipRect(
            QRect(left, area.top(), right - left + 1, area.height()), Qt.ClipOperation.IntersectClip
        )
        top, height = area.top(), area.height()
        drawn = False
        if a.kind != "audio" and (strip := self.overview.get("thumbs", a)) and strip.images:
            first = strip.images[0]
            width = max(8, round(height * first.width() / first.height()))
            p.setOpacity(0.32 if muted else 0.62)
            start = area.left() + max(0, (left - area.left()) // width) * width
            for x in range(start, right + 1, width):
                image = strip.at(seconds(x + width / 2))
                p.drawImage(QRect(x, top, width, height), image)
            p.setOpacity(1.0)
            drawn = True
        if a.audio and (sound := self.overview.get("peaks", a)):
            wave = QColor(mark).lighter(150)
            wave.setAlpha(110 if muted or c.muted else 220)
            p.setPen(QPen(wave, 1))
            lines = []
            if a.kind == "audio":
                middle, reach = top + height / 2, height / 2
                for x in range(left, right + 1):
                    half = round(sound.level(seconds(x), seconds(x + 1)) * reach)
                    if half:
                        lines.append(QLine(x, round(middle - half), x, round(middle + half)))
            else:
                # Under the pictures, a low strip from the bottom edge.
                bottom, reach = top + height - 1, max(4, height // 3)
                for x in range(left, right + 1):
                    rise = round(sound.level(seconds(x), seconds(x + 1)) * reach)
                    if rise:
                        lines.append(QLine(x, bottom, x, bottom - rise))
            if lines:
                p.drawLines(lines)
            drawn = True
        p.restore()
        return drawn

    def lane_at(self, y):
        return (y - self.vertical(0)) // self.row

    def event(self, event):
        # QWidget consumes Tab before keyPressEvent to move focus. Intercept only
        # when a timeline-owned, single narration selection really uses it.
        if event.type() == QEvent.Type.KeyPress and self.hasFocus():
            key, mods = event.key(), event.modifiers()
            normal, shift = Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier
            if key == Qt.Key.Key_Tab and mods == normal:
                step = 1
            elif (key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab) and mods == shift) or (
                key == Qt.Key.Key_Backtab and mods == normal
            ):
                step = -1
            else:
                step = 0
            if step and self.select_narration(step):
                event.accept()
                return True
        return super().event(event)

    def select_narration(self, step):
        # Preserve focus traversal for other clip kinds, empty/multiple selection,
        # and a drag. Compute the order from the current project on every press.
        p = self.project
        if p is None or self.extra or self.drag or not 0 <= self.lane < len(p.tracks):
            return False
        track = p.tracks[self.lane]
        if track.kind != "narration" or not 0 <= self.clip < len(track.clips):
            return False
        candidates = (
            (clip.start, lane, index)
            for lane, t in enumerate(p.tracks)
            if t.kind == "narration"
            for index, clip in enumerate(t.clips)
        )
        current = (track.clips[self.clip].start, self.lane, self.clip)
        target = (
            min((entry for entry in candidates if entry > current), default=None)
            if step > 0
            else max((entry for entry in candidates if entry < current), default=None)
        )
        if target is not None:
            _, lane, index = target
            self.selected.emit(lane, index)
            self.reveal_clip(lane, p.tracks[lane].clips[index])
        # At either end keep selection and focus, without wrapping.
        return True

    def reveal_clip(self, lane, clip):
        # Scroll to the selected clip, not the playhead. Keep its beginning and
        # track row visible, including after a jump across multiple tracks.
        x = self.horizontal(clip.start)
        width = self.viewport().width()
        bar = self.horizontalScrollBar()
        span = max(3, round(clip.length * self.zoom) - 1)
        visible = max(1, width - self.left)
        if x < self.left or (span > visible and x >= width - 12):
            bar.setValue(round(clip.start * self.zoom))
        elif span <= visible and x + span > width:
            bar.setValue(round(clip.start * self.zoom) + span - visible)
        y = self.vertical(lane)
        bar = self.verticalScrollBar()
        height = self.viewport().height()
        if y < self.top:
            bar.setValue(lane * self.row)
        elif y + self.row > height:
            bar.setValue(lane * self.row + self.row - max(self.row, height - self.top))

    def keyPressEvent(self, event):
        # Let the editor step frames instead of scrolling the viewport by one pixel.
        if event.modifiers() == Qt.KeyboardModifier.NoModifier and event.key() in (
            Qt.Key.Key_Left,
            Qt.Key.Key_Right,
        ):
            event.ignore()
            return
        super().keyPressEvent(event)

    def clip_at(self, lane, x, y, modifiers):
        """Hit-test the same pixel edges for hover and editing; no image decoding.

        Reject the lane's vertical gutter once, then scan integer clip positions.
        This avoids constructing thousands of temporary QRect objects as the
        cursor crosses a densely edited track.
        """
        if self.project is None or not 0 <= lane < len(self.project.tracks):
            return None
        top = self.vertical(lane) + 4
        if not top <= y < top + self.row - 8 or x < self.left:
            return None
        clips = self.project.tracks[lane].clips
        scroll = self.horizontalScrollBar().value()
        viewport_width = self.viewport().width()
        key = (lane, self.zoom, scroll, viewport_width)
        # Cache the single hovered lane's visible integer rectangles. A
        # 10,000-clip lane is scanned once on view/geometry change, not on
        # every point traversed within the visible editor surface.
        if self._hit_key != key or x >= viewport_width:
            origin = self.left - scroll
            visible = []
            outside = x >= viewport_width
            for j, c in enumerate(clips):
                left = origin + round(c.start * self.zoom)
                width = max(3, round(c.length * self.zoom) - 1)
                if outside or (left + width > self.left and left < viewport_width):
                    visible.append((j, left, width))
            entries = tuple(visible)
            if not outside:
                self._hit_key, self._hit_entries = key, entries
        else:
            entries = self._hit_entries
        order = reversed(entries)
        if (
            modifiers & Qt.KeyboardModifier.ShiftModifier
            and lane == self.lane
            and 0 <= self.clip < len(clips)
        ):
            order = chain(
                (entry for entry in reversed(entries) if entry[0] < self.clip),
                (entry for entry in reversed(entries) if entry[0] >= self.clip),
            )
        for j, left, width in order:
            if left <= x < left + width:
                edge = min(6, width // 4)
                mode = "left" if x - left < edge else "right" if left + width - 1 - x < edge else "move"
                return mode, j
        return None

    def hover_at(self, x, y, modifiers):
        if self.project is None or not self.isEnabled():
            return None
        lane = self.lane_at(y)
        if y >= self.top and 0 <= lane < len(self.project.tracks):
            if x < self.left:
                return ("mute" if x < 31 else "track", lane, -1)
            hit = self.clip_at(lane, x, y, modifiers)
            if hit:
                mode, j = hit
                return mode, lane, j
        return ("seek", -1, -1) if x >= self.left else None

    def set_hover(self, target, repaint=True):
        previous, self.hover = self.hover, target
        mode = self.drag[0] if self.drag else target[0] if target else None
        cursor = {
            "left": Qt.CursorShape.SizeHorCursor,
            "right": Qt.CursorShape.SizeHorCursor,
            "move": Qt.CursorShape.ClosedHandCursor if self.drag else Qt.CursorShape.OpenHandCursor,
            "mute": Qt.CursorShape.PointingHandCursor,
            "track": Qt.CursorShape.PointingHandCursor,
            "seek": Qt.CursorShape.CrossCursor,
        }.get(mode, Qt.CursorShape.ArrowCursor)
        if self.viewport().cursor().shape() != cursor:
            self.viewport().setCursor(cursor)
        # A repeated mouse-move within the same clip/header/handle does not
        # repaint the timeline, and seeking has no passive overlay to repaint.
        if repaint and previous != target:
            if any(value and value[0] != "seek" for value in (previous, target)):
                self.viewport().update()

    def mouseDoubleClickEvent(self, e):
        x, y = e.position().toPoint().toTuple()
        lane = self.lane_at(y)
        if (
            self.project
            and e.button() == Qt.MouseButton.LeftButton
            and x >= self.left
            and y >= self.top
            and 0 <= lane < len(self.project.tracks)
            and self.project.tracks[lane].kind == "narration"
        ):
            hit = self.clip_at(lane, x, y, e.modifiers())
            if hit:
                self.drag = None
                self.edit_speech.emit(lane, hit[1])
                e.accept()
                return
        super().mouseDoubleClickEvent(e)

    def mousePressEvent(self, e):
        if self.project is None:
            return
        x, y = e.position().toPoint().toTuple()
        lane = self.lane_at(y)
        if y >= self.top and 0 <= lane < len(self.project.tracks):
            if x < self.left:
                self.selected.emit(lane, -1)
                if x < 31:
                    self.toggle.emit(lane)
                self.set_hover(self.hover_at(x, y, e.modifiers()))
                return
            hit = self.clip_at(lane, x, y, e.modifiers())
            if hit:
                mode, j = hit
                if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
                    self.extend_selection.emit(lane, j)
                    return
                c = self.project.tracks[lane].clips[j]
                self.selected.emit(lane, j)
                self.drag = (mode, lane, j, x, lane, c.end if mode == "right" else c.start)
                self.set_hover((mode, lane, j))
                self.viewport().update()
                return
            self.selected.emit(lane, -1)
        if x >= self.left:
            self.drag = ("seek",)
            self.set_hover(("seek", -1, -1))
            self.seek.emit(self.at(x))

    def mouseMoveEvent(self, e):
        x, y = e.position().toPoint().toTuple()
        if not self.drag:
            self.set_hover(self.hover_at(x, y, e.modifiers()))
            return
        if self.drag[0] == "seek":
            self.seek.emit(self.at(x))
            return
        mode, lane, j, origin, _, _ = self.drag
        c = self.project.tracks[lane].clips[j]
        other = min(len(self.project.tracks) - 1, max(0, self.lane_at(y))) if mode == "move" else lane
        pos = (c.end if mode == "right" else c.start) + round((x - origin) / self.zoom)
        if self.snapping:
            pos = self.snapped(pos, c, mode == "move")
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
        x, y = e.position().toPoint().toTuple()
        target = self.hover_at(x, y, e.modifiers()) if self.viewport().rect().contains(x, y) else None
        self.set_hover(target)
        self.viewport().update()
