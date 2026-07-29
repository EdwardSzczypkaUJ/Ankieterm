"""Project catalog and lifecycle services for the generic block platform.

The module deliberately manages :class:`ProjectGraph` objects only.  It does
not introduce a second project model or a special survey-project subsystem.
"""

from __future__ import annotations

import json
import shutil
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .graph import GraphExporter, GraphValidator
from .models import (
    ArtifactVisibility,
    DefinitionStatus,
    GraphViewState,
    ProjectGraph,
    ProjectRelease,
    ProjectVisibility,
    RuntimeStatus,
    VersionMode,
    new_id,
    safe_slug,
    utc_now,
)
from .storage import ArtifactRepository, ExecutionRepository, LibraryRepository, ProjectRepository


@dataclass(frozen=True)
class ProjectHealth:
    """Compact, UI-independent project health projection."""

    status: RuntimeStatus
    badge: str
    label: str
    runnable: bool
    error_count: int = 0
    warning_count: int = 0
    latest_execution_status: str = ""
    latest_execution_id: str = ""
    latest_execution_at: str = ""
    reasons: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class ProjectCatalogEntry:
    project: ProjectGraph
    health: ProjectHealth
    run_count: int
    artifact_count: int
    upstream_project_ids: tuple[str, ...]
    downstream_project_ids: tuple[str, ...]

    @property
    def is_template(self) -> bool:
        return bool(self.project.metadata.get("sample") or self.project.metadata.get("template"))

    @property
    def is_ready_example(self) -> bool:
        return bool(self.project.metadata.get("ready_project"))

    @property
    def is_archived(self) -> bool:
        return self.project.status == RuntimeStatus.ARCHIVED


@dataclass(frozen=True)
class DefinitionUsageDiagnostic:
    """Actionable health information for one reusable-definition usage.

    A project can be STALE because of an unrelated branch.  Earlier menu code
    copied that project-wide status to every definition used by the project,
    which produced false warnings such as a healthy CRM source being marked as
    requiring attention.  This projection deliberately evaluates the concrete
    instance only and explains the reason when that instance is actually
    STALE, FAILED or BLOCKED.
    """

    project_id: str
    project_name: str
    instance_id: str
    instance_name: str
    status: RuntimeStatus
    attention_required: bool
    reason: str
    action: str
    code: str = ""

    def as_dict(self) -> dict[str, str | bool]:
        return {
            "project_id": self.project_id,
            "project_name": self.project_name,
            "instance_id": self.instance_id,
            "instance_name": self.instance_name,
            "status": self.status.value,
            "attention_required": self.attention_required,
            "reason": self.reason,
            "action": self.action,
            "code": self.code,
        }


