from __future__ import annotations

import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from survey_studio.condition_tree.component import staged_component_available

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "survey_studio" / "condition_tree" / "frontend" / "build"
INDEX = BUILD / "index.html"


def test_staged_condition_tree_frontend_is_packaged_and_complete() -> None:
    assert INDEX.is_file(), f"Missing staged Condition Tree frontend: {INDEX}"
    assert INDEX.stat().st_size > 256

    text = INDEX.read_text(encoding="utf-8", errors="replace")
    assert "<html" in text.casefold()
    assert "<script" in text.casefold()

    references = re.findall(
        r"(?:src|href)\s*=\s*[\"']([^\"']+)[\"']",
        text,
        flags=re.IGNORECASE,
    )
    missing: list[str] = []
    for raw in references:
        value = raw.strip()
        if not value or value.startswith(
            ("http://", "https://", "data:", "javascript:", "#")
        ):
            continue
        relative = urlsplit(value).path.lstrip("./")
        if relative and not (BUILD / relative).is_file():
            missing.append(f"{value} -> {BUILD / relative}")

    assert not missing, (
        "The staged Condition Tree frontend references missing local assets:\n"
        + "\n".join(missing)
    )
    assert staged_component_available() is True


def test_staged_condition_tree_frontend_is_tracked_by_git() -> None:
    if not (ROOT / ".git").exists():
        pytest.skip("Source archive has no Git index.")

    files = sorted(path for path in BUILD.rglob("*") if path.is_file())
    assert files
    for path in files:
        relative = path.relative_to(ROOT).as_posix()
        result = subprocess.run(
            ["git", "ls-files", "--error-unmatch", "--", relative],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert result.returncode == 0, (
            "Required staged Condition Tree asset is not tracked by Git: "
            f"{relative}\n{result.stdout}"
        )
