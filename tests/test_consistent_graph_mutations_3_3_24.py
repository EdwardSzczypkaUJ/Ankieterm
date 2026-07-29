from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from ankieterm_blocks.graph import GraphEditorService, GraphExporter, SelectionCoordinator
from ankieterm_blocks.models import Connection, GraphViewState, NodeViewState, ProjectGraph
from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository

ROOT = Path(__file__).resolve().parents[1]


class DictState:
    def __init__(self) -> None:
        self.values: dict[str, Any] = {}

    def get(self, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self.values[key] = value


def _workspace(tmp_path: Path):
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    project = ProjectGraph(name="Mutation consistency")
    projects.create(project)
    editor = GraphEditorService(library, projects)
    return library, projects, editor, project.project_id


def _three_sources(tmp_path: Path):
    library, projects, editor, project_id = _workspace(tmp_path)
    project, _definition_a, a_id = editor.create_definition_and_add_instance(
        project_id, implementation="data_source", name="Source A"
    )
    project, _definition_b, b_id = editor.create_definition_and_add_instance(
        project_id, implementation="data_source", name="Demo CRM"
    )
    project, _definition_c, c_id = editor.create_definition_and_add_instance(
        project_id, implementation="data_source", name="Source C"
    )
    return library, projects, editor, project, a_id, b_id, c_id


def test_remove_is_fenced_to_reviewed_revision_and_cannot_delete_another_block(tmp_path: Path) -> None:
    _library, projects, editor, project, a_id, crm_id, c_id = _three_sources(tmp_path)
    reviewed_revision = project.graph_revision

    # Simulate a delayed Streamlit confirmation: another structural callback
    # changes the project after CRM was selected for removal.
    changed, _definition, added_id = editor.create_definition_and_add_instance(
        project.project_id, implementation="filter", name="Later filter"
    )
    assert changed.graph_revision > reviewed_revision

    with pytest.raises(RuntimeError, match="Project changed after the removal request"):
        editor.remove_instance(
            project.project_id,
            crm_id,
            expected_revision=reviewed_revision,
        )

    persisted = projects.get(project.project_id)
    assert persisted is not None
    assert {a_id, crm_id, c_id, added_id}.issubset(persisted.instances)


def test_remove_persists_exact_target_and_removes_only_incident_edges(tmp_path: Path) -> None:
    _library, projects, editor, project, a_id, crm_id, c_id = _three_sources(tmp_path)
    project, _join_definition, join_id = editor.create_definition_and_add_instance(
        project.project_id, implementation="join", name="Join"
    )
    project, _model_definition, model_id = editor.create_definition_and_add_instance(
        project.project_id, implementation="data_model", name="Model"
    )
    project = editor.connect(
        project.project_id,
        Connection(
            source_instance_id=a_id,
            source_port="dataset",
            target_instance_id=join_id,
            target_port="datasets",
        ),
    )
    project = editor.connect(
        project.project_id,
        Connection(
            source_instance_id=crm_id,
            source_port="dataset",
            target_instance_id=join_id,
            target_port="datasets",
        ),
    )
    project = editor.connect(
        project.project_id,
        Connection(
            source_instance_id=join_id,
            source_port="dataset",
            target_instance_id=model_id,
            target_port="dataset",
        ),
    )

    saved = editor.remove_instance(
        project.project_id,
        crm_id,
        expected_revision=project.graph_revision,
    )

    assert crm_id not in saved.instances
    assert a_id in saved.instances
    assert c_id in saved.instances
    assert join_id in saved.instances
    assert model_id in saved.instances
    assert not any(
        edge.source_instance_id == crm_id or edge.target_instance_id == crm_id
        for edge in saved.connections
    )
    assert any(
        edge.source_instance_id == a_id and edge.target_instance_id == join_id
        for edge in saved.connections
    )
    persisted = projects.get(project.project_id)
    assert persisted is not None
    assert persisted.model_dump(mode="json") == saved.model_dump(mode="json")


def test_reconcile_view_prunes_deleted_nodes_and_restores_missing_nodes(tmp_path: Path) -> None:
    library, _projects, _editor, project, a_id, crm_id, c_id = _three_sources(tmp_path)
    stale_view = GraphViewState(
        project_id=project.project_id,
        graph_revision=project.graph_revision - 1,
        nodes={
            a_id: NodeViewState(x=10, y=20),
            "already-deleted": NodeViewState(x=999, y=999),
            # crm_id and c_id are deliberately missing.
        },
    )

    reconciled, changed = GraphExporter(library).reconcile_view(project, stale_view)

    assert changed is True
    assert set(reconciled.nodes) == set(project.instances)
    assert reconciled.nodes[a_id].x == 10
    assert crm_id in reconciled.nodes
    assert c_id in reconciled.nodes
    assert "already-deleted" not in reconciled.nodes
    assert reconciled.graph_revision == project.graph_revision


def test_selection_forgets_only_the_removed_node() -> None:
    state = DictState()
    selection = SelectionCoordinator(state)
    selection.select(
        project_id="project-a",
        node_id="crm",
        graph_revision=4,
        view_revision=2,
        source="tree",
    )
    selection.select(
        project_id="project-b",
        node_id="other",
        graph_revision=1,
        view_revision=1,
        source="tree",
    )

    selection.forget_node("project-a", "crm")

    assert selection.remembered_node("project-a") is None
    assert selection.remembered_node("project-b") == "other"
    # The current global token belongs to project-b and must stay untouched.
    assert selection.token() is not None
    assert selection.token().project_id == "project-b"
    assert selection.token().node_id == "other"


def test_project_editor_pins_remove_target_and_reloads_canonical_graph() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    removal = source[
        source.index("    def _render_remove_block_editor(") : source.index(
            "    def _render_project_structure_editor("
        )
    ]

    assert "_pin_remove_request" in source
    assert "blocks.pending_remove::" in source
    assert 'expected_revision=request_revision' in removal
    assert "self.projects.get(project.project_id)" in removal
    assert "self._reconcile_project_view(persisted, view, persist=True)" in removal
    assert "self._clear_project_structure_widget_state(project.project_id)" in removal
    assert "Removal did not persist" in removal


def test_data_source_and_join_are_available_without_prior_manual_definition() -> None:
    panel = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    graph = (ROOT / "ankieterm_blocks" / "graph.py").read_text(encoding="utf-8")

    assert "Create a new block from scratch" in panel
    assert "create_definition_and_add_instance" in panel
    assert "Add without a connection" in panel
    assert "Data Model works on one already assembled dataset" in panel
    assert "Insert a Data Join before this Data Model" in panel
    assert "Create and connect a new Data Source" in panel
    assert "def insert_join_before_instance" in graph
