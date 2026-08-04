from __future__ import annotations

from ankieterm_blocks.config_merge import merge_block_config
from ankieterm_blocks.editor_support import deep_diff


def _default_tree():
    return {
        "type": "group",
        "id": "g-score",
        "children1": {
            "r-score": {
                "type": "rule",
                "id": "r-score",
                "properties": {
                    "field": "score",
                    "operator": "greater_or_equal",
                    "value": 3,
                },
            }
        },
        "properties": {"conjunction": "AND", "not": False},
    }


def _complete_override_tree():
    return {
        "type": "group",
        "id": "g-filter-root",
        "children1": {
            "g-age": {
                "type": "group",
                "id": "g-age",
                "children1": {
                    "r-a": {
                        "type": "rule",
                        "id": "r-a",
                        "properties": {
                            "field": "age",
                            "operator": "equal",
                            "value": "25-34",
                        },
                    },
                    "r-b": {
                        "type": "rule",
                        "id": "r-b",
                        "properties": {
                            "field": "age",
                            "operator": "equal",
                            "value": "35-44",
                        },
                    },
                },
                "properties": {"conjunction": "OR", "not": False},
            }
        },
        "properties": {"conjunction": "AND", "not": False},
    }


def test_complete_condition_tree_override_replaces_default_atomically() -> None:
    merged = merge_block_config(
        {"condition_tree": _default_tree(), "strict": True},
        {"condition_tree": _complete_override_tree()},
    )
    assert merged["condition_tree"] == _complete_override_tree()
    assert "r-score" not in merged["condition_tree"]["children1"]
    assert merged["strict"] is True


def test_legacy_partial_condition_tree_override_keeps_compatibility() -> None:
    partial = {
        "children1": {
            "r-score": {
                "properties": {
                    "field": "age",
                    "operator": "in",
                    "value": ["25-34", "35-44"],
                }
            }
        }
    }
    merged = merge_block_config(
        {"condition_tree": _default_tree()},
        {"condition_tree": partial},
    )
    tree = merged["condition_tree"]
    assert tree["type"] == "group"
    assert tree["children1"]["r-score"]["properties"]["field"] == "age"
    assert tree["children1"]["r-score"]["properties"]["operator"] == "in"


def test_deep_diff_persists_the_full_condition_tree() -> None:
    base = {"condition_tree": _default_tree(), "strict": True}
    effective = {"condition_tree": _complete_override_tree(), "strict": True}
    assert deep_diff(base, effective) == {
        "condition_tree": _complete_override_tree()
    }
