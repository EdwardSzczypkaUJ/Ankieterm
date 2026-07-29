"""Canonicalise human/AI transformation vocabulary to Ankieterm contracts.

External models and users often describe the same operation with ecosystem
vocabulary such as ``impute_categorical`` or ``most_frequent``.  The runtime
uses a deliberately small, strict contract (``fillna`` and ``mode``).  This
module converts only well-known, unambiguous synonyms *before* Pydantic
validation.  Persisted configurations always contain canonical values.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from copy import deepcopy
from typing import Any


OPERATION_TYPE_ALIASES: dict[str, str] = {
    # Missing-value filling / imputation.
    "impute": "fillna",
    "imputation": "fillna",
    "impute_categorical": "fillna",
    "categorical_imputation": "fillna",
    "impute_category": "fillna",
    "impute_nominal": "fillna",
    "impute_text": "fillna",
    "categorical_fill": "fillna",
    "fill_categorical_missing": "fillna",
    "fill_missing_categorical": "fillna",
    "impute_numeric": "fillna",
    "numeric_imputation": "fillna",
    "fill_missing": "fillna",
    "fill_missing_value": "fillna",
    "fill_missing_values": "fillna",
    "fill_null": "fillna",
    "fill_nulls": "fillna",
    "replace_missing": "fillna",
    "replace_missing_values": "fillna",
    "replace_nulls": "fillna",
    # Missing-row removal.
    "drop_missing": "drop_missing_rows",
    "dropna": "drop_missing_rows",
    "drop_na": "drop_missing_rows",
    "drop_null_rows": "drop_missing_rows",
    "remove_missing": "drop_missing_rows",
    "remove_missing_values": "drop_missing_rows",
    "remove_rows_with_missing_values": "drop_missing_rows",
    "remove_rows_with_nulls": "drop_missing_rows",
    "drop_rows_with_missing_values": "drop_missing_rows",
    "drop_rows_with_nulls": "drop_missing_rows",
    "delete_missing_values": "drop_missing_rows",
    "remove_missing_rows": "drop_missing_rows",
    "remove_null_rows": "drop_missing_rows",
    "delete_missing_rows": "drop_missing_rows",
    "delete_null_rows": "drop_missing_rows",
    # Missing-column removal.
    "drop_missing_cols": "drop_missing_columns",
    "drop_null_columns": "drop_missing_columns",
    "remove_missing_columns": "drop_missing_columns",
    "remove_null_columns": "drop_missing_columns",
    # Other safe, common names.
    "cast": "astype",
    "convert_type": "astype",
    "trim": "strip",
    "trim_text": "strip",
    "to_lower": "lower",
    "lowercase": "lower",
    "to_upper": "upper",
    "uppercase": "upper",
    "title_case": "title",
    "replace": "replace_text",
    "regex_replace": "replace_text",
    "abs": "absolute",
    "parse_date": "parse_datetime",
    "parse_dates": "parse_datetime",
    "remove_duplicates": "deduplicate",
    "drop_duplicates": "deduplicate",
    "keep_columns": "select",
    "select_columns": "select",
    "remove_columns": "drop",
    "drop_columns": "drop",
}


FILL_STRATEGY_ALIASES: dict[str, str] = {
    "fixed": "constant",
    "literal": "constant",
    "custom": "constant",
    "sentinel": "constant",
    "fixed_value": "constant",
    "constant_value": "constant",
    "0": "zero",
    "zeros": "zero",
    "empty": "empty_string",
    "blank": "empty_string",
    "empty_text": "empty_string",
    "average": "mean",
    "avg": "mean",
    "middle": "median",
    "most_frequent": "mode",
    "most_frequent_value": "mode",
    "most_frequent_category": "mode",
    "most_common": "mode",
    "frequent": "mode",
    "frequency": "mode",
    "categorical_mode": "mode",
    "mode_value": "mode",
    "minimum": "min",
    "maximum": "max",
    "ffill": "forward",
    "pad": "forward",
    "forward_fill": "forward",
    "bfill": "backward",
    "backfill": "backward",
    "backward_fill": "backward",
    "linear_interpolation": "interpolate",
}


_REMOVE_VERBS = (
    "remove",
    "delete",
    "drop",
    "discard",
    "exclude",
    "usun",
    "usuń",
    "wykas",
    "odrzuc",
    "pomiń",
    "pomin",
)
_MISSING_TERMS = (
    "missing",
    "null",
    "nan",
    "empty",
    "blank",
    "brak",
    "pust",
)
_FILL_VERBS = (
    "fill",
    "impute",
    "replace",
    "uzupeł",
    "uzupel",
    "wstaw",
    "oznacz",
)


def _token(value: Any) -> str:
    text = str(value or "").strip().casefold()
    text = re.sub(r"[\s\-./]+", "_", text)
    return re.sub(r"[^a-z0-9_ąćęłńóśźż]+", "", text).strip("_")


def canonical_operation_type(value: Any) -> str:
    token = _token(value)
    return OPERATION_TYPE_ALIASES.get(token, token)


def canonical_fill_strategy(value: Any) -> str:
    token = _token(value or "constant")
    return FILL_STRATEGY_ALIASES.get(token, token)


def goal_requests_missing_row_removal(goal: str | None) -> bool:
    text = str(goal or "").strip().casefold()
    return bool(text) and any(word in text for word in _REMOVE_VERBS) and any(
        word in text for word in _MISSING_TERMS
    ) and not any(word in text for word in _FILL_VERBS)


def _text_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [part.strip() for part in value.replace("\n", ",").split(",") if part.strip()]
    if isinstance(value, Iterable) and not isinstance(value, (bytes, bytearray, Mapping)):
        return [str(part).strip() for part in value if str(part).strip()]
    text = str(value).strip()
    return [text] if text else []


def canonicalize_transform_operation(
    value: Mapping[str, Any],
    *,
    goal: str | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Return a canonical operation and a list of performed repairs."""

    raw = deepcopy(dict(value or {}))
    repairs: list[str] = []

    # Common provider vocabulary is normalised before the strict contract sees
    # the operation.  The user still reviews the canonical result in the
    # native WYSIWYG editor; none of these aliases are persisted.
    if not raw.get("type") and raw.get("operation_type"):
        raw["type"] = raw.pop("operation_type")
        repairs.append("'operation_type' → 'type'")
    if raw.get("columns") in (None, "", []):
        for alias in ("target_columns", "target_fields", "subset"):
            if raw.get(alias) not in (None, "", []):
                raw["columns"] = raw.pop(alias)
                repairs.append(f"{alias!r} → 'columns'")
                break
    if raw.get("value") is None:
        for alias in ("fill_value", "replacement_value", "default_value"):
            if alias in raw and raw.get(alias) is not None:
                raw["value"] = raw.pop(alias)
                repairs.append(f"{alias!r} → 'value'")
                break
    if "add_missing_indicator" in raw and "add_indicator" not in raw:
        raw["add_indicator"] = bool(raw.pop("add_missing_indicator"))
        repairs.append("'add_missing_indicator' → 'add_indicator'")

    original_kind = _token(raw.get("type") or raw.get("operation"))
    kind = canonical_operation_type(original_kind)
    if original_kind and kind != original_kind:
        repairs.append(f"operation type {original_kind!r} → {kind!r}")
    raw.pop("operation", None)

    # A clear request to remove rows must not silently become imputation merely
    # because a provider used a generic ``impute_*`` label.
    if kind == "fillna" and goal_requests_missing_row_removal(goal):
        kind = "drop_missing_rows"
        repairs.append("missing-value imputation → remove rows, as requested by the goal")
    raw["type"] = kind

    columns = raw.get("columns")
    if not columns:
        for alias in ("column", "fields", "field", "target_columns", "features"):
            if raw.get(alias) not in (None, "", []):
                columns = raw.get(alias)
                if alias != "columns":
                    repairs.append(f"{alias!r} → 'columns'")
                break
    raw["columns"] = _text_list(columns)
    for alias in ("column", "fields", "field", "target_columns", "features"):
        raw.pop(alias, None)

    if kind == "fillna":
        original_strategy = _token(raw.get("strategy") or raw.get("method") or "")
        strategy = canonical_fill_strategy(original_strategy or "constant")
        if original_strategy and strategy != original_strategy:
            repairs.append(f"fill strategy {original_strategy!r} → {strategy!r}")

        # Categorical/numeric imputation labels imply a sensible strategy when
        # the provider omitted one.  A supplied replacement value always wins.
        if not original_strategy:
            if raw.get("value") is not None:
                strategy = "constant"
            elif "categorical" in original_kind or "category" in original_kind:
                strategy = "mode"
                repairs.append("categorical imputation without strategy → 'mode'")
            elif "numeric" in original_kind:
                strategy = "median"
                repairs.append("numeric imputation without strategy → 'median'")
        raw["strategy"] = strategy

        # ``method`` belongs to scaling/interpolation in the canonical model;
        # common AI imputation vocabulary is consumed above.
        if strategy != "interpolate":
            raw.pop("method", None)
    else:
        # Strategy/value fields are irrelevant for row/column removal and can
        # otherwise make the generated proposal misleading in the WYSIWYG UI.
        if kind in {"drop_missing_rows", "drop_missing_columns"}:
            raw.pop("strategy", None)
            raw.pop("value", None)
            raw.pop("add_indicator", None)

    # Provider explanations belong to the plan change reason, not to the
    # executable operation.  Removing them prevents extra='forbid' validation
    # failures while preserving the useful explanation outside the config.
    for descriptive_key in ("name", "label", "description", "rationale", "reason", "explanation", "notes"):
        raw.pop(descriptive_key, None)

    return raw, repairs


def canonicalize_transform_operations(
    values: Any,
    *,
    goal: str | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    if not isinstance(values, Iterable) or isinstance(values, (str, bytes, bytearray, Mapping)):
        return [], []
    values = list(values)
    operations: list[dict[str, Any]] = []
    repairs: list[str] = []
    for index, value in enumerate(values, start=1):
        if not isinstance(value, Mapping):
            continue
        operation, operation_repairs = canonicalize_transform_operation(value, goal=goal)
        if not operation.get("operation_id"):
            operation["operation_id"] = f"operation_{index}"
        operations.append(operation)
        repairs.extend(f"operation {index}: {item}" for item in operation_repairs)
    return operations, repairs


__all__ = [
    "FILL_STRATEGY_ALIASES",
    "OPERATION_TYPE_ALIASES",
    "canonical_fill_strategy",
    "canonical_operation_type",
    "canonicalize_transform_operation",
    "canonicalize_transform_operations",
    "goal_requests_missing_row_removal",
]
