"""Real FFmpeg rendering and inspection of decoded pixels and audio."""

import subprocess
import threading
from fractions import Fraction

import pytest
from PySide6.QtGui import QImage

from fmx.media import probe as import_asset
from fmx.model import Clip, Key, Project, split
from fmx.render import Cancelled, frame, render
from fmx.storage import load, save
from tests.media import channels, probe, rgb_frames, rms


def pixel(rgb, x=10, y=10, width=320):
    i = (y * width + x) * 3
    return tuple(rgb[i : i + 3])


def white_pixels(rgb):
    return {
        i
        for i, (r, g, b) in enumerate(zip(rgb[::3], rgb[1::3], rgb[2::3], strict=True))
        if min(r, g, b) > 150
    }


def preview_rgb(project, index):
    image = frame(project, index).convertToFormat(QImage.Format.Format_RGB888)
    assert (image.width(), image.height()) == (project.width, project.height)
    assert image.bytesPerLine() == project.width * 3
    return bytes(image.constBits())


def test_30s_multitrack_export(app, tmp_path, still, footage, noise):
    sources = [footage, still, *noise]
    originals = [p.read_bytes() for p in sources]
    p = Project(width=320, height=180, assets=list(map(import_asset, sources)))
    assert [a.kind for a in p.assets] == ["video", "image", "audio", "audio"]
    assert (p.assets[0].width, p.assets[0].height, p.assets[0].duration) == (320, 180, 30)
    p.tracks[2].clips.append(Clip(asset=0, length=900))
    p.tracks[1].clips.append(Clip(asset=1, start=60, length=90))
    p.tracks[0].clips.append(Clip(text="日本", start=90, length=30, size=48))
    p.tracks[3].clips.append(Clip(asset=2, start=60, length=60, fade_out=15, volume=0.5))
    p.tracks[4].clips.append(Clip(asset=3, start=90, length=60, fade_in=15))
    p.tracks[4].clips.append(Clip(asset=3, start=180, length=60, muted=True))
    proj = tmp_path / "30秒.fmx"
    save(p, proj)
    assert load(proj) == p
    path = tmp_path / "映像 音声.mp4"
    progress = []
    render(load(proj), path, progress=progress.append)
    assert progress == sorted(progress)
    assert progress[-1] == 100
    assert any(0 < value < 100 for value in progress)
    assert [s.read_bytes() for s in sources] == originals

    video, audio = probe(path)
    assert (video["width"], video["height"]) == (320, 180)
    assert Fraction(video["avg_frame_rate"]) == 30
    assert int(video["nb_frames"]) == 900
    assert float(video["duration"]) == 30
    assert abs(float(audio["duration"]) - 30) <= 1 / 30
    assert int(audio["channels"]) == 2

    frames = rgb_frames(path, 320, 180, [59, 60, 89, 90, 119, 120, 149, 150, 449, 450, 899])
    for n in (59, 150, 449):
        assert pixel(frames[n])[2] > 220
    for n in (60, 89, 90, 119, 120, 149):
        assert pixel(frames[n])[0] > 220
    for n in (450, 899):
        assert pixel(frames[n])[1] > 220

    assert not white_pixels(frames[89]) and not white_pixels(frames[120])
    expected = white_pixels(preview_rgb(p, 90))
    assert len(expected) > 200
    for n in (90, 119):
        shown = white_pixels(frames[n])
        assert len(shown & expected) / len(shown | expected) > 0.85
    # The two glyphs should be different, not two replacement boxes.
    other = load(proj)
    other.tracks[0].clips[0].text = "日日"
    assert len(expected ^ white_pixels(preview_rgb(other, 90))) > 100

    left, right = channels(path)
    for signal, expected_start in ((left, 2), (right, 3)):
        first = next(i for i, sample in enumerate(signal) if abs(sample) > 300)
        assert abs(first / 48_000 - expected_start) <= 1 / 30
    assert rms(left, 2.5) > 500 and rms(right, 2.5) < 40
    assert rms(right, 4.2) > 500 and rms(left, 4.2) < 40
    assert 0.30 < rms(left, 3.48) / rms(right, 3.48) < 0.75
    assert rms(left, 3.88) < rms(left, 2.5) * 0.5
    assert rms(right, 3.03) < rms(right, 4.2) * 0.5
    assert rms(right, 6.5) < 40


