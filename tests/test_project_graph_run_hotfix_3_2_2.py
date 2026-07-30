from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

pytest.importorskip("streamlit", reason="interactive Streamlit regression requires the application dependency")
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "tests" / "_project_graph_run_hotfix_app.py"


def _new_home(tmp_path: Path) -> Path:
    home = tmp_path / "app-home"
    shutil.copytree(ROOT / "examples", home / "examples")
    return home


def _run_app(home: Path) -> AppTest:
    old = os.environ.get("ANKIETERM_RUN_HOTFIX_TEST_HOME")
    os.environ["ANKIETERM_RUN_HOTFIX_TEST_HOME"] = str(home)
    try:
        return AppTest.from_file(str(APP), default_timeout=240).run()
    finally:
        if old is None:
            os.environ.pop("ANKIETERM_RUN_HOTFIX_TEST_HOME", None)
        else:
            os.environ["ANKIETERM_RUN_HOTFIX_TEST_HOME"] = old


def test_run_project_screen_has_unique_keys_and_visible_actions(tmp_path: Path) -> None:
    app = _run_app(_new_home(tmp_path))

    assert not app.exception
    buttons = list(app.button)
    labels = [button.label for button in buttons]
    assert "Run whole project" in labels
    assert "Run PENDING and STALE" in labels
    assert "Retry failures" in labels
    assert "Add block to project" not in labels
    assert any("Execution view is read-only" in str(item.value) for item in app.info)

    tree_keys = [str(button.key) for button in buttons if "::tree::" in str(button.key)]
    assert tree_keys
    assert len(tree_keys) == len(set(tree_keys))
    assert not any("StreamlitDuplicateElementKey" in str(item.value) for item in app.exception)


def test_run_whole_project_waits_for_live_form_before_report(tmp_path: Path) -> None:
    home = _new_home(tmp_path)
    old = os.environ.get("ANKIETERM_RUN_HOTFIX_TEST_HOME")
    os.environ["ANKIETERM_RUN_HOTFIX_TEST_HOME"] = str(home)
    try:
        app = AppTest.from_file(str(APP), default_timeout=240).run()
        assert not app.exception
        run_button = next(button for button in app.button if button.label == "Run whole project")
        assert not run_button.disabled

        app = run_button.click().run(timeout=240)
    finally:
        if old is None:
            os.environ.pop("ANKIETERM_RUN_HOTFIX_TEST_HOME", None)
        else:
            os.environ["ANKIETERM_RUN_HOTFIX_TEST_HOME"] = old

    assert not app.exception
    project_dir = home / "Projects_Graph" / "project_ankieter_full"
    run_files = sorted((project_dir / "runs").glob("*.json"))
    assert len(run_files) == 1
    execution = json.loads(run_files[0].read_text(encoding="utf-8"))
    assert execution["status"] == "WAITING"
    assert execution["waiting_instance_id"] == "ank_collect"
    assert execution["waiting_details"]["code"] == "FORM_RESPONSE_REQUIRED"
    assert len(execution["plan"]) == 12
    assert not execution["final_artifact_ids"]
    assert not execution.get("error")

    project = json.loads((project_dir / "project.json").read_text(encoding="utf-8"))
    assert project["status"] == "WAITING"
    assert list((project_dir / "artifacts").glob("artifact_*.json"))
    assert not list(project_dir.rglob("report.html"))
    assert any(
        "Last execution" in str(item.value) and "WAITING" in str(item.value)
        for item in app.markdown
    )
    assert any("Execution is paused" in str(item.value) for item in app.info)
