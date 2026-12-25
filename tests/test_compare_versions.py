"""tools/compare_versions.py must notice a changed answer and pass an unchanged one."""

from __future__ import annotations

from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _compare(other: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(ROOT / "tools" / "compare_versions.py"),
         "--against", str(other), "--texts", "60", "--repeats", "0"],
        capture_output=True, text=True, encoding="utf-8", cwd=ROOT,
    )


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    for name in ("core", "data", "web"):
        shutil.copytree(ROOT / name, tmp_path / "other" / name, ignore=shutil.ignore_patterns("__pycache__"))
    return tmp_path / "other"


@pytest.mark.requires_node
def test_the_same_code_gives_the_same_results(copy: Path) -> None:
    done = _compare(copy)
    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    assert len(lines) == 3 and all(line.endswith("결과가 다른 글 0편") for line in lines)


@pytest.mark.requires_node
@pytest.mark.parametrize(("name", "changed"), [("core/extractor.py", "Python"), ("web/engine.js", "웹")])
def test_a_shorter_quotation_is_reported(copy: Path, name: str, changed: str) -> None:
    path = copy / name
    source = path.read_text(encoding="utf-8")
    shorter, count = re.subn(r"(_EVIDENCE_WINDOW_CODEPOINTS|const limit) = 238", r"\g<1> = 8", source)
    assert count == 1
    path.write_text(shorter, encoding="utf-8")
    done = _compare(copy)
    assert done.returncode == 1, done.stdout + done.stderr
    other = "웹" if changed == "Python" else "Python"
    assert f"{changed} 비교 대상과 현재: 글 60편 가운데 결과가 다른 글 0편" not in done.stdout
    assert f"{other} 비교 대상과 현재: 글 60편 가운데 결과가 다른 글 0편" in done.stdout


def test_a_folder_without_the_engine_is_refused(tmp_path: Path) -> None:
    done = _compare(tmp_path)
    assert done.returncode == 2
    assert "core/engine.py가 없습니다" in done.stderr
