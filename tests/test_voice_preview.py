"""Exercise the in-memory playback adapter without touching an audio device."""

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtMultimedia import QMediaPlayer

from fmx import voice_preview
from tests.test_voicevox_ui import signal_wav


@pytest.fixture
def simulated_player(monkeypatch):
    class FakePlayer(QObject):
        MediaStatus = QMediaPlayer.MediaStatus
        mediaStatusChanged = Signal(object)
        errorOccurred = Signal(object, str)

        def __init__(self, parent):
            super().__init__(parent)
            self.device = None
            self.played = False
            self.stopped = False

        def setAudioOutput(self, audio):
            self.audio = audio

        def setSourceDevice(self, device, url):
            assert url.isEmpty()
            assert device.isReadable() and not device.isSequential()
            self.device = device

        def play(self):
            self.played = True

        def stop(self):
            self.stopped = True
            self.mediaStatusChanged.emit(self.MediaStatus.EndOfMedia)

        def setSource(self, url):
            assert url.isEmpty()
            self.device = None

    class FakeDevice:
        def isNull(self):
            return False

    class FakeDevices:
        @staticmethod
        def defaultAudioOutput():
            return FakeDevice()

    monkeypatch.setattr(voice_preview, "QMediaPlayer", FakePlayer)
    monkeypatch.setattr(voice_preview, "QAudioOutput", QObject)
    monkeypatch.setattr(voice_preview, "QMediaDevices", FakeDevices)
    return FakePlayer


def test_playback_uses_seekable_wav_buffer_and_stop_releases_it(app, simulated_player):
    preview = voice_preview.AudioPreview(None)
    messages = []
    preview.finished.connect(messages.append)
    wav = signal_wav()
    preview.play(wav)
    player = preview.player
    assert player.played and player.device is preview.buffer
    assert bytes(player.device.peek(len(wav))) == wav
    preview.stop()
    assert not preview.active and player.stopped
    assert player.device is None and not preview.buffer.isOpen() and preview.buffer.data().isEmpty()
    assert not messages  # Fake backend signals end-of-media during stop; ignored.
    player.errorOccurred.emit(None, "ignored")
    assert not messages


@pytest.mark.parametrize(
    "state", [QMediaPlayer.MediaStatus.EndOfMedia, QMediaPlayer.MediaStatus.InvalidMedia]
)
def test_finish_notification_allows_owner_to_release_buffer(app, simulated_player, state):
    preview = voice_preview.AudioPreview(None)
    messages = []

    def finish(message):
        messages.append(message)
        preview.stop()

    preview.finished.connect(finish)
    preview.play(signal_wav())
    preview.player.mediaStatusChanged.emit(state)
    assert len(messages) == 1 and not preview.active and preview.buffer.data().isEmpty()
