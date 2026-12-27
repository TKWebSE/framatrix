"""Two-stage footage from a local ComfyUI: text to image, then image to a short silent video.

The endpoint is fixed, and only the graphs in this file are ever sent: core nodes and two
Stability AI checkpoints by exact file name. No URL, node, workflow or model setting. A rejected
response logs a fixed reason to stderr. Prompts, images and engine text never reach the log.
"""

import json
import logging
import os
import re
import shutil
from contextlib import closing, suppress
from dataclasses import dataclass, replace
from datetime import datetime
from http.client import HTTPConnection, HTTPException
from socket import SHUT_RDWR
from struct import unpack
from threading import Event, Timer
from time import monotonic
from urllib.parse import urlencode
from uuid import uuid4

from PySide6.QtCore import QBuffer, QIODevice, QSize, Qt
from PySide6.QtGui import QImage, QImageReader, QPainter

from . import media, storage
from .model import KINDS, Clip, Credit, History, Track, require

PORT = 8188
REQUEST = 30  # One HTTP exchange. A busy engine may answer late while it loads a model.
POLL = 1.0
IMAGE_LIMIT = 10 * 60
VIDEO_LIMIT = 25 * 60
MAX_JSON = 8 * 1024**2
MAX_PNG = 8 * 1024**2
MAX_PROMPT = 500
FRAMES = 14
DISK = 200 * 1024**2
VRAM = 8 * 1024**3

IMAGE_MODELS = ("sd_xl_turbo_1.0_fp16.safetensors", "sd_xl_turbo_1.0.safetensors")
VIDEO_MODELS = ("svd.safetensors",)
SIZES = (
    ("横長  512 × 320（標準）", 512, 320),
    ("横長  640 × 384", 640, 384),
    ("正方形  576 × 576", 576, 576),
    ("縦長  320 × 512", 320, 512),
)
LENGTHS = (("約2秒（7 fps）", 7), ("約2.8秒（5 fps）", 5), ("約3.5秒（4 fps）", 4))
MOTIONS = (("控えめ", 60), ("標準", 127), ("大きめ", 200))
NODES = (
    "CheckpointLoaderSimple",
    "CLIPTextEncode",
    "EmptyLatentImage",
    "KSamplerSelect",
    "SDTurboScheduler",
    "SamplerCustom",
    "VAEDecode",
    "PreviewImage",
    "ImageOnlyCheckpointLoader",
    "LoadImage",
    "SVD_img2vid_Conditioning",
    "VideoLinearCFGGuidance",
    "KSampler",
)

OFFLINE = "ComfyUI に接続できません。ローカルで起動し、127.0.0.1:8188 を確認してください。"
INVALID = "ComfyUI の応答が不正か、上限を超えています。"
TIMEOUT_MSG = "ComfyUI が時間内に終わらなかったため中止しました。小さいサイズで再試行してください。"
MEMORY = "GPU のメモリが足りません。小さいサイズを選ぶか、GPU を使う他のアプリを閉じて再試行してください。"
log = logging.getLogger(__name__)


class ComfyError(Exception):
    """Only fixed messages may reach the UI."""


class Slow(ComfyError):
    pass


def check(condition, reason="unexpected JSON structure or value"):
    if not condition:
        log.warning("ComfyUI response rejected: %s", reason)
        raise ComfyError(INVALID)


def unique(pairs):
    result = dict(pairs)
    check(len(result) == len(pairs), "duplicate JSON key")
    return result


def decode(data):
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    except (ValueError, RecursionError):
        log.warning("ComfyUI response rejected: not valid UTF-8 JSON")
        raise ComfyError(INVALID) from None


def japanese(text):
    """SDXL Turbo was trained on English captions. Other scripts need a translation first."""
    return any(ord(c) >= 0x250 and c.isalpha() for c in text)


def valid_prompt(text):
    # ComfyUI reads "embedding:name" in a prompt as a request to load another model file.
    return (
        isinstance(text, str)
        and 0 < len(text) <= MAX_PROMPT
        and bool(text.strip())
        and all(c == "\n" or c.isprintable() for c in text)
        and not japanese(text)
        and "embedding:" not in text.lower()
    )


