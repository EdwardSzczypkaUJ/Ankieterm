"""Shared dataset context and deterministic primary-input selection.

The project graph and persisted artifacts remain the source of truth for
execution.  ``SharedVar`` is used as the UI coordination layer so the tree,
graph, dedicated editors and report/chart assistants agree which connected
artifact is the active dataset without copying raw data into a second store.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pandas as pd

from core.shared_var import SharedVar

DATASET_ARTIFACT_TYPES = {
    "dataset",
    "grouped_dataset",
    "grouping_result",
    "matching_result",
    "responses",
}


def shared_input_context_key(project_id: str, instance_id: str) -> str:
    return f"projects.graph.{project_id}.instance.{instance_id}.input_context"


def shared_primary_dataset_key(project_id: str, instance_id: str) -> str:
    return f"projects.graph.{project_id}.instance.{instance_id}.primary_dataset_ref"


def _text(value: Any) -> str:
    return str(value or "").strip()


def canonical_dataset_ref(*, source_id: Any = "", source_port: Any = "", fallback: Any = "") -> str:
    source = _text(source_id)
    port = _text(source_port)
    if source and port:
        return f"{source}::{port}"
    return source or port or _text(fallback)


def frame_descriptor(label: str, frame: pd.DataFrame) -> dict[str, Any]:
    attrs = dict(getattr(frame, "attrs", {}) or {})
    source_id = _text(attrs.get("ankieterm_source_id"))
    source_port = _text(
        attrs.get("ankieterm_source_port")
        or attrs.get("ankieterm_output_port")
        or attrs.get("connection_source_port")
    )
    reference = canonical_dataset_ref(
        source_id=source_id,
        source_port=source_port,
        fallback=attrs.get("ankieterm_source_reference") or label,
    )
    artifact_type = _text(attrs.get("ankieterm_artifact_type") or attrs.get("artifact_type") or "dataset")
    group_column = detect_group_column(frame, attrs=attrs)
    return {
        "ref": reference,
        "label": _text(attrs.get("ankieterm_source_label") or label),
        "source_id": source_id,
        "source_port": source_port,
        "artifact_id": _text(attrs.get("ankieterm_artifact_id")),
        "artifact_type": artifact_type,
        "input_port": _text(attrs.get("ankieterm_input_port")),
        "origin": _text(attrs.get("ankieterm_source_kind") or "dataset"),
        "rows": int(len(frame)),
        "columns": [str(column) for column in frame.columns],
        "group_column": group_column,
    }


def publish_shared_input_context(
    project_id: str,
    instance_id: str,
    frames: Mapping[str, pd.DataFrame],
) -> list[dict[str, Any]]:
    """Publish only safe descriptors through SharedVar, never raw frames.

    Raw tabular data remains in the artifact repository or bounded editor
    preview.  The shared value synchronises identity, schema and selection
    between panels in the same application state.
    """

    descriptors = [
        frame_descriptor(str(label), frame)
        for label, frame in frames.items()
        if isinstance(frame, pd.DataFrame)
    ]
    SharedVar(shared_input_context_key(project_id, instance_id), default=[]).set(descriptors)
    return descriptors


def shared_primary_dataset_ref(project_id: str, instance_id: str, default: str = "") -> str:
    return _text(SharedVar(shared_primary_dataset_key(project_id, instance_id), default=default).get(default))


def set_shared_primary_dataset_ref(project_id: str, instance_id: str, reference: str) -> str:
    value = _text(reference)
    SharedVar(shared_primary_dataset_key(project_id, instance_id), default=value).set(value)
    return value


def detect_group_column(
    frame: pd.DataFrame | None,
    *,
    config: Mapping[str, Any] | None = None,
    attrs: Mapping[str, Any] | None = None,
) -> str:
    if not isinstance(frame, pd.DataFrame):
        return ""
    attrs = dict(attrs or getattr(frame, "attrs", {}) or {})
    config = dict(config or {})
    candidates = [
        config.get("group_column"),
        attrs.get("ankieterm_group_column"),
        attrs.get("group_column"),
        "_group_id",
        "cluster_id",
        "segment_id",
        "group_id",
    ]
    columns = {str(column): str(column) for column in frame.columns}
    folded = {name.casefold(): name for name in columns}
    for candidate in candidates:
        name = _text(candidate)
        if name in columns:
            return name
        if name.casefold() in folded:
            return folded[name.casefold()]
    for column in columns:
        folded_name = column.casefold()
        if folded_name.endswith("_group_id") or folded_name.endswith("_cluster_id"):
            return column
    return ""


def _frame_score(
    descriptor: Mapping[str, Any],
    frame: pd.DataFrame,
    *,
    report_type: str,
    explicit_ref: str,
    group_column: str,
    position: int,
) -> tuple[int, int]:
    reference = _text(descriptor.get("ref"))
    artifact_type = _text(descriptor.get("artifact_type")).casefold()
    source_port = _text(descriptor.get("source_port")).casefold()
    input_port = _text(descriptor.get("input_port")).casefold()
    detected_group = detect_group_column(frame, config={"group_column": group_column}, attrs=frame.attrs)
    score = 0
    if explicit_ref and reference == explicit_ref:
        score += 100_000
    if input_port == "datasets":
        score += 500
    if len(frame):
        score += 20
    if report_type == "clustering":
        if detected_group:
            score += 20_000
        if artifact_type in {"grouped_dataset", "grouping_result"}:
            score += 10_000
        if source_port in {"grouped_dataset", "grouping_result"}:
            score += 8_000
        if artifact_type == "matching_result":
            score -= 2_000
    elif report_type == "matching":
        if artifact_type == "matching_result" or source_port == "matching":
            score += 20_000
        elif artifact_type in {"grouped_dataset", "grouping_result"}:
            score += 5_000
    elif report_type == "survey":
        if artifact_type == "dataset":
            score += 8_000
        if artifact_type == "responses":
            score += 6_000
    elif report_type == "data_quality":
        if artifact_type in {"dataset", "grouped_dataset", "grouping_result"}:
            score += 8_000
    else:
        if artifact_type in {"grouped_dataset", "grouping_result"}:
            score += 7_000
        elif artifact_type == "dataset":
            score += 6_000
        elif artifact_type == "matching_result":
            score += 4_000
    # Stable tie-breaker: preserve graph/input order.
    return score, -position


def select_primary_frame(
    frames: Mapping[str, pd.DataFrame],
    config: Mapping[str, Any] | None = None,
    *,
    shared_ref: str = "",
) -> tuple[str, pd.DataFrame | None, list[dict[str, Any]]]:
    config = dict(config or {})
    report_type = _text(config.get("report_type") or "general").casefold()
    explicit_ref = _text(config.get("primary_dataset_ref") or shared_ref)
    group_column = _text(config.get("group_column") or "_group_id")
    candidates: list[tuple[tuple[int, int], str, pd.DataFrame, dict[str, Any]]] = []
    for position, (label, frame) in enumerate(frames.items()):
        if not isinstance(frame, pd.DataFrame):
            continue
        descriptor = frame_descriptor(str(label), frame)
        candidates.append(
            (
                _frame_score(
                    descriptor,
                    frame,
                    report_type=report_type,
                    explicit_ref=explicit_ref,
                    group_column=group_column,
                    position=position,
                ),
                descriptor["ref"],
                frame,
                descriptor,
            )
        )
    descriptors = [item[3] for item in candidates]
    if not candidates:
        return "", None, descriptors
    candidates.sort(key=lambda item: item[0], reverse=True)
    _, reference, frame, _descriptor = candidates[0]
    return reference, frame, descriptors


def artifact_value_descriptor(value: Any, *, fallback_index: int = 0) -> dict[str, Any]:
    metadata = dict(getattr(value, "metadata", {}) or {})
    source_id = _text(metadata.get("connection_source_id") or metadata.get("connection_source_instance_id"))
    source_port = _text(metadata.get("connection_source_port"))
    reference = canonical_dataset_ref(source_id=source_id, source_port=source_port, fallback=f"input-{fallback_index}")
    columns = [str(column) for column in getattr(value, "columns", [])]
    data = getattr(value, "data", None)
    frame = data if isinstance(data, pd.DataFrame) else None
    group_column = detect_group_column(frame, attrs=metadata)
    return {
        "ref": reference,
        "artifact_type": _text(getattr(value, "artifact_type", "dataset")),
        "source_id": source_id,
        "source_port": source_port,
        "columns": columns,
        "group_column": group_column,
    }


def select_primary_artifact_value(
    inputs: Mapping[str, list[Any]],
    config: Mapping[str, Any] | None = None,
) -> tuple[Any | None, dict[str, Any]]:
    config = dict(config or {})
    report_type = _text(config.get("report_type") or "general").casefold()
    explicit_ref = _text(config.get("primary_dataset_ref"))
    group_column = _text(config.get("group_column") or "_group_id")
    candidates: list[tuple[tuple[int, int], Any, dict[str, Any]]] = []
    position = 0
    for target_port, values in inputs.items():
        for value in values:
            artifact_type = _text(getattr(value, "artifact_type", "")).casefold()
            if artifact_type not in DATASET_ARTIFACT_TYPES:
                continue
            descriptor = artifact_value_descriptor(value, fallback_index=position)
            descriptor["input_port"] = str(target_port)
            data = getattr(value, "data", None)
            try:
                if isinstance(data, pd.DataFrame):
                    frame = data
                elif isinstance(data, list):
                    frame = pd.DataFrame(data)
                elif isinstance(data, Mapping):
                    frame = pd.DataFrame(data)
                else:
                    frame = pd.DataFrame()
            except Exception:
                frame = pd.DataFrame()
            candidates.append(
                (
                    _frame_score(
                        descriptor,
                        frame,
                        report_type=report_type,
                        explicit_ref=explicit_ref,
                        group_column=group_column,
                        position=position,
                    ),
                    value,
                    descriptor,
                )
            )
            position += 1
    if not candidates:
        return None, {}
    candidates.sort(key=lambda item: item[0], reverse=True)
    _score, value, descriptor = candidates[0]
    return value, descriptor


__all__ = [
    "DATASET_ARTIFACT_TYPES",
    "artifact_value_descriptor",
    "canonical_dataset_ref",
    "detect_group_column",
    "frame_descriptor",
    "publish_shared_input_context",
    "select_primary_artifact_value",
    "select_primary_frame",
    "set_shared_primary_dataset_ref",
    "shared_input_context_key",
    "shared_primary_dataset_key",
    "shared_primary_dataset_ref",
]
