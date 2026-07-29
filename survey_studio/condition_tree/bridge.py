"""Compatibility bridge between RAQB trees and the project's FilterGroup model."""

from __future__ import annotations

import re
from typing import Any

from survey_studio.domain import FilterCondition, FilterGroup, FilterOperator

from .ast import And, Between, Compare, InList, IsNotNull, IsNull, Like, Node, Not, Or
from .raqb import ast_to_tree, tree_to_ast
from .tree import ensure_tree


def _condition_to_ast(condition: FilterCondition) -> Node:
    field = str(condition.column)
    operator = str(condition.operator)
    if operator == FilterOperator.EQ.value:
        return Compare(field, "=", condition.value)
    if operator == FilterOperator.NE.value:
        return Compare(field, "!=", condition.value)
    if operator == FilterOperator.GT.value:
        return Compare(field, ">", condition.value)
    if operator == FilterOperator.GTE.value:
        return Compare(field, ">=", condition.value)
    if operator == FilterOperator.LT.value:
        return Compare(field, "<", condition.value)
    if operator == FilterOperator.LTE.value:
        return Compare(field, "<=", condition.value)
    if operator == FilterOperator.BETWEEN.value:
        return Between(field, condition.value, condition.value_to)
    if operator == getattr(FilterOperator, "NOT_BETWEEN", "not_between"):
        return Not(Between(field, condition.value, condition.value_to))
    if operator == FilterOperator.IN.value:
        values = condition.value if isinstance(condition.value, list) else [condition.value]
        return InList(field, values)
    if operator == FilterOperator.NOT_IN.value:
        values = condition.value if isinstance(condition.value, list) else [condition.value]
        return Not(InList(field, values))
    if operator == FilterOperator.CONTAINS.value:
        return Like(field, f"%{condition.value or ''}%")
    if operator == FilterOperator.NOT_CONTAINS.value:
        return Not(Like(field, f"%{condition.value or ''}%"))
    if operator == FilterOperator.STARTS_WITH.value:
        return Like(field, f"{condition.value or ''}%")
    if operator == FilterOperator.ENDS_WITH.value:
        return Like(field, f"%{condition.value or ''}")
    if operator == getattr(FilterOperator, "LIKE", "like"):
        return Like(field, str(condition.value or ""))
    if operator == getattr(FilterOperator, "NOT_LIKE", "not_like"):
        return Not(Like(field, str(condition.value or "")))
    if operator == FilterOperator.IS_NULL.value:
        return IsNull(field)
    if operator == FilterOperator.NOT_NULL.value:
        return IsNotNull(field)
    raise ValueError(f"Unsupported legacy filter operator: {operator}")


def _group_to_ast(group: FilterGroup) -> Node | None:
    nodes: list[Node] = [_condition_to_ast(condition) for condition in group.conditions]
    nodes.extend(node for child in group.groups if (node := _group_to_ast(child)) is not None)
    if not nodes:
        return None
    node: Node = And(nodes) if group.combinator == "and" else Or(nodes)
    return Not(node) if bool(getattr(group, "negated", False)) else node


def filter_group_to_tree(
    group: FilterGroup | dict[str, Any] | None,
    *,
    field_types: dict[str, str] | None = None,
) -> dict[str, Any]:
    canonical = group if isinstance(group, FilterGroup) else FilterGroup.model_validate(group or {})
    ast = _group_to_ast(canonical)
    from .tree import empty_tree

    return empty_tree() if ast is None else ast_to_tree(ast, field_types=field_types)


def _like_condition(field: str, pattern: str, *, negated: bool = False) -> FilterCondition:
    contains = re.fullmatch(r"%([^%_]*)%", pattern)
    if contains:
        operator = FilterOperator.NOT_CONTAINS if negated else FilterOperator.CONTAINS
        return FilterCondition(column=field, operator=operator, value=contains.group(1))
    starts = re.fullmatch(r"([^%_]+)%", pattern)
    if starts and not negated:
        return FilterCondition(column=field, operator=FilterOperator.STARTS_WITH, value=starts.group(1))
    ends = re.fullmatch(r"%([^%_]+)", pattern)
    if ends and not negated:
        return FilterCondition(column=field, operator=FilterOperator.ENDS_WITH, value=ends.group(1))
    return FilterCondition(
        column=field,
        operator=getattr(FilterOperator, "NOT_LIKE", "not_like") if negated else getattr(FilterOperator, "LIKE", "like"),
        value=pattern,
    )


def _predicate_condition(node: Node, *, negated: bool = False) -> FilterCondition | None:
    if isinstance(node, Compare):
        mapping = {
            "=": FilterOperator.NE if negated else FilterOperator.EQ,
            "!=": FilterOperator.EQ if negated else FilterOperator.NE,
            "<>": FilterOperator.EQ if negated else FilterOperator.NE,
            ">": FilterOperator.LTE if negated else FilterOperator.GT,
            ">=": FilterOperator.LT if negated else FilterOperator.GTE,
            "<": FilterOperator.GTE if negated else FilterOperator.LT,
            "<=": FilterOperator.GT if negated else FilterOperator.LTE,
        }
        return FilterCondition(column=node.field, operator=mapping[node.operator], value=node.value)
    if isinstance(node, Between):
        return FilterCondition(
            column=node.field,
            operator=getattr(FilterOperator, "NOT_BETWEEN", "not_between") if negated else FilterOperator.BETWEEN,
            value=node.low,
            value_to=node.high,
        )
    if isinstance(node, InList):
        return FilterCondition(
            column=node.field,
            operator=FilterOperator.NOT_IN if negated else FilterOperator.IN,
            value=list(node.values),
        )
    if isinstance(node, Like):
        return _like_condition(node.field, node.pattern, negated=negated)
    if isinstance(node, IsNull):
        return FilterCondition(column=node.field, operator=FilterOperator.NOT_NULL if negated else FilterOperator.IS_NULL)
    if isinstance(node, IsNotNull):
        return FilterCondition(column=node.field, operator=FilterOperator.IS_NULL if negated else FilterOperator.NOT_NULL)
    return None


def _ast_to_group(node: Node) -> FilterGroup:
    predicate = _predicate_condition(node)
    if predicate is not None:
        return FilterGroup(conditions=[predicate])
    if isinstance(node, Not):
        inverted = _predicate_condition(node.child, negated=True)
        if inverted is not None:
            return FilterGroup(conditions=[inverted])
        child = _ast_to_group(node.child)
        child.negated = not bool(getattr(child, "negated", False))
        return child
    if isinstance(node, (And, Or)):
        group = FilterGroup(combinator="and" if isinstance(node, And) else "or")
        for child in node.children:
            condition = _predicate_condition(child)
            if condition is not None:
                group.conditions.append(condition)
            elif isinstance(child, Not):
                inverted = _predicate_condition(child.child, negated=True)
                if inverted is not None:
                    group.conditions.append(inverted)
                else:
                    group.groups.append(_ast_to_group(child))
            else:
                group.groups.append(_ast_to_group(child))
        return group
    raise TypeError(f"Unsupported AST node: {type(node).__name__}")


def tree_to_filter_group(tree: Any) -> FilterGroup:
    normalized = ensure_tree(tree)
    if not normalized.get("children1"):
        return FilterGroup()
    return _ast_to_group(tree_to_ast(normalized))


__all__ = ["filter_group_to_tree", "tree_to_filter_group"]
