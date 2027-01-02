"""Safety and graceful fallback of optional local speaker images."""

import base64
import struct
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest

from fmx import voice_art, voicevox
from tests.test_voicevox_ui import dummy_png


def test_png_limits_and_fallback():
    valid = dummy_png((8, 30, 50), 32, 64)
    assert voice_art.image(valid, 48).size().height() == 48
    over = bytearray(base64.b64decode(valid))
    struct.pack_into(">II", over, 16, 100000, 100000)
    for bad in (
        None,
        "https://example.invalid",
        "data:image/png;base64," + valid,
        base64.b64encode(b"<svg/>").decode(),
        valid[:-5],
        base64.b64encode(over).decode(),
        "A" * (voice_art.PNG_LIMIT * 2),
    ):
        assert voice_art.image(bad, 96) is None
    assert (
        voice_art.images(
            {
                "portrait": valid,
                "style_infos": [
                    {"id": 1, "icon": valid},
                    {"id": 1, "icon": valid},
                    {"id": True, "icon": valid},
                    {"id": 99, "icon": valid},
                ],
            },
            {1, 2},
        )[2][0]
        is not None
    )
    assert voice_art.images({"style_infos": [{"id": 1, "icon": valid}, {"id": 1, "icon": valid}]}, {1})[
        1
    ] == (None, None)


def test_uuid_only():
    assert (
        voice_art.speaker_uuid("51a95de5-0334-4c4a-97b8-b7515abb723c")
        == "51a95de5-0334-4c4a-97b8-b7515abb723c"
    )
    for value in (
        None,
        "http://example.com",
        "../speakers",
        "x",
        "a" * 36,
        "51a95de5-0334-4c4a-97b8-b7515abb723c&host=x",
    ):
        assert voice_art.speaker_uuid(value) is None


@pytest.mark.parametrize("mode", ["redirect", "oversize", "malformed", "timeout"])
def test_art_network_failure_does_not_disable_voice(monkeypatch, mode):
    import json
    import time

    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            if self.path == "/speakers":
                payload = json.dumps(
                    [
                        {
                            "name": "Test",
                            "speaker_uuid": "51a95de5-0334-4c4a-97b8-b7515abb723c",
                            "styles": [{"name": "Mode", "id": 0}],
                        }
                    ]
                ).encode()
            else:
                payload = b"not JSON"
                if mode == "timeout":
                    time.sleep(0.3)
            try:
                self.send_response(302 if mode == "redirect" and self.path != "/speakers" else 200)
                self.send_header("Content-Type", "application/json")
                if self.path != "/speakers":
                    self.send_header("Location", "https://example.invalid/unsafe")
                self.send_header(
                    "Content-Length",
                    str(voice_art.ART_RESPONSE + 1)
                    if mode == "oversize" and self.path != "/speakers"
                    else str(len(payload)),
                )
                self.end_headers()
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        monkeypatch.setattr(voicevox, "PORT", server.server_port)
        monkeypatch.setattr(voice_art, "ART_REQUEST_SECONDS", 0.1 if mode == "timeout" else 2)
        monkeypatch.setenv("HTTP_PROXY", "https://example.invalid")
        thread = Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            result = voice_art.catalog(voicevox.Engine())
            assert [(c.name, c.style, c.key, c.icon, c.portrait) for c in result] == [
                ("Test", "Mode", 0, None, None)
            ]
            assert len(seen) == 2 and seen[1].startswith("/speaker_info?")
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize("failure", [None, "hash", "mime", "redirect"])
def test_official_resource_url_only(monkeypatch, failure):
    import hashlib
    import json

    raw = base64.b64decode(dummy_png((10, 100, 200)))
    digest = hashlib.sha256(raw).hexdigest()
    path = "/_resources/" + digest
    fake_path = "/_resources/" + "f" * 64
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            origin = f"http://127.0.0.1:{self.server.server_port}"
            mime = "application/json"
            status = 200
            if self.path == "/speakers":
                payload = json.dumps(
                    [
                        {
                            "name": "Test",
                            "speaker_uuid": "51a95de5-0334-4c4a-97b8-b7515abb723c",
                            "styles": [{"name": "one", "id": 1}, {"name": "two", "id": 2}],
                        }
                    ]
                ).encode()
            elif self.path.startswith("/speaker_info?"):
                assert "resource_format=url" in self.path
                payload = json.dumps(
                    {
                        "portrait": origin + path,
                        "style_infos": [
                            {"id": 1, "icon": origin + path, "voice_samples": [origin + fake_path]},
                            {
                                "id": 2,
                                "icon": "http://127.0.0.1.evil.invalid:50021" + path,
                                "portrait": origin + path + "?x=1",
                            },
                        ],
                    }
                ).encode()
            elif self.path == path:
                payload = raw if failure != "hash" else raw[:-1] + b"0"
                mime = "image/png" if failure != "mime" else "audio/wav"
                status = 302 if failure == "redirect" else 200
            else:
                pytest.fail("unexpected resource path " + self.path)
            try:
                self.send_response(status)
                self.send_header("Location", origin + fake_path)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        monkeypatch.setattr(voicevox, "PORT", server.server_port)
        thread = Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            result = voice_art.catalog(voicevox.Engine())
            assert len(result) == 2
            assert seen[0] == "/speakers" and seen[1].startswith("/speaker_info?")
            assert seen[2:] == [path, path]  # portrait and 96px icon; never voice samples
            for choice in result:
                assert (choice.icon is not None) == (failure is None)
                assert (choice.portrait is not None) == (failure is None)
            for value in (
                "https://example.invalid" + path,
                f"http://127.0.0.1:{server.server_port}/_resources/../{digest}",
                f"http://127.0.0.1:{server.server_port}{path}?x=1",
                f"http://127.0.0.1:{server.server_port}@example.invalid{path}",
                "file:///etc/passwd",
            ):
                assert voice_art.resource_path(value) is None
        finally:
            server.shutdown()
            thread.join()


