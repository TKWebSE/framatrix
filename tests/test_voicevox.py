"""The editor must never use a configured proxy, follow redirects or publish partial audio."""

import socket
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest

from fmx import voicevox as vv
from fmx.model import Asset, Project
from tests.test_voicevox_ui import signal_wav


@pytest.mark.parametrize("status,size", [(302, "2"), (200, "99999999"), (200, "-1"), (200, "200")])
def test_bad_response_is_final(monkeypatch, status, size):
    seen = []

    class Bad(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            self.send_response(status)
            self.send_header("Location", f"http://127.0.0.1:{server.server_port}/unexpected")
            self.send_header("Content-Length", size)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"[]")

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Bad) as server:
        monkeypatch.setattr(vv, "PORT", server.server_port)
        monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{server.server_port}")
        monkeypatch.setenv("NO_PROXY", "")
        thread = Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            with pytest.raises(vv.VoiceError):
                vv.Engine().speakers()
            assert seen == ["/speakers"]
        finally:
            server.shutdown()
            thread.join()


def test_timeout_and_offline(monkeypatch):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        monkeypatch.setattr(vv, "PORT", listener.getsockname()[1])
        listener.listen()
        monkeypatch.setattr(vv, "TIMEOUT", 0.15)
        with pytest.raises(vv.VoiceError, match="タイムアウト"):
            vv.Engine().speakers()
    monkeypatch.setattr(vv, "TIMEOUT", 10)
    with pytest.raises(vv.VoiceError, match="起動"):
        vv.Engine().speakers()


@pytest.mark.parametrize("text,style", [("", 1), ("x" * 301, 1), ("x\0", 1), ("x", True), ("x", -1)])
def test_invalid_request(monkeypatch, text, style):
    monkeypatch.setattr(vv.Engine, "_request", lambda *a: pytest.fail("unexpected request"))
    with pytest.raises(vv.VoiceError):
        vv.Engine().synthesize(text, style)


def test_limits_and_shape():
    for data in (b'{"x":0,"x":1}', b"NaN", b"\xff", b"[" * 2000):
        with pytest.raises(vv.VoiceError):
            vv.decode(data)
    speaker = dict(name="テスト", styles=[dict(name="会話", id=0), dict(name="歌", id=1, type="sing")])
    assert vv.styles([speaker]) == [("テスト", "会話", 0)]
    with pytest.raises(vv.VoiceError):
        vv.styles([speaker, speaker])
    for phrases in (None, [], [1], [{"moras": [], "accent": 0}]):
        with pytest.raises(vv.VoiceError):
            vv.query_body(dict(accent_phrases=phrases))
    wav = signal_wav()
    for data in (wav[:-2], wav + b"ab", wav[:22] + b"\x02" + wav[23:], wav[:24] + bytes(4) + wav[28:]):
        with pytest.raises(vv.VoiceError):
            vv.duration(data)


def test_no_overwrite_on_race_or_invalid_destination(tmp_path, monkeypatch):
    path = tmp_path / "test.wav"
    project = Project()
    engine = vv.Engine()

    def run(out):
        return vv.generate(engine, project, 0, 0, "テスト", 1, str(out))

    monkeypatch.setattr(engine, "synthesize", lambda *_: pytest.fail("no synthesis expected"))
    for name in [
        "test.wav",
        "../test.wav",
        tmp_path / ".." / "test.wav",
        tmp_path / "a.mp3",
        "//server/test.wav",
    ]:
        with pytest.raises(vv.VoiceError):
            run(name)
    project.assets.append(Asset(str(path), "audio", 1, audio=True))
    with pytest.raises(vv.VoiceError):
        run(path)
    project.assets.clear()

    def race(*args):
        path.write_bytes(b"original")
        return signal_wav()

    monkeypatch.setattr(engine, "synthesize", race)
    with pytest.raises(vv.VoiceError):
        run(path)
    assert path.read_bytes() == b"original" and not project.assets


