"""Exercise FRAMATRIX.cmd on Windows, and its Python entry point on Linux."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

pytest_plugins = ["tests.test_voicevox_ui"]


def test_narration_from_launcher(tmp_path, engine):
    root = Path(__file__).resolve().parents[1]
    app = tmp_path / "レビュー 版"
    app.mkdir()
    shutil.copy2(root / "FRAMATRIX.cmd", app)
    shutil.copytree(root / "fmx", app / "fmx", ignore=shutil.ignore_patterns("__pycache__"))
    hooks = tmp_path / "driver"
    hooks.mkdir()
    shutil.copy2(root / "tests" / "voice_launcher_driver.py", hooks / "sitecustomize.py")
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            map(str, (hooks, app, root, Path(sys.prefix) / "Lib" / "site-packages"))
        ),
        "PYTHONNOUSERSITE": "1",
        "TEST_PORT": str(engine.server_address[1]),
        "TEST_FOLDER": str(tmp_path),
    }
    command = [sys.executable, "-m", "fmx"]
    if os.name == "nt":
        # Reuse the CI dependencies. Never run setup, download packages or change a user installation.
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-m",
                "venv",
                "--without-pip",
                "--system-site-packages",
                str(app / ".venv"),
            ],
            check=True,
            timeout=30,
        )
        command = [
            str(Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe"),
            "/d",
            "/c",
            "FRAMATRIX.cmd",
        ]
    subprocess.run(command, cwd=app, env=env, stdin=subprocess.DEVNULL, check=True, timeout=55)
    assert (tmp_path / "完了").read_text() == "OK"
    assert (tmp_path / "試験音声.wav").read_bytes() == engine.wav
    assert [route for method, route, _, _ in engine.calls if method == "POST"] == [
        "/audio_query",
        "/synthesis",
    ]
    assert engine.calls[-1][2]["speaker"] == ["42"]
