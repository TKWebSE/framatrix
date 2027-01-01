"""Opt-in Windows startup. No discovery, downloads, PATH search or process-name kills."""

import hashlib
import json
import os
import subprocess
from time import monotonic

from PySide6.QtCore import QSettings

from . import storage, voicevox

BUSY = "50021 番で公式 VOICEVOX を確認できません。他のサービスと接続設定を確認してください。"
INVALID = "公式版の run.exe と同じフォルダーの engine_manifest.json を確認してください。"
CHANGED = "エンジンが変更されています。自動準備を解除し、公式版を確認して登録し直してください。"
SETTING = "voicevox/approved"


def settings():
    config = QSettings(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, "TKWebSE", "FRAMATRIX")
    config.setFallbacksEnabled(False)
    return config


def read_setting():
    if os.name != "nt":
        return None
    raw = settings().value(SETTING)
    if not isinstance(raw, str) or len(raw) > 33000:
        return None
    try:
        pair = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if isinstance(pair, list) and len(pair) == 2 and all(isinstance(x, str) and x for x in pair):
        return tuple(pair)
    return None


def save_setting(pair):
    config = settings()
    if pair:
        config.setValue(SETTING, json.dumps(pair, ensure_ascii=False))
    else:
        config.remove(SETTING)
    config.sync()
    if config.status() != QSettings.Status.NoError:
        raise voicevox.VoiceError("自動準備の設定を保存できません。")


def identity(data):
    # A compatibility check, not authentication of the loopback peer.
    return (
        isinstance(data, dict)
        and data.get("name") in ("VOICEVOX ENGINE", "VOICEVOX Engine")
        and data.get("brand_name") == "VOICEVOX"
        and data.get("uuid") == "074fc39e-678b-4c13-8916-ffca8d505d1d"
        and data.get("default_sampling_rate") == 24000
    )


def probe(engine):
    try:
        raw = engine._request("GET", "/engine_manifest", timeout=4, max_json=16 * 1024**2)
        if identity(voicevox.decode(raw)):
            return True
    except voicevox.Refused:
        return False
    except voicevox.VoiceError:
        engine.checkpoint()
    raise voicevox.VoiceError(BUSY)


def verify(engine):
    if not probe(engine):
        raise voicevox.VoiceError(voicevox.OFFLINE)


def fingerprint(filename, engine):
    try:
        path = storage.local(filename)
        manifest = storage.local(path.with_name("engine_manifest.json"))
        if (
            path.name.lower() != "run.exe"
            or not path.is_file()
            or not manifest.is_file()
            or not 0 < path.stat().st_size <= 512 * 1024**2
            or path.stat().st_nlink != 1
        ):
            raise ValueError
        with manifest.open("rb") as stream:
            raw = stream.read(65537)
        if len(raw) > 65536 or not identity(voicevox.decode(raw)):
            raise ValueError
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            if stream.read(2) != b"MZ":
                raise ValueError
            stream.seek(0)
            for _ in range(513):
                engine.checkpoint()
                block = stream.read(1024**2)
                if not block:
                    return str(path), digest.hexdigest()
                digest.update(block)
    except (ValueError, OSError):
        pass
    raise voicevox.VoiceError(INVALID)


def lock_executable(path):
    """Deny replacement and writes during the final check and CreateProcess."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.restype = wintypes.HANDLE
    create.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    handle = create(str(path), 0x80000000, 1, None, 3, 0x00200000, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return lambda: kernel.CloseHandle(wintypes.HANDLE(handle))


def launch(pair, engine):
    if os.name != "nt":
        raise voicevox.VoiceError("自動準備は Windows 版で利用できます。")
    path = storage.local(pair[0])
    if path.name.lower() != "run.exe":
        raise voicevox.VoiceError(INVALID)
    unlock = lock_executable(path)
    try:
        return start_pinned(pair, engine, path)
    finally:
        unlock()


def start_pinned(pair, engine, path):
    if fingerprint(str(path), engine) != pair:
        raise voicevox.VoiceError(CHANGED)
    engine.checkpoint()
    # Keep user PATH, Python startup and VOICEVOX override variables out of the child.
    allowed = {
        "SYSTEMROOT",
        "WINDIR",
        "APPDATA",
        "LOCALAPPDATA",
        "USERPROFILE",
        "TEMP",
        "TMP",
        "PROGRAMDATA",
    }
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    return subprocess.Popen(
        [str(path), "--host", "127.0.0.1", "--port", "50021", "--disable_mutable_api"],
        executable=str(path),
        cwd=path.parent,
        shell=False,
        creationflags=subprocess.CREATE_NO_WINDOW,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


class Service:
    """Only one startup worker per window. A Popen handle, never a PID from the peer."""

    def __init__(self):
        self.approved = read_setting()
        self.owned = None
        self.job = None
        self.error = ""

    def prepare(self, engine):
        if probe(engine):
            return
        if not self.approved:
            raise voicevox.VoiceError(voicevox.OFFLINE)
        if self.owned is None or self.owned.poll() is not None:
            try:
                self.owned = launch(self.approved, engine)
            except (OSError, ValueError):
                raise voicevox.VoiceError(INVALID) from None
        deadline = monotonic() + 45
        try:
            while monotonic() < deadline:
                engine.checkpoint()
                if self.owned.poll() is not None:
                    raise voicevox.VoiceError(
                        "公式エンジンが終了しました。インストール先を確認してください。"
                    )
                if probe(engine):
                    return
                engine.stopped.wait(0.4)
            raise voicevox.VoiceError("起動待ちが時間切れです。話者を再取得してください。")
        except voicevox.VoiceError:
            self.shutdown()
            raise

    def shutdown(self):
        if self.owned is not None and self.owned.poll() is None:
            try:
                self.owned.terminate()
            except OSError:
                return
        self.owned = None
