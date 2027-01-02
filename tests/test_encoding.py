"""No GPU required. Exercise the real transactional output and FFmpeg CPU path."""

import subprocess
from threading import Event
from unittest.mock import Mock

import pytest

from fmx import encoding, render
from fmx.model import Clip, Project
from tests.media import probe
from tests.test_ui import choose, click, dialogs, window  # noqa: F401


def sample():
    p = Project(width=320, height=180, fps=24)
    p.tracks[0].clips = [Clip(text="試験", length=12)]
    return p


def test_probe_checks_settings_and_closes_on_timeout():
    process = Mock()
    check = encoding.check_nvenc
    options = (320, 180, 24, 21, 2500, None)
    assert "未対応" in check(process, b" libx264 ", *options)
    process.assert_not_called()
    child = process.return_value
    child.proc.wait.return_value = 0
    assert check(process, b" h264_nvenc ", *options) == ""
    args = process.call_args.args[0]
    assert args[args.index("-frames:v") + 1] == "3"
    assert "color=black:s=320x180:r=24" in args and "2500k" in args
    assert "-cq" not in args and "-crf" not in args and args[-2:] == ["null", "-"]
    child.proc.wait.side_effect = subprocess.TimeoutExpired("ffmpeg", 10)
    assert "時間切れ" in check(process, b" h264_nvenc ", *options)
    assert child.close.call_count == 2
    assert "-cq" in encoding.video_args("h264_nvenc", 17, 0)


def test_auto_gpu_failure_retries_once_inside_original_overwrite_guard(app, tmp_path, monkeypatch):
    target = tmp_path / "original.mp4"
    target.write_bytes(b"original")
    monkeypatch.setattr(encoding, "check_nvenc", lambda *_: "")
    original = render._encode
    calls = []

    def fail_gpu(p, path, *args):
        codec = args[-1].codec
        calls.append(codec)
        assert not path.exists() and target.read_bytes() == b"original"
        if codec == "h264_nvenc":
            path.write_bytes(b"incomplete")
            raise encoding.EncoderFailure("[h264_nvenc @ test] out of memory")
        return original(p, path, *args)

    monkeypatch.setattr(render, "_encode", fail_gpu)
    stats = encoding.ExportStats()
    render.render(sample(), target, mode="auto", stats=stats, overwrite=target.stat())
    assert calls == ["h264_nvenc", "libx264"]
    assert stats.fallback == "GPU メモリ不足" and stats.codec == "libx264"
    assert stats.size == target.stat().st_size and stats.seconds >= stats.draw > 0
    video, audio = probe(target)
    assert int(video["nb_frames"]) == 12 and abs(float(audio["duration"]) - 0.5) < 0.05
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize("case", ["cancel", "changed", "disk", "strict"])
def test_failed_attempt_does_not_replace_file(app, tmp_path, monkeypatch, case):
    target = tmp_path / "既存.mp4"
    target.write_bytes(b"old")
    stop = Event()
    calls = []
    monkeypatch.setattr(encoding, "check_nvenc", lambda *_: "")
    original = render._encode

    def attempt(p, path, *args):
        codec = args[-1].codec
        calls.append(codec)
        if codec == "libx264":
            return original(p, path, *args)
        path.write_bytes(b"partial")
        if case == "cancel":
            stop.set()
        if case == "disk":
            raise encoding.EncoderFailure("No space left on device")
        if case == "changed":
            target.write_bytes(b"newer file")
        raise encoding.EncoderFailure("[h264_nvenc @ test] driver error")

    monkeypatch.setattr(render, "_encode", attempt)
    error = {
        "cancel": render.Cancelled,
        "disk": encoding.EncoderFailure,
        "strict": ValueError,
        "changed": ValueError,
    }
    with pytest.raises(error[case]):
        render.render(
            sample(),
            target,
            mode="gpu" if case == "strict" else "auto",
            overwrite=target.stat(),
            cancel=stop,
        )
    assert calls == (["h264_nvenc", "libx264"] if case == "changed" else ["h264_nvenc"])
    assert target.read_bytes() == (b"newer file" if case == "changed" else b"old")
    assert list(tmp_path.iterdir()) == [target]


def test_export_ui_modes(window, dialogs, tmp_path, monkeypatch):  # noqa: F811
    window.replace(sample())
    gpu = Mock(return_value="NVIDIA ドライバーが未対応")
    monkeypatch.setattr(encoding, "check_nvenc", gpu)
    for index in (1, 0, 2):
        target = tmp_path / f"mode-{index}.mp4"
        choose(monkeypatch, "getSaveFileName", target)
        window.encoder.setCurrentIndex(index)
        click(window, "exportVideo")
        if index == 1:
            assert not target.exists() and "CPU 互換" in dialogs[-1]
        else:
            assert target.exists() and "CPU (x264)" in window.status.text()
            assert "合成" in window.status.toolTip()
            assert ("ドライバー" in window.status.text()) == (index == 0)
    assert gpu.call_count == 2


def test_gpu_publication_uses_verified_attempt_and_keeps_audio(app, tmp_path, monkeypatch):
    """Use x264 as the stand-in codec to exercise real muxing without an NVIDIA device."""
    monkeypatch.setattr(encoding, "check_nvenc", lambda *_: "")
    original = encoding.video_args
    chosen = []

    def simulate(codec, crf, bitrate, preview):
        chosen.append(codec)
        return original("libx264", crf, bitrate, preview)

    monkeypatch.setattr(encoding, "video_args", simulate)
    target = tmp_path / "GPU.mp4"
    target.write_bytes(b"old")
    stats = encoding.ExportStats()
    render.render(sample(), target, mode="gpu", stats=stats, overwrite=target.stat())
    assert chosen == ["h264_nvenc"] and not stats.fallback
    video, audio = probe(target)
    assert (video["width"], video["height"], video["avg_frame_rate"]) == (320, 180, "24/1")
    assert int(video["nb_frames"]) == 12 and abs(float(audio["duration"]) - 0.5) < 0.05
    assert list(tmp_path.iterdir()) == [target]
