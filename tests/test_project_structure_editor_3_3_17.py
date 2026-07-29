from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from ankieterm_blocks.graph import GraphEditorService
from ankieterm_blocks.models import VersionMode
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
    return library, projects, GraphEditorService(library, projects)


def test_add_after_selected_is_atomic_and_creates_typed_connection(tmp_path: Path) -> None:
    _library, projects, editor = _workspace(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["ankieter"]
    before = projects.get(project_id)
    assert before is not None
    before_ids = set(before.instances)
    before_connections = len(before.connections)

    saved = editor.add_instance_connected(
        project_id,
        definition_id="def_filter",
        selected_instance_id="ank_values",
        direction="after",
        source_port="dataset",
        target_port="dataset",
        name="Dodatkowy filtr",
        version_mode=VersionMode.PINNED,
    )

    added_ids = set(saved.instances) - before_ids
    assert len(added_ids) == 1
    added_id = next(iter(added_ids))
    assert saved.instances[added_id].name == "Dodatkowy filtr"
    assert len(saved.connections) == before_connections + 1
    assert any(
        item.source_instance_id == "ank_values"
        and item.source_port == "dataset"
        and item.target_instance_id == added_id
        and item.target_port == "dataset"
        for item in saved.connections
    )


def test_add_before_selected_can_replace_single_input_in_one_revision(tmp_path: Path) -> None:
    _library, projects, editor = _workspace(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["clustering"]
    before = projects.get(project_id)
    assert before is not None
    before_ids = set(before.instances)
    old_revision = before.graph_revision
    assert any(
        item.target_instance_id == "cl_model" and item.target_port == "dataset"
        for item in before.connections
    )

    saved = editor.add_instance_connected(
        project_id,
        definition_id="def_data_source_csv",
        selected_instance_id="cl_model",
        direction="before",
        source_port="dataset",
        target_port="dataset",
        name="Alternatywne źródło",
        version_mode=VersionMode.PINNED,
        replace_target_input=True,
    )

    added_id = next(iter(set(saved.instances) - before_ids))
    bindings = [
        item
        for item in saved.connections
        if item.target_instance_id == "cl_model" and item.target_port == "dataset"
    ]
    assert len(bindings) == 1
    assert bindings[0].source_instance_id == added_id
    assert saved.graph_revision == old_revision + 1


def test_invalid_connected_insertion_does_not_leave_orphan_node(tmp_path: Path) -> None:
    _library, projects, editor = _workspace(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["clustering"]
    before = projects.get(project_id)
    assert before is not None
    before_ids = set(before.instances)
    revision = before.graph_revision

    with pytest.raises(ValueError, match="Incompatible|compatible|artifact type"):
        editor.add_instance_connected(
            project_id,
            definition_id="def_form_schema",
            selected_instance_id="cl_model",
            direction="before",
            source_port="form_schema",
            target_port="dataset",
            name="Niekompatybilny formularz",
            version_mode=VersionMode.PINNED,
            replace_target_input=True,
        )

    after = projects.get(project_id)
    assert after is not None
    assert set(after.instances) == before_ids
    assert after.graph_revision == revision


def test_project_editor_exposes_structure_operations_without_hidden_subview() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    frontend = (
        ROOT
        / "ankieterm_blocks"
        / "graph_component"
        / "frontend"
        / "build"
        / "index.html"
    ).read_text(encoding="utf-8")

    assert "def _render_project_structure_editor" in source
    assert "Project structure editor" in source
    assert "Select a project block, then add, edit, connect, duplicate or remove it" in source
    assert 'editor_presentation="dialog"' in source
    assert "Disconnect and remove block" in source
    assert "add_instance_connected" in source
    assert source.count("self._render_project_structure_editor(") >= 2
    assert "blocks.project_structure_action" in source
    assert "if current is not None:\n                action2.caption" not in source

    assert 'id="addBlock"' in frontend
    assert 'id="openConnections"' in frontend
    assert 'id="duplicateSelected"' in frontend
    assert 'id="removeSelected"' in frontend
    assert "value('open_add'" in frontend
    assert "value('open_connections'" in frontend
    assert "value('duplicate'" in frontend
    assert "value('remove_request'" in frontend
