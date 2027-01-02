from datetime import datetime
from pathlib import Path

import pytest

from fmx.model import Project, Promotion
from fmx.project_save_path import UNTITLED, project_name, safe_name, suggest_fmx

NOW = datetime(2027, 1, 2, 12, 59)


@pytest.mark.parametrize(
    "value", ["", "    ", "...", "CON", "NUL.txt", None, "////", "Project-20270102-125900"]
)
def test_unknown_or_reserved_name(value):
    assert safe_name(value) == UNTITLED


def test_unicode_and_windows_filename_constraints(tmp_path):
    assert safe_name("作品：星/空?") == "作品：星_空"
    assert safe_name("270102_1259_星の空") == "星の空"
    val = safe_name("😀" * 100)
    assert len(val.encode("utf-16-le")) <= 112
    assert Path(suggest_fmx(tmp_path, "作品", now=NOW)).name == "270102_1259_作品.fmx"


def test_read_only_collision_suggestion(tmp_path):
    first = Path(suggest_fmx(tmp_path, UNTITLED, now=NOW))
    assert first.name == "270102_1259_無題プロジェクト.fmx" and not first.exists()
    first.write_bytes(b"keep")
    second = Path(suggest_fmx(tmp_path, UNTITLED, now=NOW))
    second.mkdir()
    assert second.name.endswith("_001.fmx")
    third = Path(suggest_fmx(tmp_path, UNTITLED, now=NOW))
    assert third.name.endswith("_002.fmx") and not third.exists()
    assert first.read_bytes() == b"keep" and set(tmp_path.iterdir()) == {first, second}


def test_project_name_from_real_project_and_path(tmp_path):
    p = Project()
    assert project_name(p, None) == UNTITLED
    assert project_name(p, tmp_path / "既存.fmx") == "既存"
    assert project_name(p, tmp_path / "管理名" / "project.fmx") == "管理名"
    p.promotion = Promotion("作品名", "ジャンル", "", "")
    assert project_name(p, tmp_path / "既存.fmx") == "作品名"
