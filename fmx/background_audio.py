"""Optional, user-selected local background audio shared by both templates."""

from dataclasses import dataclass
from html import escape
from pathlib import Path

from PySide6.QtCore import QProcess, QTimer
from PySide6.QtWidgets import QCheckBox, QDialog, QFileDialog, QPushButton, QSpinBox, QVBoxLayout

from . import media, storage
from .controls import button, label, row
from .drop_files import FileDrop
from .model import Clip, Track, require
from .voice_preview import AudioPreview

EXT = {".wav", ".flac", ".mp3", ".ogg", ".aac", ".m4a"}


@dataclass(frozen=True)
class Background:
    path: str = ""
    volume: int = 15
    loop: bool = False


def validate(b):
    require(type(b) is Background and type(b.path) is str and len(b.path) <= 4096)
    require(type(b.volume) is int and 0 <= b.volume <= 100 and type(b.loop) is bool)
    if b.path:
        require(storage.check_path(b.path).suffix.lower() in EXT, "ローカル音声を選んでください。")


def snapshot(b):
    validate(b)
    path = media.source(b.path)
    return b, path.stat()


def place(project, selection):
    for kind, title in (
        ("overlay", "オーバーレイ"),
        ("video", "映像"),
        ("subtitle", "字幕"),
        ("narration", "ナレーション"),
        ("bgm", "BGM"),
        ("se", "SE（効果音）"),
    ):
        if not any(t.kind == kind for t in project.tracks):
            project.tracks.insert(2 if kind == "overlay" else len(project.tracks), Track(kind, title))
    if selection is None:
        return
    b, before = selection
    validate(b)
    path = media.source(b.path)
    storage.unchanged(before, path.stat())
    asset = media.probe(path)
    storage.unchanged(before, media.source(path).stat())
    require(asset.kind == "audio" and asset.audio, "BGM は音声ファイルを指定してください。")
    frames = int(asset.duration * project.fps)
    total = project.duration
    require(frames >= 1 and total > 0, "BGM または映像が短すぎます。")
    track = next(t for t in project.tracks if t.kind == "bgm")
    index = len(project.assets)
    project.assets.append(asset)
    for start in range(0, total, frames):
        track.clips.append(
            Clip(asset=index, start=start, length=min(frames, total - start), volume=b.volume / 100)
        )
        if not b.loop:
            break


class Panel(QPushButton):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("templateMusic")
        self.clicked.connect(self.open_settings)
        self.restore(Background())
        self.drop = FileDrop(self, EXT, self.pick, lambda msg: parent.status.setText(msg))

    def restore(self, b):
        validate(b)
        self.value = b
        self.setText("BGM　なし" if not b.path else f"BGM　{Path(b.path).name[:12]}　{b.volume}%")
        self.setToolTip(escape(b.path) or "利用可能な音声を1件ドロップ、またはクリックして設定")

    def pick(self, path):
        self.open_settings(path)

    def open_settings(self, path=None):
        d = Settings(self, self.value, path or None)
        if d.exec():
            self.restore(d.result_value())
        d.deleteLater()

    def confirmed(self, ask):
        if not self.value.path:
            return None
        if not ask(
            f"このローカル音源を使用する権利を確認しましたか？\n{self.value.path}\n生成後にクレジットを確認してください。"
        ):
            raise ValueError("BGM の使用を取り消しました。")
        return snapshot(self.value)


class Settings(QDialog):
    def __init__(self, parent, b, path=None):
        super().__init__(parent)
        self.setWindowTitle("BGM 設定")
        self.resize(530, 240)
        self.player = self.process = None
        self.path = str(path or b.path)
        self.name = label(self.path or "音源なし")
        self.name.setWordWrap(True)
        self.volume = QSpinBox()
        self.volume.lineEdit().setAcceptDrops(False)
        self.volume.setRange(0, 100)
        self.volume.setSuffix(" %")
        self.volume.setValue(b.volume)
        self.loop = QCheckBox("映像の終わりまで繰り返す")
        self.loop.setChecked(b.loop)
        self.status = label("許諾済み音源のみ。プリセットには音源のパスも保存します。", "hint")
        layout = QVBoxLayout(self)
        layout.addWidget(self.name)
        self.choose = button("音源を選択", "chooseMusic", self.browse)
        self.drop = FileDrop(self.choose, EXT, self.set_path, self.status.setText)
        layout.addWidget(
            row(
                self.choose,
                button("なし", "clearMusic", lambda: self.set_path("")),
                None,
                button("試聴 8秒", "hearMusic", self.listen),
                button("停止", "stopMusic", self.stop),
            )
        )
        layout.addWidget(row(label("音量"), self.volume, None, self.loop))
        layout.addWidget(self.status)
        layout.addWidget(
            row(
                None,
                button("キャンセル", "rejectMusic", self.reject),
                button("適用", "applyMusic", self.accept),
            )
        )
        self.finished.connect(self.stop)

    def result_value(self):
        return Background(self.path, self.volume.value(), self.loop.isChecked())

    def set_path(self, path):
        self.stop()
        self.path = str(path)
        self.name.setText(self.path or "音源なし")

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "BGM を選択",
            "",
            "音声 (*.wav *.flac *.mp3 *.ogg *.aac *.m4a)",
            options=QFileDialog.Option.DontResolveSymlinks,
        )
        if path:
            try:
                path = media.source(path)
                require(path.suffix.lower() in EXT)
                self.set_path(path)
            except (ValueError, OSError):
                self.status.setText("音源を確認してください。")

    def accept(self):
        try:
            validate(self.result_value())
        except ValueError:
            self.status.setText("ローカル音源を確認してください。")
            return
        super().accept()

    def stop(self):
        if self.process:
            process, self.process = self.process, None
            process.kill()
            process.deleteLater()
        if self.player:
            self.player.stop()
            self.player = None

    def listen(self):
        self.stop()
        try:
            b = self.result_value()
            validate(b)
            args = media.input_args(b.path)
            exe = media.executable("ffmpeg")
        except (OSError, ValueError, RuntimeError):
            self.status.setText("ローカル音源と FFmpeg を確認してください。")
            return
        proc = self.process = QProcess(self)

        def finish(code):
            if proc is not self.process:
                return
            self.process = None
            proc.deleteLater()
            try:
                require(code == 0)
                player = self.player = AudioPreview(self)
                player.audio.setVolume(b.volume / 100)
                player.finished.connect(lambda msg: self.stop() if self.player is player else None)
                player.play(bytes(proc.readAllStandardOutput()))
                self.status.setText("先頭から最大8秒を試聴します。")
            except (RuntimeError, ValueError):
                self.stop()
                self.status.setText("音源または出力デバイスを確認してください。")

        proc.finished.connect(finish)
        proc.errorOccurred.connect(lambda _: finish(1))
        proc.setStandardErrorFile(QProcess.nullDevice())
        proc.start(
            exe,
            [
                "-v",
                "error",
                "-nostdin",
                *args,
                "-vn",
                "-t",
                "8",
                "-ac",
                "2",
                "-ar",
                "48000",
                "-f",
                "wav",
                "pipe:1",
            ],
        )
        QTimer.singleShot(15000, lambda: self.stop() if self.process is proc else None)
