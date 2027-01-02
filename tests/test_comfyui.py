"""Local two-stage footage: fixed endpoint and graphs, clean failure, editable result."""

import json
import socket
import subprocess
from threading import Thread

import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QLabel, QPlainTextEdit

from fmx import comfyui, credits, scene_prompt, storage
from fmx.model import Project
from tests import comfy
from tests.test_ui import button, choose, click, dialogs, wait_until, window  # noqa: F401


@pytest.fixture
def engine(monkeypatch):
    monkeypatch.setattr(comfyui, "POLL", 0.01)
    with comfy.server() as server:
        monkeypatch.setattr(comfyui, "PORT", server.server_address[1])
        yield server


def make(seed=5):
    engine = comfyui.Engine()
    status = engine.inspect()
    still = engine.still(status, "a red teapot", 512, 320, seed)
    return engine, status, still


def test_two_stages_use_fixed_graphs_and_release_the_models(engine):
    client, status, still = make()
    assert status == comfyui.Status(
        "0.50.0",
        True,
        10 * 1024**3,
        9 * 1024**3,
        False,
        "sd_xl_turbo_1.0_fp16.safetensors",
        "video\\svd.safetensors",
    )
    footage = client.footage(status, still, 7, 5, 200)
    assert len(footage.frames) == 14 and footage.fps == 5
    first, second = (job["prompt"] for job in engine.jobs)
    assert {n["class_type"] for g in (first, second) for n in g.values()} == set(comfyui.NODES)
    assert first["text"]["inputs"]["text"] == "a red teapot"
    assert first["sample"]["inputs"]["noise_seed"] == 5
    start = second["start"]["inputs"]
    assert (start["width"], start["height"], start["video_frames"]) == (512, 320, 14)
    assert (start["fps"], start["motion_bucket_id"], second["sample"]["inputs"]["seed"]) == (5, 200, 7)
    (name, uploaded), *others = engine.uploads.items()
    assert not others and second["image"]["inputs"]["image"] == name + " [temp]"
    assert uploaded == still.png
    # No text chunk of the engine survives, and our jobs leave its history.
    assert not any(b"engine-detail" in data for data in (still.png, *footage.frames))
    ids = [job["prompt_id"] for job in engine.jobs]
    free = ("/api/free", {"unload_models": True, "free_memory": True})
    assert engine.cleanup == [
        ("/api/history", {"delete": [ids[0]]}),
        free,
        ("/api/history", {"delete": [ids[1]]}),
        free,
    ]
    assert "a red teapot" in footage.history and "seed 7" in footage.history


@pytest.mark.parametrize(
    "change,message",
    [
        (lambda s: s.models.pop(), "svd.safetensors が見つかりません"),
        (lambda s: s.models.pop(0), "sd_xl_turbo_1.0_fp16.safetensors が見つかりません"),
        (lambda s: s.modules.update(KSampler="custom_nodes.other"), "カスタムノードを無効"),
        (lambda s: s.modules.update(VAEDecode="comfy_api_nodes.paid"), "カスタムノードを無効"),
        (lambda s: s.modules.update(LoadImage=""), "標準ノード"),
        (lambda s: s.queue.update(queue_running=[[1]]), "別の処理を実行中"),
        (lambda s: s.stats.update(devices=[]), "応答が不正"),
        (lambda s: s.stats["system"].update(comfyui_version="<b>"), "応答が不正"),
    ],
)
def test_checks_before_anything_is_queued(engine, change, message):
    change(engine)
    with pytest.raises(comfyui.ComfyError, match=message):
        comfyui.Engine().inspect()
    assert not engine.jobs and not engine.cleanup


@pytest.mark.parametrize(
    "args,exposed",
    [
        ([], False),
        (["--listen", "127.0.0.1", "--offline"], False),
        (["--listen=127.0.0.1,::1"], False),
        (["--listen"], True),
        (["--listen", "--offline"], True),
        (["--listen", "0.0.0.0"], True),
        (["--listen=127.0.0.1,192.168.1.2"], True),
    ],
)
def test_network_exposure(args, exposed):
    assert comfyui._listens(["main.py", *args]) is exposed


