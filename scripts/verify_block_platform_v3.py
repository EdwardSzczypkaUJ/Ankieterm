#!/usr/bin/env python3
"""Installation verifier for the current Ankieterm Block Platform release.

The verifier deliberately does not import Streamlit. It validates the native
configuration contracts, graph model, project workspace, generated examples
and executes all six
sample projects in an isolated workspace.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

import pandas as pd
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Imported after repository-root injection so the script works from any cwd.
from core.version import APP_VERSION  # noqa: E402

RELEASE_VERSION = str(APP_VERSION)

EXPECTED_TEST_RESPONSE_DATASETS = {
    "ankieter_training_test_responses_40.csv": {"rows": 40, "format": "csv"},
    "ankieter_training_test_responses_10.jsonl": {"rows": 10, "format": "jsonl"},
    "client_matching_test_profiles_24.csv": {"rows": 24, "format": "csv"},
    "client_matching_test_profiles_10.jsonl": {"rows": 10, "format": "jsonl"},
}


RUNTIME_SAMPLE_ALIASES = (
    "ankieter",
    "clustering",
    "pycaret",
    "crm_join",
    "client_matching",
    "client_matching_manual",
    "filter_tree",
)


EXPECTED_DATASETS = {
    "DANE_PRZYKLADOWE_V1.csv": {
        "rows": 140,
        "columns": 5,
        "sha256": "37b627581aab164ebf98c08ac1aee5708e02a23f45f6c4d44cb874d2774cf14b",
    },
    "DANE_PRZYKLADOWE_V2.csv": {
        "rows": 229,
        "columns": 5,
        "sha256": "9fb7d0b91c3601ccddb140101dfe7973484f6e25a0b378598ed7b3a180a3742e",
    },
}


def _sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _has_rich_project_graph_section(report_html: str) -> bool:
    """Validate report graph richness without depending on UI language."""

    marker = '<section id="ankieterm-project-graph">'
    start = report_html.find(marker)
    if start < 0:
        return False
    end = report_html.find("</section>", start)
    if end < 0:
        return False
    section = report_html[start:end]
    has_graph_visual = (
        'data-ankieterm-graph-snapshot="true"' in section
        or 'class="project-graph-svg"' in section
    )
    return (
        has_graph_visual
        and section.count('<table class="raw-table">') >= 2
        and "Layout source:" in section
        and "graph revision" in section
    )


def _layout_keys(name: str) -> list[str]:
    payload = json.loads((ROOT / "config" / "layouts" / f"{name}.json").read_text(encoding="utf-8"))
    return [str(item.get("key", "")) for item in payload.get("menu", [])]


def _layout_project_children(name: str) -> list[dict[str, Any]]:
    payload = json.loads((ROOT / "config" / "layouts" / f"{name}.json").read_text(encoding="utf-8"))
    projects = next((item for item in payload.get("menu", []) if item.get("key") == "projects"), {})
    return list(projects.get("children") or [])


def _registered_editors() -> dict[str, str]:
    source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    output: dict[str, str] = {}
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        if not any(isinstance(base, ast.Name) and base.id == "BaseBlockEditor" for base in node.bases):
            continue
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Name):
                continue
            if decorator.func.id != "register_block_editor" or not decorator.args:
                continue
            argument = decorator.args[0]
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                output[argument.value] = node.name
    return output


def _project_publication_checks() -> dict[str, Any]:
    """Verify immutable project releases and explicit block-output publication."""

    from ankieterm_blocks.graph import GraphEditorService
    from ankieterm_blocks.models import (
        Artifact,
        ArtifactVisibility,
        BlockDefinition,
        BlockInstance,
        DefinitionStatus,
        GraphViewState,
        NodeViewState,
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

    with tempfile.TemporaryDirectory(prefix=f"ankieterm-{RELEASE_VERSION}-publication-") as temp_dir:
        paths = PlatformPaths(Path(temp_dir))
        library = LibraryRepository(paths)
        projects = ProjectRepository(paths)
        artifacts = ArtifactRepository(projects)
        executions = ExecutionRepository(projects)
        manager = ProjectManager(library, projects, artifacts, executions)
        editor = GraphEditorService(library, projects)

        draft = library.create(
            BlockDefinition(
                definition_id="def_publication_verifier_report",
                block_type="report",
                category="reports",
                name="Publication verifier report",
                implementation="passthrough",
                output_ports=[PortSpec(name="report", artifact_type="report")],
            )
        )
        definition = library.publish(draft.definition_id, change_note="Verifier publication")
        instance = BlockInstance(
            instance_id="publication_report",
            definition_id=definition.definition_id,
            name="Publication report",
            version_mode=VersionMode.PINNED,
            definition_version=definition.version,
            resolved_version=definition.version,
            status=RuntimeStatus.READY,
        )
        project = projects.create(
            ProjectGraph(
                project_id="project_publication_verifier",
                name="Publication verifier",
                status=RuntimeStatus.READY,
                instances={instance.instance_id: instance},
            )
        )
        projects.save_view(
            GraphViewState(
                project_id=project.project_id,
                graph_revision=project.graph_revision,
                nodes={instance.instance_id: NodeViewState(x=123, y=456, manual=True)},
            )
        )
        payload = projects.project_dir(project.project_id) / "artifacts" / "payloads" / "report.html"
        payload.parent.mkdir(parents=True, exist_ok=True)
        payload.write_text("<html><body>release verifier</body></html>", encoding="utf-8")
        artifact = artifacts.save(
            Artifact(
                artifact_id="publication_report_artifact",
                artifact_type="report",
                project_id=project.project_id,
                instance_id=instance.instance_id,
                definition_id=definition.definition_id,
                definition_version=definition.version,
                execution_id="publication_verifier_run",
                output_port="report",
                artifact_version=1,
                name="Publication report",
                path=str(payload.relative_to(projects.project_dir(project.project_id))),
                mime_type="text/html",
                fingerprint="publication-verifier",
            )
        )
        project = editor.publish_output(
            project.project_id,
            instance_id=instance.instance_id,
            port="report",
            name="Public report",
            visibility=ArtifactVisibility.PUBLIC,
            version_mode=VersionMode.PINNED,
            artifact_id=artifact.artifact_id,
            artifact_version=1,
        )
        project.status = RuntimeStatus.READY
        project.instances[instance.instance_id].status = RuntimeStatus.READY
        project = projects.save(project, expected_revision=project.graph_revision, increment_revision=False)
        published, release = manager.publish_project(
            project.project_id,
            visibility=ProjectVisibility.PUBLIC,
            label="1.0",
            note="Verifier release",
            require_ready=True,
        )
        asset_paths = [
            projects.project_dir(project.project_id) / str(item.get("published_path") or "")
            for item in release.artifact_manifest
            if item.get("published_path")
        ]
        import io
        import zipfile

        release_bundle = projects.build_release_bundle(project.project_id, release.revision)
        with zipfile.ZipFile(io.BytesIO(release_bundle)) as archive:
            release_bundle_names = set(archive.namelist())
        changed = editor.update_instance(
            project.project_id, instance.instance_id, name="Changed after release"
        )
        changed_view = projects.get_view(project.project_id)
        if changed_view is not None:
            changed_view.nodes[instance.instance_id].x = 999
            changed_view.nodes[instance.instance_id].y = 888
            projects.save_view(changed_view)
        release_copy = projects.get_release(project.project_id, release.revision)
        restored = manager.restore_release_as_draft(project.project_id, release.revision)
        restored_view = projects.get_view(project.project_id)
        ui_workspace = (ROOT / "ui" / "panels" / "project_workspace_panel.py").read_text(encoding="utf-8")
        ui_graph = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
        menu_source = (ROOT / "core" / "sac_menu.py").read_text(encoding="utf-8")

        checks = {
            "published_status": published.publication_status == DefinitionStatus.PUBLISHED,
            "public_visibility": published.visibility == ProjectVisibility.PUBLIC,
            "first_revision": published.release_revision == 1 and release.revision == 1,
            "immutable_snapshot": bool(release_copy)
            and release_copy.project_snapshot["instances"][instance.instance_id]["name"] == "Publication report",
            "release_assets_copied": bool(asset_paths) and all(path.is_file() for path in asset_paths),
            "portable_release_bundle": {"release.json", "project.json", "view.json", "artifacts.json"}.issubset(release_bundle_names)
            and any(name.startswith("assets/") for name in release_bundle_names),
            "semantic_change_returns_to_draft": changed.publication_status == DefinitionStatus.DRAFT,
            "restore_as_draft": restored.publication_status == DefinitionStatus.DRAFT
            and restored.metadata.get("restored_from_release_revision") == 1,
            "restored_view_snapshot": restored_view is not None
            and restored_view.nodes.get(instance.instance_id) is not None
            and restored_view.nodes[instance.instance_id].x == 123
            and restored_view.nodes[instance.instance_id].y == 456
            and restored_view.nodes[instance.instance_id].manual is True,
            "workspace_ui": all(
                token in ui_workspace
                for token in (
                    "Publication and revisions",
                    "Publish project revision",
                    "Publication history",
                    "Download published revision ZIP",
                    "Restore this revision as a new draft",
                )
            ),
            "publication_menu_route": 'action("publication", "Publication and revisions"' in menu_source,
            "block_output_ui": all(
                token in ui_graph
                for token in (
                    "Reusable block version",
                    "Publish definition draft",
                    "Publish report or block output",
                    "Unpublish",
                )
            ),
        }
        checks["verified"] = all(checks.values())
        return checks


def _strict_contract_checks() -> dict[str, Any]:
    from ankieterm_blocks.config_contracts import validate_block_config

    invalid = {
        "source_delimiter_alias": ("data_source", {"delimiter": ";"}),
        "value_mapping_alias": ("value_mapping", {"mapping": {"x": {"1": "one"}}}),
        "filter_group_alias": ("filter", {"filter_group": {"operator": "AND", "conditions": []}}),
        "flat_filter_alias": ("filter", {"conditions": []}),
        "flat_join_alias": ("join", {"how": "left", "on": "id"}),
        "join_validate_alias": (
            "join",
            {
                "left_dataset": "a",
                "join_steps": [
                    {"right_dataset": "b", "how": "left", "on": "id", "validate": "one_to_one"}
                ],
            },
        ),
        "form_schema_alias": ("form_schema", {"schema": {"name": "old"}}),
        "collector_path_alias": ("response_collector", {"responses_path": "responses.json"}),
    }
    rejected: dict[str, bool] = {}
    for name, (implementation, config) in invalid.items():
        try:
            validate_block_config(implementation, config)
        except ValidationError:
            rejected[name] = True
        else:
            rejected[name] = False

    canonical = validate_block_config(
        "join",
        {
            "left_dataset": "left",
            "join_steps": [
                {
                    "right_dataset": "right",
                    "how": "left",
                    "left_on": "customer_id",
                    "right_on": "crm_id",
                    "relationship": "one_to_one",
                }
            ],
        },
    )
    return {
        "rejected": rejected,
        "all_removed_aliases_rejected": all(rejected.values()),
        "canonical_join_ok": canonical["join_steps"][0]["relationship"] == "one_to_one",
    }


def _project_workspace_checks() -> dict[str, Any]:
    """Exercise the ProjectGraph-only project lifecycle without Streamlit."""

    from ankieterm_blocks.models import RuntimeStatus
    from ankieterm_blocks.project_management import ProjectManager
    from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS, install_samples
    from ankieterm_blocks.storage import (
        ArtifactRepository,
        ExecutionRepository,
        LibraryRepository,
        PlatformPaths,
        ProjectRepository,
    )

    layouts: dict[str, Any] = {}
    expected_children = ["projects.workspace", "projects.map"]
    for name in ("admin", "customer", "customer_restricted"):
        children = _layout_project_children(name)
        layouts[name] = {
            "keys": [str(item.get("key") or "") for item in children],
            "classes": [str((item.get("panel") or {}).get("class") or "") for item in children],
        }

    workspace_source = (ROOT / "ui" / "panels" / "project_workspace_panel.py").read_text(encoding="utf-8")
    menu_source = (ROOT / "core" / "sac_menu.py").read_text(encoding="utf-8")
    manager_source = (ROOT / "ankieterm_blocks" / "project_management.py").read_text(encoding="utf-8")
    graph_source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    runtime_source = (ROOT / "ankieterm_blocks" / "runtime.py").read_text(encoding="utf-8")
    run_start = graph_source.index('if self.mode == "run":')
    editor_start = graph_source.index('if self.interface_mode is not None:', run_start)
    run_view_source = graph_source[run_start:editor_start]
    static_tokens = {
        "create": "Create new project" in workspace_source,
        "import": "def _render_import" in workspace_source,
        "sidebar_catalog": "def _augment_projects" in menu_source,
        "actual_project_route": '"selected_project_id": project.project_id' in menu_source,
        "project_function_submenu": all(
            token in menu_source
            for token in (
                'action("overview", "Overview and management"',
                'action("graph", "Edit graph and blocks"',
                'action("forms", "Edit table, tree and friendly forms"',
                'action("run", "Run project"',
                'action("published_forms", "Published forms and responses"',
                'action("results", "Results, history and dependencies"',
                'action("lineage", "Provenance / Lineage"',
                'action("map", "Project map"',
            )
        ),
        "published_form_workspace": all(
            token in workspace_source
            for token in (
                '"published_forms": _tr("Published forms and responses")',
                'mode="published_forms"',
            )
        ),
        "full_width_body": "def _render_catalog" not in workspace_source and "catalog_col" not in workspace_source,
        "embedded_graph": "ProjectGraphPanel(" in workspace_source,
        "execution_only_run_view": "_render_run_controls" in run_view_source
        and "return" in run_view_source
        and "_render_palette" not in run_view_source
        and "_render_inspector" not in run_view_source,
        "embedded_editing_is_design_only": all(
            token in graph_source
            for token in (
                'graph_mode = GraphMode.LINEAGE if self.mode == "lineage" else GraphMode.DESIGN',
                'if not self.embedded and graph_mode == GraphMode.EXECUTION',
                'Execution graph (read-only)',
            )
        ),
        "dependency_aware_partial_execution": all(
            token in runtime_source
            for token in (
                "def preview_plan(",
                "def _plan_preview(",
                "def _node_requires_execution(",
                "def _latest_upstream_will_run(",
            )
        ),
        "duplicate": "def duplicate(" in manager_source,
        "archive": "def archive(" in manager_source,
        "restore": "def restore(" in manager_source,
        "delete_archived": "def delete_archived(" in manager_source,
        "export": "def export_json(" in manager_source,
        "import_bundle": "def import_bundle(" in manager_source,
    }

    with tempfile.TemporaryDirectory(prefix=f"ankieterm-{RELEASE_VERSION}-project-sidebar-") as temp_dir:
        base = Path(temp_dir)
        paths = PlatformPaths(base)
        library = LibraryRepository(paths)
        projects = ProjectRepository(paths)
        install_samples(library, projects)
        manager = ProjectManager(
            library,
            projects,
            ArtifactRepository(projects),
            ExecutionRepository(projects),
        )
        initial = manager.catalog(include_archived=True)
        template_id = SAMPLE_PROJECT_IDS["ankieter"]
        clone = manager.duplicate(template_id, name="Verifier working copy")
        clone_revision = clone.graph_revision
        clone = manager.update_metadata(
            clone.project_id,
            name=clone.name,
            description="Metadata-only edit",
            tags=clone.tags,
            icon=clone.icon,
        )
        metadata_preserved_revision = clone.graph_revision == clone_revision
        archived = manager.archive(clone.project_id)
        restored = manager.restore(clone.project_id)
        exported = manager.export_json(restored.project_id)
        imported = manager.import_bundle(exported, name="Verifier imported copy")
        blank = manager.create_blank(name="Verifier empty project")
        final = manager.catalog(include_archived=True)
        lifecycle = {
            "initial_count": len(initial),
            "final_count": len(final),
            "clone_is_working_copy": not clone.metadata.get("sample")
            and not clone.metadata.get("template")
            and not clone.metadata.get("ready_project"),
            "clone_status": str(clone.status),
            "metadata_preserved_revision": metadata_preserved_revision,
            "archived": archived.status == RuntimeStatus.ARCHIVED,
            "restored": restored.status != RuntimeStatus.ARCHIVED,
            "imported_independent": imported.project_id not in {restored.project_id, template_id},
            "blank_is_project_graph": blank.project_id in {entry.project.project_id for entry in final},
        }

    layouts_ok = all(
        item["keys"] == expected_children
        and item["classes"][0] == "ui.panels.project_workspace_panel.ProjectWorkspacePanel"
        for item in layouts.values()
    )
    expected_project_count = len(set(SAMPLE_PROJECT_IDS.values()))
    lifecycle["expected_project_count"] = expected_project_count
    lifecycle_ok = (
        lifecycle["initial_count"] == expected_project_count
        and lifecycle["final_count"] == expected_project_count + 3
        and lifecycle["clone_is_working_copy"]
        and lifecycle["metadata_preserved_revision"]
        and lifecycle["archived"]
        and lifecycle["restored"]
        and lifecycle["imported_independent"]
        and lifecycle["blank_is_project_graph"]
    )
    return {
        "layouts": layouts,
        "layouts_ok": layouts_ok,
        "static_tokens": static_tokens,
        "static_ok": all(static_tokens.values()),
        "lifecycle": lifecycle,
        "lifecycle_ok": lifecycle_ok,
        "verified": layouts_ok and all(static_tokens.values()) and lifecycle_ok,
    }


def _runtime_checks() -> dict[str, Any]:
    from ankieterm_blocks.form_publication import FormResponseStore
    from ankieterm_blocks.graph import GraphExporter, GraphValidator
    from ankieterm_blocks.models import (
        ExecutionMode,
        ProjectExecution,
        RuntimeStatus,
        StepExecution,
    )
    from ankieterm_blocks.project_management import ProjectManager
    from ankieterm_blocks.runtime import ArtifactCodec, ProjectRuntime
    from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS, install_samples
    from ankieterm_blocks.storage import (
        ArtifactRepository,
        ExecutionRepository,
        LibraryRepository,
        PlatformPaths,
        ProjectRepository,
    )
    from ankieterm_blocks.testing import (
        run_interactive_sample_to_ready,
        submit_sample_form_response,
    )
    from ankieterm_blocks.ui_projection import GraphProjectionBuilder

    source_data = ROOT / "examples" / "block_platform" / "data"
    with tempfile.TemporaryDirectory(prefix=f"ankieterm-{RELEASE_VERSION}-verify-") as temp_dir:
        base = Path(temp_dir)
        shutil.copytree(source_data, base / "examples" / "block_platform" / "data", dirs_exist_ok=True)
        paths = PlatformPaths(base)
        library = LibraryRepository(paths)
        projects = ProjectRepository(paths)
        first = install_samples(library, projects)
        second = install_samples(library, projects)
        validator = GraphValidator(library, projects)
        exporter = GraphExporter(library)
        artifacts = ArtifactRepository(projects)
        executions = ExecutionRepository(projects)
        runtime = ProjectRuntime(library, projects, artifacts, executions)
        codec = ArtifactCodec(artifacts)
        projection = GraphProjectionBuilder(library, projects, artifacts)

        project_entries: list[dict[str, Any]] = []
        published_form_evidence: dict[str, Any] = {"verified": False}
        run_order = RUNTIME_SAMPLE_ALIASES
        for key in run_order:
            project_id = SAMPLE_PROJECT_IDS[key]
            project_before = projects.get(project_id)
            if project_before is None:
                project_entries.append({"project_id": project_id, "status": "MISSING"})
                continue
            validation = validator.validate(project_before)
            pre_nodes, _pre_edges = projection.build(project_before)
            declared_output_metrics_ok = all(
                int(node.get("output_count") or 0) == int(node.get("output_port_count") or 0)
                and int(node.get("output_port_count") or 0) == len(node.get("outputs") or [])
                for node in pre_nodes
                if node.get("kind") == "instance"
            )
            definition_usage_metrics_ok = all(
                int(node.get("definition_usage_count") or 0) >= 1
                and int(node.get("used_by_count") or 0) >= 1
                for node in pre_nodes
                if node.get("kind") == "instance"
            )
            view = exporter.auto_layout(project_before)
            vertical = all(
                connection.source_project_id
                or view.nodes[connection.target_instance_id].y > view.nodes[connection.source_instance_id].y
                for connection in project_before.connections
            )

            initial, execution, response = run_interactive_sample_to_ready(
                runtime,
                projects,
                artifacts,
                project_id,
                mode=ExecutionMode.ALL,
            )
            project_after = projects.get(project_id) or project_before
            post_nodes, _post_edges = projection.build(project_after, execution=execution)
            output_artifact_metrics_ok = all(
                0 <= int(node.get("materialized_output_count") or 0)
                <= int(node.get("output_port_count") or 0)
                for node in post_nodes
                if node.get("kind") == "instance"
            ) and any(
                int(node.get("materialized_output_count") or 0) > 0
                for node in post_nodes
                if node.get("kind") == "instance" and int(node.get("output_port_count") or 0) > 0
            )

            reports: list[dict[str, Any]] = []
            for artifact_id in execution.final_artifact_ids:
                artifact = artifacts.get(project_id, artifact_id)
                if artifact is None or artifact.artifact_type != "report":
                    continue
                payload = codec.load(artifact).data
                path = Path(str(payload.get("html_path") or "")) if isinstance(payload, dict) else Path()
                html = path.read_text(encoding="utf-8") if path.is_file() else ""
                reports.append(
                    {
                        "path": str(path),
                        "bytes": path.stat().st_size if path.is_file() else 0,
                        "rich": _has_rich_project_graph_section(html),
                        "primary_dataset_ref": str(artifact.metadata.get("primary_dataset_ref") or ""),
                        "primary_dataset_type": str(artifact.metadata.get("primary_dataset_type") or ""),
                        "group_column": str(artifact.metadata.get("group_column") or ""),
                        "columns": [str(column) for column in list(artifact.metadata.get("columns") or [])],
                    }
                )

            interactive_gate = initial.status == RuntimeStatus.WAITING
            if key == "ankieter":
                publication_artifact = artifacts.latest_for_port(project_id, "ank_publish", "publication")
                publication = (
                    codec.load(publication_artifact).data
                    if publication_artifact is not None
                    else {}
                )
                publication = publication if isinstance(publication, dict) else {}
                fields = [
                    field
                    for section in publication.get("schema", {}).get("sections", [])
                    if isinstance(section, dict)
                    for field in section.get("fields", [])
                    if isinstance(field, dict)
                ]
                responses_artifact = artifacts.latest_for_port(project_id, "ank_collect", "responses")
                responses_value = codec.load(responses_artifact) if responses_artifact is not None else None
                selected_count = (
                    int((responses_value.metadata or {}).get("selected_response_count") or 0)
                    if responses_value
                    else 0
                )
                assessment_artifact = artifacts.latest_for_port(project_id, "ank_assessment", "assessment")
                assessment_payload = (
                    codec.load(assessment_artifact).data
                    if assessment_artifact is not None
                    else {}
                )
                assessment_payload = assessment_payload if isinstance(assessment_payload, dict) else {}
                publication_id = str(publication.get("publication_id") or "")
                stored_count = FormResponseStore(projects.project_dir(project_id)).count(publication_id)
                published_form_evidence = {
                    "initial_execution_id": initial.execution_id,
                    "initial_status": str(initial.status),
                    "waiting_instance_id": initial.waiting_instance_id,
                    "waiting_code": str(initial.waiting_details.get("code") or ""),
                    "publication_id": publication_id,
                    "interactive_in_app": publication.get("interactive_in_app") is True,
                    "field_count": len(fields),
                    "saved_response_id": getattr(response, "response_id", None),
                    "stored_response_count": stored_count,
                    "resumed_execution_id": execution.execution_id,
                    "resumed_from_execution_id": execution.resumed_from_execution_id,
                    "processed_status": str(execution.status),
                    "selected_response_count": selected_count,
                    "assessment_artifact_id": getattr(assessment_artifact, "artifact_id", None),
                    "assessment_type": assessment_payload.get("assessment_type"),
                    "human_review_required": assessment_payload.get("human_review_required"),
                    "assessment_count": assessment_payload.get("assessment_count"),
                    "verified": bool(
                        interactive_gate
                        and str(initial.waiting_details.get("code") or "") == "FORM_RESPONSE_REQUIRED"
                        and initial.waiting_instance_id == "ank_collect"
                        and publication.get("interactive_in_app") is True
                        and fields
                        and response is not None
                        and stored_count == 1
                        and execution.status == RuntimeStatus.READY
                        and execution.resumed_from_execution_id == initial.execution_id
                        and selected_count == 1
                        and assessment_payload.get("assessment_type") == "PRELIMINARY"
                        and assessment_payload.get("human_review_required") is True
                        and int(assessment_payload.get("assessment_count") or 0) >= 1
                    ),
                }

            project_entries.append(
                {
                    "key": key,
                    "project_id": project_id,
                    "graph_valid": validation.valid,
                    "vertical_layout": vertical,
                    "initial_status": str(initial.status),
                    "interactive_gate": interactive_gate,
                    "status": str(execution.status),
                    "steps": len(execution.plan),
                    "final_artifacts": len(execution.final_artifact_ids),
                    "reports": reports,
                    "graph_node_metrics": {
                        "declared_outputs_visible": declared_output_metrics_ok,
                        "definition_usages_nonzero": definition_usage_metrics_ok,
                        "materialized_outputs_consistent": output_artifact_metrics_ok,
                    },
                    "ready": execution.status == RuntimeStatus.READY and not execution.error,
                }
            )

        definition_count = len(library.list_definitions())
        project_count = len(projects.list_projects())
        expected_project_count = len(set(SAMPLE_PROJECT_IDS.values()))

    # Prove that selecting a downstream block executes prerequisites, pauses at
    # the live collector, and resumes only after a controlled response exists.
    with tempfile.TemporaryDirectory(prefix=f"ankieterm-{RELEASE_VERSION}-dependency-") as temp_dir:
        base = Path(temp_dir)
        shutil.copytree(source_data, base / "examples" / "block_platform" / "data", dirs_exist_ok=True)
        paths = PlatformPaths(base)
        library = LibraryRepository(paths)
        projects = ProjectRepository(paths)
        install_samples(library, projects)
        artifacts = ArtifactRepository(projects)
        runtime = ProjectRuntime(library, projects, artifacts, ExecutionRepository(projects))
        project_id = SAMPLE_PROJECT_IDS["ankieter"]
        preview = runtime.preview_plan(
            project_id,
            mode=ExecutionMode.SINGLE_NODE,
            from_instance_id="ank_filter",
        )
        waiting = runtime.run(
            project_id,
            mode=ExecutionMode.SINGLE_NODE,
            from_instance_id="ank_filter",
        )
        response, _publication, collectors = submit_sample_form_response(
            projects,
            artifacts,
            project_id,
            respondent_id="R-001",
        )
        resumed = runtime.run(
            project_id,
            mode=ExecutionMode.SINGLE_NODE,
            from_instance_id="ank_filter",
        )
        filter_position = resumed.plan.index("ank_filter") if "ank_filter" in resumed.plan else -1
        prerequisites_before_target = bool(filter_position > 0) and all(
            resumed.plan.index(node) < filter_position
            for node in preview.prerequisite_nodes
            if node in resumed.plan
        )
        partial_project = projects.get(project_id)
        dependency_execution_evidence = {
            "preview_plan": list(preview.plan),
            "prerequisites": list(preview.prerequisite_nodes),
            "target": list(preview.target_nodes),
            "waiting_plan": list(waiting.plan),
            "waiting_status": str(waiting.status),
            "waiting_code": str(waiting.waiting_details.get("code") or ""),
            "publication_exists": artifacts.latest_for_port(project_id, "ank_publish", "publication") is not None,
            "collector_artifact_before_response": artifacts.latest_for_port(project_id, "ank_collect", "responses") is not None,
            "controlled_response_id": getattr(response, "response_id", None),
            "collectors": collectors,
            "resumed_plan": list(resumed.plan),
            "resumed_status": str(resumed.status),
            "filter_artifact_exists": artifacts.latest_for_port(project_id, "ank_filter", "dataset") is not None,
            "project_status_after_partial": str(partial_project.status) if partial_project else "MISSING",
            "verified": bool(
                preview.blockers == ()
                and preview.target_nodes == ("ank_filter",)
                and waiting.status == RuntimeStatus.WAITING
                and str(waiting.waiting_details.get("code") or "") == "FORM_RESPONSE_REQUIRED"
                and waiting.waiting_instance_id == "ank_collect"
                and artifacts.latest_for_port(project_id, "ank_publish", "publication") is not None
                and resumed.status == RuntimeStatus.READY
                and prerequisites_before_target
                and "ank_chart" not in resumed.plan
                and "ank_report" not in resumed.plan
                and partial_project is not None
                and partial_project.status != RuntimeStatus.READY
            ),
        }

    # Prove that attention badges are instance-specific and include a concrete
    # reason/action instead of copying an unrelated project-wide failure to
    # every reusable definition.
    with tempfile.TemporaryDirectory(prefix=f"ankieterm-{RELEASE_VERSION}-diagnostics-") as temp_dir:
        base = Path(temp_dir)
        shutil.copytree(source_data, base / "examples" / "block_platform" / "data", dirs_exist_ok=True)
        paths = PlatformPaths(base)
        library = LibraryRepository(paths)
        projects = ProjectRepository(paths)
        install_samples(library, projects)
        artifacts = ArtifactRepository(projects)
        executions = ExecutionRepository(projects)
        manager = ProjectManager(library, projects, artifacts, executions)
        crm_id = SAMPLE_PROJECT_IDS["crm_join"]
        crm = projects.get(crm_id)
        assert crm is not None
        crm.instances["crm_filter"].status = RuntimeStatus.FAILED
        crm.status = RuntimeStatus.FAILED
        projects.save(crm, expected_revision=crm.graph_revision, increment_revision=False)
        executions.save(
            ProjectExecution(
                project_id=crm.project_id,
                project_revision=crm.graph_revision,
                mode=ExecutionMode.SINGLE_NODE,
                status=RuntimeStatus.FAILED,
                plan=["crm_filter"],
                steps={
                    "crm_filter": StepExecution(
                        instance_id="crm_filter",
                        status=RuntimeStatus.FAILED,
                        error="ValueError: required column 'active' is missing",
                        message="Step execution failed.",
                    )
                },
                error="Failed steps: crm_filter",
            )
        )
        source_diagnostics = manager.definition_usage_diagnostics("def_data_source_crm")
        filter_diagnostics = manager.definition_usage_diagnostics("def_filter_active_customers")
        failed_filter = next((item for item in filter_diagnostics if item.instance_id == "crm_filter"), None)
        attention_diagnostic_evidence = {
            "crm_source": [item.as_dict() for item in source_diagnostics],
            "failed_filter": failed_filter.as_dict() if failed_filter else None,
            "verified": bool(
                source_diagnostics
                and all(not item.attention_required for item in source_diagnostics)
                and failed_filter is not None
                and failed_filter.attention_required
                and "active" in failed_filter.reason
                and bool(failed_filter.action.strip())
            ),
        }

    return {
        "definition_count": definition_count,
        "project_count": project_count,
        "expected_project_count": expected_project_count,
        "first_install": first,
        "second_install": second,
        "idempotent": second == {"definitions": [], "projects": []},
        "projects": project_entries,
        "published_form": published_form_evidence,
        "published_form_ok": bool(published_form_evidence.get("verified")),
        "dependency_execution": dependency_execution_evidence,
        "dependency_execution_ok": bool(dependency_execution_evidence.get("verified")),
        "attention_diagnostics": attention_diagnostic_evidence,
        "attention_diagnostics_ok": bool(attention_diagnostic_evidence.get("verified")),
        "interactive_gates_ok": {
            item.get("key"): bool(item.get("interactive_gate"))
            for item in project_entries
            if item.get("key") in {"ankieter", "client_matching"}
        } == {"ankieter": True, "client_matching": True},
        "all_ready": len(project_entries) == expected_project_count
        and all(item.get("ready") and item.get("graph_valid") and item.get("vertical_layout") for item in project_entries),
        "all_rich_reports": len(project_entries) == expected_project_count
        and all(item.get("reports") and all(report.get("rich") for report in item["reports"]) for item in project_entries),
        "all_graph_node_metrics": len(project_entries) == expected_project_count
        and all(
            all(bool(value) for value in (item.get("graph_node_metrics") or {}).values())
            for item in project_entries
        ),
        "clustering_primary_dataset_ok": any(
            item.get("key") == "clustering"
            and any(
                report.get("primary_dataset_ref") == "cl_group::grouped_dataset"
                and report.get("primary_dataset_type") == "grouped_dataset"
                and report.get("group_column") == "_group_id"
                and "_group_id" in list(report.get("columns") or [])
                for report in list(item.get("reports") or [])
            )
            for item in project_entries
        ),
    }


def _example_checks() -> dict[str, Any]:
    example_root = ROOT / "examples" / "block_platform"
    manifest_path = example_root / "example_projects_manifest.json"
    if not manifest_path.is_file():
        return {"manifest_present": False, "verified": False}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files: list[dict[str, Any]] = []
    for project in manifest.get("projects") or []:
        for descriptor in (project.get("exports") or {}).values():
            path = ROOT / str(descriptor.get("path") or "")
            files.append(
                {
                    "path": str(descriptor.get("path") or ""),
                    "ok": path.is_file()
                    and path.stat().st_size == descriptor.get("bytes")
                    and _sha256(path) == descriptor.get("sha256"),
                }
            )
        report = project.get("report") or {}
        path = ROOT / str(report.get("path") or "")
        html = path.read_text(encoding="utf-8") if path.is_file() else ""
        files.append(
            {
                "path": str(report.get("path") or ""),
                "ok": path.is_file()
                and path.stat().st_size == report.get("bytes")
                and _sha256(path) == report.get("sha256")
                and all(token.casefold() in html.casefold() for token in report.get("contains") or []),
            }
        )
    projects = manifest.get("projects") or []
    return {
        "manifest_present": True,
        "status": manifest.get("status"),
        "project_count": len(projects),
        "files": files,
        "verified": manifest.get("status") == "PASS"
        and len(projects) == 6
        and all(project.get("status") == "READY" for project in projects)
        and bool(files)
        and all(item["ok"] for item in files),
    }



def _test_response_bank_checks() -> dict[str, Any]:
    """Verify packaged synthetic responses, durable counters and safe test gating."""

    import csv

    from ankieterm_blocks.form_publication import FormResponseStore
    from ankieterm_blocks.graph import GraphEditorService
    from ankieterm_blocks.models import ExecutionMode, RuntimeStatus
    from ankieterm_blocks.runtime import ProjectRuntime
    from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS, install_samples
    from ankieterm_blocks.storage import (
        ArtifactRepository,
        ExecutionRepository,
        LibraryRepository,
        PlatformPaths,
        ProjectRepository,
    )

    root = ROOT / "examples" / "block_platform" / "test_responses"
    catalog_path = root / "catalog.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8")) if catalog_path.is_file() else {}
    catalog_rows = {str(item.get("file")): int(item.get("rows") or 0) for item in catalog.get("datasets", [])}
    files: dict[str, Any] = {}
    for filename, expected in EXPECTED_TEST_RESPONSE_DATASETS.items():
        path = root / filename
        rows = 0
        if path.is_file():
            if expected["format"] == "jsonl":
                rows = sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
            else:
                rows = len(pd.read_csv(path, sep=None, engine="python"))
        files[filename] = {
            "present": path.is_file(),
            "rows": rows,
            "catalog_rows": catalog_rows.get(filename),
            "sha256": _sha256(path) if path.is_file() else None,
            "ok": path.is_file() and rows == expected["rows"] and catalog_rows.get(filename) == expected["rows"],
        }

    with tempfile.TemporaryDirectory(prefix=f"ankieterm-{RELEASE_VERSION}-test-responses-") as temp_dir:
        base = Path(temp_dir)
        shutil.copytree(ROOT / "examples" / "block_platform" / "data", base / "examples" / "block_platform" / "data", dirs_exist_ok=True)
        shutil.copytree(root, base / "examples" / "block_platform" / "test_responses", dirs_exist_ok=True)
        paths = PlatformPaths(base)
        library = LibraryRepository(paths)
        projects = ProjectRepository(paths)
        install_samples(library, projects)
        artifacts = ArtifactRepository(projects)
        executions = ExecutionRepository(projects)
        runtime = ProjectRuntime(library, projects, artifacts, executions)
        project_id = SAMPLE_PROJECT_IDS["ankieter"]
        waiting = runtime.run(project_id, mode=ExecutionMode.ALL)
        publication = dict(waiting.waiting_details.get("publication_snapshot") or {})
        store = FormResponseStore(projects.project_dir(project_id))
        source = root / "ankieter_training_test_responses_40.csv"
        with source.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        imported = store.import_rows(publication, rows, source_name=source.name, is_test=True)
        counts = store.counts(str(publication.get("publication_id") or ""))
        still_waiting = runtime.resume_waiting(
            project_id,
            execution_id=waiting.execution_id,
            submitted_response_id=imported.response_ids[-1] if imported.response_ids else None,
        )
        project = projects.get(project_id)
        collector = project.instances.get("ank_collect") if project is not None else None
        if collector is not None:
            overrides = dict(collector.local_overrides)
            overrides["include_test_responses"] = True
            GraphEditorService(library, projects).update_instance(project_id, collector.instance_id, local_overrides=overrides)
            processed = runtime.run(project_id, mode=ExecutionMode.FROM_NODE, from_instance_id=collector.instance_id)
        else:
            processed = None

    safety = {
        "waiting_before_import": waiting.status == RuntimeStatus.WAITING,
        "imported": imported.imported_count == 40 and imported.error_count == 0,
        "counts": counts,
        "separate_counts": counts.get("total") == 40 and counts.get("real") == 0 and counts.get("test") == 40,
        "production_gate_remains_waiting": still_waiting.status == RuntimeStatus.WAITING,
        "explicit_test_mode_ready": processed is not None and processed.status == RuntimeStatus.READY,
    }
    return {
        "catalog_present": catalog_path.is_file(),
        "catalog_kind": catalog.get("kind"),
        "files": files,
        "safety": safety,
        "verified": catalog_path.is_file()
        and catalog.get("kind") == "test_response_catalog"
        and all(item["ok"] for item in files.values())
        and all(value for key, value in safety.items() if key != "counts"),
    }


def _data_transformation_studio_checks() -> dict[str, Any]:
    """Verify the native ordered transformation engine and friendly editor contract."""

    from ankieterm_blocks.config_contracts import validate_block_config
    from ankieterm_blocks.data_transformations import SUPPORTED_TRANSFORM_OPERATIONS, apply_transform_operations

    frame = pd.DataFrame(
        {
            "group": ["A", "A", "B", "B"],
            "place": pd.Series(
                pd.Categorical(["forest", None, "water", None], categories=["forest", "water"])
            ),
            "score": [1.0, None, -3.0, 5.0],
            "comment": ["  FIRST   VALUE ", "second", None, " fourth  value "],
            "raw_date": ["25.07.2026", "26.07.2026", "27.07.2026", "28.07.2026"],
        }
    )
    operations = [
        {
            "type": "fillna",
            "columns": ["place"],
            "strategy": "constant",
            "value": "missing",
            "add_indicator": True,
        },
        {"type": "fillna", "columns": ["score"], "strategy": "median", "group_by": ["group"]},
        {"type": "normalize_whitespace", "columns": ["comment"]},
        {"type": "title", "columns": ["comment"]},
        {"type": "absolute", "columns": ["score"], "target_suffix": "_abs"},
        {"type": "parse_datetime", "columns": ["raw_date"], "target": "event_at", "dayfirst": True},
        {"type": "date_part", "columns": ["event_at"], "target": "event_year", "part": "year"},
    ]
    output, metadata = apply_transform_operations(frame, operations)
    validated = validate_block_config(
        "transform",
        {
            "operations": operations,
            "strict": True,
            "on_error": "stop",
            "reset_index": True,
        },
    )
    editor_source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    required_ui = [
        "Data Transformation Studio",
        "Fill missing values",
        "Build a sensible missing-value plan automatically",
        "Transformation pipeline",
        "Before / after preview",
        "Data quality",
    ]
    checks = {
        "operation_count": len(SUPPORTED_TRANSFORM_OPERATIONS),
        "fillna_categorical": output["place"].tolist() == ["forest", "missing", "water", "missing"],
        "missing_indicator": output["place_was_missing"].tolist() == [False, True, False, True],
        "grouped_median": output["score"].tolist() == [1.0, 1.0, -3.0, 5.0],
        "numeric_output": output["score_abs"].tolist() == [1.0, 1.0, 3.0, 5.0],
        "text_cleanup": output["comment"].tolist()[:2] == ["First Value", "Second"],
        "date_output": output["event_year"].tolist() == [2026, 2026, 2026, 2026],
        "audit_complete": metadata.get("operation_count") == len(operations)
        and len(metadata.get("operations") or []) == len(operations),
        "strict_contract": len(validated.get("operations") or []) == len(operations)
        and validated.get("on_error") == "stop",
        "friendly_ui": all(label in editor_source for label in required_ui),
        "shared_engine": "apply_transform_operations" in editor_source,
    }
    checks["verified"] = (
        int(checks["operation_count"]) >= 20
        and all(value for key, value in checks.items() if key not in {"operation_count", "verified"})
    )
    return checks



def _report_connection_and_layout_checks() -> dict[str, Any]:
    """Verify the 3.3.32 split input/output editor and current report manual."""

    from ankieterm_blocks.config_contracts import ReportConfig
    from ankieterm_blocks.editor_support import profile_for
    from ankieterm_blocks.report_design import (
        apply_report_type_defaults,
        report_type_catalog,
        report_type_defaults,
        report_type_preset_key,
    )

    project_panel_source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(
        encoding="utf-8"
    )
    friendly_source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(
        encoding="utf-8"
    )
    graph_source = (ROOT / "ankieterm_blocks" / "graph.py").read_text(encoding="utf-8")
    planner_source = (ROOT / "ankieterm_blocks" / "report_connections.py").read_text(
        encoding="utf-8"
    )
    transform_profile = profile_for("transform")
    report_profile = profile_for("report")
    report_ports = {port.name: port for port in report_profile.get("input_ports", [])}
    report_types = {str(item.get("key")) for item in report_type_catalog()}

    manual = ROOT / f"ANKIETERM_{RELEASE_VERSION}_TUTORIAL_RAPORT_KLASTERYZACJI_KROK_PO_KROKU.md"
    manual_docx = manual.with_suffix(".docx")
    manual_pdf = manual.with_suffix(".pdf")
    manual_text = manual.read_text(encoding="utf-8") if manual.is_file() else ""

    clustering_defaults = report_type_defaults("clustering")
    preserved = apply_report_type_defaults(
        {"title": "Manual title", "description": "", "methodology": ""},
        "clustering",
        replace=False,
    )

    connection_section = project_panel_source[
        project_panel_source.index("    def _connection_widget_value(") :
        project_panel_source.index("    def _render_remove_block_editor(")
    ]
    instance_section = project_panel_source[
        project_panel_source.index("    def _render_instance_input_port_editor(") :
        project_panel_source.index("    def _render_dataset_binding_selector(")
    ]
    add_section = project_panel_source[
        project_panel_source.index("    def _render_palette(") :
        project_panel_source.index("    def _connection_widget_value(")
    ]

    checks = {
        "separate_project_connection_flows": all(
            token in connection_section
            for token in (
                "def _render_project_input_connection_editor",
                "def _render_project_output_connection_editor",
                "Connect an input",
                "Connect an output",
                "Upstream outputs",
                "Downstream inputs",
                "self.editor.bind_input",
                "self.editor.bind_inputs",
                "self.editor.disconnect",
                "include_unconfigured=True",
            )
        ) and "Quick connection" not in connection_section,
        "separate_instance_port_panels": all(
            token in instance_section
            for token in (
                "def _render_instance_input_port_editor",
                "def _render_instance_output_port_editor",
                "def _render_instance_connection_manager",
                "Input connections",
                "Output connections",
                "All connections for this block",
                "Compatible upstream outputs",
                "Compatible downstream inputs",
            )
        ) and "Quick connection" not in instance_section,
        "cardinality_aware_ui": all(
            token in project_panel_source
            for token in (
                "if target_port and target_port.multiple",
                "if port.multiple",
                "st.multiselect",
                "Replace the existing sources of the selected single inputs",
                "One output may feed several downstream inputs",
            )
        ),
        "add_wizard_separates_port_sides": all(
            token in add_section
            for token in (
                "Output of the selected block",
                "Input of the new block",
                "Output of the new block",
                "Input of the selected block",
            )
        ) and "Compatible ports" not in add_section,
        "atomic_multi_binding_service": all(
            token in graph_source
            for token in (
                "def bind_input",
                "def bind_inputs",
                "candidate = project.model_copy(deep=True)",
                "single_targets",
                "return self._save(candidate, expected)",
            )
        ),
        "guided_report_setup": all(
            token in project_panel_source
            for token in (
                "def _render_guided_report_setup",
                "build_report_setup_plan",
                "Connect selected recommended inputs",
                "Create Chart and connect it to the Report",
                "Detailed Report inputs and manual connections",
                "self.editor.connect_many",
                "self.editor.create_chart_for_report",
            )
        ),
        "report_planner": all(
            token in planner_source
            for token in (
                "class ReportSetupPlan",
                "def build_report_setup_plan",
                "missing_required_ports",
                "grouped_dataset",
                "matching",
                "charts",
                "models",
            )
        ),
        "report_input_manager": all(
            token in project_panel_source
            for token in (
                "def _render_report_input_manager",
                "def _render_report_port_binding",
                "Report inputs",
                "Report.datasets",
                "Report.charts",
                "Connect selected output",
                "Create and connect a new Chart block",
            )
        ),
        "report_ports_multiple": bool(report_ports.get("datasets"))
        and report_ports["datasets"].multiple
        and report_ports["datasets"].required
        and bool(report_ports.get("charts"))
        and report_ports["charts"].multiple
        and bool(report_ports.get("models"))
        and report_ports["models"].multiple,
        "report_types": {
            "general",
            "clustering",
            "matching",
            "survey",
            "data_quality",
            "operational",
            "custom",
        }.issubset(report_types),
        "clustering_preset": report_type_preset_key("clustering") == "clustering_segmentation"
        and clustering_defaults.get("report_type") == "clustering"
        and clustering_defaults.get("theme") == "operational"
        and preserved.get("title") == "Manual title"
        and bool(preserved.get("methodology")),
        "strict_report_contract": ReportConfig(report_type="clustering").report_type == "clustering",
        "report_type_ui": all(
            token in friendly_source
            for token in (
                "def render_report_type_setup",
                '_tr("Report type")',
                "Apply recommended settings for this report type",
                "report_type_pre_rendered",
                "general_tab, sections_tab",
            )
        ),
        "responsive_transform_actions": 'st.columns(2, gap="medium")' in friendly_source
        and "range(0, len(quick_specs), 2)" in friendly_source,
        "narrower_project_tree": "tree_ratio = [0.58, 2.42] if use_dialog else [0.52, 2.48]" in project_panel_source
        and 'tree_col, detail_col = st.columns([0.52, 2.28], gap="large")' in project_panel_source,
        "current_manual": bool(manual_text)
        and "Connect an input" in manual_text
        and "Connect an output" in manual_text
        and "Input connections" in manual_text
        and "Output connections" in manual_text
        and "Data Join" in manual_text
        and "portami wielokrotnymi" in manual_text
        and "Record Grouping.grouped_dataset" in manual_text
        and "Chart.chart" in manual_text
        and "Report.charts" in manual_text
        and "Grouping.model" in manual_text
        and "Report.models" in manual_text
        and "Run selected block with prerequisites" in manual_text,
        "manual_formats": manual_docx.is_file()
        and manual_docx.stat().st_size > 20_000
        and manual_pdf.is_file()
        and manual_pdf.stat().st_size > 100_000,
        "transform_profile_unchanged": len(transform_profile.get("input_ports", [])) == 1,
    }
    checks["verified"] = all(checks.values())
    return checks


def _chart_readability_checks() -> dict[str, Any]:
    """Verify 3.3.33 native chart rendering and responsive HTML output."""

    gallery_source = (ROOT / "ui" / "panels" / "artifact_gallery.py").read_text(
        encoding="utf-8"
    )
    executor_source = (ROOT / "ankieterm_blocks" / "executors.py").read_text(
        encoding="utf-8"
    )
    editor_source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(
        encoding="utf-8"
    )
    contract_source = (ROOT / "ankieterm_blocks" / "config_contracts.py").read_text(
        encoding="utf-8"
    )
    checks = {
        "native_plotly_gallery": "def _render_chart_mapping" in gallery_source
        and "st.plotly_chart(" in gallery_source,
        "single_and_vertical_modes": "One chart at a time" in gallery_source
        and "All charts vertically" in gallery_source,
        "no_nested_card_scrollbars": "overflow:hidden" in executor_source
        and "overflow:auto" not in executor_source[executor_source.index("def chart(") : executor_source.index("def _append_chart_specs")],
        "explicit_chart_height": "chart_height: int = Field(default=520" in contract_source
        and "default_height=f\"{chart_height}px\"" in executor_source,
        "responsive_single_column": "@media(max-width:1240px)" in executor_source
        and "Plotly.Plots.resize" in executor_source,
        "full_width_editor_preview": "preview_columns = 1" in editor_source,
        "documentation": (ROOT / "ANKIETERM_BLOCK_PLATFORM_V3.md").is_file(),
    }
    checks["verified"] = all(checks.values())
    return checks


def _ai_disclosure_and_graph_parity_checks() -> dict[str, Any]:
    """Verify transparent AI provenance, saved-view graph parity and current tutorial."""

    from ankieterm_blocks.ai_disclosure import configuration_diagnostic, usage_record
    from ankieterm_blocks.config_contracts import ReportConfig
    from survey_studio.ai import AIConfiguration

    diagnostic = configuration_diagnostic(
        AIConfiguration(provider="openai", model="gpt-test", api_key="")
    )
    fallback = usage_record(
        operation="Report narrative",
        requested=True,
        source="local",
        availability=diagnostic,
    )

    report_fields = set(ReportConfig.model_fields)
    reporting_source = (ROOT / "ankieterm_blocks" / "reporting.py").read_text(encoding="utf-8")
    graph_source = (ROOT / "ankieterm_blocks" / "graph.py").read_text(encoding="utf-8")
    editor_source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    design_source = (ROOT / "ankieterm_blocks" / "report_design.py").read_text(encoding="utf-8")

    tutorial_md = ROOT / f"ANKIETERM_{RELEASE_VERSION}_TUTORIAL_RAPORT_KLASTERYZACJI_KROK_PO_KROKU.md"
    tutorial_docx = tutorial_md.with_suffix(".docx")
    tutorial_pdf = tutorial_md.with_suffix(".pdf")
    tutorial_text = tutorial_md.read_text(encoding="utf-8") if tutorial_md.is_file() else ""
    tutorial_tokens = (
        "Edit graph and blocks",
        "Friendly configuration",
        "Ports and connections",
        "Run project",
        "Topological plan",
        "Run whole project",
        "Run PENDING and STALE",
        "Selected block only (with prerequisites)",
        "Run selected block with prerequisites",
        "Results, history and dependencies",
        "faktyczne użycie AI",
        "view.json",
    )

    checks = {
        "diagnostic_missing_key": diagnostic.get("available") is False
        and diagnostic.get("reason_code") == "missing_api_key",
        "fallback_record": fallback.outcome == "local_fallback_not_configured"
        and fallback.source == "local"
        and "API key" in fallback.detail,
        "strict_report_fields": {
            "narrative_error",
            "design_provider",
            "design_model",
            "design_error",
            "chart_plan_source",
            "chart_plan_provider",
            "chart_plan_model",
            "chart_plan_error",
            "ai_disclosure",
        }.issubset(report_fields),
        "report_disclosure_renderer": all(
            token in reporting_source
            for token in (
                "AI and automation disclosure",
                "ai_disclosure",
                "configuration_diagnostic",
                "No API key or raw prompt",
            )
        ),
        "saved_view_graph_renderer": all(
            token in reporting_source
            for token in (
                "GraphViewState.model_validate",
                "saved_project_view",
                "automatic_layout",
                "view revision",
            )
        ),
        "parallel_edge_svg": all(
            token in graph_source
            for token in (
                "pair_groups",
                "pair_indexes",
                "lane =",
                "fill-opacity=\"0.92\"",
                "viewBox=\"0 0",
            )
        ),
        "editor_disclosure": all(
            token in editor_source
            for token in (
                "AI is requested and configured",
                "AI is requested but unavailable",
                "AI is not requested",
                "AI and automation disclosure preview",
            )
        ),
        "design_provenance": all(
            token in design_source
            for token in (
                "configuration_diagnostic",
                "narrative_error",
                "chart_plan_error",
                "ai_disclosure",
            )
        ),
        "current_tutorial": bool(tutorial_text)
        and all(token in tutorial_text for token in tutorial_tokens),
        "tutorial_formats": tutorial_docx.is_file()
        and tutorial_docx.stat().st_size > 50_000
        and tutorial_pdf.is_file()
        and tutorial_pdf.stat().st_size > 100_000,
        "release_documents": all(
            (ROOT / name).is_file()
            for name in (
                f"README_DOSTAWA_{RELEASE_VERSION}.md",
                f"RELEASE_NOTES_{RELEASE_VERSION}.md",
                "ANKIETERM_BLOCK_PLATFORM_V3.md",
                f"INSTALLATION_{RELEASE_VERSION}.md",
                f"DISCORD_KROTKI_ANKIETERM_{RELEASE_VERSION}.md",
            )
        ),
        "no_secret_material": all(
            token not in tutorial_text
            for token in (
                "OPENAI_API_KEY=",
                "MML_OPENAI_API_KEY=",
                "AI_API_KEY=",
                'api_key": "',
            )
        ),
        "test_present": (ROOT / "tests" / "test_ai_disclosure_and_report_graph_3_3_34.py").is_file(),
    }
    checks["verified"] = all(checks.values())
    return checks


def _graph_layout_persistence_checks() -> dict[str, Any]:
    """Verify tree/canvas parity, overlap repair and manual-position persistence."""

    from ankieterm_blocks.graph import GraphExporter
    from ankieterm_blocks.models import BlockInstance, GraphViewState, NodeViewState, ProjectGraph
    from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository

    with tempfile.TemporaryDirectory(prefix="ankieterm-graph-layout-") as temp_dir:
        paths = PlatformPaths(Path(temp_dir))
        library = LibraryRepository(paths)
        projects = ProjectRepository(paths)
        source = BlockInstance(
            instance_id="z-source",
            definition_id="def-source",
            definition_version=1,
            name="Source",
        )
        model = BlockInstance(
            instance_id="a-model",
            definition_id="def-model",
            definition_version=1,
            name="Model",
        )
        transform = BlockInstance(
            instance_id="m-transform",
            definition_id="def-transform",
            definition_version=1,
            name="Transform",
        )
        project = ProjectGraph(
            project_id="layout-verifier",
            name="Layout verifier",
            instances={
                source.instance_id: source,
                model.instance_id: model,
                transform.instance_id: transform,
            },
        )
        projects.create(project)
        stale = GraphViewState(
            project_id=project.project_id,
            graph_revision=project.graph_revision,
            layout_version=2,
            nodes={
                source.instance_id: NodeViewState(x=80.0, y=80.0),
                model.instance_id: NodeViewState(x=80.0, y=80.0),
                # The third project instance deliberately has no presentation
                # node, reproducing the reported tree/canvas divergence.
            },
        )
        projects.save_view(stale)

        exporter = GraphExporter(library)
        repaired, changed = exporter.reconcile_view(project, projects.get_view(project.project_id))
        saved = projects.save_view(repaired)
        reloaded = projects.get_view(project.project_id)
        assert reloaded is not None

        node_ids_match = set(reloaded.nodes) == set(project.instances)
        no_overlaps = all(
            not exporter._positions_overlap(reloaded.nodes[left], reloaded.nodes[right])
            for index, left in enumerate(reloaded.nodes)
            for right in list(reloaded.nodes)[index + 1 :]
        )

        # Simulate a real user move, followed by a delayed viewport-only callback
        # carrying stale node coordinates. Pan/zoom persistence may update the
        # viewport but must not put the block back at its old position.
        moved = projects.save_node_positions(
            project.project_id,
            {source.instance_id: NodeViewState(x=643.0, y=377.0, manual=True)},
            graph_revision=project.graph_revision,
        )
        stale_viewport = stale.model_copy(deep=True)
        stale_viewport.viewport.x = 120.0
        stale_viewport.viewport.y = -40.0
        stale_viewport.viewport.zoom = 1.15
        projects.save_view(stale_viewport, increment_revision=False)
        after_viewport = projects.get_view(project.project_id)
        assert after_viewport is not None
        manual_position_persisted = (
            after_viewport.nodes[source.instance_id].x == 643.0
            and after_viewport.nodes[source.instance_id].y == 377.0
            and after_viewport.nodes[source.instance_id].manual is True
        )
        viewport_merged = (
            after_viewport.viewport.x == 120.0
            and after_viewport.viewport.y == -40.0
            and after_viewport.viewport.zoom == 1.15
            and after_viewport.view_revision == moved.view_revision
        )

    frontend = (
        ROOT
        / "ankieterm_blocks"
        / "graph_component"
        / "frontend"
        / "build"
        / "index.html"
    ).read_text(encoding="utf-8")
    pointermove = frontend[
        frontend.index("svg.addEventListener('pointermove'") : frontend.index("svg.addEventListener('pointerup'")
    ]
    drag_event_not_overwritten = all(
        token in frontend
        for token in (
            "suppressClickNode",
            "completed.moved",
            "performance.now()<suppressClickUntil",
            "value('move'",
            "function finishDrag",
            "refreshDraggedNode(n)",
            "window.addEventListener('pointerup'",
            "lostpointercapture",
            "manual:true",
        )
    ) and "render()" not in pointermove
    checks = {
        "reconciliation_changed_stale_view": bool(changed),
        "layout_version_upgraded": saved.layout_version == GraphExporter.LAYOUT_VERSION,
        "tree_and_canvas_node_ids_match": node_ids_match,
        "overlapping_nodes_repaired": no_overlaps,
        "manual_position_persisted": manual_position_persisted,
        "viewport_callback_merges_only_viewport": viewport_merged,
        "drag_move_not_replaced_by_click": drag_event_not_overwritten,
    }
    checks["verified"] = all(checks.values())
    return checks


def _grouping_studio_and_ai_compat_checks() -> dict[str, Any]:
    """Validate the ordinary-user grouping form and OpenAI compatibility retry."""

    from ankieterm_blocks.config_contracts import validate_block_config
    from ankieterm_blocks.grouping_engine import (
        SUPPORTED_GROUPING_ALGORITHMS,
        fit_grouping_encoder,
        fit_grouping_model,
    )

    editor_source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    engine_source = (ROOT / "ankieterm_blocks" / "grouping_engine.py").read_text(encoding="utf-8")
    ai_source = (ROOT / "survey_studio" / "ai.py").read_text(encoding="utf-8")
    i18n_ai_source = (ROOT / "core" / "i18n_autofill.py").read_text(encoding="utf-8")

    required_editor_tokens = (
        "Record Grouping Studio",
        "Clustering algorithm",
        "Number of groups",
        "Distance measure",
        "Features used for grouping",
        "Scaling method",
        "Quality measures to calculate",
        "Run grouping preview",
    )
    config = validate_block_config(
        "grouping",
        {
            "algorithm": "kmeans",
            "n_clusters": 3,
            "feature_columns": ["x", "kind"],
            "scaling_method": "standard",
            "distance_metric": "euclidean",
            "evaluation_metrics": ["silhouette", "calinski_harabasz", "davies_bouldin"],
        },
    )
    frame = pd.DataFrame(
        {
            "x": [0.0, 0.1, 0.2, 5.0, 5.1, 5.2, 10.0, 10.1, 10.2],
            "kind": ["A"] * 3 + ["B"] * 3 + ["C"] * 3,
        }
    )
    prepared = fit_grouping_encoder(frame, config["feature_columns"], config)
    fitted = fit_grouping_model(prepared.matrix, config)
    checks = {
        "native_editor_present": all(token in editor_source for token in required_editor_tokens),
        "algorithms_exposed": set(SUPPORTED_GROUPING_ALGORITHMS)
        == {"kmeans", "mini_batch_kmeans", "agglomerative", "dbscan", "birch", "pycaret"},
        "contract_has_algorithm_and_quality": all(
            key in config
            for key in (
                "algorithm", "n_clusters", "distance_metric", "feature_columns",
                "categorical_encoding", "scaling_method", "evaluation_metrics",
            )
        ),
        "engine_executes": len(fitted.labels) == len(frame) and int(fitted.quality.get("cluster_count") or 0) >= 1,
        "single_preview_runtime_engine": "fit_grouping_model" in editor_source and "fit_grouping_model" in engine_source,
        "openai_temperature_retry": all(
            token in ai_source
            for token in (
                "_unsupported_openai_parameters",
                "_unsupported_parameter(exc, \"temperature\")",
                "retry_request.pop(\"temperature\", None)",
                "ai.openai.parameter_omitted",
            )
        ),
        "i18n_temperature_retry": "unsupported parameter" in i18n_ai_source.casefold()
        and "temperature" in i18n_ai_source.casefold(),
        "sklearn_dependency_declared": "scikit-learn" in (ROOT / "requirements.txt").read_text(encoding="utf-8"),
    }
    checks["verified"] = all(bool(value) for value in checks.values())
    return checks


def _runtime_artifact_persistence_checks() -> dict[str, Any]:
    """Validate responsive, atomic multi-output persistence after block logic completes."""

    import time

    from ankieterm_blocks.models import ExecutionMode, RuntimeStatus, StepExecution
    from ankieterm_blocks.runtime import ProjectRuntime
    from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS, install_samples
    from ankieterm_blocks.storage import (
        ArtifactRepository,
        ExecutionRepository,
        LibraryRepository,
        PlatformPaths,
        ProjectRepository,
    )

    runtime_source = (ROOT / "ankieterm_blocks" / "runtime.py").read_text(encoding="utf-8")
    storage_source = (ROOT / "ankieterm_blocks" / "storage.py").read_text(encoding="utf-8")
    models_source = (ROOT / "ankieterm_blocks" / "models.py").read_text(encoding="utf-8")
    ui_source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")

    legacy_step = StepExecution.model_validate({"instance_id": "legacy", "progress": 0.68})
    source_data = ROOT / "examples" / "block_platform" / "data"
    observed: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix=f"ankieterm-{RELEASE_VERSION}-persistence-") as temp_dir:
        base = Path(temp_dir)
        shutil.copytree(source_data, base / "examples" / "block_platform" / "data", dirs_exist_ok=True)
        paths = PlatformPaths(base)
        library = LibraryRepository(paths)
        projects = ProjectRepository(paths)
        install_samples(library, projects)
        artifacts = ArtifactRepository(projects)
        executions = ExecutionRepository(projects)
        runtime = ProjectRuntime(library, projects, artifacts, executions)
        runtime.artifact_heartbeat_seconds = 0.05
        original = runtime._persist_output

        def slow_persist(*args, **kwargs):
            instance = args[2]
            port_name = args[4]
            if instance.instance_id == "cl_group" and port_name == "grouped_dataset":
                time.sleep(0.30)
            return original(*args, **kwargs)

        runtime._persist_output = slow_persist  # type: ignore[method-assign]

        def update(execution, _project) -> None:
            step = execution.steps.get("cl_group")
            if step and step.message:
                observed.append(
                    {
                        "progress": float(step.progress),
                        "stage": str(step.stage),
                        "message": str(step.message),
                        "output": str(step.current_output_port),
                        "output_index": int(step.current_output_index),
                        "total_outputs": int(step.total_outputs),
                    }
                )

        execution = runtime.run(
            SAMPLE_PROJECT_IDS["clustering"],
            mode=ExecutionMode.ALL,
            on_update=update,
        )
        grouped_artifacts = [
            item
            for item in artifacts.list(SAMPLE_PROJECT_IDS["clustering"])
            if item.instance_id == "cl_group"
        ]
        payload_dir = projects.project_dir(SAMPLE_PROJECT_IDS["clustering"]) / "artifacts" / "payloads"
        no_temporary_payloads_left = (
            payload_dir.is_dir()
            and not list(payload_dir.glob("*.tmp"))
            and not list(payload_dir.glob(".*.tmp"))
        )

    checks = {
        "legacy_execution_payload_supported": legacy_step.stage == "" and legacy_step.total_outputs == 0,
        "runtime_heartbeat_implementation": all(
            token in runtime_source
            for token in (
                "_persist_output_with_heartbeat",
                "the application is still working",
                "preparing_outputs",
                "saving_output",
                "publishing_metadata",
                "Another execution of this project is already active",
                "durable=False",
            )
        ),
        "atomic_payload_writes": all(
            token in runtime_source for token in ("_atomic_bytes", "_atomic_copy", "_atomic_dataframe_csv", "os.replace")
        ),
        "non_durable_progress_checkpoint_supported": all(
            token in storage_source for token in ("durable: bool = True", "if durable:", "durable=durable")
        ),
        "persistence_fields_in_model": all(
            token in models_source
            for token in (
                "stage: str = \"\"",
                "current_output_port",
                "total_outputs",
                "persistence_elapsed_seconds",
                "last_heartbeat_at",
            )
        ),
        "ui_exposes_stage": all(
            token in ui_source for token in (
                'getattr(step, "stage", "")',
                'replace("_", " ")',
                'stage_text',
            )
        ),
        "grouping_completed": execution.status == RuntimeStatus.READY and not execution.error,
        "heartbeat_observed": any(
            item["stage"] == "saving_output" and "still working" in item["message"]
            for item in observed
        ),
        "all_grouping_outputs_persisted": len(grouped_artifacts) == 3,
        "artifact_persistence_metadata": bool(grouped_artifacts)
        and all(
            int(item.metadata.get("payload_bytes") or 0) > 0
            and "persistence_seconds" in item.metadata
            for item in grouped_artifacts
        ),
        "no_temporary_payloads_left": no_temporary_payloads_left,
    }
    checks["observed_updates"] = observed[-20:]
    checks["verified"] = all(bool(value) for key, value in checks.items() if key != "observed_updates")
    return checks


def _debug_control_checks() -> dict[str, Any]:
    from core import debug as D

    original_active = D.is_active()
    original_channel = D.get_channel()
    try:
        D.ui_clear()
        D.set_channel("ui")
        D.set_active(False)
        D.info("hidden")
        D.ui_note("hidden-note")
        D.dbg_kv("hidden-kv", {"x": 1})
        silent_while_disabled = D.ui_lines() == []

        D.set_active(True)
        D.info("visible")
        collected_while_enabled = bool(D.ui_lines())
        before = len(D.ui_lines())
        D.set_active(False)
        D.info("hidden-after")
        D.ui_note("hidden-note-after")
        stopped_after_disable = len(D.ui_lines()) == before
    finally:
        D.ui_clear()
        D.set_channel(original_channel)
        D.set_active(original_active)

    kernel = (ROOT / "core" / "kernel.py").read_text(encoding="utf-8")
    widgets = (ROOT / "ui" / "widgets.py").read_text(encoding="utf-8")
    panel = (ROOT / "ui" / "panels" / "debug_console_panel.py").read_text(encoding="utf-8")
    checks = {
        "silent_while_disabled": silent_while_disabled,
        "collected_while_enabled": collected_while_enabled,
        "stopped_after_disable": stopped_after_disable,
        "persisted_state_applied_early": 'self.state.get("debug.active"' in kernel
        and kernel.index("self._sync_debug_preferences()", kernel.index("def run(self)"))
        < kernel.index("self._layout_name.get", kernel.index("def run(self)")),
        "no_forced_debug_true": 'D.setup_debug(enabled=True' not in kernel,
        "explicit_admin_override_only": "ANKIETERM_DEBUG_FORCE" in kernel,
        "widget_audit_gated": "ANKIETERM_WIDGET_AUDIT_FORCE" in widgets and "D.is_active()" in widgets,
        "panel_defaults_inactive": "active: bool = False" in panel,
        "panel_explains_disabled_state": "Debug collection is disabled" in panel,
    }
    checks["verified"] = all(bool(value) for value in checks.values())
    return checks


def _ai_advice_application_checks() -> dict[str, Any]:
    """Verify Generate -> Review -> Apply -> Save-ready drafts without Streamlit."""

    from ankieterm_blocks.ai_assistance import (
        apply_assistance_changes,
        execute_assistance,
        pending_config_envelope,
        resolve_pending_config,
    )
    from ankieterm_blocks.assistance_application import (
        apply_chart_plan,
        apply_chart_suggestion,
        apply_form_draft,
        apply_report_chart_plan,
        apply_report_narrative,
    )
    from ankieterm_blocks.config_contracts import CONFIG_MODELS, validate_block_config
    from survey_studio.domain import ChartSpec, NarrativePlan, Question, SurveyDraftPlan

    frame = pd.DataFrame(
        {
            "age": ["18-24", "25-34", None, "35-44"],
            "score": [1.0, 2.5, None, 4.0],
            "category": ["A", "B", "A", "C"],
            "email": ["a@example.invalid", "b@example.invalid", None, "d@example.invalid"],
        }
    )
    implementation_results: dict[str, bool] = {}
    with tempfile.TemporaryDirectory(prefix=f"ankieterm-{RELEASE_VERSION}-ai-apply-") as temp_dir:
        workspace = Path(temp_dir)
        for implementation, model in sorted(CONFIG_MODELS.items()):
            try:
                config = model().model_dump(mode="python")
                execution = execute_assistance(
                    implementation=implementation,
                    config=config,
                    frame=frame,
                    frames={"dataset": frame, "right": frame.copy()},
                    workspace_dir=workspace,
                    mode="local",
                    goal="Prepare a conservative and reviewable configuration.",
                    context_scope="profile",
                )
                applied = apply_assistance_changes(implementation, config, execution.plan.changes)
                implementation_results[implementation] = (
                    execution.source == "local"
                    and validate_block_config(implementation, applied) == applied
                )
            except Exception:
                implementation_results[implementation] = False

    base_chart = validate_block_config("chart", {})
    chart_draft = apply_chart_suggestion(
        base_chart,
        ChartSpec(title="Suggested chart", chart_type="bar", x="category", aggregation="count"),
    )
    envelope = pending_config_envelope(base_chart, chart_draft, source="local", operation="chart advice")
    active, active_state = resolve_pending_config(base_chart, envelope)
    saved, saved_state = resolve_pending_config(chart_draft, envelope)
    changed_base = {**base_chart, "dashboard_title": "External revision"}
    stale, stale_state = resolve_pending_config(changed_base, envelope)

    planned = apply_chart_plan(
        base_chart,
        [
            ChartSpec(title="Counts", chart_type="bar", x="category", aggregation="count"),
            ChartSpec(title="Scores", chart_type="histogram", x="score", aggregation="none"),
        ],
    )
    form = apply_form_draft(
        validate_block_config("form_schema", {}),
        SurveyDraftPlan(
            title="Course feedback",
            questions=[Question(label="How useful was the course?", question_type="rating", required=True)],
        ),
        goal="Collect course feedback.",
    )
    report = apply_report_narrative(
        validate_block_config("report", {}),
        NarrativePlan(
            executive_summary="Three groups were found.",
            findings=["Group 0 is the largest."],
            risks=["The result depends on selected features."],
            recommendations=["Review profiles with a domain expert."],
        ),
        source="local",
    )
    report = apply_report_chart_plan(
        report,
        [ChartSpec(title="Group sizes", chart_type="bar", x="_group_id", aggregation="count")],
        source="local",
    )
    fields = [
        field
        for section in form.get("form_schema", {}).get("sections", [])
        for field in section.get("fields", [])
    ]
    friendly_source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    review_source = (ROOT / "ankieterm_blocks" / "assistance_review.py").read_text(encoding="utf-8")
    workspace_source = (ROOT / "ui" / "panels" / "project_workspace_panel.py").read_text(encoding="utf-8")
    storage_source = (ROOT / "ankieterm_blocks" / "storage.py").read_text(encoding="utf-8")
    checks = {
        "all_native_contracts_accept_applied_local_advice": bool(implementation_results)
        and all(implementation_results.values()),
        "native_contract_count": len(implementation_results),
        "per_implementation": implementation_results,
        "pending_draft_survives_rerun": active_state == "active"
        and active.get("spec", {}).get("title") == "Suggested chart",
        "pending_draft_detects_saved_state": saved_state == "saved" and saved == chart_draft,
        "pending_draft_rejects_external_revision": stale_state == "stale"
        and stale.get("dashboard_title") == "External revision",
        "chart_plan_updates_primary_and_collection": planned.get("spec") == planned.get("specs", [None])[0]
        and len(planned.get("specs") or []) == 2,
        "form_draft_updates_native_fields": bool(fields)
        and fields[0].get("label") == "How useful was the course?",
        "report_advice_updates_narrative_and_charts": report.get("executive_summary") == "Three groups were found."
        and len(report.get("charts") or []) == 1,
        "universal_collapsible_ai_control": "Assistance and AI settings" in friendly_source
        and "AIAssistanceDecorator(" in friendly_source,
        "specialised_ai_controls_collapsible": all(
            token in friendly_source
            for token in (
                "Chart advice and AI planning",
                "Generate or extend the form with AI",
                "AI Report Studio",
                "Report-local chart assistance",
                "Narrative assistance and runtime AI",
            )
        ),
        "per_chart_friendly_editor_present": friendly_source.count("_chart_spec_expander_editor(") >= 3
        and "Apply selected suggestion to the editor" in friendly_source
        and "Apply the whole plan as the chart set" in friendly_source,
        "friendly_ai_review_before_expert_json": all(
            token in friendly_source
            for token in (
                "Column rename suggestions",
                "Value normalisation suggestions",
                "Column model suggestions",
                "Complete technical proposal JSON — expert use only",
            )
        )
        and "column_mapping_review_rows" in review_source
        and "value_mapping_review_rows" in review_source
        and "data_model_review_rows" in review_source,
        "permission_resilient_project_workspace": all(
            token in workspace_source
            for token in (
                "_render_storage_access_error",
                "Retry project workspace",
                "building the project catalog",
                "rendering this project view",
            )
        )
        and "def access_errors" in storage_source
        and "List releases without creating directories during a read-only view" in storage_source,
    }
    checks["verified"] = all(
        bool(value)
        for key, value in checks.items()
        if key not in {"native_contract_count", "per_implementation"}
    )
    return checks


def _chart_design_and_unicode_transport_checks() -> dict[str, Any]:
    """Verify executable WYSIWYG chart proposals and safe AI headers."""

    from ankieterm_blocks.chart_design import (
        chart_quick_editor_rows,
        chart_specs_from_quick_editor,
        complete_chart_plan,
    )
    from core.http_header_safety import openai_header_issues

    frame = pd.DataFrame(
        {
            "age_band": ["18-24", "25-34", "35-44", "25-34"],
            "education_level": ["basic", "higher", "secondary", "higher"],
            "score": [1.0, 2.5, 4.0, 3.0],
            "value": [10, 20, 30, 40],
        }
    )
    completion = complete_chart_plan(
        [{"title": "AI bar", "chart_type": "bar", "aggregation": "count"}],
        frame,
        local_suggestions=[
            {"title": "Score distribution", "chart_type": "histogram", "x": "score", "aggregation": "none"},
            {"title": "Score versus value", "chart_type": "scatter", "x": "score", "y": "value", "aggregation": "none"},
            {"title": "Education", "chart_type": "bar", "x": "education_level", "aggregation": "count"},
        ],
        minimum=4,
        maximum=6,
    )
    first = completion.specs[0] if completion.specs else {}
    quick_rows = chart_quick_editor_rows(completion.specs)
    if quick_rows:
        quick_rows[0]["title"] = "Edited in WYSIWYG table"
        quick_rows[0]["x"] = "education_level"
    edited = chart_specs_from_quick_editor(completion.specs, quick_rows)
    bad_key_issues = openai_header_issues(api_key="sk-demo—copied-label")
    friendly_source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    chart_design_source = (ROOT / "ankieterm_blocks" / "chart_design.py").read_text(encoding="utf-8")
    ai_source = (ROOT / "survey_studio" / "ai.py").read_text(encoding="utf-8")
    header_source = (ROOT / "core" / "http_header_safety.py").read_text(encoding="utf-8")

    checks = {
        "incomplete_ai_bar_repaired_with_real_x": bool(first.get("x"))
        and first.get("x") in frame.columns,
        "sparse_ai_plan_supplemented": len(completion.specs) >= 4
        and completion.supplemented_count >= 1,
        "all_completed_charts_use_existing_columns": all(
            value in (None, "", "__studio_one_hot_value__", "__studio_one_hot_label__") or value in frame.columns
            for spec in completion.specs
            for value in (spec.get("x"), spec.get("y"), spec.get("color"))
        ),
        "quick_table_changes_are_executable_draft": bool(edited)
        and edited[0].get("title") == "Edited in WYSIWYG table"
        and edited[0].get("x") == "education_level",
        "wysiwyg_chart_editor_present": all(
            token in friendly_source
            for token in (
                "def _chart_quick_table_editor",
                "Review the proposed charts",
                "Replace chart set with selected proposals",
                "Append selected proposals to current charts",
                "Charts produced by this block",
                "Synchronize these detailed parameters with the quick table",
                "Common chart parameters",
            )
        ),
        "chart_plan_repair_is_shared_pure_service": all(
            token in chart_design_source
            for token in (
                "def repair_chart_spec",
                "def complete_chart_plan",
                "def chart_quick_editor_rows",
                "def chart_specs_from_quick_editor",
            )
        ),
        "ai_prompt_requires_executable_axes": all(
            token in ai_source
            for token in (
                "nigdy nie zwracaj pustego wykresu",
                "Dla scatter ustaw dwa różne",
                "Dla histogram zawsze ustaw numeryczne x",
            )
        ),
        "unicode_header_diagnostic_is_secret_safe": bool(bad_key_issues)
        and bad_key_issues[0].reason_code == "non_ascii_header_value"
        and "U+2014" in bad_key_issues[0].detail
        and "sk-demo" not in bad_key_issues[0].detail,
        "unicode_prompts_remain_supported": "Unicode remains fully supported in prompts" in header_source,
    }
    checks["verified"] = all(bool(value) for value in checks.values())
    return checks


def _transform_ai_canonicalization_checks() -> dict[str, Any]:
    """Verify that provider vocabulary becomes an executable transform plan."""

    from ankieterm_blocks.ai_assistance import _validate_assistance_plan, apply_assistance_changes
    from ankieterm_blocks.ai_history import (
        append_assistance_attempt,
        make_assistance_attempt,
        read_assistance_attempts,
    )
    from ankieterm_blocks.config_contracts import validate_block_config
    from ankieterm_blocks.data_transformations import apply_transform_operations
    from survey_studio.ai import StructuredBlockConfigPlan, StructuredConfigChange

    def change(path: str, value: Any) -> StructuredConfigChange:
        return StructuredConfigChange(
            path=path,
            value_json=json.dumps(value, ensure_ascii=False),
            reason="verifier",
            confidence=0.9,
        )

    base = {"operations": [], "strict": True, "on_error": "stop", "reset_index": True}
    validated = validate_block_config(
        "transform",
        {
            **base,
            "operations": [
                {
                    "type": "impute_categorical",
                    "columns": ["fav_place"],
                    "strategy": "most_frequent",
                }
            ],
        },
    )
    full_plan = StructuredBlockConfigPlan(
        summary="Provider vocabulary",
        changes=[
            change(
                "/operations",
                [
                    {
                        "operation_type": "impute_categorical",
                        "target_columns": ["fav_place"],
                        "strategy": "most_frequent",
                        "description": "provider explanation",
                    }
                ],
            )
        ],
    )
    canonical, repairs = _validate_assistance_plan(
        "transform", base, full_plan, goal="Uzupełnij braki najczęstszą kategorią."
    )
    applied = apply_assistance_changes("transform", base, canonical.changes)

    split_plan = StructuredBlockConfigPlan(
        changes=[
            change("/operations/0/type", "impute_categorical"),
            change("/operations/0/columns", ["fav_place"]),
            change("/operations/0/strategy", "most_frequent"),
        ]
    )
    split_canonical, _ = _validate_assistance_plan(
        "transform", base, split_plan, goal="Uzupełnij braki."
    )
    split_applied = apply_assistance_changes("transform", base, split_canonical.changes)

    removal_plan = StructuredBlockConfigPlan(changes=full_plan.changes)
    removal_canonical, _ = _validate_assistance_plan(
        "transform", base, removal_plan, goal="Usuń rekordy z pustym fav_place."
    )
    removal_applied = apply_assistance_changes("transform", base, removal_canonical.changes)

    frame = pd.DataFrame(
        {"fav_place": pd.Series(["W górach", None, "Nad wodą"], dtype="category")}
    )
    filled, _ = apply_transform_operations(
        frame,
        [{"type": "fillna", "columns": ["fav_place"], "strategy": "constant", "value": "<BRAK>"}],
        strict=True,
    )
    removed, _ = apply_transform_operations(
        frame,
        [{"type": "drop_missing_rows", "columns": ["fav_place"]}],
        strict=True,
    )

    with tempfile.TemporaryDirectory(prefix=f"ankieterm-{RELEASE_VERSION}-ai-history-") as temp_dir:
        history = Path(temp_dir) / "history" / "ai_assistance.jsonl"
        attempt = make_assistance_attempt(
            implementation="transform",
            phase="proposal_validation",
            source="none",
            requested_ai=True,
            provider="openai",
            model="verifier-model",
            outcome="failed",
            error="invalid provider vocabulary",
            attempt_id="verifier-attempt",
            project_id="project-verifier",
            instance_id="transform-verifier",
            definition_id="def-transform-verifier",
        )
        history_saved = append_assistance_attempt(history, attempt)
        records = read_assistance_attempts(history)

    friendly_source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    checks = {
        "strict_contract_aliases_are_canonical": validated["operations"][0]["type"] == "fillna"
        and validated["operations"][0]["strategy"] == "mode",
        "complete_proposal_is_non_empty_and_executable": bool(applied["operations"])
        and applied["operations"][0]["type"] == "fillna"
        and applied["operations"][0]["strategy"] == "mode"
        and bool(repairs),
        "split_pointer_proposal_builds_first_operation": bool(split_applied["operations"])
        and split_applied["operations"][0]["type"] == "fillna",
        "remove_intent_becomes_drop_missing_rows": removal_applied["operations"][0]["type"]
        == "drop_missing_rows",
        "categorical_new_marker_is_safe": filled["fav_place"].tolist()
        == ["W górach", "<BRAK>", "Nad wodą"]
        and "<BRAK>" in filled["fav_place"].cat.categories,
        "drop_missing_rows_really_removes_rows": len(removed) == 2
        and int(removed["fav_place"].isna().sum()) == 0,
        "failed_ai_attempt_is_durable": history_saved
        and bool(records)
        and records[-1].get("outcome") == "failed",
        "history_visible_in_native_editor": all(
            token in friendly_source
            for token in (
                "Generation, validation and Apply attempts",
                "Applied and saved AI disclosure",
                "_record_assistance_attempt",
            )
        ),
    }
    checks["verified"] = all(bool(value) for value in checks.values())
    return checks


def _ai_grouping_chart_regression_checks() -> dict[str, Any]:
    """Verify categorical AI, grouping and chart editor regressions."""

    import numpy as np
    import pandas as pd

    from ankieterm_blocks import ai_assistance
    from ankieterm_blocks.ai_assistance import apply_assistance_changes
    from ankieterm_blocks.chart_design import (
        chart_quick_editor_rows,
        chart_specs_from_quick_editor,
        normalize_chart_orientation,
        repair_chart_spec,
    )
    from ankieterm_blocks.grouping_engine import fit_grouping_model
    from ankieterm_blocks.matching import fit_encoder, transform_with_encoder
    from survey_studio.ai import StructuredBlockConfigPlan, StructuredConfigChange
    from survey_studio.domain import ChartSpec
    from survey_studio.profiling import ProfilingService

    frame = pd.DataFrame(
        {"fav_place": pd.Series(["W górach", None, "Nad wodą"], dtype="category")}
    )
    profile = ProfilingService().profile(frame)
    encoded = fit_encoder(frame, ["fav_place"])
    transformed = transform_with_encoder(frame, encoded.model)

    grouping_config: dict[str, Any] = {
        "algorithm": "kmeans",
        "n_clusters": 3,
        "auto_select_clusters": False,
        "min_clusters": 2,
        "max_clusters": 10,
        "selection_metric": "silhouette",
        "feature_columns": ["age", "fav_place"],
        "exclude_columns": [],
        "numeric_missing_strategy": "median",
        "categorical_missing_strategy": "constant",
        "categorical_missing_value": "<missing>",
        "categorical_encoding": "one_hot",
        "scale": True,
        "scaling_method": "standard",
        "distance_metric": "euclidean",
        "evaluation_distance_metric": "euclidean",
        "evaluation_metrics": ["silhouette"],
        "seed": 42,
        "max_iter": 200,
        "initialization": "k-means++",
        "n_init": 10,
        "tolerance": 0.0001,
        "batch_size": 256,
        "linkage": "ward",
        "eps": 0.5,
        "min_samples": 5,
        "minkowski_p": 2.0,
        "birch_threshold": 0.5,
        "birch_branching_factor": 50,
        "pycaret_estimator": "kmeans",
        "fallback_to_kmeans": True,
        "group_column": "_group_id",
    }
    plan = StructuredBlockConfigPlan(
        summary="grouping",
        changes=[
            StructuredConfigChange(path="/algorithm", value_json="KMeans", reason="", confidence=0.9),
            StructuredConfigChange(path="/distance_metric", value_json="L2", reason="", confidence=0.9),
            StructuredConfigChange(path="/selection_metric", value_json="silhouette_score", reason="", confidence=0.9),
            StructuredConfigChange(path="/categorical_encoding", value_json="one-hot", reason="", confidence=0.9),
            StructuredConfigChange(path="/scaling_method", value_json="standard_scaler", reason="", confidence=0.9),
            StructuredConfigChange(path="/n_clusters", value_json="5", reason="", confidence=0.9),
            StructuredConfigChange(path="/scale", value_json="yes", reason="", confidence=0.9),
        ],
    )
    canonical, repairs = ai_assistance._validate_assistance_plan(
        "grouping", grouping_config, plan, goal="Podziel dane na pięć grup KMeans."
    )
    applied = apply_assistance_changes("grouping", grouping_config, canonical.changes)

    matrix = np.asarray(
        [
            [0.0, 0.0], [0.1, 0.0], [0.0, 0.1],
            [5.0, 5.0], [5.1, 5.0], [5.0, 5.1],
            [10.0, 0.0], [10.1, 0.0], [10.0, 0.1],
        ],
        dtype=float,
    )
    fitted = fit_grouping_model(matrix, grouping_config)

    chart_frame = pd.DataFrame({"group": ["A", "B", "A"], "score": [1, 2, 3]})
    repaired, _ = repair_chart_spec(
        {
            "title": "Groups",
            "chart_type": "bar",
            "x": "group",
            "aggregation": "count",
            "orientation": "null",
        },
        chart_frame,
    )
    rows = chart_quick_editor_rows([{**repaired, "orientation": "null"}])
    merged = chart_specs_from_quick_editor([repaired], [{**rows[0], "orientation": None}])

    friendly_source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    start = friendly_source.index("def _chart_spec_expander_editor(")
    end = friendly_source.index("\ndef _chart_editor(", start)
    chart_editor_body = friendly_source[start:end]

    checks = {
        "categorical_profile_safe": any(
            item.get("value") == "<BRAK>" for item in profile["columns"][0]["top_values"]
        ) and "<BRAK>" not in frame["fav_place"].cat.categories,
        "categorical_matching_safe": transformed.matrix.shape == encoded.matrix.shape,
        "grouping_bare_scalar_canonicalized": applied.get("algorithm") == "kmeans"
        and applied.get("distance_metric") == "euclidean"
        and applied.get("selection_metric") == "silhouette"
        and applied.get("categorical_encoding") == "one_hot"
        and applied.get("scaling_method") == "standard"
        and applied.get("n_clusters") == 5
        and applied.get("scale") is True
        and bool(repairs),
        "all_three_grouping_metrics": fitted.quality.get("configured_metrics") == ["silhouette"]
        and fitted.quality.get("requested_metrics") == [
            "silhouette", "calinski_harabasz", "davies_bouldin"
        ]
        and all(fitted.quality.get(key) is not None for key in (
            "silhouette", "calinski_harabasz", "davies_bouldin"
        )),
        "chart_orientation_null_safe": ChartSpec.model_validate({"orientation": "null"}).orientation == "v"
        and ChartSpec.model_validate({"orientation": "horizontal"}).orientation == "h"
        and normalize_chart_orientation("null", chart_type="horizontal_bar") == "h"
        and repaired.get("orientation") == "v"
        and rows[0].get("orientation") == "v"
        and merged[0].get("orientation") == "v",
        "dual_chart_editing": all(
            token in chart_editor_body
            for token in (
                'item["title"] =', 'item["chart_type"] =', 'item["x"] =', 'item["y"] =',
                'item["color"] =', 'item["aggregation"] =', 'item["orientation"] =',
                'item["top_n"] =', 'action = "sync"',
                "Synchronize these detailed parameters with the quick table",
            )
        ),
    }
    checks["verified"] = all(bool(value) for value in checks.values())
    return checks

def _shared_dataset_context_checks() -> dict[str, Any]:
    """Verify SharedVar coordination and deterministic grouped-dataset selection."""

    from ankieterm_blocks.config_contracts import validate_block_config
    from ankieterm_blocks.dataset_context import (
        publish_shared_input_context,
        select_primary_frame,
        set_shared_primary_dataset_ref,
        shared_input_context_key,
        shared_primary_dataset_ref,
    )
    from core.app_state import AppState

    state = AppState.instance()
    old_store = dict(state._store)
    old_persistent = set(state._persistent_keys)
    try:
        state._store.clear()
        state._persistent_keys.clear()
        matching = pd.DataFrame({"source_record": [1], "candidate_record": [2], "final_score": [0.8]})
        matching.attrs.update(
            ankieterm_source_label="Matching.matching",
            ankieterm_source_id="cl_match",
            ankieterm_source_port="matching",
            ankieterm_artifact_type="matching_result",
            ankieterm_input_port="datasets",
        )
        grouped = pd.DataFrame({"age_band": ["25-34"], "_group_id": [2]})
        grouped.attrs.update(
            ankieterm_source_label="Grouping.grouped_dataset",
            ankieterm_source_id="cl_group",
            ankieterm_source_port="grouped_dataset",
            ankieterm_artifact_type="grouped_dataset",
            ankieterm_input_port="datasets",
            ankieterm_group_column="_group_id",
        )
        selected_ref, selected, descriptors = select_primary_frame(
            {"matching": matching, "grouped": grouped},
            {"report_type": "clustering", "group_column": "_group_id"},
        )
        published = publish_shared_input_context(
            "verify-project", "verify-report", {"matching": matching, "grouped": grouped}
        )
        set_shared_primary_dataset_ref("verify-project", "verify-report", selected_ref)
        contract = validate_block_config(
            "report",
            {
                "report_type": "clustering",
                "primary_dataset_ref": selected_ref,
                "group_column": "_group_id",
            },
        )
        checks = {
            "grouped_dataset_selected": selected is grouped and selected_ref == "cl_group::grouped_dataset",
            "group_column_visible": selected is not None and "_group_id" in selected.columns,
            "shared_context_published": state.get(shared_input_context_key("verify-project", "verify-report")) == published,
            "shared_selection_published": shared_primary_dataset_ref("verify-project", "verify-report") == selected_ref,
            "raw_frames_not_copied": all(not isinstance(value, pd.DataFrame) for value in state._store.values()),
            "contract_fields": contract.get("primary_dataset_ref") == selected_ref and contract.get("group_column") == "_group_id",
            "descriptors_include_group": any(item.get("group_column") == "_group_id" for item in descriptors),
            "test_present": (ROOT / "tests" / "test_shared_dataset_context_3_3_50.py").is_file(),
            "documentation_present": (ROOT / "ANKIETERM_BLOCK_PLATFORM_V3.md").is_file(),
        }
        checks["verified"] = all(checks.values())
        return checks
    finally:
        state._store.clear()
        state._store.update(old_store)
        state._persistent_keys.clear()
        state._persistent_keys.update(old_persistent)




def _ai_live_examples_checks() -> dict[str, Any]:
    """Verify that AI-quality examples require and can inherit real external AI.

    This is deliberately a credential-free verification.  It checks both
    readiness states using temporary configuration files, but it never performs
    a network request or embeds a secret in the release.
    """

    import tempfile

    from ankieterm_blocks.ai_demo import evaluate_ai_demo_readiness
    from core.ai_provider_config import provider_snapshot

    project_paths = sorted((ROOT / "Projects_Graph").glob("project_ai_*/project.json"))
    definition_paths = sorted((ROOT / "BlockLibrary" / "definitions").glob("def_ai_*/versions/v0001.json"))
    projects = [json.loads(path.read_text(encoding="utf-8")) for path in project_paths]
    definitions = [json.loads(path.read_text(encoding="utf-8")) for path in definition_paths]
    report_definitions = [item for item in definitions if str(item.get("block_type")) == "report"]

    with tempfile.TemporaryDirectory(prefix="ankieterm-ai-readiness-") as directory:
        disabled_env = Path(directory) / "disabled.env"
        disabled_env.write_text("MML_PROVIDER=disabled\nMML_MODEL=gpt-4.1-mini\n", encoding="utf-8")
        configured_env = Path(directory) / "configured.env"
        configured_env.write_text(
            "MML_PROVIDER=openai\nMML_MODEL=gpt-4.1-mini\n"
            "MML_OPENAI_API_KEY=sk-test-not-a-real-key\n",
            encoding="utf-8",
        )
        disabled_snapshot = provider_snapshot(disabled_env)
        configured_snapshot = provider_snapshot(configured_env)
        blocked = [evaluate_ai_demo_readiness(item, disabled_snapshot) for item in projects]
        ready = [evaluate_ai_demo_readiness(item, configured_snapshot) for item in projects]

    workspace_source = (ROOT / "ui" / "panels" / "project_workspace_panel.py").read_text(encoding="utf-8")
    run_source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    score_payload = json.loads(
        (ROOT / "BlockLibrary" / "_ai_example_suite" / "REPORT_QUALITY_SCORES.json").read_text(encoding="utf-8")
    )
    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")

    checks = {
        "project_count": len(projects) == 4,
        "definition_count": len(definitions) == 21,
        "projects_named_ai_live": all(str(item.get("name") or "").startswith("AI LIVE") for item in projects),
        "project_policy_ai_required": all(
            dict((item.get("metadata") or {}).get("ai_policy") or {}).get("mode") == "ai_required"
            for item in projects
        ),
        "external_provider_required": all(
            bool(dict((item.get("metadata") or {}).get("ai_demo") or {}).get("requires_external_provider"))
            and not bool(dict((item.get("metadata") or {}).get("ai_demo") or {}).get("allow_local_fallback", True))
            for item in projects
        ),
        "all_definitions_inherit_project_policy": all(
            dict((item.get("default_config") or {}).get("ai_assistance") or {}).get("mode") == "inherit"
            for item in definitions
        ),
        "report_runtime_ai_enabled": len(report_definitions) == 4 and all(
            bool((item.get("default_config") or {}).get("use_ai"))
            and bool(dict((item.get("default_config") or {}).get("ai_assistance") or {}).get("allow_runtime_ai"))
            for item in report_definitions
        ),
        "blocked_without_provider": len(blocked) == 4 and all(item.run_blocked for item in blocked),
        "ready_when_provider_configured": len(ready) == 4 and all(not item.run_blocked and item.configured for item in ready),
        "inline_provider_setup": all(
            token in workspace_source
            for token in (
                "Live AI demonstration readiness",
                "Save and activate this provider",
                "Test the configured AI provider",
            )
        ),
        "run_gate_present": "evaluate_ai_demo_readiness" in run_source and "AI LIVE example requires" in run_source,
        "auto_provider_supported": "MML_PROVIDER=auto" in env_example,
        "quality_score_is_not_ai_score": score_payload.get("score_kind") == "report_template_quality"
        and "not scores of OpenAI/Ollama output" in str(score_payload.get("note") or ""),
        "documentation_present": (ROOT / f"AI_LIVE_EXAMPLES_{RELEASE_VERSION}.md").is_file(),
        "no_api_key_shipped": not (ROOT / ".env").exists(),
        "test_present": (ROOT / "tests" / "test_ai_live_examples_3_3_54.py").is_file(),
    }
    checks["verified"] = all(bool(value) for value in checks.values())
    return checks

def _system_integrity_admin_checks() -> dict[str, Any]:
    from ankieterm_blocks.report_quality import apply_report_quality_preset, audit_report_quality
    from core.i18n_inventory import audit_localization
    from core.pkg_inspector import summarize_requirements
    from core.system_integrity import (
        audit_documentation,
        audit_original_ui,
        audit_release_integrity,
        load_local_integrity_trust,
        revoke_local_integrity_verification,
        verify_local_integrity_file,
    )

    admin_layout = json.loads((ROOT / "config" / "layouts" / "admin.json").read_text(encoding="utf-8"))
    customer_payload = "\n".join(
        (ROOT / "config" / "layouts" / name).read_text(encoding="utf-8")
        for name in ("customer.json", "customer_restricted.json")
    )
    admin_payload = json.dumps(admin_layout, ensure_ascii=False)
    original = audit_original_ui(ROOT)
    release_integrity = audit_release_integrity(ROOT)
    documentation = audit_documentation(ROOT)
    localization = audit_localization(ROOT)
    package_summary = summarize_requirements(ROOT / "requirements.txt")
    preset = apply_report_quality_preset({"report_type": "clustering", "sections": []})
    quality = audit_report_quality(preset)
    frontend = (ROOT / "ankieterm_blocks" / "graph_component" / "frontend" / "build" / "index.html").read_text(encoding="utf-8")
    checks = {
        "admin_panel_registered": "SystemIntegrityPanel" in admin_payload and "system-integrity" in admin_payload,
        "customer_layouts_restricted": "SystemIntegrityPanel" not in customer_payload,
        "original_ui_audit": original.get("status") == "PASS" and original.get("summary", {}).get("unexpected_changes") == 0,
        "release_integrity_audit": release_integrity.get("status") in {"PASS", "WARN"},
        "local_integrity_verification_api": all(
            callable(value)
            for value in (load_local_integrity_trust, verify_local_integrity_file, revoke_local_integrity_verification)
        ),
        "local_integrity_verification_ui": all(
            token in (ROOT / "ui" / "panels" / "system_integrity_panel.py").read_text(encoding="utf-8")
            for token in ("Verify current file fingerprint", "VERIFIED_LOCAL", "Revoke local verification")
        ),
        "local_integrity_verification_documentation": (ROOT / f"LOCAL_FILE_INTEGRITY_VERIFICATION_{RELEASE_VERSION}.md").is_file(),
        "documentation_audit": documentation.get("status") == "PASS",
        "localization_audit": (
            localization.get("status") == "PASS"
            and not localization.get("english_missing")
            and int(((localization.get("languages") or {}).get("polski") or {}).get("missing", 0)) == 0
            and (localization.get("critical") or {}).get("status") == "PASS"
        ),
        "package_accounting": (
            len(package_summary.all) == package_summary.accounted_total
            and package_summary.unaccounted_count == 0
            and not package_summary.unclassified
        ),
        "architecture_documentation": (ROOT / "ANKIETERM_BLOCK_PLATFORM_V3.pdf").is_file() and (ROOT / "ANKIETERM_BLOCK_PLATFORM_V3.tex").is_file(),
        "report_quality_preset": quality.get("status") == "PASS",
        "graph_drag_handle": "drag-handle" in frontend or "node-drag-handle" in frontend,
        "auto_spread_present": "Auto spread" in frontend,
    }
    checks["verified"] = all(checks.values())
    return {
        **checks,
        "original_ui": original.get("summary", {}),
        "release_integrity": release_integrity.get("summary", {}),
        "documentation": documentation.get("summary", {}),
        "localization": localization.get("summary", {}),
        "package_counts": package_summary.counts,
        "package_total": len(package_summary.all),
        "package_unaccounted": package_summary.unaccounted_count,
    }

def verify() -> dict[str, Any]:
    # The verifier checks report structure and HTML richness, not the optional
    # Matplotlib PNG fallback. Skipping static images keeps a full six-project
    # verification deterministic and avoids spending minutes in font rendering
    # on minimal CI containers.
    from survey_studio.reports import ReportBuilder
    ReportBuilder._write_static_figure = staticmethod(lambda _figure, _target: None)

    import ankieterm_blocks.models as models
    from ankieterm_blocks.models import ProjectGraph
    from ankieterm_blocks.version import BASE_APP_VERSION, BLOCK_PLATFORM_VERSION
    from core.i18n import get_supported_languages

    checks: dict[str, Any] = {
        "block_platform_version": BLOCK_PLATFORM_VERSION,
        "base_app_version": BASE_APP_VERSION,
        "release_version_ok": BLOCK_PLATFORM_VERSION == APP_VERSION and BASE_APP_VERSION == "2.6.23",
        "generic_project_model": hasattr(models, "ProjectGraph") and not hasattr(models, "SurveyProject"),
        "project_model_name": ProjectGraph.__name__,
    }

    expected_layouts = {
        "admin": ["about", "block-library", "projects", "tests", "setup"],
        "customer": ["about", "block-library", "projects"],
        "customer_restricted": ["about", "block-library", "projects"],
    }
    checks["layouts"] = {name: _layout_keys(name) for name in expected_layouts}
    layout_payloads = "\n".join(
        (ROOT / "config" / "layouts" / f"{name}.json").read_text(encoding="utf-8")
        for name in expected_layouts
    )
    checks["layouts_ok"] = checks["layouts"] == expected_layouts and "legacy-ankieterm" not in layout_payloads
    checks["project_workspace"] = _project_workspace_checks()
    checks["project_workspace_ok"] = checks["project_workspace"]["verified"]

    removed_paths = (
        "ankieterm_blocks/adapters.py",
        "ankieterm_blocks/legacy_editor_bridges.py",
        "ankieterm_blocks/legacy_editor_provenance.json",
        "ui/panels/integrated_projects_panel.py",
        "ui/panels/integrated_analysis_step_panel.py",
        "ui/panels/survey_studio_panel.py",
        "survey_studio/condition_tree/workspace.py",
    )
    checks["removed_wrappers"] = {relative: not (ROOT / relative).exists() for relative in removed_paths}
    checks["removed_wrappers_ok"] = all(checks["removed_wrappers"].values())
    checks["no_legacy_patch_tooling"] = {
        "scripts/apply_patch_3_3_template.py": not (ROOT / "scripts" / "apply_patch_3_3_template.py").exists(),
        "scripts/build_release_3_3.py": not (ROOT / "scripts" / "build_release_3_3.py").exists(),
        "installation_has_no_apply_patch": "apply_patch.py" not in (ROOT / f"INSTALLATION_{RELEASE_VERSION}.md").read_text(encoding="utf-8"),
    }
    checks["no_legacy_patch_tooling_ok"] = all(checks["no_legacy_patch_tooling"].values())

    expected_editors = {
        "data_source",
        "data_model",
        "column_mapping",
        "value_mapping",
        "transform",
        "filter",
        "aggregation",
        "join",
        "form_schema",
        "form_rules",
        "form_publisher",
        "response_collector",
        "response_adapter",
        "preliminary_assessment",
        "grouping",
        "matching",
        "chart",
        "report",
        "export",
        "passthrough",
    }
    checks["registered_editors"] = _registered_editors()
    checks["dedicated_editors_ok"] = set(checks["registered_editors"]) == expected_editors

    from ankieterm_blocks.editor_support import profile_for
    data_model_profile = profile_for("data_model")
    join_profile = profile_for("join")
    project_panel_source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    graph_source = (ROOT / "ankieterm_blocks" / "graph.py").read_text(encoding="utf-8")
    checks["data_model_join_contract"] = {
        "data_model_single_dataset": len(data_model_profile.get("input_ports", [])) == 1
        and data_model_profile["input_ports"][0].name == "dataset"
        and not data_model_profile["input_ports"][0].multiple,
        "join_multi_dataset": len(join_profile.get("input_ports", [])) == 1
        and join_profile["input_ports"][0].name == "datasets"
        and join_profile["input_ports"][0].multiple,
        "join_insertion_service": "def insert_join_before_instance" in graph_source,
        "data_model_shortcut": "Insert a Data Join before this Data Model" in project_panel_source,
        "join_source_shortcut": "Create and connect a new Data Source" in project_panel_source,
    }
    checks["data_model_join_contract_ok"] = all(checks["data_model_join_contract"].values())
    checks["data_transformation_studio"] = _data_transformation_studio_checks()
    checks["data_transformation_studio_ok"] = checks["data_transformation_studio"]["verified"]
    checks["report_connections_and_layout"] = _report_connection_and_layout_checks()
    checks["report_connections_and_layout_ok"] = checks["report_connections_and_layout"]["verified"]
    checks["chart_readability"] = _chart_readability_checks()
    checks["chart_readability_ok"] = checks["chart_readability"]["verified"]
    checks["ai_disclosure_graph_parity"] = _ai_disclosure_and_graph_parity_checks()
    checks["ai_disclosure_graph_parity_ok"] = checks["ai_disclosure_graph_parity"]["verified"]
    checks["grouping_studio_ai_compat"] = _grouping_studio_and_ai_compat_checks()
    checks["grouping_studio_ai_compat_ok"] = checks["grouping_studio_ai_compat"]["verified"]
    checks["runtime_artifact_persistence"] = _runtime_artifact_persistence_checks()
    checks["runtime_artifact_persistence_ok"] = checks["runtime_artifact_persistence"]["verified"]

    # CSV import and downstream Data Model must share one persisted contract.
    # Categorical survey files are a known false-negative for csv.Sniffer.has_header.
    from ankieterm_blocks.source_io import read_configured_source
    from survey_studio.source_management import SourceManager

    survey_like_csv = (
        "age;edu_level;fav_animals;fav_place;gender\n"
        "<18;Podstawowe;Brak ulubionych;;Kobieta\n"
        "25-34;Średnie;Psy;Nad wodą;Mężczyzna\n"
    ).encode()
    detected = SourceManager.detect_csv_settings(survey_like_csv)
    with tempfile.TemporaryDirectory(prefix=f"ankieterm-{RELEASE_VERSION}-source-header-") as temp_dir:
        source_root = Path(temp_dir)
        source_path = source_root / "survey.csv"
        source_path.write_bytes(survey_like_csv)
        source_config = {
            "source_mode": "upload",
            "format": "csv",
            "path": "survey.csv",
            "separator": ";",
            "encoding": "utf-8",
            "header": True,
            "decimal": ".",
            "quotechar": '"',
            "sheet_name": 0,
            "lines": False,
            "column_types": {},
            "detected_schema": {},
        }
        loaded, resolved_source = read_configured_source(
            source_config, base_dir=source_root, limit=50
        )
        no_header = SourceManager.preview_candidate(
            source_type="csv",
            config={
                "delimiter": ";",
                "encoding": "utf-8",
                "header": False,
                "quotechar": '"',
                "decimal": ".",
            },
            path=source_path,
            limit=50,
        )
    source_io_source = (ROOT / "ankieterm_blocks" / "source_io.py").read_text(encoding="utf-8")
    executor_source = (ROOT / "ankieterm_blocks" / "executors.py").read_text(encoding="utf-8")
    checks["source_header_data_model_preview"] = {
        "survey_header_detected": detected.get("header") is True and detected.get("delimiter") == ";",
        "header_columns": list(loaded.columns) == ["age", "edu_level", "fav_animals", "fav_place", "gender"],
        "header_not_data_row": str(loaded.iloc[0]["age"]) == "<18" and "age" not in loaded["age"].astype(str).tolist(),
        "header_false_is_explicit": list(no_header.columns) == [0, 1, 2, 3, 4] and no_header.iloc[0].tolist() == ["age", "edu_level", "fav_animals", "fav_place", "gender"],
        "resolved_source": Path(resolved_source).name == "survey.csv",
        "shared_reader_in_runtime": "_source_read_configured_source" in executor_source,
        "shared_reader_in_data_model_preview": "read_configured_source(" in project_panel_source,
        "preview_after_header_control": project_panel_source is not None and "_source_preview_frame_with_error" in project_panel_source,
        "canonical_source_module": "def csv_read_kwargs" in source_io_source and "def read_configured_source" in source_io_source,
    }
    checks["source_header_data_model_preview_ok"] = all(checks["source_header_data_model_preview"].values())

    # Column Mapping and Value Mapping must use one canonical transformation
    # contract in editors, previews, artifacts and runtime. In particular a
    # value mapping configured before an upstream rename must migrate to the
    # visible renamed column, and changing a target value must be enough to
    # create a saveable mapping row.
    from ankieterm_blocks.data_mapping import (
        apply_column_mapping_frame,
        apply_value_mapping_frame,
        value_mapping_for_column_from_rows,
    )

    mapping_source = pd.DataFrame(
        {
            "fav_place": ["Mountains", "Sea", "Mountains"],
            "education": ["Higher", "Secondary", "Higher"],
        }
    )
    mapping_renamed, mapping_column_meta = apply_column_mapping_frame(
        mapping_source,
        {"fav_place": "favourite_place"},
    )
    mapping_result, mapping_value_meta = apply_value_mapping_frame(
        mapping_renamed,
        {
            # Intentionally use the pre-rename key to verify lineage migration.
            "fav_place": {"Mountains": "MOUNTAIN", "Sea": "SEA"},
            "education": {"Higher": "HIGHER_EDUCATION"},
        },
    )
    auto_enabled = value_mapping_for_column_from_rows(
        [
            {
                "map": False,
                "source_value": "Mountains",
                "target_value": "MOUNTAIN",
            }
        ]
    )
    categorical_source = pd.DataFrame(
        {
            "favourite_place": pd.Series(
                ["W górach", "Nad wodą", "W lesie"],
                dtype="category",
            )
        }
    )
    categorical_result, categorical_meta = apply_value_mapping_frame(
        categorical_source,
        {
            "favourite_place": {
                "W górach": "mountains",
                "Nad wodą": "water",
                "W lesie": "forest",
            }
        },
    )
    mapping_helpers_source = (ROOT / "ankieterm_blocks" / "data_mapping.py").read_text(encoding="utf-8")
    runtime_source = (ROOT / "ankieterm_blocks" / "runtime.py").read_text(encoding="utf-8")
    friendly_source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    checks["mapping_pipeline_consistency"] = {
        "renamed_column_visible": list(mapping_result.columns) == ["favourite_place", "education"],
        "column_mapping_metadata": mapping_column_meta.get("applied_mapping") == {"fav_place": "favourite_place"},
        "old_value_mapping_key_migrated": mapping_value_meta.get("migrated_mapping_columns") == [
            {"source": "fav_place", "target": "favourite_place"}
        ],
        "mapped_renamed_values": mapping_result["favourite_place"].tolist() == ["MOUNTAIN", "SEA", "MOUNTAIN"],
        "mapped_second_column": mapping_result["education"].tolist() == [
            "HIGHER_EDUCATION", "Secondary", "HIGHER_EDUCATION"
        ],
        "changed_target_auto_enables": auto_enabled == {"Mountains": "MOUNTAIN"},
        "categorical_new_labels_supported": categorical_result["favourite_place"].tolist()
        == ["mountains", "water", "forest"],
        "categorical_dtype_preserved": isinstance(
            categorical_result["favourite_place"].dtype, pd.CategoricalDtype
        ),
        "categorical_mapping_count": categorical_meta.get("mapped_values")
        == {"favourite_place": 3},
        "canonical_helpers_shared": "apply_column_mapping_frame" in mapping_helpers_source
        and "apply_value_mapping_frame" in mapping_helpers_source,
        "runtime_checks_current_configuration": "_artifact_matches_current_instance" in runtime_source
        and "_current_input_artifact_ids" in runtime_source,
        "editor_keeps_mapping_draft": "_editor_mapping_draft" in friendly_source
        and "column_mapping.rows.v2" in friendly_source
        and "value_mapping.rows.v2" in friendly_source,
        "live_saved_pipeline_preview": "_configured_pipeline_preview_with_error" in project_panel_source,
        "visible_prerequisite_plan": "Execution order" in project_panel_source
        and "Required prerequisite" in project_panel_source,
        "visible_effective_and_override_config": "Effective configuration" in project_panel_source
        and "Local override to be saved" in project_panel_source,
    }
    checks["mapping_pipeline_consistency_ok"] = all(checks["mapping_pipeline_consistency"].values())

    friendly = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    library_panel = (ROOT / "ui" / "panels" / "block_library_panel.py").read_text(encoding="utf-8")
    project_panel = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    new_ui = "\n".join((friendly, library_panel, project_panel))
    forbidden = (
        "NativeAnkietermEditorAdapter",
        "FunctionEditorAdapter",
        "AnalysisStepPanel",
        "SurveyStudioPanel",
        "Full Ankieterm tools",
    )
    checks["new_ui_has_no_old_panels"] = all(token not in new_ui for token in forbidden)

    from ankieterm_blocks.catalog import load_catalog

    catalog = load_catalog(app_root=ROOT)
    samples_source = (ROOT / "ankieterm_blocks" / "samples.py").read_text(encoding="utf-8")
    catalog_project_ids = {project.project_id for project in catalog.projects}
    declared_project_ids = set(catalog.project_aliases.values())
    runtime_aliases_present = all(alias in catalog.project_aliases for alias in RUNTIME_SAMPLE_ALIASES)
    runtime_project_ids = {
        catalog.project_aliases[alias]
        for alias in RUNTIME_SAMPLE_ALIASES
        if alias in catalog.project_aliases
    }
    checks["declarative_catalog"] = {
        "definitions": len(catalog.definitions),
        "projects": len(catalog.projects),
        "project_ids": sorted(catalog_project_ids),
        "declared_project_ids": sorted(declared_project_ids),
        "runtime_project_ids": sorted(runtime_project_ids),
        "runtime_aliases_present": runtime_aliases_present,
        "source_files": [path.relative_to(catalog.root).as_posix() for path in catalog.source_files],
        "fingerprint": catalog.fingerprint,
        "samples_has_hardcoded_graph": "ProjectGraph(" in samples_source,
        "samples_has_hardcoded_definition": "BlockDefinition(" in samples_source,
    }
    checks["declarative_catalog_ok"] = (
        len(catalog.definitions) == 46
        and runtime_aliases_present
        and catalog_project_ids == declared_project_ids
        and runtime_project_ids == declared_project_ids
        and all(path.suffix.casefold() in {".json", ".yaml", ".yml"} for path in catalog.source_files)
        and "ProjectGraph(" not in samples_source
        and "BlockDefinition(" not in samples_source
        and (catalog.root / "README.md").is_file()
    )

    from ankieterm_blocks.editor_support import CATEGORY_NAVIGATION

    menu_source = (ROOT / "core" / "sac_menu.py").read_text(encoding="utf-8")
    kernel_source = (ROOT / "core" / "kernel.py").read_text(encoding="utf-8")
    app_config = json.loads((ROOT / "config" / "config.json").read_text(encoding="utf-8"))
    catalog_categories = {definition.category for definition in catalog.definitions}
    all_categories_have_ready_items = (
        catalog_categories == set(CATEGORY_NAVIGATION)
        and all(definition.metadata.get("ready_to_use") is True for definition in catalog.definitions)
    )
    editor_support_source = (ROOT / "ankieterm_blocks" / "editor_support.py").read_text(encoding="utf-8")
    all_navigation_labels_present = all(
        str(contract.get("create_label") or "") in editor_support_source
        and str(contract.get("edit_label") or "") in editor_support_source
        for contract in CATEGORY_NAVIGATION.values()
    )
    checks["collapsed_master_detail_library_ok"] = (
        app_config.get("sac", {}).get("open_all") is False
        and "open_all: bool = False" in menu_source
        and 'get("open_all", False)' in kernel_source
        and "def _augment_block_library" in menu_source
        and '"mode": "create"' in menu_source
        and '"mode": "edit"' in menu_source
        and "include_drafts=True" in menu_source
        and "_block_library_panel_template" in menu_source
        and "_block_library_original_label" in menu_source
        and "selected_definition_id" in menu_source
        and "requires attention" in menu_source
        and 'category_node["children"]' in menu_source
        and 'self.mode == "create"' in library_panel
        and 'self.mode == "edit"' in library_panel
        and "_navigate_to_definition" in library_panel
        and "NEEDS ATTENTION" in library_panel
        and all_categories_have_ready_items
        and all_navigation_labels_present
    )
    checks["ready_catalog_categories"] = {
        category: sum(1 for definition in catalog.definitions if definition.category == category)
        for category in sorted(CATEGORY_NAVIGATION)
    }

    graph_service_source = (ROOT / "ankieterm_blocks" / "graph.py").read_text(encoding="utf-8")
    graph_frontend_source = (
        ROOT / "ankieterm_blocks" / "graph_component" / "frontend" / "build" / "index.html"
    ).read_text(encoding="utf-8")
    checks["stable_editor_selection_ok"] = all(
        token in project_panel
        for token in (
            "self._set_widget_state(selector_key, canonical_selection)",
            "on_change=_on_structure_selector_change",
            "self._render_inspector(project, view, instance_id=instance_id)",
            "remembered = self.selection.remembered_node(project.project_id)",
        )
    ) and all(
        token in graph_service_source
        for token in (
            "PROJECT_NODE_KEY_PREFIX",
            "def remembered_node",
            "self.state.set(self.project_node_key(project_id), str(node_id))",
        )
    ) and "Object.prototype.hasOwnProperty.call(args,'selected_node_id')" in graph_frontend_source

    storage_source = (ROOT / "ankieterm_blocks" / "storage.py").read_text(encoding="utf-8")
    checks["direct_new_block_and_remove_ok"] = all(
        token in project_panel
        for token in (
            "Create a new block from scratch",
            "Use an existing block from the library",
            "create_definition_and_add_instance",
            "Yes — remove",
            "Affected connections and downstream blocks",
        )
    ) and all(
        token in graph_service_source
        for token in (
            "def create_definition_and_add_instance",
            "self.library.delete_definition(definition.definition_id)",
            "direct_downstream",
        )
    ) and "def delete_definition" in storage_source

    # Structural operations must be transactional across the canonical
    # ProjectGraph and the disposable graph view.  This gate reproduces the
    # reported scenario: a block is selected for deletion, another callback
    # mutates the project, and an obsolete view contains a removed node while
    # omitting a real one.  The stale confirmation must delete nothing and the
    # reconciled view must contain exactly the persisted project instances.
    from ankieterm_blocks.graph import GraphEditorService, GraphExporter, SelectionCoordinator
    from ankieterm_blocks.models import GraphViewState, NodeViewState, ProjectGraph
    from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository

    mutation_details: dict[str, Any] = {}
    try:
        with tempfile.TemporaryDirectory(prefix=f"ankieterm-{RELEASE_VERSION}-mutations-") as temp_dir:
            mutation_paths = PlatformPaths(Path(temp_dir))
            mutation_library = LibraryRepository(mutation_paths)
            mutation_projects = ProjectRepository(mutation_paths)
            mutation_project = ProjectGraph(name="Mutation verifier")
            mutation_projects.create(mutation_project)
            mutation_editor = GraphEditorService(mutation_library, mutation_projects)

            first, _source_a, source_a_id = mutation_editor.create_definition_and_add_instance(
                mutation_project.project_id, implementation="data_source", name="Source A"
            )
            reviewed, crm_definition, crm_id = mutation_editor.create_definition_and_add_instance(
                mutation_project.project_id, implementation="data_source", name="Demo CRM"
            )
            reviewed_revision = reviewed.graph_revision
            changed, _source_b, source_b_id = mutation_editor.create_definition_and_add_instance(
                mutation_project.project_id, implementation="data_source", name="Source B"
            )
            stale_rejected = False
            try:
                mutation_editor.remove_instance(
                    mutation_project.project_id,
                    crm_id,
                    expected_revision=reviewed_revision,
                    expected_definition_id=crm_definition.definition_id,
                )
            except RuntimeError as exc:
                stale_rejected = "Project changed after the removal request" in str(exc)

            after_stale = mutation_projects.get(mutation_project.project_id)
            all_preserved = bool(
                after_stale
                and {source_a_id, crm_id, source_b_id}.issubset(after_stale.instances)
            )
            removed = mutation_editor.remove_instance(
                mutation_project.project_id,
                crm_id,
                expected_revision=changed.graph_revision,
                expected_definition_id=crm_definition.definition_id,
            )
            exact_instance_set = set(removed.instances) == {source_a_id, source_b_id}
            exact_removed = (
                exact_instance_set
                and crm_id not in removed.instances
                and source_a_id in removed.instances
                and source_b_id in removed.instances
                and not any(
                    edge.source_instance_id == crm_id or edge.target_instance_id == crm_id
                    for edge in removed.connections
                )
            )
            stale_view = GraphViewState(
                project_id=removed.project_id,
                graph_revision=max(0, removed.graph_revision - 1),
                nodes={
                    source_a_id: NodeViewState(x=12, y=34),
                    "removed-orphan": NodeViewState(x=999, y=999),
                },
            )
            reconciled, view_changed = GraphExporter(mutation_library).reconcile_view(removed, stale_view)
            view_exact = set(reconciled.nodes) == set(removed.instances)

            class _VerifierState:
                def __init__(self) -> None:
                    self.values: dict[str, Any] = {}
                def get(self, key: str, default: Any = None) -> Any:
                    return self.values.get(key, default)
                def set(self, key: str, value: Any) -> None:
                    self.values[key] = value

            selection = SelectionCoordinator(_VerifierState())
            selection.select(
                project_id=removed.project_id,
                node_id=source_a_id,
                graph_revision=removed.graph_revision,
                view_revision=reconciled.view_revision,
                source="verifier",
            )
            selection.forget_node(removed.project_id, source_a_id)
            selection_cleared = selection.remembered_node(removed.project_id) is None

            static_ui_ok = all(
                token in project_panel
                for token in (
                    "def _pin_remove_request",
                    "blocks.pending_remove::",
                    "expected_revision=request_revision",
                    "expected_definition_id=target_definition_id",
                    "No block is inferred automatically from the first or last tree item",
                    "self._reconcile_project_view(persisted, view, persist=True)",
                    "self._clear_project_structure_widget_state(project.project_id)",
                )
            ) and all(
                token in graph_service_source
                for token in (
                    "expected_revision: int | None = None",
                    "expected_definition_id: str | None = None",
                    "expected_after_ids = before_ids - {instance_id}",
                    "actual_ids != expected_after_ids",
                    "def reconcile_view",
                    "def forget_node",
                )
            )
            mutation_details = {
                "stale_confirmation_rejected": stale_rejected,
                "all_blocks_preserved_after_stale_confirmation": all_preserved,
                "exact_target_removed": exact_removed,
                "exact_post_removal_instance_set": exact_instance_set,
                "view_reconciled": bool(view_changed and view_exact),
                "selection_cleared": selection_cleared,
                "static_ui_contract": static_ui_ok,
                "remaining_instances": sorted(removed.instances),
                "view_nodes": sorted(reconciled.nodes),
            }
    except Exception as exc:
        mutation_details = {"error": f"{type(exc).__name__}: {exc}"}
    checks["consistent_graph_mutations"] = mutation_details
    checks["consistent_graph_mutations_ok"] = bool(mutation_details) and all(
        bool(mutation_details.get(key))
        for key in (
            "stale_confirmation_rejected",
            "all_blocks_preserved_after_stale_confirmation",
            "exact_target_removed",
            "exact_post_removal_instance_set",
            "view_reconciled",
            "selection_cleared",
            "static_ui_contract",
        )
    )

    checks["guided_dataset_binding_ok"] = all(
        token in project_panel
        for token in (
            "Execution input dataset",
            "Input dataset for port {port}",
            "Only type-compatible, non-cyclic datasets are listed",
            "Connect an input",
            "Connect an output",
            "Compatible upstream output",
            "Compatible downstream inputs",
        )
    ) and all(
        token in graph_service_source
        for token in ("def bind_input", "def bind_inputs", "_connection_error_message")
    )

    checks["form_question_workflow_ok"] = all(
        token in friendly
        for token in (
            "FORM_QUESTION_TEMPLATES",
            "Add first question",
            "Add question",
            "Question cards",
            "Bulk table",
            "Move up",
            "Duplicate",
        )
    )

    checks["source_input_visible"] = all(
        token in library_panel
        for token in (
            "Currently defined data sources",
            "Use as input",
            "No data source is selected. All reusable data sources are listed below for direct use.",
            "Selected input: {source}",
            "ankieterm_source_label",
        )
    )
    checks["mature_services_reused"] = all(
        token in friendly
        for token in (
            "SourceManager.detect_csv_settings",
            "RichFilterWorkspace",
            "draft_survey",
            "plan_charts",
            "narrative_with_fallback",
            "ChartService",
            "def _short_workspace",
            "len(preview.frame)",
        )
    ) and "preview.selected" not in friendly

    graph_source = (ROOT / "ankieterm_blocks" / "graph.py").read_text(encoding="utf-8")
    frontend = (ROOT / "ankieterm_blocks" / "graph_component" / "frontend" / "build" / "index.html").read_text(encoding="utf-8")
    checks["vertical_graph_ok"] = all(
        token in graph_source for token in ("flowchart TB", "rankdir=TB", "rank * self.VERTICAL_SPACING")
    ) and all(token in frontend for token in ("a.x+W/2,y1=a.y+H", "b.x+W/2,y2=b.y", "cy:0", "cy:H"))
    checks["graph_layout_persistence"] = _graph_layout_persistence_checks()
    checks["graph_layout_persistence_ok"] = checks["graph_layout_persistence"]["verified"]
    checks["smooth_graph_navigation_ok"] = all(
        token in frontend
        for token in (
            "Wheel: scroll",
            "Ctrl+wheel: zoom",
            "panLeft",
            "ArrowDown",
            "emitViewportSoon",
            "animateView",
            "prefers-reduced-motion",
        )
    )
    checks["direct_graph_editing_ok"] = all(
        token in project_panel
        for token in (
            "Project structure editor",
            "Select a project block, then add, edit, connect, duplicate or remove it",
            "def _render_requested_instance_dialog",
            "build_block_preview",
            "Yes — remove",
            "add_instance_connected",
            'elif action == "edit"',
            'elif action == "open_add"',
            'elif action == "remove_request"',
        )
    ) and all(
        token in frontend
        for token in (
            'id="addBlock"',
            'id="openConnections"',
            'id="editSelected"',
            'id="duplicateSelected"',
            'id="removeSelected"',
            "dblclick",
            "value('edit'",
            "value('open_add'",
            "value('remove_request'",
            "}),240)",
        )
    )
    checks["dual_editor_ok"] = all(
        token in project_panel
        for token in (
            "Large graphical canvas",
            "Table, tree and friendly forms",
            "options=[820, 980, 1040, 1160, 1280]",
            "value=1040",
            "render_friendly_config_editor(",
        )
    )
    checks["graph_frontend_safe"] = "innerHTML" not in frontend and "textContent" in frontend
    form_publication_source = (ROOT / "ankieterm_blocks" / "form_publication.py").read_text(encoding="utf-8")
    executor_source = (ROOT / "ankieterm_blocks" / "executors.py").read_text(encoding="utf-8")
    menu_source = (ROOT / "core" / "sac_menu.py").read_text(encoding="utf-8")
    checks["published_forms_ui_ok"] = all(
        token in project_panel
        for token in (
            'self.mode == "published_forms"',
            "def _render_published_forms",
            "st.form(form_key, clear_on_submit=True)",
            "Submit response",
            "Process saved responses now",
        )
    ) and 'action("published_forms", "Published forms and responses"' in menu_source
    checks["published_form_runtime_contract_ok"] = all(
        token in form_publication_source
        for token in (
            "class FormResponseStore",
            "def validate_form_answers",
            "def mark_response_pipeline_stale",
            "responses",
        )
    ) and all(
        token in executor_source
        for token in (
            '"interactive_in_app": True',
            'collection_mode',
            'submitted or configured',
            'publication_project_id',
        )
    )
    checks["waiting_form_inline_ok"] = all(
        token in project_panel
        for token in (
            "def _waiting_form_publication",
            "waiting_match",
            "inline=True",
            "list_publications()",
            "load_publication(publication_id)",
        )
    ) and all(
        token in form_publication_source
        for token in (
            "def save_publication",
            "def load_publication",
            "def list_publications",
        )
    ) and "publication_snapshot" in executor_source

    runtime_source = (ROOT / "ankieterm_blocks" / "runtime.py").read_text(encoding="utf-8")
    storage_source = (ROOT / "ankieterm_blocks" / "storage.py").read_text(encoding="utf-8")
    matching_source = (ROOT / "ankieterm_blocks" / "matching.py").read_text(encoding="utf-8")
    chart_source = (ROOT / "survey_studio" / "charts.py").read_text(encoding="utf-8")
    report_source = (ROOT / "survey_studio" / "reports.py").read_text(encoding="utf-8")
    sample_chart_styles = []
    for filename in (
        "def_chart.json",
        "def_chart_client_matching_welcome_v2.json",
        "def_chart_groups.json",
        "def_chart_pycaret.json",
    ):
        payload = json.loads(
            (ROOT / "examples" / "block_platform" / "catalog" / "definitions" / filename).read_text(
                encoding="utf-8"
            )
        )
        sample_chart_styles.append(payload["definition"]["default_config"].get("visual_style"))
    checks["colorful_charts_ok"] = (
        all(style in {"vibrant", "ocean", "sunset", "pastel", "forest"} for style in sample_chart_styles)
        and "def style_plotly_traces" in chart_source
        and 'template="plotly_dark" if dark else "plotly_white"' in executor_source
        and 'matplotlib.use("Agg", force=True)' in report_source
    )

    # Colours must carry an explicit meaning.  Numeric cluster identifiers are
    # categorical series and therefore need a named discrete legend, while a
    # genuinely continuous value needs a titled colour scale.
    from survey_studio.charts import ChartService
    from survey_studio.domain import ChartSpec

    legend_frame = pd.DataFrame(
        {
            "age_band": ["18-24", "18-24", "25-34", "25-34", "35-44", "35-44"],
            "_group_id": [0, 1, 0, 2, 1, 2],
            "score": [0.05, 0.15, 0.30, 0.45, 0.70, 0.95],
        }
    )
    discrete_figure = ChartService().build(
        legend_frame,
        ChartSpec(
            title="Age by cluster",
            chart_type="bar",
            x="age_band",
            color="_group_id",
            aggregation="count",
            legend_title="KMeans cluster",
        ),
    )
    continuous_figure = ChartService().build(
        legend_frame.assign(row_number=range(len(legend_frame))),
        ChartSpec(
            title="Score scale",
            chart_type="scatter",
            x="row_number",
            y="score",
            color="score",
            color_mode="continuous",
            aggregation="none",
            legend_title="Probability score",
        ),
    )
    legend_definition_checks: dict[str, bool] = {}
    for filename in (
        "def_chart.json",
        "def_chart_client_matching_welcome_v2.json",
        "def_chart_groups.json",
        "def_chart_pycaret.json",
    ):
        payload = json.loads(
            (ROOT / "examples" / "block_platform" / "catalog" / "definitions" / filename).read_text(
                encoding="utf-8"
            )
        )
        specs = list(payload["definition"]["default_config"].get("specs") or [])
        colour_specs = [
            item
            for item in specs
            if item.get("color")
            or str(item.get("chart_type") or "") in {"bar", "horizontal_bar", "pie", "box"}
        ]
        legend_definition_checks[filename] = bool(colour_specs) and all(
            str(item.get("legend_title") or "").strip()
            and str(item.get("legend_mode") or "auto") in {"auto", "always", "never"}
            and str(item.get("legend_position") or "bottom") in {"bottom", "right", "top"}
            for item in colour_specs
        )
    checks["semantic_chart_legends"] = {
        "discrete_showlegend": discrete_figure.layout.showlegend is True,
        "discrete_title": discrete_figure.layout.legend.title.text == "KMeans cluster",
        "discrete_trace_names": {str(trace.name) for trace in discrete_figure.data} == {"0", "1", "2"},
        "discrete_traces_visible": all(trace.showlegend is True for trace in discrete_figure.data),
        "continuous_uses_colorbar": continuous_figure.layout.showlegend is False
        and continuous_figure.layout.coloraxis.showscale is True,
        "continuous_title": continuous_figure.layout.coloraxis.colorbar.title.text == "Probability score",
        "catalog_definitions": legend_definition_checks,
    }
    checks["semantic_chart_legends_ok"] = all(
        value if isinstance(value, bool) else all(value.values())
        for value in checks["semantic_chart_legends"].values()
    )
    checks["runtime_postprocessing_progress_ok"] = all(
        token in runtime_source
        for token in (
            "next_versions(",
            "Block logic completed. Preparing to save",
            "_persist_output_with_heartbeat",
            "Saved output",
            "finalizing_lineage",
            "Output lineage is recorded; finalizing the step.",
            "recover_interrupted_after_persistence",
            "progress_callback_disabled",
            "the application is still working",
            "durable=False",
        )
    ) and all(
        token in storage_source
        for token in (
            "def next_versions",
            "def consumers_of",
            "input_artifact_ids",
            "durable: bool = True",
            "if durable:",
        )
    )
    checks["vectorized_matching_ok"] = all(
        token in matching_source
        for token in (
            "def _pairwise_feature_similarity",
            "left @ right.T",
            "def _score_matrices",
            "np.flatnonzero",
        )
    )
    samples_source = (ROOT / "ankieterm_blocks" / "samples.py").read_text(encoding="utf-8")
    checks["fast_dynamic_menu_ok"] = all(
        token in menu_source
        for token in (
            "_MENU_SNAPSHOT_CACHE",
            "definition_usage_diagnostics_index()",
            "def _signature_for",
            "_building_dynamic_menu",
        )
    ) and "def ensure_samples_installed" in samples_source
    projection_source = (ROOT / "ankieterm_blocks" / "ui_projection.py").read_text(encoding="utf-8")
    checks["graph_node_metrics_frontend_ok"] = all(
        token in projection_source
        for token in (
            '"output_port_count"',
            '"materialized_output_count"',
            '"consumer_count"',
            '"definition_usage_count"',
        )
    ) and all(
        token in frontend
        for token in (
            "materialized_output_count",
            "consumer_count",
            "definition_usage_count",
            "label('outputs','outputs')",
        )
    ) and "outputs ${n.output_count||0}" not in frontend

    # Every reusable block with an input port must expose at least one concrete
    # selectable test value.  The generated fixture is contract-aware, while
    # real configured sources and materialized project outputs remain visible
    # alongside it in the editor.
    from ankieterm_blocks.input_catalog import PotentialInputCatalog, fixture_value
    from ankieterm_blocks.samples import install_samples
    from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository
    from ankieterm_blocks.testing import DefinitionTester

    input_failures: dict[str, str] = {}
    candidate_counts: dict[str, int] = {}
    with tempfile.TemporaryDirectory(prefix=f"ankieterm-{RELEASE_VERSION}-inputs-") as temp_dir:
        input_paths = PlatformPaths(Path(temp_dir))
        input_paths.base = ROOT
        input_paths.library = Path(temp_dir) / "BlockLibrary"
        input_paths.projects = Path(temp_dir) / "Projects_Graph"
        input_paths.library.mkdir(parents=True, exist_ok=True)
        input_paths.projects.mkdir(parents=True, exist_ok=True)
        input_library = LibraryRepository(input_paths)
        input_projects = ProjectRepository(input_paths)
        install_samples(input_library, input_projects)
        input_catalog = PotentialInputCatalog(input_library, input_projects)
        tester = DefinitionTester(input_library)
        for definition in input_library.list_definitions(include_drafts=True):
            test_inputs: dict[str, Any] = {}
            for port in definition.input_ports:
                candidates = input_catalog.candidates_for_port(
                    port,
                    exclude_definition_id=definition.definition_id,
                    include_fixture=True,
                )
                key = f"{definition.definition_id}.{port.name}"
                candidate_counts[key] = len(candidates)
                if not candidates or not any(item.available for item in candidates):
                    input_failures[key] = "no selectable potential input"
                    continue
                if not any(item.source_kind == "fixture" and item.available for item in candidates):
                    input_failures[key] = "missing generated compatible fixture"
                    continue
                if port.required:
                    count = 2 if port.multiple and definition.implementation == "join" else 1
                    values = [
                        fixture_value(port.artifact_type, definition=definition, slot_index=index)
                        for index in range(count)
                    ]
                    test_inputs[port.name] = values if port.multiple else values[0]
            if any(key.startswith(f"{definition.definition_id}.") for key in input_failures):
                continue
            result, _outputs = tester.run(
                definition,
                config=definition.default_config,
                inputs=test_inputs,
            )
            if result.status != "PASSED":
                input_failures[definition.definition_id] = result.message
    checks["potential_inputs"] = {
        "ports": len(candidate_counts),
        "candidate_counts": candidate_counts,
        "failures": input_failures,
    }
    checks["potential_inputs_ok"] = not input_failures and bool(candidate_counts)

    checks["project_publication"] = _project_publication_checks()
    checks["project_publication_ok"] = checks["project_publication"]["verified"]

    checks["strict_contracts"] = _strict_contract_checks()
    checks["strict_contracts_ok"] = checks["strict_contracts"]["all_removed_aliases_rejected"] and checks["strict_contracts"]["canonical_join_ok"]

    languages = get_supported_languages()
    checks["language_order"] = languages[:4]
    checks["language_fallback_ok"] = languages[:2] == ["english", "polski"] and not languages[0].startswith("#U")

    datasets: dict[str, Any] = {}
    for filename, expected in EXPECTED_DATASETS.items():
        path = ROOT / "examples" / "block_platform" / "data" / filename
        frame = pd.read_csv(path, sep=None, engine="python")
        datasets[filename] = {
            "rows": int(len(frame)),
            "columns": int(len(frame.columns)),
            "sha256": _sha256(path),
            "ok": int(len(frame)) == expected["rows"]
            and int(len(frame.columns)) == expected["columns"]
            and _sha256(path) == expected["sha256"],
        }
    checks["datasets"] = datasets
    checks["datasets_ok"] = all(item["ok"] for item in datasets.values())
    checks["test_response_bank"] = _test_response_bank_checks()
    checks["test_response_bank_ok"] = checks["test_response_bank"]["verified"]

    checks["runtime"] = _runtime_checks()
    checks["runtime_ok"] = (
        checks["runtime"]["definition_count"] == 46
        and checks["runtime"]["project_count"] == checks["runtime"]["expected_project_count"]
        and checks["runtime"]["idempotent"]
        and checks["runtime"]["all_ready"]
        and checks["runtime"]["all_rich_reports"]
        and checks["runtime"]["all_graph_node_metrics"]
        and checks["runtime"]["published_form_ok"]
        and checks["runtime"]["interactive_gates_ok"]
        and checks["runtime"]["dependency_execution_ok"]
        and checks["runtime"]["attention_diagnostics_ok"]
        and checks["runtime"]["clustering_primary_dataset_ok"]
    )
    checks["examples"] = _example_checks()
    checks["examples_ok"] = checks["examples"]["verified"]
    checks["ai_advice_application"] = _ai_advice_application_checks()
    checks["ai_advice_application_ok"] = checks["ai_advice_application"]["verified"]
    checks["transform_ai_canonicalization"] = _transform_ai_canonicalization_checks()
    checks["transform_ai_canonicalization_ok"] = checks["transform_ai_canonicalization"]["verified"]
    checks["ai_grouping_chart_regressions"] = _ai_grouping_chart_regression_checks()
    checks["ai_grouping_chart_regressions_ok"] = checks["ai_grouping_chart_regressions"]["verified"]
    checks["chart_design_and_unicode_transport"] = _chart_design_and_unicode_transport_checks()
    checks["chart_design_and_unicode_transport_ok"] = checks["chart_design_and_unicode_transport"]["verified"]
    checks["debug_control"] = _debug_control_checks()
    checks["debug_control_ok"] = checks["debug_control"]["verified"]
    checks["shared_dataset_context"] = _shared_dataset_context_checks()
    checks["shared_dataset_context_ok"] = checks["shared_dataset_context"]["verified"]
    checks["ai_live_examples"] = _ai_live_examples_checks()
    checks["ai_live_examples_ok"] = checks["ai_live_examples"]["verified"]
    checks["system_integrity_admin"] = _system_integrity_admin_checks()
    checks["system_integrity_admin_ok"] = checks["system_integrity_admin"]["verified"]

    gate_names = [
        "release_version_ok",
        "generic_project_model",
        "layouts_ok",
        "project_workspace_ok",
        "project_publication_ok",
        "removed_wrappers_ok",
        "no_legacy_patch_tooling_ok",
        "dedicated_editors_ok",
        "data_model_join_contract_ok",
        "data_transformation_studio_ok",
        "report_connections_and_layout_ok",
        "chart_readability_ok",
        "chart_design_and_unicode_transport_ok",
        "transform_ai_canonicalization_ok",
        "ai_grouping_chart_regressions_ok",
        "ai_disclosure_graph_parity_ok",
        "grouping_studio_ai_compat_ok",
        "runtime_artifact_persistence_ok",
        "source_header_data_model_preview_ok",
        "mapping_pipeline_consistency_ok",
        "new_ui_has_no_old_panels",
        "declarative_catalog_ok",
        "collapsed_master_detail_library_ok",
        "potential_inputs_ok",
        "guided_dataset_binding_ok",
        "form_question_workflow_ok",
        "source_input_visible",
        "mature_services_reused",
        "vertical_graph_ok",
        "graph_layout_persistence_ok",
        "smooth_graph_navigation_ok",
        "direct_graph_editing_ok",
        "stable_editor_selection_ok",
        "direct_new_block_and_remove_ok",
        "consistent_graph_mutations_ok",
        "dual_editor_ok",
        "graph_frontend_safe",
        "published_forms_ui_ok",
        "published_form_runtime_contract_ok",
        "waiting_form_inline_ok",
        "colorful_charts_ok",
        "semantic_chart_legends_ok",
        "runtime_postprocessing_progress_ok",
        "vectorized_matching_ok",
        "fast_dynamic_menu_ok",
        "graph_node_metrics_frontend_ok",
        "strict_contracts_ok",
        "language_fallback_ok",
        "datasets_ok",
        "test_response_bank_ok",
        "runtime_ok",
        "examples_ok",
        "shared_dataset_context_ok",
        "ai_live_examples_ok",
        "system_integrity_admin_ok",
        "debug_control_ok",
    ]
    checks["gates"] = {name: bool(checks.get(name)) for name in gate_names}
    checks["status"] = "PASS" if all(checks["gates"].values()) else "FAIL"
    return checks


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON only")
    parser.add_argument("--output", help="Optional JSON evidence path")
    args = parser.parse_args()
    result = verify()
    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        output = Path(args.output).expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(payload, encoding="utf-8")
    if args.json:
        print(payload, end="")
    else:
        print(f"Ankieterm Block Platform {RELEASE_VERSION}: {result['status']}")
        print(payload, end="")
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
