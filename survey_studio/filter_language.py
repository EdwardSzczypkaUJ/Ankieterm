"""Natural-language projections of the canonical filter tree.

This module never stores a second filter definition.  It only renders the
canonical :class:`FilterGroup` as a stable signature, a readable description,
and table rows used by the Value Explorer.  SQL is generated separately from
that same group by :mod:`survey_studio.filter_sql`.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from core.i18n import _tr
from survey_studio.domain import FilterCondition, FilterGroup, FilterOperator


def group_signature(group: FilterGroup | dict[str, Any] | None) -> str:
    canonical = group if isinstance(group, FilterGroup) else FilterGroup.model_validate(group or {})
    payload = json.dumps(canonical.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _as_values(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    if isinstance(value, str) and ("," in value or "\n" in value):
        return [part.strip() for part in value.replace("\r", "").replace("\n", ",").split(",") if part.strip()]
    return [value]


def _scalar(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return _tr("yes") if value else _tr("no")
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else f"{value:g}"
    if isinstance(value, str):
        return f"„{value.strip()}”"
    return str(value)


def _column_name(column: str, labels: Mapping[str, str] | None) -> str:
    label = str((labels or {}).get(column) or "").strip()
    return label or str(column)


def condition_to_natural(
    condition: FilterCondition | dict[str, Any],
    *,
    column_labels: Mapping[str, str] | None = None,
) -> str:
    condition = condition if isinstance(condition, FilterCondition) else FilterCondition.model_validate(condition)
    column = _column_name(str(condition.column), column_labels)
    operator = str(condition.operator)
    value = _scalar(condition.value)
    value_to = _scalar(condition.value_to)
    values = ", ".join(_scalar(item) for item in _as_values(condition.value))

    templates = {
        FilterOperator.EQ.value: "{column} equals {value}",
        FilterOperator.NE.value: "{column} does not equal {value}",
        FilterOperator.GT.value: "{column} is greater than {value}",
        FilterOperator.GTE.value: "{column} is greater than or equal to {value}",
        FilterOperator.LT.value: "{column} is less than {value}",
        FilterOperator.LTE.value: "{column} is less than or equal to {value}",
        FilterOperator.CONTAINS.value: "{column} contains {value}",
        FilterOperator.NOT_CONTAINS.value: "{column} does not contain {value}",
        FilterOperator.STARTS_WITH.value: "{column} starts with {value}",
        FilterOperator.ENDS_WITH.value: "{column} ends with {value}",
        FilterOperator.IN.value: "{column} is one of: {values}",
        FilterOperator.NOT_IN.value: "{column} is none of: {values}",
        FilterOperator.BETWEEN.value: "{column} is between {value} and {value_to}",
        FilterOperator.NOT_BETWEEN.value: "{column} is not between {value} and {value_to}",
        FilterOperator.LIKE.value: "{column} matches SQL pattern {value}",
        FilterOperator.NOT_LIKE.value: "{column} does not match SQL pattern {value}",
        FilterOperator.IS_NULL.value: "{column} is empty",
        FilterOperator.NOT_NULL.value: "{column} has a value",
    }
    template = templates.get(operator, "{column} uses operator {operator} with value {value}")
    text = _tr(
        template,
        column=column,
        operator=operator,
        value=value,
        value_to=value_to,
        values=values,
    )
    if condition.case_sensitive and operator in {
        FilterOperator.CONTAINS.value,
        FilterOperator.NOT_CONTAINS.value,
        FilterOperator.STARTS_WITH.value,
        FilterOperator.ENDS_WITH.value,
        FilterOperator.LIKE.value,
        FilterOperator.NOT_LIKE.value,
    }:
        text += " " + _tr("(case-sensitive)")
    return text


def group_to_natural(
    group: FilterGroup | dict[str, Any] | None,
    *,
    column_labels: Mapping[str, str] | None = None,
) -> str:
    """Render nested AND/OR semantics without losing parentheses."""

    canonical = group if isinstance(group, FilterGroup) else FilterGroup.model_validate(group or {})
    if canonical.is_empty():
        return _tr("All records (no filter conditions)")

    def render(node: FilterGroup) -> str:
        parts = [condition_to_natural(condition, column_labels=column_labels) for condition in node.conditions]
        parts.extend(f"({render(child)})" for child in node.groups if not child.is_empty())
        if not parts:
            return _tr("All records")
        conjunction = _tr("AND") if node.combinator == "and" else _tr("OR")
        text = f" {conjunction} ".join(parts)
        return _tr("NOT ({description})", description=text) if node.negated else text

    return render(canonical)


def _condition_value(condition: FilterCondition) -> str:
    operator = str(condition.operator)
    if operator in {FilterOperator.IS_NULL.value, FilterOperator.NOT_NULL.value}:
        return "—"
    if operator in {FilterOperator.IN.value, FilterOperator.NOT_IN.value}:
        return ", ".join(_scalar(value) for value in _as_values(condition.value))
    if operator in {FilterOperator.BETWEEN.value, FilterOperator.NOT_BETWEEN.value}:
        return f"{_scalar(condition.value)} – {_scalar(condition.value_to)}"
    return _scalar(condition.value)


def iter_condition_rows(
    group: FilterGroup | dict[str, Any] | None,
    *,
    column_labels: Mapping[str, str] | None = None,
) -> Iterator[dict[str, Any]]:
    """Yield a flat audit table while retaining each condition's group path."""

    canonical = group if isinstance(group, FilterGroup) else FilterGroup.model_validate(group or {})

    def walk(node: FilterGroup, path: tuple[int, ...]) -> Iterator[dict[str, Any]]:
        group_label = _tr("Main group") if not path else _tr(
            "Group {path}", path=".".join(str(index + 1) for index in path)
        )
        for condition in node.conditions:
            yield {
                _tr("Group"): group_label,
                _tr("Join"): _tr("AND") if node.combinator == "and" else _tr("OR"),
                _tr("Column"): _column_name(str(condition.column), column_labels),
                _tr("Operator"): str(condition.operator),
                _tr("Value"): _condition_value(condition),
                _tr("Natural-language description"): condition_to_natural(
                    condition, column_labels=column_labels
                ),
            }
        for index, child in enumerate(node.groups):
            yield from walk(child, (*path, index))

    yield from walk(canonical, ())


__all__ = [
    "condition_to_natural",
    "group_signature",
    "group_to_natural",
    "iter_condition_rows",
]
