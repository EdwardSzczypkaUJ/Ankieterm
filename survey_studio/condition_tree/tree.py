"""RAQB tree utilities shared by every filter input method."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Mapping
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pandas as pd

_RANGE_OPERATORS = {"between", "not_between", "range_between", "range_not_between"}
_MULTI_VALUE_OPERATORS = {
    "in",
    "not_in",
    "select_any_in",
    "select_not_any_in",
    "multiselect_contains",
    "multiselect_not_contains",
    "multiselect_equals",
    "multiselect_not_equals",
}
_VALUELESS_OPERATORS = {"is_null", "is_not_null", "is_empty", "is_not_empty"}


def _id(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:12]}"


def plain_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime, pd.Timestamp)):
        return value.isoformat()
    if hasattr(value, "item"):
        try:
            return plain_value(value.item())
        except Exception:
            pass
    if isinstance(value, tuple):
        return [plain_value(item) for item in value]
    if isinstance(value, list):
        return [plain_value(item) for item in value]
    if isinstance(value, set):
        return [plain_value(item) for item in sorted(value, key=str)]
    if isinstance(value, Mapping):
        return {str(key): plain_value(item) for key, item in value.items()}
    try:
        if pd.isna(value):
            return None
    except Exception:
        pass
    return str(value)


def empty_tree(*, conjunction: str = "AND") -> dict[str, Any]:
    group_id = _id("g")
    return {
        "type": "group",
        "id": group_id,
        "children1": {},
        "properties": {"conjunction": "OR" if str(conjunction).upper() == "OR" else "AND", "not": False},
    }


def new_rule(field: str, operator: str, value: Any = None) -> dict[str, Any]:
    rule_id = _id("r")
    return {
        "type": "rule",
        "id": rule_id,
        "properties": {
            "field": str(field or ""),
            "operator": str(operator or "equal"),
            "value": plain_value(value),
        },
    }


def _normalize_rule(source: Mapping[str, Any]) -> dict[str, Any]:
    properties = source.get("properties") if isinstance(source.get("properties"), Mapping) else {}
    operator = str(properties.get("operator") or "equal")
    value = _canonical_rule_value(operator, properties.get("value"))
    rule = new_rule(
        str(properties.get("field") or ""),
        operator,
        value,
    )
    rule["id"] = str(source.get("id") or rule["id"])
    # Preserve component metadata such as valueSrc/valueType when it exists.
    rule["properties"].update(
        {
            str(key): plain_value(value)
            for key, value in properties.items()
            if key not in {"field", "operator", "value"}
        }
    )
    return rule


def _canonical_rule_value(operator: str, value: Any) -> Any:
    """Collapse RAQB operand arrays to the project's stable value shape."""

    normalized_operator = str(operator or "").lower()
    if normalized_operator in _VALUELESS_OPERATORS:
        return None

    values = list(value) if isinstance(value, (list, tuple, set)) else [value]
    if len(values) == 1 and isinstance(values[0], (list, tuple, set)):
        nested = list(values[0])
    else:
        nested = values

    if normalized_operator in _RANGE_OPERATORS:
        return [plain_value(item) for item in nested[:2]]
    if normalized_operator in _MULTI_VALUE_OPERATORS:
        return [plain_value(item) for item in nested if item is not None]
    if not values or values[0] is None:
        return None
    return plain_value(values[0])


def _normalize_group(source: Mapping[str, Any]) -> dict[str, Any]:
    properties = source.get("properties") if isinstance(source.get("properties"), Mapping) else {}
    result = empty_tree(conjunction=str(properties.get("conjunction") or "AND"))
    result["id"] = str(source.get("id") or result["id"])
    result["properties"]["not"] = bool(properties.get("not", False))
    result["properties"].update(
        {
            str(key): plain_value(value)
            for key, value in properties.items()
            if key not in {"conjunction", "not"}
        }
    )
    # The browser-side ``streamlit-condition-tree`` component deliberately
    # sends a wire representation without node IDs and renames ``children1``
    # to a positional ``children`` list.  Both forms describe the same RAQB
    # tree.  Earlier releases accepted only ``children1``; consequently the
    # first callback from the real React component was normalized to an empty
    # filter and could immediately overwrite a filter created from NL or SQL.
    children = source.get("children1")
    if children is None:
        children = source.get("children")
    iterable = children.values() if isinstance(children, Mapping) else children if isinstance(children, list) else []
    normalized: dict[str, dict[str, Any]] = {}
    for child in iterable:
        if not isinstance(child, Mapping):
            continue
        node_type = str(child.get("type") or "")
        if node_type == "group":
            node = _normalize_group(child)
        elif node_type == "rule":
            node = _normalize_rule(child)
        else:
            continue
        normalized[str(node["id"])] = node
    result["children1"] = normalized
    return result


