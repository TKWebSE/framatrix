"""Local-only renderer boundary. CI does not download Node, browsers or media."""

import os
import sys
from threading import Event

import pytest
from PySide6.QtWidgets import QPushButton

from fmx import hyperframes as hf
from fmx import render
from fmx.model import Asset, Project
from fmx.ui import MainWindow
from tests.test_ui import choose, click, settle


def test_only_the_verified_html_is_staged(tmp_path):
    sample = hf.template(hf.SAMPLE)
    path = tmp_path / "index.html"
    path.write_bytes(sample.replace(b"\n", b"\r\n"))
    assert hf.template(path) == sample
    for invalid in (b'<script src="https://example.invalid"></script>', b"../private", b"a" * 17000):
        path.write_bytes(sample + invalid)
        with pytest.raises(ValueError):
            hf.template(path)
    with pytest.raises(ValueError):
        hf.template(tmp_path / ".." / "index.html")
    if os.name != "nt":
        path.unlink()
        path.symlink_to(hf.SAMPLE)
        with pytest.raises(ValueError):
            hf.template(path)


def fake_tools(monkeypatch):
    monkeypatch.setattr(hf, "tools", lambda: (hf.SAMPLE, hf.SAMPLE, hf.SAMPLE))
    monkeypatch.setattr(hf, "offline", lambda: True)


def test_generated_clip_can_be_placed_and_undone(app, tmp_path, monkeypatch):
    monkeypatch.setenv("FMX_HYPERFRAMES", "1")
    monkeypatch.setenv("NODE_OPTIONS", "unused")
    target = tmp_path / "素材 & data.mp4"
    fake_tools(monkeypatch)

    def simulate(command, folder, env, stop, report, output):
        assert command[2:5] == ["render", "scene", "--output"]
        assert "--refuse-outside-files" in command and str(target) not in command
        assert env["HYPERFRAMES_NO_TELEMETRY"] == env["HYPERFRAMES_CHROME_SANDBOX"] == "1"
        assert "NODE_OPTIONS" not in env
        assert [p.name for p in (folder / "scene").iterdir()] == ["index.html"]
        report(50)
        output.write_bytes(b"test")

    monkeypatch.setattr(hf, "run", simulate)
    monkeypatch.setattr(hf, "verify", lambda path: Asset(str(path), "video", 30, 1920, 1080))
    choose(monkeypatch, "getOpenFileName", hf.SAMPLE)
    choose(monkeypatch, "getSaveFileName", target)
    w = MainWindow()
    w.show()
    try:
        settle(w)
        click(w, "hyperframes")
        assert w.project.assets[0].path == str(target)
        click(w, "addClip")
        assert w.project.duration == 900
        click(w, "undo")
        click(w, "undo")
        assert not w.project.assets and target.read_bytes() == b"test"
    finally:
        w.discard = lambda: True
        w.close()
        app.processEvents()


def test_not_enabled_by_default(app, monkeypatch):
    monkeypatch.delenv("FMX_HYPERFRAMES", raising=False)
    w = MainWindow()
    assert w.findChild(QPushButton, "hyperframes") is None
    w.close()
    app.processEvents()


@pytest.mark.parametrize("failure", ["online", "exists", "cancel", "invalid", "race"])
def test_fail_closed(tmp_path, monkeypatch, failure):
    fake_tools(monkeypatch)
    target = tmp_path / "out.mp4"
    if failure == "online":
        monkeypatch.setattr(hf, "offline", lambda: False)
    if failure == "exists":
        target.write_bytes(b"owned")

    def simulate(command, folder, env, stop, report, output):
        assert failure not in {"online", "exists"}
        output.write_bytes(b"invalid")
        if failure == "cancel":
            stop.set()
        if failure == "race":
            target.write_bytes(b"owned")

    monkeypatch.setattr(hf, "run", simulate)
    if failure == "race":
        monkeypatch.setattr(hf, "verify", lambda path: Asset(str(path), "video", 30, 1920, 1080))
    with pytest.raises((render.Cancelled, FileExistsError, ValueError)):
        hf.generate(Project(), hf.SAMPLE, target, Event(), lambda _: None)
    if failure in ("race", "exists"):
        assert target.read_bytes() == b"owned"
    else:
        assert not target.exists()


@pytest.mark.parametrize("cancel", [True, False])
def test_stop_or_timeout_terminates_worker(tmp_path, monkeypatch, cancel):
    fake_tools(monkeypatch)
    stop = Event()
    if cancel:
        stop.set()
    else:
        monkeypatch.setattr(hf, "TIMEOUT", 0.01)
    with pytest.raises(render.Cancelled if cancel else ValueError):
        hf.run(
            [sys.executable, "-I", "-c", "import time; time.sleep(10)"],
            tmp_path,
            None,
            stop,
            lambda _: None,
            tmp_path / "out.mp4",
        )
