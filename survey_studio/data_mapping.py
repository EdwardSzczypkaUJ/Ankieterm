"""Runtime application of schema and value mappings.

The legacy UI persisted mappings but most analytical modules loaded the raw
file directly.  This module turns those persisted definitions into one
consistent logical dataset view used by profiling, filters, charts, reports and
Data Modeler.  Raw names remain aliases, so older saved models and filters can
still be resolved after a mapping changes.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

import pandas as pd

from core.schema_mapping_registry import SchemaMappingRegistry
from core.value_mapping_registry import ValueMappingRegistry


def _text(value: Any) -> str:
    return str(value or "").strip()


def _normalized_name(value: Any) -> str:
    text = unicodedata.normalize("NFKC", _text(value)).casefold()
    return re.sub(r"[^\w]+", "", text, flags=re.UNICODE)


def _deduplicate_name(name: str, used: set[str]) -> str:
    base = name or "column"
    if base not in used:
        used.add(base)
        return base
    index = 2
    while f"{base} ({index})" in used:
        index += 1
    value = f"{base} ({index})"
    used.add(value)
    return value


def _numeric_key(value: str) -> str | None:
    candidate = value.strip().replace(",", ".")
    try:
        number = Decimal(candidate)
    except (InvalidOperation, ValueError):
        return None
    if not number.is_finite():
        return None
    return format(number.normalize(), "f")


def _value_keys(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    try:
        if pd.isna(value):
            return ()
    except (TypeError, ValueError):
        pass
    text = str(value)
    stripped = text.strip()
    values: list[str] = [text, stripped, stripped.casefold()]
    numeric = _numeric_key(stripped)
    if numeric is not None:
        values.append(f"#num:{numeric}")
    lowered = stripped.casefold()
    if lowered in {"true", "yes", "tak", "1"}:
        values.append("#bool:true")
    if lowered in {"false", "no", "nie", "0"}:
        values.append("#bool:false")
    return tuple(dict.fromkeys(values))


def _match_column(candidate: str, columns: list[str], *, aliases: Iterable[str] = ()) -> str | None:
    candidate = _text(candidate)
    alias_values = [candidate, *[_text(value) for value in aliases if _text(value)]]
    for value in alias_values:
        if value in columns:
            return value
    by_casefold: dict[str, list[str]] = {}
    by_normalized: dict[str, list[str]] = {}
    for column in columns:
        by_casefold.setdefault(column.casefold(), []).append(column)
        normalized = _normalized_name(column)
        if normalized:
            by_normalized.setdefault(normalized, []).append(column)
    for value in alias_values:
        direct = by_casefold.get(value.casefold(), [])
        if len(direct) == 1:
            return direct[0]
        normalized = by_normalized.get(_normalized_name(value), [])
        if len(normalized) == 1:
            return normalized[0]
    return None


@dataclass(slots=True)
class DatasetMappingContext:
    dataset_id: str
    source_id: str
    schema_mapping: dict[str, Any] | None = None
    value_mapping: dict[str, Any] | None = None
    raw_columns: list[str] = field(default_factory=list)
    ordered_raw_columns: list[str] = field(default_factory=list)
    raw_to_effective: dict[str, str] = field(default_factory=dict)
    effective_to_raw: dict[str, str] = field(default_factory=dict)
    alias_to_effective: dict[str, str] = field(default_factory=dict)
    normalized_alias_to_effective: dict[str, str] = field(default_factory=dict)
    display_labels: dict[str, str] = field(default_factory=dict)
    semantic_labels: dict[str, str] = field(default_factory=dict)
    source_aliases: dict[str, str] = field(default_factory=dict)
    excluded_raw_columns: set[str] = field(default_factory=set)
    warnings: list[dict[str, Any]] = field(default_factory=list)

    @property
    def schema_mapping_id(self) -> str | None:
        value = (self.schema_mapping or {}).get("mapping_id")
        return str(value) if value else None

    @property
    def value_mapping_id(self) -> str | None:
        value = (self.value_mapping or {}).get("mapping_id")
        return str(value) if value else None

    @property
    def schema_mapping_name(self) -> str | None:
        value = (self.schema_mapping or {}).get("mapping_name")
        return str(value) if value else None

    @property
    def value_mapping_name(self) -> str | None:
        value = (self.value_mapping or {}).get("mapping_name")
        return str(value) if value else None

    @property
    def effective_columns(self) -> list[str]:
        return [self.raw_to_effective[column] for column in self.ordered_raw_columns if column in self.raw_to_effective]

    @property
    def active(self) -> bool:
        return bool(self.schema_mapping or self.value_mapping)

    def resolve_column(self, name: Any) -> str | None:
        value = _text(name)
        if not value:
            return None
        if value in self.effective_to_raw:
            return value
        if value in self.alias_to_effective:
            return self.alias_to_effective[value]
        return self.normalized_alias_to_effective.get(_normalized_name(value))

    def raw_column(self, name: Any) -> str | None:
        effective = self.resolve_column(name)
        if effective:
            return self.effective_to_raw.get(effective)
        value = _text(name)
        return value if value in self.raw_columns else None

    def summary(self) -> dict[str, Any]:
        return {
            "dataset_id": self.dataset_id,
            "source_id": self.source_id,
            "schema_mapping_id": self.schema_mapping_id,
            "schema_mapping_name": self.schema_mapping_name,
            "schema_mapping_kind": str((self.schema_mapping or {}).get("kind") or ""),
            "schema_mapping_automatic": bool((self.schema_mapping or {}).get("automatic", False)),
            "value_mapping_id": self.value_mapping_id,
            "value_mapping_name": self.value_mapping_name,
            "raw_columns": list(self.raw_columns),
            "effective_columns": list(self.effective_columns),
            "renamed_columns": {
                raw: effective for raw, effective in self.raw_to_effective.items() if raw != effective
            },
            "column_labels": dict(self.display_labels),
            "semantic_labels": dict(self.semantic_labels),
            "column_aliases": dict(self.alias_to_effective),
            "source_aliases": dict(self.source_aliases),
            "excluded_columns": sorted(self.excluded_raw_columns),
            "warnings": list(self.warnings),
        }

    def fingerprint(self) -> str:
        payload = {
            "dataset_id": self.dataset_id,
            "source_id": self.source_id,
            "schema": self.schema_mapping,
            "values": self.value_mapping,
            "raw_columns": self.raw_columns,
            "raw_to_effective": self.raw_to_effective,
            "source_aliases": self.source_aliases,
            "excluded": sorted(self.excluded_raw_columns),
        }
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()


class DatasetMappingService:
    """Resolve and apply the active logical view for a dataset."""

    def __init__(self, analysis_dir: str | Any) -> None:
        self.analysis_dir = analysis_dir
        self.schemas = SchemaMappingRegistry(analysis_dir)
        self.values = ValueMappingRegistry(analysis_dir)

    def context(
        self,
        *,
        dataset_id: str,
        source_id: str,
        raw_columns: Iterable[Any],
        default_schema: dict[str, Any] | None = None,
        source_aliases: Mapping[str, Any] | None = None,
    ) -> DatasetMappingContext:
        columns = [str(column) for column in raw_columns]
        # A persisted Schema mapping always wins.  ``default_schema`` is used
        # for domain-native datasets such as survey responses, where the
        # question wording is already a trustworthy logical label but no user
        # mapping has been created yet.
        schema = self.schemas.resolve_mapping(dataset_id, source_id or None) or default_schema
        value_mapping = self.values.resolve_mapping(dataset_id, source_id or None)
        context = DatasetMappingContext(
            dataset_id=str(dataset_id),
            source_id=str(source_id or ""),
            schema_mapping=schema,
            value_mapping=value_mapping,
            raw_columns=columns,
            source_aliases={
                _text(alias): _text(target)
                for alias, target in dict(source_aliases or {}).items()
                if _text(alias) and _text(target)
            },
        )

        aliases_by_target: dict[str, list[str]] = {}
        normalized_source_aliases: dict[str, str] = {}
        for alias, target in context.source_aliases.items():
            if target not in columns:
                continue
            aliases_by_target.setdefault(target, []).append(alias)
            normalized = _normalized_name(alias)
            if normalized:
                normalized_source_aliases.setdefault(normalized, target)

        def resolve_source_column(*candidates: Any) -> str | None:
            text_candidates = [_text(candidate) for candidate in candidates if _text(candidate)]
            direct = _match_column(text_candidates[0] if text_candidates else "", columns, aliases=text_candidates[1:])
            if direct:
                return direct
            for candidate in text_candidates:
                target = context.source_aliases.get(candidate)
                if target in columns:
                    return target
                target = normalized_source_aliases.get(_normalized_name(candidate))
                if target in columns:
                    return target
            return None

        used_names: set[str] = set()
        claimed_raw: set[str] = set()
        schema_rows = list((schema or {}).get("columns") or [])
        for row in schema_rows:
            if not isinstance(row, Mapping):
                continue
            declared_raw = _text(row.get("raw_name"))
            display = _text(row.get("display_label"))
            semantic = _text(row.get("semantic_name"))
            actual_raw = resolve_source_column(declared_raw, display, semantic)
            if not actual_raw:
                context.warnings.append(
                    {
                        "code": "schema_column_missing",
                        "severity": "warning",
                        "column": declared_raw,
                        "message": f"Schema mapping references a column that is no longer present: {declared_raw}",
                    }
                )
                continue
            if actual_raw in claimed_raw:
                context.warnings.append(
                    {
                        "code": "schema_column_duplicate",
                        "severity": "warning",
                        "column": actual_raw,
                        "message": f"Schema mapping contains the column more than once: {actual_raw}",
                    }
                )
                continue
            claimed_raw.add(actual_raw)
            aliases = [declared_raw, display, semantic, actual_raw, *aliases_by_target.get(actual_raw, [])]
            if not bool(row.get("use", True)):
                context.excluded_raw_columns.add(actual_raw)
                continue
            requested_name = display or semantic or actual_raw
            effective = _deduplicate_name(requested_name, used_names)
            if effective != requested_name:
                context.warnings.append(
                    {
                        "code": "duplicate_logical_column",
                        "severity": "warning",
                        "column": requested_name,
                        "message": f"Duplicate mapped column name was disambiguated: {requested_name} → {effective}",
                    }
                )
            context.ordered_raw_columns.append(actual_raw)
            context.raw_to_effective[actual_raw] = effective
            context.effective_to_raw[effective] = actual_raw
            context.display_labels[effective] = display or effective
            context.semantic_labels[effective] = semantic or display or effective
            for alias in aliases + [effective]:
                if not alias:
                    continue
                context.alias_to_effective.setdefault(alias, effective)
                normalized = _normalized_name(alias)
                if normalized:
                    context.normalized_alias_to_effective.setdefault(normalized, effective)

        # New columns in a refreshed source are deliberately preserved instead
        # of being silently dropped by an older mapping.  The warning makes the
        # schema drift visible to the user.
        for raw in columns:
            if raw in claimed_raw or raw in context.excluded_raw_columns:
                continue
            if schema_rows:
                context.warnings.append(
                    {
                        "code": "unmapped_new_column",
                        "severity": "info",
                        "column": raw,
                        "message": f"New source column is not covered by the selected schema mapping and is kept as-is: {raw}",
                    }
                )
            effective = _deduplicate_name(raw, used_names)
            context.ordered_raw_columns.append(raw)
            context.raw_to_effective[raw] = effective
            context.effective_to_raw[effective] = raw
            context.display_labels[effective] = effective
            context.semantic_labels[effective] = effective
            for alias in (raw, effective, *aliases_by_target.get(raw, [])):
                context.alias_to_effective.setdefault(alias, effective)
                normalized = _normalized_name(alias)
                if normalized:
                    context.normalized_alias_to_effective.setdefault(normalized, effective)

        return context

    @staticmethod
    def _rules_lookup(rules: Any) -> dict[str, Any]:
        if isinstance(rules, Mapping):
            iterable = [{"from": key, "to": value} for key, value in rules.items()]
        elif isinstance(rules, list):
            iterable = rules
        else:
            iterable = []
        lookup: dict[str, Any] = {}
        for rule in iterable:
            if not isinstance(rule, Mapping):
                continue
            source = rule.get("from")
            target = rule.get("to")
            # Older UI versions stored every discovered source value with an
            # empty destination.  Treat that as "unchanged", not "erase data".
            if target is None or (target == "" and not bool(rule.get("map_to_empty", False))):
                continue
            for key in _value_keys(source):
                lookup.setdefault(key, target)
        return lookup

    def apply(self, frame: pd.DataFrame, context: DatasetMappingContext) -> tuple[pd.DataFrame, dict[str, Any]]:
        output = frame.copy(deep=True)
        value_counts: dict[str, int] = {}
        value_mapping = context.value_mapping or {}
        column_mappings = value_mapping.get("column_mappings")
        if isinstance(column_mappings, Mapping):
            for declared_column, rules in column_mappings.items():
                raw_column = context.raw_column(declared_column)
                if not raw_column or raw_column not in output.columns:
                    context.warnings.append(
                        {
                            "code": "value_mapping_column_missing",
                            "severity": "warning",
                            "column": str(declared_column),
                            "message": f"Value mapping references a column that is no longer present: {declared_column}",
                        }
                    )
                    continue
                lookup = self._rules_lookup(rules)
                if not lookup:
                    continue
                original = output[raw_column]

                def replace(value: Any, lookup: dict[str, Any] = lookup) -> Any:
                    if value is None:
                        return value
                    try:
                        if pd.isna(value):
                            return value
                    except (TypeError, ValueError):
                        pass
                    for key in _value_keys(value):
                        if key in lookup:
                            return lookup[key]
                    return value

                mapped = original.map(replace)
                changed = 0
                for old, new in zip(original.tolist(), mapped.tolist(), strict=True):
                    try:
                        same = (pd.isna(old) and pd.isna(new)) or old == new
                    except (TypeError, ValueError):
                        same = str(old) == str(new)
                    if not bool(same):
                        changed += 1
                output[raw_column] = mapped
                value_counts[context.raw_to_effective.get(raw_column, raw_column)] = changed

        ordered = [column for column in context.ordered_raw_columns if column in output.columns]
        if ordered:
            output = output.loc[:, ordered]
        elif context.schema_mapping:
            output = output.iloc[:, 0:0]
        rename = {raw: context.raw_to_effective[raw] for raw in ordered if raw in context.raw_to_effective}
        output = output.rename(columns=rename)
        report = context.summary()
        report["value_replacements"] = value_counts
        report["row_count"] = int(len(output))
        report["column_count"] = int(len(output.columns))
        return output, report


__all__ = ["DatasetMappingContext", "DatasetMappingService"]
