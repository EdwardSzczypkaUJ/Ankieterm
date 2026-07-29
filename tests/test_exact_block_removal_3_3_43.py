from __future__ import annotations

from pathlib import Path

import pytest

from ankieterm_blocks.graph import GraphEditorService
from ankieterm_blocks.models import ProjectGraph
from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository

ROOT = Path(__file__).resolve().parents[1]


def _workspace(tmp_path: Path):
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    project = ProjectGraph(name="Exact removal")
    projects.create(project)
    editor = GraphEditorService(library, projects)
    return library, projects, editor, project.project_id


def test_remove_middle_block_never_removes_last_block(tmp_path: Path) -> None:
    _library, projects, editor, project_id = _workspace(tmp_path)
    ids: list[str] = []
    definitions: dict[str, str] = {}
    project = projects.get(project_id)
    assert project is not None

    for index in range(5):
        project, definition, instance_id = editor.create_definition_and_add_instance(
            project_id,
            implementation="data_source",
            name=f"Source {index + 1}",
        )
        ids.append(instance_id)
        definitions[instance_id] = definition.definition_id

    reviewed_revision = project.graph_revision
    target_id = ids[2]
    last_id = ids[-1]
    saved = editor.remove_instance(
        project_id,
        target_id,
        expected_revision=reviewed_revision,
        expected_definition_id=definitions[target_id],
    )

    assert target_id not in saved.instances
    assert last_id in saved.instances
    assert set(saved.instances) == set(ids) - {target_id}
    persisted = projects.get(project_id)
    assert persisted is not None
    assert set(persisted.instances) == set(ids) - {target_id}


def test_remove_rejects_definition_identity_mismatch_without_mutation(tmp_path: Path) -> None:
    _library, projects, editor, project_id = _workspace(tmp_path)
    project, definition, target_id = editor.create_definition_and_add_instance(
        project_id,
        implementation="data_source",
        name="Selected source",
    )
    project, _other_definition, last_id = editor.create_definition_and_add_instance(
        project_id,
        implementation="data_source",
        name="Last source",
    )
    before_ids = set(project.instances)

    with pytest.raises(RuntimeError, match="Removal target identity changed"):
        editor.remove_instance(
            project_id,
            target_id,
            expected_revision=project.graph_revision,
            expected_definition_id="def_not_the_selected_block",
        )

    persisted = projects.get(project_id)
    assert persisted is not None
    assert set(persisted.instances) == before_ids
    assert target_id in persisted.instances
    assert last_id in persisted.instances
    assert definition.definition_id == persisted.instances[target_id].definition_id


def test_ui_never_infers_remove_target_from_current_first_or_last_item() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    removal = source[
        source.index("    def _render_remove_block_editor(") : source.index(
            "    def _render_project_structure_editor("
        )
    ]
    graph_events = source[
        source.index("    def _handle_graph_event(") : source.index(
            "    @staticmethod\n    def _project_node_depths"
        )
    ]

    assert "remove-editor-fallback" not in removal
    assert "No block is inferred automatically from the first or last tree item" in removal
    assert "selection_changed" in removal
    assert "identity_changed" in removal
    assert "expected_definition_id=" in removal
    assert "request_id" in removal
    assert graph_events.count("self._clear_remove_request(project.project_id)") >= 4


def test_remove_service_verifies_exact_post_removal_instance_set() -> None:
    source = (ROOT / "ankieterm_blocks" / "graph.py").read_text(encoding="utf-8")
    removal = source[source.index("    def remove_instance(") : source.index("    def connect(", source.index("    def remove_instance("))]

    assert "before_ids = set(original.instances)" in removal
    assert "expected_after_ids = before_ids - {instance_id}" in removal
    assert "actual_ids != expected_after_ids" in removal
    assert "a stale UI selection can never silently remove the last/first block" in removal