def test_warnings(engine):
    engine.stats["system"]["argv"].append("--listen=0.0.0.0")
    engine.stats["devices"][0]["vram_total"] = 6 * 1024**3
    notes = comfyui.Engine().inspect().notes()
    assert "--listen" in notes and "8 GiB 未満" in notes
    engine.stats["devices"][0]["type"] = "cpu"
    assert "GPU が使われていません" in comfyui.Engine().inspect().notes()


@pytest.mark.parametrize(
    "prompt",
    ["", "  ", "x" * 501, "赤いポット", "a ポット", "a\0b", "x embedding:evil", "x EMBEDDING:evil"],
)
def test_prompts_that_are_never_sent(engine, prompt):
    client = comfyui.Engine()
    status = client.inspect()
    with pytest.raises(comfyui.ComfyError, match="英語"):
        client.still(status, prompt, 512, 320, 1)
    assert not engine.jobs


@pytest.mark.parametrize(
    "size,seed", [((4096, 4096), 1), ((320, 512), -1), ((512, 320), True), ((512, 320), 2**31)]
)
def test_size_and_seed_are_limited(engine, size, seed):
    client = comfyui.Engine()
    with pytest.raises(comfyui.ComfyError, match="範囲外"):
        client.still(client.inspect(), "a", *size, seed)
    assert not engine.jobs


def failure(kind):
    return ["execution_error", {"exception_type": kind, "exception_message": comfy.SECRET}]


@pytest.mark.parametrize(
    "event,message",
    [
        (failure("torch.OutOfMemoryError"), "メモリが足りません"),
        (failure("comfy.model_management.OOM_EXCEPTION"), "メモリが足りません"),
        (failure("RuntimeError"), "生成に失敗"),
        (["execution_interrupted", {}], "中断されました"),
    ],
)
def test_failures_have_fixed_messages(engine, event, message, caplog):
    engine.failure = event
    with pytest.raises(comfyui.ComfyError, match=message) as error:
        make()
    assert "engine-detail" not in str(error.value) + caplog.text
    assert [path for path, _ in engine.cleanup] == ["/api/history", "/api/free"]


def edit(**values):
    return lambda record: record["outputs"]["out"]["images"][0].update(values)


@pytest.mark.parametrize(
    "tamper",
    [
        edit(filename="../../secret.png"),
        edit(filename="x.svg"),
        edit(subfolder="C:\\"),
        edit(type="input"),
        lambda r: r["outputs"]["out"]["images"].clear(),
        lambda r: r["outputs"].clear(),
        lambda r: r["status"].update(completed=False),
        lambda r: r.update(status=None),
    ],
)
def test_unexpected_output_is_refused(engine, tamper):
    engine.tamper = tamper
    with pytest.raises(comfyui.ComfyError):
        make()
    assert ("GET", "/api/view") not in engine.calls


def test_picture_checks_the_size_before_decoding(app, monkeypatch):
    good = comfy.png(64, 64, "red")
    assert comfyui.picture(good, 64, 64)
    monkeypatch.setattr(QImage, "fromData", lambda *_: pytest.fail("decoded"))
    for data in (comfy.png(65, 64, "red"), b"GIF89a" + good, good[:20], b"<svg/>" * 20):
        with pytest.raises(comfyui.ComfyError):
            comfyui.picture(data, 64, 64)


def test_frozen_video_is_not_accepted(engine):
    client, status, still = make()
    engine.frozen = True
    with pytest.raises(comfyui.ComfyError, match="動きのない"):
        client.footage(status, still, 1, 7, 127)


def test_offline_ignores_proxies_and_redirects(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))
        monkeypatch.setattr(comfyui, "PORT", closed.getsockname()[1])
        with pytest.raises(comfyui.ComfyError, match="接続できません"):
            comfyui.Engine().inspect()