def test_animation_pixels_and_exposure(app, tmp_path, still):
    p = Project(width=320, height=180, fps=24, background="#000000", assets=[import_asset(still)])
    clip = Clip(
        asset=0,
        length=25,
        keys=[
            Key(0, -80, 0, 0.25, 0.5),
            Key(24, 80, 0, 0.75, 1),
        ],
    )
    p.tracks[1].clips.append(clip)
    out = tmp_path / "animation.mp4"
    render(p, out, bitrate=1200)
    assert Fraction(probe(out)[0]["avg_frame_rate"]) == 24
    encoded = rgb_frames(out, 320, 180, [0, 12, 24])
    for n, x, y, red in [(0, 80, 70, 128), (12, 160, 50, 191), (24, 240, 30, 255)]:
        for buf in (preview_rgb(p, n), encoded[n]):
            assert abs(pixel(buf, x, y)[0] - red) < 15
            assert pixel(buf, x, y - 15)[0] < 15
            assert pixel(buf, 5, 90)[0] < 15
    clip.saturation = 0
    clip.brightness = 0.25
    clip.contrast = 1.1
    r, g, b = pixel(preview_rgb(p, 24), 240, 90)
    assert max(r, g, b) - min(r, g, b) < 8
    assert r > 100


def test_crossfade_cut_and_mute(app, tmp_path, still, footage):
    p = Project(width=320, height=180, assets=[import_asset(footage), import_asset(still)])
    p.tracks[2].clips.extend(
        [
            Clip(asset=0, length=30),
            Clip(asset=1, start=10, length=40, transition=20, fade_out=10),
        ]
    )
    path = tmp_path / "fade.mp4"
    render(p, path)
    images = rgb_frames(path, 320, 180, [9, 20, 30, 45])
    assert pixel(images[9])[2] > 220
    r, g, b = pixel(images[20])
    assert 100 < r < 155 and 100 < b < 155 and g < 20
    assert pixel(images[30])[0] > 220
    assert 100 < pixel(images[45])[0] < 175
    p.tracks[2].clips[1].transition = 0
    assert pixel(preview_rgb(p, 10))[0] > 220
    p.tracks[2].muted = True
    assert pixel(preview_rgb(p, 10)) == (16, 18, 24)


def test_cancel_during_render_and_preserve_output(app, tmp_path, footage):
    p = Project(width=320, height=180, assets=[import_asset(footage)])
    p.tracks[2].clips.append(Clip(asset=0, length=900))
    path = tmp_path / "protected.mp4"
    original = footage.read_bytes()
    path.write_bytes(b"existing data")
    before = set(tmp_path.iterdir())
    cancel = threading.Event()

    def on_progress(percent):
        if percent >= 5:
            cancel.set()

    with pytest.raises(Cancelled):
        render(p, path, cancel=cancel, progress=on_progress, overwrite=True)
    assert cancel.is_set()
    assert path.read_bytes() == b"existing data"
    assert footage.read_bytes() == original
    assert set(tmp_path.iterdir()) == before


def test_source_replaced_after_import(app, tmp_path, still):
    p = Project(width=320, height=180, assets=[import_asset(still)])
    p.tracks[1].clips.append(Clip(asset=0, length=30))
    out = tmp_path / "missing.mp4"
    still.write_bytes(b"broken")
    with pytest.raises((ValueError, RuntimeError, OSError), match=".+"):
        render(p, out)
    assert not out.exists() and still.read_bytes() == b"broken"
    still.unlink()
    with pytest.raises((ValueError, RuntimeError, OSError), match=".+"):
        render(p, out)
    assert not out.exists()


