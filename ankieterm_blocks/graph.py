"""Graph validation, editing, selection synchronization and safe exports."""

from __future__ import annotations

import html
import json
import math
import re
from collections import defaultdict, deque
from collections.abc import Iterable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from .models import (
    BlockDefinition,
    BlockInstance,
    CallbackToken,
    Connection,
    DefinitionStatus,
    GraphViewState,
    NodeViewState,
    ProjectGraph,
    PublicOutput,
    ArtifactVisibility,
    RuntimeStatus,
    ValidationIssue,
    ValidationResult,
    VersionMode,
    new_id,
    safe_slug,
    utc_now,
)
from .editor_support import profile_for
from .storage import LibraryRepository, ProjectRepository

def _merge_config(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Merge an instance override without introducing an alternative schema."""

    output = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(output.get(key), dict):
            output[key] = _merge_config(output[key], value)
        else:
            output[key] = deepcopy(value)
    return output


_GENERIC_COMPATIBILITY: dict[str, set[str]] = {
    "dataset": {"dataset", "grouped_dataset", "responses_dataset"},
    "grouped_dataset": {"grouped_dataset"},
    "responses_dataset": {"responses_dataset"},
    "configuration": {"configuration", "field_mapping", "value_mapping", "data_schema"},
    "text": {"text"},
    "file": {"file", "report", "chart"},
    "report": {"report"},
}


def artifact_type_compatible(output_type: str, input_types: Iterable[str]) -> bool:
    output = str(output_type or "").strip()
    accepted = {str(item or "").strip() for item in input_types}
    if "*" in accepted or output in accepted:
        return True
    for expected in accepted:
        if output in _GENERIC_COMPATIBILITY.get(expected, set()):
            return True
    return False


@dataclass(frozen=True)
class ResolvedInstance:
    instance: BlockInstance
    definition: BlockDefinition


class GraphValidator:
    def __init__(self, library: LibraryRepository, projects: ProjectRepository) -> None:
        self.library = library
        self.projects = projects

    def resolve_definition(self, instance: BlockInstance) -> BlockDefinition | None:
        if instance.version_mode == VersionMode.PINNED:
            return self.library.get(instance.definition_id, version=instance.definition_version)
        return self.library.get(instance.definition_id)

    @staticmethod
    def _adjacency(project: ProjectGraph) -> tuple[dict[str, set[str]], dict[str, int]]:
        adjacency = {instance_id: set() for instance_id in project.instances}
        indegree = {instance_id: 0 for instance_id in project.instances}
        for connection in project.connections:
            if connection.source_project_id:
                continue
            if connection.source_instance_id not in adjacency or connection.target_instance_id not in adjacency:
                continue
            if connection.target_instance_id not in adjacency[connection.source_instance_id]:
                adjacency[connection.source_instance_id].add(connection.target_instance_id)
                indegree[connection.target_instance_id] += 1
        return adjacency, indegree

    def topological_order(self, project: ProjectGraph) -> list[str]:
        adjacency, indegree = self._adjacency(project)
        queue = deque(sorted((node for node, degree in indegree.items() if degree == 0)))
        output: list[str] = []
        while queue:
            node = queue.popleft()
            output.append(node)
            for target in sorted(adjacency[node]):
                indegree[target] -= 1
                if indegree[target] == 0:
                    queue.append(target)
        return output if len(output) == len(project.instances) else []

    def has_cycle(self, project: ProjectGraph) -> bool:
        return bool(project.instances) and not self.topological_order(project)

    def would_create_cycle(self, project: ProjectGraph, source_id: str, target_id: str) -> bool:
        if source_id == target_id:
            return True
        trial = project.model_copy(deep=True)
        trial.connections.append(
            Connection(
                source_instance_id=source_id,
                source_port="__probe__",
                target_instance_id=target_id,
                target_port="__probe__",
            )
        )
        return self.has_cycle(trial)

    def _project_dependency_cycle(self, target_project_id: str, source_project_id: str) -> bool:
        dependencies = self.projects.project_dependencies()
        dependencies.setdefault(target_project_id, set()).add(source_project_id)
        visiting: set[str] = set()
        visited: set[str] = set()

        def walk(node: str) -> bool:
            if node in visiting:
                return True
            if node in visited:
                return False
            visiting.add(node)
            for child in dependencies.get(node, set()):
                if walk(child):
                    return True
            visiting.remove(node)
            visited.add(node)
            return False

        return any(walk(node) for node in list(dependencies))

    def validate_connection(self, project: ProjectGraph, connection: Connection) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        target_instance = project.instances.get(connection.target_instance_id)
        if target_instance is None:
            issues.append(
                ValidationIssue(
                    code="missing_target_instance",
                    message=f"Target instance does not exist: {connection.target_instance_id}",
                    connection_id=connection.connection_id,
                )
            )
            return issues
        target_definition = self.resolve_definition(target_instance)
        if target_definition is None:
            issues.append(
                ValidationIssue(
                    code="missing_target_definition",
                    message=f"Cannot resolve target definition for {target_instance.name}.",
                    instance_id=target_instance.instance_id,
                    connection_id=connection.connection_id,
                )
            )
            return issues
        target_port = target_definition.input_port(connection.target_port)
        if target_port is None:
            issues.append(
                ValidationIssue(
                    code="missing_target_port",
                    message=f"Input port does not exist: {connection.target_port}",
                    instance_id=target_instance.instance_id,
                    connection_id=connection.connection_id,
                )
            )
            return issues

        source_type = ""
        if connection.source_project_id:
            source_project = self.projects.get(connection.source_project_id)
            if source_project is None:
                issues.append(
                    ValidationIssue(
                        code="missing_source_project",
                        message=f"Source project does not exist: {connection.source_project_id}",
                        connection_id=connection.connection_id,
                    )
                )
                return issues
            public_output = source_project.public_outputs.get(str(connection.source_public_output_id or ""))
            if public_output is None or public_output.visibility.value != "PUBLIC":
                issues.append(
                    ValidationIssue(
                        code="private_or_missing_output",
                        message="Cross-project connection requires a public output.",
                        connection_id=connection.connection_id,
                    )
                )
                return issues
            source_type = public_output.artifact_type
            if self._project_dependency_cycle(project.project_id, source_project.project_id):
                issues.append(
                    ValidationIssue(
                        code="project_cycle",
                        message="This cross-project connection would create a project dependency cycle.",
                        connection_id=connection.connection_id,
                    )
                )
        else:
            source_instance = project.instances.get(connection.source_instance_id)
            if source_instance is None:
                issues.append(
                    ValidationIssue(
                        code="missing_source_instance",
                        message=f"Source instance does not exist: {connection.source_instance_id}",
                        connection_id=connection.connection_id,
                    )
                )
                return issues
            source_definition = self.resolve_definition(source_instance)
            if source_definition is None:
                issues.append(
                    ValidationIssue(
                        code="missing_source_definition",
                        message=f"Cannot resolve source definition for {source_instance.name}.",
                        instance_id=source_instance.instance_id,
                        connection_id=connection.connection_id,
                    )
                )
                return issues
            source_port = source_definition.output_port(connection.source_port)
            if source_port is None:
                issues.append(
                    ValidationIssue(
                        code="missing_source_port",
                        message=f"Output port does not exist: {connection.source_port}",
                        instance_id=source_instance.instance_id,
                        connection_id=connection.connection_id,
                    )
                )
                return issues
            source_type = source_port.artifact_type
            if self.would_create_cycle(project, connection.source_instance_id, connection.target_instance_id):
                issues.append(
                    ValidationIssue(
                        code="cycle",
                        message="Connection would create a cycle in the project DAG.",
                        connection_id=connection.connection_id,
                    )
                )

        if not artifact_type_compatible(source_type, target_port.accepted_types()):
            issues.append(
                ValidationIssue(
                    code="incompatible_ports",
                    message=(
                        f"Incompatible ports: output '{source_type}' cannot feed "
                        f"input '{target_port.artifact_type}'."
                    ),
                    connection_id=connection.connection_id,
                    details={"output_type": source_type, "accepted": sorted(target_port.accepted_types())},
                )
            )

        current_bindings = [
            item
            for item in project.connections
            if item.connection_id != connection.connection_id
            and item.target_instance_id == connection.target_instance_id
            and item.target_port == connection.target_port
        ]
        if current_bindings and not target_port.multiple:
            issues.append(
                ValidationIssue(
                    code="input_already_connected",
                    message=f"Input port '{connection.target_port}' accepts one connection only.",
                    connection_id=connection.connection_id,
                )
            )
        return issues

    def validate(self, project: ProjectGraph, *, require_inputs: bool = True) -> ValidationResult:
        issues: list[ValidationIssue] = []
        resolved: dict[str, BlockDefinition] = {}
        for instance in project.instances.values():
            definition = self.resolve_definition(instance)
            if definition is None:
                issues.append(
                    ValidationIssue(
                        code="missing_definition",
                        message=(
                            f"Definition {instance.definition_id} "
                            f"({instance.version_mode} {instance.definition_version or ''}) is unavailable."
                        ),
                        instance_id=instance.instance_id,
                    )
                )
                continue
            resolved[instance.instance_id] = definition
            if instance.version_mode == VersionMode.LATEST:
                latest = self.library.latest_published_version(instance.definition_id)
                if latest is None:
                    issues.append(
                        ValidationIssue(
                            code="latest_without_publication",
                            message=f"LATEST instance '{instance.name}' has no published definition version.",
                            instance_id=instance.instance_id,
                        )
                    )
                elif instance.resolved_version and instance.resolved_version != latest:
                    issues.append(
                        ValidationIssue(
                            code="stale_latest",
                            severity="WARNING",
                            message=(
                                f"LATEST instance '{instance.name}' resolved v{instance.resolved_version}, "
                                f"while v{latest} is now published. Recalculation is required."
                            ),
                            instance_id=instance.instance_id,
                        )
                    )
            missing_packages = [dep for dep in definition.package_dependencies if not self._package_available(dep)]
            if missing_packages:
                issues.append(
                    ValidationIssue(
                        code="missing_packages",
                        severity="WARNING",
                        message=f"Optional packages are unavailable: {', '.join(missing_packages)}",
                        instance_id=instance.instance_id,
                        details={"packages": missing_packages},
                    )
                )

        for connection in project.connections:
            issues.extend(self.validate_connection(project, connection))

        if require_inputs:
            bindings: dict[tuple[str, str], int] = defaultdict(int)
            for connection in project.connections:
                bindings[(connection.target_instance_id, connection.target_port)] += 1
            for instance_id, definition in resolved.items():
                if project.instances[instance_id].disabled:
                    continue
                for port in definition.input_ports:
                    if port.required and bindings[(instance_id, port.name)] == 0:
                        issues.append(
                            ValidationIssue(
                                code="missing_input",
                                message=f"Required input '{port.name}' is not connected.",
                                instance_id=instance_id,
                            )
                        )

        order = self.topological_order(project)
        if project.instances and not order:
            issues.append(ValidationIssue(code="cycle", message="Project graph contains a cycle."))
        return ValidationResult(issues=issues, topological_order=order)

    @staticmethod
    def _package_available(requirement: str) -> bool:
        package = re.split(r"[<>=!~\[]", str(requirement or "").strip(), maxsplit=1)[0].replace("-", "_")
        if not package:
            return True
        package = {"scikit_learn": "sklearn", "python_docx": "docx", "pillow": "PIL"}.get(package, package)
        try:
            import importlib.util

            return importlib.util.find_spec(package) is not None
        except Exception:
            return False


class GraphEditorService:
    """State-safe mutations of one project graph."""

    def __init__(self, library: LibraryRepository, projects: ProjectRepository) -> None:
        self.library = library
        self.projects = projects
        self.validator = GraphValidator(library, projects)

    def _save(self, project: ProjectGraph, expected_revision: int) -> ProjectGraph:
        # Any semantic graph/configuration mutation creates a new draft over the
        # last published project release.  Presentation-only view changes are
        # stored by ProjectRepository.save_view and never enter this method.
        if project.publication_status == DefinitionStatus.PUBLISHED:
            project.metadata["draft_from_release_revision"] = int(project.release_revision or 0)
            project.metadata["draft_reason"] = "Project graph or block configuration changed after publication."
            project.metadata["draft_started_at"] = utc_now()
        project.publication_status = DefinitionStatus.DRAFT
        return self.projects.save(project, expected_revision=expected_revision, increment_revision=True)

    def add_instance(
        self,
        project_id: str,
        *,
        definition_id: str,
        name: str | None = None,
        version_mode: VersionMode = VersionMode.PINNED,
        version: int | None = None,
        local_overrides: dict[str, Any] | None = None,
    ) -> ProjectGraph:
        project = self._require(project_id)
        expected = project.graph_revision
        if version_mode == VersionMode.PINNED:
            selected_version = version or self.library.latest_published_version(definition_id)
            definition = self.library.get(definition_id, version=selected_version)
            if definition is None:
                raise ValueError("PINNED instance requires an existing published version.")
        else:
            selected_version = None
            definition = self.library.get(definition_id)
            if definition is None:
                raise ValueError("LATEST instance requires a published definition.")
        instance = BlockInstance(
            definition_id=definition_id,
            name=name or definition.name,
            version_mode=version_mode,
            definition_version=selected_version,
            resolved_version=definition.version,
            local_overrides=deepcopy(local_overrides or {}),
        )
        project.instances[instance.instance_id] = instance
        project.status = RuntimeStatus.STALE if len(project.instances) > 1 else RuntimeStatus.DRAFT
        return self._save(project, expected)

    def add_instance_connected(
        self,
        project_id: str,
        *,
        definition_id: str,
        selected_instance_id: str,
        direction: str,
        source_port: str,
        target_port: str,
        name: str | None = None,
        version_mode: VersionMode = VersionMode.PINNED,
        version: int | None = None,
        local_overrides: dict[str, Any] | None = None,
        replace_target_input: bool = False,
    ) -> ProjectGraph:
        """Add one instance and connect it in a single graph revision.

        ``direction='after'`` connects the selected existing instance to the
        newly created one. ``direction='before'`` connects the new instance to
        the selected existing instance.  The operation is atomic: an invalid
        port, a type mismatch or an occupied single input leaves the project
        unchanged instead of creating a stray, unconnected node.
        """

        project = self._require(project_id)
        expected = project.graph_revision
        selected = project.instances.get(selected_instance_id)
        if selected is None:
            raise ValueError(f"Selected instance does not exist: {selected_instance_id}")

        normalized_direction = str(direction or "").strip().casefold()
        if normalized_direction not in {"after", "before"}:
            raise ValueError("Connected insertion direction must be 'after' or 'before'.")

        if version_mode == VersionMode.PINNED:
            selected_version = version or self.library.latest_published_version(definition_id)
            definition = self.library.get(definition_id, version=selected_version)
            if definition is None:
                raise ValueError("PINNED instance requires an existing published version.")
        else:
            selected_version = None
            definition = self.library.get(definition_id)
            if definition is None:
                raise ValueError("LATEST instance requires a published definition.")

        instance = BlockInstance(
            definition_id=definition_id,
            name=name or definition.name,
            version_mode=version_mode,
            definition_version=selected_version,
            resolved_version=definition.version,
            local_overrides=deepcopy(local_overrides or {}),
        )
        candidate = project.model_copy(deep=True)
        candidate.instances[instance.instance_id] = instance

        if normalized_direction == "after":
            connection = Connection(
                source_instance_id=selected_instance_id,
                source_port=source_port,
                target_instance_id=instance.instance_id,
                target_port=target_port,
                version_mode=VersionMode.LATEST,
            )
        else:
            connection = Connection(
                source_instance_id=instance.instance_id,
                source_port=source_port,
                target_instance_id=selected_instance_id,
                target_port=target_port,
                version_mode=VersionMode.LATEST,
            )
            if replace_target_input:
                candidate.connections = [
                    item
                    for item in candidate.connections
                    if not (
                        item.target_instance_id == selected_instance_id
                        and item.target_port == target_port
                    )
                ]

        issues = self.validator.validate_connection(candidate, connection)
        errors = [issue for issue in issues if issue.severity == "ERROR"]
        if errors:
            raise ValueError(self._connection_error_message(errors))

        candidate.connections.append(connection)
        candidate.status = RuntimeStatus.STALE if len(candidate.instances) > 1 else RuntimeStatus.DRAFT
        self._mark_downstream_stale(candidate, connection.target_instance_id, include_self=True)
        return self._save(candidate, expected)

    def create_definition_and_add_instance(
        self,
        project_id: str,
        *,
        implementation: str,
        name: str,
        selected_instance_id: str | None = None,
        direction: str = "unconnected",
        source_port: str | None = None,
        target_port: str | None = None,
        replace_target_input: bool = False,
        description: str | None = None,
    ) -> tuple[ProjectGraph, BlockDefinition, str]:
        """Create a native reusable definition and immediately add its first instance.

        The project editor exposes this as the ordinary **Create new block**
        route, so a user never has to visit the Block library first. Under the
        hood the platform still keeps the architectural invariant that every
        project instance references an independently stored definition.

        A valid profile is created as draft, published as version 1 and then
        inserted into the graph. If graph insertion fails, the just-created
        definition is removed again because no project can reference it yet.
        """

        profile = profile_for(implementation)
        definition = BlockDefinition(
            definition_id=new_id("definition"),
            block_type=str(profile.get("block_type") or implementation),
            category=str(profile.get("category") or "result_stores"),
            name=str(name or profile.get("label") or implementation).strip(),
            description=str(description if description is not None else profile.get("description") or ""),
            implementation=str(implementation),
            input_ports=[item.model_copy(deep=True) for item in profile.get("input_ports", [])],
            output_ports=[item.model_copy(deep=True) for item in profile.get("output_ports", [])],
            default_config=deepcopy(profile.get("default_config") or {}),
            author="user",
            metadata={
                "created_from_project": project_id,
                "created_by_project_editor": True,
                "ready_to_use": False,
            },
        )
        self.library.create(definition)
        published = self.library.publish(
            definition.definition_id,
            change_note="Initial version created from the project editor.",
        )
        try:
            before = set(self._require(project_id).instances)
            normalized_direction = str(direction or "unconnected").strip().casefold()
            if normalized_direction == "unconnected" or not selected_instance_id:
                saved = self.add_instance(
                    project_id,
                    definition_id=published.definition_id,
                    name=definition.name,
                    version_mode=VersionMode.PINNED,
                    version=published.version,
                )
            else:
                if not source_port or not target_port:
                    raise ValueError("Connected insertion requires compatible source and target ports.")
                saved = self.add_instance_connected(
                    project_id,
                    definition_id=published.definition_id,
                    name=definition.name,
                    version_mode=VersionMode.PINNED,
                    version=published.version,
                    selected_instance_id=selected_instance_id,
                    direction=normalized_direction,
                    source_port=source_port,
                    target_port=target_port,
                    replace_target_input=replace_target_input,
                )
            added_id = next((item for item in saved.instances if item not in before), "")
            if not added_id:
                raise RuntimeError("The new project block was not created.")
            return saved, published, added_id
        except Exception:
            self.library.delete_definition(definition.definition_id)
            raise

    def insert_join_before_instance(
        self,
        project_id: str,
        *,
        target_instance_id: str,
        target_port: str = "dataset",
        name: str = "Join data sources",
    ) -> tuple[ProjectGraph, BlockDefinition, str]:
        """Insert a native multi-dataset JOIN immediately before one block.

        Data Model deliberately accepts one already assembled dataset.  This
        helper is the user-friendly bridge for the common case in which the
        user discovers, while editing a Data Model, that two or more sources
        first need to be combined.  The operation is atomic:

        * a reusable JOIN definition is created and published;
        * the JOIN output is connected to the selected target input;
        * an existing target input, if present, is rewired as the first JOIN
          input instead of being silently discarded;
        * failures roll back the just-created definition and leave the graph
          unchanged.
        """

        profile = profile_for("join")
        definition = BlockDefinition(
            definition_id=new_id("definition"),
            block_type=str(profile.get("block_type") or "join"),
            category=str(profile.get("category") or "joins"),
            name=str(name or profile.get("label") or "Data join").strip(),
            description=str(profile.get("description") or ""),
            implementation="join",
            input_ports=[item.model_copy(deep=True) for item in profile.get("input_ports", [])],
            output_ports=[item.model_copy(deep=True) for item in profile.get("output_ports", [])],
            default_config=deepcopy(profile.get("default_config") or {}),
            author="user",
            metadata={
                "created_from_project": project_id,
                "created_by_project_editor": True,
                "created_as_join_before": target_instance_id,
                "ready_to_use": False,
            },
        )
        self.library.create(definition)
        published = self.library.publish(
            definition.definition_id,
            change_note="Initial JOIN version created from the project editor.",
        )
        try:
            project = self._require(project_id)
            expected = project.graph_revision
            target = project.instances.get(target_instance_id)
            if target is None:
                raise ValueError(f"Target instance does not exist: {target_instance_id}")
            target_definition = self.validator.resolve_definition(target)
            if target_definition is None:
                raise ValueError(f"Cannot resolve target definition for {target_instance_id}.")
            target_spec = target_definition.input_port(target_port)
            if target_spec is None:
                raise ValueError(f"Input port does not exist: {target_port}")
            if not artifact_type_compatible("dataset", target_spec.accepted_types()):
                raise ValueError(
                    f"Input port '{target_port}' does not accept a dataset and cannot be preceded by a JOIN."
                )

            join_instance = BlockInstance(
                definition_id=published.definition_id,
                name=definition.name,
                version_mode=VersionMode.PINNED,
                definition_version=published.version,
                resolved_version=published.version,
                local_overrides={},
            )
            candidate = project.model_copy(deep=True)
            candidate.instances[join_instance.instance_id] = join_instance

            previous_inputs = [
                item.model_copy(deep=True)
                for item in candidate.connections
                if item.target_instance_id == target_instance_id and item.target_port == target_port
            ]
            candidate.connections = [
                item
                for item in candidate.connections
                if not (
                    item.target_instance_id == target_instance_id
                    and item.target_port == target_port
                )
            ]

            join_to_target = Connection(
                source_instance_id=join_instance.instance_id,
                source_port="dataset",
                target_instance_id=target_instance_id,
                target_port=target_port,
                version_mode=VersionMode.LATEST,
                metadata={"created_by": "insert_join_before_instance"},
            )
            errors = [
                item
                for item in self.validator.validate_connection(candidate, join_to_target)
                if item.severity == "ERROR"
            ]
            if errors:
                raise ValueError(self._connection_error_message(errors))
            candidate.connections.append(join_to_target)

            for previous in previous_inputs:
                rewired = Connection(
                    source_instance_id=previous.source_instance_id,
                    source_port=previous.source_port,
                    target_instance_id=join_instance.instance_id,
                    target_port="datasets",
                    source_project_id=previous.source_project_id,
                    source_public_output_id=previous.source_public_output_id,
                    version_mode=previous.version_mode,
                    pinned_artifact_id=previous.pinned_artifact_id,
                    status=previous.status,
                    metadata={
                        **deepcopy(previous.metadata),
                        "rewired_from_connection_id": previous.connection_id,
                        "created_by": "insert_join_before_instance",
                    },
                )
                errors = [
                    item
                    for item in self.validator.validate_connection(candidate, rewired)
                    if item.severity == "ERROR"
                ]
                if errors:
                    raise ValueError(self._connection_error_message(errors))
                candidate.connections.append(rewired)

            candidate.status = RuntimeStatus.STALE if candidate.instances else RuntimeStatus.DRAFT
            self._mark_downstream_stale(candidate, target_instance_id, include_self=True)
            saved = self._save(candidate, expected)
            return saved, published, join_instance.instance_id
        except Exception:
            self.library.delete_definition(definition.definition_id)
            raise

    def remove_instance(
        self,
        project_id: str,
        instance_id: str,
        *,
        expected_revision: int | None = None,
        expected_definition_id: str | None = None,
    ) -> ProjectGraph:
        """Remove exactly one persisted instance and all of its incident edges.

        The operation is an optimistic, exact-target transaction.  Callers may
        fence both the reviewed graph revision and the reusable definition id.
        The mutation is prepared on a deep copy, persisted atomically and then
        verified against the complete pre-removal set of instance ids.  A
        successful return therefore means that *only* ``instance_id`` vanished;
        a stale UI selection can never silently remove the last/first block.
        """

        original = self._require(project_id)
        current_revision = int(original.graph_revision)
        if expected_revision is not None and current_revision != int(expected_revision):
            raise RuntimeError(
                "Project changed after the removal request: "
                f"expected revision {int(expected_revision)}, current {current_revision}. "
                "Nothing was removed; review the current graph and try again."
            )
        if instance_id not in original.instances:
            return original

        reviewed_instance = original.instances[instance_id]
        if expected_definition_id and str(reviewed_instance.definition_id) != str(expected_definition_id):
            raise RuntimeError(
                "Removal target identity changed: "
                f"instance '{instance_id}' now references definition "
                f"'{reviewed_instance.definition_id}', expected '{expected_definition_id}'. "
                "Nothing was removed."
            )

        expected = current_revision
        before_ids = set(original.instances)
        expected_after_ids = before_ids - {instance_id}
        candidate = original.model_copy(deep=True)
        direct_downstream = {
            connection.target_instance_id
            for connection in candidate.connections
            if connection.source_instance_id == instance_id
            and connection.target_instance_id in candidate.instances
        }
        candidate.instances.pop(instance_id)
        candidate.connections = [
            connection
            for connection in candidate.connections
            if connection.source_instance_id != instance_id
            and connection.target_instance_id != instance_id
        ]
        candidate.public_outputs = {
            key: output
            for key, output in candidate.public_outputs.items()
            if output.instance_id != instance_id
        }
        for downstream_id in sorted(direct_downstream):
            if downstream_id in candidate.instances:
                self._mark_downstream_stale(candidate, downstream_id, include_self=True)
        candidate.status = RuntimeStatus.STALE if candidate.instances else RuntimeStatus.DRAFT
        saved = self._save(candidate, expected)

        persisted = self.projects.get(project_id)
        if persisted is None:
            raise RuntimeError("The project disappeared while verifying the removal.")

        actual_ids = set(persisted.instances)
        if actual_ids != expected_after_ids:
            missing_other = sorted(expected_after_ids - actual_ids)
            unexpected = sorted(actual_ids - expected_after_ids)
            raise RuntimeError(
                "Removal verification failed: the persisted instance set is not the exact "
                f"pre-removal set minus '{instance_id}'. "
                f"Unexpectedly missing={missing_other or 'none'}, unexpected={unexpected or 'none'}."
            )
        if instance_id in persisted.instances:
            raise RuntimeError(
                f"Removal verification failed: block '{instance_id}' is still present in the persisted project."
            )
        dangling = [
            connection.connection_id
            for connection in persisted.connections
            if connection.source_instance_id == instance_id
            or connection.target_instance_id == instance_id
        ]
        if dangling:
            raise RuntimeError(
                "Removal verification failed: incident connections are still present: "
                + ", ".join(dangling)
            )
        if expected_definition_id and any(
            existing_id != instance_id
            and str(existing.definition_id) != str(original.instances[existing_id].definition_id)
            for existing_id, existing in persisted.instances.items()
            if existing_id in original.instances
        ):
            raise RuntimeError(
                "Removal verification failed: an unrelated instance changed identity during the transaction."
            )
        # Return the exact object reloaded from durable storage so every caller
        # continues from the same canonical graph that passed the postcondition
        # checks above.
        return persisted

    def connect(self, project_id: str, connection: Connection) -> ProjectGraph:
        project = self._require(project_id)
        expected = project.graph_revision
        issues = self.validator.validate_connection(project, connection)
        errors = [issue for issue in issues if issue.severity == "ERROR"]
        if errors:
            raise ValueError(self._connection_error_message(errors))
        project.connections.append(connection)
        self._mark_downstream_stale(project, connection.target_instance_id, include_self=True)
        return self._save(project, expected)

    def connect_many(
        self,
        project_id: str,
        connections: Iterable[Connection],
        *,
        replace_single_inputs: bool = False,
    ) -> ProjectGraph:
        """Create several typed connections in one atomic graph revision.

        This is used by guided setup assistants such as the Report wizard.  A
        partial wiring is worse than no wiring, therefore every candidate is
        validated against the same temporary graph and the project is saved
        only after the complete set succeeds.  Existing identical connections
        are ignored.
        """

        project = self._require(project_id)
        expected = project.graph_revision
        candidate = project.model_copy(deep=True)
        changed = False
        touched_targets: set[str] = set()

        for raw in connections:
            connection = raw.model_copy(deep=True)
            target_instance = candidate.instances.get(connection.target_instance_id)
            target_definition = self.validator.resolve_definition(target_instance) if target_instance else None
            target_port = target_definition.input_port(connection.target_port) if target_definition else None
            if target_port is None:
                raise ValueError(f"Input port does not exist: {connection.target_port}")

            identical = any(
                item.source_instance_id == connection.source_instance_id
                and item.source_port == connection.source_port
                and item.target_instance_id == connection.target_instance_id
                and item.target_port == connection.target_port
                and item.source_project_id == connection.source_project_id
                and item.source_public_output_id == connection.source_public_output_id
                and item.version_mode == connection.version_mode
                and item.pinned_artifact_id == connection.pinned_artifact_id
                for item in candidate.connections
            )
            if identical:
                continue

            if replace_single_inputs and not target_port.multiple:
                candidate.connections = [
                    item
                    for item in candidate.connections
                    if not (
                        item.target_instance_id == connection.target_instance_id
                        and item.target_port == connection.target_port
                    )
                ]

            issues = self.validator.validate_connection(candidate, connection)
            errors = [issue for issue in issues if issue.severity == "ERROR"]
            if errors:
                raise ValueError(self._connection_error_message(errors))
            candidate.connections.append(connection)
            changed = True
            touched_targets.add(connection.target_instance_id)

        if not changed:
            return project
        for target_instance_id in sorted(touched_targets):
            self._mark_downstream_stale(candidate, target_instance_id, include_self=True)
        return self._save(candidate, expected)

    def create_chart_for_report(
        self,
        project_id: str,
        *,
        report_instance_id: str,
        dataset_source_instance_id: str,
        dataset_source_port: str,
        name: str = "Chart for report",
    ) -> tuple[ProjectGraph, BlockDefinition, str]:
        """Create one Chart block and wire dataset -> Chart -> Report atomically.

        The helper keeps the architecture reusable: it creates a normal
        published Chart definition, a normal project instance and two typed
        graph connections.  If any validation or save step fails, the freshly
        created definition is removed and the original ProjectGraph is left
        untouched.
        """

        project = self._require(project_id)
        expected = project.graph_revision
        report_instance = project.instances.get(report_instance_id)
        report_definition = self.validator.resolve_definition(report_instance) if report_instance else None
        if report_definition is None or report_definition.implementation != "report":
            raise ValueError("The selected target is not a Report block.")
        source_instance = project.instances.get(dataset_source_instance_id)
        source_definition = self.validator.resolve_definition(source_instance) if source_instance else None
        source_port = source_definition.output_port(dataset_source_port) if source_definition else None
        if source_port is None:
            raise ValueError("The selected dataset output does not exist.")

        profile = profile_for("chart")
        definition = BlockDefinition(
            definition_id=new_id("definition"),
            block_type=str(profile.get("block_type") or "chart"),
            category=str(profile.get("category") or "charts"),
            name=str(name or profile.get("label") or "Chart").strip(),
            description=str(profile.get("description") or ""),
            implementation="chart",
            input_ports=[item.model_copy(deep=True) for item in profile.get("input_ports", [])],
            output_ports=[item.model_copy(deep=True) for item in profile.get("output_ports", [])],
            default_config=deepcopy(profile.get("default_config") or {}),
            author="user",
            metadata={
                "created_from_project": project_id,
                "created_by_report_wizard": True,
                "ready_to_use": False,
            },
        )
        self.library.create(definition)
        published = self.library.publish(
            definition.definition_id,
            change_note="Initial Chart version created by the guided Report setup.",
        )
        try:
            chart_instance = BlockInstance(
                definition_id=published.definition_id,
                name=definition.name,
                version_mode=VersionMode.PINNED,
                definition_version=published.version,
                resolved_version=published.version,
            )
            candidate = project.model_copy(deep=True)
            candidate.instances[chart_instance.instance_id] = chart_instance
            source_to_chart = Connection(
                source_instance_id=dataset_source_instance_id,
                source_port=dataset_source_port,
                target_instance_id=chart_instance.instance_id,
                target_port="dataset",
                version_mode=VersionMode.LATEST,
                metadata={"created_by": "guided_report_setup"},
            )
            chart_to_report = Connection(
                source_instance_id=chart_instance.instance_id,
                source_port="chart",
                target_instance_id=report_instance_id,
                target_port="charts",
                version_mode=VersionMode.LATEST,
                metadata={"created_by": "guided_report_setup"},
            )
            for connection in (source_to_chart, chart_to_report):
                errors = [
                    issue
                    for issue in self.validator.validate_connection(candidate, connection)
                    if issue.severity == "ERROR"
                ]
                if errors:
                    raise ValueError(self._connection_error_message(errors))
                candidate.connections.append(connection)
            candidate.status = RuntimeStatus.STALE
            self._mark_downstream_stale(candidate, chart_instance.instance_id, include_self=True)
            self._mark_downstream_stale(candidate, report_instance_id, include_self=True)
            saved = self._save(candidate, expected)
            return saved, published, chart_instance.instance_id
        except Exception:
            self.library.delete_definition(definition.definition_id)
            raise

    @staticmethod
    def _connection_error_message(errors: list[ValidationIssue]) -> str:
        """Return one actionable connection error instead of an error dump.

        A single drag can technically violate several graph invariants at once
        (for example: wrong artifact type, occupied input and a cycle). Showing
        every validator sentence produces noise and leaves the user without a
        clear next action. The editor therefore reports the most fundamental
        problem first and keeps the complete issue list available to callers
        through the validator API.
        """

        priority = {
            "missing_source_project": 0,
            "missing_source_instance": 0,
            "missing_target_instance": 0,
            "missing_source_definition": 1,
            "missing_target_definition": 1,
            "missing_source_port": 2,
            "missing_target_port": 2,
            "private_or_missing_output": 3,
            "incompatible_ports": 4,
            # A cycle is a structural graph error and is more fundamental than
            # the fact that a single input happens to be occupied. Wrong-type
            # connections remain the first actionable error when both apply.
            "project_cycle": 5,
            "cycle": 5,
            "input_already_connected": 6,
        }
        primary = min(errors, key=lambda item: priority.get(item.code, 99))
        hints = {
            "incompatible_ports": "Choose an output whose artifact type is accepted by the selected input port.",
            "input_already_connected": "Use Replace input or disconnect the current source first.",
            "cycle": "Choose a source that is upstream from this block, not one of its downstream results.",
            "project_cycle": "Choose a project that does not already depend on this project.",
            "private_or_missing_output": "Publish the source as a public project output before connecting it.",
        }
        hint = hints.get(primary.code)
        return f"{primary.message} {hint}" if hint else primary.message

    def bind_input(self, project_id: str, connection: Connection) -> ProjectGraph:
        """Bind or replace one typed input atomically.

        For a single-cardinality input this method validates the new connection
        against a temporary graph with the old binding removed, then persists
        the replacement in one project revision. This is the operation used by
        friendly editors such as Filter's visible dataset selector.

        Multiple-cardinality ports keep their ordinary append semantics.
        """

        project = self._require(project_id)
        expected = project.graph_revision
        target_instance = project.instances.get(connection.target_instance_id)
        target_definition = self.validator.resolve_definition(target_instance) if target_instance else None
        if target_definition is None:
            raise ValueError(f"Cannot resolve target definition for {connection.target_instance_id}.")
        target_port = target_definition.input_port(connection.target_port)
        if target_port is None:
            raise ValueError(f"Input port does not exist: {connection.target_port}")

        # Compare against the persisted graph before removing a previous
        # single-input binding. Selecting the current source must not create a
        # fresh connection id, increment the graph revision or mark anything
        # STALE.
        if any(
            item.source_instance_id == connection.source_instance_id
            and item.source_port == connection.source_port
            and item.target_instance_id == connection.target_instance_id
            and item.target_port == connection.target_port
            and item.source_project_id == connection.source_project_id
            and item.source_public_output_id == connection.source_public_output_id
            and item.version_mode == connection.version_mode
            and item.pinned_artifact_id == connection.pinned_artifact_id
            for item in project.connections
        ):
            return project

        candidate = project.model_copy(deep=True)
        if not target_port.multiple:
            candidate.connections = [
                item
                for item in candidate.connections
                if not (
                    item.target_instance_id == connection.target_instance_id
                    and item.target_port == connection.target_port
                )
            ]

        issues = self.validator.validate_connection(candidate, connection)
        errors = [issue for issue in issues if issue.severity == "ERROR"]
        if errors:
            raise ValueError(self._connection_error_message(errors))

        candidate.connections.append(connection)
        self._mark_downstream_stale(candidate, connection.target_instance_id, include_self=True)
        return self._save(candidate, expected)

    def bind_inputs(self, project_id: str, connections: Iterable[Connection]) -> ProjectGraph:
        """Apply several typed input bindings in one atomic graph revision.

        This operation is used by guided setup flows such as the Report setup
        assistant.  Every proposed edge is validated against the same temporary
        graph, so the user never ends up with half of a multi-input setup when a
        later edge is invalid.  Existing identical edges are treated as no-ops.

        For single-cardinality input ports the current binding is replaced.
        Multiple-cardinality ports append compatible, non-duplicate inputs.
        """

        proposed = [item.model_copy(deep=True) for item in connections]
        project = self._require(project_id)
        if not proposed:
            return project

        expected = project.graph_revision
        candidate = project.model_copy(deep=True)
        changed_targets: set[str] = set()
        single_targets: set[tuple[str, str]] = set()
        changed = False

        for connection in proposed:
            target_instance = candidate.instances.get(connection.target_instance_id)
            target_definition = self.validator.resolve_definition(target_instance) if target_instance else None
            if target_definition is None:
                raise ValueError(f"Cannot resolve target definition for {connection.target_instance_id}.")
            target_port = target_definition.input_port(connection.target_port)
            if target_port is None:
                raise ValueError(f"Input port does not exist: {connection.target_port}")

            signature = (
                str(connection.source_project_id or ""),
                str(connection.source_public_output_id or ""),
                connection.source_instance_id,
                connection.source_port,
                connection.target_instance_id,
                connection.target_port,
                str(connection.version_mode),
                str(connection.pinned_artifact_id or ""),
            )
            already_present = any(
                (
                    str(item.source_project_id or ""),
                    str(item.source_public_output_id or ""),
                    item.source_instance_id,
                    item.source_port,
                    item.target_instance_id,
                    item.target_port,
                    str(item.version_mode),
                    str(item.pinned_artifact_id or ""),
                )
                == signature
                for item in candidate.connections
            )
            if already_present:
                continue

            target_key = (connection.target_instance_id, connection.target_port)
            if not target_port.multiple:
                if target_key in single_targets:
                    raise ValueError(
                        f"The guided setup selected more than one source for single input "
                        f"'{connection.target_port}'. Choose one source only."
                    )
                single_targets.add(target_key)
                candidate.connections = [
                    item
                    for item in candidate.connections
                    if not (
                        item.target_instance_id == connection.target_instance_id
                        and item.target_port == connection.target_port
                    )
                ]

            issues = self.validator.validate_connection(candidate, connection)
            errors = [issue for issue in issues if issue.severity == "ERROR"]
            if errors:
                raise ValueError(self._connection_error_message(errors))

            candidate.connections.append(connection)
            changed_targets.add(connection.target_instance_id)
            changed = True

        if not changed:
            return project

        for target_instance_id in sorted(changed_targets):
            self._mark_downstream_stale(candidate, target_instance_id, include_self=True)
        return self._save(candidate, expected)

    def disconnect(self, project_id: str, connection_id: str) -> ProjectGraph:
        project = self._require(project_id)
        expected = project.graph_revision
        removed = next((c for c in project.connections if c.connection_id == connection_id), None)
        project.connections = [c for c in project.connections if c.connection_id != connection_id]
        if removed:
            self._mark_downstream_stale(project, removed.target_instance_id, include_self=True)
        return self._save(project, expected)

    def update_instance(
        self,
        project_id: str,
        instance_id: str,
        *,
        name: str | None = None,
        local_overrides: dict[str, Any] | None = None,
        version_mode: VersionMode | None = None,
        definition_version: int | None = None,
        disabled: bool | None = None,
    ) -> ProjectGraph:
        project = self._require(project_id)
        expected = project.graph_revision
        instance = project.instances[instance_id]
        changed_business = False
        if name is not None and name != instance.name:
            instance.name = str(name).strip() or instance.name
        if local_overrides is not None and local_overrides != instance.local_overrides:
            definition = self.validator.resolve_definition(instance)
            if definition is None:
                raise ValueError("The reusable definition cannot be resolved.")
            from .config_contracts import validate_block_config

            validate_block_config(
                definition.implementation,
                _merge_config(definition.default_config, local_overrides),
            )
            instance.local_overrides = deepcopy(local_overrides)
            instance.local_revision += 1
            changed_business = True
        if version_mode is not None and version_mode != instance.version_mode:
            instance.version_mode = version_mode
            changed_business = True
        if instance.version_mode == VersionMode.PINNED:
            selected = definition_version or instance.definition_version or self.library.latest_published_version(instance.definition_id)
            if not selected or self.library.get(instance.definition_id, version=selected) is None:
                raise ValueError("Selected definition version does not exist.")
            if selected != instance.definition_version:
                instance.definition_version = selected
                changed_business = True
            instance.resolved_version = selected
        else:
            latest = self.library.latest_published_version(instance.definition_id)
            if latest is None:
                raise ValueError("LATEST requires a published definition.")
            instance.definition_version = None
            if instance.resolved_version != latest:
                changed_business = True
        if disabled is not None and bool(disabled) != instance.disabled:
            instance.disabled = bool(disabled)
            changed_business = True
        instance.modified_at = utc_now()
        if changed_business:
            self._mark_downstream_stale(project, instance_id, include_self=True)
        return self._save(project, expected)

    def replace_definition(
        self,
        project_id: str,
        instance_id: str,
        *,
        definition_id: str,
        version_mode: VersionMode = VersionMode.PINNED,
        definition_version: int | None = None,
    ) -> ProjectGraph:
        """Replace the reusable definition while preserving the project instance id.

        Existing edges are revalidated against the replacement contract before
        any write, so an incompatible replacement cannot corrupt the graph.
        """

        project = self._require(project_id)
        expected = project.graph_revision
        instance = project.instances[instance_id]
        if version_mode == VersionMode.PINNED:
            selected = definition_version or self.library.latest_published_version(definition_id)
            definition = self.library.get(definition_id, version=selected)
            if definition is None:
                raise ValueError("Replacement definition/version does not exist.")
            instance.definition_version = selected
            instance.resolved_version = selected
        else:
            definition = self.library.get(definition_id)
            if definition is None:
                raise ValueError("Replacement definition has no published version.")
            instance.definition_version = None
            instance.resolved_version = definition.version
        instance.definition_id = definition_id
        instance.version_mode = version_mode
        instance.modified_at = utc_now()
        result = self.validator.validate(project, require_inputs=False)
        connection_errors = [issue for issue in result.errors if issue.connection_id]
        if connection_errors:
            raise ValueError("; ".join(issue.message for issue in connection_errors))
        self._mark_downstream_stale(project, instance_id, include_self=True)
        return self._save(project, expected)

    def archive_instance(self, project_id: str, instance_id: str) -> ProjectGraph:
        project = self._require(project_id)
        expected = project.graph_revision
        instance = project.instances[instance_id]
        instance.disabled = True
        instance.status = RuntimeStatus.ARCHIVED
        instance.modified_at = utc_now()
        self._mark_downstream_stale(project, instance_id, include_self=False)
        return self._save(project, expected)

    def duplicate_instance(self, project_id: str, instance_id: str, *, name: str | None = None) -> ProjectGraph:
        project = self._require(project_id)
        source = project.instances[instance_id]
        expected = project.graph_revision
        duplicate = source.model_copy(deep=True)
        from .models import new_id

        duplicate.instance_id = new_id("instance")
        duplicate.name = name or f"{source.name} — copy"
        duplicate.status = RuntimeStatus.PENDING
        duplicate.created_at = utc_now()
        duplicate.modified_at = duplicate.created_at
        project.instances[duplicate.instance_id] = duplicate
        return self._save(project, expected)

    def publish_output(
        self,
        project_id: str,
        *,
        instance_id: str,
        port: str,
        name: str,
        description: str = "",
        visibility: ArtifactVisibility = ArtifactVisibility.PUBLIC,
        version_mode: VersionMode = VersionMode.LATEST,
        artifact_id: str | None = None,
        artifact_version: int | None = None,
        published_by: str = "",
        release_note: str = "",
        output_id: str | None = None,
    ) -> ProjectGraph:
        project = self._require(project_id)
        expected = project.graph_revision
        instance = project.instances[instance_id]
        definition = self.validator.resolve_definition(instance)
        if definition is None or definition.output_port(port) is None:
            raise ValueError("Output port does not exist.")
        spec = definition.output_port(port)
        existing = project.public_outputs.get(str(output_id or ""))
        if existing is None:
            prior_revisions = [
                item.publication_revision
                for item in project.public_outputs.values()
                if item.instance_id == instance_id and item.port == port
            ]
            publication_revision = max(prior_revisions, default=0) + 1
            output = PublicOutput(
                name=name,
                description=description,
                instance_id=instance_id,
                port=port,
                artifact_type=spec.artifact_type,
                version_mode=version_mode,
                artifact_id=artifact_id,
                artifact_version=artifact_version,
                visibility=visibility,
                publication_revision=publication_revision,
                published_by=str(published_by or "").strip(),
                release_note=str(release_note or "").strip(),
                slug=safe_slug(name, fallback=f"{instance_id}-{port}"),
            )
        else:
            output = existing.model_copy(deep=True)
            output.name = name
            output.description = description
            output.version_mode = version_mode
            output.artifact_id = artifact_id
            output.artifact_version = artifact_version
            output.visibility = visibility
            output.publication_revision = int(output.publication_revision or 0) + 1
            output.published_at = utc_now()
            output.published_by = str(published_by or "").strip()
            output.release_note = str(release_note or "").strip()
            output.slug = safe_slug(name, fallback=f"{instance_id}-{port}")
            output.modified_at = utc_now()
        project.public_outputs[output.output_id] = output
        if port not in instance.public_output_ports:
            instance.public_output_ports.append(port)
        return self._save(project, expected)

    def unpublish_output(self, project_id: str, output_id: str) -> ProjectGraph:
        project = self._require(project_id)
        expected = project.graph_revision
        output = project.public_outputs.pop(output_id, None)
        if output is None:
            raise KeyError(f"Public output not found: {output_id}")
        instance = project.instances.get(output.instance_id)
        if instance is not None and not any(
            item.instance_id == output.instance_id and item.port == output.port
            for item in project.public_outputs.values()
        ):
            instance.public_output_ports = [
                port_name for port_name in instance.public_output_ports if port_name != output.port
            ]
        return self._save(project, expected)

    def mark_latest_definitions_stale(self, definition_id: str) -> list[dict[str, str]]:
        impacted: list[dict[str, str]] = []
        for project in self.projects.list_projects(include_archived=False):
            expected = project.graph_revision
            changed = False
            for instance in project.instances.values():
                if instance.definition_id == definition_id and instance.version_mode == VersionMode.LATEST:
                    self._mark_downstream_stale(project, instance.instance_id, include_self=True)
                    impacted.append(
                        {
                            "project_id": project.project_id,
                            "project_name": project.name,
                            "instance_id": instance.instance_id,
                            "instance_name": instance.name,
                        }
                    )
                    changed = True
            if changed:
                if project.publication_status == DefinitionStatus.PUBLISHED:
                    project.metadata["draft_from_release_revision"] = int(project.release_revision or 0)
                    project.metadata["draft_reason"] = "A LATEST reusable definition published a newer version."
                    project.metadata["draft_started_at"] = utc_now()
                project.publication_status = DefinitionStatus.DRAFT
                self.projects.save(project, expected_revision=expected, increment_revision=True)
        return impacted

    def impact_of_definition(self, definition_id: str) -> list[dict[str, Any]]:
        output: list[dict[str, Any]] = []
        for project in self.projects.list_projects(include_archived=True):
            for instance in project.instances.values():
                if instance.definition_id != definition_id:
                    continue
                downstream = sorted(self.downstream(project, instance.instance_id))
                output.append(
                    {
                        "project_id": project.project_id,
                        "project_name": project.name,
                        "instance_id": instance.instance_id,
                        "instance_name": instance.name,
                        "version_mode": str(instance.version_mode),
                        "will_be_stale": instance.version_mode == VersionMode.LATEST,
                        "downstream_instance_ids": downstream,
                    }
                )
        return output

    @staticmethod
    def downstream(project: ProjectGraph, instance_id: str) -> set[str]:
        adjacency: dict[str, set[str]] = defaultdict(set)
        for connection in project.connections:
            if not connection.source_project_id:
                adjacency[connection.source_instance_id].add(connection.target_instance_id)
        output: set[str] = set()
        queue = deque(adjacency.get(instance_id, set()))
        while queue:
            node = queue.popleft()
            if node in output:
                continue
            output.add(node)
            queue.extend(adjacency.get(node, set()))
        return output

    def _mark_downstream_stale(self, project: ProjectGraph, instance_id: str, *, include_self: bool) -> None:
        targets = self.downstream(project, instance_id)
        if include_self:
            targets.add(instance_id)
        for target in targets:
            if target in project.instances and not project.instances[target].disabled:
                project.instances[target].status = RuntimeStatus.STALE
        project.status = RuntimeStatus.STALE

    @staticmethod
    def _mark_all_stale(project: ProjectGraph) -> None:
        for instance in project.instances.values():
            if not instance.disabled:
                instance.status = RuntimeStatus.STALE
        project.status = RuntimeStatus.STALE

    def _require(self, project_id: str) -> ProjectGraph:
        project = self.projects.get(project_id)
        if project is None:
            raise FileNotFoundError(project_id)
        return project


class SelectionCoordinator:
    """Synchronize tree, graph and inspector without accepting stale callbacks."""

    PROJECT_KEY = "blocks.active_project_id"
    NODE_KEY = "blocks.active_node_id"
    EPOCH_KEY = "blocks.selection_epoch"
    REVISION_KEY = "blocks.selection_graph_revision"
    VIEW_REVISION_KEY = "blocks.selection_view_revision"
    SOURCE_KEY = "blocks.selection_source"
    PROJECT_NODE_KEY_PREFIX = "blocks.active_node_id_by_project::"

    def __init__(self, state: Any) -> None:
        self.state = state

    @classmethod
    def project_node_key(cls, project_id: str) -> str:
        return f"{cls.PROJECT_NODE_KEY_PREFIX}{project_id}"

    def remembered_node(self, project_id: str) -> str | None:
        """Return the last explicit node selection for one project.

        The global selection token can temporarily contain ``node_id=None``
        when the user clicks an edge, pans the canvas or a delayed component
        callback is rejected.  The project editor still needs a stable block
        to edit, so the last explicit node is remembered independently per
        ProjectGraph.  Callers must still verify that the node exists.
        """

        value = self.state.get(self.project_node_key(project_id), None)
        text = str(value or "").strip()
        return text or None

    def forget_node(self, project_id: str, node_id: str | None = None) -> None:
        """Forget a removed or otherwise invalid node selection.

        The remembered per-project selection is intentionally stable across
        harmless canvas events.  A structural deletion is different: retaining
        the deleted id can make a stale widget appear to select another block on
        the following rerun.  This method clears only the requested project/node
        and leaves selections in other projects untouched.
        """

        remembered = self.remembered_node(project_id)
        if node_id is None or remembered == node_id:
            self.state.set(self.project_node_key(project_id), None)
        current = self.token()
        if current and current.project_id == project_id and (node_id is None or current.node_id == node_id):
            self.state.set(self.NODE_KEY, None)

    def select(
        self,
        *,
        project_id: str,
        node_id: str | None,
        graph_revision: int,
        view_revision: int = 0,
        source: str,
    ) -> CallbackToken:
        epoch = int(self.state.get(self.EPOCH_KEY, 0) or 0) + 1
        self.state.set(self.PROJECT_KEY, project_id)
        self.state.set(self.NODE_KEY, node_id)
        self.state.set(self.EPOCH_KEY, epoch)
        self.state.set(self.REVISION_KEY, int(graph_revision))
        self.state.set(self.VIEW_REVISION_KEY, int(view_revision))
        self.state.set(self.SOURCE_KEY, source)
        if node_id:
            self.state.set(self.project_node_key(project_id), str(node_id))
        return CallbackToken(
            project_id=project_id,
            node_id=node_id,
            graph_revision=graph_revision,
            selection_epoch=epoch,
            view_revision=view_revision,
        )

    def token(self) -> CallbackToken | None:
        project_id = self.state.get(self.PROJECT_KEY, None)
        if not project_id:
            return None
        return CallbackToken(
            project_id=str(project_id),
            node_id=self.state.get(self.NODE_KEY, None),
            graph_revision=int(self.state.get(self.REVISION_KEY, 0) or 0),
            selection_epoch=int(self.state.get(self.EPOCH_KEY, 0) or 0),
            view_revision=int(self.state.get(self.VIEW_REVISION_KEY, 0) or 0),
        )

    def accepts(self, callback: CallbackToken | dict[str, Any]) -> bool:
        try:
            token = callback if isinstance(callback, CallbackToken) else CallbackToken.model_validate(callback)
        except Exception:
            return False
        current = self.token()
        return bool(
            current
            and token.project_id == current.project_id
            and token.node_id == current.node_id
            and token.graph_revision == current.graph_revision
            and token.selection_epoch == current.selection_epoch
            and token.view_revision == current.view_revision
        )

    def consume_graph_event(self, event: dict[str, Any]) -> CallbackToken | None:
        """Accept a graph event only when its project/revision token is current."""

        current = self.token()
        if current is None:
            return None
        if str(event.get("project_id") or "") != current.project_id:
            return None
        if int(event.get("graph_revision") or -1) != current.graph_revision:
            return None
        if int(event.get("selection_epoch") or -1) != current.selection_epoch:
            return None
        if int(event.get("view_revision") or 0) != current.view_revision:
            return None
        node_id = event.get("node_id")
        return self.select(
            project_id=current.project_id,
            node_id=str(node_id) if node_id else None,
            graph_revision=current.graph_revision,
            view_revision=current.view_revision,
            source="graph",
        )


class GraphExporter:
    # Layout version 3 adds deterministic insertion-order layout and automatic
    # repair of overlapping node positions.  Older ``view.json`` files remain
    # readable; reconciliation upgrades them without touching ProjectGraph or
    # marking business results STALE.
    LAYOUT_VERSION = 4

    # These dimensions must stay aligned with the controlled SVG component in
    # ``graph_component/frontend/build/index.html`` (W=280, H=144).  Keeping the
    # values here lets the backend detect when two nodes would be rendered on
    # top of one another even if both positions are present in ``view.json``.
    NODE_WIDTH = 280.0
    NODE_HEIGHT = 144.0
    HORIZONTAL_SPACING = 440.0
    VERTICAL_SPACING = 270.0
    ORIGIN_X = 80.0
    ORIGIN_Y = 80.0
    # Only true rectangle intersections are repaired.  A user may deliberately
    # place nodes edge-to-edge; presentation reconciliation must preserve that
    # manual layout instead of silently rearranging it.
    COLLISION_MARGIN_X = 0.0
    COLLISION_MARGIN_Y = 0.0

    def __init__(self, library: LibraryRepository) -> None:
        self.library = library

    @staticmethod
    def _stable_topological_order(project: ProjectGraph) -> list[str]:
        """Return a dependency order stable with respect to insertion order.

        ``GraphValidator.topological_order`` deliberately sorts identifiers for
        execution reproducibility.  Random instance identifiers are a poor
        visual ordering key, however: adding a disconnected node whose id sorts
        before an existing node can make the automatic position of the new node
        equal to the position already saved for the old node.  For presentation
        we therefore use the order in ``project.instances`` as the tie breaker.
        JSON and Pydantic preserve that dictionary order, so a newly added block
        naturally appears after existing siblings while all dependency edges
        are still respected.
        """

        insertion_order = {instance_id: index for index, instance_id in enumerate(project.instances)}
        adjacency: dict[str, set[str]] = {instance_id: set() for instance_id in project.instances}
        indegree: dict[str, int] = {instance_id: 0 for instance_id in project.instances}
        for connection in project.connections:
            if connection.source_project_id:
                continue
            source = connection.source_instance_id
            target = connection.target_instance_id
            if source not in adjacency or target not in adjacency:
                continue
            if target not in adjacency[source]:
                adjacency[source].add(target)
                indegree[target] += 1

        queue = sorted(
            (node for node, degree in indegree.items() if degree == 0),
            key=lambda node: insertion_order[node],
        )
        output: list[str] = []
        while queue:
            node = queue.pop(0)
            output.append(node)
            for target in sorted(adjacency[node], key=lambda item: insertion_order[item]):
                indegree[target] -= 1
                if indegree[target] == 0:
                    queue.append(target)
                    queue.sort(key=lambda item: insertion_order[item])
        return output if len(output) == len(project.instances) else list(project.instances)

    @staticmethod
    def _finite_position(state: NodeViewState | None) -> bool:
        return bool(
            state is not None
            and math.isfinite(float(state.x))
            and math.isfinite(float(state.y))
        )

    @classmethod
    def _positions_overlap(cls, left: NodeViewState, right: NodeViewState) -> bool:
        """Return True when two rendered node rectangles would overlap."""

        return not (
            float(left.x) + cls.NODE_WIDTH + cls.COLLISION_MARGIN_X <= float(right.x)
            or float(right.x) + cls.NODE_WIDTH + cls.COLLISION_MARGIN_X <= float(left.x)
            or float(left.y) + cls.NODE_HEIGHT + cls.COLLISION_MARGIN_Y <= float(right.y)
            or float(right.y) + cls.NODE_HEIGHT + cls.COLLISION_MARGIN_Y <= float(left.y)
        )

    @classmethod
    def _position_is_free(
        cls,
        candidate: NodeViewState,
        occupied: list[NodeViewState],
    ) -> bool:
        return all(not cls._positions_overlap(candidate, item) for item in occupied)

    @classmethod
    def _free_position(
        cls,
        *,
        preferred: NodeViewState,
        automatic: NodeViewState,
        occupied: list[NodeViewState],
        node_count: int,
    ) -> NodeViewState:
        """Find a nearby deterministic free slot without moving other nodes.

        Existing manual positions are preserved whenever they are valid and do
        not collide.  Only a missing/invalid/overlapping node is relocated.  We
        first try its canonical automatic-layout slot and then search a compact
        grid around that rank.  This repairs historical overlapping views and
        also prevents a newly added disconnected block from being hidden under
        the first block on the canvas.
        """

        collapsed = bool(preferred.collapsed)
        candidates: list[NodeViewState] = []

        def add(x: float, y: float) -> None:
            candidate = NodeViewState(
                x=max(0.0, float(x)),
                y=max(0.0, float(y)),
                collapsed=collapsed,
                manual=bool(preferred.manual),
            )
            if not any(
                abs(candidate.x - item.x) < 0.5 and abs(candidate.y - item.y) < 0.5
                for item in candidates
            ):
                candidates.append(candidate)

        add(automatic.x, automatic.y)

        # Search the automatic rank first.  This is the normal path for newly
        # added disconnected siblings and keeps the graph compact and vertical.
        max_columns = max(6, int(node_count) + 4)
        for column in range(max_columns):
            add(cls.ORIGIN_X + column * cls.HORIZONTAL_SPACING, automatic.y)

        # Manual layouts may already occupy the whole automatic row.  Search
        # nearby rows symmetrically, then a few rows below the current graph.
        max_row_offset = max(4, int(node_count) + 2)
        for distance in range(1, max_row_offset + 1):
            for sign in (1, -1):
                y = automatic.y + sign * distance * cls.VERTICAL_SPACING
                if y < 0:
                    continue
                for column in range(max_columns):
                    add(cls.ORIGIN_X + column * cls.HORIZONTAL_SPACING, y)

        free = [item for item in candidates if cls._position_is_free(item, occupied)]
        if free:
            # Select the free candidate nearest the user's previous position;
            # automatic position is the deterministic secondary tie breaker.
            return min(
                free,
                key=lambda item: (
                    (item.x - preferred.x) ** 2 + (item.y - preferred.y) ** 2,
                    (item.x - automatic.x) ** 2 + (item.y - automatic.y) ** 2,
                    item.y,
                    item.x,
                ),
            )

        # The bounded search above is intentionally generous, but provide an
        # unbounded deterministic fallback for unusually large/manual graphs.
        y = max(
            [cls.ORIGIN_Y, automatic.y]
            + [item.y + cls.NODE_HEIGHT + cls.COLLISION_MARGIN_Y for item in occupied]
        )
        for column in range(max_columns * 4):
            candidate = NodeViewState(
                x=cls.ORIGIN_X + column * cls.HORIZONTAL_SPACING,
                y=y,
                collapsed=collapsed,
            )
            if cls._position_is_free(candidate, occupied):
                return candidate
        return NodeViewState(
            x=cls.ORIGIN_X,
            y=y + cls.VERTICAL_SPACING,
            collapsed=collapsed,
            manual=bool(preferred.manual),
        )

    @staticmethod
    def _safe_label(value: Any, limit: int = 80) -> str:
        text = re.sub(r"[\r\n\t]+", " ", str(value or "")).strip()
        text = re.sub(r"\s+", " ", text)
        return text[:limit]

    def _node_label(self, instance: BlockInstance) -> str:
        version = instance.definition_version or instance.resolved_version or "?"
        return f"{self._safe_label(instance.name)}\\n{instance.version_mode} v{version} · {instance.status}"

    def to_json(self, project: ProjectGraph, view: GraphViewState | None = None) -> str:
        payload = {
            "project": project.model_dump(mode="json"),
            "view": view.model_dump(mode="json") if view else None,
            "security": {
                "secrets_exported": False,
                "data_samples_exported": False,
                "note": "Only graph metadata and artifact names are included.",
            },
        }
        # Explicitly remove local configuration values which could contain secrets.
        for instance in payload["project"]["instances"].values():
            instance["local_overrides"] = {"redacted": True} if instance.get("local_overrides") else {}
        return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)

    def to_mermaid(self, project: ProjectGraph) -> str:
        lines = ["flowchart TB"]
        for instance in project.instances.values():
            node_id = self._mermaid_id(instance.instance_id)
            label = self._node_label(instance).replace('"', "'")
            lines.append(f'  {node_id}["{label}"]')
        external: set[str] = set()
        for connection in project.connections:
            if connection.source_project_id:
                ext_id = self._mermaid_id(f"external_{connection.source_project_id}_{connection.source_public_output_id}")
                if ext_id not in external:
                    external.add(ext_id)
                    source_project = self._safe_label(connection.source_project_id)
                    lines.append(f'  {ext_id}["🔗 {source_project}\\npublic output"]')
                source = ext_id
            else:
                source = self._mermaid_id(connection.source_instance_id)
            target = self._mermaid_id(connection.target_instance_id)
            label = self._safe_label(f"{connection.source_port} → {connection.target_port} · {connection.version_mode}")
            lines.append(f'  {source} -->|"{label}"| {target}')
        return "\n".join(lines) + "\n"

    def to_dot(self, project: ProjectGraph) -> str:
        lines = ["digraph Project {", "  rankdir=TB;", "  graph [fontname=Helvetica];", "  node [shape=box, style=rounded, fontname=Helvetica];"]
        for instance in project.instances.values():
            node_id = self._dot_id(instance.instance_id)
            label = self._node_label(instance).replace("\\n", "\\n").replace('"', r'\"')
            lines.append(f'  {node_id} [label="{label}"];')
        for connection in project.connections:
            if connection.source_project_id:
                source_id = self._dot_id(f"external_{connection.source_project_id}_{connection.source_public_output_id}")
                lines.append(f'  {source_id} [shape=component, label="🔗 {self._safe_label(connection.source_project_id)}"];')
            else:
                source_id = self._dot_id(connection.source_instance_id)
            target_id = self._dot_id(connection.target_instance_id)
            edge = self._safe_label(f"{connection.source_port} → {connection.target_port} · {connection.version_mode}")
            lines.append(f'  {source_id} -> {target_id} [label="{edge}"];')
        lines.append("}")
        return "\n".join(lines) + "\n"

    def auto_layout(self, project: ProjectGraph) -> GraphViewState:
        """Create a spacious deterministic layout with fewer edge crossings."""

        order = self._stable_topological_order(project)
        insertion_index = {instance_id: index for index, instance_id in enumerate(order)}
        predecessors: dict[str, set[str]] = defaultdict(set)
        successors: dict[str, set[str]] = defaultdict(set)
        for connection in project.connections:
            if connection.source_project_id:
                continue
            predecessors[connection.target_instance_id].add(connection.source_instance_id)
            successors[connection.source_instance_id].add(connection.target_instance_id)
        ranks: dict[str, int] = {}
        for node in order:
            ranks[node] = max((ranks.get(parent, 0) + 1 for parent in predecessors.get(node, set())), default=0)
        rows: dict[int, list[str]] = defaultdict(list)
        for node in order:
            rows[ranks.get(node, 0)].append(node)

        if rows:
            max_rank = max(rows)

            def centre(indices: list[int], fallback: int) -> float:
                return sum(indices) / len(indices) if indices else float(fallback)

            for _ in range(4):
                for rank in range(1, max_rank + 1):
                    parent_positions = {node: index for index, node in enumerate(rows.get(rank - 1, []))}
                    rows[rank].sort(
                        key=lambda node: (
                            centre(
                                [
                                    parent_positions[parent]
                                    for parent in predecessors.get(node, set())
                                    if parent in parent_positions
                                ],
                                insertion_index.get(node, 0),
                            ),
                            insertion_index.get(node, 0),
                        )
                    )
                for rank in range(max_rank - 1, -1, -1):
                    child_positions = {node: index for index, node in enumerate(rows.get(rank + 1, []))}
                    rows[rank].sort(
                        key=lambda node: (
                            centre(
                                [
                                    child_positions[child]
                                    for child in successors.get(node, set())
                                    if child in child_positions
                                ],
                                insertion_index.get(node, 0),
                            ),
                            insertion_index.get(node, 0),
                        )
                    )

        nodes: dict[str, NodeViewState] = {}
        max_siblings = max((len(instance_ids) for instance_ids in rows.values()), default=1)
        for rank in sorted(rows):
            instance_ids = rows[rank]
            offset = (max_siblings - len(instance_ids)) * self.HORIZONTAL_SPACING / 2
            for index, instance_id in enumerate(instance_ids):
                nodes[instance_id] = NodeViewState(
                    x=self.ORIGIN_X + offset + index * self.HORIZONTAL_SPACING,
                    y=self.ORIGIN_Y + rank * self.VERTICAL_SPACING,
                )
        return GraphViewState(
            project_id=project.project_id,
            graph_revision=project.graph_revision,
            layout_version=self.LAYOUT_VERSION,
            nodes=nodes,
        )

    def reconcile_view(
        self,
        project: ProjectGraph,
        view: GraphViewState | None,
    ) -> tuple[GraphViewState, bool]:
        """Return presentation state containing exactly the project nodes.

        A graph view is disposable presentation data.  Structural mutations may
        leave an obsolete node position behind, or a newly added block may not
        have a saved position yet.  Reconciliation removes orphan positions,
        restores missing positions from the deterministic automatic layout and
        aligns the view with the current graph revision.  It never changes the
        ProjectGraph and therefore never marks business results STALE.
        """

        auto = self.auto_layout(project)
        if view is None or view.project_id != project.project_id:
            return auto, True

        reconciled = view.model_copy(deep=True)
        expected_ids = set(project.instances)
        before_ids = set(reconciled.nodes)
        previous_nodes = dict(reconciled.nodes)
        occupied: list[NodeViewState] = []
        repaired_nodes: dict[str, NodeViewState] = {}
        changed = before_ids != expected_ids

        # Deliberately dragged nodes are presentation decisions made by the
        # user.  Preserve them byte-for-byte before assigning automatic slots
        # to any other nodes.  Even an intentional overlap must not be silently
        # undone after a Streamlit rerun or browser refresh.
        base_order = self._stable_topological_order(project)
        manual_ids = [
            instance_id
            for instance_id in base_order
            if self._finite_position(previous_nodes.get(instance_id))
            and bool(getattr(previous_nodes.get(instance_id), "manual", False))
        ]
        for instance_id in manual_ids:
            saved = previous_nodes[instance_id]
            resolved = NodeViewState(
                x=float(saved.x),
                y=float(saved.y),
                collapsed=bool(saved.collapsed),
                manual=True,
            )
            repaired_nodes[instance_id] = resolved
            occupied.append(resolved)

        # Non-manual historical positions can still be repaired when they
        # overlap, while missing nodes receive deterministic free slots.
        order = [
            instance_id
            for instance_id in base_order
            if instance_id not in manual_ids and self._finite_position(previous_nodes.get(instance_id))
        ] + [
            instance_id
            for instance_id in base_order
            if instance_id not in manual_ids and not self._finite_position(previous_nodes.get(instance_id))
        ]
        for instance_id in order:
            automatic = auto.nodes.get(instance_id, NodeViewState())
            saved = previous_nodes.get(instance_id)
            if self._finite_position(saved):
                preferred = NodeViewState(
                    x=float(saved.x),
                    y=float(saved.y),
                    collapsed=bool(saved.collapsed),
                    manual=bool(getattr(saved, "manual", False)),
                )
            else:
                preferred = NodeViewState(
                    x=float(automatic.x),
                    y=float(automatic.y),
                    collapsed=bool(getattr(saved, "collapsed", False)),
                    manual=False,
                )
                changed = True

            if self._position_is_free(preferred, occupied):
                resolved = preferred
            else:
                resolved = self._free_position(
                    preferred=preferred,
                    automatic=NodeViewState(
                        x=float(automatic.x),
                        y=float(automatic.y),
                        collapsed=preferred.collapsed,
                        manual=False,
                    ),
                    occupied=occupied,
                    node_count=len(project.instances),
                )
                changed = True

            repaired_nodes[instance_id] = resolved
            occupied.append(resolved)
            if (
                saved is None
                or abs(float(saved.x) - resolved.x) >= 0.5
                or abs(float(saved.y) - resolved.y) >= 0.5
                or bool(getattr(saved, "manual", False)) != bool(resolved.manual)
            ):
                changed = True

        reconciled.nodes = repaired_nodes
        if reconciled.graph_revision != project.graph_revision:
            reconciled.graph_revision = project.graph_revision
            changed = True
        if reconciled.layout_version != self.LAYOUT_VERSION:
            reconciled.layout_version = self.LAYOUT_VERSION
            changed = True
        return reconciled, changed

    def to_svg(self, project: ProjectGraph, view: GraphViewState | None = None) -> str:
        layout = view or self.auto_layout(project)
        raw_positions = dict(layout.nodes)
        for instance_id in project.instances:
            raw_positions.setdefault(instance_id, NodeViewState())

        # Preserve the relative arrangement saved by the graphical editor, but
        # translate the complete bounding box into the positive SVG viewport.
        # Users may pan nodes into negative coordinates; without this
        # normalisation the report diagram clipped those nodes and looked
        # different from the project canvas.
        node_w, node_h = 230, 88
        margin_x, margin_y = 44.0, 62.0
        min_x = min((float(state.x) for state in raw_positions.values()), default=0.0)
        min_y = min((float(state.y) for state in raw_positions.values()), default=0.0)
        shift_x = margin_x - min_x
        shift_y = margin_y - min_y
        positions = {
            instance_id: NodeViewState(
                x=float(state.x) + shift_x,
                y=float(state.y) + shift_y,
                collapsed=bool(state.collapsed),
            )
            for instance_id, state in raw_positions.items()
        }
        max_x = max((float(state.x) for state in positions.values()), default=0.0)
        max_y = max((float(state.y) for state in positions.values()), default=0.0)
        width = max(800, int(max_x + node_w + margin_x))
        height = max(360, int(max_y + node_h + margin_y))
        parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="Project graph {html.escape(project.name)}">',
            "<defs><marker id=\"arrow\" viewBox=\"0 0 10 10\" refX=\"9\" refY=\"5\" markerWidth=\"7\" markerHeight=\"7\" orient=\"auto-start-reverse\"><path d=\"M 0 0 L 10 5 L 0 10 z\" fill=\"currentColor\"/></marker></defs>",
            '<rect width="100%" height="100%" fill="white"/>',
            f'<text x="24" y="32" font-family="sans-serif" font-size="20" font-weight="700">{html.escape(project.name)}</text>',
        ]
        local_connections = [item for item in project.connections if not item.source_project_id]
        pair_groups: dict[tuple[str, str], list[Any]] = {}
        for item in local_connections:
            pair_groups.setdefault((item.source_instance_id, item.target_instance_id), []).append(item)

        pair_indexes: dict[str, tuple[int, int]] = {}
        for items in pair_groups.values():
            ordered = sorted(items, key=lambda item: (item.source_port, item.target_port, item.connection_id))
            for index, item in enumerate(ordered):
                pair_indexes[item.connection_id] = (index, len(ordered))

        for connection in local_connections:
            source = positions.get(connection.source_instance_id)
            target = positions.get(connection.target_instance_id)
            if not source or not target:
                continue

            index, count = pair_indexes.get(connection.connection_id, (0, 1))
            lane = (index - (count - 1) / 2.0) * 24.0
            source_center = source.x + node_w / 2
            target_center = target.x + node_w / 2
            delta_x = target_center - source_center
            if delta_x < -80:
                x1 = source.x + node_w * 0.30 + lane
                x2 = target.x + node_w * 0.70 + lane
            elif delta_x > 80:
                x1 = source.x + node_w * 0.70 + lane
                x2 = target.x + node_w * 0.30 + lane
            else:
                x1 = source_center + lane
                x2 = target_center + lane
            y1 = source.y + node_h
            y2 = target.y
            vertical_span = max(40.0, y2 - y1)
            bend = max(26.0, vertical_span * 0.48)
            path = (
                f"M {x1:.1f} {y1:.1f} "
                f"C {x1:.1f} {y1+bend:.1f}, {x2:.1f} {y2-bend:.1f}, {x2:.1f} {y2:.1f}"
            )
            if count > 1:
                fraction = 0.42 + index * (0.28 / max(1, count - 1))
            else:
                fraction = 0.58
            label_x = x1 * (1.0 - fraction) + x2 * fraction
            label_y = y1 * (1.0 - fraction) + y2 * fraction - 7 + lane * 0.35
            edge_label_raw = self._safe_label(
                f"{connection.source_port} -> {connection.target_port} · {connection.version_mode}",
                48,
            )
            edge_label = html.escape(edge_label_raw)
            label_width = max(72.0, len(edge_label_raw) * 5.7 + 14.0)
            parts.append(
                f'<path d="{path}" fill="none" stroke="#475569" stroke-width="1.5" marker-end="url(#arrow)"/>'
            )
            parts.append(
                f'<rect x="{label_x-label_width/2:.1f}" y="{label_y-12:.1f}" width="{label_width:.1f}" height="17" rx="4" fill="white" fill-opacity="0.92"/>'
            )
            parts.append(
                f'<text x="{label_x:.1f}" y="{label_y:.1f}" text-anchor="middle" font-family="sans-serif" font-size="9.5" fill="#334155">{edge_label}</text>'
            )
        for instance_id, instance in project.instances.items():
            state = positions[instance_id]
            x, y = state.x, state.y
            status = html.escape(str(instance.status))
            label = html.escape(self._safe_label(instance.name, 36))
            definition = html.escape(self._safe_label(instance.definition_id, 34))
            version = html.escape(str(instance.definition_version or instance.resolved_version or "?"))
            parts.extend(
                [
                    f'<g id="{html.escape(instance_id)}" role="group" aria-label="{label}, status {status}">',
                    f'<rect x="{x}" y="{y}" width="{node_w}" height="{node_h}" rx="10" fill="#f8fafc" stroke="#334155" stroke-width="1.5"/>',
                    f'<text x="{x+12}" y="{y+24}" font-family="sans-serif" font-size="14" font-weight="700">{label}</text>',
                    f'<text x="{x+12}" y="{y+44}" font-family="sans-serif" font-size="11">{definition}</text>',
                    f'<text x="{x+12}" y="{y+64}" font-family="sans-serif" font-size="11">v{version} · {html.escape(str(instance.version_mode))} · {status}</text>',
                    "</g>",
                ]
            )
        parts.append("</svg>")
        return "\n".join(parts)

    @staticmethod
    def _mermaid_id(value: str) -> str:
        return "n_" + re.sub(r"[^a-zA-Z0-9_]", "_", value)

    @staticmethod
    def _dot_id(value: str) -> str:
        return '"' + str(value).replace('"', r'\"') + '"'


__all__ = [
    "GraphEditorService",
    "GraphExporter",
    "GraphValidator",
    "ResolvedInstance",
    "SelectionCoordinator",
    "artifact_type_compatible",
]
