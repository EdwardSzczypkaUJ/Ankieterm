from __future__ import annotations

from pathlib import Path

from ankieterm_blocks.graph import GraphEditorService
from ankieterm_blocks.models import (
    Artifact,
    ArtifactVisibility,
    BlockDefinition,
    BlockInstance,
    DefinitionStatus,
    PortSpec,
    ProjectGraph,
    ProjectVisibility,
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


def _workspace(tmp_path: Path):
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    artifacts = ArtifactRepository(projects)
    executions = ExecutionRepository(projects)
    manager = ProjectManager(library, projects, artifacts, executions)
    editor = GraphEditorService(library, projects)
    return paths, library, projects, artifacts, manager, editor


def _published_report_definition(library: LibraryRepository) -> BlockDefinition:
    draft = library.create(
        BlockDefinition(
            definition_id="def_report_publication_test",
            block_type="report",
            category="reports",
            name="Publication test report",
            implementation="passthrough",
            output_ports=[PortSpec(name="report", artifact_type="report")],
            default_config={},
        )
    )
    return library.publish(draft.definition_id, change_note="Initial publication")


def _ready_project(
    projects: ProjectRepository,
    definition: BlockDefinition,
) -> ProjectGraph:
    instance = BlockInstance(
        instance_id="instance_report",
        definition_id=definition.definition_id,
        name="Report",
        version_mode=VersionMode.PINNED,
        definition_version=definition.version,
        resolved_version=definition.version,
        status=RuntimeStatus.READY,
    )
    project = ProjectGraph(
        project_id="project_publication_test",
        name="Publication test",
        status=RuntimeStatus.READY,
        instances={instance.instance_id: instance},
    )
    return projects.create(project)


def _save_report_artifact(
    projects: ProjectRepository,
    artifacts: ArtifactRepository,
    definition: BlockDefinition,
) -> Artifact:
    payload = projects.project_dir("project_publication_test") / "artifacts" / "payloads" / "report.html"
    payload.parent.mkdir(parents=True, exist_ok=True)
    payload.write_text("<html><body>published report</body></html>", encoding="utf-8")
    artifact = Artifact(
        artifact_id="artifact_report_v1",
        artifact_type="report",
        project_id="project_publication_test",
        instance_id="instance_report",
        definition_id=definition.definition_id,
        definition_version=definition.version,
        execution_id="run_publication",
        output_port="report",
        artifact_version=1,
        name="Publication report",
        path=str(payload.relative_to(projects.project_dir("project_publication_test"))),
        mime_type="text/html",
        fingerprint="fingerprint-report-v1",
    )
    return artifacts.save(artifact)


def test_old_project_payload_gets_publication_defaults() -> None:
    project = ProjectGraph.model_validate({"name": "Legacy project"})
    assert project.publication_status == DefinitionStatus.DRAFT
    assert project.visibility == ProjectVisibility.PRIVATE
    assert project.release_revision == 0


def test_publish_project_creates_immutable_revision_and_copies_report(tmp_path: Path) -> None:
    paths, library, projects, artifacts, manager, editor = _workspace(tmp_path)
    definition = _published_report_definition(library)
    project = _ready_project(projects, definition)
    artifact = _save_report_artifact(projects, artifacts, definition)

    project = editor.publish_output(
        project.project_id,
        instance_id="instance_report",
        port="report",
        name="Published report",
        description="Stable public report",
        visibility=ArtifactVisibility.PUBLIC,
        version_mode=VersionMode.PINNED,
        artifact_id=artifact.artifact_id,
        artifact_version=artifact.artifact_version,
        published_by="Edward Szczypka",
        release_note="First report publication",
    )
    project.status = RuntimeStatus.READY
    project.instances["instance_report"].status = RuntimeStatus.READY
    project = projects.save(project, expected_revision=project.graph_revision, increment_revision=False)

    saved, release = manager.publish_project(
        project.project_id,
        visibility=ProjectVisibility.PUBLIC,
        label="1.0",
        note="First public project revision",
        published_by="Edward Szczypka",
        require_ready=True,
    )

    assert saved.publication_status == DefinitionStatus.PUBLISHED
    assert saved.visibility == ProjectVisibility.PUBLIC
    assert saved.release_revision == 1
    assert saved.release_label == "1.0"
    assert saved.published_graph_revision == project.graph_revision
    assert release.revision == 1
    assert release.project_snapshot["publication_status"] == "PUBLISHED"
    assert len(release.artifact_manifest) == 1
    published_path = release.artifact_manifest[0]["published_path"]
    assert published_path
    assert (projects.project_dir(project.project_id) / published_path).is_file()
    assert projects.get_release(project.project_id, 1) == release

    # A graph mutation creates a draft but does not alter immutable r1.
    changed = editor.update_instance(project.project_id, "instance_report", name="Edited report after release")
    assert changed.publication_status == DefinitionStatus.DRAFT
    assert changed.release_revision == 1
    assert projects.get_release(project.project_id, 1).project_snapshot["instances"]["instance_report"]["name"] == "Report"


def test_project_release_numbers_increment_and_restore_as_draft(tmp_path: Path) -> None:
    _, library, projects, artifacts, manager, editor = _workspace(tmp_path)
    definition = _published_report_definition(library)
    project = _ready_project(projects, definition)
    project, r1 = manager.publish_project(
        project.project_id,
        visibility=ProjectVisibility.INTERNAL,
        label="r1",
        require_ready=True,
    )
    project = manager.mark_project_draft(project.project_id, reason="Prepare r2")
    project.status = RuntimeStatus.READY
    project = projects.save(project, expected_revision=project.graph_revision, increment_revision=False)
    project, r2 = manager.publish_project(
        project.project_id,
        visibility=ProjectVisibility.INTERNAL,
        label="r2",
        require_ready=True,
    )
    assert (r1.revision, r2.revision) == (1, 2)
    assert [item.revision for item in projects.list_releases(project.project_id)] == [2, 1]

    restored = manager.restore_release_as_draft(project.project_id, 1)
    assert restored.publication_status == DefinitionStatus.DRAFT
    assert restored.metadata["restored_from_release_revision"] == 1
    assert restored.graph_revision > project.graph_revision


def test_view_change_does_not_change_published_lifecycle(tmp_path: Path) -> None:
    _, library, projects, artifacts, manager, editor = _workspace(tmp_path)
    definition = _published_report_definition(library)
    project = _ready_project(projects, definition)
    project, _release = manager.publish_project(
        project.project_id,
        visibility=ProjectVisibility.INTERNAL,
        require_ready=True,
    )
    view = projects.get_view(project.project_id)
    assert view is not None
    view.viewport.x = 300
    projects.save_view(view, increment_revision=False)
    unchanged = projects.get(project.project_id)
    assert unchanged is not None
    assert unchanged.publication_status == DefinitionStatus.PUBLISHED
    assert unchanged.release_revision == 1


def test_output_publication_and_unpublish_are_explicit(tmp_path: Path) -> None:
    _, library, projects, artifacts, manager, editor = _workspace(tmp_path)
    definition = _published_report_definition(library)
    project = _ready_project(projects, definition)
    artifact = _save_report_artifact(projects, artifacts, definition)

    project = editor.publish_output(
        project.project_id,
        instance_id="instance_report",
        port="report",
        name="External report",
        visibility=ArtifactVisibility.PUBLIC,
        version_mode=VersionMode.PINNED,
        artifact_id=artifact.artifact_id,
        artifact_version=1,
    )
    output = next(iter(project.public_outputs.values()))
    assert output.publication_revision == 1
    assert output.visibility == ArtifactVisibility.PUBLIC
    assert "report" in project.instances["instance_report"].public_output_ports

    project = editor.publish_output(
        project.project_id,
        instance_id="instance_report",
        port="report",
        name="External report 2",
        visibility=ArtifactVisibility.PUBLIC,
        version_mode=VersionMode.PINNED,
        artifact_id=artifact.artifact_id,
        artifact_version=1,
        output_id=output.output_id,
    )
    assert project.public_outputs[output.output_id].publication_revision == 2

    project = editor.unpublish_output(project.project_id, output.output_id)
    assert not project.public_outputs
    assert "report" not in project.instances["instance_report"].public_output_ports


def test_project_workspace_and_instance_editor_expose_publication_ui() -> None:
    root = Path(__file__).resolve().parents[1]
    workspace_source = (root / "ui" / "panels" / "project_workspace_panel.py").read_text(encoding="utf-8")
    graph_source = (root / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    assert "Publication and revisions" in workspace_source
    assert "Publish project revision" in workspace_source
    assert "Restore this revision as a new draft" in workspace_source
    assert "Reusable block version" in graph_source
    assert "Publish definition draft" in graph_source
    assert "Publish report or block output" in graph_source
    assert "Exact artifact to publish" in graph_source
    assert "Unpublish" in graph_source


def test_block_definition_publication_creates_versions_and_next_draft(tmp_path: Path) -> None:
    _, library, projects, artifacts, manager, editor = _workspace(tmp_path)
    draft = library.create(
        BlockDefinition(
            definition_id="def_versioned_publication_test",
            block_type="chart",
            category="charts",
            name="Versioned chart",
            implementation="passthrough",
            output_ports=[PortSpec(name="chart", artifact_type="chart")],
            default_config={},
        )
    )
    v1 = library.publish(draft.definition_id, change_note="Initial version")
    assert v1.status == DefinitionStatus.PUBLISHED
    assert v1.version == 1
    next_draft = library.get_draft(draft.definition_id)
    assert next_draft is not None
    assert next_draft.status == DefinitionStatus.DRAFT
    assert next_draft.version == 2
    next_draft.description = "Second version"
    library.save_draft(next_draft)
    v2 = library.publish(draft.definition_id, change_note="Second version")
    assert v2.version == 2
    assert library.latest_published_version(draft.definition_id) == 2
    history = library.history(draft.definition_id)
    assert [item.version for item in history if item.status == DefinitionStatus.PUBLISHED] == [1, 2]


def test_pinned_output_stays_on_selected_artifact_and_latest_advances(tmp_path: Path) -> None:
    from ankieterm_blocks.runtime import ProjectRuntime

    _, library, projects, artifacts, manager, editor = _workspace(tmp_path)
    definition = _published_report_definition(library)
    project = _ready_project(projects, definition)
    old_artifact = _save_report_artifact(projects, artifacts, definition)
    project = editor.publish_output(
        project.project_id,
        instance_id="instance_report",
        port="report",
        name="Pinned report",
        version_mode=VersionMode.PINNED,
        artifact_id=old_artifact.artifact_id,
        artifact_version=old_artifact.artifact_version,
    )
    project = editor.publish_output(
        project.project_id,
        instance_id="instance_report",
        port="report",
        name="Latest report",
        version_mode=VersionMode.LATEST,
    )
    new_artifact = old_artifact.model_copy(deep=True)
    new_artifact.artifact_id = "artifact_report_v2"
    new_artifact.artifact_version = 2
    runtime = ProjectRuntime(library, projects, artifacts)
    runtime._update_public_outputs(project, [new_artifact])
    outputs = {item.name: item for item in project.public_outputs.values()}
    assert outputs["Pinned report"].artifact_id == old_artifact.artifact_id
    assert outputs["Pinned report"].artifact_version == 1
    assert outputs["Latest report"].artifact_id == new_artifact.artifact_id
    assert outputs["Latest report"].artifact_version == 2


def test_restore_published_revision_restores_saved_graph_view(tmp_path: Path) -> None:
    from ankieterm_blocks.models import GraphViewState, NodeViewState

    _, library, projects, artifacts, manager, editor = _workspace(tmp_path)
    definition = _published_report_definition(library)
    project = _ready_project(projects, definition)
    view = GraphViewState(
        project_id=project.project_id,
        graph_revision=project.graph_revision,
        nodes={"instance_report": NodeViewState(x=123, y=456, manual=True)},
    )
    projects.save_view(view)
    project, release = manager.publish_project(
        project.project_id,
        visibility=ProjectVisibility.INTERNAL,
        label="layout-1",
        require_ready=True,
    )
    changed_view = projects.get_view(project.project_id)
    assert changed_view is not None
    changed_view.nodes["instance_report"].x = 999
    changed_view.nodes["instance_report"].y = 888
    projects.save_view(changed_view)

    restored = manager.restore_release_as_draft(project.project_id, release.revision)
    restored_view = projects.get_view(project.project_id)
    assert restored.publication_status == DefinitionStatus.DRAFT
    assert restored_view is not None
    assert restored_view.graph_revision == restored.graph_revision
    assert restored_view.nodes["instance_report"].x == 123
    assert restored_view.nodes["instance_report"].y == 456
    assert restored_view.nodes["instance_report"].manual is True


def test_published_revision_bundle_contains_snapshots_and_assets(tmp_path: Path) -> None:
    import io
    import zipfile

    _, library, projects, artifacts, manager, editor = _workspace(tmp_path)
    definition = _published_report_definition(library)
    project = _ready_project(projects, definition)
    artifact = _save_report_artifact(projects, artifacts, definition)
    project = editor.publish_output(
        project.project_id,
        instance_id="instance_report",
        port="report",
        name="Published report",
        version_mode=VersionMode.PINNED,
        artifact_id=artifact.artifact_id,
        artifact_version=artifact.artifact_version,
    )
    project.status = RuntimeStatus.READY
    project = projects.save(project, expected_revision=project.graph_revision, increment_revision=False)
    project, release = manager.publish_project(
        project.project_id,
        visibility=ProjectVisibility.PUBLIC,
        label="1.0",
        require_ready=True,
    )
    bundle = projects.build_release_bundle(project.project_id, release.revision)
    with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
        names = set(archive.namelist())
        assert {"release.json", "project.json", "view.json", "artifacts.json"}.issubset(names)
        assert any(name.startswith("assets/") and name.endswith(".html") for name in names)


def test_project_menu_exposes_publication_as_its_own_action() -> None:
    root = Path(__file__).resolve().parents[1]
    menu_source = (root / "core" / "sac_menu.py").read_text(encoding="utf-8")
    workspace_source = (root / "ui" / "panels" / "project_workspace_panel.py").read_text(encoding="utf-8")
    assert 'action("publication", "Publication and revisions"' in menu_source
    assert '"publication": _tr("Publication and revisions")' in workspace_source
    assert 'elif view_mode == "publication"' in workspace_source
    assert "Download published revision ZIP" in workspace_source
