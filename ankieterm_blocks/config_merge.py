"""Canonical merging rules for block defaults and instance overrides."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any

ATOMIC_CONFIG_KEYS = frozenset({"condition_tree"})


def is_complete_atomic_override(key: str, value: Any) -> bool:
    """Recognize a complete semantic document that must replace its default.

    Older Ankieterm projects stored partial Condition Tree diffs. Those partial
    mappings keep the historical recursive merge behaviour. Current editors
    persist a complete canonical RAQB group document; that complete document
    replaces the reusable definition's default tree atomically so obsolete
    rules cannot survive in runtime.
    """

    if key != "condition_tree" or not isinstance(value, Mapping):
        return False
    return value.get("type") == "group" and (
        "children1" in value or "children" in value
    )


def merge_block_config(
    base: Mapping[str, Any] | None,
    override: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Merge block configuration with one canonical Condition Tree contract."""

    result = deepcopy(dict(base or {}))
    for key, value in dict(override or {}).items():
        if is_complete_atomic_override(str(key), value):
            result[key] = deepcopy(value)
        elif isinstance(value, Mapping) and isinstance(result.get(key), Mapping):
            result[key] = merge_block_config(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result
