"""Pure projection from canonical graph/runtime state to graphical UI payloads."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from core.entity_i18n import (
    definition_display_name,
    instance_display_name,
    project_display_name,
)
from core.i18n import _tr

from .ai_assistance import MODE_LABELS, resolved_mode
from .graph import GraphExporter, GraphValidator, artifact_type_compatible
from .models import Artifact, Connection, GraphViewState, ProjectExecution, ProjectGraph, VersionMode
from .storage import ArtifactRepository, LibraryRepository, ProjectRepository


def _deep_merge_config(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    output = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(output.get(key), dict):
            output[key] = _deep_merge_config(dict(output[key]), value)
        else:
            output[key] = value
    return output


class GraphProjectionBuilder:
    def __init__(
        self,
        library: LibraryRepository,
        projects: ProjectRepository,
        artifacts: ArtifactRepository | None = None,
    ) -> None:
        self.library = library
        self.projects = projects
        self.artifacts = artifacts or ArtifactRepository(projects)
        self.validator = GraphValidator(library, projects)
        self.exporter = GraphExporter(library)

    def build(
        self,
        project: ProjectGraph,
        view: GraphViewState | None = None,
        execution: ProjectExecution | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        layout = view or self.exporter.auto_layout(project)
        auto = self.exporter.auto_layout(project)
        all_artifacts = self.artifacts.list(project.project_id)
        by_instance: dict[str, list[Artifact]] = defaultdict(list)
        for artifact in all_artifacts:
            by_instance[artifact.instance_id].append(artifact)
        all_projects = self.projects.list_projects(include_archived=True)
        definition_usage_counts: dict[str, int] = defaultdict(int)
        for stored_project in all_projects:
            for stored_instance in stored_project.instances.values():
                definition_usage_counts[stored_instance.definition_id] += 1
        cross_usage, cross_usage_projects = self._public_usage_summary(
            project.project_id,
            projects=all_projects,
        )
        nodes: list[dict[str, Any]] = []
        for instance_id, instance in project.instances.items():
            definition = self.validator.resolve_definition(instance)
            effective_config = _deep_merge_config(
                dict(definition.default_config or {}) if definition else {},
                dict(instance.local_overrides or {}),
            )
            ai_mode = resolved_mode(
                effective_config,
                dict(project.metadata.get("ai_policy") or {}),
            )
            ai_mode_label = _tr(MODE_LABELS.get(ai_mode, ai_mode))
            position = layout.nodes.get(instance_id) or auto.nodes.get(instance_id)
            step = execution.steps.get(instance_id) if execution and instance_id in execution.steps else None
            latest_ports: dict[str, Artifact] = {}
            for artifact in by_instance.get(instance_id, []):
                current = latest_ports.get(artifact.output_port)
                if current is None or (artifact.artifact_version, artifact.created_at) > (
                    current.artifact_version,
                    current.created_at,
                ):
                    latest_ports[artifact.output_port] = artifact
            inputs = []
            outputs = []
            if definition:
                for port in definition.input_ports:
                    current_bindings = [
                        item
                        for item in project.connections
                        if item.target_instance_id == instance_id and item.target_port == port.name
                    ]
                    compatible_sources: list[str] = []
                    if port.multiple or not current_bindings:
                        for source_id, source_instance in project.instances.items():
                            if source_id == instance_id or source_instance.disabled:
                                continue
                            source_definition = self.validator.resolve_definition(source_instance)
                            if source_definition is None:
                                continue
                            for source_port in source_definition.output_ports:
                                if not artifact_type_compatible(source_port.artifact_type, port.accepted_types()):
                                    continue
                                probe = Connection(
                                    source_instance_id=source_id,
                                    source_port=source_port.name,
                                    target_instance_id=instance_id,
                                    target_port=port.name,
                                    version_mode=VersionMode.LATEST,
                                )
                                issues = self.validator.validate_connection(project, probe)
                                if any(issue.severity == "ERROR" for issue in issues):
                                    continue
                                compatible_sources.append(f"{source_id}:{source_port.name}")
                    reason = (
                        _tr(
                            "This input already has one connection. Select the block and replace the input in the typed connection editor."
                        )
                        if current_bindings and not port.multiple
                        else _tr(
                            "The port type is incompatible, the input is occupied, or the connection would create a cycle."
                        )
                    )
                    inputs.append(
                        {
                            "name": port.name,
                            "type": port.artifact_type,
                            "required": port.required,
                            "multiple": port.multiple,
                            "connected": bool(current_bindings),
                            "connection_count": len(current_bindings),
                            "compatible_sources": compatible_sources,
                            "incompatibility_reason": reason,
                        }
                    )
                outputs = [
                    {
                        "name": port.name,
                        "type": port.artifact_type,
                        "required": port.required,
                        "multiple": port.multiple,
                    }
                    for port in definition.output_ports
                ]
            incoming_connections = [
                connection
                for connection in project.connections
                if connection.target_instance_id == instance_id
            ]
            outgoing_connections = [
                connection
                for connection in project.connections
                if not connection.source_project_id and connection.source_instance_id == instance_id
            ]
            connected_input_ports = {connection.target_port for connection in incoming_connections}
            connected_output_ports = {connection.source_port for connection in outgoing_connections}
            instance_public_outputs = [
                output for output in project.public_outputs.values() if output.instance_id == instance_id
            ]
            cross_project_usage_count = sum(
                cross_usage.get(output.output_id, 0) for output in instance_public_outputs
            )
            cross_project_ids: set[str] = set()
            for output in instance_public_outputs:
                cross_project_ids.update(cross_usage_projects.get(output.output_id, set()))
            declared_output_names = {port.name for port in definition.output_ports} if definition else set()
            materialized_output_count = len(
                [name for name in latest_ports if not declared_output_names or name in declared_output_names]
            )
            input_port_count = len(definition.input_ports) if definition else 0
            output_port_count = len(definition.output_ports) if definition else 0
            definition_usage_count = definition_usage_counts.get(instance.definition_id, 0)
            consumer_count = len(outgoing_connections) + cross_project_usage_count
            message = ""
            if step:
                message = step.error or step.message
            nodes.append(
                {
                    "id": instance_id,
                    "kind": "instance",
                    "x": float(position.x if position else 0.0),
                    "y": float(position.y if position else 0.0),
                    "name": instance_display_name(project, instance),
                    "definition_id": instance.definition_id,
                    "definition_name": definition_display_name(definition) if definition else _tr("Missing definition"),
                    "type": definition.block_type if definition else "missing",
                    "category": definition.category if definition else "missing",
                    "version": instance.definition_version or instance.resolved_version,
                    "version_mode": str(instance.version_mode),
                    "status": str(step.status if step else instance.status),
                    # Backward-compatible aliases remain available, but the graphical
                    # card now uses the explicit counters below.  ``output_count``
                    # means declared output ports, not materialized artifacts.
                    "input_count": len(incoming_connections),
                    "output_count": output_port_count,
                    "input_port_count": input_port_count,
                    "connected_input_port_count": len(connected_input_ports),
                    "input_connection_count": len(incoming_connections),
                    "output_port_count": output_port_count,
                    "connected_output_port_count": len(connected_output_ports),
                    "materialized_output_count": materialized_output_count,
                    "outgoing_connection_count": len(outgoing_connections),
                    "consumer_count": consumer_count,
                    "definition_usage_count": definition_usage_count,
                    "cross_project_usage_count": cross_project_usage_count,
                    "cross_project_consumer_project_count": len(cross_project_ids),
                    "local_override": bool(instance.local_overrides),
                    "public_output": bool(instance.public_output_ports),
                    "ai_mode": ai_mode,
                    "ai_mode_label": ai_mode_label,
                    "used_by_count": definition_usage_count,
                    "disabled": instance.disabled,
                    "message": str(message or "")[:180],
                    "progress": step.progress if step else (1.0 if str(instance.status) == "READY" else None),
                    "inputs": inputs,
                    "outputs": outputs,
                }
            )

        external_positions: dict[str, tuple[float, float]] = {}
        external_seen: set[str] = set()
        external_index: dict[str, int] = defaultdict(int)
        edges: list[dict[str, Any]] = []
        positions = {node["id"]: node for node in nodes}
        for connection in project.connections:
            artifact = self._connection_artifact(project, connection)
            source_type = artifact.artifact_type if artifact else ""
            if connection.source_project_id:
                external_id = self.external_node_id(connection.source_project_id, connection.source_public_output_id)
                target_pos = positions.get(connection.target_instance_id, {"x": 400, "y": 100})
                if external_id not in external_positions:
                    offset = external_index[connection.target_instance_id]
                    external_positions[external_id] = (
                        float(target_pos["x"]) - 330.0,
                        float(target_pos["y"]) + offset * 145.0,
                    )
                    external_index[connection.target_instance_id] += 1
                source_id = external_id
                if external_id not in external_seen:
                    external_seen.add(external_id)
                    source_project = self.projects.get(connection.source_project_id)
                    public = (
                        source_project.public_outputs.get(str(connection.source_public_output_id))
                        if source_project
                        else None
                    )
                    x, y = external_positions[external_id]
                    nodes.append(
                        {
                            "id": external_id,
                            "kind": "external",
                            "x": x,
                            "y": y,
                            "name": f"🔗 {project_display_name(source_project) if source_project else connection.source_project_id}",
                            "definition_id": connection.source_public_output_id or "",
                            "definition_name": f"{_tr('Public output')}: {public.name if public else connection.source_public_output_id}",
                            "type": "project_reference",
                            "category": "external_project",
                            "version": public.artifact_version if public else None,
                            "version_mode": str(connection.version_mode),
                            "status": str(connection.status),
                            "input_count": 0,
                            "output_count": 1,
                            "input_port_count": 0,
                            "connected_input_port_count": 0,
                            "input_connection_count": 0,
                            "output_port_count": 1,
                            "connected_output_port_count": 1,
                            "materialized_output_count": 1 if artifact else 0,
                            "outgoing_connection_count": 1,
                            "consumer_count": 1,
                            "definition_usage_count": 1,
                            "cross_project_usage_count": 1,
                            "cross_project_consumer_project_count": 1,
                            "local_override": False,
                            "public_output": True,
                            "used_by_count": 1,
                            "disabled": False,
                            "message": _tr("Public artifact from another project"),
                            "progress": 1.0 if artifact else None,
                            "inputs": [],
                            "outputs": [
                                {
                                    "name": connection.source_port,
                                    "type": public.artifact_type if public else source_type or "dataset",
                                    "required": True,
                                    "multiple": True,
                                }
                            ],
                            "source_project_id": connection.source_project_id,
                            "source_public_output_id": connection.source_public_output_id,
                        }
                    )
            else:
                source_id = connection.source_instance_id
                source_instance = project.instances.get(connection.source_instance_id)
                source_definition = self.validator.resolve_definition(source_instance) if source_instance else None
                source_port = source_definition.output_port(connection.source_port) if source_definition else None
                source_type = source_type or (source_port.artifact_type if source_port else "unknown")
            version_text = f"v{artifact.artifact_version}" if artifact else _tr("no artifact")
            records = _tr(" · {count:,} records", count=artifact.record_count) if artifact and artifact.record_count is not None else ""
            label = f"{source_type or _tr('artifact')} · {version_text}{records} · {connection.version_mode}"
            edges.append(
                {
                    "id": connection.connection_id,
                    "source": source_id,
                    "target": connection.target_instance_id,
                    "source_port": connection.source_port,
                    "target_port": connection.target_port,
                    "type": source_type or "unknown",
                    "label": label,
                    "version_mode": str(connection.version_mode),
                    "status": str(connection.status),
                    "stale": str(connection.status) == "STALE" or (artifact is None),
                    "external": bool(connection.source_project_id),
                    "artifact_id": artifact.artifact_id if artifact else None,
                    "artifact_version": artifact.artifact_version if artifact else None,
                    "record_count": artifact.record_count if artifact else None,
                }
            )
        return nodes, edges

    @staticmethod
    def external_node_id(project_id: str, output_id: str | None) -> str:
        return f"external::{project_id}::{output_id or ''}"

    def _connection_artifact(self, project: ProjectGraph, connection: Any) -> Artifact | None:
        if connection.source_project_id:
            if connection.version_mode == VersionMode.PINNED and connection.pinned_artifact_id:
                return self.artifacts.get(connection.source_project_id, connection.pinned_artifact_id)
            source = self.projects.get(connection.source_project_id)
            public = source.public_outputs.get(str(connection.source_public_output_id)) if source else None
            return self.artifacts.get(connection.source_project_id, public.artifact_id) if public and public.artifact_id else None
        if connection.version_mode == VersionMode.PINNED and connection.pinned_artifact_id:
            return self.artifacts.get(project.project_id, connection.pinned_artifact_id)
        return self.artifacts.latest_for_port(project.project_id, connection.source_instance_id, connection.source_port)

    def _public_usage_summary(
        self,
        source_project_id: str,
        *,
        projects: list[ProjectGraph] | None = None,
    ) -> tuple[dict[str, int], dict[str, set[str]]]:
        counts: dict[str, int] = defaultdict(int)
        consumer_projects: dict[str, set[str]] = defaultdict(set)
        for project in projects or self.projects.list_projects(include_archived=True):
            for connection in project.connections:
                if connection.source_project_id == source_project_id and connection.source_public_output_id:
                    output_id = str(connection.source_public_output_id)
                    counts[output_id] += 1
                    consumer_projects[output_id].add(project.project_id)
        return counts, consumer_projects

    def _public_usage_counts(self, source_project_id: str) -> dict[str, int]:
        """Compatibility helper retained for callers that only need counts."""

        counts, _projects = self._public_usage_summary(source_project_id)
        return counts


__all__ = ["GraphProjectionBuilder"]
