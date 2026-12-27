"""Local installation check used by setup-windows.cmd."""

from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtWidgets import QApplication

from . import fonts
from .media import run
from .model import Clip, Project
from .render import render


def main():
    app = QApplication([])
    for tool in ("ffmpeg", "ffprobe"):
        print(run(tool, ["-version"]).decode(errors="replace").splitlines()[0])
    missing = [f.label for f in fonts.FACES if not fonts.available(f.key)]
    if missing:
        raise SystemExit("字幕フォントを読み込めません: " + "、".join(missing))
    print(f"字幕フォント {len(fonts.FACES) - 1} 種")
    with TemporaryDirectory() as folder:
        p = Project(width=320, height=180)
        p.tracks[0].clips.append(Clip(text="日本語", length=15, size=42, fade_in=3))
        render(p, Path(folder) / "確認.mp4")
    print("OK - Qt, FFmpeg, ffprobe, H.264 / AAC")
    app.quit()


if __name__ == "__main__":
    main()
