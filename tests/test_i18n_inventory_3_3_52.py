from __future__ import annotations

import ast
from pathlib import Path

from core.i18n_inventory import audit_localization, collect_source_keys
from scripts.audit_i18n_ui import audit_tree

ROOT = Path(__file__).resolve().parents[1]


def test_all_static_source_keys_exist_in_english_and_polish() -> None:
    audit = audit_localization(ROOT)
    assert audit["english_missing"] == []
    assert audit["languages"]["polski"]["missing"] == 0
    assert audit["critical"]["status"] == "PASS"


def test_about_panel_routes_every_stable_phrase_explicitly_through_tr() -> None:
    path = ROOT / "ui" / "panels" / "about_panel.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    translated_literals = {
        node.args[0].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "_tr"
        and node.args
        and isinstance(node.args[0], ast.Constant)
        and isinstance(node.args[0].value, str)
    }
    expected = {
        "Composable data and AI workflows",
        "Reusable blocks → typed ProjectGraph → governed artifacts",
        "Reusable blocks, ProjectGraphs and evidence-based reports",
        "Block library and project design",
        "Execution, AI and governance",
        "Recommended end-to-end workflow",
    }
    assert expected <= translated_literals


def test_source_inventory_includes_about_and_admin_strings() -> None:
    keys = collect_source_keys(ROOT)
    assert "Composable data and AI workflows" in keys
    assert "System integrity and documentation" in keys
    assert "Administrator verification overview" in keys
    assert "Package accounting is complete: {equation}. Unaccounted packages: 0." in keys


def test_no_visible_static_streamlit_literal_bypasses_translation() -> None:
    findings = audit_tree(ROOT)
    assert findings == [], "\n".join(item.render(ROOT) for item in findings)
