"""A stand-in for whisper-cli in tests: finds where the 16 kHz WAV gets loud and writes an SRT.

It checks the arguments FRAMATRIX passes, prints progress like whisper.cpp, and adds a music
mark and an empty cue that FRAMATRIX must drop.
"""

import sys
import time
import wave
from array import array

args = sys.argv[1:]
value = {args[i]: args[i + 1] for i in range(len(args) - 1) if args[i].startswith("-")}
assert "-osrt" in args and "-pp" in args, args
assert open(value["-m"], "rb").read(4) == b"lmgg"
if value["-l"] == "slow":
    time.sleep(30)
with wave.open(value["-f"], "rb") as sound:
    assert sound.getframerate() == 16000 and sound.getnchannels() == 1 and sound.getsampwidth() == 2
    samples = array("h", sound.readframes(sound.getnframes()))
loud = next(i for i, s in enumerate(samples) if abs(s) > 2000) / 16000
for percent in (0, 50, 100):
    print(f"whisper_print_progress_callback: progress = {percent:3d}%", file=sys.stderr, flush=True)


def stamp(seconds):
    ms = round(seconds * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


with open(value["-of"] + ".srt", "w", encoding="utf-8") as out:
    out.write(f"1\n{stamp(0)} --> {stamp(loud)}\n [音楽]\n\n")
    out.write(f"2\n{stamp(loud)} --> {stamp(loud + 0.5)}\n こんにちは\n\n")
    out.write(f"3\n{stamp(loud + 0.5)} --> {stamp(loud + 0.9)}\n  \n\n")
    out.write(f"4\n{stamp(loud + 0.5)} --> {stamp(loud + 1.0)}\n 字幕を自動で作ります。\n\n")
