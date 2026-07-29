from __future__ import annotations

from pathlib import Path

from ankieterm_blocks.config_contracts import ReportConfig
from ankieterm_blocks.report_design import report_type_catalog, report_type_preset_key

ROOT = Path(__file__).resolve().parents[1]


def test_ports_and_connections_tab_contains_real_editing_controls() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")

    assert "def _render_instance_connection_manager" in source
    assert "def _render_instance_input_port_editor" in source
    assert "def _render_instance_output_port_editor" in source
    assert "self._render_instance_connection_manager(project, instance, definition)" in source
    assert "Compatible upstream output" in source
    assert "Compatible downstream inputs" in source
    assert "Replace input" in source
    assert "Connect output to selected inputs" in source
    assert "self.editor.bind_input" in source
    assert "self.editor.bind_inputs" in source
    assert "self.editor.disconnect" in source


def test_report_editor_exposes_high_level_report_type() -> None:
    source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")

    assert '_tr("Report type")' in source
    assert 'result["report_type"] = selected_report_type' in source
    assert "Selected report type" in source
    assert "report_type_preset_key" in source
    assert "Expected input: grouped dataset" in source


def test_report_type_contract_and_presets_are_strict_and_complete() -> None:
    keys = {item["key"] for item in report_type_catalog()}
    assert {
        "general",
        "clustering",
        "matching",
        "survey",
        "data_quality",
        "operational",
        "custom",
    }.issubset(keys)
    assert report_type_preset_key("clustering") == "clustering_segmentation"
    assert report_type_preset_key("matching") == "matching_similarity"
    assert ReportConfig(report_type="clustering").report_type == "clustering"


def _workspace(tmp_path: Path):
    import shutil

    from ankieterm_blocks.graph import GraphEditorService
    from ankieterm_blocks.samples import install_samples
    from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository

    shutil.copytree(
        ROOT / "examples" / "block_platform" / "data",
        tmp_path / "examples" / "block_platform" / "data",
        dirs_exist_ok=True,
    )
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    install_samples(library, projects)
    return projects, GraphEditorService(library, projects)


def test_connection_editor_actions_use_the_canonical_graph_backend(tmp_path: Path) -> None:
    from ankieterm_blocks.models import Connection, VersionMode
    from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS

    projects, editor = _workspace(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["clustering"]
    project = projects.get(project_id)
    assert project is not None

    chart_edge = next(
        item
        for item in project.connections
        if item.source_instance_id == "cl_chart"
        and item.source_port == "chart"
        and item.target_instance_id == "cl_report"
        and item.target_port == "charts"
    )
    removed = editor.disconnect(project_id, chart_edge.connection_id)
    assert all(item.connection_id != chart_edge.connection_id for item in removed.connections)

    restored = editor.connect(
        project_id,
        Connection(
            source_instance_id="cl_chart",
            source_port="chart",
            target_instance_id="cl_report",
            target_port="charts",
            version_mode=VersionMode.LATEST,
        ),
    )
    assert any(
        item.source_instance_id == "cl_chart"
        and item.target_instance_id == "cl_report"
        and item.target_port == "charts"
        for item in restored.connections
    )

    replaced = editor.bind_input(
        project_id,
        Connection(
            source_instance_id="cl_source",
            source_port="dataset",
            target_instance_id="cl_model",
            target_port="dataset",
            version_mode=VersionMode.LATEST,
        ),
    )
    model_inputs = [
        item
        for item in replaced.connections
        if item.target_instance_id == "cl_model" and item.target_port == "dataset"
    ]
    assert len(model_inputs) == 1
    assert model_inputs[0].source_instance_id == "cl_source"


def test_report_design_request_persists_selected_type() -> None:
    from ankieterm_blocks.report_design import ReportDesignRequest

    request = ReportDesignRequest(report_type="clustering")
    assert request.report_type == "clustering"
    source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    assert "report_type=current_report_type" in source
