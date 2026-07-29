from __future__ import annotations

import json
import shutil
from pathlib import Path

from ankieterm_blocks.config_contracts import validate_block_config
from ankieterm_blocks.models import ExecutionMode, RuntimeStatus
from ankieterm_blocks.runtime import ArtifactCodec, ProjectRuntime
from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS, install_samples
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)
from survey_studio.domain import ChartSpec
from survey_studio.report_themes import REPORT_THEME_KEYS

ROOT = Path(__file__).resolve().parents[1]


def _platform(tmp_path: Path):
    shutil.copytree(
        ROOT / "examples" / "block_platform" / "data",
        tmp_path / "examples" / "block_platform" / "data",
        dirs_exist_ok=True,
    )
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    install_samples(library, projects)
    artifacts = ArtifactRepository(projects)
    executions = ExecutionRepository(projects)
    runtime = ProjectRuntime(library, projects, artifacts, executions)
    return library, projects, artifacts, executions, runtime


def _definition_payload(name: str) -> dict:
    path = ROOT / "examples" / "block_platform" / "catalog" / "definitions" / name
    return json.loads(path.read_text(encoding="utf-8"))["definition"]


def test_report_artifact_is_real_html_and_gallery_is_wired(tmp_path: Path) -> None:
    _library, projects, artifacts, _executions, runtime = _platform(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["client_matching_manual"]
    execution = runtime.run(project_id, mode=ExecutionMode.ALL)
    assert execution.status == RuntimeStatus.READY, execution.error

    report = next(
        artifact
        for artifact in artifacts.list(project_id)
        if artifact.artifact_type == "report"
    )
    assert report.mime_type == "text/html"
    assert Path(report.path).suffix.casefold() == ".html"
    payload = ArtifactCodec(artifacts).load(report).data
    assert isinstance(payload, dict)
    assert "<!doctype html" in str(payload.get("html") or "").casefold()
    assert Path(str(payload["html_path"])).is_file()

    gallery_source = (ROOT / "ui" / "panels" / "artifact_gallery.py").read_text(encoding="utf-8")
    graph_source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    workspace_source = (ROOT / "ui" / "panels" / "project_workspace_panel.py").read_text(encoding="utf-8")
    assert "render_project_result_gallery" in gallery_source
    assert "render_project_result_gallery(" in graph_source
    assert "render_project_result_gallery(" in workspace_source
    assert "preliminary_assessment" in gallery_source


def test_ready_chart_definitions_have_multi_chart_plans() -> None:
    names = [
        "def_chart.json",
        "def_chart_client_matching_welcome_v2.json",
        "def_chart_groups.json",
        "def_chart_pycaret.json",
    ]
    for name in names:
        definition = _definition_payload(name)
        config = validate_block_config("chart", definition["default_config"])
        assert len(config["specs"]) >= 4, name
        assert config["minimum_chart_count"] >= 4
        assert config["visual_style"] in {
            "vibrant",
            "professional",
            "minimal",
            "ocean",
            "sunset",
            "pastel",
            "forest",
            "dark",
        }
        for raw in config["specs"]:
            ChartSpec.model_validate(raw)


def test_report_definitions_have_ai_goal_and_visual_dashboard() -> None:
    paths = sorted((ROOT / "examples" / "block_platform" / "catalog" / "definitions").glob("def_report*.json"))
    assert paths
    for path in paths:
        definition = json.loads(path.read_text(encoding="utf-8"))["definition"]
        config = validate_block_config("report", definition["default_config"])
        assert config["theme"] in REPORT_THEME_KEYS, path.name
        assert str(config["ai_focus"]).strip(), path.name
        assert config["auto_visualizations"] is True
        assert config["minimum_chart_count"] >= 4


def test_ai_report_studio_is_prominent_and_editable() -> None:
    source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    service = (ROOT / "ankieterm_blocks" / "report_design.py").read_text(encoding="utf-8")
    assert "AI Report Studio" in source
    assert "Generate complete report design" in source
    assert "Plan report charts with AI" in source
    assert "Generate evidence-based narrative" in source
    assert "ReportDesignService(workspace_dir).generate" in source
    assert "raw rows are never included" in service


def test_live_form_gate_is_the_default_for_all_ready_collectors() -> None:
    names = ["def_response_collector.json", "def_response_collector_client_profile_demo.json"]
    for name in names:
        definition = _definition_payload(name)
        config = validate_block_config("response_collector", definition["default_config"])
        assert config["wait_for_submitted_responses"] is True
        assert config["minimum_submitted_responses"] >= 1
        assert "wait_for_responses" not in config
        assert "minimum_response_count" not in config
