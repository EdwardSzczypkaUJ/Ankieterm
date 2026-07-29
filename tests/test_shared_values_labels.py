from __future__ import annotations

import json
from pathlib import Path

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]


def test_shared_values_layout_uses_named_dedicated_mirrors() -> None:
    layout = json.loads((ROOT / "config" / "layouts" / "admin.json").read_text(encoding="utf-8"))
    node = next(
        child
        for top in layout["menu"]
        for child in top.get("children", [])
        if child.get("key") == "test-shared"
    )
    mirrors = node["panels"][1:]
    assert [panel["id"] for panel in mirrors] == [
        "menu.test-shared.mirror-a",
        "menu.test-shared.mirror-b",
    ]
    assert all(
        panel["class"] == "ui.panels.shared_values_test_panel.SharedValuesTestPanel"
        for panel in mirrors
    )
    assert [panel["args"]["view_name"] for panel in mirrors] == ["A", "B"]


def test_shared_values_labels_have_explicit_polish_translations() -> None:
    polish = json.loads((ROOT / "config" / "i18n" / "polski.json").read_text(encoding="utf-8"))
    assert polish["Shared text"] == "Wspólny tekst"
    assert polish["Shared choice"] == "Wspólny wybór"
    assert polish["Shared flag"] == "Wspólna flaga"


def test_shared_values_widget_names_are_visible_and_values_stay_synchronized() -> None:
    app = AppTest.from_file(
        str(ROOT / "tests" / "_shared_values_labels_apptest_app.py"),
        default_timeout=30,
    ).run()

    assert not app.exception
    assert not app.error
    assert [widget.label for widget in app.text_input] == ["Shared text", "Shared text"]
    assert [widget.label for widget in app.selectbox] == ["Shared choice", "Shared choice"]
    assert [widget.label for widget in app.toggle] == ["Shared flag", "Shared flag"]

    rendered = "\n".join(str(item.value) for item in app.markdown)
    assert "shared.demo.text" in rendered
    assert "shared.demo.choice" in rendered
    assert "shared.demo.flag" in rendered

    app.text_input[0].set_value("Wartość zsynchronizowana").run()
    assert [widget.value for widget in app.text_input] == [
        "Wartość zsynchronizowana",
        "Wartość zsynchronizowana",
    ]

    app.selectbox[1].set_value("C").run()
    assert [widget.value for widget in app.selectbox] == ["C", "C"]

    app.toggle[0].set_value(True).run()
    assert [widget.value for widget in app.toggle] == [True, True]
