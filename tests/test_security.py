"""Security regressions at the local project, subprocess and output boundaries."""

import ast
import json
import os
import subprocess
from pathlib import Path
from threading import Event

import pytest

from fmx import media, storage, voicevox
from fmx.model import Clip, Project
from fmx.render import Cancelled, frame, render


@pytest.fixture
def project(still):
    p = Project(width=160, height=90, assets=[media.probe(still)])
    p.tracks[2].clips.append(Clip(asset=0, length=12))
    return p


@pytest.mark.parametrize(
    "name",
    [
        "",
        "relative.mp4",
        "../movie.mp4",
        "-version",
        "pipe:0",
        "https://example.invalid/media.mp4",
        "file:///demo.mp4",
        "concat:one|two",
        r"\\machine\share\a.mp4",
        "//machine/share/a.mp4",
        r"\\.\pipe\input",
        r"\\?\C:\file.mp4",
        r"C:file.mp4",
    ],
)
def test_untrusted_paths_rejected_before_filesystem_access(name, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Untrusted path reached filesystem lookup")

    with monkeypatch.context() as patch:
        for method in ("resolve", "stat", "exists", "is_file"):
            patch.setattr(Path, method, unexpected)
        with pytest.raises(ValueError):
            storage.local(name)


@pytest.mark.parametrize("name", ["x\0.mp4", "x\n.mp4", "x\r.mp4", "movie:audio.mp4"])
def test_control_characters_and_alternate_streams(tmp_path, name):
    with pytest.raises(ValueError):
        storage.local(str(tmp_path / name))


@pytest.mark.skipif(os.name != "nt", reason="Windows file system semantics")
@pytest.mark.parametrize("name", ["NUL.mp4", "PRN.mp4", "COM1.mp4", "LPT9.mp4"])
def test_windows_devices(tmp_path, name):
    with pytest.raises(ValueError):
        storage.local(str(tmp_path / name))


@pytest.mark.parametrize(
    ("pointer", "value"),
    [
        ("version", True),
        ("width", 3.5),
        ("tracks", {}),
        ("assets.0.path", "https://example.invalid/image.png"),
        ("assets.0.path", "../media.png"),
        ("assets.0.path", "/tmp/data.exe"),
        ("tracks.2.clips.0.asset", False),
        ("tracks.2.clips.0.length", 0),
        ("tracks.2.clips.0.x", float("nan")),
        ("tracks.2.clips.0.opacity", float("inf")),
        ("tracks.2.clips.0.speed", "1,volume=20"),
        ("tracks.2.clips.0.muted", "false"),
        ("ffmpeg", "other.exe"),
    ],
)
def test_project_types_and_paths(tmp_path, project, pointer, value):
    path = tmp_path / "edit.fmx"
    storage.save(project, path)
    data = json.loads(path.read_text(encoding="utf-8"))
    item = data
    *parents, key = pointer.split(".")
    for field in parents:
        item = item[int(field)] if isinstance(item, list) else item[field]
    item[key] = value
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        storage.load(path)


def test_deep_input_is_a_project_error(tmp_path):
    path = tmp_path / "nested.fmx"
    path.write_text("[" * 5000 + "]" * 5000, encoding="utf-8")
    with pytest.raises(ValueError):
        storage.load(path)


def test_duplicate_key_is_not_silently_overridden(tmp_path, project):
    path = tmp_path / "duplicate.fmx"
    storage.save(project, path)
    document = path.read_text(encoding="utf-8")
    path.write_text('{"version":42,' + document[1:], encoding="utf-8")
    with pytest.raises(ValueError):
        storage.load(path)


def test_preview_rechecks_source_metadata_just_like_export(tmp_path, project, app):
    # A local image has replaced the video. The project metadata is untrusted.
    asset = project.assets[0]
    asset.kind, asset.duration = "video", 4
    asset.width = asset.height = 40
    path = tmp_path / "asset-change.fmx"
    storage.save(project, path)
    p = storage.load(path)
    with pytest.raises(ValueError):
        render(p, tmp_path / "wrong-kind.mp4")
    with pytest.raises(ValueError):
        frame(p, 0)


@pytest.mark.parametrize("tool", ["cmd", "sh", "ffplay", "ffmpeg -version", "../ffmpeg"])
def test_tool_allow_list(tool):
    with pytest.raises((ValueError, OSError, RuntimeError)):
        media.executable(tool)


def test_executable_never_from_relative_search(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    decoy = tmp_path / name
    decoy.write_text("decoy", encoding="ascii")
    decoy.chmod(0o700)
    monkeypatch.setenv("PATH", "." + os.pathsep + os.environ["PATH"])
    found = Path(media.executable("ffmpeg"))
    assert found.is_absolute()
    assert not found.samefile(decoy)


def test_private_media_arguments(tmp_path, still, monkeypatch, app):
    # Apostrophes, spaces and punctuation must all be treated as data.
    sample = tmp_path / "-素材 & ($x) ; % ! ' [0] #.png"
    still.rename(sample)
    calls = []
    original = subprocess.Popen

    def inspect(argv, *args, **kwargs):
        assert isinstance(argv, (list, tuple))
        assert not kwargs.get("shell")
        assert Path(argv[0]).is_absolute()
        assert Path(argv[0]).stem.lower() in {"ffmpeg", "ffprobe"}
        calls.append([str(part) for part in argv])
        return original(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", inspect)
    p = Project(width=160, height=90, assets=[media.probe(sample)])
    p.tracks[2].clips.append(Clip(asset=0, length=5))
    # This must be painted as text, never incorporated into a filter expression.
    caption = "字幕 <b>テスト</b> ' ; [0:v] %"
    p.tracks[0].clips.append(Clip(text=caption, length=5))
    render(p, tmp_path / "試作 & % ($x).mp4")
    readers = set()
    for argv in calls:
        assert all(caption not in arg for arg in argv)
        if str(sample) in argv:
            readers.add(Path(argv[0]).stem.lower())
            prefix = argv[: argv.index(str(sample))]
            assert prefix[prefix.index("-protocol_whitelist") + 1] == "file"
            allowed = prefix[prefix.index("-format_whitelist") + 1].split(",")
            assert not {"hls", "concat", "dash", "image2"}.intersection(allowed)
    assert {"ffprobe", "ffmpeg"} == readers


def test_reject_disguised_playlist(tmp_path, still):
    # A real local target keeps even a regressing test entirely offline.
    part = still.rename(tmp_path / "segment.png")
    playlist = tmp_path / "pretend.mp4"
    playlist.write_text(f"ffconcat version 1.0\nfile '{part.name}'\n", encoding="utf-8")
    with pytest.raises((ValueError, RuntimeError)):
        media.probe(playlist)


def test_protect_project_and_source(tmp_path, project, still, app):
    source = still.read_bytes()
    path = tmp_path / "edit.fmx"
    storage.save(project, path)
    saved = path.read_bytes()
    with pytest.raises((ValueError, OSError)):
        storage.save(project, path)
    with pytest.raises((ValueError, OSError)):
        storage.save(project, still, overwrite=True)
    with pytest.raises((ValueError, OSError)):
        render(project, path, overwrite=True)
    assert still.read_bytes() == source
    assert path.read_bytes() == saved


def test_save_never_follows_symlinks_to_other_files(tmp_path, project):
    external = tmp_path / "other.fmx"
    external.write_bytes(b"must survive")
    alias = tmp_path / "link.fmx"
    try:
        alias.symlink_to(external)
    except OSError as error:
        pytest.skip(f"Cannot create symlink: {error}")
    with pytest.raises((ValueError, OSError)):
        storage.save(project, alias, overwrite=True)
    assert external.read_bytes() == b"must survive"
    assert alias.is_symlink()


@pytest.mark.parametrize("operation", ["fsync", "replace"])
def test_failed_project_write_keeps_original(tmp_path, project, operation, monkeypatch):
    dest = tmp_path / "kept.fmx"
    storage.save(project, dest)
    before = set(tmp_path.iterdir())
    saved = dest.read_bytes()
    project.background = "#112233"

    def fail(*_):
        raise PermissionError("mock access denied")

    with monkeypatch.context() as patch:
        patch.setattr(os, operation, fail)
        with pytest.raises(PermissionError):
            storage.save(project, dest, overwrite=True)
    assert dest.read_bytes() == saved
    assert set(tmp_path.iterdir()) == before


@pytest.mark.parametrize("alias", ["same", "hard", "symbolic"])
def test_original_video_protected_even_with_overwrite(tmp_path, project, app, alias):
    source = tmp_path / "original.mp4"
    render(project, source)
    original = source.read_bytes()
    project.assets[0] = media.probe(source)
    project.tracks[2].clips[0].length = 5
    target = tmp_path / "alias.mp4"
    if alias == "same":
        target = source
    else:
        try:
            if alias == "hard":
                target.hardlink_to(source)
            else:
                target.symlink_to(source)
        except OSError as error:
            pytest.skip(f"Cannot create {alias} link: {error}")
    with pytest.raises((ValueError, OSError)):
        render(project, target, overwrite=True)
    assert source.read_bytes() == target.read_bytes() == original


def test_output_appearing_after_start_is_not_replaced(tmp_path, project, app):
    target = tmp_path / "race.mp4"
    before = set(tmp_path.iterdir())

    def progress(percent):
        if not target.exists():
            target.write_bytes(b"other export")

    with pytest.raises((ValueError, OSError)):
        render(project, target, progress=progress)
    assert target.read_bytes() == b"other export"
    assert set(tmp_path.iterdir()) == before | {target}


def test_replace_consent_does_not_cover_later_edits(tmp_path, project, app):
    target = tmp_path / "race.mp4"
    target.write_bytes(b"approved")
    before = set(tmp_path.iterdir())

    def progress(percent):
        if target.read_bytes() == b"approved":
            target.write_bytes(b"modified later")

    with pytest.raises((ValueError, OSError)):
        render(project, target, progress=progress, overwrite=True)
    assert target.read_bytes() == b"modified later"
    assert set(tmp_path.iterdir()) == before


def test_cancel_preserves_existing_output_and_removes_partials(tmp_path, project, app):
    target = tmp_path / "before.mp4"
    target.write_bytes(b"prior export")
    before = set(tmp_path.iterdir())
    stop = Event()

    def progress(percent):
        if percent > 0:
            stop.set()

    with pytest.raises(Cancelled):
        render(project, target, overwrite=True, progress=progress, cancel=stop)
    assert stop.is_set()
    assert target.read_bytes() == b"prior export"
    assert set(tmp_path.iterdir()) == before


LOOPBACK_CLIENTS = {"voicevox.py": 50021, "comfyui.py": 8188}


def test_loopback_clients_have_a_literal_address():
    """The host is a constant in the call itself, so no setting or response can change it."""
    package = Path(voicevox.__file__).parent
    for name, port in LOOPBACK_CLIENTS.items():
        tree = ast.parse((package / name).read_text(encoding="utf-8"))
        calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and ast.unparse(node.func).endswith("HTTPConnection")
        ]
        assert [[ast.unparse(arg) for arg in call.args] for call in calls] == [["'127.0.0.1'", "PORT"]]
        ports = [
            node.value.value
            for node in tree.body
            if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == "PORT"
        ]
        assert ports == [port]


def test_no_network_remote_ipc_or_shell_entry_points():
    """Flag new external-facing dependencies for review. Complement with strace."""
    forbidden = {
        "requests",
        "httpx",
        "socket",
        "http",
        "urllib.request",
        "ftplib",
        "PySide6.QtNetwork",
        "PySide6.QtWebEngineWidgets",
        "multiprocessing.connection",
    }
    for source in Path(media.__file__).parent.rglob("*.py"):
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                imports = [f"{node.module}.{a.name}" for a in node.names]
            elif isinstance(node, ast.Call):
                assert ast.unparse(node.func) not in {"os.system", "os.popen", "eval", "exec"}
                assert not any(k.arg == "shell" and ast.unparse(k.value) != "False" for k in node.keywords)
                continue
            else:
                continue
            for module in imports:
                if source.name == "hyperframes.py" and module == "PySide6.QtNetwork.QNetworkInterface":
                    continue  # Local interface status only. Rendering refuses live network links.
                if source.name in LOOPBACK_CLIENTS and module in {
                    "http.client.HTTPConnection",
                    "http.client.HTTPException",
                    "socket.SHUT_RDWR",
                }:
                    continue  # Direct loopback clients only. See test_voicevox.py and test_comfyui.py.
                assert not any(module == name or module.startswith(name + ".") for name in forbidden), (
                    source,
                    module,
                )
