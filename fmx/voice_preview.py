"""Play validated local VOICEVOX audio in memory; never publish a media file."""

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer


class AudioPreview(QObject):
    """Each audition owns one seekable buffer and one player, disposed on stop."""

    finished = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.buffer = QBuffer(self)
        self.active = False
        self.player.errorOccurred.connect(self.error)
        self.player.mediaStatusChanged.connect(self.media_status)

    def play(self, wav):
        if QMediaDevices.defaultAudioOutput().isNull():
            raise RuntimeError("No audio output")
        self.buffer.setData(QByteArray(wav))
        if not self.buffer.open(QIODevice.OpenModeFlag.ReadOnly):
            raise RuntimeError("Cannot open audio buffer")
        self.active = True
        # A seekable source device holds the complete, validated WAV. No URL or file path.
        self.player.setSourceDevice(self.buffer, QUrl())
        if self.active:
            self.player.play()

    def error(self, *_):
        if self.active:
            self.finished.emit("試聴を再生できませんでした。音声出力先を確認してください。")

    def media_status(self, status):
        if self.active:
            if status == QMediaPlayer.MediaStatus.EndOfMedia:
                self.finished.emit("試聴が完了しました。")
            elif status == QMediaPlayer.MediaStatus.InvalidMedia:
                self.error()

    def stop(self):
        self.active = False
        self.player.stop()
        self.player.setSource(QUrl())  # Release the device before closing its memory buffer.
        self.buffer.close()
        self.buffer.setData(QByteArray())
        self.deleteLater()
