"""Canonical tabular contract shared by every analytical module.

External files already arrive as a rectangular table: one record per row and
one variable per column.  Survey responses are stored differently in SQLite
(the answers are keyed by stable ``question_id`` values), but downstream tools
must not have to know that implementation detail.

This module converts any supported dataset into one *source table contract*.
For ordinary CSV/Excel/JSON/SQL datasets the contract is an identity mapping.
For managed survey-response datasets it maps storage keys such as ``q_age`` to
stable analytical columns such as ``wiek`` or the full question wording.

The same source table is consumed by Schema mapping, Value mapping, Data
Modeler, Profiling, Filters, Charts, Reports and CSV export.  Physical aliases
remain available so projects created by older releases continue to resolve.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

TABULAR_CONTRACT_VERSION = 2


def _text(value: Any) -> str:
    return str(value or "").strip()


def _normalized(value: Any) -> str:
    text = unicodedata.normalize("NFKC", _text(value)).casefold()
    return re.sub(r"[^\w]+", "", text, flags=re.UNICODE)


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))


def _deduplicate(name: str, used: set[str]) -> str:
    base = _text(name) or "column"
    if base not in used:
        used.add(base)
        return base
    index = 2
    while f"{base} ({index})" in used:
        index += 1
    result = f"{base} ({index})"
    used.add(result)
    return result


@dataclass(slots=True)
class TabularDatasetContract:
    """Description of the source-native table exposed to analytical tools."""

    dataset_id: str
    source_id: str
    dataset_kind: str
    version: int = TABULAR_CONTRACT_VERSION
    physical_columns: list[str] = field(default_factory=list)
    source_columns: list[str] = field(default_factory=list)
    physical_to_source: dict[str, str] = field(default_factory=dict)
    source_to_physical: dict[str, str] = field(default_factory=dict)
    alias_to_source: dict[str, str] = field(default_factory=dict)
    normalized_alias_to_source: dict[str, str] = field(default_factory=dict)
    column_roles: dict[str, str] = field(default_factory=dict)
    answer_columns: list[str] = field(default_factory=list)
    primary_answer_columns: list[str] = field(default_factory=list)
    derived_answer_columns: list[str] = field(default_factory=list)
    technical_columns: list[str] = field(default_factory=list)
    default_visible_columns: list[str] = field(default_factory=list)

    @property
    def is_survey_responses(self) -> bool:
        return self.dataset_kind == "survey_responses"

    @classmethod
    def from_metadata(
        cls,
        metadata: Mapping[str, Any] | None,
        physical_columns: list[str] | tuple[str, ...],
    ) -> TabularDatasetContract:
        row = dict(metadata or {})
        dataset_id = _text(row.get("dataset_id"))
        source_id = _text(row.get("source_id"))
        dataset_kind = _text(row.get("dataset_kind") or row.get("source_type") or "dataset")
        actual_columns = [str(column) for column in physical_columns]

        if dataset_kind != "survey_responses":
            roles = {str(key): str(value) for key, value in dict(row.get("column_roles") or {}).items()}
            aliases = {column: column for column in actual_columns}
            for key, value in dict(row.get("column_aliases") or {}).items():
                target = _text(value)
                if target in actual_columns:
                    aliases[_text(key)] = target
            normalized = {_normalized(alias): target for alias, target in aliases.items() if _normalized(alias)}
            return cls(
                dataset_id=dataset_id,
                source_id=source_id,
                dataset_kind=dataset_kind,
                version=int(row.get("tabular_contract_version") or 1),
                physical_columns=list(actual_columns),
                source_columns=list(actual_columns),
                physical_to_source={column: column for column in actual_columns},
                source_to_physical={column: column for column in actual_columns},
                alias_to_source=aliases,
                normalized_alias_to_source=normalized,
                column_roles={column: roles.get(column, "") for column in actual_columns},
                answer_columns=list(actual_columns),
                primary_answer_columns=list(actual_columns),
                derived_answer_columns=[],
                technical_columns=[],
                default_visible_columns=list(actual_columns),
            )

        # Survey metadata has evolved through several releases.  Build one
        # mapping from every supported historical field without assuming that
        # the current CSV still contains question IDs.
        requested_map: dict[str, str] = {}
        aliases_for_physical: dict[str, list[str]] = {}

        def add_mapping(physical: Any, source: Any, *aliases: Any) -> None:
            physical_name = _text(physical)
            source_name = _text(source) or physical_name
            if not physical_name:
                return
            requested_map.setdefault(physical_name, source_name)
            bucket = aliases_for_physical.setdefault(physical_name, [])
            for alias in (physical_name, source_name, *aliases):
                value = _text(alias)
                if value and value not in bucket:
                    bucket.append(value)

        for physical, source in dict(
            row.get("physical_to_source_columns")
            or row.get("physical_to_logical_columns")
            or row.get("column_labels")
            or {}
        ).items():
            add_mapping(physical, source)

        question_labels = {str(key): str(value) for key, value in dict(row.get("question_labels") or {}).items()}
        column_names = {str(key): str(value) for key, value in dict(row.get("column_names") or {}).items()}
        for question_id, label in question_labels.items():
            add_mapping(question_id, column_names.get(question_id) or label or question_id, label)

        for item in list(row.get("question_schema") or []):
            if not isinstance(item, Mapping):
                continue
            question_id = _text(item.get("question_id"))
            physical = _text(item.get("physical_answer_column") or item.get("answer_column") or question_id)
            source = _text(
                item.get("source_column")
                or item.get("column_name")
                or column_names.get(question_id)
                or item.get("label")
                or physical
            )
            add_mapping(
                physical,
                source,
                question_id,
                item.get("label"),
                item.get("column_name"),
                item.get("answer_column"),
                item.get("source_column"),
            )
            for derived in list(item.get("derived_columns") or []):
                if not isinstance(derived, Mapping):
                    continue
                physical_derived = _text(
                    derived.get("physical_column")
                    or derived.get("answer_column")
                    or derived.get("column")
                )
                source_derived = _text(
                    derived.get("source_column")
                    or derived.get("column_name")
                    or derived.get("display_label")
                    or physical_derived
                )
                add_mapping(
                    physical_derived,
                    source_derived,
                    derived.get("column"),
                    derived.get("column_name"),
                    derived.get("source_column"),
                    derived.get("option"),
                )

        # New releases persist explicit aliases.  They are alias -> canonical
        # source column; retain them even when the materialized file already
        # uses the canonical name.
        explicit_aliases = {
            _text(key): _text(value)
            for key, value in dict(row.get("column_aliases") or {}).items()
            if _text(key) and _text(value)
        }

        # Resolve the columns actually present in the file.  Old files contain
        # question IDs; new files already contain source names.
        used: set[str] = set()
        physical_to_source: dict[str, str] = {}
        for column in actual_columns:
            requested = requested_map.get(column)
            if not requested and column in explicit_aliases:
                requested = explicit_aliases[column]
            if not requested and column in requested_map.values():
                requested = column
            requested = requested or column
            physical_to_source[column] = _deduplicate(requested, used)

        source_columns = [physical_to_source[column] for column in actual_columns]
        source_to_physical = {
            source: physical for physical, source in physical_to_source.items()
        }
        # When the current analytical CSV already uses canonical names, retain
        # the original question ID as the preferred storage alias shown in
        # diagnostics and mapping editors.
        for historical_physical, requested_source in requested_map.items():
            if requested_source in source_columns and historical_physical != requested_source:
                source_to_physical[requested_source] = historical_physical

        alias_to_source: dict[str, str] = {}

        def register_alias(alias: Any, target: Any) -> None:
            alias_name = _text(alias)
            target_name = _text(target)
            if not alias_name or target_name not in source_columns:
                return
            alias_to_source.setdefault(alias_name, target_name)

        for physical, source in physical_to_source.items():
            register_alias(physical, source)
            register_alias(source, source)
            for alias in aliases_for_physical.get(physical, []):
                register_alias(alias, source)

        # If a new file uses canonical columns, physical aliases from metadata
        # still need to resolve to those columns.
        by_requested = {requested: physical for physical, requested in requested_map.items()}
        for source in source_columns:
            register_alias(source, source)
            for physical, requested in requested_map.items():
                if requested == source:
                    register_alias(physical, source)
                    for alias in aliases_for_physical.get(physical, []):
                        register_alias(alias, source)
            for alias, target in explicit_aliases.items():
                if target == source:
                    register_alias(alias, source)
        del by_requested

        normalized_aliases: dict[str, str] = {}
        for alias, target in alias_to_source.items():
            normalized = _normalized(alias)
            if normalized:
                normalized_aliases.setdefault(normalized, target)

        technical_declared = [str(value) for value in list(row.get("technical_columns") or []) if _text(value)]
        technical_columns = _unique(
            [
                alias_to_source.get(value, value)
                for value in technical_declared
                if alias_to_source.get(value, value) in source_columns
            ]
        )

        def source_list(*keys: str) -> list[str]:
            values: list[str] = []
            for key in keys:
                for value in list(row.get(key) or []):
                    candidate = alias_to_source.get(str(value))
                    if not candidate:
                        candidate = normalized_aliases.get(_normalized(value))
                    if candidate and candidate in source_columns and candidate not in values:
                        values.append(candidate)
                if values:
                    break
            return values

        primary = source_list("source_primary_answer_columns", "primary_answer_columns")
        derived = source_list("source_derived_answer_columns", "derived_answer_columns")
        answers = source_list("source_answer_columns", "answer_columns")
        if not answers:
            answers = _unique(primary + derived)
        if not primary and answers:
            derived_set = set(derived)
            primary = [column for column in answers if column not in derived_set]
        if not answers:
            answers = [column for column in source_columns if column not in technical_columns]
            primary = list(answers)

        source_roles: dict[str, str] = {}
        for key, role in dict(row.get("column_roles") or {}).items():
            target = alias_to_source.get(str(key)) or normalized_aliases.get(_normalized(key))
            if target:
                source_roles[target] = str(role)
        for key, role in dict(row.get("physical_column_roles") or {}).items():
            target = alias_to_source.get(str(key)) or normalized_aliases.get(_normalized(key))
            if target:
                source_roles.setdefault(target, str(role))
        for column in primary:
            source_roles.setdefault(column, "survey_answer")
        for column in derived:
            source_roles.setdefault(column, "survey_answer_derived")
        for column in technical_columns:
            source_roles.setdefault(column, "survey_metadata")

        default_visible = source_list("default_visible_columns", "source_answer_columns", "answer_columns")
        if not default_visible:
            default_visible = list(answers)

        return cls(
            dataset_id=dataset_id,
            source_id=source_id,
            dataset_kind=dataset_kind,
            version=int(row.get("tabular_contract_version") or 1),
            physical_columns=list(actual_columns),
            source_columns=list(source_columns),
            physical_to_source=physical_to_source,
            source_to_physical=source_to_physical,
            alias_to_source=alias_to_source,
            normalized_alias_to_source=normalized_aliases,
            column_roles={column: source_roles.get(column, "") for column in source_columns},
            answer_columns=[column for column in answers if column in source_columns],
            primary_answer_columns=[column for column in primary if column in source_columns],
            derived_answer_columns=[column for column in derived if column in source_columns],
            technical_columns=[column for column in technical_columns if column in source_columns],
            default_visible_columns=[column for column in default_visible if column in source_columns],
        )

    def resolve_column(self, name: Any) -> str | None:
        value = _text(name)
        if not value:
            return None
        if value in self.source_columns:
            return value
        if value in self.alias_to_source:
            return self.alias_to_source[value]
        return self.normalized_alias_to_source.get(_normalized(value))

    def aliases_for(self, source_column: str) -> list[str]:
        target = self.resolve_column(source_column)
        if not target:
            return []
        return _unique([alias for alias, value in self.alias_to_source.items() if value == target])

    def normalize_column_list(self, columns: list[str] | tuple[str, ...]) -> list[str]:
        values: list[str] = []
        for column in columns:
            resolved = self.resolve_column(column) or _text(column)
            if resolved and resolved not in values:
                values.append(resolved)
        return values

    def normalize_frame(self, frame: pd.DataFrame, *, include_technical: bool = True) -> pd.DataFrame:
        output = frame.copy(deep=True)
        rename: dict[str, str] = {}
        used: set[str] = set()
        for column in map(str, output.columns):
            requested = self.resolve_column(column) or self.physical_to_source.get(column) or column
            rename[column] = _deduplicate(requested, used)
        output = output.rename(columns=rename)

        answers = [column for column in self.answer_columns if column in output.columns]
        technical = [column for column in self.technical_columns if column in output.columns]
        extras = [column for column in output.columns if column not in answers + technical]
        ordered = answers + (technical if include_technical else []) + extras
        output = output.loc[:, ordered]
        output.attrs["survey_studio_tabular_contract"] = self.summary()
        output.attrs["survey_studio_source_view"] = True
        return output

    def editor_rows(
        self,
        *,
        dtypes: Mapping[str, Any] | None = None,
        include_technical: bool = True,
    ) -> list[dict[str, Any]]:
        dtype_map = {str(key): str(value) for key, value in dict(dtypes or {}).items()}
        rows: list[dict[str, Any]] = []
        for column in self.source_columns:
            role = self.column_roles.get(column, "")
            if not include_technical and column in self.technical_columns:
                continue
            physical = self.source_to_physical.get(column, column)
            rows.append(
                {
                    "raw_name": column,
                    "physical_name": physical,
                    "dtype": dtype_map.get(column) or dtype_map.get(physical) or "",
                    "use": column not in self.technical_columns,
                    "display_label": column,
                    "semantic_name": column,
                    "role": role,
                    "technical": column in self.technical_columns,
                    "aliases": self.aliases_for(column),
                }
            )
        return rows

    def summary(self) -> dict[str, Any]:
        return {
            "version": int(self.version),
            "dataset_id": self.dataset_id,
            "source_id": self.source_id,
            "dataset_kind": self.dataset_kind,
            "physical_columns": list(self.physical_columns),
            "source_columns": list(self.source_columns),
            "physical_to_source": dict(self.physical_to_source),
            "column_aliases": dict(self.alias_to_source),
            "column_roles": dict(self.column_roles),
            "answer_columns": list(self.answer_columns),
            "primary_answer_columns": list(self.primary_answer_columns),
            "derived_answer_columns": list(self.derived_answer_columns),
            "technical_columns": list(self.technical_columns),
            "default_visible_columns": list(self.default_visible_columns),
        }


__all__ = ["TABULAR_CONTRACT_VERSION", "TabularDatasetContract"]
