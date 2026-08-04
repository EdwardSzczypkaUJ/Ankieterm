from __future__ import annotations

import re
import subprocess
from pathlib import Path

from survey_studio.condition_tree import (
    component_available,
    filter_group_to_tree,
    staged_component_available,
    tree_to_filter_group,
)

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "survey_studio" / "condition_tree" / "frontend" / "build"


def test_custom_staged_condition_tree_frontend_is_packaged_and_primary() -> None:
    index = BUILD / "index.html"
    assert index.is_file() and index.stat().st_size > 100
    text = index.read_text(encoding="utf-8", errors="replace")
    refs = re.findall(r"(?:src|href)=[\"']([^\"']+)[\"']", text, flags=re.I)
    for raw in refs:
        if raw.startswith(("http://", "https://", "data:", "#")):
            continue
        relative = raw.split("?", 1)[0].split("#", 1)[0].lstrip("/")
        if relative:
            assert (BUILD / relative).is_file(), relative
    assert staged_component_available() is True
    assert component_available() is True


def test_condition_tree_public_bridge_and_single_executable_contract_remain() -> None:
    assert callable(filter_group_to_tree)
    assert callable(tree_to_filter_group)
    filter_ui = (ROOT / "survey_studio" / "filter_ui.py").read_text(encoding="utf-8")
    friendly = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    assert "Apply changes" in (ROOT / "survey_studio" / "condition_tree" / "component.py").read_text(encoding="utf-8")
    assert "condition_tree" in filter_ui
    assert "condition_tree" in friendly
    assert "streamlit_condition_tree" not in filter_ui


def test_condition_tree_build_is_tracked_by_git() -> None:
    result = subprocess.run(
        ["git", "ls-files", "--", "survey_studio/condition_tree/frontend/build"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    tracked = {line.strip() for line in result.stdout.splitlines() if line.strip()}
    assert "survey_studio/condition_tree/frontend/build/index.html" in tracked
    assert any("/static/js/" in item for item in tracked)
