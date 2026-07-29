from __future__ import annotations

import ast
import json
from pathlib import Path

from core.i18n_inventory import audit_localization, collect_source_keys
from core.i18n_quality import is_meaningful_translation

ROOT = Path(__file__).resolve().parents[1]
CRITICAL_PANELS = (
    Path("ui/panels/about_panel.py"),
    Path("ui/panels/packages_panel.py"),
    Path("ui/panels/system_integrity_panel.py"),
)


def _explicit_tr_literals(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    result: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        if node.func.id != "_tr" or not node.args:
            continue
        first = node.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            result.add(first.value.strip())
    return result


def test_release_critical_panels_are_fully_localized_in_polish() -> None:
    audit = audit_localization(ROOT)
    assert audit["status"] == "PASS", audit
    assert audit["english_missing"] == []
    assert audit["languages"]["polski"]["missing"] == 0
    assert audit["critical"]["status"] == "PASS", audit["critical"].get("errors")


def test_about_copy_is_explicitly_routed_through_tr_and_has_polish_values() -> None:
    about = ROOT / "ui" / "panels" / "about_panel.py"
    translated = _explicit_tr_literals(about)
    expected = {
        "Composable data and AI workflows",
        "Reusable blocks -> typed ProjectGraph -> governed artifacts".replace(" -> ", " → "),
        "Reusable blocks, ProjectGraphs and evidence-based reports",
        "Block library and project design",
        "Execution, AI and governance",
        "Recommended end-to-end workflow",
    }
    assert expected <= translated

    english = json.loads((ROOT / "config/i18n/english.json").read_text(encoding="utf-8"))
    polish = json.loads((ROOT / "config/i18n/polski.json").read_text(encoding="utf-8"))
    for key in expected:
        assert str(english.get(key) or "").strip(), key
        candidate = str(polish.get(key) or "").strip()
        assert candidate, key
        assert is_meaningful_translation(
            str(english[key]), candidate, source_language="english", target_language="polski"
        ), key


def test_all_static_source_keys_exist_in_english_and_polish_catalogs() -> None:
    referenced = collect_source_keys(ROOT)
    english = json.loads((ROOT / "config/i18n/english.json").read_text(encoding="utf-8"))
    polish = json.loads((ROOT / "config/i18n/polski.json").read_text(encoding="utf-8"))
    assert sorted(key for key in referenced if not str(english.get(key) or "").strip()) == []
    assert sorted(key for key in referenced if not str(polish.get(key) or "").strip()) == []


def test_critical_panel_files_are_covered_by_the_static_inventory() -> None:
    all_keys = collect_source_keys(ROOT)
    for relative in CRITICAL_PANELS:
        source = (ROOT / relative).read_text(encoding="utf-8")
        assert source.strip()
    assert "Package accounting is complete: {equation}. Unaccounted packages: 0." in all_keys
    assert "Localization coverage" in all_keys
