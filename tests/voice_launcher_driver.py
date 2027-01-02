"""Qt input for a disposable launcher subprocess, never imported by the editor."""

import os
import socket
import traceback
from pathlib import Path
from unittest.mock import Mock


def exercise():
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QFileDialog

        from fmx.ui import MainWindow
        from tests.test_ui import click, settle, wait_until

        w = next(x for x in QApplication.topLevelWidgets() if isinstance(x, MainWindow))
        assert not w.voice_service.approved and w.voice_service.job is None
        w.showNormal()
        w.resize(1100, 740)
        settle(w)
        mic = w.voice_button.icon()
        assert not mic.isNull()
        script = "明日も青い空です。"
        # Reserve a loopback port without listening. No installed service can answer.
        with socket.socket() as offline:
            offline.bind(("127.0.0.1", 0))
            voicevox.PORT = offline.getsockname()[1]
            click(w, "voicevox")
            d = w.voice_dialog
            d.script.setPlainText(script)
            wait_until(lambda: d.job is None, timeout=10)
            assert voicevox.OFFLINE in d.status.text() and d.load.text() in d.status.text()
            assert not d.generate.isEnabled() and d.load.isEnabled() and d.rules.isEnabled()
            assert not d.script.isReadOnly() and not w.project.assets
        voicevox.PORT = int(os.environ["TEST_PORT"])
        click(d, "loadSpeakers", wait=False)
        wait_until(lambda: d.job is None, timeout=10)
        assert d.script.toPlainText() == script
        assert d.styles.count() == 2 and d.choices[0].icon and d.choices[0].portrait
        assert not d.credit.isVisible() and d.script.height() > 180
        click(d, "voicePortrait", wait=False)
        wait_until(d.styles.view().isVisible, timeout=5)
        QTest.keyClick(d.styles.view(), Qt.Key.Key_End)
        QTest.keyClick(d.styles.view(), Qt.Key.Key_Return)
        assert d.styles.currentData() == ("テスト話者", 42)
        wait_until(lambda: d.job is None, timeout=10)
        click(d, "loadSpeakers", wait=False)
        wait_until(lambda: d.job is None, timeout=10)
        assert d.styles.currentData() == ("テスト話者", 42) and d.script.toPlainText() == script
        assert w.voice_button.icon().cacheKey() == mic.cacheKey()
        folder = Path(os.environ["TEST_FOLDER"])
        QFileDialog.getSaveFileName = lambda *_args, **_kwargs: (str(folder / "試験音声.wav"), "")
        click(d, "generateVoice", wait=False)
        wait_until(lambda: w.voice_dialog is None, timeout=15)
        settle(w)
        assert w.project.tracks[w.lane].kind == "narration"
        assert w.project.assets[0].credit.notice == "VOICEVOX:テスト話者"
        assert not w.project.assets[0].credit.confirmed
        voice_start.launch.assert_not_called()
        (folder / "完了").write_text("OK")
        w.discard = lambda: True
        w.close()
    except BaseException:
        traceback.print_exc()
        os._exit(1)


if __name__ == "sitecustomize":
    # A sitecustomize import failure normally lets Python continue. Fail closed before
    # the application sees an actual registration or the default loopback port.
    try:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication

        from fmx import voice_start, voicevox

        voice_start.read_setting = lambda: None
        voice_start.launch = Mock(side_effect=AssertionError("unexpected engine startup"))
        voicevox.PORT = int(os.environ["TEST_PORT"])
        original = QApplication.exec

        def start(app):
            QTimer.singleShot(150, exercise)
            return original()

        QApplication.exec = start
    except BaseException:
        traceback.print_exc()
        os._exit(1)
