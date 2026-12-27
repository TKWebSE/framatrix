"""Small pictures and loudness of sources for the timeline.

Built once per source file in a background thread with the local FFmpeg, kept in memory only,
and keyed by the file's identity, size and time, so a replaced file is read again. Nothing is
written to disk. Reading never changes the project; the timeline only draws what is ready.
"""

import math
import subprocess
import sys
import time
from array import array
from collections import OrderedDict
from threading import Event, Lock, Thread

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QImage

from . import media

PEAK_RATE = 100  # Loudness values per second of source.
SAMPLE_RATE = 8000
THUMB_HEIGHT = 48
MAX_THUMBS = 120
MAX_SECONDS = 4 * 3600  # Longer sources show the start only.
TIMEOUT = 300
FLOOR = 0.001  # Quieter than -60 dBFS draws as silence.
CACHE = 96


class Peaks:
    """Loudness of the first audio stream: one byte (0 silent, 255 full scale) per 1/PEAK_RATE s."""

    def __init__(self, data):
        self.data = data

    def level(self, start, end):
        """Loudest value, 0 to 1, between two source times in seconds."""
        a = max(0, math.floor(start * PEAK_RATE))
        b = min(len(self.data), max(a + 1, math.ceil(end * PEAK_RATE)))
        return max(self.data[a:b], default=0) / 255


class Thumbs:
    """Pictures of a video every `step` seconds from its start, or a single still."""

    def __init__(self, images, step):
        self.images, self.step = images, step

    def at(self, seconds):
        if not self.images:
            return None
        i = 0 if not self.step else round(seconds / self.step)
        return self.images[max(0, min(len(self.images) - 1, i))]


def _level(sample):
    """Square root of the amplitude: quiet speech stays visible, loud parts do not all look full."""
    amplitude = min(1.0, sample / 32768)
    if amplitude < FLOOR:
        return 0
    return round(255 * math.sqrt(amplitude))


def _ffmpeg(args, stop, size):
    """Run FFmpeg and yield its output in blocks of `size` bytes until it ends or is stopped."""
    proc = subprocess.Popen(
        [media.executable("ffmpeg"), "-nostdin", "-hide_banner", "-v", "error", *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=media.FLAGS,
    )
    finished = Event()
    deadline = time.monotonic() + TIMEOUT

    def watch():
        # A blocked read ends as soon as the process is killed.
        while not finished.wait(0.1):
            if stop.is_set() or time.monotonic() > deadline:
                proc.kill()
                return

    watcher = Thread(target=watch, daemon=True)
    watcher.start()
    try:
        while not stop.is_set():
            block = proc.stdout.read(size)
            if len(block) < size:
                return
            yield block
    finally:
        finished.set()
        watcher.join()
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        proc.stdout.close()


def peaks(asset, stop):
    args = [
        "-t",
        str(MAX_SECONDS),
        *media.input_args(asset.path),
        "-map",
        "0:a:0",
        "-vn",
        "-sn",
        "-dn",
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-f",
        "s16le",
        "pipe:1",
    ]
    per = SAMPLE_RATE // PEAK_RATE
    levels = bytearray()
    samples = array("h")
    # Read about one second at a time; the last partial bucket is dropped (under 10 ms).
    for block in _ffmpeg(args, stop, per * 2 * PEAK_RATE):
        samples = array("h", block)
        if sys.byteorder != "little":
            samples.byteswap()
        for i in range(0, len(samples), per):
            chunk = samples[i : i + per]
            levels.append(_level(max(max(chunk), -min(chunk))))
    return Peaks(bytes(levels))


def thumbs(asset, stop):
    if asset.kind == "image":
        image = QImage(str(media.source(asset.path)))
        if image.isNull():
            return Thumbs([], 0)
        return Thumbs([image.scaledToHeight(THUMB_HEIGHT, Qt.TransformationMode.SmoothTransformation)], 0)
    width = max(2, round(THUMB_HEIGHT * asset.width / max(1, asset.height) / 2) * 2)
    seconds = min(asset.duration, MAX_SECONDS)
    step = max(1.0, seconds / MAX_THUMBS)
    count = max(1, min(MAX_THUMBS, math.ceil(seconds / step)))
    args = [
        # Key frames are enough for a strip of small pictures and decode far faster.
        "-skip_frame",
        "nokey",
        "-t",
        str(MAX_SECONDS),
        *media.input_args(asset.path),
        "-map",
        "0:V:0",
        "-an",
        "-sn",
        "-dn",
        "-vf",
        f"fps=fps=1/{step}:start_time=0:round=near,scale={width}:{THUMB_HEIGHT},format=bgra",
        "-frames:v",
        str(count),
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    images = []
    for block in _ffmpeg(args, stop, width * THUMB_HEIGHT * 4):
        images.append(QImage(block, width, THUMB_HEIGHT, QImage.Format.Format_ARGB32).copy())
    return Thumbs(images, step)


def identity(asset):
    try:
        info = media.source(asset.path).stat()
    except (OSError, ValueError):
        return None
    return asset.path, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


class Overview(QObject):
    """Per-window cache. `ready` fires in the GUI thread when new pictures or peaks arrive."""

    ready = Signal()

    def __init__(self):
        super().__init__()
        self.lock = Lock()
        self.stop = Event()
        self.done = OrderedDict()  # (what, identity) -> Peaks | Thumbs | None (failed)
        self.queue = OrderedDict()  # (what, identity) -> asset
        self.thread = None
        self.ids = {}  # Source path -> identity, or None when it cannot be read.

    def forget(self):
        """Look at the files again on the next paint, e.g. after an edit or a relink."""
        self.ids.clear()

    def get(self, what, asset):
        """The finished result, or None while it is being made, failed or the file is missing."""
        if asset.path not in self.ids:
            # One file check per source between edits, not one per paint.
            self.ids[asset.path] = identity(asset)
        key = (what, self.ids[asset.path])
        if key[1] is None:
            return None
        with self.lock:
            if key in self.done:
                self.done.move_to_end(key)
                return self.done[key]
            if self.stop.is_set():
                return None
            self.queue[key] = asset
            if self.thread is None:
                self.thread = Thread(target=self._work, name="overview", daemon=True)
                self.thread.start()
        return None

    def _work(self):
        while True:
            with self.lock:
                if not self.queue or self.stop.is_set():
                    self.thread = None
                    return
                # The newest request is what the user is looking at now.
                key, asset = self.queue.popitem(last=True)
            what = key[0]
            try:
                result = (peaks if what == "peaks" else thumbs)(asset, self.stop)
            except Exception:  # A broken or vanished file stays plain; nothing to report.
                result = None
            if self.stop.is_set():
                continue
            with self.lock:
                self.done[key] = result
                while len(self.done) > CACHE:
                    self.done.popitem(last=False)
            self.ready.emit()

    def close(self, wait=5.0):
        """Stop making overviews and end any FFmpeg that is running."""
        self.stop.set()
        with self.lock:
            self.queue.clear()
            thread = self.thread
        if thread is not None:
            thread.join(wait)
