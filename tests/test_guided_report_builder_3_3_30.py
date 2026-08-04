from __future__ import annotations

import shutil
from pathlib import Path

from ankieterm_blocks.graph import GraphEditorService, GraphValidator
from ankieterm_blocks.report_connections import build_report_setup_plan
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


def test_release_version_is_current() -> None:
    from ankieterm_blocks.version import BLOCK_PLATFORM_VERSION

    assert BLOCK_PLATFORM_VERSION == "3.3.55"


def test_report_type_is_rendered_before_report_content_tabs() -> None:
    source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    start = source.index("def _report_editor")
    end = source.index("def _export_editor", start)
    report = source[start:end]

    assert report.index("render_report_type_setup") < report.index("general_tab, sections_tab")
    assert "report_type_pre_rendered" in report


def test_one_guided_report_assistant_and_one_detailed_fallback_are_present() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")

    assert "def _render_guided_report_setup" in source
    assert "Connect selected recommended inputs" in source
    assert "Create Chart and connect it to the Report" in source
    assert "Detailed Report inputs and manual connections" in source
    assert "def _render_instance_connection_manager" in source
    # The older second wizard was removed so users do not see the same setup twice.
    assert "Guided report setup - connect inputs in three steps" not in source
    assert "Connect recommended inputs automatically" not in source
    assert "def _report_connection_score" not in source
    assert "def _recommended_report_connections" not in source


def test_ports_tab_exposes_separate_input_and_output_connection_editors() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")

    assert "Input connections" in source
    assert "Output connections" in source
    assert "Compatible upstream output" in source
    assert "Compatible downstream inputs" in source
    assert "Quick connection" not in source
    assert "self.editor.bind_input" in source
    assert "self.editor.bind_inputs" in source


def test_layout_and_buttons_are_readable() -> None:
    panel = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    editor = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")

    assert "tree_ratio = [0.58, 2.42] if use_dialog else [0.52, 2.48]" in panel
    assert 'tree_col, detail_col = st.columns([0.52, 2.28], gap="large")' in panel
    assert '("fillna", "Fill missing"' in editor
    assert 'quick_columns = st.columns(2, gap="medium")' in editor


def test_clustering_report_plan_recommends_grouping_chart_and_model(tmp_path: Path) -> None:
    library, projects, editor, validator = _workspace(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["clustering"]
    project = projects.get(project_id)
    assert project is not None
    for connection in list(project.connections):
        if connection.target_instance_id == "cl_report":
            editor.disconnect(project_id, connection.connection_id)
    project = projects.get(project_id)
    assert project is not None

    plan = build_report_setup_plan(project, "cl_report", validator, report_type="clustering")
    signatures = {
        (item.connection.source_instance_id, item.connection.source_port, item.connection.target_port)
        for item in plan.suggestions
    }
    assert ("cl_group", "grouped_dataset", "datasets") in signatures
    assert ("cl_chart", "chart", "charts") in signatures
    assert ("cl_group", "model", "models") in signatures
    assert not plan.ready_to_run

    saved = editor.connect_many(project_id, [item.connection for item in plan.suggestions])
    assert any(
        item.source_instance_id == "cl_group"
        and item.source_port == "grouped_dataset"
        and item.target_instance_id == "cl_report"
        and item.target_port == "datasets"
        for item in saved.connections
    )


def test_create_chart_for_report_builds_normal_reusable_block_and_runnable_edges(tmp_path: Path) -> None:
    from ankieterm_blocks.models import ExecutionMode, RuntimeStatus
    from ankieterm_blocks.runtime import ProjectRuntime
    from ankieterm_blocks.storage import ArtifactRepository, ExecutionRepository

    library, projects, editor, _validator = _workspace(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["clustering"]
    project = projects.get(project_id)
    assert project is not None
    project = editor.remove_instance(project_id, "cl_chart")
    before_revision = project.graph_revision

    saved, definition, chart_instance_id = editor.create_chart_for_report(
        project_id,
        report_instance_id="cl_report",
        dataset_source_instance_id="cl_group",
        dataset_source_port="grouped_dataset",
        name="Tutorial report dashboard",
    )

    assert saved.graph_revision == before_revision + 1
    assert chart_instance_id in saved.instances
    assert definition.implementation == "chart"
    assert definition.metadata.get("created_by_report_wizard") is True
    assert any(
        item.source_instance_id == "cl_group"
        and item.source_port == "grouped_dataset"
        and item.target_instance_id == chart_instance_id
        and item.target_port == "dataset"
        for item in saved.connections
    )
    assert any(
        item.source_instance_id == chart_instance_id
        and item.source_port == "chart"
        and item.target_instance_id == "cl_report"
        and item.target_port == "charts"
        for item in saved.connections
    )

    runtime = ProjectRuntime(
        library,
        projects,
        ArtifactRepository(projects),
        ExecutionRepository(projects),
    )
    execution = runtime.run(project_id, mode=ExecutionMode.ALL)
    assert execution.status == RuntimeStatus.READY, execution.error


def test_guided_report_plan_does_not_offer_an_already_connected_edge(tmp_path: Path) -> None:
    _library, projects, _editor, validator = _workspace(tmp_path)
    project = projects.get(SAMPLE_PROJECT_IDS["clustering"])
    assert project is not None

    plan = build_report_setup_plan(project, "cl_report", validator, report_type="clustering")
    existing = {
        (item.source_instance_id, item.source_port, item.target_port)
        for item in project.connections
        if item.target_instance_id == "cl_report"
    }
    suggested = {
        (
            item.connection.source_instance_id,
            item.connection.source_port,
            item.connection.target_port,
        )
        for item in plan.suggestions
    }
    assert existing.isdisjoint(suggested)
    assert plan.ready_to_run is True
