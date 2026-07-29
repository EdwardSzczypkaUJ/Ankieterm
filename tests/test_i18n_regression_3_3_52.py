from __future__ import annotations

import ast
from pathlib import Path

from core.i18n_inventory import audit_localization, collect_source_keys

ROOT = Path(__file__).resolve().parents[1]


def _tr_literal_keys(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    keys: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        if node.func.id != "_tr" or not node.args:
            continue
        first = node.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            keys.add(first.value.strip())
    return keys


def test_about_panel_routes_all_stable_copy_through_explicit_tr_calls() -> None:
    path = ROOT / "ui" / "panels" / "about_panel.py"
    source = path.read_text(encoding="utf-8")
    keys = _tr_literal_keys(path)

    # The About panel deliberately does not rely on implicit W.header/W.write
    # translation.  Its full user-facing copy is visible at explicit _tr call
    # sites, making regressions reviewable in code and catalog audits.
    assert "W.header(" not in source
    assert "W.write(" not in source
    assert "self._bullet(" not in source
    assert len(keys) >= 35
    assert "Composable data and AI workflows" in keys
    assert "Reusable blocks, ProjectGraphs and evidence-based reports" in keys
    assert "Block library and project design" in keys
    assert "Execution, AI and governance" in keys


def test_critical_about_admin_and_package_localization_is_complete() -> None:
    result = audit_localization(ROOT)
    critical = result["critical"]
    assert not result["english_missing"]
    assert critical["status"] == "PASS", critical.get("errors")
    assert critical["summary"]["current"] == critical["summary"]["required"]
    assert critical["summary"]["missing"] == 0
    assert critical["summary"]["untranslated"] == 0


def test_every_static_source_key_is_registered_in_english_catalog() -> None:
    import json

    referenced = collect_source_keys(ROOT)
    english = json.loads((ROOT / "config" / "i18n" / "english.json").read_text(encoding="utf-8"))
    missing = sorted(key for key in referenced if not str(english.get(key, "")).strip())
    assert missing == []


def test_system_integrity_panel_contains_one_localization_renderer() -> None:
    source = (ROOT / "ui" / "panels" / "system_integrity_panel.py").read_text(encoding="utf-8")
    assert source.count("def _render_localization(") == 1
    assert '_tr("Localization")' in source
    assert '_tr("Critical UI translations")' in source