def test_missing_track_and_cancel(tmp_path, monkeypatch):
    path = tmp_path / "new.wav"
    project = Project(tracks=[])
    engine = vv.Engine()
    monkeypatch.setattr(engine, "synthesize", lambda *_: signal_wav())

    def run():
        return vv.generate(engine, project, 0, -1, "テスト", 1, str(path))

    with monkeypatch.context() as patch:
        patch.setattr(vv.os, "fsync", lambda _: engine.cancel())
        with pytest.raises(vv.VoiceError, match="中止"):
            run()
    assert not list(tmp_path.iterdir()) and project == Project(tracks=[])
    engine = vv.Engine()
    monkeypatch.setattr(engine, "synthesize", lambda *_: signal_wav())
    place, selection = run()
    place(project)
    assert selection == (0, 0) and project.tracks[0].kind == "narration"


def test_sample_count_does_not_lose_a_whole_frame(tmp_path, monkeypatch):
    import io
    import wave

    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setparams((1, 2, vv.RATE, 0, "NONE", ""))
        stream.writeframes(bytes(98400 * 2))
    engine = vv.Engine()
    monkeypatch.setattr(engine, "synthesize", lambda *_: output.getvalue())
    p = Project(fps=30)
    apply, _ = vv.generate(engine, p, 0, -1, "テスト", 1, tmp_path / "voice.wav")
    apply(p)
    assert p.duration == 123


def reject(caplog, action):
    caplog.clear()
    with pytest.raises(vv.VoiceError) as error:
        action()
    # The screen keeps the fixed message. Only the log names the check.
    assert str(error.value) == vv.INVALID
    (record,) = caplog.records
    assert record.name == "fmx.voicevox"
    return record.getMessage()


def header_reply(monkeypatch, *headers, body=b"[]"):
    class Reply(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            for key, value in headers:
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Reply)
    monkeypatch.setattr(vv, "PORT", server.server_port)
    return server


JSON_TYPE = ("Content-Type", "application/json")


@pytest.mark.parametrize(
    "headers,reason",
    [
        ([("Content-Type", "audio/x-wav"), ("Content-Length", "2")], "Content-Type is audio/x-wav"),
        ([("Content-Type", "秘密".encode().decode("latin-1")), ("Content-Length", "2")], "Content-Type is"),
        ([JSON_TYPE], "0 Content-Length headers"),
        ([JSON_TYPE, ("Content-Length", "2"), ("Content-Length", "2")], "2 Content-Length headers"),
        ([JSON_TYPE, ("Content-Length", "-2")], "Content-Length is not"),
        ([JSON_TYPE, ("Content-Length", "0")], "Content-Length 0, limit"),
        ([JSON_TYPE, ("Content-Length", "2"), ("Transfer-Encoding", "x")], "Transfer-Encoding is present"),
        ([JSON_TYPE, ("Content-Length", "2"), ("Content-Encoding", "br")], "Content-Encoding is present"),
        ([JSON_TYPE, ("Content-Length", "9")], "received 2 of 9 bytes"),
    ],
)
def test_log_names_the_failed_header_check(monkeypatch, caplog, headers, reason):
    with header_reply(monkeypatch, *headers) as server:
        thread = Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            message = reject(caplog, vv.Engine().speakers)
        finally:
            server.shutdown()
            thread.join()
    assert reason in message and "秘密" not in message


def test_log_names_the_failed_wav_field_and_never_the_script(monkeypatch, caplog):
    wav = signal_wav()
    for offset, value, reason in (
        (0, b"RIFX", "RIFF id differs"),
        (16, b"\x12\0", "fmt chunk size is 18, expected 16"),
        (22, b"\x02\0", "channels is 2, expected 1"),
        (24, (48000).to_bytes(4, "little"), "sample rate is 48000, expected 24000"),
        (36, b"LIST", "data id differs"),
    ):
        data = wav[:offset] + value + wav[offset + len(value) :]
        assert reason in reject(caplog, lambda data=data: vv.duration(data))
    assert "WAV size 10 bytes" in reject(caplog, lambda: vv.duration(wav[:10]))
    script = "他人に見せない台本"
    monkeypatch.setattr(vv.Engine, "_request", lambda *a, **k: b'{"kana": "' + script.encode() + b'"}')
    message = reject(caplog, lambda: vv.Engine().synthesize(script, 1))
    assert "unexpected JSON structure" in message and script not in caplog.text
    monkeypatch.setattr(vv.Engine, "_request", lambda *a, **k: script.encode())
    assert "not valid UTF-8 JSON" in reject(caplog, lambda: vv.Engine().synthesize(script, 1))
    assert script not in caplog.text
