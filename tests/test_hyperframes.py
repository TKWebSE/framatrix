"""Local-only renderer boundary. CI does not download Node, browsers or media."""

import os
import sys
import time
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
    monkeypatch.setenv("FMX_HYPERFRAMES", "1")
    monkeypatch.setenv("FMX_HF_ISOLATED", "network-disabled-vm")
    monkeypatch.setattr(hf, "tools", lambda: (hf.SAMPLE, hf.SAMPLE, hf.SAMPLE))
    monkeypatch.setattr(hf, "offline", lambda: True)


def test_generated_clip_can_be_placed_and_undone(app, tmp_path, monkeypatch):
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


def test_one_flag_does_not_enable_rendering(app, monkeypatch, tmp_path):
    monkeypatch.setenv("FMX_HYPERFRAMES", "1")
    monkeypatch.delenv("FMX_HF_ISOLATED", raising=False)
    monkeypatch.setattr(hf, "offline", lambda: True)
    w = MainWindow()
    try:
        assert w.findChild(QPushButton, "hyperframes") is None
        with pytest.raises(ValueError, match="隔離"):
            hf.generate(Project(), hf.SAMPLE, tmp_path / "out.mp4", Event(), lambda _: None)
    finally:
        w.close()
        app.processEvents()


def test_unplugged_adapter_is_not_isolation(monkeypatch):
    from PySide6.QtNetwork import QNetworkInterface

    class Link:
        def __init__(self, flags):
            self.flags = lambda: flags

    links = []
    monkeypatch.setattr(QNetworkInterface, "allInterfaces", lambda: links)
    assert not hf.offline()
    links.append(Link(QNetworkInterface.InterfaceFlag.IsLoopBack))
    assert hf.offline()
    links.append(Link(QNetworkInterface.InterfaceFlag.CanBroadcast))
    assert not hf.offline()


def test_real_vfr_with_same_duration_rate_and_count_is_rejected(tmp_path):
    # Shift just frame 450 half a frame, retaining the 30 s / 900 frame metadata.
    cfr = tmp_path / "cfr.mp4"
    vfr = tmp_path / "vfr.mp4"
    hf.media.run(
        "ffmpeg",
        [
            "-f",
            "lavfi",
            "-i",
            "color=s=16x16:r=30:d=30",
            "-c:v",
            "libx264",
            "-threads",
            "1",
            "-bf",
            "0",
            "-preset",
            "ultrafast",
            "-video_track_timescale",
            "30000",
            str(cfr),
        ],
    )
    hf.media.run(
        "ffmpeg",
        [
            *hf.media.input_args(cfr),
            "-c:v",
            "copy",
            "-bsf:v",
            r"setts=pts=PTS+eq(N\,450)*500:dts=DTS+eq(N\,450)*500",
            "-video_track_timescale",
            "30000",
            str(vfr),
        ],
    )
    for path in (cfr, vfr):
        stream = hf.media.inspect(path)["streams"][0]
        assert stream["avg_frame_rate"] == "30/1" and stream["nb_frames"] == "900"
        assert float(stream["duration"]) == 30
    hf.verify_pts(cfr)
    with pytest.raises(ValueError, match="1/30"):
        hf.verify_pts(vfr)


@pytest.mark.parametrize("cancel", [False, True])
def test_child_cannot_outlive_exited_or_cancelled_parent(tmp_path, monkeypatch, cancel):
    fake_tools(monkeypatch)
    # The child announces readiness, then waits for a trigger sent ONLY after run returns.
    # Close its standard streams so cleanup cannot pass just by waiting on an inherited pipe.
    child = """
from pathlib import Path
import time
Path("ready").touch()
for _ in range(500):
    if Path("trigger").exists():
        Path("leaked").touch()
        break
    time.sleep(0.01)
"""
    parent = """
import subprocess, sys, time
from pathlib import Path
subprocess.Popen([sys.executable, "-I", "-c", sys.argv[1]], stdin=subprocess.DEVNULL,
                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(500):
    if Path("ready").exists():
        break
    time.sleep(0.01)
if sys.argv[2] == "cancel":
    print('@hf-progress {"pct":5}',flush=True)
    time.sleep(10)
"""
    stop = Event()
    command = [sys.executable, "-I", "-c", parent, child, "cancel" if cancel else "exit"]
    monkeypatch.setattr(hf, "TIMEOUT", 8)

    def execute():
        hf.run(command, tmp_path, None, stop, lambda _: stop.set(), tmp_path / "out.mp4")

    if cancel:
        with pytest.raises(render.Cancelled):
            execute()
    else:
        execute()
    assert (tmp_path / "ready").exists()
    (tmp_path / "trigger").touch()
    time.sleep(0.3)
    assert not (tmp_path / "leaked").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object")
def test_failed_job_assignment_never_launches_cli(monkeypatch, tmp_path):
    from contextlib import contextmanager

    from fmx import hf_process

    @contextmanager
    def denied_job():
        def attach(proc):
            raise OSError("job refused")

        yield attach

    fake_tools(monkeypatch)
    monkeypatch.setattr(hf_process, "windows_job", denied_job)
    command = [sys.executable, "-I", "-c", "from pathlib import Path; Path('launched').touch()"]
    with pytest.raises(OSError, match="job refused"):
        hf.run(command, tmp_path, None, Event(), lambda _: None, tmp_path / "out.mp4")
    assert not (tmp_path / "launched").exists()
