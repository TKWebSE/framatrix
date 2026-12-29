"""Private, bounded 10-second video proxy cache.

Playback asks for a section that starts at the playhead, so the first picture does not wait
for the whole timeline. Sound is mixed for exactly the frames of the proxy."""

import hashlib
import re
import time
from collections import OrderedDict
from copy import deepcopy
from pathlib import Path
from threading import Lock
from uuid import uuid4

from . import media, render, storage
from . import portrait as portraits
from .model import require, validate


def _file_identity(path):
    info = media.source(path).stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def source_identity(p):
    """Validate paths and capture all used media revisions, including audio."""
    used = {
        i
        for t in p.tracks
        if not t.muted
        for c in t.clips
        if c.asset is not None
        for i in portraits.pictures(c)
    }
    return tuple((i, p.assets[i].path, _file_identity(p.assets[i].path)) for i in sorted(used))


def _key(p, w, start, end, identities):
    layers = []
    for track in reversed(p.tracks):
        if track.muted:
            continue
        for c in track.clips:
            if c.start < end and c.end > start:
                asset = p.assets[c.asset] if c.asset is not None else None
                if asset and asset.kind == "audio":
                    continue
                revision = identities[c.asset] if asset else None
                layers.append((c, asset, revision))
                if c.portrait is not None:
                    # Variant pictures, and the narration that moves the mouth in this segment.
                    layers.append([(i, identities[i]) for i in portraits.variants(c.portrait)])
                    if portraits.lip_syncs(c.portrait):
                        margin = portraits.BLOCK + portraits.NEIGHBOURS
                        layers.append(
                            [
                                (v, identities[v.asset])
                                for v in portraits.voices(p, c.portrait)
                                if v.start < end + margin and v.end > start - margin
                            ]
                        )
    value = repr((p.width, p.height, p.fps, p.background, w, start, end, layers))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _segment(p, path, start, end, w, cancel, progress):
    width, height = render.dimensions(p, w)
    with storage.output(p, path, ".mp4", False) as partial:
        encoder = render.Process(
            [
                "-nostats",
                "-f",
                "rawvideo",
                "-pixel_format",
                "bgra",
                "-video_size",
                f"{width}x{height}",
                "-framerate",
                str(p.fps),
                "-i",
                "pipe:0",
                "-an",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-preset",
                "ultrafast",
                "-threads",
                "3",
                "-crf",
                "24",
                "-video_track_timescale",
                str(p.fps * 1000),
                "-n",
                str(partial),
            ],
            cancel,
            writing=True,
        )
        try:
            with render.compositor(p, w, cancel) as draw:
                for n in range(start, end):
                    image = draw(n)
                    encoder.active = time.monotonic()
                    encoder.proc.stdin.write(image.constBits())
                    progress(n + 1)
            encoder.proc.stdin.close()
            result = encoder.proc.wait()
            render._check(cancel)
            require(result == 0, "プレビュー映像の生成失敗 " + encoder.detail()[-500:])
        except BrokenPipeError as exc:
            render._check(cancel)
            raise RuntimeError("プレビュー映像の生成失敗 " + encoder.detail()[-500:]) from exc
        finally:
            encoder.close()
        stream = media.inspect(partial)["streams"]
        require(
            len(stream) == 1
            and stream[0]["codec_name"] == "h264"
            and int(stream[0]["nb_frames"]) == end - start,
            "プレビュー用映像区間の長さを確認できませんでした",
        )
        render._check(cancel)


def _join(p, path, manifest, w, cancel, first, last):
    width, height = render.dimensions(p, w)
    with storage.output(p, path, ".mp4", False) as partial:
        encoder = render.Process(
            [
                "-nostats",
                "-f",
                "concat",
                "-safe",
                "1",
                "-protocol_whitelist",
                "file",
                "-i",
                str(manifest),
                *render._sound(p, first, last),
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-movflags",
                "+faststart",
                "-n",
                str(partial),
            ],
            cancel,
        )
        try:
            result = encoder.proc.wait()
            render._check(cancel)
            require(result == 0, "プレビューの結合失敗 " + encoder.detail()[-500:])
            peak = re.search(r"max_volume: ([-.\d]+) dB", encoder.detail())
        finally:
            encoder.close()
        render._verify(partial, p, width, height, last - first)
        render._check(cancel)
    return float(peak.group(1)) if peak else None


class _WindowStop:
    """Shared by the compositor and its FFmpeg watchdogs. Start the clock in the worker."""

    def __init__(self, cancel, seconds):
        self.cancel = cancel
        self.deadline = time.monotonic() + seconds

    def is_set(self):
        return (self.cancel and self.cancel.is_set()) or time.monotonic() >= self.deadline


