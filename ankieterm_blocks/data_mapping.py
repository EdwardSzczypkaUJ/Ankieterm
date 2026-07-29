"""Canonical column/value mapping helpers shared by editors, previews and runtime.

The functions in this module deliberately have no Streamlit dependency.  They
are the one source of truth for:

* converting friendly table rows to persisted block configuration;
* applying column renames;
* applying value replacements;
* producing diagnostics used by project previews and execution artifacts.

Keeping these operations outside the UI prevents the editor preview, saved
local override and runtime result from drifting apart.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from copy import deepcopy
from typing import Any

import pandas as pd


def value_key(value: Any) -> str:
    """Return the JSON-safe lookup key used by value-mapping contracts."""

    try:
        if bool(pd.isna(value)):
            return "<NULL>"
    except (TypeError, ValueError):
        pass
    return str(value)


def normalise_column_mapping(value: Mapping[str, Any] | None) -> dict[str, str]:
    output: dict[str, str] = {}
    for source, target in dict(value or {}).items():
        source_name = str(source or "").strip()
        target_name = str(target or "").strip()
        if source_name and target_name and source_name != target_name:
            output[source_name] = target_name
    return output


def column_mapping_from_rows(
    rows: Iterable[Mapping[str, Any]],
    *,
    enabled_key: str = "enabled",
    source_key: str = "source_column",
    target_key: str = "target_column",
) -> dict[str, str]:
    """Build a canonical mapping from stable, language-neutral editor rows."""

    output: dict[str, str] = {}
    for row in rows:
        if not bool(row.get(enabled_key, True)):
            continue
        source = str(row.get(source_key) or "").strip()
        target = str(row.get(target_key) or "").strip()
        if source and target and source != target:
            output[source] = target
    return output


def apply_column_mapping_frame(
    frame: pd.DataFrame,
    mapping: Mapping[str, Any] | None,
    *,
    strict: bool = True,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Rename columns and return explicit diagnostics."""

    canonical = normalise_column_mapping(mapping)
    missing = [column for column in canonical if column not in frame.columns]
    if missing and strict:
        raise ValueError(f"Columns to map do not exist: {', '.join(missing)}")
    applied = {source: target for source, target in canonical.items() if source in frame.columns}
    result = frame.rename(columns=applied).copy()
    duplicates = [str(column) for column in result.columns[result.columns.duplicated()].tolist()]
    result.attrs.update(deepcopy(dict(frame.attrs)))
    result.attrs["ankieterm_column_mapping"] = deepcopy(applied)
    return result, {
        "mapping": canonical,
        "applied_mapping": applied,
        "missing_source_columns": missing,
        "duplicate_target_columns": duplicates,
        "input_columns": [str(column) for column in frame.columns],
        "output_columns": [str(column) for column in result.columns],
    }