class ProjectManager:
    """Safe lifecycle operations and catalog projections for ``ProjectGraph``.

    Metadata edits do not increment ``graph_revision`` because they do not
    change execution semantics.  Graph mutations remain the responsibility of
    :class:`~ankieterm_blocks.graph.GraphEditorService`.
    """

    _BADGES = {
        RuntimeStatus.DRAFT: "○",
        RuntimeStatus.PENDING: "◌",
        RuntimeStatus.RUNNING: "▶",
        RuntimeStatus.WAITING: "⏸",
        RuntimeStatus.READY: "✓",
        RuntimeStatus.STALE: "↻",
        RuntimeStatus.BLOCKED: "⛔",
        RuntimeStatus.FAILED: "✕",
        RuntimeStatus.ARCHIVED: "◇",
        RuntimeStatus.DISABLED: "⊘",
    }

    def __init__(
        self,
        library: LibraryRepository,
        projects: ProjectRepository,
        artifacts: ArtifactRepository | None = None,
        executions: ExecutionRepository | None = None,
    ) -> None:
        self.library = library
        self.projects = projects
        self.artifacts = artifacts or ArtifactRepository(projects)
        self.executions = executions or ExecutionRepository(projects)
        self.validator = GraphValidator(library, projects)
        self.exporter = GraphExporter(library)

    # ------------------------------------------------------------------
    # catalog / health
    # ------------------------------------------------------------------
    def health(self, project: ProjectGraph) -> ProjectHealth:
        validation = self.validator.validate(project, require_inputs=True)
        errors = validation.errors
        warnings = [issue for issue in validation.issues if issue.severity == "WARNING"]
        executions = self.executions.list(project.project_id)
        latest = executions[0] if executions else None
        reasons: list[str] = []

        if project.status == RuntimeStatus.ARCHIVED:
            status = RuntimeStatus.ARCHIVED
            reasons.append("Project is archived.")
        elif errors:
            status = RuntimeStatus.BLOCKED
            reasons.extend(issue.message for issue in errors[:4])
        elif latest and latest.status == RuntimeStatus.RUNNING:
            status = RuntimeStatus.RUNNING
            reasons.append("The latest execution is still running.")
        elif latest and latest.status == RuntimeStatus.WAITING:
            status = RuntimeStatus.WAITING
            form_title = str(latest.waiting_details.get("form_title") or "").strip()
            waiting_block = project.instances.get(str(latest.waiting_instance_id or ""))
            prefix = f"'{waiting_block.name}' is waiting" if waiting_block else "The project is waiting"
            if form_title:
                reasons.append(f"{prefix} for a submitted response to form '{form_title}'.")
            else:
                reasons.append(latest.waiting_reason or f"{prefix} for interactive input.")
        elif latest and latest.status == RuntimeStatus.FAILED:
            status = RuntimeStatus.FAILED
            failed_steps = [
                step
                for step in latest.steps.values()
                if step.status == RuntimeStatus.FAILED
            ]
            for step in failed_steps[:3]:
                instance = project.instances.get(step.instance_id)
                name = instance.name if instance else step.instance_id
                detail = str(step.error or step.message or latest.error or "The step failed.").strip()
                reasons.append(
                    f"{name}: {detail} Recommended action: correct this block's configuration or input and retry it with prerequisites."
                )
            if not reasons:
                reasons.append(latest.error or "The latest execution failed.")
        elif latest and latest.status == RuntimeStatus.BLOCKED:
            status = RuntimeStatus.BLOCKED
            blocked_steps = [
                step
                for step in latest.steps.values()
                if step.status == RuntimeStatus.BLOCKED
            ]
            for step in blocked_steps[:3]:
                instance = project.instances.get(step.instance_id)
                name = instance.name if instance else step.instance_id
                detail = str(step.error or step.message or latest.error or "The step is blocked.").strip()
                reasons.append(
                    f"{name}: {detail} Recommended action: repair the missing or failed upstream input and run the block with prerequisites."
                )
            if not reasons:
                reasons.append(latest.error or "The latest execution is blocked.")
        elif project.status == RuntimeStatus.STALE or any(
            instance.status == RuntimeStatus.STALE for instance in project.instances.values()
        ):
            status = RuntimeStatus.STALE
            stale_instances = [
                instance
                for instance in project.instances.values()
                if instance.status == RuntimeStatus.STALE
            ]
            for instance in stale_instances[:3]:
                step = latest.steps.get(instance.instance_id) if latest else None
                reason, _action, _code = self._instance_diagnostic_reason(
                    project,
                    instance.instance_id,
                    issues=[
                        issue
                        for issue in validation.issues
                        if issue.instance_id == instance.instance_id
                    ],
                    latest_execution=latest,
                    latest_step=step,
                )
                reasons.append(f"{instance.name}: {reason}")
            if not reasons:
                reasons.append("At least one project step requires recalculation.")
        elif project.status == RuntimeStatus.READY and all(
            instance.disabled or instance.status == RuntimeStatus.READY
            for instance in project.instances.values()
        ):
            status = RuntimeStatus.READY
            reasons.append("The project and all enabled steps are ready.")
        elif not project.instances:
            status = RuntimeStatus.DRAFT
            reasons.append("The project does not contain any blocks yet.")
        else:
            status = project.status
            if warnings:
                reasons.extend(issue.message for issue in warnings[:3])
            elif latest:
                reasons.append(f"Latest execution status: {latest.status}.")
            else:
                reasons.append("The project has not been executed yet.")

        runnable = status not in {RuntimeStatus.ARCHIVED, RuntimeStatus.BLOCKED, RuntimeStatus.RUNNING}
        return ProjectHealth(
            status=status,
            badge=self._BADGES.get(status, "◌"),
            label=status.value,
            runnable=runnable,
            error_count=len(errors),
            warning_count=len(warnings),
            latest_execution_status=str(latest.status) if latest else "",
            latest_execution_id=latest.execution_id if latest else "",
            latest_execution_at=latest.created_at if latest else "",
            reasons=tuple(reasons),
        )

    def dependents_of(self, project_id: str) -> tuple[str, ...]:
        dependencies = self.projects.project_dependencies()
        return tuple(sorted(target for target, sources in dependencies.items() if project_id in sources))

    def catalog(self, *, include_archived: bool = True) -> list[ProjectCatalogEntry]:
        dependencies = self.projects.project_dependencies()
        downstream: dict[str, set[str]] = {project_id: set() for project_id in dependencies}
        for target_id, source_ids in dependencies.items():
            for source_id in source_ids:
                downstream.setdefault(source_id, set()).add(target_id)
        output: list[ProjectCatalogEntry] = []
        for project in self.projects.list_projects(include_archived=include_archived):
            output.append(
                ProjectCatalogEntry(
                    project=project,
                    health=self.health(project),
                    run_count=len(self.executions.list(project.project_id)),
                    artifact_count=len(self.artifacts.list(project.project_id)),
                    upstream_project_ids=tuple(sorted(dependencies.get(project.project_id, set()))),
                    downstream_project_ids=tuple(sorted(downstream.get(project.project_id, set()))),
                )
            )
        return sorted(
            output,
            key=lambda item: (
                item.is_archived,
                item.is_template,
                item.project.name.casefold(),
                item.project.project_id,
            ),
        )

    # ------------------------------------------------------------------
    # definition-usage diagnostics
    # ------------------------------------------------------------------
    def definition_usage_diagnostics_index(self) -> dict[str, list[DefinitionUsageDiagnostic]]:
        """Build diagnostics for *all* reusable definitions in one repository scan.

        The left application menu is rebuilt on every Streamlit rerun.  Calling
        :meth:`definition_usage_diagnostics` separately for every definition
        used to validate every project and reread every run dozens of times.
        On Windows this made a simple menu click feel delayed by several
        seconds.  This batch projection validates each project once, reads its
        newest execution once and then groups the instance-specific results by
        ``definition_id``.
        """

        index: dict[str, list[DefinitionUsageDiagnostic]] = {}
        for project in self.projects.list_projects(include_archived=True):
            if not project.instances:
                continue

            validation = self.validator.validate(project, require_inputs=True)
            latest_executions = self.executions.list(project.project_id)
            latest = latest_executions[0] if latest_executions else None
            related_connections: dict[str, set[str]] = {
                instance.instance_id: {
                    connection.connection_id
                    for connection in project.connections
                    if connection.source_instance_id == instance.instance_id
                    or connection.target_instance_id == instance.instance_id
                }
                for instance in project.instances.values()
            }

            for instance in project.instances.values():
                issues = [
                    issue
                    for issue in validation.issues
                    if issue.instance_id == instance.instance_id
                    or (
                        issue.connection_id
                        and issue.connection_id in related_connections.get(instance.instance_id, set())
                    )
                ]
                step = latest.steps.get(instance.instance_id) if latest else None
                reason, action, code = self._instance_diagnostic_reason(
                    project,
                    instance.instance_id,
                    issues=issues,
                    latest_execution=latest,
                    latest_step=step,
                )
                index.setdefault(instance.definition_id, []).append(
                    DefinitionUsageDiagnostic(
                        project_id=project.project_id,
                        project_name=project.name,
                        instance_id=instance.instance_id,
                        instance_name=instance.name,
                        status=instance.status,
                        attention_required=instance.status
                        in {RuntimeStatus.STALE, RuntimeStatus.FAILED, RuntimeStatus.BLOCKED},
                        reason=reason,
                        action=action,
                        code=code,
                    )
                )

        for definition_id, diagnostics in index.items():
            index[definition_id] = sorted(
                diagnostics,
                key=lambda item: (
                    not item.attention_required,
                    item.project_name.casefold(),
                    item.instance_name.casefold(),
                    item.instance_id,
                ),
            )
        return index

    def definition_usage_diagnostics(self, definition_id: str) -> list[DefinitionUsageDiagnostic]:
        """Return instance-specific reasons for every use of one definition.

        This compatibility method delegates to the same batch projection used
        by the menu.  The semantics remain instance-specific: an unrelated
        failed branch of a project does not mark a healthy definition as bad.
        """

        return list(self.definition_usage_diagnostics_index().get(definition_id, ()))

    def _instance_diagnostic_reason(
        self,
        project: ProjectGraph,
        instance_id: str,
        *,
        issues: list[Any],
        latest_execution: Any | None,
        latest_step: Any | None,
    ) -> tuple[str, str, str]:
        instance = project.instances[instance_id]
        status = instance.status
        definition = self.validator.resolve_definition(instance)

        if status == RuntimeStatus.FAILED:
            message = str(
                (latest_step.error if latest_step else "")
                or (latest_step.message if latest_step else "")
                or "The block's latest execution failed."
            ).strip()
            return (
                message,
                "Open the project result or run view, correct this block's configuration/input and retry it with prerequisites.",
                "execution_failed",
            )

        if status == RuntimeStatus.BLOCKED:
            error_issue = next((issue for issue in issues if issue.severity == "ERROR"), None)
            if error_issue is not None:
                return (
                    str(error_issue.message),
                    "Repair the indicated connection, required input or reusable-definition version, then run the block with prerequisites.",
                    str(error_issue.code),
                )
            upstream = self._upstream_problem(project, instance_id)
            if upstream:
                return (
                    upstream,
                    "Repair or complete the upstream block first, then run this block with prerequisites.",
                    "upstream_blocked",
                )
            return (
                "The block is blocked because one of its required inputs is unavailable or invalid.",
                "Open the project validation table, repair the missing input and run the block with prerequisites.",
                "blocked",
            )

        if status == RuntimeStatus.STALE:
            if instance.version_mode == VersionMode.LATEST:
                latest_version = self.library.latest_published_version(instance.definition_id)
                if latest_version and instance.resolved_version and latest_version != instance.resolved_version:
                    return (
                        f"A newer reusable-definition version is published: v{latest_version}; this instance last resolved v{instance.resolved_version}.",
                        "Review the version change and run this block with prerequisites to recalculate its outputs.",
                        "new_definition_version",
                    )

            stale_external = next(
                (
                    connection
                    for connection in project.connections
                    if connection.target_instance_id == instance_id
                    and connection.source_project_id
                    and connection.status == RuntimeStatus.STALE
                ),
                None,
            )
            if stale_external is not None:
                source = self.projects.get(str(stale_external.source_project_id))
                source_name = source.name if source else str(stale_external.source_project_id)
                return (
                    f"The LATEST public input from project '{source_name}' changed and this result has not been recalculated.",
                    "Run this block with prerequisites. Use PINNED instead when the project must stay on a historical artifact.",
                    "external_latest_changed",
                )

            upstream = self._upstream_problem(project, instance_id)
            if upstream:
                return (
                    upstream,
                    "Run the affected upstream block and this block with prerequisites.",
                    "upstream_changed",
                )

            step_message = str((latest_step.message if latest_step else "") or "").strip()
            if step_message:
                return (
                    step_message,
                    "Run this block with prerequisites to create an up-to-date artifact.",
                    "stale_step",
                )
            return (
                "The block's output is out of date after an input, configuration or upstream-artifact change.",
                "Run this block with prerequisites. The runtime will execute only the earlier blocks that are actually needed.",
                "stale",
            )

        if status == RuntimeStatus.WAITING:
            waiting_reason = ""
            if latest_execution and latest_execution.waiting_instance_id == instance_id:
                waiting_reason = str(latest_execution.waiting_reason or "").strip()
            return (
                waiting_reason or "The block is intentionally waiting for interactive input.",
                "Open Published forms and responses, submit the required form, then resume processing.",
                "interactive_wait",
            )

        if status == RuntimeStatus.RUNNING:
            return (
                "The block is currently running.",
                "Wait for the execution to finish before editing or retrying the block.",
                "running",
            )
        if status in {RuntimeStatus.PENDING, RuntimeStatus.DRAFT}:
            return (
                "The block has not produced a current artifact yet.",
                "Run the block with prerequisites when you need its output.",
                "not_executed",
            )
        if status == RuntimeStatus.DISABLED:
            return (
                "The block is disabled in this project.",
                "Enable the instance before attempting to execute it.",
                "disabled",
            )
        if status == RuntimeStatus.ARCHIVED:
            return (
                "The block instance is archived.",
                "Restore or replace the instance before using it.",
                "archived",
            )
        if definition is None:
            return (
                "The referenced reusable definition cannot be resolved.",
                "Select an available definition version or replace the instance.",
                "missing_definition",
            )
        return (
            "The block has a current READY artifact.",
            "No corrective action is required.",
            "ready",
        )

    @staticmethod
    def _upstream_problem(project: ProjectGraph, instance_id: str) -> str:
        problems: list[str] = []
        for connection in project.connections:
            if connection.source_project_id or connection.target_instance_id != instance_id:
                continue
            source = project.instances.get(connection.source_instance_id)
            if source is None:
                continue
            if source.status in {
                RuntimeStatus.STALE,
                RuntimeStatus.FAILED,
                RuntimeStatus.BLOCKED,
                RuntimeStatus.WAITING,
            }:
                problems.append(
                    f"Upstream block '{source.name}' has status {source.status.value}; input '{connection.target_port}' is not current."
                )
        return " ".join(problems[:2])

    # ------------------------------------------------------------------
    # creation / metadata / copies
    # ------------------------------------------------------------------
    def create_blank(
        self,
        *,
        name: str,
        description: str = "",
        tags: list[str] | None = None,
        icon: str = "🧩",
    ) -> ProjectGraph:
        project = ProjectGraph(
            project_id=new_id("project"),
            name=name,
            description=description,
            tags=list(tags or []),
            icon=icon or "🧩",
            metadata={"workspace_role": "working", "created_in_workspace": True},
        )
        return self.projects.create(project)

    def duplicate(
        self,
        project_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
    ) -> ProjectGraph:
        source = self._require(project_id)
        clone = source.model_copy(deep=True)
        clone.project_id = new_id("project")
        clone.name = str(name or f"{source.name} — kopia").strip()
        clone.description = source.description if description is None else str(description)
        clone.status = RuntimeStatus.DRAFT
        clone.publication_status = DefinitionStatus.DRAFT
        clone.visibility = ProjectVisibility.PRIVATE
        clone.release_revision = 0
        clone.release_label = ""
        clone.published_graph_revision = None
        clone.published_at = None
        clone.published_by = ""
        clone.publication_note = ""
        clone.graph_revision = 0
        clone.execution_history = []
        clone.final_artifact_ids = []
        clone.template_key = None
        clone.metadata = {
            **deepcopy(source.metadata),
            "sample": False,
            "template": False,
            "ready_project": False,
            "workspace_role": "working",
            "cloned_from": source.project_id,
            "cloned_at": utc_now(),
        }
        for instance in clone.instances.values():
            instance.status = RuntimeStatus.PENDING
            instance.local_revision = 0
            instance.modified_at = utc_now()
        for connection in clone.connections:
            connection.status = RuntimeStatus.PENDING
        for public_output in clone.public_outputs.values():
            public_output.artifact_id = None
            public_output.artifact_version = None
            public_output.modified_at = utc_now()
        created = self.projects.create(clone)
        source_view = self.projects.get_view(source.project_id)
        if source_view is not None:
            copied_view = source_view.model_copy(deep=True)
            copied_view.project_id = created.project_id
            copied_view.graph_revision = created.graph_revision
            copied_view.view_revision = 0
            self.projects.save_view(copied_view)
        else:
            self.projects.save_view(self.exporter.auto_layout(created))
        return created

    @staticmethod
    def _mark_publication_draft(project: ProjectGraph, *, reason: str) -> None:
        if project.publication_status == DefinitionStatus.PUBLISHED:
            project.metadata["draft_from_release_revision"] = int(project.release_revision or 0)
            project.metadata["draft_reason"] = str(reason or "Project changed after publication.")
            project.metadata["draft_started_at"] = utc_now()
        project.publication_status = DefinitionStatus.DRAFT

    def update_metadata(
        self,
        project_id: str,
        *,
        name: str,
        description: str,
        tags: list[str],
        icon: str,
    ) -> ProjectGraph:
        project = self._require(project_id)
        expected = project.graph_revision
        changed = (
            project.name != name
            or project.description != description
            or project.tags != list(dict.fromkeys(str(tag).strip() for tag in tags if str(tag).strip()))
            or project.icon != (icon or "🧩")
        )
        project.name = name
        project.description = description
        project.tags = list(dict.fromkeys(str(tag).strip() for tag in tags if str(tag).strip()))
        project.icon = icon or "🧩"
        if changed:
            self._mark_publication_draft(project, reason="Project metadata changed after publication.")
        return self.projects.save(project, expected_revision=expected, increment_revision=False)

    def update_ai_policy(
        self,
        project_id: str,
        *,
        mode: str,
        context_scope: str,
    ) -> ProjectGraph:
        """Persist the project default for explicit per-block assistance.

        The policy is metadata only: it does not modify block configurations,
        graph topology or execution artifacts.  Individual blocks may inherit
        it or store an explicit override.
        """

        allowed_modes = {"manual", "local", "ai_preferred", "ai_required"}
        allowed_scopes = {"schema_only", "profile", "sample_values"}
        normalized_mode = str(mode or "manual").strip().casefold()
        normalized_scope = str(context_scope or "profile").strip().casefold()
        if normalized_mode not in allowed_modes:
            raise ValueError(f"Unsupported project AI assistance mode: {mode!r}.")
        if normalized_scope not in allowed_scopes:
            raise ValueError(f"Unsupported project AI context scope: {context_scope!r}.")
        project = self._require(project_id)
        expected = project.graph_revision
        previous = dict(project.metadata.get("ai_policy") or {})
        project.metadata["ai_policy"] = {
            "mode": normalized_mode,
            "context_scope": normalized_scope,
        }
        if previous != project.metadata["ai_policy"]:
            self._mark_publication_draft(project, reason="Project AI assistance policy changed after publication.")
        return self.projects.save(project, expected_revision=expected, increment_revision=False)

    def publish_project(
        self,
        project_id: str,
        *,
        visibility: ProjectVisibility = ProjectVisibility.INTERNAL,
        label: str = "",
        note: str = "",
        published_by: str = "",
        require_ready: bool = False,
    ) -> tuple[ProjectGraph, ProjectRelease]:
        """Publish an immutable, user-facing revision of one ProjectGraph.

        ``graph_revision`` remains the internal optimistic-lock counter.  The
        returned ``ProjectRelease.revision`` is the stable revision number shown
        to users and used for publication history.
        """

        project = self._require(project_id)
        if project.status == RuntimeStatus.ARCHIVED:
            raise ValueError("Restore the project before publishing it.")
        validation = self.validator.validate(project, require_inputs=True)
        if validation.errors:
            raise ValueError(
                "Project cannot be published while validation errors exist: "
                + "; ".join(issue.message for issue in validation.errors[:5])
            )
        if require_ready and project.status != RuntimeStatus.READY:
            raise ValueError("Run the project successfully before publishing this revision.")

        prior_releases = self.projects.list_releases(project_id)
        revision = max((item.revision for item in prior_releases), default=0) + 1
        release_label = str(label or f"r{revision}").strip() or f"r{revision}"
        published_at = utc_now()

        artifact_ids = list(dict.fromkeys([
            *project.final_artifact_ids,
            *(
                output.artifact_id
                for output in project.public_outputs.values()
                if output.artifact_id
            ),
        ]))
        assets_dir = self.projects.release_assets_dir(project_id, revision)
        artifact_manifest: list[dict[str, Any]] = []
        project_dir = self.projects.project_dir(project_id)
        for artifact_id in artifact_ids:
            artifact = self.artifacts.get(project_id, artifact_id)
            if artifact is None:
                artifact_manifest.append({
                    "artifact_id": artifact_id,
                    "status": "MISSING",
                })
                continue
            source = Path(artifact.path)
            if not source.is_absolute():
                source = project_dir / source
            published_relative = ""
            status = "METADATA_ONLY"
            if source.is_file():
                suffix = source.suffix or ".bin"
                filename = f"{safe_slug(artifact.name or artifact.artifact_id, fallback='artifact')}-{safe_slug(artifact.artifact_id)}{suffix}"
                target = assets_dir / filename
                shutil.copy2(source, target)
                published_relative = str(target.relative_to(project_dir))
                status = "COPIED"
            artifact_manifest.append({
                "artifact_id": artifact.artifact_id,
                "name": artifact.name,
                "artifact_type": artifact.artifact_type,
                "artifact_version": artifact.artifact_version,
                "output_port": artifact.output_port,
                "mime_type": artifact.mime_type,
                "fingerprint": artifact.fingerprint,
                "visibility": ArtifactVisibility.PUBLIC.value
                if visibility == ProjectVisibility.PUBLIC
                else artifact.visibility.value,
                "source_path": artifact.path,
                "published_path": published_relative,
                "status": status,
            })

        published_project = project.model_copy(deep=True)
        published_project.publication_status = DefinitionStatus.PUBLISHED
        published_project.visibility = visibility
        published_project.release_revision = revision
        published_project.release_label = release_label
        published_project.published_graph_revision = project.graph_revision
        published_project.published_at = published_at
        published_project.published_by = str(published_by or "").strip()
        published_project.publication_note = str(note or "").strip()
        published_project.metadata.pop("draft_reason", None)
        published_project.metadata.pop("draft_started_at", None)
        published_project.metadata["latest_release_revision"] = revision

        view = self.projects.get_view(project_id) or self.exporter.auto_layout(project)
        release = ProjectRelease(
            project_id=project_id,
            revision=revision,
            label=release_label,
            visibility=visibility,
            graph_revision=project.graph_revision,
            published_at=published_at,
            published_by=str(published_by or "").strip(),
            note=str(note or "").strip(),
            project_snapshot=published_project.model_dump(mode="json"),
            view_snapshot=view.model_dump(mode="json"),
            public_output_ids=list(project.public_outputs),
            final_artifact_ids=list(project.final_artifact_ids),
            artifact_manifest=artifact_manifest,
        )
        self.projects.save_release(release)
        saved = self.projects.save(
            published_project,
            expected_revision=project.graph_revision,
            increment_revision=False,
        )
        return saved, release

    def mark_project_draft(self, project_id: str, *, reason: str = "") -> ProjectGraph:
        project = self._require(project_id)
        expected = project.graph_revision
        self._mark_publication_draft(project, reason=reason or "Project returned to draft state.")
        return self.projects.save(project, expected_revision=expected, increment_revision=False)

    def restore_release_as_draft(self, project_id: str, revision: int) -> ProjectGraph:
        current = self._require(project_id)
        release = self.projects.get_release(project_id, revision)
        if release is None:
            raise FileNotFoundError(f"Unknown project revision r{revision}.")
        restored = ProjectGraph.model_validate(release.project_snapshot)
        restored.project_id = current.project_id
        restored.created_at = current.created_at
        restored.publication_status = DefinitionStatus.DRAFT
        restored.metadata["restored_from_release_revision"] = int(revision)
        restored.metadata["restored_from_release_at"] = utc_now()
        restored.status = RuntimeStatus.STALE if restored.instances else RuntimeStatus.DRAFT
        for instance in restored.instances.values():
            if not instance.disabled and instance.status != RuntimeStatus.ARCHIVED:
                instance.status = RuntimeStatus.STALE
        saved = self.projects.save(
            restored,
            expected_revision=current.graph_revision,
            increment_revision=True,
        )
        try:
            restored_view = GraphViewState.model_validate(release.view_snapshot)
        except Exception:
            restored_view = self.exporter.auto_layout(saved)
        restored_view.project_id = saved.project_id
        restored_view.graph_revision = saved.graph_revision
        restored_view.modified_at = utc_now()
        self.projects.save_view(restored_view, increment_revision=True)
        return saved

    def archive(self, project_id: str) -> ProjectGraph:
        project = self._require(project_id)
        expected = project.graph_revision
        if project.status != RuntimeStatus.ARCHIVED:
            project.metadata["status_before_archive"] = str(project.status)
            project.metadata["publication_status_before_archive"] = str(project.publication_status)
            project.status = RuntimeStatus.ARCHIVED
            project.publication_status = DefinitionStatus.ARCHIVED
            project.metadata["archived_at"] = utc_now()
        return self.projects.save(project, expected_revision=expected, increment_revision=False)

    def restore(self, project_id: str) -> ProjectGraph:
        project = self._require(project_id)
        expected = project.graph_revision
        prior = str(project.metadata.pop("status_before_archive", "DRAFT") or "DRAFT")
        try:
            restored = RuntimeStatus(prior)
        except ValueError:
            restored = RuntimeStatus.DRAFT
        if restored == RuntimeStatus.ARCHIVED:
            restored = RuntimeStatus.DRAFT
        project.status = restored
        publication_prior = str(project.metadata.pop("publication_status_before_archive", "DRAFT") or "DRAFT")
        try:
            project.publication_status = DefinitionStatus(publication_prior)
        except ValueError:
            project.publication_status = DefinitionStatus.DRAFT
        if project.publication_status == DefinitionStatus.ARCHIVED:
            project.publication_status = DefinitionStatus.DRAFT
        project.metadata["restored_at"] = utc_now()
        return self.projects.save(project, expected_revision=expected, increment_revision=False)

    def delete_archived(self, project_id: str) -> None:
        project = self._require(project_id)
        if project.status != RuntimeStatus.ARCHIVED:
            raise ValueError("Only archived projects can be deleted.")
        dependents = self.dependents_of(project_id)
        if dependents:
            names = [self.projects.get(item).name if self.projects.get(item) else item for item in dependents]
            raise ValueError(f"Project is still used by: {', '.join(names)}")
        self.projects.delete(project_id)

    # ------------------------------------------------------------------
    # import / export
    # ------------------------------------------------------------------
    def export_json(self, project_id: str) -> str:
        project = self._require(project_id)
        view = self.projects.get_view(project_id) or GraphViewState(project_id=project_id)
        payload = {
            "schema_version": 1,
            "kind": "ankieterm_project_bundle",
            "project": project.model_dump(mode="json"),
            "view": view.model_dump(mode="json"),
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)

    def import_bundle(self, payload: str | bytes | dict[str, Any], *, name: str | None = None) -> ProjectGraph:
        if isinstance(payload, bytes):
            payload = payload.decode("utf-8-sig")
        if isinstance(payload, str):
            raw = json.loads(payload)
        else:
            raw = deepcopy(payload)
        if not isinstance(raw, dict):
            raise ValueError("Project import must contain a JSON object.")
        project_payload = raw.get("project") if raw.get("kind") in {"ankieterm_project_bundle", "project"} else raw
        project = ProjectGraph.model_validate(project_payload)
        original_id = project.project_id
        project.project_id = new_id("project")
        project.name = str(name or f"{project.name} — import").strip()
        project.status = RuntimeStatus.DRAFT
        project.publication_status = DefinitionStatus.DRAFT
        project.visibility = ProjectVisibility.PRIVATE
        project.release_revision = 0
        project.release_label = ""
        project.published_graph_revision = None
        project.published_at = None
        project.published_by = ""
        project.publication_note = ""
        project.graph_revision = 0
        project.execution_history = []
        project.final_artifact_ids = []
        project.template_key = None
        project.metadata = {
            **deepcopy(project.metadata),
            "sample": False,
            "template": False,
            "ready_project": False,
            "workspace_role": "working",
            "imported_from_project_id": original_id,
            "imported_at": utc_now(),
        }
        for instance in project.instances.values():
            instance.status = RuntimeStatus.PENDING
            instance.local_revision = 0
        for connection in project.connections:
            connection.status = RuntimeStatus.PENDING
        for public_output in project.public_outputs.values():
            public_output.artifact_id = None
            public_output.artifact_version = None
        created = self.projects.create(project)
        view_payload = raw.get("view")
        if isinstance(view_payload, dict):
            try:
                view = GraphViewState.model_validate(view_payload)
                view.project_id = created.project_id
                view.graph_revision = created.graph_revision
                view.view_revision = 0
                self.projects.save_view(view)
            except Exception:
                self.projects.save_view(self.exporter.auto_layout(created))
        else:
            self.projects.save_view(self.exporter.auto_layout(created))
        return created

    # ------------------------------------------------------------------
    def _require(self, project_id: str) -> ProjectGraph:
        project = self.projects.get(project_id)
        if project is None:
            raise KeyError(f"Project not found: {project_id}")
        return project


__all__ = [
    "DefinitionUsageDiagnostic",
    "ProjectCatalogEntry",
    "ProjectHealth",
    "ProjectManager",
]