class ProxyCache:
    """Only window-private filenames, never user-provided concat paths or expressions."""

    seconds = 10
    window_timeout = 120
    max_segments = 180
    max_bytes = 512 * 1024 * 1024

    def __init__(self, folder):
        self.folder = Path(folder)
        self.entries = OrderedDict()  # key -> (file, stat)
        self.leftovers = set()
        # The read-ahead renders in a worker while the window may open another project and
        # clear the cache. Entries change under this lock; a render that began before a
        # clear() does not add its blocks afterwards.
        self.lock = Lock()
        self.generation = 0

    def _discard(self, path):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            # Windows antivirus or a native reader may hold a temporary file.
            self.leftovers.add(path)
        else:
            self.leftovers.discard(path)

    def _sweep(self):
        for path in tuple(self.leftovers):
            self._discard(path)

    def clear(self):
        with self.lock:
            self.generation += 1
            self._sweep()
            for path, _ in self.entries.values():
                self._discard(path)
            self.entries.clear()

    def _trim(self):
        used = sum(info[2] for _, info in self.entries.values())
        while len(self.entries) > self.max_segments or used > self.max_bytes:
            _, (path, info) = self.entries.popitem(last=False)
            used -= info[2]
            self._discard(path)

    def render(self, project, path, w, cancel=None, progress=None):
        """The whole timeline as one proxy. Returns (peak, source identity)."""
        peak, before, _, _ = self._render(project, path, w, cancel, progress, None)
        return peak, before

    def render_window(self, project, path, w, frame, fresh, cancel=None, progress=None, limit=60):
        """A proxy from the start of the block that holds `frame`.

        At most `fresh` blocks that are not cached yet are rendered; the blocks that follow and
        are already cached are added without rendering, up to `limit` blocks in all. So the
        first playback waits for one block only, and a timeline played before plays on.
        Returns (peak, source identity, first frame, end frame)."""
        require(fresh >= 1 and 1 <= limit <= self.max_segments, "プレビュー区間の指定が不正です")
        stop = _WindowStop(cancel, self.window_timeout)
        try:
            return self._render(project, path, w, stop, progress, (frame, fresh, limit))
        except render.Cancelled:
            if not stop.is_set():
                raise
            render._check(cancel)  # An explicit stop takes precedence over a timeout.
            raise ValueError(
                f"プレビューの準備が {self.window_timeout} 秒を超えました。"
                "プレビュー画質を下げるか、重いトラックを非表示にして再生してください。"
            ) from None

    def _cached(self, key):
        with self.lock:
            hit = self.entries.get(key)
        if hit:
            try:
                if _file_identity(hit[0]) == hit[1]:
                    return hit
            except (OSError, ValueError):
                pass
        return None

    def _render(self, project, path, w, cancel, progress, window):
        with self.lock:
            self._sweep()
            generation = self.generation
        p = deepcopy(project)
        validate(p)
        require(p.duration, "タイムラインにクリップがありません")
        render._check(cancel)
        before = source_identity(p)
        block = p.fps * self.seconds
        # Avoid unbounded manifests/process launches on very long timelines.
        if window is None and (p.duration + block - 1) // block > self.max_segments:
            peak = render.render(p, path, cancel=cancel, progress=progress, crf=24, width=w)
            try:
                require(before == source_identity(p), "生成中に素材が変更されました")
            except BaseException:
                self._discard(path)
                raise
            return peak, before, 0, p.duration

        encoders = media.run("ffmpeg", ["-encoders"])
        require(
            b" libx264 " in encoders and b" aac " in encoders,
            "この FFmpeg では libx264 / AAC が利用できません",
        )
        identities = {i: (path, revision) for i, path, revision in before}
        if window is None:
            start, fresh, limit = 0, None, None
        else:
            frame, fresh, limit = window
            start = min(max(0, frame), p.duration - 1) // block * block
        startup = fresh == 1
        plan = []
        while start < p.duration and (limit is None or len(plan) < limit):
            render._check(cancel)
            end = min(start + block, p.duration)
            key = _key(p, w, start, end, identities)
            hit = self._cached(key)
            if hit is None and fresh is not None:
                # A cached first block must not wait for the first *uncached* block.
                # Read-ahead (fresh > 1) can still fill gaps while the current section plays.
                if not fresh or (startup and plan):
                    break
                fresh -= 1
            plan.append((start, end, key, hit))
            start = end
        first, last = plan[0][0], plan[-1][1]
        # Plan from immutable timeline metadata and source identities before probing. Only
        # inspect sources that can affect this window. Full proxies still check every source.
        render._refresh(p, cancel, window=(first, last) if window else None)
        render._check(cancel)
        total = sum(end - start for start, end, _, hit in plan if hit is None)
        chosen, generated = [], {}
        manifest = self.folder / (uuid4().hex + ".txt")
        latest = -1
        done = 0
        output_created = False

        def report(n):
            nonlocal latest
            value = n * 95 // total
            if progress and value > latest:
                latest = value
                progress(value)

        try:
            for start, end, key, hit in plan:
                render._check(cancel)
                if hit is None:
                    part = self.folder / ("part-" + uuid4().hex + ".mp4")
                    _segment(p, part, start, end, w, cancel, lambda n, base=done - start: report(base + n))
                    try:
                        hit = part, _file_identity(part)
                    except BaseException:
                        self._discard(part)
                        raise
                    generated[key] = hit
                    done += end - start
                    report(done)
                chosen.append((key, hit))

            # The only concat names are ASCII names created by this instance.
            # Newlines and apostrophes in users' source paths never reach the manifest.
            manifest.write_text("".join(f"file '{hit[0].name}'\n" for _, hit in chosen), encoding="ascii")
            require(before == source_identity(p), "生成中に素材が変更されました")
            if progress and not total:
                progress(95)
            render._check(cancel)
            peak = _join(p, path, manifest, w, cancel, first, last)
            output_created = True
            require(before == source_identity(p), "生成中に素材が変更されました")
            render._check(cancel)
            with self.lock:
                if generation == self.generation:
                    for key, hit in chosen:
                        old = self.entries.pop(key, None)
                        if old and old[0] != hit[0]:
                            self._discard(old[0])
                        self.entries[key] = hit
                    generated.clear()
                    self._trim()
            if progress:
                progress(100)
            return peak, before, first, last
        except BaseException:
            if output_created:
                self._discard(path)
            raise
        finally:
            self._discard(manifest)
            for part, _ in generated.values():
                self._discard(part)