def normalise_value_mappings(value: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    output: dict[str, dict[str, Any]] = {}
    for column, mapping in dict(value or {}).items():
        column_name = str(column or "").strip()
        if not column_name or not isinstance(mapping, Mapping):
            continue
        items: dict[str, Any] = {}
        for source, target in mapping.items():
            source_name = str(source)
            if source_name:
                items[source_name] = deepcopy(target)
        if items:
            output[column_name] = items
    return output



def migrate_value_mapping_columns(
    mappings: Mapping[str, Any] | None,
    *,
    available_columns: Iterable[Any],
    upstream_column_mapping: Mapping[str, Any] | None,
) -> tuple[dict[str, dict[str, Any]], list[tuple[str, str]]]:
    """Move value mappings to column names produced by an upstream rename.

    Migration is conservative: the old configured column must be absent from
    the current frame and the renamed target must be present.  Existing mappings
    on the target name win only for duplicate source-value keys explicitly
    configured there.
    """

    canonical = normalise_value_mappings(mappings)
    columns = {str(column) for column in available_columns}
    migrated: list[tuple[str, str]] = []
    for old_name, new_name in dict(upstream_column_mapping or {}).items():
        old = str(old_name)
        new = str(new_name)
        if old not in canonical or old in columns or new not in columns or old == new:
            continue
        old_values = dict(canonical.pop(old) or {})
        existing = dict(canonical.get(new) or {})
        merged = {**old_values, **existing}
        if merged:
            canonical[new] = merged
        migrated.append((old, new))
    return canonical, migrated

def value_mapping_for_column_from_rows(
    rows: Iterable[Mapping[str, Any]],
    *,
    map_key: str = "map",
    source_key: str = "source_value",
    target_key: str = "target_value",
    parse_target=lambda value: value,
) -> dict[str, Any]:
    """Build one column mapping from editor rows.

    Editing a target value automatically enables that row.  The checkbox stays
    useful for explicit same-value replacements and for removing a mapping, but
    a normal user no longer has to both edit a cell *and* discover a second
    hidden action before Save becomes active.
    """

    output: dict[str, Any] = {}
    for row in rows:
        source = row.get(source_key)
        target = row.get(target_key)
        if source is None or target is None:
            continue
        source_name = value_key(source)
        target_value = parse_target(target)
        target_text = value_key(target_value)
        explicitly_enabled = bool(row.get(map_key, False))
        changed = target_text != source_name
        if explicitly_enabled or changed:
            output[source_name] = target_value
    return output


def _is_missing_scalar(value: Any) -> bool:
    """Return ``True`` only for scalar pandas/NumPy missing values."""

    try:
        marker = pd.isna(value)
    except (TypeError, ValueError):
        return False
    if getattr(marker, "shape", ()) not in ((), None):
        return False
    try:
        return bool(marker)
    except (TypeError, ValueError):
        return False


def _contains_category(categories: list[Any], value: Any) -> bool:
    """Compare category values defensively, including mixed scalar types."""

    for category in categories:
        try:
            equal = category == value
            if getattr(equal, "shape", ()) not in ((), None):
                continue
            if bool(equal):
                return True
        except (TypeError, ValueError):
            continue
    return False


def _replace_mapped_values(
    source: pd.Series,
    matched: pd.Series,
    replacement: pd.Series,
) -> pd.Series:
    """Replace selected values without assuming a mutable NumPy dtype.

    Data Model may intentionally expose low-cardinality text columns as
    ``Categorical``.  Assigning a newly mapped label directly into such a
    series raises ``TypeError: Cannot setitem on a Categorical with a new
    category``.  The editor preview used to fail before the first runtime
    execution, while a materialised artifact often worked only because the
    serialization round-trip widened the dtype.

    Preserve categorical dtype when targets are valid scalar categories.  For
    other extension dtypes (nullable integers, strings, etc.) first try the
    native assignment and fall back to an object series when the target value
    is intentionally outside the original dtype domain.
    """

    selected = replacement.loc[matched].astype("object")

    if isinstance(source.dtype, pd.CategoricalDtype):
        try:
            working = source.copy()
            categories = list(working.cat.categories)
            additional: list[Any] = []
            for value in selected.tolist():
                if _is_missing_scalar(value):
                    continue
                if not _contains_category(categories + additional, value):
                    additional.append(value)
            if additional:
                working = working.cat.add_categories(additional)
            # Use an object array rather than a second Categorical with a
            # different category domain; pandas otherwise rejects assignment
            # even after the destination categories were expanded.
            working.loc[matched] = selected.to_numpy(dtype=object)
            return working
        except (TypeError, ValueError):
            # A target such as an unhashable object cannot be a categorical
            # category.  Mapping is still valid, so widen the output column.
            pass

    try:
        working = source.copy()
        working.loc[matched] = selected.to_numpy(dtype=object)
        return working
    except (TypeError, ValueError):
        working = source.astype("object").copy()
        working.loc[matched] = selected.to_numpy(dtype=object)
        return working


def apply_value_mapping_frame(
    frame: pd.DataFrame,
    mappings: Mapping[str, Any] | None,
    *,
    strict: bool = False,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Apply mappings using the same string/null lookup contract as the editor."""

    canonical, migrated_columns = migrate_value_mapping_columns(
        mappings,
        available_columns=frame.columns,
        upstream_column_mapping=frame.attrs.get("ankieterm_column_mapping") or {},
    )
    result = frame.copy()
    result.attrs.update(deepcopy(dict(frame.attrs)))
    applied: dict[str, int] = {}
    missing_columns: list[str] = []
    unmatched_configured_values: dict[str, list[str]] = {}
    dtype_changes: dict[str, dict[str, str]] = {}

    for column, lookup in canonical.items():
        if column not in result.columns:
            missing_columns.append(column)
            if strict:
                raise ValueError(f"Column does not exist: {column}")
            continue

        source = result[column]
        input_dtype = str(source.dtype)
        # Force lookup keys to object dtype.  ``Series.map`` on a Categorical
        # otherwise returns another Categorical whose category domain differs
        # from both the source and the mapped values.
        keys = source.astype("object").map(value_key)
        matched = keys.isin(set(lookup))
        if bool(matched.any()):
            replacement = keys.map(lookup)
            result[column] = _replace_mapped_values(source, matched, replacement)
        output_dtype = str(result[column].dtype)
        if input_dtype != output_dtype:
            dtype_changes[column] = {"input": input_dtype, "output": output_dtype}
        applied[column] = int(matched.sum())
        present = set(keys[matched].astype(str).tolist())
        unmatched = [key for key in lookup if key not in present]
        if unmatched:
            unmatched_configured_values[column] = unmatched

    result.attrs["ankieterm_value_mappings"] = deepcopy(canonical)
    return result, {
        "mappings": canonical,
        "configured_mapping_counts": {column: len(values) for column, values in canonical.items()},
        "mapped_values": applied,
        "missing_mapping_columns": missing_columns,
        "unmatched_configured_values": unmatched_configured_values,
        "migrated_mapping_columns": [
            {"source": source, "target": target} for source, target in migrated_columns
        ],
        "dtype_changes": dtype_changes,
    }


__all__ = [
    "apply_column_mapping_frame",
    "apply_value_mapping_frame",
    "column_mapping_from_rows",
    "normalise_column_mapping",
    "normalise_value_mappings",
    "migrate_value_mapping_columns",
    "value_key",
    "value_mapping_for_column_from_rows",
]
