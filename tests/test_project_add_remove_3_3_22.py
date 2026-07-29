from __future__ import annotations

import shutil
from pathlib import Path

from ankieterm_blocks.graph import GraphEditorService
from ankieterm_blocks.models import Connection, RuntimeStatus, VersionMode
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


def test_create_new_data_source_from_project_editor_without_existing_definition(tmp_path: Path) -> None:
    library, projects, editor = _workspace(tmp_path)
    project = projects.get(SAMPLE_PROJECT_IDS["ankieter"])
    assert project is not None
    before_definitions = {item.definition_id for item in library.list_definitions(include_drafts=True)}
    before_instances = set(project.instances)

    saved, published, added_id = editor.create_definition_and_add_instance(
        project.project_id,
        implementation="data_source",
        name="My new CSV source",
    )

    assert published.definition_id not in before_definitions
    assert published.version == 1
    assert published.implementation == "data_source"
    assert published.metadata["created_by_project_editor"] is True
    assert added_id in saved.instances
    assert added_id not in before_instances
    added = saved.instances[added_id]
    assert added.name == "My new CSV source"
    assert added.definition_id == published.definition_id
    assert added.version_mode == VersionMode.PINNED
    assert added.definition_version == 1
    assert not any(
        item.source_instance_id == added_id or item.target_instance_id == added_id
        for item in saved.connections
    )


def test_create_new_block_can_be_inserted_after_selected_block(tmp_path: Path) -> None:
    library, projects, editor = _workspace(tmp_path)
    project = projects.get(SAMPLE_PROJECT_IDS["ankieter"])
    assert project is not None
    selected_id = "ank_recipients"

    saved, published, added_id = editor.create_definition_and_add_instance(
        project.project_id,
        implementation="data_model",
        name="Inline data model",
        selected_instance_id=selected_id,
        direction="after",
        source_port="dataset",
        target_port="dataset",
    )

    assert library.get(published.definition_id, version=1) is not None
    assert any(
        item.source_instance_id == selected_id
        and item.source_port == "dataset"
        and item.target_instance_id == added_id
        and item.target_port == "dataset"
        for item in saved.connections
    )


def test_failed_connected_creation_rolls_back_automatic_definition(tmp_path: Path) -> None:
    library, projects, editor = _workspace(tmp_path)
    project = projects.get(SAMPLE_PROJECT_IDS["ankieter"])
    assert project is not None
    before = {item.definition_id for item in library.list_definitions(include_drafts=True)}

    try:
        editor.create_definition_and_add_instance(
            project.project_id,
            implementation="data_source",
            name="Invalid connected source",
            selected_instance_id="ank_source",
            direction="after",
            source_port="dataset",
            target_port="not_a_real_port",
        )
    except ValueError:
        pass
    else:  # pragma: no cover - defensive assertion
        raise AssertionError("Expected invalid connected insertion to fail")

    after = {item.definition_id for item in library.list_definitions(include_drafts=True)}
    assert after == before


def test_remove_instance_removes_edges_and_marks_only_downstream_stale(tmp_path: Path) -> None:
    _library, projects, editor = _workspace(tmp_path)
    project = projects.get(SAMPLE_PROJECT_IDS["crm_join"])
    assert project is not None

    # Use a simple local chain from the example.  Keep one unrelated node READY
    # so the regression catches the historical mark-all-stale behaviour.
    removable_id = "crm_source"
    project = editor.add_instance(
        project.project_id,
        definition_id="def_data_source_csv",
        name="Unrelated source",
        version_mode=VersionMode.PINNED,
    )
    unrelated = next(
        instance_id for instance_id, instance in project.instances.items()
        if instance.name == "Unrelated source"
    )
    outgoing_targets = {
        item.target_instance_id
        for item in project.connections
        if item.source_instance_id == removable_id
    }
    project.instances[unrelated].status = RuntimeStatus.READY
    for target in outgoing_targets:
        project.instances[target].status = RuntimeStatus.READY
    projects.save(project, expected_revision=project.graph_revision, increment_revision=False)

    saved = editor.remove_instance(project.project_id, removable_id)

    assert removable_id not in saved.instances
    assert not any(
        item.source_instance_id == removable_id or item.target_instance_id == removable_id
        for item in saved.connections
    )
    for target in outgoing_targets:
        if target in saved.instances:
            assert saved.instances[target].status == RuntimeStatus.STALE
    assert unrelated in saved.instances
    assert saved.instances[unrelated].status == RuntimeStatus.READY


def test_project_editor_ui_exposes_new_block_route_and_direct_removal() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    palette = source[
        source.index("    def _render_palette(") : source.index("    def _render_connection_fallback(")
    ]
    removal = source[
        source.index("    def _render_remove_block_editor(") : source.index(
            "    def _render_project_structure_editor("
        )
    ]

    assert "Create a new block from scratch" in palette
    assert "Use an existing block from the library" in palette
    assert "create_definition_and_add_instance" in palette
    assert "Add without a connection" in palette
    assert "Use the Block library to create" not in palette

    assert "Yes — remove" in removal
    assert "Cancel" in removal
    assert "Affected connections and downstream blocks" in removal
    assert "st.checkbox" not in removal
    assert "self.editor.remove_instance" in removal
