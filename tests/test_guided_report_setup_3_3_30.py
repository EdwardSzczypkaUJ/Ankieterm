from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from ankieterm_blocks.graph import GraphEditorService, GraphValidator
from ankieterm_blocks.models import Connection, VersionMode
from ankieterm_blocks.report_connections import build_report_setup_plan
from ankieterm_blocks.report_design import apply_report_type_defaults, report_type_defaults
from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS, install_samples
from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository

ROOT = Path(__file__).resolve().parents[1]


def _workspace(tmp_path: Path):
    shutil.copytree(
        ROOT / "examples" / "block_platform" / "data",
        tmp_path / "examples" / "block_platform" / "data",
        dirs_exist_ok=True,
    )
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    install_samples(library, projects)
    return library, projects, GraphEditorService(library, projects), GraphValidator(library, projects)


def _remove_report_inputs(projects: ProjectRepository, editor: GraphEditorService, project_id: str):
    project = projects.get(project_id)
    assert project is not None
    for connection in list(project.connections):
        if connection.target_instance_id == "cl_report":
            editor.disconnect(project_id, connection.connection_id)
    project = projects.get(project_id)
    assert project is not None
    return project


def test_clustering_plan_has_explicit_required_and_recommended_ports(tmp_path: Path) -> None:
    _library, projects, editor, validator = _workspace(tmp_path)
    project = _remove_report_inputs(projects, editor, SAMPLE_PROJECT_IDS["clustering"])
    plan = build_report_setup_plan(project, "cl_report", validator, report_type="clustering")
    status = {item.port_name: item for item in plan.statuses}

    assert status["datasets"].required
    assert status["charts"].recommended
    assert status["models"].recommended
    assert plan.missing_required_ports == ("datasets",)


def test_report_type_defaults_are_actionable_and_preserve_manual_text() -> None:
    defaults = report_type_defaults("clustering")
    assert defaults["report_type"] == "clustering"
    assert "Clustering" in defaults["title"]
    assert defaults["theme"] == "operational"
    assert "cluster" in defaults["ai_focus"].casefold()

    merged = apply_report_type_defaults(
        {"title": "My manual title", "description": "", "methodology": ""},
        "clustering",
        replace=False,
    )
    assert merged["title"] == "My manual title"
    assert merged["report_type"] == "clustering"
    assert merged["methodology"]


def test_guided_clustering_setup_recommends_dataset_chart_and_model(tmp_path: Path) -> None:
    _library, projects, editor, validator = _workspace(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["clustering"]
    project = _remove_report_inputs(projects, editor, project_id)

    plan = build_report_setup_plan(project, "cl_report", validator, report_type="clustering")
    signatures = {
        (item.connection.source_instance_id, item.connection.source_port, item.connection.target_port)
        for item in plan.suggestions
    }
    assert ("cl_group", "grouped_dataset", "datasets") in signatures
    assert ("cl_match", "matching", "datasets") in signatures
    assert ("cl_chart", "chart", "charts") in signatures
    assert ("cl_group", "model", "models") in signatures


def test_guided_connect_many_is_atomic_and_one_revision(tmp_path: Path) -> None:
    _library, projects, editor, validator = _workspace(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["clustering"]
    project = _remove_report_inputs(projects, editor, project_id)
    before_revision = project.graph_revision
    plan = build_report_setup_plan(project, "cl_report", validator, report_type="clustering")

    saved = editor.connect_many(project_id, [item.connection for item in plan.suggestions])
    assert saved.graph_revision == before_revision + 1
    assert len([item for item in saved.connections if item.target_instance_id == "cl_report"]) == 4


def test_guided_connect_many_rolls_back_when_one_connection_is_invalid(tmp_path: Path) -> None:
    _library, projects, editor, _validator = _workspace(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["clustering"]
    project = _remove_report_inputs(projects, editor, project_id)
    before_revision = project.graph_revision
    before_connections = [item.model_dump(mode="json") for item in project.connections]

    valid = Connection(
        source_instance_id="cl_group",
        source_port="grouped_dataset",
        target_instance_id="cl_report",
        target_port="datasets",
        version_mode=VersionMode.LATEST,
    )
    invalid = Connection(
        source_instance_id="cl_chart",
        source_port="chart",
        target_instance_id="cl_report",
        target_port="datasets",
        version_mode=VersionMode.LATEST,
    )
    with pytest.raises(ValueError):
        editor.connect_many(project_id, [valid, invalid])

    persisted = projects.get(project_id)
    assert persisted is not None
    assert persisted.graph_revision == before_revision
    assert [item.model_dump(mode="json") for item in persisted.connections] == before_connections


def test_project_editor_contains_one_guided_setup_and_manual_connection_editor() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    assert "Guided report setup" in source
    assert "Connect selected recommended inputs" in source
    assert "Detailed Report inputs and manual connections" in source
    assert "self.editor.connect_many" in source
    assert "self._render_instance_connection_manager(project, instance, definition)" in source
    assert "Guided report setup - connect inputs in three steps" not in source


def test_guided_connections_execute_complete_clustering_report(tmp_path: Path) -> None:
    from ankieterm_blocks.models import ExecutionMode, RuntimeStatus
    from ankieterm_blocks.runtime import ProjectRuntime
    from ankieterm_blocks.storage import ArtifactRepository, ExecutionRepository

    library, projects, editor, validator = _workspace(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["clustering"]
    project = _remove_report_inputs(projects, editor, project_id)
    plan = build_report_setup_plan(project, "cl_report", validator, report_type="clustering")
    editor.connect_many(project_id, [item.connection for item in plan.suggestions])

    artifacts = ArtifactRepository(projects)
    executions = ExecutionRepository(projects)
    runtime = ProjectRuntime(library, projects, artifacts, executions)
    execution = runtime.run(project_id, mode=ExecutionMode.ALL)
    assert execution.status == RuntimeStatus.READY, execution.error
    report_artifact = artifacts.latest_for_port(project_id, "cl_report", "report")
    assert report_artifact is not None
    report_path = projects.project_dir(project_id) / report_artifact.path
    assert report_path.is_file()
    html = report_path.read_text(encoding="utf-8", errors="replace")
    assert "Klaster" in html or "cluster" in html.casefold()
