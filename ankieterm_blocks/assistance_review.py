"""Semantic, user-friendly review helpers for AI/local configuration proposals.

The AI provider speaks in strict JSON-Pointer changes because that format is
portable and easy to validate.  Ordinary users must not be forced to review
those changes as raw JSON, though.  This module converts proposal changes into
business-oriented rows and can rebuild validated ``StructuredConfigChange``
objects from edited tables.

The module intentionally contains no Streamlit code.  It is shared by the UI,
unit tests and future non-graphical clients.
"""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from survey_studio.ai import StructuredConfigChange

from .ai_assistance import current_value


@dataclass(slots=True, frozen=True)
class DecodedProposalChange:
    """One decoded provider/local-assistant proposal change."""

    index: int
    path: str
    current: Any
    proposed: Any
    reason: str
    confidence: float
    raw: StructuredConfigChange


def decode_proposal_changes(
    config: Mapping[str, Any] | None,
    changes: Iterable[StructuredConfigChange | Mapping[str, Any]],
) -> list[DecodedProposalChange]:
    """Decode proposal values once while preserving the original change."""

    output: list[DecodedProposalChange] = []
    base = dict(config or {})
    for index, item in enumerate(changes):
        change = item if isinstance(item, StructuredConfigChange) else StructuredConfigChange.model_validate(item)
        try:
            proposed = json.loads(change.value_json)
        except Exception:
            proposed = change.value_json
        output.append(
            DecodedProposalChange(
                index=index,
                path=str(change.path),
                current=deepcopy(current_value(base, change.path)),
                proposed=deepcopy(proposed),
                reason=str(change.reason or ""),
                confidence=float(change.confidence),
                raw=change,
            )
        )
    return output


def change_with_value(change: StructuredConfigChange, value: Any) -> StructuredConfigChange:
    """Return ``change`` with a new JSON-encoded value."""

    return StructuredConfigChange(
        path=str(change.path),
        value_json=json.dumps(value, ensure_ascii=False, default=str),
        reason=str(change.reason or ""),
        confidence=float(change.confidence),
    )


def change_by_path(
    decoded: Sequence[DecodedProposalChange],
    path: str,
) -> DecodedProposalChange | None:
    return next((item for item in decoded if item.path == path), None)


def friendly_field_label(implementation: str, path: str) -> str:
    """Return a readable field label for a JSON-Pointer path."""

    implementation = str(implementation or "").strip().casefold()
    path = str(path or "")
    specific: dict[tuple[str, str], str] = {
        ("data_source", "/format"): "File/data format",
        ("data_source", "/header"): "First row contains column names",
        ("data_source", "/separator"): "CSV separator",
        ("data_source", "/encoding"): "Text encoding",
        ("data_model", "/types"): "Column data types",
        ("data_model", "/roles"): "Semantic column roles",
        ("data_model", "/nullable"): "Nullable columns",
        ("column_mapping", "/mapping"): "Column rename proposal",
        ("value_mapping", "/mappings"): "Value normalisation proposal",
        ("transform", "/operations"): "Transformation pipeline",
        ("filter", "/natural_language"): "Filter described in natural language",
        ("aggregation", "/group_by"): "Grouping columns",
        ("aggregation", "/aggregations"): "Aggregate calculations",
        ("join", "/left_dataset"): "Base dataset",
        ("join", "/join_steps"): "Join steps",
        ("form_schema", "/form_schema"): "Form structure and questions",
        ("preliminary_assessment", "/criteria"): "Assessment criteria",
        ("grouping", "/feature_columns"): "Grouping features",
        ("grouping", "/n_clusters"): "Number of groups",
        ("grouping", "/auto_select_clusters"): "Automatically compare group counts",
        ("grouping", "/min_clusters"): "Minimum group count",
        ("grouping", "/max_clusters"): "Maximum group count",
        ("matching", "/feature_columns"): "Matching features",
        ("matching", "/id_column"): "Record identifier",
        ("matching", "/strategy"): "Matching strategy",
        ("chart", "/ai_goal"): "Visual-analysis goal",
        ("report", "/ai_focus"): "Report-analysis goal",
        ("export", "/format"): "Export format",
        ("export", "/file_name"): "Output file name",
    }
    if (implementation, path) in specific:
        return specific[(implementation, path)]
    leaf = path.rsplit("/", 1)[-1].replace("~1", "/").replace("~0", "~")
    text = leaf.replace("_", " ").strip()
    return text[:1].upper() + text[1:] if text else "Proposed setting"


def compact_display(value: Any) -> str:
    """Produce a concise, non-JSON primary display for arbitrary values."""

    if value is None:
        return "—"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return value
    if isinstance(value, Mapping):
        if not value:
            return "No entries"
        return ", ".join(f"{key}: {compact_display(item)}" for key, item in list(value.items())[:6]) + (
            f" … (+{len(value) - 6})" if len(value) > 6 else ""
        )
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        if not value:
            return "No items"
        return ", ".join(compact_display(item) for item in list(value)[:6]) + (
            f" … (+{len(value) - 6})" if len(value) > 6 else ""
        )
    return str(value)


