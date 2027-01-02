"""MP4 dialog suggestions, independent of project and asset names."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import pytest
from PySide6.QtWidgets import QFileDialog

from fmx import export_path, storage
from fmx.model import Project
from tests.media import probe
from tests.test_security_ui import editor  # noqa: F401
from tests.test_ui import click


@pytest.fixture
def clock(monkeypatch):
    class LocalClock:
        value = datetime(2026, 12, 29, 17, 47, 51)

        @classmethod
        def now(cls):
            return cls.value

    monkeypatch.setattr(export_path, "datetime", LocalClock)
    monkeypatch.setattr(export_path, "suggestions", export_path.Suggestions())
    return LocalClock


def test_local_time_and_parallel_proposals(tmp_path, clock):
    names = export_path.Suggestions()
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(names.next, [tmp_path] * 4))
    assert set(results) == {
        str(tmp_path / f"20261229_174751{suffix}.mp4") for suffix in ("", "_001", "_002", "_003")
    }
    assert not list(tmp_path.iterdir())
    clock.value = datetime(2027, 1, 2, 3, 4, 5)
    assert names.next(tmp_path) == str(tmp_path / "20270102_030405.mp4")


def test_existing_names_and_racing_writer(tmp_path, clock):
    (tmp_path / "20261229_174751.mp4").write_bytes(b"keep")
    (tmp_path / "20261229_174751_001.mp4").mkdir()
    path = Path(export_path.Suggestions().next(tmp_path))
    assert path.name == "20261229_174751_002.mp4"
    # Another process can pick the same suggestion. Publication must still be exclusive.
    with pytest.raises(FileExistsError):
        with storage.output(Project(), path, ".mp4", False) as partial:
            partial.write_bytes(b"pending")
            path.write_bytes(b"other")
    assert path.read_bytes() == b"other"
    assert (tmp_path / "20261229_174751.mp4").read_bytes() == b"keep"


@pytest.mark.parametrize(
    "name",
    [
        "CON",
        "COM1.mp4",
        "aux.MP4",
        "name.",
        "name ",
        "bad?.mp4",
        "x:ads",
        "a|b.mp4",
        "trailing.mp4 ",
        "x\n.mp4",
        ".mp4",
        "../escape.mp4",
        r"..\escape.mp4",
    ],
)
def test_invalid_manual_names(tmp_path, name):
    with pytest.raises(ValueError):
        export_path.mp4_destination(str(tmp_path / name))


def test_cancel_edit_and_project_dialog(editor, monkeypatch, tmp_path, clock):  # noqa: F811
    monkeypatch.setattr(export_path, "initial_folder", lambda: tmp_path)
    initial = []
    target = tmp_path / "自分の名前"
    replies = iter(["", "", str(target)])

    def choose(parent, title, proposed, pattern, *, options):
        initial.append(proposed)
        assert options & QFileDialog.Option.DontConfirmOverwrite
        return next(replies), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    before = editor.project
    click(editor, "saveAs")
    click(editor, "exportVideo")
    assert not list(tmp_path.iterdir()) and editor.job is None
    click(editor, "exportVideo")
    assert Path(initial[0]).parent == tmp_path
    from fmx.project_save_path import UNTITLED

    assert Path(initial[0]).name.endswith(f"_{UNTITLED}.fmx")
    assert initial[1:] == [
        str(tmp_path / "20261229_174751.mp4"),
        str(tmp_path / "20261229_174751_001.mp4"),
    ]
    assert editor.path is None and editor.project is before
    video, _ = probe(target.with_suffix(".mp4"))
    assert int(video["nb_frames"]) == before.duration
    assert export_path.mp4_destination(str(tmp_path / "編集中.MP4")).name == "編集中.MP4"
