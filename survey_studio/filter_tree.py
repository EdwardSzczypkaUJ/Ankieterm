"""Mutable UI representation helpers for the canonical filter tree."""

from __future__ import annotations

from copy import deepcopy
from typing import Any
from uuid import uuid4

from .domain import FilterCondition, FilterGroup, FilterOperator


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:10]}"


def new_condition(
    column: str = "",
    *,
    operator: str | FilterOperator = FilterOperator.EQ,
    value: Any = None,
    value_to: Any = None,
    case_sensitive: bool = False,
) -> dict[str, Any]:
    return {
        "_id": _id("c"),
        "enabled": True,
        "column": str(column or ""),
        "operator": str(operator),
        "value": value,
        "value_to": value_to,
        "case_sensitive": bool(case_sensitive),
    }


def new_group(
    *,
    combinator: str = "and",
    with_condition: bool = False,
    first_column: str = "",
) -> dict[str, Any]:
    return {
        "_id": _id("g"),
        "combinator": "or" if str(combinator).lower() == "or" else "and",
        "negated": False,
        "conditions": [new_condition(first_column)] if with_condition else [],
        "groups": [],
    }


def _condition_to_ui(condition: FilterCondition | dict[str, Any]) -> dict[str, Any]:
    condition = condition if isinstance(condition, FilterCondition) else FilterCondition.model_validate(condition)
    return new_condition(
        condition.column,
        operator=str(condition.operator),
        value=deepcopy(condition.value),
        value_to=deepcopy(condition.value_to),
        case_sensitive=condition.case_sensitive,
    )


def ui_tree_from_group(group: FilterGroup | dict[str, Any] | None) -> dict[str, Any]:
    if group is None:
        return new_group()
    group = group if isinstance(group, FilterGroup) else FilterGroup.model_validate(group)
    result = new_group(combinator=group.combinator)
    result["negated"] = bool(group.negated)
    result["conditions"] = [_condition_to_ui(condition) for condition in group.conditions]
    result["groups"] = [ui_tree_from_group(child) for child in group.groups]
    return result


def _normalize_ui_condition(value: Any) -> dict[str, Any]:
    source = value if isinstance(value, dict) else {}
    row = new_condition(
        str(source.get("column") or ""),
        operator=source.get("operator") or FilterOperator.EQ,
        value=deepcopy(source.get("value")),
        value_to=deepcopy(source.get("value_to")),
        case_sensitive=bool(source.get("case_sensitive", False)),
    )
    row["_id"] = str(source.get("_id") or row["_id"])
    row["enabled"] = bool(source.get("enabled", True))
    return row


def _normalize_ui_group(value: Any) -> dict[str, Any]:
    source = value if isinstance(value, dict) else {}
    group = new_group(combinator=str(source.get("combinator") or "and"))
    group["_id"] = str(source.get("_id") or group["_id"])
    group["negated"] = bool(source.get("negated", False))
    group["conditions"] = [
        _normalize_ui_condition(row)
        for row in (source.get("conditions", []) or [])
        if isinstance(row, dict)
    ]
    group["groups"] = [
        _normalize_ui_group(child)
        for child in (source.get("groups", []) or [])
        if isinstance(child, dict)
    ]
    return group


def clone_ui_tree(tree: dict[str, Any]) -> dict[str, Any]:
    """Deep-copy a tree and assign fresh IDs so Streamlit widgets reset safely."""

    return ui_tree_from_group(group_from_ui_tree(tree))


def group_from_ui_tree(tree: dict[str, Any] | None) -> FilterGroup:
    if not isinstance(tree, dict):
        return FilterGroup()
    conditions: list[FilterCondition] = []
    for row in tree.get("conditions", []) or []:
        if not isinstance(row, dict) or row.get("enabled", True) is False:
            continue
        column = str(row.get("column") or "").strip()
        if not column:
            continue
        conditions.append(
            FilterCondition(
                column=column,
                operator=row.get("operator") or FilterOperator.EQ,
                value=deepcopy(row.get("value")),
                value_to=deepcopy(row.get("value_to")),
                case_sensitive=bool(row.get("case_sensitive", False)),
            )
        )
    groups = [group_from_ui_tree(child) for child in tree.get("groups", []) or [] if isinstance(child, dict)]
    # Empty nested groups have no effect and only clutter saved definitions.
    groups = [group for group in groups if not group.is_empty()]
    return FilterGroup(
        combinator="or" if str(tree.get("combinator") or "and").lower() == "or" else "and",
        negated=bool(tree.get("negated", False)),
        conditions=conditions,
        groups=groups,
    )


def tree_counts(tree: dict[str, Any] | None) -> tuple[int, int, int]:
    """Return ``(conditions, groups, max_depth)`` for a UI tree."""

    if not isinstance(tree, dict):
        return 0, 0, 0
    condition_count = sum(
        1 for row in tree.get("conditions", []) or [] if isinstance(row, dict) and row.get("enabled", True)
    )
    group_count = 1
    child_depth = 0
    for child in tree.get("groups", []) or []:
        c_conditions, c_groups, c_depth = tree_counts(child)
        condition_count += c_conditions
        group_count += c_groups
        child_depth = max(child_depth, c_depth)
    return condition_count, group_count, 1 + child_depth


def ensure_ui_tree(value: Any, *, first_column: str = "") -> dict[str, Any]:
    """Return a valid UI tree while preserving stable widget IDs.

    Imported canonical definitions receive fresh IDs.  A tree already living in
    Streamlit session state keeps its IDs across reruns; this is required for
    widget state and prevents controls from visually resetting on every render.
    """

    try:
        if isinstance(value, FilterGroup):
            return ui_tree_from_group(value)
        if isinstance(value, dict) and "_id" in value:
            return _normalize_ui_group(value)
        if isinstance(value, dict):
            return ui_tree_from_group(FilterGroup.model_validate(value))
    except Exception:
        pass
    return new_group(with_condition=bool(first_column), first_column=first_column)


__all__ = [
    "clone_ui_tree",
    "ensure_ui_tree",
    "group_from_ui_tree",
    "new_condition",
    "new_group",
    "tree_counts",
    "ui_tree_from_group",
]
