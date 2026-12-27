"""Use installed local FFmpeg tools. Never interpret filenames as shell code."""

import json
import os
import subprocess
from pathlib import Path

from .model import Asset, number, require
from .storage import MEDIA, check_drive, check_path, linked, local

FORMATS = (
    "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,wav,mp3,aac,flac,ogg,png_pipe,jpeg_pipe,webp_pipe,bmp_pipe"
)
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def executable(name):
    require(name in ("ffmpeg", "ffprobe", "whisper-cli"))
    filename = name + (".exe" if os.name == "nt" else "")
    links = []
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        try:
            folder = check_drive(check_path(directory.strip('"')))
            if linked(folder):
                links.append(folder)  # Not followed: a link may point anywhere, even a share.
                continue
            path = folder / filename
            if folder != Path.cwd() and path.is_symlink():
                links.append(path)
            elif folder != Path.cwd() and path.is_file() and os.access(path, os.X_OK):
                return str(path)
        except (ValueError, OSError):
            continue
    advice = f"{filename} が入っている bin フォルダ（ショートカットやリンクではない実際のフォルダ）を PATH に追加してください"
    if links:
        raise RuntimeError(f"{filename} が見つかりません。PATH のリンクは使えません: {links[0]}\n{advice}")
    raise RuntimeError(f"{filename} が見つかりません。インストールして、{advice}")


def source(path):
    """Open-time checks for a media file. Every message names the file, so it can be relinked."""
    path = check_path(path)
    try:
        local(path)
    except ValueError as error:
        raise ValueError(f"{error}\n素材: {path}\n接続や場所を確かめるか、再リンクしてください") from None
    require(path.suffix.lower() in MEDIA, f"非対応の素材形式です: {path.name}")
    require(path.is_file(), f"素材が見つかりません: {path}\n移動した場合は再リンクしてください")
    return path


def input_args(path):
    path = source(path)
    return ["-protocol_whitelist", "file", "-format_whitelist", FORMATS, "-i", str(path)]


def run(name, args):
    cmd = [executable(name), "-v", "error", *args]
    try:
        r = subprocess.run(
            cmd, check=False, stdin=subprocess.DEVNULL, capture_output=True, creationflags=FLAGS, timeout=15
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"{name} が応答しません") from exc
    if r.returncode:
        raise ValueError("処理できない素材です。 " + r.stderr.decode("utf-8", "replace")[-400:])
    return r.stdout


def inspect(path):
    args = [
        "-show_entries",
        (
            "format=duration,format_name:stream=codec_type,codec_name,"
            "width,height,duration,nb_frames,avg_frame_rate:stream_disposition=attached_pic:"
            "stream_side_data=rotation"
        ),
        "-of",
        "json",
        *input_args(path),
    ]
    return json.loads(run("ffprobe", args))


def probe(path):
    data = inspect(path)
    streams = data.get("streams", [])
    video = next(
        (
            s
            for s in streams
            if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")
        ),
        None,
    )
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    require(video or audio, "使用できる映像・音声がありません")
    fmt = data["format"]
    image = fmt["format_name"].endswith("_pipe")
    w, h = (video["width"], video["height"]) if video else (0, 0)
    if video:
        number(w, 1, 16384, True, "素材の幅")
        number(h, 1, 16384, True, "素材の高さ")
        require(w * h <= 40_000_000, "解像度が大きすぎます")
        if any(side.get("rotation", 0) % 180 for side in video.get("side_data_list", [])):
            w, h = h, w
    duration = 0.0
    if not image:
        duration = float((video or audio).get("duration") or fmt.get("duration", 0))
        number(duration, 1e-6, 7 * 86400, name="素材の長さ", unit=" 秒")
    return Asset(
        str(path), "image" if image else "video" if video else "audio", duration, w, h, bool(audio)
    )
