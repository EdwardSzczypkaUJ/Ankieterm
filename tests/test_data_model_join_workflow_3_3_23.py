from __future__ import annotations

from pathlib import Path

from ankieterm_blocks.editor_support import profile_for
from ankieterm_blocks.graph import GraphEditorService
from ankieterm_blocks.models import ProjectGraph
from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository

ROOT = Path(__file__).resolve().parents[1]


def _workspace(tmp_path: Path):
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    project = ProjectGraph(name="Data composition test")
    projects.create(project)
    return library, projects, GraphEditorService(library, projects), project.project_id


def test_data_model_and_join_have_distinct_typed_contracts() -> None:
    model = profile_for("data_model")
    join = profile_for("join")

    assert len(model["input_ports"]) == 1
    assert model["input_ports"][0].name == "dataset"
    assert model["input_ports"][0].multiple is False
    assert {port.name for port in model["output_ports"]} == {"dataset", "schema"}

    assert len(join["input_ports"]) == 1
    assert join["input_ports"][0].name == "datasets"
    assert join["input_ports"][0].multiple is True
    assert join["output_ports"][0].name == "dataset"
    assert "multiple sources" in str(model["description"]).lower()


def test_insert_join_before_data_model_preserves_existing_source(tmp_path: Path) -> None:
    library, projects, editor, project_id = _workspace(tmp_path)

    project, _source_definition, source_id = editor.create_definition_and_add_instance(
        project_id,
        implementation="data_source",
        name="Customers CSV",
    )
    project, _model_definition, model_id = editor.create_definition_and_add_instance(
        project_id,
        implementation="data_model",
        name="Customer schema",
        selected_instance_id=source_id,
        direction="after",
        source_port="dataset",
        target_port="dataset",
    )

    saved, join_definition, join_id = editor.insert_join_before_instance(
        project_id,
        target_instance_id=model_id,
        target_port="dataset",
        name="Customers + CRM",
    )

    assert join_definition.implementation == "join"
    assert join_id in saved.instances
    assert any(
        connection.source_instance_id == source_id
        and connection.source_port == "dataset"
        and connection.target_instance_id == join_id
        and connection.target_port == "datasets"
        for connection in saved.connections
    )
    assert any(
        connection.source_instance_id == join_id
        and connection.source_port == "dataset"
        and connection.target_instance_id == model_id
        and connection.target_port == "dataset"
        for connection in saved.connections
    )
    assert not any(
        connection.source_instance_id == source_id
        and connection.target_instance_id == model_id
        for connection in saved.connections
    )
    assert library.get(join_definition.definition_id, version=1) is not None


def test_insert_join_before_unconnected_data_model(tmp_path: Path) -> None:
    _library, projects, editor, project_id = _workspace(tmp_path)

    _project, _model_definition, model_id = editor.create_definition_and_add_instance(
        project_id,
        implementation="data_model",
        name="Combined schema",
    )
    saved, _join_definition, join_id = editor.insert_join_before_instance(
        project_id,
        target_instance_id=model_id,
    )

    assert any(
        connection.source_instance_id == join_id
        and connection.target_instance_id == model_id
        and connection.source_port == "dataset"
        and connection.target_port == "dataset"
        for connection in saved.connections
    )
    assert not any(
        connection.target_instance_id == join_id and connection.target_port == "datasets"
        for connection in saved.connections
    )


def test_new_sources_can_be_connected_to_join_multiple_input(tmp_path: Path) -> None:
    _library, projects, editor, project_id = _workspace(tmp_path)

    _project, _join_definition, join_id = editor.create_definition_and_add_instance(
        project_id,
        implementation="join",
        name="Data Join",
    )
    project, _source_a_definition, source_a = editor.create_definition_and_add_instance(
        project_id,
        implementation="data_source",
        name="Source A",
        selected_instance_id=join_id,
        direction="before",
        source_port="dataset",
        target_port="datasets",
    )
    project, _source_b_definition, source_b = editor.create_definition_and_add_instance(
        project_id,
        implementation="data_source",
        name="Source B",
        selected_instance_id=join_id,
        direction="before",
        source_port="dataset",
        target_port="datasets",
    )

    join_inputs = [
        connection
        for connection in project.connections
        if connection.target_instance_id == join_id and connection.target_port == "datasets"
    ]
    assert {connection.source_instance_id for connection in join_inputs} == {source_a, source_b}
    assert len(join_inputs) == 2


def test_project_editor_explains_data_model_vs_join_and_exposes_shortcuts() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    friendly = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")

    assert "Data Model works on one already assembled dataset" in source
    assert "Insert a Data Join before this Data Model" in source
    assert "insert_join_before_instance" in source
    assert "Create and connect a new Data Source" in source
    assert "Data Source A ─┐" in source

    assert "Data Model describes and validates one already assembled dataset" in friendly
    assert "it does not join multiple sources" in friendly
