"""Canonical Condition Tree services shared by editors and the runtime.

The RAQB document is the sole persisted filter representation.  Pure tree,
SQL, natural-language and DataFrame evaluation services are importable without
Streamlit.  The browser component is loaded lazily only by the interactive
editor, so project execution remains a UI-independent service.
"""

from __future__ import annotations

from typing import Any

from .bridge import filter_group_to_tree, tree_to_filter_group
from .codec import (
    ConditionTreeError,
    UnsupportedConditionTreeError,
    ast_to_sql,
    extract_where_clause,
    normalize_sql_identifiers,
    quote_identifier,
    sql_literal,
    sql_to_tree,
    tree_to_mask,
    tree_to_select,
    tree_to_sql,
)
from .natural import tree_to_natural
from .raqb import ast_to_tree, tree_to_ast
from .tree import (
    add_group,
    add_rule,
    add_value_selection,
    clone_tree,
    condition_fields,
    empty_tree,
    ensure_tree,
    find_group,
    first_rule,
    is_raqb_tree,
    iter_groups,
    new_rule,
    plain_value,
    remap_tree_fields,
    tree_counts,
    tree_signature,
    tree_to_component_wire,
)

_COMPONENT_EXPORTS = {
    "ConditionTreeComponent",
    "build_component_config",
    "component_available",
    "staged_component_available",
}


def __getattr__(name: str) -> Any:
    """Load the Streamlit component only when an interactive editor asks for it."""

    if name in _COMPONENT_EXPORTS:
        from . import component

        return getattr(component, name)
    raise AttributeError(name)


__all__ = [
    "add_group",
    "add_rule",
    "add_value_selection",
    "ast_to_sql",
    "ast_to_tree",
    "build_component_config",
    "clone_tree",
    "component_available",
    "condition_fields",
    "ConditionTreeComponent",
    "ConditionTreeError",
    "empty_tree",
    "ensure_tree",
    "extract_where_clause",
    "filter_group_to_tree",
    "find_group",
    "first_rule",
    "is_raqb_tree",
    "iter_groups",
    "new_rule",
    "normalize_sql_identifiers",
    "plain_value",
    "quote_identifier",
    "remap_tree_fields",
    "sql_literal",
    "sql_to_tree",
    "staged_component_available",
    "tree_counts",
    "tree_signature",
    "tree_to_ast",
    "tree_to_component_wire",
    "tree_to_filter_group",
    "tree_to_mask",
    "tree_to_natural",
    "tree_to_select",
    "tree_to_sql",
    "UnsupportedConditionTreeError",
]
