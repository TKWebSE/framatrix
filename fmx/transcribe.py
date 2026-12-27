"""Offline speech to subtitles with whisper.cpp, which the user installs.

The sound of the chosen clips is mixed exactly as in the export, written as a 16 kHz mono WAV
in a private temporary folder, and given to `whisper-cli` with a model file the user chose.
Nothing goes over the network. The result is read back as SRT and shifted to the timeline.
"""

import os
import re
import subprocess
import tempfile
from copy import deepcopy
from pathlib import Path
from threading import Event, Thread

from . import media, render, srt, storage
from .model import require

MODEL_MAGIC = b"lmgg"  # "ggml" written little-endian at the start of a whisper.cpp model.
MAX_MODEL = 8 * 1024**3
MAX_SECONDS = 3 * 3600
LANGUAGES = {"ja": "日本語", "en": "英語", "auto": "自動で判定"}
# whisper writes sounds and silences in brackets, such as [音楽] or [BLANK_AUDIO].
MARKS = re.compile(r"[\[(（【][^\])）】]*[\])）】]|[♪♫]")


class Cancelled(render.Cancelled):
    pass


def command():
    """How to start whisper.cpp: the `whisper-cli` found on PATH. Tests put a stand-in here."""
    return [media.executable("whisper-cli")]


def check_model(path):
    """A local ggml model file. Its name and size are checked, then its first four bytes."""
    path = storage.local(path)
    require(
        path.suffix.lower() == ".bin" and path.is_file(),
        "whisper.cpp のモデル（ggml-○○.bin）を選んでください。",
    )
    size = path.stat().st_size
    require(
        1024**2 <= size <= MAX_MODEL,
        "モデルファイルの大きさが想定外です。ggml 形式のモデルを選んでください。",
    )
    with path.open("rb") as stream:
        require(
            stream.read(4) == MODEL_MAGIC,
            "whisper.cpp の ggml 形式のモデルではありません。ggml-○○.bin を選んでください。",
        )
    return path


# Better models first. Any other ggml-*.bin found beside whisper-cli comes after these.
PREFERRED = ("large-v3-turbo", "large-v3", "large-v2", "medium", "small", "base", "tiny")


def default_model():
    """A model next to whisper-cli or in its models folder, so it need not be chosen each time."""
    try:
        folder = Path(media.executable("whisper-cli")).parent
    except (RuntimeError, ValueError):
        return None
    found = []
    for place in (folder, folder / "models"):
        try:
            found += [path for path in place.glob("ggml-*.bin") if path.is_file()]
        except OSError:
            continue

    def rank(path):
        name = path.stem.removeprefix("ggml-")
        return next((i for i, key in enumerate(PREFERRED) if name.startswith(key)), len(PREFERRED)), name

    for path in sorted(found, key=rank):
        try:
            return str(check_model(path))
        except (ValueError, OSError):
            continue
    return None


def sources(project, lane, index):
    """The clips to listen to: the selected clip, or every clip of the selected track.

    Returns a project that holds only those clips, shifted to start at frame 0, and the frame
    where it started on the timeline.
    """
    require(0 <= lane < len(project.tracks), "文字起こしするトラックかクリップを選んでください。")
    track = project.tracks[lane]
    chosen = [track.clips[index]] if 0 <= index < len(track.clips) else list(track.clips)
    heard = [
        c
        for c in chosen
        if c.asset is not None and project.assets[c.asset].audio and not c.muted and not track.muted
    ]
    require(heard, "選んだクリップまたはトラックに、聞こえる音声がありません。")
    first = min(c.start for c in heard)
    work = deepcopy(project)
    work.tracks = [deepcopy(track)]
    work.tracks[0].clips = [deepcopy(c) for c in heard]
    for c in work.tracks[0].clips:
        c.start -= first
    require(work.duration <= MAX_SECONDS * work.fps, "一度に文字起こしできるのは3時間までです。")
    return work, first


def _run(args, stop, report, log, base, span):
    """Run a tool, report whisper's progress lines, and kill it on cancel."""
    proc = subprocess.Popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        creationflags=media.FLAGS,
    )
    finished = Event()

    def watch():
        while not finished.wait(0.1):
            if stop.is_set():
                proc.kill()
                return

    watcher = Thread(target=watch, daemon=True)
    watcher.start()
    try:
        for raw in proc.stderr:
            line = raw.decode("utf-8", "replace")
            log.append(line[-300:])
            del log[:-20]
            found = re.search(r"progress\s*=\s*(\d+)%", line)
            if found and report:
                report(base + span * min(100, int(found.group(1))) // 100)
        return proc.wait()
    finally:
        finished.set()
        watcher.join()
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        proc.stderr.close()
        if stop.is_set():
            raise Cancelled("文字起こしを中止しました")


def clean(data):
    """Keep cues with words. whisper leaves leading spaces and marks music or silence."""
    text = data.decode("utf-8-sig", "replace").replace("\r\n", "\n").replace("\r", "\n")
    blocks = []
    for block in re.split(r"\n(?:[ \t]*\n)+", text.strip("\n")):
        lines = block.split("\n")
        timing = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if timing is None:
            continue
        body = [line.strip() for line in lines[timing + 1 :]]
        body = [line for line in body if MARKS.sub("", line).strip(" 　.。、…～ー-")]
        if body:
            blocks.append("\n".join([lines[timing].strip(), *body]))
    return "\n\n".join(blocks).encode("utf-8")


def transcribe(project, lane, index, model, language="ja", stop=None, report=None):
    """Return subtitle clips placed on the project's timeline."""
    stop = stop or Event()
    require(language in LANGUAGES, "言語を選んでください。")
    model = check_model(model)
    work, first = sources(project, lane, index)
    whisper = command()
    render._refresh(work, stop)
    log = []
    with tempfile.TemporaryDirectory(prefix="fmx-whisper-", ignore_cleanup_errors=True) as folder:
        wav = Path(folder) / "voice.wav"
        mix = render._sound(work)
        # render._sound expects a picture as input 0; a silent source stands in and is not used.
        at = mix.index("0:v:0")
        del mix[at - 1 : at + 1]
        args = [
            media.executable("ffmpeg"),
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=16000:cl=mono",
            *mix,
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            "-f",
            "wav",
            str(wav),
        ]
        if report:
            report(2)
        result = _run(args, stop, None, log, 0, 0)
        require(result == 0 and wav.is_file(), "音声を取り出せませんでした " + "".join(log)[-300:])
        if report:
            report(10)
        threads = str(max(1, min(8, (os.cpu_count() or 2) - 1)))
        out = Path(folder) / "subtitles"
        args = [
            *whisper,
            "-m",
            str(model),
            "-f",
            str(wav),
            "-l",
            language,
            "-t",
            threads,
            "-osrt",
            "-of",
            str(out),
            "-pp",
        ]
        result = _run(args, stop, report, log, 10, 88)
        produced = out.with_suffix(".srt")
        require(
            result == 0 and produced.is_file(),
            "文字起こしに失敗しました。モデルと whisper-cli の版を確かめてください。\n"
            + "".join(log)[-400:],
        )
        data = produced.read_bytes()[: srt.MAX_BYTES + 1]
    cleaned = clean(data)
    require(cleaned, "話し声が見つかりませんでした。")
    clips = srt.parse(cleaned, project)
    for c in clips:
        c.start += first
    if report:
        report(100)
    return clips
