"""Independent checks of the encoded media, outside FMX's own probing code."""

import json
import math
import subprocess
from array import array


def probe(path):
    data = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)],
        timeout=15,
    )
    streams = json.loads(data)["streams"]
    assert len(streams) == 2
    by_type = {s["codec_type"]: s for s in streams}
    video, audio = by_type["video"], by_type["audio"]
    assert video["codec_name"] == "h264"
    assert audio["codec_name"] == "aac"
    return video, audio


def decode(path, *options):
    return subprocess.check_output(
        ["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), *options, "pipe:1"],
        timeout=30,
    )


def rgb_frames(path, width, height, frames):
    select = "+".join(f"eq(n\\,{n})" for n in frames)
    raw = decode(
        path,
        "-an",
        "-vf",
        f"select={select}",
        "-fps_mode",
        "passthrough",
        "-pix_fmt",
        "rgb24",
        "-f",
        "rawvideo",
    )
    size = width * height * 3
    assert len(raw) == len(frames) * size
    return {n: raw[i * size : (i + 1) * size] for i, n in enumerate(frames)}


def channels(path):
    samples = array("h")
    samples.frombytes(decode(path, "-vn", "-ar", "48000", "-ac", "2", "-f", "s16le"))
    return samples[::2], samples[1::2]


def rms(samples, start, duration=0.1):
    segment = samples[round(start * 48_000) : round((start + duration) * 48_000)]
    return math.sqrt(sum(v * v for v in segment) / len(segment))
