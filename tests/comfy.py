"""Private loopback stand-in for ComfyUI. It follows the routes and records of v0.50.0."""

import json
import re
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from socketserver import ThreadingTCPServer
from threading import Event, Thread
from urllib.parse import parse_qs, urlsplit

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QColor, QImage

SECRET = "engine-detail C:\\Users\\someone"


def png(width, height, color, text=""):
    image = QImage(width, height, QImage.Format.Format_RGB888)
    image.fill(QColor(color))
    if text:
        image.setText("prompt", text)  # ComfyUI embeds the whole graph like this.
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "PNG")
    return bytes(buffer.data())


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        s = self.server
        url = urlsplit(self.path)
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        s.calls.append((self.command, url.path))
        assert self.headers["Host"].startswith("127.0.0.1:")
        handler = getattr(self, self.command.lower() + "_" + url.path.split("/")[2], None)
        if handler is None:
            return self.send_error(404)
        try:
            handler(url, body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # A cancelled client may close first.

    do_POST = do_GET

    def reply(self, data, mime="application/json"):
        if mime == "application/json":
            data = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def get_system_stats(self, url, body):
        self.reply(self.server.stats)

    def get_models(self, url, body):
        self.reply(self.server.models)

    def get_object_info(self, url, body):
        node = url.path.split("/")[-1]
        module = self.server.modules.get(node, "nodes")
        self.reply({node: {"python_module": module}} if module else {})

    def get_queue(self, url, body):
        self.reply(self.server.queue)

    def post_prompt(self, url, body):
        s = self.server
        data = json.loads(body)
        s.jobs.append(data)
        s.entered.set()
        self.reply({"prompt_id": data["prompt_id"], "number": len(s.jobs), "node_errors": {}})

    def get_history(self, url, body):
        s = self.server
        job = next(j for j in s.jobs if j["prompt_id"] == url.path.split("/")[-1])
        if not s.release.is_set():
            return self.reply({})
        graph = job["prompt"]
        video = "start" in graph
        size = graph["start" if video else "size"]["inputs"]
        count = 14 if video else 1
        prefix = f"ComfyUI_temp_abcde_{s.jobs.index(job)}"
        files = []
        for i in range(count):
            name = f"{prefix}_{i:05}_.png"
            shade = 0 if s.frozen else i * 15
            s.files[name] = png(size["width"], size["height"], QColor(shade, 90, 200), SECRET)
            files.append({"filename": name, "subfolder": "", "type": "temp"})
        record = {
            "prompt": [0, job["prompt_id"], graph, {}, ["out"]],
            "outputs": {"out": {"images": files}},
            "status": {"status_str": "success", "completed": True, "messages": []},
        }
        failure = s.failure and (not s.fail_video or video)
        if failure:
            record["outputs"] = {}
            record["status"] = {
                "status_str": "error",
                "completed": False,
                "messages": [["execution_start", {}], s.failure],
            }
        elif s.tamper:
            s.tamper(record)
        self.reply({job["prompt_id"]: record})

    def get_view(self, url, body):
        query = parse_qs(url.query)
        assert query["type"] == ["temp"]
        self.reply(self.server.files[query["filename"][0]], "image/png")

    def post_upload(self, url, body):
        assert url.path == "/api/upload/image"
        name = re.search(rb'filename="(framatrix-[0-9a-f]{32}\.png)"', body)[1].decode()
        assert b'name="type"\r\n\r\ntemp\r\n' in body and b'name="overwrite"\r\n\r\nfalse\r\n' in body
        self.server.uploads[name] = body[body.index(b"\x89PNG") : body.rindex(b"\r\n--")]
        self.reply({"name": name, "subfolder": "", "type": "temp"})

    def remember(self, url, body):
        self.server.cleanup.append((url.path, json.loads(body)))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    post_queue = post_interrupt = post_free = post_history = remember


@contextmanager
def server():
    with ThreadingTCPServer(("127.0.0.1", 0), Handler) as s:
        s.daemon_threads = True
        s.calls, s.jobs, s.cleanup, s.files, s.uploads = [], [], [], {}, {}
        s.stats = {
            "system": {"comfyui_version": "0.50.0", "argv": ["ComfyUI/main.py", "--offline"]},
            "devices": [
                {"name": "cuda:0", "type": "cuda", "vram_total": 10 * 1024**3, "vram_free": 9 * 1024**3}
            ],
        }
        s.models = ["sd_xl_turbo_1.0_fp16.safetensors", "other.safetensors", "video\\svd.safetensors"]
        s.modules = {"SDTurboScheduler": "comfy_extras.nodes_custom_sampler"}
        s.queue = {"queue_running": [], "queue_pending": []}
        s.failure = s.tamper = None
        s.fail_video = s.frozen = False
        s.entered, s.release = Event(), Event()
        s.release.set()
        thread = Thread(target=s.serve_forever, args=(0.02,))
        thread.start()
        try:
            yield s
        finally:
            s.release.set()
            s.shutdown()
            thread.join()