def is_raqb_tree(value: Any) -> bool:
    """Recognize both canonical and component-wire RAQB group documents."""

    return (
        isinstance(value, Mapping)
        and value.get("type") == "group"
        and ("children1" in value or "children" in value)
    )


def ensure_tree(value: Any) -> dict[str, Any]:
    """Return a canonical RAQB root or reject a non-native document.

    Ankieterm Block Platform 3.3 intentionally does not migrate FilterGroup or
    historical visual-tree payloads.  Callers must submit the canonical tree
    persisted by the native filter editor.
    """

    if value is None or value == {}:
        return empty_tree()
    if not is_raqb_tree(value):
        raise TypeError("Expected a canonical RAQB Condition Tree document.")
    return _normalize_group(value)


def clone_tree(tree: Any, *, fresh_ids: bool = False) -> dict[str, Any]:
    normalized = ensure_tree(tree)
    if not fresh_ids:
        return deepcopy(normalized)

    def walk(node: dict[str, Any]) -> dict[str, Any]:
        copied = deepcopy(node)
        copied["id"] = _id("g" if copied.get("type") == "group" else "r")
        if copied.get("type") == "group":
            children: dict[str, dict[str, Any]] = {}
            for child in copied.get("children1", {}).values():
                child_copy = walk(child)
                children[str(child_copy["id"])] = child_copy
            copied["children1"] = children
        return copied

    return walk(normalized)


