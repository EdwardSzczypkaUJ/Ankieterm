from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pandas as pd

from core.telemetry import emit, emit_domain_event

from .domain import FilterCondition, FilterGroup, FilterOperator
from .storage import AtomicJsonStore, WorkspacePaths, safe_id, utc_now


class FilterError(ValueError):
    pass


class FilterEngine:
    """Execute nested AND/OR filter trees against a pandas DataFrame."""

    def __init__(self, analysis_dir: str | Path | None = None) -> None:
        self.paths = WorkspacePaths(analysis_dir).ensure() if analysis_dir else None
        self.store = AtomicJsonStore()

    @staticmethod
    def _coerce_scalar(value: Any, series: pd.Series) -> Any:
        if value is None:
            return None
        if pd.api.types.is_bool_dtype(series):
            if isinstance(value, str):
                return value.strip().lower() in {"1", "true", "tak", "yes", "y"}
            return bool(value)
        if pd.api.types.is_numeric_dtype(series):
            return pd.to_numeric(pd.Series([value]), errors="coerce").iloc[0]
        if pd.api.types.is_datetime64_any_dtype(series):
            return pd.to_datetime(value, errors="coerce")
        return str(value)

    def condition_mask(self, frame: pd.DataFrame, condition: FilterCondition | dict[str, Any]) -> pd.Series:
        condition = condition if isinstance(condition, FilterCondition) else FilterCondition.model_validate(condition)
        if condition.column not in frame.columns:
            raise FilterError(f"Kolumna „{condition.column}” nie istnieje w zbiorze.")
        series = frame[condition.column]
        operator = str(condition.operator)

        if operator == FilterOperator.IS_NULL.value:
            return series.isna()
        if operator == FilterOperator.NOT_NULL.value:
            return series.notna()

        value = condition.value
        if operator in {FilterOperator.IN.value, FilterOperator.NOT_IN.value}:
            values = (
                value if isinstance(value, (list, tuple, set)) else [part.strip() for part in str(value).split(",")]
            )
            values = [self._coerce_scalar(item, series) for item in values]
            mask = series.isin(values)
            return ~mask if operator == FilterOperator.NOT_IN.value else mask

        if operator in {FilterOperator.BETWEEN.value, FilterOperator.NOT_BETWEEN.value}:
            low = self._coerce_scalar(value, series)
            high = self._coerce_scalar(condition.value_to, series)
            mask = series.between(low, high, inclusive="both").fillna(False)
            return ~mask if operator == FilterOperator.NOT_BETWEEN.value else mask

        scalar = self._coerce_scalar(value, series)
        if operator == FilterOperator.EQ.value:
            return (series == scalar).fillna(False)
        if operator == FilterOperator.NE.value:
            return (series != scalar).fillna(False)
        if operator == FilterOperator.GT.value:
            return (series > scalar).fillna(False)
        if operator == FilterOperator.GTE.value:
            return (series >= scalar).fillna(False)
        if operator == FilterOperator.LT.value:
            return (series < scalar).fillna(False)
        if operator == FilterOperator.LTE.value:
            return (series <= scalar).fillna(False)

        text = series.fillna("").astype(str)
        needle = str(value or "")
        if operator in {FilterOperator.LIKE.value, FilterOperator.NOT_LIKE.value}:
            parts = ["^"]
            escaped = False
            for char in needle:
                if escaped:
                    parts.append(re.escape(char))
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == "%":
                    parts.append(".*")
                elif char == "_":
                    parts.append(".")
                else:
                    parts.append(re.escape(char))
            if escaped:
                parts.append(re.escape("\\"))
            parts.append("$")
            mask = text.str.match("".join(parts), case=condition.case_sensitive, na=False)
            return ~mask if operator == FilterOperator.NOT_LIKE.value else mask

        if not condition.case_sensitive:
            text = text.str.casefold()
            needle = needle.casefold()
        escaped_needle = re.escape(needle)
        if operator == FilterOperator.CONTAINS.value:
            return text.str.contains(escaped_needle, regex=True, na=False)
        if operator == FilterOperator.NOT_CONTAINS.value:
            return ~text.str.contains(escaped_needle, regex=True, na=False)
        if operator == FilterOperator.STARTS_WITH.value:
            return text.str.startswith(needle, na=False)
        if operator == FilterOperator.ENDS_WITH.value:
            return text.str.endswith(needle, na=False)
        raise FilterError(f"Nieobsługiwany operator: {operator}")

    def mask(self, frame: pd.DataFrame, group: FilterGroup | dict[str, Any] | None) -> pd.Series:
        if group is None:
            return pd.Series(True, index=frame.index, dtype=bool)
        group = group if isinstance(group, FilterGroup) else FilterGroup.model_validate(group)
        masks = [self.condition_mask(frame, condition) for condition in group.conditions]
        masks.extend(self.mask(frame, nested) for nested in group.groups)
        if not masks:
            return pd.Series(True, index=frame.index, dtype=bool)
        result = masks[0]
        for child in masks[1:]:
            result = (result & child) if group.combinator == "and" else (result | child)
        result = result.fillna(False)
        return (~result).fillna(False) if group.negated else result

    def apply(self, frame: pd.DataFrame, group: FilterGroup | dict[str, Any] | None) -> pd.DataFrame:
        return frame.loc[self.mask(frame, group)].copy()

    @staticmethod
    def from_rows(rows: list[dict[str, Any]], *, combinator: str = "and") -> FilterGroup:
        conditions: list[FilterCondition] = []
        for row in rows:
            column = str(row.get("column") or "").strip()
            if not column or row.get("enabled", True) is False:
                continue
            conditions.append(
                FilterCondition(
                    column=column,
                    operator=row.get("operator") or FilterOperator.EQ,
                    value=row.get("value"),
                    value_to=row.get("value_to"),
                    case_sensitive=bool(row.get("case_sensitive", False)),
                )
            )
        return FilterGroup(combinator="or" if combinator == "or" else "and", conditions=conditions)

    @staticmethod
    def category_tree(frame: pd.DataFrame, *, max_unique: int = 50, max_values: int = 200) -> list[dict[str, Any]]:
        """Create UI-agnostic tree nodes for categorical selection."""

        nodes: list[dict[str, Any]] = []
        for column in frame.columns:
            series = frame[column]
            unique = int(series.nunique(dropna=True))
            if unique == 0 or unique > max_unique:
                continue
            values = series.dropna().astype(str).value_counts().head(max_values)
            nodes.append(
                {
                    "label": str(column),
                    "value": f"column::{column}",
                    "children": [
                        {"label": f"{value} ({int(count)})", "value": f"value::{column}::{value}"}
                        for value, count in values.items()
                    ],
                }
            )
        return nodes

    def save(
        self,
        name: str,
        group: FilterGroup | None,
        *,
        dataset_id: str,
        description: str = "",
        condition_tree: dict[str, Any] | None = None,
        tree: dict[str, Any] | None = None,
        sql: str = "",
        natural_language: str = "",
    ) -> Path:
        """Persist both the compatibility model and the native tree JSON.

        ``tree`` is retained as a keyword alias for development snapshots that
        already used it. New code should pass ``condition_tree``.
        """

        if not self.paths:
            raise RuntimeError("Aby zapisać filtr, podaj analysis_dir przy tworzeniu FilterEngine.")
        filter_id = safe_id(name, fallback="filter")
        native_tree = condition_tree if isinstance(condition_tree, dict) else tree
        payload: dict[str, Any] = {
            "filter_id": filter_id,
            "name": name,
            "dataset_id": dataset_id,
            "description": description,
            "format": "raqb_condition_tree_v2" if native_tree else "filter_group_v1",
            "definition": (group or FilterGroup()).model_dump(mode="json"),
            "sql": str(sql or ""),
            "natural_language": str(natural_language or ""),
            "updated_at": utc_now(),
        }
        if isinstance(native_tree, dict):
            # Store the explicit name and the old alias for painless migration
            # from interim 2.3.x builds.
            payload["condition_tree"] = native_tree
            payload["tree"] = native_tree
        path = self.paths.filters / f"filter_{filter_id}.json"
        existed = path.exists()
        self.store.write(path, payload)
        emit_domain_event(
            action="update" if existed else "create",
            entity_type="filter",
            entity_id=filter_id,
            payload={
                "name": name,
                "dataset_id": dataset_id,
                "format": payload["format"],
                "has_condition_tree": isinstance(native_tree, dict),
                "sql_length": len(str(sql or "")),
                "natural_language_length": len(str(natural_language or "")),
            },
            source="studio.filters",
        )
        return path

    def list_saved(self, dataset_id: str | None = None) -> list[dict[str, Any]]:
        if not self.paths:
            return []
        rows: list[dict[str, Any]] = []
        for path in sorted(self.paths.filters.glob("filter_*.json")):
            value = self.store.read(path, None)
            if isinstance(value, dict) and (not dataset_id or value.get("dataset_id") == dataset_id):
                rows.append(value)
        return rows

    def load(self, filter_id: str) -> dict[str, Any]:
        """Load one saved filter by its stable identifier."""

        if not self.paths:
            raise RuntimeError("Aby wczytać filtr, podaj analysis_dir przy tworzeniu FilterEngine.")
        normalized = safe_id(filter_id, fallback="filter")
        path = self.paths.filters / f"filter_{normalized}.json"
        value = self.store.read(path, None)
        if not isinstance(value, dict):
            emit(
                "filter.load.failed",
                message=f"Saved filter not found: {filter_id}.",
                level="ERROR",
                source="studio.filters",
                object_type="filter",
                object_id=normalized,
                tag="filter-load",
            )
            raise FileNotFoundError(f"Nie znaleziono filtra: {filter_id}")
        emit(
            "filter.loaded",
            message="The saved filter was loaded.",
            level="SUCCESS",
            source="studio.filters",
            object_type="filter",
            object_id=normalized,
            tag="filter-load",
            payload={"dataset_id": value.get("dataset_id"), "format": value.get("format")},
        )
        return value

    def delete(self, filter_id: str) -> bool:
        """Delete one saved filter without allowing paths outside the workspace."""

        if not self.paths:
            raise RuntimeError("Aby usunąć filtr, podaj analysis_dir przy tworzeniu FilterEngine.")
        normalized = safe_id(filter_id, fallback="filter")
        path = self.paths.filters / f"filter_{normalized}.json"
        if not path.exists():
            return False
        path.unlink()
        emit_domain_event(
            action="delete",
            entity_type="filter",
            entity_id=normalized,
            payload={},
            source="studio.filters",
        )
        return True