def test_split_during_fades_keeps_same_pixels(app, still):
    p = Project(width=320, height=180, background="#000000", assets=[import_asset(still)])
    clip = Clip(asset=0, length=60, fade_in=30, fade_out=30)
    track = p.tracks[1]
    track.clips = [clip]
    indices = [14, 15, 44, 45]
    reference = [pixel(preview_rgb(p, n))[0] for n in indices]
    left, rest = split(clip, 15, p.fps)
    middle, right = split(rest, 30, p.fps)
    track.clips = [left, middle, right]
    split_values = [pixel(preview_rgb(p, n))[0] for n in indices]
    assert split_values == pytest.approx(reference, abs=2)


@pytest.mark.parametrize("size", [(180, 320), (180, 180)])
def test_aspect_ratio_rotation_fit_and_crop(app, still, tmp_path, size):
    w, h = size
    p = Project(width=w, height=h, background="#001133", assets=[import_asset(still)])
    clip = Clip(asset=0, length=12)
    p.tracks[1].clips = [clip]
    assert pixel(preview_rgb(p, 0), width=w) == (0, 17, 51)
    clip.rotation = 90
    rotated = preview_rgb(p, 0)
    assert pixel(rotated, 10, h // 2, w) == (0, 17, 51)
    assert pixel(rotated, w // 2, h // 2, w) == (255, 0, 0)
    clip.rotation = 0
    clip.cover = True
    assert pixel(preview_rgb(p, 0), width=w) == (255, 0, 0)
    path = tmp_path / "縦横.mp4"
    render(p, path)
    video, _ = probe(path)
    assert (video["width"], video["height"]) == size
    rgb = rgb_frames(path, w, h, [0])[0]
    assert pixel(rgb, width=w)[0] > 220


def test_output_write_failure(app, tmp_path, still, monkeypatch):
    from fmx import storage

    p = Project(width=320, height=180, assets=[import_asset(still)])
    p.tracks[1].clips = [Clip(asset=0, length=4)]
    existing = tmp_path / "locked.mp4"
    existing.write_bytes(b"preserve")
    before = {path: path.read_bytes() for path in tmp_path.iterdir()}

    def denied(*args, **kwargs):
        raise PermissionError("write permission denied")

    with monkeypatch.context() as patch:
        patch.setattr(storage.os, "replace", denied)
        with pytest.raises(PermissionError):
            render(p, existing, overwrite=True)
    assert {path: path.read_bytes() for path in tmp_path.iterdir()} == before


def test_trimmed_double_speed_video_keeps_embedded_audio_in_sync(app, tmp_path, footage, noise):
    # Source changes from blue to green at 15 s. Place an effect at the same
    # instant, then cut into the source at 13 s and play twice as fast.
    source = tmp_path / "映像と同録音声.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-i",
            str(footage),
            "-i",
            str(noise[0]),
            "-c:v",
            "copy",
            "-af",
            "adelay=15000:all=1,apad=whole_dur=30",
            "-c:a",
            "aac",
            str(source),
        ],
        check=True,
        timeout=30,
    )
    asset = import_asset(source)
    assert asset.audio
    p = Project(width=320, height=180, assets=[asset])
    p.tracks[2].clips = [Clip(asset=0, start=30, length=90, offset=13, speed=2)]
    output = tmp_path / "倍速.mp4"
    render(p, output)
    frames = rgb_frames(output, 320, 180, [59, 60])
    assert pixel(frames[59])[2] > 220
    assert pixel(frames[60])[1] > 220
    left, _ = channels(output)
    onset = next(i for i, sample in enumerate(left) if abs(sample) > 300)
    assert abs(onset / 48_000 - 2.0) <= 1 / 30
    assert rms(left, 2.25) > 300 and rms(left, 3.25) < 40


@pytest.mark.parametrize(("fps", "speed"), [(24, 1), (30, 1), (30, 0.5), (30, 1.25)])
def test_seek_matches_export_at_frame_boundaries(app, tmp_path, fps, speed):
    # Identify each source frame by its luminance. Include times where a
    # multiple of 1/30 second cannot be represented in whole microseconds.
    source = tmp_path / "階調.mp4"
    pattern = f"color=black:s=128x72:r={fps}:d=3,geq=lum='24+24*mod(N,8)':cb=128:cr=128"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            pattern,
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "0",
            str(source),
        ],
        check=True,
        timeout=30,
    )
    p = Project(width=128, height=72, assets=[import_asset(source)])
    p.tracks[2].clips = [Clip(asset=0, length=int(90 / speed), speed=speed)]
    path = tmp_path / "階調チェック.mp4"
    render(p, path)
    indices = [1, 2, 5, 47, p.duration - 1]
    encoded = rgb_frames(path, 128, 72, indices)
    for n in indices:
        source_number = int(n * speed * fps / p.fps)
        expected = (8 + 24 * (source_number % 8)) * 255 / 219
        assert encoded[n][0] == pytest.approx(expected, abs=5), n
        assert preview_rgb(p, n)[0] == pytest.approx(expected, abs=5), n


