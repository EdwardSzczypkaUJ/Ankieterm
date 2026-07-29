"""Natural-language projection of the lossless RAQB condition tree."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from core.i18n import _tr

from .tree import ensure_tree, plain_value


def _scalar(value: Any) -> str:
    value = plain_value(value)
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
        return f"„{value}”"
    return str(value)


def _values(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def _rule_to_natural(rule: Mapping[str, Any], labels: Mapping[str, str]) -> str:
    properties = rule.get("properties") if isinstance(rule.get("properties"), Mapping) else {}
    field = str(properties.get("field") or "")
    column = str(labels.get(field) or field)
    operator = str(properties.get("operator") or "").lower()
    raw_value = properties.get("value")
    values = _values(raw_value)
    first = _scalar(values[0]) if values else "NULL"
    second = _scalar(values[1]) if len(values) > 1 else "NULL"
    joined = ", ".join(_scalar(value) for value in values)

    templates = {
        "equal": "{column} equals {value}",
        "equals": "{column} equals {value}",
        "select_equals": "{column} equals {value}",
        "multiselect_equals": "{column} equals {values}",
        "not_equal": "{column} does not equal {value}",
        "select_not_equals": "{column} does not equal {value}",
        "multiselect_not_equals": "{column} does not equal {values}",
        "less": "{column} is less than {value}",
        "lt": "{column} is less than {value}",
        "less_or_equal": "{column} is less than or equal to {value}",
        "lte": "{column} is less than or equal to {value}",
        "greater": "{column} is greater than {value}",
        "gt": "{column} is greater than {value}",
        "greater_or_equal": "{column} is greater than or equal to {value}",
        "gte": "{column} is greater than or equal to {value}",
        "between": "{column} is between {value} and {value_to}",
        "range_between": "{column} is between {value} and {value_to}",
        "not_between": "{column} is not between {value} and {value_to}",
        "range_not_between": "{column} is not between {value} and {value_to}",
        "in": "{column} is one of: {values}",
        "select_any_in": "{column} is one of: {values}",
        "select_not_any_in": "{column} is none of: {values}",
        "multiselect_contains": "{column} contains all selected values: {values}",
        "multiselect_not_contains": "{column} does not contain all selected values: {values}",
        "contains": "{column} contains {value}",
        "not_contains": "{column} does not contain {value}",
        "starts_with": "{column} starts with {value}",
        "ends_with": "{column} ends with {value}",
        "like": "{column} matches SQL pattern {value}",
        "not_like": "{column} does not match SQL pattern {value}",
        "is_null": "{column} is empty",
        "is_not_null": "{column} has a value",
        "is_empty": "{column} is an empty text",
        "is_not_empty": "{column} is not an empty text",
    }
    template = templates.get(operator, "{column} uses operator {operator} with value {value}")
    return _tr(
        template,
        column=column,
        operator=operator,
        value=first,
        value_to=second,
        values=joined,
    )


def tree_to_natural(
    tree: Any,
    *,
    column_labels: Mapping[str, str] | None = None,
) -> str:
    """Describe all nested AND/OR/NOT semantics without flattening the tree."""

    root = ensure_tree(tree)
    labels = {str(key): str(value) for key, value in (column_labels or {}).items() if value}

    def render(node: Mapping[str, Any]) -> str:
        if node.get("type") == "rule":
            return _rule_to_natural(node, labels)
        properties = node.get("properties") if isinstance(node.get("properties"), Mapping) else {}
        children = node.get("children1") if isinstance(node.get("children1"), Mapping) else {}
        parts = [render(child) for child in children.values() if isinstance(child, Mapping)]
        if not parts:
            text = _tr("All records")
        else:
            conjunction = _tr("AND") if str(properties.get("conjunction") or "AND").upper() == "AND" else _tr("OR")
            text = f" {conjunction} ".join(
                part if child.get("type") == "rule" else f"({part})"
                for part, child in zip(
                    parts,
                    [child for child in children.values() if isinstance(child, Mapping)],
                    strict=True,
                )
            )
        if bool(properties.get("not", False)):
            return _tr("NOT ({description})", description=text)
        return text

    if not root.get("children1"):
        return _tr("All records (no filter conditions)")
    return render(root)


__all__ = ["tree_to_natural"]