def test_cancel_and_timeout_stop_only_our_own_job(engine, monkeypatch):
    engine.release.clear()
    client = comfyui.Engine()
    status = client.inspect()
    errors = []

    def work():
        try:
            client.still(status, "a", 512, 320, 1)
        except comfyui.ComfyError as error:
            errors.append(str(error))

    thread = Thread(target=work)
    thread.start()
    assert engine.entered.wait(5)
    client.cancel()
    thread.join(10)
    assert errors == ["中止しました。"]

    monkeypatch.setattr(comfyui, "IMAGE_LIMIT", 0.05)
    with pytest.raises(comfyui.ComfyError, match="時間内"):
        comfyui.Engine().still(status, "a", 512, 320, 1)
    for job, start in zip(engine.jobs, (0, 4), strict=True):
        own = job["prompt_id"]
        assert engine.cleanup[start : start + 3] == [
            ("/api/queue", {"delete": [own]}),
            ("/api/interrupt", {"prompt_id": own}),
            ("/api/history", {"delete": [own]}),
        ]


def test_publish_keeps_both_files_and_never_overwrites(engine, tmp_path):
    client, status, still = make()
    footage = client.footage(status, still, 1, 7, 127)
    project = Project()
    target = tmp_path / "場面 1.mp4"
    for name, text in (("場面 1.mp4", "動画"), ("場面 1.png", "画像")):
        (tmp_path / name).write_text(text)
        with pytest.raises(comfyui.ComfyError, match="同名"):
            comfyui.publish(client, project, 0, 0, footage, str(target))
        assert (tmp_path / name).read_text() == text
        (tmp_path / name).unlink()

    place, (lane, index) = comfyui.publish(client, project, 12, 0, footage, str(target))
    assert sorted(p.name for p in tmp_path.iterdir()) == ["場面 1.mp4", "場面 1.png"]
    assert target.with_suffix(".png").read_bytes() == still.png
    place(project)
    clip = project.tracks[lane].clips[index]
    video, image = project.assets
    assert (project.tracks[lane].kind, clip.start, clip.length, clip.asset) == ("video", 12, 60, 0)
    assert (video.kind, video.audio, video.width, video.height) == ("video", False, 512, 320)
    assert image.kind == "image" and not video.credit.confirmed
    streams = json.loads(
        subprocess.check_output(
            [*"ffprobe -v error -count_frames -show_streams -of json".split(), str(target)], timeout=15
        )
    )["streams"]
    assert [(s["codec_name"], s["nb_read_frames"], s["pix_fmt"]) for s in streams] == [
        ("h264", "14", "yuv420p")
    ]
    # The memo with prompt and seed stays private; the notice is copied for publication.
    text, warnings = credits.report(project)
    assert "Stable Video Diffusion" in text and "teapot" not in text and "seed" not in text
    assert any("未確認" in w for w in warnings)
    storage.save(project, tmp_path / "p.fmx")
    assert storage.load(tmp_path / "p.fmx") == project


def test_cancel_or_bad_encode_leaves_no_file(engine, tmp_path, monkeypatch):
    client, status, still = make()
    footage = client.footage(status, still, 1, 7, 127)
    monkeypatch.setattr(comfyui, "FRAMES", 13)
    with pytest.raises(comfyui.ComfyError, match="検査に失敗"):
        comfyui.publish(client, Project(), 0, 0, footage, str(tmp_path / "a.mp4"))
    monkeypatch.undo()
    client.cancel()
    for item, name in ((footage, "a.mp4"), (still, "a.png")):
        with pytest.raises(comfyui.ComfyError, match="中止"):
            comfyui.publish(client, Project(), 0, 0, item, str(tmp_path / name))
    monkeypatch.setattr(comfyui, "DISK", 2**62)
    with pytest.raises(comfyui.ComfyError, match="空き容量"):
        comfyui.publish(comfyui.Engine(), Project(), 0, 0, still, str(tmp_path / "a.png"))
    assert not list(tmp_path.iterdir())


