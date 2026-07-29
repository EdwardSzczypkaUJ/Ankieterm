from __future__ import annotations

from pathlib import Path

from ankieterm_blocks.graph import GraphEditorService
from ankieterm_blocks.models import Connection, ProjectGraph, VersionMode
from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository

ROOT = Path(__file__).resolve().parents[1]


def _workspace(tmp_path: Path):
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    project = ProjectGraph(name="Manual connection test")
    projects.create(project)
    return library, projects, GraphEditorService(library, projects), project.project_id


def test_unconfigured_data_source_can_be_connected_to_grouping_before_execution(tmp_path: Path) -> None:
    """Graph design must not depend on the source already having a file."""

    _library, _projects, editor, project_id = _workspace(tmp_path)
    _project, _source_definition, source_id = editor.create_definition_and_add_instance(
        project_id,
        implementation="data_source",
        name="Data source",
    )
    _project, _grouping_definition, grouping_id = editor.create_definition_and_add_instance(
        project_id,
        implementation="grouping",
        name="Record grouping",
    )

    saved = editor.connect(
        project_id,
        Connection(
            source_instance_id=source_id,
            source_port="dataset",
            target_instance_id=grouping_id,
            target_port="dataset",
            version_mode=VersionMode.LATEST,
        ),
    )

    assert any(
        item.source_instance_id == source_id
        and item.source_port == "dataset"
        and item.target_instance_id == grouping_id
        and item.target_port == "dataset"
        for item in saved.connections
    )


def test_input_binding_and_output_binding_use_the_same_canonical_edge(tmp_path: Path) -> None:
    _library, _projects, editor, project_id = _workspace(tmp_path)
    _project, _source_definition, source_id = editor.create_definition_and_add_instance(
        project_id,
        implementation="data_source",
        name="Data source",
    )
    _project, _grouping_definition, grouping_id = editor.create_definition_and_add_instance(
        project_id,
        implementation="grouping",
        name="Record grouping",
    )
    connection = Connection(
        source_instance_id=source_id,
        source_port="dataset",
        target_instance_id=grouping_id,
        target_port="dataset",
        version_mode=VersionMode.LATEST,
    )

    first = editor.bind_input(project_id, connection)
    second = editor.bind_input(project_id, connection)

    assert len(first.connections) == 1
    assert len(second.connections) == 1
    assert second.connections[0].connection_id == first.connections[0].connection_id


def test_multiple_input_port_accepts_several_sources_in_one_atomic_revision(tmp_path: Path) -> None:
    _library, _projects, editor, project_id = _workspace(tmp_path)
    _project, _definition_a, source_a = editor.create_definition_and_add_instance(
        project_id,
        implementation="data_source",
        name="Source A",
    )
    _project, _definition_b, source_b = editor.create_definition_and_add_instance(
        project_id,
        implementation="data_source",
        name="Source B",
    )
    before, _join_definition, join_id = editor.create_definition_and_add_instance(
        project_id,
        implementation="join",
        name="Join",
    )

    saved = editor.bind_inputs(
        project_id,
        [
            Connection(
                source_instance_id=source_a,
                source_port="dataset",
                target_instance_id=join_id,
                target_port="datasets",
                version_mode=VersionMode.LATEST,
            ),
            Connection(
                source_instance_id=source_b,
                source_port="dataset",
                target_instance_id=join_id,
                target_port="datasets",
                version_mode=VersionMode.LATEST,
            ),
        ],
    )

    assert saved.graph_revision == before.graph_revision + 1
    bindings = [
        item
        for item in saved.connections
        if item.target_instance_id == join_id and item.target_port == "datasets"
    ]
    assert {item.source_instance_id for item in bindings} == {source_a, source_b}


def test_one_output_can_fan_out_to_several_inputs_in_one_atomic_revision(tmp_path: Path) -> None:
    _library, _projects, editor, project_id = _workspace(tmp_path)
    _project, _source_definition, source_id = editor.create_definition_and_add_instance(
        project_id,
        implementation="data_source",
        name="Source",
    )
    _project, _grouping_definition, grouping_id = editor.create_definition_and_add_instance(
        project_id,
        implementation="grouping",
        name="Grouping",
    )
    before, _chart_definition, chart_id = editor.create_definition_and_add_instance(
        project_id,
        implementation="chart",
        name="Chart",
    )

    saved = editor.bind_inputs(
        project_id,
        [
            Connection(
                source_instance_id=source_id,
                source_port="dataset",
                target_instance_id=grouping_id,
                target_port="dataset",
                version_mode=VersionMode.LATEST,
            ),
            Connection(
                source_instance_id=source_id,
                source_port="dataset",
                target_instance_id=chart_id,
                target_port="dataset",
                version_mode=VersionMode.LATEST,
            ),
        ],
    )

    assert saved.graph_revision == before.graph_revision + 1
    outgoing = [
        item
        for item in saved.connections
        if item.source_instance_id == source_id and item.source_port == "dataset"
    ]
    assert {(item.target_instance_id, item.target_port) for item in outgoing} == {
        (grouping_id, "dataset"),
        (chart_id, "dataset"),
    }


def test_project_connection_ui_is_split_into_independent_input_and_output_flows() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    connection_editor = source[
        source.index("    def _connection_widget_value(") : source.index(
            "    def _render_remove_block_editor("
        )
    ]

    assert "def _render_project_input_connection_editor" in connection_editor
    assert "def _render_project_output_connection_editor" in connection_editor
    assert "Connect an input" in connection_editor
    assert "Connect an output" in connection_editor
    assert "Upstream outputs" in connection_editor
    assert "Downstream inputs" in connection_editor
    assert "st.multiselect" in connection_editor
    assert "bind_inputs" in connection_editor
    assert "include_unconfigured=True" in connection_editor
    assert "_source_instance_is_configured(source_instance" not in connection_editor
    assert "disabled=connection is None" not in connection_editor


def test_selected_block_connection_tab_has_separate_input_and_output_panels() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    manager = source[
        source.index("    def _render_instance_connection_manager(") : source.index(
            "    def _render_dataset_binding_selector("
        )
    ]

    assert "Input connections" in manager
    assert "Output connections" in manager
    assert "All connections for this block" in manager
    assert "Quick connection" not in manager
    lowered = manager.lower()
    assert "choose only the compatible upstream output" in lowered
    assert "choose only the compatible downstream input" in lowered


def test_connection_buttons_validate_selection_instead_of_remaining_disabled() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")

    assert "disabled=choice == placeholder" not in source
    assert "disabled=selected_source == placeholder" not in source
    assert "Choose at least one upstream output before connecting this input." in source
    assert "Choose at least one downstream input before connecting this output." in source


def test_toolbar_exposes_input_and_output_connection_actions_separately() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    editor = source[
        source.index("    def _render_project_structure_editor(") : source.index(
            "    def _latest_form_publications("
        )
    ]

    assert '"connect_input"' in editor
    assert '"connect_output"' in editor
    assert "structure-connect-input" in editor
    assert "structure-connect-output" in editor
    assert "Connections are edited from one side at a time" in editor
    assert "Connect compatible typed output and input ports" not in editor


def test_add_block_wizard_selects_output_and_input_ports_separately() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    palette = source[
        source.index("    def _render_palette(") : source.index(
            "    def _connection_widget_value("
        )
    ]

    assert "Output of the selected block" in palette
    assert "Input of the new block" in palette
    assert "Output of the new block" in palette
    assert "Input of the selected block" in palette
    assert "Compatible ports" not in palette