def test_split_lower_layer_preserves_stack_and_transition(app, still, footage):
    p = Project(width=320, height=180, assets=[import_asset(still), import_asset(footage)])
    track = p.tracks[2]
    track.clips = [Clip(asset=0, length=120), Clip(asset=1, start=60, length=120, transition=60)]
    before = preview_rgb(p, 90)
    track.clips[:1] = split(track.clips[0], 90, p.fps)
    assert before == preview_rgb(p, 90)


def test_stream_start_delay(app, tmp_path, footage, noise):
    source = tmp_path / "delay.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(footage),
            "-itsoffset",
            "0.5",
            "-i",
            str(noise[0]),
            "-t",
            "2",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            str(source),
        ],
        check=True,
        timeout=20,
    )
    project = Project(width=160, height=90, assets=[import_asset(source)])
    project.tracks[2].clips.append(Clip(asset=0, length=60))
    output = tmp_path / "sync.mp4"
    render(project, output)
    left, _ = channels(output)
    onset = next(i for i, sample in enumerate(left) if abs(sample) > 300)
    assert abs(onset / 48000 - 0.5) <= 1 / 30


def test_paused_seeks_probe_each_source_once(app, still, monkeypatch):
    import os

    from fmx import media

    p = Project(width=320, height=180, assets=[import_asset(still)])
    p.tracks[1].clips.append(Clip(asset=0, length=30))
    calls = []
    real = media.probe
    monkeypatch.setattr(media, "probe", lambda path: calls.append(path) or real(path))
    for n in (0, 5, 29):
        frame(p, n, width=160)
    assert len(calls) == 1
    later = still.stat().st_mtime_ns + 5_000_000_000
    os.utime(still, ns=(later, later))  # A changed file is probed again.
    frame(p, 3, width=160)
    assert len(calls) == 2
    render(p, still.with_name("out.mp4"), width=160)  # Export always probes again.
    assert len(calls) == 3


def test_missing_and_detached_sources_are_named(app, tmp_path, still, monkeypatch):
    # Issues #27 and #28: say which source cannot be opened, not an OS error text.
    from fmx import storage

    other = tmp_path / "別の素材.png"
    other.write_bytes(still.read_bytes())
    p = Project(width=320, height=180, assets=[import_asset(still), import_asset(other)])
    p.tracks[1].clips.append(Clip(asset=0, length=30))
    p.tracks[2].clips.append(Clip(asset=1, length=30))
    frame(p, 5, width=160)  # Fill the probe cache first.
    moved = still.rename(still.with_name("移動した.png"))
    with pytest.raises(ValueError, match="素材が見つかりません") as error:
        frame(p, 5, width=160)
    assert still.name in str(error.value) and "Errno" not in str(error.value)
    with pytest.raises(ValueError, match="素材が見つかりません"):
        render(p, tmp_path / "out.mp4")
    moved.rename(still)

    real = storage.check_drive
    gone = {str(still)}

    def detached(path):
        if str(path) in gone:
            raise ValueError("ドライブ D: が見つかりません（外れているか、名前が変わっています）")
        return real(path)

    monkeypatch.setattr(storage, "check_drive", detached)
    with pytest.raises(ValueError, match="ドライブ") as error:
        frame(p, 5, width=160)
    assert still.name in str(error.value)
    gone.add(str(other))
    with pytest.raises(ValueError, match="開けない素材が 2 件") as error:
        render(p, tmp_path / "out.mp4")
    assert still.name in str(error.value) and other.name in str(error.value)