def test_own_picture_is_cropped_and_original_untouched(app, tmp_path):
    source = tmp_path / "絵.png"
    image = QImage(400, 100, QImage.Format.Format_RGB32)
    image.fill("blue")
    for x in range(150, 250):
        for y in range(100):
            image.setPixelColor(x, y, "red")
    assert image.save(str(source))
    before = source.read_bytes()
    still = comfyui.load_still(str(source), 576, 576)
    shown = QImage.fromData(still.png)
    assert (shown.width(), shown.height()) == (576, 576) and not still.generated
    assert shown.pixelColor(10, 300).red() > 200 and shown.pixelColor(560, 300).red() > 200
    assert source.read_bytes() == before
    (tmp_path / "x.png").write_text("<svg/>")
    for bad in ("x.png", "none.png"):
        with pytest.raises(comfyui.ComfyError):
            comfyui.load_still(str(tmp_path / bad), 512, 320)
    # Only the video model is credited for an owner's picture.
    assert "SDXL" not in comfyui.credit(still.history, True, False).notice
    assert comfyui.credit(still.history, False, False).notice == ""


def start(window):  # noqa: F811
    click(window, "scene")
    dialog = window.scene_dialog
    assert dialog.isVisible()
    return dialog


def idle(dialog):
    wait_until(lambda: dialog.job is None, timeout=30)


def typed(dialog, name, text):
    dialog.findChild(QPlainTextEdit, name).setPlainText(text)


def test_review_then_video_undo_and_export(window, engine, monkeypatch, tmp_path):  # noqa: F811
    dialog = start(window)
    assert not engine.calls and not dialog.make_image.isEnabled()
    assert dialog.findChild(QPlainTextEdit, "sceneEnglish") is None
    assert not dialog.make_video.isEnabled() and not dialog.place.isEnabled()
    typed(dialog, "sceneText", "海")
    assert dialog.make_image.isEnabled() and dialog.translation.text() == "簡易辞書 → ocean"
    assert dialog.grab().save(str(tmp_path / "japanese-scene-ui.png"))
    click(dialog, "makeImage", wait=False)
    idle(dialog)
    assert len(engine.jobs) == 1 and not dialog.place.isEnabled()
    assert engine.jobs[0]["prompt"]["text"]["inputs"]["text"] == "ocean"
    assert "VRAM 9.0 / 10.0 GiB" in dialog.state.text()
    click(dialog, "makeVideo", wait=False)
    idle(dialog)
    assert dialog.film.isActive() and "無音" in dialog.caption.text()

    before = window.project
    target = tmp_path / "scene.mp4"
    choose(monkeypatch, "getSaveFileName", target.with_suffix(""))
    click(dialog, "placeScene", wait=False)
    wait_until(lambda: window.scene_dialog is None, timeout=30)
    assert target.is_file() and target.with_suffix(".png").is_file()
    assert window.current.asset == 0 and window.assets.currentRow() == 0
    assert "ocean" in window.project.assets[0].credit.conditions
    click(window, "undo")
    assert window.project == before and target.is_file()


def test_both_stages_at_once_and_picture_survives_a_failed_video(window, engine):  # noqa: F811
    dialog = start(window)
    typed(dialog, "sceneText", "a red teapot")
    dialog.review.setChecked(False)
    click(dialog, "makeImage", wait=False)
    idle(dialog)
    assert len(engine.jobs) == 2 and dialog.place.isEnabled()
    engine.fail_video = True
    engine.failure = failure("torch.OutOfMemoryError")
    click(dialog, "makeImage", wait=False)
    idle(dialog)
    status = dialog.findChild(QLabel, "sceneStatus").text()
    assert "画像はできました" in status and "メモリが足りません" in status
    assert dialog.make_video.isEnabled() and not dialog.place.isEnabled()
    dialog.reject()