@dataclass(frozen=True)
class Status:
    version: str
    gpu: bool
    vram: int
    free: int
    exposed: bool
    image_model: str
    video_model: str

    def notes(self):
        gib = 1024**3
        text = f"ComfyUI {self.version}    VRAM {self.free / gib:.1f} / {self.vram / gib:.1f} GiB 空き"
        if not self.gpu:
            text += "\n⚠ GPU が使われていません。生成に非常に長い時間がかかります。"
        elif self.vram < VRAM:
            text += "\n⚠ VRAM が 8 GiB 未満です。メモリ不足で失敗する場合があります。"
        if self.exposed:
            text += "\n⚠ ComfyUI が他の機器からも接続できる設定（--listen）で起動しています。"
        return text


@dataclass(frozen=True)
class Still:
    """The exact picture that the video starts from. `history` is the private credit memo."""

    png: bytes
    width: int
    height: int
    history: str
    generated: bool = True


@dataclass(frozen=True)
class Footage:
    still: Still
    frames: tuple
    fps: int
    history: str


def image_graph(model, prompt, width, height, seed):
    return {
        "model": _node("CheckpointLoaderSimple", ckpt_name=model),
        "text": _node("CLIPTextEncode", clip=["model", 1], text=prompt),
        "blank": _node("CLIPTextEncode", clip=["model", 1], text=""),
        "size": _node("EmptyLatentImage", width=width, height=height, batch_size=1),
        "sampler": _node("KSamplerSelect", sampler_name="euler_ancestral"),
        "steps": _node("SDTurboScheduler", model=["model", 0], steps=4, denoise=1.0),
        "sample": _node(
            "SamplerCustom",
            model=["model", 0],
            add_noise=True,
            noise_seed=seed,
            cfg=1.0,
            positive=["text", 0],
            negative=["blank", 0],
            sampler=["sampler", 0],
            sigmas=["steps", 0],
            latent_image=["size", 0],
        ),
        "decode": _node("VAEDecode", samples=["sample", 0], vae=["model", 2]),
        # PreviewImage writes to the engine's temporary folder, not to its output library.
        "out": _node("PreviewImage", images=["decode", 0]),
    }


def video_graph(model, name, width, height, seed, fps, motion):
    return {
        "model": _node("ImageOnlyCheckpointLoader", ckpt_name=model),
        "image": _node("LoadImage", image=name + " [temp]"),
        "start": _node(
            "SVD_img2vid_Conditioning",
            clip_vision=["model", 1],
            init_image=["image", 0],
            vae=["model", 2],
            width=width,
            height=height,
            video_frames=FRAMES,
            motion_bucket_id=motion,
            fps=fps,
            augmentation_level=0.0,
        ),
        "guide": _node("VideoLinearCFGGuidance", model=["model", 0], min_cfg=1.0),
        "sample": _node(
            "KSampler",
            model=["guide", 0],
            seed=seed,
            steps=20,
            cfg=2.5,
            sampler_name="euler",
            scheduler="karras",
            positive=["start", 0],
            negative=["start", 1],
            latent_image=["start", 2],
            denoise=1.0,
        ),
        "decode": _node("VAEDecode", samples=["sample", 0], vae=["model", 2]),
        "out": _node("PreviewImage", images=["decode", 0]),
    }


def _node(kind, **inputs):
    return {"class_type": kind, "inputs": inputs}


def to_png(image):
    """Repaint, so that no text chunk or profile of the source file is carried over."""
    clean = QImage(image.size(), QImage.Format.Format_RGB888)
    clean.fill(Qt.GlobalColor.black)
    painter = QPainter(clean)
    painter.drawImage(0, 0, image)
    painter.end()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    require(clean.save(buffer, "PNG"), "画像を変換できません。")
    return bytes(buffer.data())


