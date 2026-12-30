"""Opt-in, offline HyperFrames experiment. Never execute an arbitrary HTML project."""

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import time
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from PySide6.QtNetwork import QNetworkInterface

from . import media, render, storage
from .model import require

ROOT = Path(__file__).parent.parent / "examples" / "hyperframes"
SAMPLE = ROOT / "curve" / "index.html"
DIGEST = "942a614f5e0d66af51e833c13dbe9677e75f5de01db02c016e053445c769e1bb"
TIMEOUT = 600
LIMIT = 128 * 1024**2


def offline():
    flags = QNetworkInterface.InterfaceFlag
    links = QNetworkInterface.allInterfaces()
    return bool(links) and all(
        link.flags() & flags.IsLoopBack or not link.flags() & flags.IsRunning for link in links
    )


def template(path):
    path = storage.local(path)
    reason = "この試験版で使えるのは同梱の「点から曲線へ」と同じ index.html だけです。"
    require(path.name == "index.html" and path.is_file() and path.stat().st_size < 16384, reason)
    with path.open("rb") as source:
        data = source.read(16384).replace(b"\r\n", b"\n")
    require(hashlib.sha256(data).hexdigest() == DIGEST, reason)
    return data


def tools():
    cli = storage.local(ROOT / "node_modules/hyperframes/bin/hyperframes.mjs")
    require(cli.is_file(), "HyperFrames 未導入です。docs/HYPERFRAMES.md をご覧ください。")
    package = storage.local(cli.parents[1] / "package.json")
    require(json.loads(package.read_bytes())["version"] == "0.10.82", "HyperFrames の版が違います")
    binaries = []
    for key, names in (("FMX_HF_NODE", ("node",)), ("FMX_HF_BROWSER", ("chrome", "chromium"))):
        require(os.environ.get(key), f"{key} に信頼できる実行ファイルの絶対パスを設定してください")
        path = storage.local(os.environ[key])
        require(
            path.name in [name + (".exe" if os.name == "nt" else "") for name in names]
            and path.is_file()
            and os.access(path, os.X_OK),
            f"{key} の実行ファイルを確認してください",
        )
        binaries.append(path)
    return cli, *binaries


def environment(folder, node, browser):
    # No inherited tokens, proxies, Node options, user profiles or package downloads.
    bins = [node.parent, *(Path(media.executable(t)).parent for t in ("ffmpeg", "ffprobe"))]
    env = {
        key: str(folder)
        for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TMP", "TEMP", "TMPDIR")
    }
    if os.name == "nt":
        root = storage.local(os.environ["SystemRoot"])
        bins.append(root / "System32")
        env["SystemRoot"] = str(root)
    env.update(
        PATH=os.pathsep.join(map(str, bins)),
        LANG="C.UTF-8",
        CI="1",
        DO_NOT_TRACK="1",
        npm_config_offline="true",
        HYPERFRAMES_BROWSER_PATH=str(browser),
        HYPERFRAMES_CHROME_SANDBOX="1",
    )
    for name in (
        "TELEMETRY",
        "UPDATE_CHECK",
        "AUTO_INSTALL",
        "OPTIONAL_INSTALL",
        "CAPTURE_DOTENV",
        "PREVIEW_DISCOVERY",
        "ORPHAN_CLEANUP",
    ):
        env["HYPERFRAMES_NO_" + name] = "1"
    return env


def terminate(proc):
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                [
                    str(storage.local(os.environ["SystemRoot"]) / "System32/taskkill.exe"),
                    "/T",
                    "/F",
                    "/PID",
                    str(proc.pid),
                ],
                capture_output=True,
                creationflags=media.FLAGS,
                timeout=10,
                check=False,
            )
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.TimeoutExpired):
        pass
    finally:
        if proc.poll() is None:
            proc.kill()


def run(command, folder, env, stop, report, output):
    def read_progress(pipe):
        for line in iter(lambda: pipe.readline(4096), b""):
            match = re.match(rb'@hf-progress .*"pct":(\d{1,3})\}', line)
            if match:
                report(min(int(match[1]), 98))

    deadline = time.monotonic() + TIMEOUT
    with subprocess.Popen(
        command,
        cwd=folder,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=os.name != "nt",
        creationflags=media.FLAGS,
    ) as proc:
        reader = Thread(target=read_progress, args=(proc.stdout,), daemon=True)
        reader.start()
        try:
            while proc.poll() is None:
                if stop.wait(0.2):
                    raise render.Cancelled()
                require(time.monotonic() < deadline, "HyperFrames が制限時間を超えました")
                require(offline(), "ネットワーク接続を検出したため生成を中止しました")
                if output.exists():
                    require(storage.local(output).stat().st_size <= LIMIT, "動画が上限を超えました")
            require(
                proc.returncode == 0,
                "生成できません。Node・Chromium のサンドボックス・FFmpeg を確認してください",
            )
        finally:
            terminate(proc)
            reader.join(timeout=2)


def verify(path):
    require(storage.local(path).is_file() and 0 < path.stat().st_size <= LIMIT, "動画サイズが不正です")
    streams = media.inspect(path)["streams"]
    require(
        len(streams) == 1
        and streams[0].get("codec_name") == "h264"
        and streams[0].get("width") == 1920
        and streams[0].get("height") == 1080
        and streams[0].get("avg_frame_rate") == "30/1"
        and streams[0].get("nb_frames") == "900"
        and abs(float(streams[0].get("duration", 0)) - 30) < 0.001,
        "30秒・1080p・30fps の無音動画ではありません",
    )
    decoded = media.run(
        "ffmpeg",
        [
            "-xerror",
            *media.input_args(path),
            "-progress",
            "pipe:1",
            "-fps_mode",
            "passthrough",
            "-f",
            "null",
            "-",
        ],
    )
    counts = re.findall(rb"(?m)^frame=(\d+)", decoded)
    require(counts and counts[-1] == b"900", "900フレームを復号できませんでした")
    return media.probe(path)


def generate(project, source, target, stop, report):
    data = template(source)
    cli, node, browser = tools()
    require(offline(), "ネットワークを無効にした隔離環境でのみ生成できます")
    target = storage.local(target)
    if stop.is_set():
        raise render.Cancelled()
    with storage.output(project, target, ".mp4", False) as partial:
        # Never run the CLI beside the user's assets, project config or output.
        with TemporaryDirectory() as temp:
            folder = storage.local(temp)
            movie = folder / "curve.mp4"
            scene = folder / "scene"
            scene.mkdir()
            (scene / "index.html").write_bytes(data)
            command = [
                str(node),
                str(cli),
                "render",
                "scene",
                "--output",
                str(movie),
                "--refuse-outside-files",
                "--no-best-effort",
                "--workers",
                "1",
                "--no-browser-gpu",
                "--low-memory-mode",
                "--fps",
                "30",
                "--browser-timeout",
                "12",
            ]
            run(command, folder, environment(folder, node, browser), stop, report, movie)
            if stop.is_set():
                raise render.Cancelled()
            require(
                storage.local(movie).is_file() and 0 < movie.stat().st_size <= LIMIT, "動画サイズが不正です"
            )
            with movie.open("rb") as src, storage.scratch_writer(partial) as dst:
                shutil.copyfileobj(src, dst)
        asset = verify(partial)
        if stop.is_set():
            raise render.Cancelled()
    report(100)
    return [replace(asset, path=str(target))]