def test_still_can_be_placed_alone(window, engine, monkeypatch, tmp_path):  # noqa: F811
    dialog = start(window)
    source = tmp_path / "own.png"
    source.write_bytes(comfy.png(800, 600, "green"))
    choose(monkeypatch, "getOpenFileName", source)
    click(dialog, "pickImage", wait=False)
    choose(monkeypatch, "getSaveFileName", tmp_path / "still.png")
    click(dialog, "placeStill", wait=False)
    wait_until(lambda: window.scene_dialog is None, timeout=30)
    assert not engine.calls
    assert window.project.assets[0].kind == "image" and window.current.length == 90


def test_offline_leaves_the_editor_working(window, engine, monkeypatch):  # noqa: F811
    monkeypatch.setattr(comfyui, "PORT", 1)
    dialog = start(window)
    typed(dialog, "sceneText", "a red teapot")
    click(dialog, "makeImage", wait=False)
    idle(dialog)
    assert "接続できません" in dialog.status.text()
    click(dialog, "cancelScene", wait=False)
    assert window.scene_dialog is None
    click(window, "addText")
    assert window.current.text


def test_closing_the_window_cancels_a_running_job(window, engine):  # noqa: F811
    engine.release.clear()
    dialog = start(window)
    typed(dialog, "sceneText", "a red teapot")
    click(dialog, "makeImage", wait=False)
    wait_until(engine.entered.is_set, timeout=10)
    window.close()
    assert window.isVisible()
    wait_until(lambda: not window.isVisible(), timeout=10)
    assert window.scene_dialog is None
    assert "/api/interrupt" in [path for path, _ in engine.cleanup]


@pytest.mark.parametrize(
    "source,expected",
    [
        ("海", "ocean"),
        ("青い海", "blue ocean"),
        ("夕暮れの海、白い雲。写真風", "ocean at dusk, white clouds, photographic"),
        ("赤いティーポットが机にある", "a red teapot on a desk"),
        ("海に夕日が沈んでいる", "sun setting over the ocean"),
        ("夜の森、霧", "forest at night, mist"),
        ("海, realistic", "ocean, realistic"),
        ("a red teapot", "a red teapot"),
    ],
)
def test_local_prompt_dictionary_and_english_passthrough(source, expected):
    assert scene_prompt.resolve(source) == (expected, comfyui.japanese(source))


@pytest.mark.parametrize(
    "source",
    [
        "海ではない",
        "海、知らない言葉",
        "海の上に見たことのない形の建物",
        "海、embedding：evil",
        "海\x00",
        "海" * 501,
        "",
        ("海、" * 100 + "青空、" * 60).strip("、"),
    ],
    ids=[
        "negative",
        "mixed-unknown",
        "unrestricted",
        "embedding",
        "control",
        "oversize",
        "empty",
        "expansion",
    ],
)
def test_refuse_unknown_or_unsafe_text_without_partial_conversion(source):
    with pytest.raises(comfyui.ComfyError):
        scene_prompt.resolve(source)


def test_unknown_japanese_no_network_then_correct_and_generate(window, engine):  # noqa: F811
    dialog = start(window)
    typed(dialog, "sceneText", "海ではない")
    assert dialog.make_image.isEnabled()
    assert "対応範囲外" in dialog.translation.text()
    click(dialog, "makeImage", wait=False)
    assert dialog.job is None and not engine.calls
    assert "一般文の翻訳モデルは未導入" in dialog.status.text()
    assert not dialog.make_video.isEnabled() and not dialog.place.isEnabled()
    typed(dialog, "sceneText", "青い海")
    click(dialog, "makeImage", wait=False)
    idle(dialog)
    assert dialog.make_video.isEnabled() and not dialog.place.isEnabled()
    assert engine.jobs[0]["prompt"]["text"]["inputs"]["text"] == "blue ocean"
    before = dialog.still
    calls = list(engine.calls)
    typed(dialog, "sceneText", "海ではない")
    click(dialog, "makeImage", wait=False)
    assert dialog.still is before and engine.calls == calls
    dialog.reject()