def picture(data, width, height):
    """Check the size in the header before decoding, then return a clean PNG."""
    check(data[:16] == b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" and len(data) > 57, "not a PNG file")
    size = unpack(">II", data[16:24])
    check(size == (width, height), f"image is {size[0]}x{size[1]}, expected {width}x{height}")
    image = QImage.fromData(data, "PNG")
    check(not image.isNull(), "PNG cannot be decoded")
    return to_png(image)


def load_still(filename, width, height):
    """Use the owner's own picture. The centre is cropped to the chosen aspect ratio."""
    try:
        path = storage.local(filename)
        require(
            path.is_file() and 0 < path.stat().st_size <= 32 * 1024**2,
            "32 MiB 以下の画像を選んでください。",
        )
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        size = reader.size()
        require(
            bytes(reader.format()) in (b"png", b"jpeg", b"jpg", b"webp", b"bmp")
            and size.isValid()
            and size.width() * size.height() <= 40_000_000,
            "PNG・JPEG・WebP・BMP の画像を選んでください（4,000万画素まで）。",
        )
        image = reader.read()
        require(not image.isNull(), "画像を読み込めません。別のファイルを選んでください。")
        image = image.scaled(
            QSize(width, height),
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        image = image.copy((image.width() - width) // 2, (image.height() - height) // 2, width, height)
        return Still(to_png(image), width, height, "元画像: 自分で選んだ画像", generated=False)
    except OSError:
        raise ComfyError("画像を読み込めません。場所と権限を確認してください。") from None
    except ValueError as error:
        raise ComfyError(str(error)) from None


class Engine:
    """One cancellable task. It removes only its own jobs and never interrupts another one."""

    def __init__(self):
        self.stopped = Event()
        self.sock = None

    def interrupt(self):
        sock = self.sock
        if sock is not None:
            with suppress(OSError):
                sock.shutdown(SHUT_RDWR)

    def cancel(self):
        self.stopped.set()
        self.interrupt()

    def checkpoint(self):
        if self.stopped.is_set():
            raise ComfyError("中止しました。")

    def _request(self, method, path, body=None, mime="application/json", *, png=False, cleanup=False):
        """`cleanup` requests also run after a cancel, briefly and without a second cancel."""
        timeout = 5 if cleanup else REQUEST
        if not cleanup:
            self.checkpoint()
        expired = Event()

        def expire():
            expired.set()
            with suppress(OSError):
                if client.sock is not None:
                    client.sock.shutdown(SHUT_RDWR)

        client = HTTPConnection("127.0.0.1", PORT, timeout=min(5, timeout))
        timer = Timer(timeout, expire)
        timer.start()
        try:
            with closing(client):
                client.connect()
                if not cleanup:
                    self.sock = client.sock
                    self.checkpoint()
                client.sock.settimeout(timeout)
                client.request(method, path, body, {"Content-Type": mime} if body else {})
                with client.getresponse() as response:
                    if response.status != 200:
                        log.warning("ComfyUI answered HTTP %d", response.status)
                        raise ComfyError(
                            "ComfyUI が処理を受け付けませんでした。v0.50.0 以降か確認してください。"
                        )
                    if cleanup:
                        return b""
                    check(
                        response.headers.get_content_type() == ("image/png" if png else "application/json"),
                        "unexpected Content-Type",
                    )
                    for header in ("Transfer-Encoding", "Content-Encoding"):
                        check(not response.headers.get_all(header), f"{header} is present")
                    sizes = response.headers.get_all("Content-Length", [])
                    check(len(sizes) == 1 and re.fullmatch("[0-9]{1,9}", sizes[0]), "bad Content-Length")
                    size = int(sizes[0])
                    limit = MAX_PNG if png else MAX_JSON
                    check(0 < size <= limit, f"Content-Length {size}, limit {limit}")
                    data = response.read(size)
                    check(len(data) == size, f"received {len(data)} of {size} bytes")
                    return data
        except TimeoutError:
            raise Slow(TIMEOUT_MSG) from None
        except (HTTPException, OSError):
            raise ComfyError(OFFLINE) from None
        finally:
            timer.cancel()
            timer.join()
            if not cleanup:
                self.sock = None
                self.checkpoint()
                if expired.is_set():
                    raise Slow(TIMEOUT_MSG) from None

    def _json(self, method, path, body=None):
        return decode(self._request(method, path, None if body is None else json.dumps(body).encode()))

    def _quietly(self, path, body):
        try:
            self._request("POST", path, json.dumps(body).encode(), cleanup=True)
        except ComfyError:
            log.warning("ComfyUI cleanup request failed")

    def inspect(self):
        """Connection, core nodes, both models, and whether another job is running."""
        stats = self._json("GET", "/api/system_stats")
        check(isinstance(stats, dict) and isinstance(stats.get("system"), dict))
        devices = stats.get("devices")
        check(isinstance(devices, list) and devices and isinstance(devices[0], dict))
        version = stats["system"].get("comfyui_version")
        check(isinstance(version, str) and re.fullmatch(r"[\w.+-]{1,40}", version), "invalid version")
        memory = [devices[0].get(key) for key in ("vram_total", "vram_free")]
        check(all(type(n) is int and 0 <= n < 2**50 for n in memory), "invalid VRAM size")
        argv = stats["system"].get("argv")
        exposed = isinstance(argv, list) and _listens(argv)
        names = self._json("GET", "/api/models/checkpoints")
        check(isinstance(names, list) and len(names) <= 10000 and all(isinstance(n, str) for n in names))
        found = [
            next((n for want in wanted for n in names if re.split(r"[\\/]", n)[-1] == want), None)
            for wanted in (IMAGE_MODELS, VIDEO_MODELS)
        ]
        for name, wanted in zip(found, (IMAGE_MODELS, VIDEO_MODELS), strict=True):
            if name is None:
                raise ComfyError(
                    f"モデル {wanted[0]} が見つかりません。ComfyUI の models/checkpoints を確認してください。"
                )
        for node in NODES:
            info = self._json("GET", "/api/object_info/" + node)
            check(isinstance(info, dict))
            module = info[node].get("python_module") if isinstance(info.get(node), dict) else None
            if not isinstance(module, str) or not (module == "nodes" or module.startswith("comfy_extras.")):
                log.warning("ComfyUI node %s is not a core node", node)
                raise ComfyError(
                    "ComfyUI の標準ノードが見つからないか、拡張ノードに置き換えられています。"
                    "追加のカスタムノードを無効にして起動してください。"
                )
        queue = self._json("GET", "/api/queue")
        check(isinstance(queue, dict))
        if queue.get("queue_running") or queue.get("queue_pending"):
            raise ComfyError("ComfyUI が別の処理を実行中です。終わってから再試行してください。")
        return Status(version, devices[0].get("type") != "cpu", *memory, exposed, *found)

    def _run(self, graph, count, width, height, limit):
        """Queue one graph under our own id, wait for it, and return clean PNG files."""
        job = str(uuid4())
        deadline = monotonic() + limit
        done = False
        try:
            answer = self._json(
                "POST", "/api/prompt", {"prompt": graph, "prompt_id": job, "client_id": uuid4().hex}
            )
            check(isinstance(answer, dict) and answer.get("prompt_id") == job, "different prompt id")
            record = None
            while record is None:
                self.stopped.wait(POLL)
                self.checkpoint()
                if monotonic() > deadline:
                    raise Slow(TIMEOUT_MSG)
                try:
                    history = self._json("GET", "/api/history/" + job)
                except Slow:
                    continue  # The engine can be unresponsive while it loads several GiB.
                check(isinstance(history, dict))
                record = history.get(job)
            done = True
            files = self._outputs(record, count)
            return tuple(
                picture(self._request("GET", "/api/view?" + urlencode(f), png=True), width, height)
                for f in files
            )
        finally:
            if not done:
                # Both requests name our job, so a job of the user's own is left alone.
                self._quietly("/api/queue", {"delete": [job]})
                self._quietly("/api/interrupt", {"prompt_id": job})
            self._quietly("/api/history", {"delete": [job]})

    @staticmethod
    def _outputs(record, count):
        check(isinstance(record, dict) and isinstance(record.get("status"), dict))
        status = record["status"]
        if status.get("status_str") != "success" or status.get("completed") is not True:
            messages = status.get("messages")
            check(isinstance(messages, list))
            for message in messages:
                if isinstance(message, list) and len(message) == 2 and isinstance(message[1], dict):
                    if message[0] == "execution_interrupted":
                        raise ComfyError("ComfyUI 側で中断されました。")
                    if message[0] == "execution_error" and re.search(
                        "OutOfMemory|OOM", str(message[1].get("exception_type"))
                    ):
                        raise ComfyError(MEMORY)
            raise ComfyError("ComfyUI で生成に失敗しました。ComfyUI の画面のログを確認してください。")
        outputs = record.get("outputs")
        check(isinstance(outputs, dict) and isinstance(outputs.get("out"), dict))
        images = outputs["out"].get("images")
        check(isinstance(images, list) and len(images) == count, "unexpected number of images")
        files = []
        for item in images:
            check(
                isinstance(item, dict)
                and isinstance(item.get("filename"), str)
                and re.fullmatch(r"[A-Za-z0-9_-]{1,120}\.png", item["filename"])
                and item.get("subfolder") == ""
                and item.get("type") == "temp",
                "unexpected output file",
            )
            files.append({"filename": item["filename"], "type": "temp"})
        check(len({f["filename"] for f in files}) == count, "repeated output file")
        return files

    def _free(self):
        self._quietly("/api/free", {"unload_models": True, "free_memory": True})

    def still(self, status, prompt, width, height, seed):
        if not valid_prompt(prompt):
            raise ComfyError(f"画像の指示は英語で1〜{MAX_PROMPT}文字にしてください。")
        prompt = prompt.strip()
        _choice(width, height, seed)
        try:
            graph = image_graph(status.image_model, prompt, width, height, seed)
            (png,) = self._run(graph, 1, width, height, IMAGE_LIMIT)
        finally:
            self._free()  # The two models do not fit into 10 GiB together.
        history = (
            f"ローカルの ComfyUI {status.version} で生成  {datetime.now():%Y-%m-%d %H:%M}\n"
            f"画像: SDXL Turbo（{_name(status.image_model)}）  seed {seed}  {width}×{height}  4 steps\n"
            f"指示: {prompt}"
        )
        return Still(png, width, height, history)

    def footage(self, status, still, seed, fps, motion):
        _choice(still.width, still.height, seed)
        require(fps in [n for _, n in LENGTHS] and motion in [n for _, n in MOTIONS])
        name = f"framatrix-{uuid4().hex}.png"
        answer = decode(self._request("POST", "/api/upload/image", *_form(name, still.png)))
        check(
            isinstance(answer, dict)
            and [answer.get(k) for k in ("name", "subfolder", "type")] == [name, "", "temp"],
            "unexpected upload result",
        )
        try:
            graph = video_graph(status.video_model, name, still.width, still.height, seed, fps, motion)
            frames = self._run(graph, FRAMES, still.width, still.height, VIDEO_LIMIT)
        finally:
            self._free()
        if len(set(frames)) < 2:
            raise ComfyError("動きのない映像になりました。seed か動きの大きさを変えて再試行してください。")
        history = (
            f"{still.history}\n動画: Stable Video Diffusion（{_name(status.video_model)}）  seed {seed}  "
            f"{FRAMES}フレーム  {fps} fps  motion {motion}  20 steps"
        )
        return Footage(still, frames, fps, history)


def _listens(argv):
    """True if --listen opens the engine to other machines. Without a value it means all of them."""
    for i, arg in enumerate(argv):
        if isinstance(arg, str) and arg.split("=")[0] == "--listen":
            value = arg.partition("=")[2] or (argv[i + 1] if i + 1 < len(argv) else "")
            hosts = value.split(",") if isinstance(value, str) else [""]
            return any(host not in ("127.0.0.1", "::1", "localhost") for host in hosts)
    return False


def _name(model):
    return re.split(r"[\\/]", model)[-1]


def _choice(width, height, seed):
    if (width, height) not in [(w, h) for _, w, h in SIZES] or not (
        type(seed) is int and 0 <= seed < 2**31
    ):
        raise ComfyError("サイズか seed が範囲外です。")


def _form(name, png):
    boundary = uuid4().hex
    parts = b"".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
        for key, value in (("type", "temp"), ("overwrite", "false"))
    )
    parts += (
        f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\n'
        "Content-Type: image/png\r\n\r\n"
    ).encode()
    return parts + png + f"\r\n--{boundary}--\r\n".encode(), "multipart/form-data; boundary=" + boundary


def credit(history, video, generated=True):
    """Leave it unconfirmed: whether the licence covers a use is the owner's decision."""
    names = [n for n, used in (("SDXL Turbo", generated), ("Stable Video Diffusion", video)) if used]
    if not names:
        return Credit()
    return Credit(
        notice="AI生成素材: " + " / ".join(names) + "（Stability AI）",
        source="https://stability.ai/core-models",
        terms="https://stability.ai/license",
        conditions=history + "\n商用利用の可否・登録の要否は Stability AI の条件を自分で確認してください。",
    )


def _encode(footage, folder, target):
    for i, png in enumerate(footage.frames):
        with storage.scratch_writer(folder / f"frame-{i:02d}.png") as out:
            out.write(png)
    media.run(
        "ffmpeg",
        [
            "-nostdin",
            "-protocol_whitelist",
            "file",
            "-f",
            "image2",
            "-framerate",
            str(footage.fps),
            "-i",
            str(folder / "frame-%02d.png"),
            "-an",
            "-vf",
            "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "14",
            "-colorspace",
            "bt709",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-movflags",
            "+faststart",
            "-n",
            str(target),
        ],
    )
    asset = media.probe(target)
    streams = media.inspect(target)["streams"]
    require(
        asset.kind == "video"
        and not asset.audio
        and (asset.width, asset.height) == (footage.still.width, footage.still.height)
        and len(streams) == 1
        and streams[0].get("nb_frames") == str(FRAMES)
        and abs(asset.duration - FRAMES / footage.fps) < 0.01,
        "作成した動画の検査に失敗しました。FFmpeg を確認してください。",
    )
    return asset


def _lane(project, lane, kind):
    if 0 <= lane < len(project.tracks) and kind in KINDS[project.tracks[lane].kind]:
        return lane
    return next((i for i, t in enumerate(project.tracks) if t.kind == "video"), len(project.tracks))


def publish(engine, project, frame, lane, item, filename):
    """Save new files and return the edit. The source picture is kept next to the video."""
    video = isinstance(item, Footage)
    try:
        path = storage.local(filename)
        ext = ".mp4" if video else ".png"
        require(path.suffix.lower() == ext, f"保存先には {ext} を指定してください。")
        picture_path = path.with_suffix(".png")
        for target in {path, picture_path}:
            require(not target.exists(), f"同名ファイルがあります: {target.name}  別の名前にしてください。")
        require(
            shutil.disk_usage(path.parent).free >= DISK,
            "保存先の空き容量が足りません（200 MiB 必要です）。",
        )
        still = item.still if video else item
        lane = _lane(project, lane, "video" if video else "image")

        def store(asset, length):
            def place(p):
                if lane == len(p.tracks):
                    p.tracks.append(Track("video", "映像"))
                p.tracks[lane].clips.append(
                    Clip(asset=len(p.assets), start=frame, length=length, cover=True)
                )
                p.assets.append(asset)
                if video:
                    p.assets.append(image)

            trial = History(project)
            trial.apply(place)
            engine.checkpoint()
            return place, (lane, len(trial.project.tracks[lane].clips) - 1)

        with storage.output(project, picture_path, ".png", False) as partial:
            with storage.scratch_writer(partial) as out:
                out.write(still.png)
                out.flush()
                os.fsync(out.fileno())
            image = replace(media.probe(partial), path=str(picture_path))
            require((image.kind, image.width, image.height) == ("image", still.width, still.height))
            image.credit = credit(still.history, False, still.generated)
            if not video:
                return store(image, 3 * project.fps)
            with storage.output(project, path, ".mp4", False) as partial:
                asset = replace(_encode(item, partial.parent, partial), path=str(path))
                asset.credit = credit(item.history, True, still.generated)
                return store(asset, max(1, int(asset.duration * project.fps + 1e-6)))
    except FileExistsError:
        raise ComfyError("保存中に同名ファイルが作成されました。別の名前を指定してください。") from None
    except OSError:
        raise ComfyError("保存できません。場所、空き容量、書き込み権限を確認してください。") from None
    except (ValueError, RuntimeError) as error:
        raise ComfyError(str(error)) from None