def tree_to_component_wire(
    tree: Any,
    *,
    field_types: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Serialize canonical RAQB JSON for ``streamlit-condition-tree``.

    The third-party frontend does not accept the canonical Python-side
    ``children1`` mapping directly.  Its ``formatTree`` function expects an
    ID-less ``children`` list, then generates browser-side UUIDs and converts
    that list to RAQB's immutable representation.  Passing ``children1``
    caused every externally generated tree (NL, SQL, Value Explorer) to mount
    as an empty group and clear the active selection a moment later.
    """

    normalized = ensure_tree(tree)

    types = {str(field): str(kind or "text") for field, kind in (field_types or {}).items()}

    def walk(node: Mapping[str, Any]) -> dict[str, Any]:
        output = {
            str(key): deepcopy(value)
            for key, value in node.items()
            if key not in {"id", "children", "children1"}
        }
        if node.get("type") == "group":
            children = node.get("children1") if isinstance(node.get("children1"), Mapping) else {}
            output["children"] = [walk(child) for child in children.values() if isinstance(child, Mapping)]
        elif node.get("type") == "rule":
            properties = output.get("properties") if isinstance(output.get("properties"), dict) else {}
            field = str(properties.get("field") or "")
            operator = str(properties.get("operator") or "equal").lower()
            canonical_value = _canonical_rule_value(operator, properties.get("value"))
            base_type = types.get(field) or "text"

            if operator in _VALUELESS_OPERATORS:
                values: list[Any] = []
                value_types: list[str] = []
            elif operator in _RANGE_OPERATORS:
                values = list(canonical_value or [])[:2]
                value_types = [base_type] * len(values)
            elif operator in _MULTI_VALUE_OPERATORS:
                selected_values = list(canonical_value or [])
                # RAQB models an IN/multiselect operand as one value whose
                # payload is the selected list.
                values = [selected_values]
                value_types = ["multiselect"]
            else:
                values = [canonical_value]
                value_types = [base_type]

            properties["value"] = values
            properties["valueSrc"] = ["value"] * len(values)
            properties["valueType"] = value_types
            output["properties"] = properties
        return output

    return walk(normalized)


def _semantic_node(node: Mapping[str, Any]) -> dict[str, Any]:
    if node.get("type") == "rule":
        properties = node.get("properties") if isinstance(node.get("properties"), Mapping) else {}
        return {
            "type": "rule",
            "field": str(properties.get("field") or ""),
            "operator": str(properties.get("operator") or ""),
            "value": plain_value(properties.get("value")),
        }
    properties = node.get("properties") if isinstance(node.get("properties"), Mapping) else {}
    children = node.get("children1") if isinstance(node.get("children1"), Mapping) else {}
    return {
        "type": "group",
        "conjunction": "OR" if str(properties.get("conjunction") or "AND").upper() == "OR" else "AND",
        "not": bool(properties.get("not", False)),
        "children": [_semantic_node(child) for child in children.values()],
    }


def tree_signature(tree: Any) -> str:
    payload = json.dumps(_semantic_node(ensure_tree(tree)), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def tree_counts(tree: Any) -> tuple[int, int, int]:
    root = ensure_tree(tree)

    def walk(node: Mapping[str, Any], depth: int) -> tuple[int, int, int]:
        rules = 0
        groups = 1
        maximum = depth
        children = node.get("children1") if isinstance(node.get("children1"), Mapping) else {}
        for child in children.values():
            if child.get("type") == "rule":
                rules += 1
            elif child.get("type") == "group":
                child_rules, child_groups, child_depth = walk(child, depth + 1)
                rules += child_rules
                groups += child_groups
                maximum = max(maximum, child_depth)
        return rules, groups, maximum

    return walk(root, 1)


def iter_groups(tree: Any) -> Iterator[tuple[str, str, tuple[int, ...], dict[str, Any]]]:
    # Do not normalize an already-canonical mutable tree here.  Callers such
    # as ``add_rule`` need the yielded group object to belong to the same
    # document they are mutating, not to a defensive copy.
    root = tree if isinstance(tree, dict) and is_raqb_tree(tree) else ensure_tree(tree)

    def walk(node: dict[str, Any], path: tuple[int, ...]) -> Iterator[tuple[str, str, tuple[int, ...], dict[str, Any]]]:
        label = "root" if not path else ".".join(str(index + 1) for index in path)
        yield str(node.get("id") or "root"), label, path, node
        child_groups = [
            child
            for child in node.get("children1", {}).values()
            if isinstance(child, dict) and child.get("type") == "group"
        ]
        for index, child in enumerate(child_groups):
            yield from walk(child, (*path, index))

    yield from walk(root, ())


def find_group(tree: dict[str, Any], group_id: str | None) -> dict[str, Any]:
    root = tree if is_raqb_tree(tree) else ensure_tree(tree)
    target = str(group_id or root.get("id") or "")
    for current_id, _label, _path, node in iter_groups(root):
        if current_id == target:
            return node
    return root


def add_rule(
    tree: Any,
    *,
    field: str,
    operator: str,
    value: Any = None,
    target_group_id: str | None = None,
) -> dict[str, Any]:
    result = clone_tree(tree)
    target = find_group(result, target_group_id)
    rule = new_rule(field, operator, value)
    target.setdefault("children1", {})[rule["id"]] = rule
    return result


def add_group(
    tree: Any,
    *,
    conjunction: str = "AND",
    negated: bool = False,
    target_group_id: str | None = None,
    children: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Append an editable nested group to the selected RAQB group."""

    result = clone_tree(tree)
    target = find_group(result, target_group_id)
    group = empty_tree(conjunction=conjunction)
    group["properties"]["not"] = bool(negated)
    group["children1"] = {str(child["id"]): child for child in (children or [])}
    target.setdefault("children1", {})[group["id"]] = group
    return result


def add_value_selection(
    tree: Any,
    *,
    field: str,
    values: list[Any],
    negated: bool = False,
    target_group_id: str | None = None,
    field_type: str = "select",
) -> dict[str, Any]:
    """Add one Value Explorer selection without reducing tree semantics.

    Select fields use the component's native multi-value operators.  For text,
    numeric and datetime fields, multiple values become an editable OR group of
    equality rules; NOT IN is represented as a negated OR group.
    """

    normalized_values = [plain_value(value) for value in values]
    if not normalized_values:
        raise ValueError("At least one value is required.")
    if len(normalized_values) == 1:
        is_select = str(field_type) == "select"
        if is_select:
            operator = "select_not_equals" if negated else "select_equals"
        else:
            operator = "not_equal" if negated else "equal"
        return add_rule(
            tree,
            field=field,
            operator=operator,
            value=normalized_values[0],
            target_group_id=target_group_id,
        )
    if str(field_type) == "select":
        return add_rule(
            tree,
            field=field,
            operator="select_not_any_in" if negated else "select_any_in",
            value=normalized_values,
            target_group_id=target_group_id,
        )
    children = [new_rule(field, "equal", value) for value in normalized_values]
    return add_group(
        tree,
        conjunction="OR",
        negated=negated,
        target_group_id=target_group_id,
        children=children,
    )



def remap_tree_fields(
    tree: Any,
    aliases: Mapping[str, str] | None,
    *,
    valid_fields: set[str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Translate historical/raw field names to current logical columns.

    Node ids, grouping, negation and operator metadata are preserved.  Unknown
    fields are left unchanged and reported instead of being silently removed.
    """

    result = clone_tree(tree)
    aliases = {str(key): str(value) for key, value in (aliases or {}).items() if key and value}
    normalized_aliases = {_normalize_field_name(key): value for key, value in aliases.items()}
    valid = {str(value) for value in (valid_fields or set())}
    changes: list[dict[str, str]] = []

    def resolve(field: str) -> str | None:
        if field in valid:
            return field
        if field in aliases:
            return aliases[field]
        return normalized_aliases.get(_normalize_field_name(field))

    def walk(node: dict[str, Any]) -> None:
        if node.get("type") == "rule":
            properties = node.get("properties") if isinstance(node.get("properties"), dict) else {}
            old = str(properties.get("field") or "")
            new = resolve(old)
            if new and new != old:
                properties["field"] = new
                changes.append({"old": old, "new": new})
            elif valid and old and old not in valid:
                changes.append({"old": old, "new": "", "status": "unresolved"})
            return
        children = node.get("children1") if isinstance(node.get("children1"), dict) else {}
        for child in children.values():
            if isinstance(child, dict):
                walk(child)

    walk(result)
    return result, changes


def _normalize_field_name(value: Any) -> str:
    return "".join(character for character in str(value or "").casefold() if character.isalnum())

def condition_fields(tree: Any) -> set[str]:
    output: set[str] = set()

    def walk(node: Mapping[str, Any]) -> None:
        if node.get("type") == "rule":
            props = node.get("properties") if isinstance(node.get("properties"), Mapping) else {}
            field = str(props.get("field") or "")
            if field:
                output.add(field)
            return
        children = node.get("children1") if isinstance(node.get("children1"), Mapping) else {}
        for child in children.values():
            if isinstance(child, Mapping):
                walk(child)

    walk(ensure_tree(tree))
    return output


def first_rule(tree: Any, *, allowed_operators: set[str] | None = None) -> tuple[str, dict[str, Any]] | None:
    root = ensure_tree(tree)

    def walk(node: Mapping[str, Any]) -> tuple[str, dict[str, Any]] | None:
        children = node.get("children1") if isinstance(node.get("children1"), Mapping) else {}
        for child in children.values():
            if child.get("type") == "rule":
                props = dict(child.get("properties") or {})
                operator = str(props.get("operator") or "")
                if allowed_operators is None or operator in allowed_operators:
                    return str(node.get("id") or root["id"]), props
            elif child.get("type") == "group":
                found = walk(child)
                if found:
                    return found
        return None

    return walk(root)


__all__ = [
    "add_group",
    "add_rule",
    "add_value_selection",
    "clone_tree",
    "condition_fields",
    "empty_tree",
    "ensure_tree",
    "find_group",
    "first_rule",
    "is_raqb_tree",
    "iter_groups",
    "new_rule",
    "plain_value",
    "remap_tree_fields",
    "tree_counts",
    "tree_signature",
]
