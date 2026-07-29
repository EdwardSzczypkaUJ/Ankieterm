"""RAQB JSON ⇄ AST conversion from the supplied rich-tree package."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from .ast import And, Between, Compare, InList, IsNotNull, IsNull, Like, Node, Not, Or
from .tree import empty_tree, ensure_tree, new_rule, plain_value

_COMPARISON_OPERATORS = {
    "equal": "=",
    "equals": "=",
    "select_equals": "=",
    "multiselect_equals": "=",
    "=": "=",
    "==": "=",
    "not_equal": "!=",
    "select_not_equals": "!=",
    "multiselect_not_equals": "!=",
    "!=": "!=",
    "<>": "!=",
    "less": "<",
    "lt": "<",
    "<": "<",
    "less_or_equal": "<=",
    "lte": "<=",
    "<=": "<=",
    "greater": ">",
    "gt": ">",
    ">": ">",
    "greater_or_equal": ">=",
    "gte": ">=",
    ">=": ">=",
}


def _values(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [plain_value(item) for item in value]
    return [plain_value(value)]


def tree_to_ast(tree: Mapping[str, Any]) -> Node:
    normalized = ensure_tree(tree)

    def walk(node: Mapping[str, Any]) -> Node:
        node_type = str(node.get("type") or "")
        if node_type == "group":
            properties = node.get("properties") if isinstance(node.get("properties"), Mapping) else {}
            conjunction = str(properties.get("conjunction") or "AND").upper()
            children_map = node.get("children1") if isinstance(node.get("children1"), Mapping) else {}
            children = [walk(child) for child in children_map.values() if isinstance(child, Mapping)]
            if not children:
                raise ValueError("An empty condition group has no AST expression.")
            result: Node = And(children) if conjunction == "AND" else Or(children)
            return Not(result) if bool(properties.get("not", False)) else result

        if node_type != "rule":
            raise ValueError(f"Unsupported condition-tree node type: {node_type!r}")
        properties = node.get("properties") if isinstance(node.get("properties"), Mapping) else {}
        field = str(properties.get("field") or "")
        if not field:
            raise ValueError("A condition rule has no field.")
        operator = str(properties.get("operator") or "").lower()
        value = properties.get("value")
        values = _values(value)

        if operator in _COMPARISON_OPERATORS:
            scalar = values[0] if values else None
            return Compare(field, _COMPARISON_OPERATORS[operator], scalar)
        if operator in {"between", "range_between"}:
            if len(values) < 2:
                raise ValueError(f"Operator {operator} requires two values.")
            return Between(field, values[0], values[1])
        if operator in {"not_between", "range_not_between"}:
            if len(values) < 2:
                raise ValueError(f"Operator {operator} requires two values.")
            return Not(Between(field, values[0], values[1]))
        if operator in {"in", "select_any_in", "multiselect_contains"}:
            if not values:
                raise ValueError(f"Operator {operator} requires at least one value.")
            return InList(field, values)
        if operator in {"not_in", "select_not_any_in", "multiselect_not_contains"}:
            if not values:
                raise ValueError(f"Operator {operator} requires at least one value.")
            return Not(InList(field, values))
        if operator == "contains":
            return Like(field, f"%{values[0] if values else ''}%")
        if operator == "not_contains":
            return Not(Like(field, f"%{values[0] if values else ''}%"))
        if operator == "starts_with":
            return Like(field, f"{values[0] if values else ''}%")
        if operator == "ends_with":
            return Like(field, f"%{values[0] if values else ''}")
        if operator == "like":
            return Like(field, str(values[0] if values else ""))
        if operator == "not_like":
            return Not(Like(field, str(values[0] if values else "")))
        if operator == "is_null":
            return IsNull(field)
        if operator == "is_not_null":
            return IsNotNull(field)
        if operator == "is_empty":
            return Compare(field, "=", "")
        if operator == "is_not_empty":
            return Compare(field, "!=", "")
        raise ValueError(f"Unsupported condition-tree operator: {operator}")

    return walk(normalized)


def _pattern_operator(pattern: str) -> tuple[str, Any]:
    contains = re.fullmatch(r"%([^%_]*)%", pattern)
    if contains:
        return "contains", contains.group(1)
    starts = re.fullmatch(r"([^%_]+)%", pattern)
    if starts:
        return "starts_with", starts.group(1)
    ends = re.fullmatch(r"%([^%_]+)", pattern)
    if ends:
        return "ends_with", ends.group(1)
    return "like", pattern


def ast_to_tree(ast: Node, *, field_types: Mapping[str, str] | None = None) -> dict[str, Any]:
    def group(conjunction: str, children: list[dict[str, Any]], *, negated: bool = False) -> dict[str, Any]:
        result = empty_tree(conjunction=conjunction)
        result["properties"]["not"] = negated
        result["children1"] = {child["id"]: child for child in children}
        return result

    def rule(field: str, operator: str, value: Any = None) -> dict[str, Any]:
        return new_rule(field, operator, value)

    def walk(node: Node) -> dict[str, Any]:
        if isinstance(node, And):
            return group("AND", [walk(child) for child in node.children])
        if isinstance(node, Or):
            return group("OR", [walk(child) for child in node.children])
        if isinstance(node, Not):
            # Preserve NOT explicitly, exactly as in the user's RAQB builder.
            return group("AND", [walk(node.child)], negated=True)
        if isinstance(node, Between):
            return rule(node.field, "between", [plain_value(node.low), plain_value(node.high)])
        if isinstance(node, InList):
            values = [plain_value(value) for value in node.values]
            field_type = str((field_types or {}).get(node.field) or "")
            if field_types is None or field_type == "select":
                return rule(node.field, "select_any_in", values)
            # Number, datetime, boolean and free-text fields do not expose the
            # select-only operator in the RAQB component.  Represent IN as an
            # editable OR group of equality rules without losing semantics.
            if len(values) == 1:
                return rule(node.field, "equal", values[0])
            return group("OR", [rule(node.field, "equal", value) for value in values])
        if isinstance(node, Like):
            operator, value = _pattern_operator(node.pattern)
            return rule(node.field, operator, value)
        if isinstance(node, Compare):
            field_type = str((field_types or {}).get(node.field) or "")
            mapping = {
                "=": "select_equals" if field_type == "select" else "equal",
                "==": "select_equals" if field_type == "select" else "equal",
                "!=": "select_not_equals" if field_type == "select" else "not_equal",
                "<>": "select_not_equals" if field_type == "select" else "not_equal",
                "<": "less",
                "<=": "less_or_equal",
                ">": "greater",
                ">=": "greater_or_equal",
            }
            return rule(node.field, mapping[node.operator], plain_value(node.value))
        if isinstance(node, IsNull):
            return rule(node.field, "is_null", None)
        if isinstance(node, IsNotNull):
            return rule(node.field, "is_not_null", None)
        raise TypeError(f"Unsupported AST node: {type(node).__name__}")

    root = walk(ast)
    return root if root.get("type") == "group" else group("AND", [root])


__all__ = ["ast_to_tree", "tree_to_ast"]