def _mapping_dict(value: Any) -> dict[str, Any]:
    return {str(key): deepcopy(item) for key, item in dict(value or {}).items()}


def column_mapping_review_rows(
    current_mapping: Mapping[str, Any] | None,
    proposed_mapping: Mapping[str, Any] | None,
    *,
    reason: str = "",
    confidence: float = 0.0,
) -> list[dict[str, Any]]:
    """Return one readable row per proposed column rename."""

    current = {str(key): str(value) for key, value in dict(current_mapping or {}).items()}
    proposed = {str(key): str(value) for key, value in dict(proposed_mapping or {}).items()}
    rows: list[dict[str, Any]] = []
    for source, target in proposed.items():
        rows.append(
            {
                "apply": True,
                "source_column": source,
                "current_output_name": current.get(source, source),
                "proposed_output_name": target,
                "reason": reason,
                "confidence": float(confidence),
            }
        )
    return rows


def column_mapping_from_review_rows(
    current_mapping: Mapping[str, Any] | None,
    rows: Iterable[Mapping[str, Any]],
) -> dict[str, str]:
    """Merge selected, optionally edited column-name suggestions."""

    merged = {str(key): str(value) for key, value in dict(current_mapping or {}).items()}
    for row in rows:
        if not bool(row.get("apply", True)):
            continue
        source = str(row.get("source_column") or "").strip()
        target = str(row.get("proposed_output_name") or "").strip()
        if not source or not target:
            continue
        if target == source:
            merged.pop(source, None)
        else:
            merged[source] = target
    return merged


def column_mapping_collisions(
    mapping: Mapping[str, Any] | None,
    source_columns: Iterable[str] | None = None,
) -> dict[str, list[str]]:
    """Return target names receiving more than one source column."""

    configured = {str(key): str(value) for key, value in dict(mapping or {}).items()}
    sources = list(dict.fromkeys([*(str(item) for item in (source_columns or [])), *configured.keys()]))
    by_target: dict[str, list[str]] = {}
    for source in sources:
        target = configured.get(source, source)
        by_target.setdefault(target, []).append(source)
    return {target: items for target, items in by_target.items() if len(items) > 1}


def value_mapping_review_rows(
    current_mappings: Mapping[str, Any] | None,
    proposed_mappings: Mapping[str, Any] | None,
    *,
    reason: str = "",
    confidence: float = 0.0,
) -> list[dict[str, Any]]:
    """Return one readable row per proposed categorical-value replacement."""

    current = {
        str(column): _mapping_dict(values)
        for column, values in dict(current_mappings or {}).items()
        if isinstance(values, Mapping)
    }
    rows: list[dict[str, Any]] = []
    for column, raw_values in dict(proposed_mappings or {}).items():
        if not isinstance(raw_values, Mapping):
            continue
        for source_value, target_value in raw_values.items():
            source_text = str(source_value)
            rows.append(
                {
                    "apply": True,
                    "column": str(column),
                    "source_value": source_text,
                    "current_mapped_value": deepcopy(current.get(str(column), {}).get(source_text, source_text)),
                    "proposed_mapped_value": deepcopy(target_value),
                    "reason": reason,
                    "confidence": float(confidence),
                }
            )
    return rows


def _coerce_like(value: Any, prototype: Any) -> Any:
    """Coerce an edited table cell conservatively using the proposal type."""

    if prototype is None:
        text = str(value or "").strip()
        return None if text.casefold() in {"none", "null", "<null>"} else value
    if isinstance(prototype, bool):
        if isinstance(value, bool):
            return value
        return str(value).strip().casefold() in {"1", "true", "yes", "y", "tak"}
    if isinstance(prototype, int) and not isinstance(prototype, bool):
        try:
            return int(value)
        except (TypeError, ValueError):
            return value
    if isinstance(prototype, float):
        try:
            return float(value)
        except (TypeError, ValueError):
            return value
    return str(value)