def test_parallel_catalog_preserves_choice_order(monkeypatch):
    import json
    from threading import Barrier
    from uuid import UUID

    items = [
        {
            "name": f"speaker {i}",
            "speaker_uuid": str(UUID(int=i + 1)),
            "styles": [{"name": "normal", "id": i}],
        }
        for i in range(4)
    ]
    engine = voicevox.Engine()
    monkeypatch.setattr(engine, "_request", lambda *_: json.dumps(items).encode())
    barrier = Barrier(4, timeout=3)
    progress = []

    def group(child, budget, uuid, keys):
        assert child.stopped is engine.stopped and child is not engine
        assert budget.remaining <= voice_art.ART_TOTAL
        barrier.wait()
        return voice_art.Artwork({key: (None, None) for key in keys}, {})

    monkeypatch.setattr(voice_art, "group_art", group)
    choices = voice_art.catalog(engine, progress.append)
    assert [choice.key for choice in choices] == [0, 1, 2, 3]
    assert progress == [25, 50, 75, 100]


def test_shared_art_budget_reserves_and_releases(monkeypatch):
    monkeypatch.setattr(voice_art, "ART_TOTAL", 100)
    budget = voice_art.ArtBudget(float("inf"))
    assert budget.reserve(70) == 70
    assert budget.reserve(70) == 30
    with pytest.raises(voicevox.VoiceError):
        budget.reserve(1)
    budget.release(40)
    assert budget.reserve(50) == 40


def test_initial_url_preloads_only_representative_style(monkeypatch):
    import json

    portrait = "http://127.0.0.1:50021/_resources/" + "a" * 64
    one = "http://127.0.0.1:50021/_resources/" + "b" * 64
    two = "http://127.0.0.1:50021/_resources/" + "c" * 64
    calls = []
    info = {"portrait": portrait, "style_infos": [{"id": 3, "icon": one}, {"id": 1, "icon": two}]}
    monkeypatch.setattr(voice_art.ArtReader, "request", lambda *_: json.dumps(info).encode())
    monkeypatch.setattr(voice_art.ArtReader, "load", lambda _, value, size: (calls.append(value), ""))
    result = voice_art.group_art(
        voicevox.Engine(),
        voice_art.ArtBudget(float("inf")),
        "51a95de5-0334-4c4a-97b8-b7515abb723c",
        {1, 3},
        3,
    )
    assert set(result) == {3} and portrait in calls and one in calls and two not in calls


@pytest.mark.parametrize("failed_size", [96, 256])
def test_single_image_transport_error_does_not_cache_substitute(monkeypatch, failed_size):
    import hashlib
    import json

    uuid = "51a95de5-0334-4c4a-97b8-b7515abb723c"
    resources = {}

    def resource(size, red):
        data = base64.b64decode(dummy_png((red, 45, 71)))
        path = "/_resources/" + hashlib.sha256(data).hexdigest()
        resources[path] = (size, data)
        return f"http://127.0.0.1:{voicevox.PORT}" + path

    response = {"portrait": resource(256, 31), "style_infos": [{"id": 9, "icon": resource(96, 81)}]}
    failures = []

    def fetch(self, method, path, **kwargs):
        if path == "/speakers":
            return json.dumps(
                [{"speaker_uuid": uuid, "name": "sample", "styles": [{"name": "normal", "id": 9}]}]
            ).encode()
        if path.startswith("/speaker_info?"):
            return json.dumps(response).encode()
        size, data = resources[path]
        if size == failed_size and not failures:
            failures.append(size)
            raise voicevox.VoiceError("503")
        return data

    monkeypatch.setattr(voicevox.Engine, "_request", fetch)
    client = voicevox.Engine()
    (choice,) = voice_art.catalog(client, max_groups=2)
    assert choice.icon and choice.portrait and not choice.prefetched
    assert choice.issue == voice_art.RETRY_IMAGE
    loaded = voice_art.selected_art(client, choice)
    assert loaded.icon.pixelColor(1, 1).red() == 81 and loaded.portrait.pixelColor(1, 1).red() == 31
    assert not loaded.issue
