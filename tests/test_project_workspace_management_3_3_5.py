from __future__ import annotations

import json
from pathlib import Path

import pytest

from ankieterm_blocks.models import (
    BlockDefinition,
    BlockInstance,
    PortSpec,
    ProjectGraph,
    RuntimeStatus,
    VersionMode,
)
from ankieterm_blocks.project_management import ProjectManager
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)

ROOT = Path(__file__).resolve().parents[1]


def _workspace(tmp_path: Path):
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    artifacts = ArtifactRepository(projects)
    executions = ExecutionRepository(projects)
    manager = ProjectManager(library, projects, artifacts, executions)
    return paths, library, projects, manager


def _published_source(library: LibraryRepository) -> BlockDefinition:
    draft = library.create(
        BlockDefinition(
            definition_id="def_test_source",
            block_type="data_source",
            category="data_sources",
            name="Test source",
            implementation="passthrough",
            default_config={"name": "test", "include_metadata": True},
            output_ports=[PortSpec(name="dataset", artifact_type="dataset")],
        )
    )
    assert draft.status.value == "DRAFT"
    return library.publish(draft.definition_id)


def _ready_project(projects: ProjectRepository, definition: BlockDefinition, *, project_id: str = "project_ready") -> ProjectGraph:
    instance = BlockInstance(
        instance_id="instance_source",
        definition_id=definition.definition_id,
        definition_version=definition.version,
        resolved_version=definition.version,
        version_mode=VersionMode.PINNED,
        name="Source",
        status=RuntimeStatus.READY,
    )
    project = ProjectGraph(
        project_id=project_id,
        name="Ready project",
        status=RuntimeStatus.READY,
        instances={instance.instance_id: instance},
        metadata={"workspace_role": "working"},
    )
    return projects.create(project)


def test_project_manager_lists_actual_projects_and_reports_health(tmp_path: Path) -> None:
    _paths, library, projects, manager = _workspace(tmp_path)
    definition = _published_source(library)
    ready = _ready_project(projects, definition)

    entries = manager.catalog()
    assert [entry.project.project_id for entry in entries] == [ready.project_id]
    assert entries[0].health.status == RuntimeStatus.READY
    assert entries[0].health.runnable is True
    assert entries[0].health.error_count == 0

    blank = manager.create_blank(name="Blank", description="No blocks")
    blank_entry = next(entry for entry in manager.catalog() if entry.project.project_id == blank.project_id)
    assert blank_entry.health.status == RuntimeStatus.DRAFT
    assert "does not contain any blocks" in " ".join(blank_entry.health.reasons)


def test_metadata_edit_does_not_change_graph_revision(tmp_path: Path) -> None:
    _paths, library, projects, manager = _workspace(tmp_path)
    definition = _published_source(library)
    project = _ready_project(projects, definition)
    before = project.graph_revision

    saved = manager.update_metadata(
        project.project_id,
        name="Renamed",
        description="Changed metadata only",
        tags=["one", "two", "one"],
        icon="📊",
    )
    assert saved.graph_revision == before
    assert saved.name == "Renamed"
    assert saved.tags == ["one", "two"]
    assert projects.get(project.project_id).graph_revision == before


def test_duplicate_resets_execution_state_but_preserves_graph(tmp_path: Path) -> None:
    _paths, library, projects, manager = _workspace(tmp_path)
    definition = _published_source(library)
    source = _ready_project(projects, definition)
    source.metadata.update({"sample": True, "ready_project": True})
    source.execution_history = ["run_old"]
    source.final_artifact_ids = ["artifact_old"]
    projects.save(source, expected_revision=source.graph_revision, increment_revision=False)

    clone = manager.duplicate(source.project_id, name="Working copy")
    assert clone.project_id != source.project_id
    assert clone.name == "Working copy"
    assert clone.status == RuntimeStatus.DRAFT
    assert clone.graph_revision == 0
    assert clone.execution_history == []
    assert clone.final_artifact_ids == []
    assert clone.metadata["sample"] is False
    assert clone.metadata["ready_project"] is False
    assert clone.metadata["cloned_from"] == source.project_id
    assert set(clone.instances) == set(source.instances)
    assert all(instance.status == RuntimeStatus.PENDING for instance in clone.instances.values())