def value_mappings_from_review_rows(
    current_mappings: Mapping[str, Any] | None,
    proposed_mappings: Mapping[str, Any] | None,
    rows: Iterable[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Merge selected, optionally edited value-normalisation suggestions."""

    merged = {
        str(column): _mapping_dict(values)
        for column, values in dict(current_mappings or {}).items()
        if isinstance(values, Mapping)
    }
    proposed = {
        str(column): _mapping_dict(values)
        for column, values in dict(proposed_mappings or {}).items()
        if isinstance(values, Mapping)
    }
    for row in rows:
        if not bool(row.get("apply", True)):
            continue
        column = str(row.get("column") or "").strip()
        source = str(row.get("source_value") or "")
        if not column:
            continue
        prototype = proposed.get(column, {}).get(source)
        target = _coerce_like(row.get("proposed_mapped_value"), prototype)
        merged.setdefault(column, {})[source] = target
    return {column: values for column, values in merged.items() if values}


def data_model_review_rows(
    current_types: Mapping[str, Any] | None,
    current_roles: Mapping[str, Any] | None,
    current_nullable: Mapping[str, Any] | None,
    proposed_types: Mapping[str, Any] | None,
    proposed_roles: Mapping[str, Any] | None,
    proposed_nullable: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    """Build one matrix for type, semantic-role and nullable suggestions."""

    current_types = _mapping_dict(current_types)
    current_roles = _mapping_dict(current_roles)
    current_nullable = _mapping_dict(current_nullable)
    proposed_types = _mapping_dict(proposed_types)
    proposed_roles = _mapping_dict(proposed_roles)
    proposed_nullable = _mapping_dict(proposed_nullable)
    columns = list(
        dict.fromkeys(
            [
                *proposed_types,
                *proposed_roles,
                *proposed_nullable,
                *current_types,
                *current_roles,
                *current_nullable,
            ]
        )
    )
    rows: list[dict[str, Any]] = []
    for column in columns:
        has_type = column in proposed_types
        has_role = column in proposed_roles
        has_nullable = column in proposed_nullable
        rows.append(
            {
                "column": column,
                "apply_type": has_type,
                "current_type": str(current_types.get(column) or "auto"),
                "proposed_type": str(proposed_types.get(column) or current_types.get(column) or "auto"),
                "apply_role": has_role,
                "current_role": str(current_roles.get(column) or "feature"),
                "proposed_role": str(proposed_roles.get(column) or current_roles.get(column) or "feature"),
                "apply_nullable": has_nullable,
                "current_nullable": bool(current_nullable.get(column, True)),
                "proposed_nullable": bool(proposed_nullable.get(column, current_nullable.get(column, True))),
            }
        )
    return rows


def data_model_values_from_review_rows(
    current_types: Mapping[str, Any] | None,
    current_roles: Mapping[str, Any] | None,
    current_nullable: Mapping[str, Any] | None,
    rows: Iterable[Mapping[str, Any]],
) -> tuple[dict[str, str], dict[str, str], dict[str, bool]]:
    """Merge selected cells from the data-model proposal matrix."""

    types = {str(key): str(value) for key, value in dict(current_types or {}).items()}
    roles = {str(key): str(value) for key, value in dict(current_roles or {}).items()}
    nullable = {str(key): bool(value) for key, value in dict(current_nullable or {}).items()}
    for row in rows:
        column = str(row.get("column") or "").strip()
        if not column:
            continue
        if bool(row.get("apply_type", False)):
            proposed = str(row.get("proposed_type") or "auto").strip()
            if proposed in {"", "auto"}:
                types.pop(column, None)
            else:
                types[column] = proposed
        if bool(row.get("apply_role", False)):
            roles[column] = str(row.get("proposed_role") or "feature").strip() or "feature"
        if bool(row.get("apply_nullable", False)):
            nullable[column] = bool(row.get("proposed_nullable", True))
    return types, roles, nullable



def top_level_changes_from_draft(
    base_config: Mapping[str, Any] | None,
    draft_config: Mapping[str, Any] | None,
    *,
    reason: str = "Edited in the native proposal editor.",
    confidence: float = 1.0,
) -> list[StructuredConfigChange]:
    """Convert an edited native draft into safe top-level changes.

    The ordinary proposal editor works with the same strict configuration form
    as the block itself.  Applying the draft should therefore not require users
    to understand JSON Pointers.  Replacing changed top-level contract fields is
    sufficient and keeps nested lists/mappings intact.  AI policy is deliberately
    excluded because an assistant cannot rewrite its own execution policy.
    """

    base = deepcopy(dict(base_config or {}))
    draft = deepcopy(dict(draft_config or {}))
    changes: list[StructuredConfigChange] = []
    for key in sorted(draft):
        if key == "ai_assistance":
            continue
        if key in base and base.get(key) == draft.get(key):
            continue
        pointer = "/" + str(key).replace("~", "~0").replace("/", "~1")
        changes.append(
            StructuredConfigChange(
                path=pointer,
                value_json=json.dumps(draft.get(key), ensure_ascii=False, default=str),
                reason=reason,
                confidence=max(0.0, min(1.0, float(confidence))),
            )
        )
    return changes

def records_for_table(value: Any) -> list[dict[str, Any]]:
    """Convert a complex proposal to readable table rows without raw JSON."""

    if isinstance(value, Mapping):
        return [
            {"setting": str(key), "proposed_value": compact_display(item)}
            for key, item in value.items()
        ]
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        rows: list[dict[str, Any]] = []
        for index, item in enumerate(value, start=1):
            if isinstance(item, Mapping):
                row = {"item": index}
                row.update({str(key): compact_display(raw) for key, raw in item.items()})
                rows.append(row)
            else:
                rows.append({"item": index, "proposed_value": compact_display(item)})
        return rows
    return [{"proposed_value": compact_display(value)}]


__all__ = [
    "DecodedProposalChange",
    "change_by_path",
    "change_with_value",
    "column_mapping_collisions",
    "column_mapping_from_review_rows",
    "column_mapping_review_rows",
    "compact_display",
    "data_model_review_rows",
    "data_model_values_from_review_rows",
    "decode_proposal_changes",
    "friendly_field_label",
    "records_for_table",
    "top_level_changes_from_draft",
    "value_mapping_review_rows",
    "value_mappings_from_review_rows",
]
