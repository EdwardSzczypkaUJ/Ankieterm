"""Guided connection planning for native Report blocks.

The report editor is intentionally built on normal typed ``ProjectGraph``
connections.  This module adds a deterministic, testable planner used by the
friendly UI to explain what is missing and to propose safe upstream outputs.
It never stores dataset paths or chart identifiers inside ``ReportConfig``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .graph import GraphValidator, artifact_type_compatible
from .models import Connection, ProjectGraph, VersionMode

_REPORT_PORT_ORDER = ("datasets", "charts", "models", "forms", "texts")


@dataclass(frozen=True)
class ReportPortStatus:
    port_name: str
    required: bool
    multiple: bool
    connected_count: int
    recommended: bool = False
    explanation: str = ""

    @property
    def ready(self) -> bool:
        return self.connected_count > 0 or not self.required


@dataclass(frozen=True)
class ReportConnectionSuggestion:
    port_name: str
    connection: Connection
    source_label: str
    score: int
    reason: str


@dataclass(frozen=True)
class ReportSetupPlan:
    report_instance_id: str
    report_type: str
    statuses: tuple[ReportPortStatus, ...]
    suggestions: tuple[ReportConnectionSuggestion, ...] = field(default_factory=tuple)

    @property
    def missing_required_ports(self) -> tuple[str, ...]:
        return tuple(item.port_name for item in self.statuses if item.required and not item.ready)

    @property
    def ready_to_run(self) -> bool:
        return not self.missing_required_ports


_TYPE_RECOMMENDED_PORTS: dict[str, set[str]] = {
    "general": {"datasets", "charts"},
    "clustering": {"datasets", "charts", "models"},
    "matching": {"datasets", "charts", "models"},
    "survey": {"datasets", "charts", "forms"},
    "data_quality": {"datasets", "charts", "texts"},
    "operational": {"datasets", "charts", "texts"},
    "custom": {"datasets"},
}


_PORT_PREFERENCES: dict[str, dict[str, tuple[str, ...]]] = {
    "general": {
        "datasets": ("dataset", "grouped_dataset", "matching", "responses_dataset"),
        "charts": ("chart",),
        "models": ("model",),
        "forms": ("form_publication",),
        "texts": ("text",),
    },
    "clustering": {
        "datasets": ("grouped_dataset", "grouping_result", "matching", "dataset"),
        "charts": ("chart",),
        "models": ("model",),
        "forms": ("form_publication",),
        "texts": ("text",),
    },
    "matching": {
        "datasets": ("matching", "matching_result", "grouped_dataset", "dataset"),
        "charts": ("chart",),
        "models": ("model",),
        "forms": ("form_publication",),
        "texts": ("text",),
    },
    "survey": {
        "datasets": ("responses_dataset", "dataset", "grouped_dataset"),
        "charts": ("chart",),
        "models": ("model",),
        "forms": ("form_publication",),
        "texts": ("text",),
    },
    "data_quality": {
        "datasets": ("dataset", "grouped_dataset", "responses_dataset"),
        "charts": ("chart",),
        "models": ("model",),
        "forms": ("form_publication",),
        "texts": ("text",),
    },
    "operational": {
        "datasets": ("dataset", "grouped_dataset", "matching"),
        "charts": ("chart",),
        "models": ("model",),
        "forms": ("form_publication",),
        "texts": ("text",),
    },
    "custom": {
        "datasets": ("dataset", "grouped_dataset", "matching", "responses_dataset"),
        "charts": ("chart",),
        "models": ("model",),
        "forms": ("form_publication",),
        "texts": ("text",),
    },
}


def _normalized_report_type(value: str) -> str:
    key = str(value or "general").strip().casefold()
    return key if key in _PORT_PREFERENCES else "general"


def _output_preference_score(report_type: str, target_port: str, source_port: str, artifact_type: str) -> int:
    preferences = _PORT_PREFERENCES[_normalized_report_type(report_type)].get(target_port, ())
    values = [str(source_port or ""), str(artifact_type or "")]
    best = 0
    for value in values:
        try:
            index = preferences.index(value)
        except ValueError:
            continue
        best = max(best, 80 - index * 10)
    return best


def _implementation_bonus(report_type: str, target_port: str, implementation: str) -> int:
    implementation = str(implementation or "").strip().casefold()
    report_type = _normalized_report_type(report_type)
    if target_port == "charts" and implementation == "chart":
        return 40
    if target_port == "models" and implementation in {"grouping", "matching"}:
        return 35
    if target_port == "forms" and implementation == "form_publisher":
        return 35
    if target_port == "texts":
        return 10
    if target_port != "datasets":
        return 0
    preferred: dict[str, set[str]] = {
        "clustering": {"grouping", "matching"},
        "matching": {"matching", "grouping"},
        "survey": {"response_adapter", "collector"},
        "data_quality": {"transform", "data_model", "aggregation"},
        "operational": {"aggregation", "transform", "filter"},
        "general": {"transform", "filter", "aggregation", "grouping"},
        "custom": set(),
    }
    return 30 if implementation in preferred.get(report_type, set()) else 0


def _status_explanation(port_name: str, report_type: str) -> str:
    report_type = _normalized_report_type(report_type)
    catalog: dict[str, str] = {
        "datasets": "The report needs at least one real dataset output from an upstream block.",
        "charts": "Connect a Chart artifact to embed the prepared dashboard in the report.",
        "models": "For clustering or matching, connect the model artifact to document the method and parameters.",
        "forms": "For form/survey reports, connect the published form when it should be documented.",
        "texts": "Optional prepared text or evidence can be included as a typed text artifact.",
    }
    if report_type == "clustering" and port_name == "datasets":
        return "Prefer Grouping.grouped_dataset; an additional Matching result may also be connected."
    if report_type == "matching" and port_name == "datasets":
        return "Prefer Matching.matching or another ranking/result dataset."
    if report_type == "survey" and port_name == "datasets":
        return "Prefer the response dataset produced by the response adapter."
    return catalog.get(port_name, "Connect a compatible upstream artifact.")


def build_report_setup_plan(
    project: ProjectGraph,
    report_instance_id: str,
    validator: GraphValidator,
    *,
    report_type: str = "general",
    max_dataset_suggestions: int = 2,
) -> ReportSetupPlan:
    """Return connection status and deterministic safe suggestions.

    The planner considers only normal typed outputs in the current project.
    Cross-project outputs remain available in the full connection editor, where
    their visibility and version mode can be reviewed explicitly.
    """

    report_instance = project.instances.get(report_instance_id)
    definition = validator.resolve_definition(report_instance) if report_instance else None
    if definition is None or definition.implementation != "report":
        raise ValueError("The selected instance is not a Report block.")

    report_type = _normalized_report_type(report_type)
    recommended_ports = _TYPE_RECOMMENDED_PORTS.get(report_type, {"datasets"})
    existing = [item for item in project.connections if item.target_instance_id == report_instance_id]
    existing_signatures = {
        (item.source_instance_id, item.source_port, item.target_port, item.source_project_id)
        for item in existing
    }
    count_by_port = {
        port.name: sum(1 for item in existing if item.target_port == port.name)
        for port in definition.input_ports
    }
    statuses = tuple(
        ReportPortStatus(
            port_name=port.name,
            required=bool(port.required),
            multiple=bool(port.multiple),
            connected_count=int(count_by_port.get(port.name, 0)),
            recommended=port.name in recommended_ports,
            explanation=_status_explanation(port.name, report_type),
        )
        for port in definition.input_ports
        if port.name in _REPORT_PORT_ORDER
    )

    order = validator.topological_order(project)
    order_index = {instance_id: index for index, instance_id in enumerate(order)}
    report_index = order_index.get(report_instance_id, len(order))
    suggestions: list[ReportConnectionSuggestion] = []

    for target_port in definition.input_ports:
        if target_port.name not in _REPORT_PORT_ORDER:
            continue
        connected_count = int(count_by_port.get(target_port.name, 0))
        if connected_count and not target_port.multiple:
            continue
        if target_port.name != "datasets" and connected_count:
            continue

        candidates: list[ReportConnectionSuggestion] = []
        for source_instance_id, source_instance in project.instances.items():
            if source_instance_id == report_instance_id or source_instance.disabled:
                continue
            source_definition = validator.resolve_definition(source_instance)
            if source_definition is None:
                continue
            for output_port in source_definition.output_ports:
                if not artifact_type_compatible(output_port.artifact_type, target_port.accepted_types()):
                    continue
                signature = (source_instance_id, output_port.name, target_port.name, None)
                if signature in existing_signatures:
                    continue
                connection = Connection(
                    source_instance_id=source_instance_id,
                    source_port=output_port.name,
                    target_instance_id=report_instance_id,
                    target_port=target_port.name,
                    version_mode=VersionMode.LATEST,
                    metadata={"suggested_by": "guided_report_setup"},
                )
                errors = [
                    issue
                    for issue in validator.validate_connection(project, connection)
                    if issue.severity == "ERROR"
                ]
                if errors:
                    continue
                source_index = order_index.get(source_instance_id, -1)
                upstream_bonus = 25 if source_index < report_index else 0
                closeness_bonus = max(0, 15 - max(0, report_index - source_index - 1))
                preference = _output_preference_score(
                    report_type,
                    target_port.name,
                    output_port.name,
                    output_port.artifact_type,
                )
                implementation_bonus = _implementation_bonus(
                    report_type,
                    target_port.name,
                    source_definition.implementation,
                )
                score = 100 + upstream_bonus + closeness_bonus + preference + implementation_bonus
                label = f"{source_instance.name}.{output_port.name}"
                reason = (
                    f"Compatible {output_port.artifact_type} output from {source_definition.implementation}; "
                    f"recommended for report port {target_port.name}."
                )
                candidates.append(
                    ReportConnectionSuggestion(
                        port_name=target_port.name,
                        connection=connection,
                        source_label=label,
                        score=score,
                        reason=reason,
                    )
                )

        candidates.sort(key=lambda item: (-item.score, item.source_label.casefold()))
        if target_port.name == "datasets":
            remaining = max(0, int(max_dataset_suggestions) - connected_count)
            suggestions.extend(candidates[:remaining])
        elif candidates:
            suggestions.append(candidates[0])

    suggestions.sort(
        key=lambda item: (
            _REPORT_PORT_ORDER.index(item.port_name) if item.port_name in _REPORT_PORT_ORDER else 99,
            -item.score,
            item.source_label.casefold(),
        )
    )
    return ReportSetupPlan(
        report_instance_id=report_instance_id,
        report_type=report_type,
        statuses=statuses,
        suggestions=tuple(suggestions),
    )


__all__ = [
    "ReportConnectionSuggestion",
    "ReportPortStatus",
    "ReportSetupPlan",
    "build_report_setup_plan",
]