def test_archive_restore_and_guarded_delete(tmp_path: Path) -> None:
    _paths, library, projects, manager = _workspace(tmp_path)
    definition = _published_source(library)
    source = _ready_project(projects, definition, project_id="source")
    dependent = manager.create_blank(name="Dependent")
    dependent.connections = []
    dependent.metadata["note"] = "dependency added below"
    # Cross-project dependency projection only needs the source_project_id.
    from ankieterm_blocks.models import Connection

    dependent.connections.append(
        Connection(
            source_instance_id="external",
            source_port="dataset",
            target_instance_id="missing",
            target_port="dataset",
            source_project_id=source.project_id,
            source_public_output_id="public",
        )
    )
    projects.save(dependent, expected_revision=dependent.graph_revision, increment_revision=False)

    archived = manager.archive(source.project_id)
    assert archived.status == RuntimeStatus.ARCHIVED
    with pytest.raises(ValueError, match="still used"):
        manager.delete_archived(source.project_id)

    projects.delete(dependent.project_id)
    manager.delete_archived(source.project_id)
    assert projects.get(source.project_id) is None

    restored_project = manager.create_blank(name="Restore me")
    manager.archive(restored_project.project_id)
    restored = manager.restore(restored_project.project_id)
    assert restored.status == RuntimeStatus.DRAFT


def test_export_import_creates_independent_working_copy(tmp_path: Path) -> None:
    _paths, library, projects, manager = _workspace(tmp_path)
    definition = _published_source(library)
    source = _ready_project(projects, definition)
    bundle = manager.export_json(source.project_id)
    raw = json.loads(bundle)
    assert raw["kind"] == "ankieterm_project_bundle"
    assert raw["project"]["project_id"] == source.project_id

    imported = manager.import_bundle(bundle, name="Imported")
    assert imported.project_id != source.project_id
    assert imported.name == "Imported"
    assert imported.status == RuntimeStatus.DRAFT
    assert imported.metadata["imported_from_project_id"] == source.project_id
    assert imported.execution_history == []


def test_layouts_use_one_project_workspace_instead_of_split_ready_template_pages() -> None:
    for layout_name in ("admin.json", "customer.json", "customer_restricted.json"):
        payload = json.loads((ROOT / "config" / "layouts" / layout_name).read_text(encoding="utf-8"))
        menu = payload.get("menu", payload)
        projects = next(item for item in menu if item.get("key") == "projects")
        keys = [child["key"] for child in projects["children"]]
        assert keys == ["projects.workspace", "projects.map"]
        workspace = projects["children"][0]
        assert workspace["panel"]["class"] == "ui.panels.project_workspace_panel.ProjectWorkspacePanel"
        assert "projects.ready" not in keys
        assert "projects.templates" not in keys


def test_workspace_source_routes_actual_project_to_full_width_embedded_graph_editor() -> None:
    source = (ROOT / "ui" / "panels" / "project_workspace_panel.py").read_text(encoding="utf-8")
    menu_source = (ROOT / "core" / "sac_menu.py").read_text(encoding="utf-8")
    graph_source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    assert "def _render_catalog" not in source
    assert "catalog_col" not in source
    assert "The project was selected in the left menu" in source
    assert "def _augment_projects" in menu_source
    assert '"selected_project_id": project.project_id' in menu_source
    assert '"route_mode": "project"' in menu_source
    assert "ProjectGraphPanel(" in source
    assert "selected_project_id=entry.project.project_id" in source
    assert "show_project_selector=False" in source
    assert "embedded=True" in source
    assert "self.requested_project_id" in graph_source
    assert "self.show_project_selector" in graph_source
