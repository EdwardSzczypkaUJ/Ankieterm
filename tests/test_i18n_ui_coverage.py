from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from ui import widgets as widgets_module
from ui.panels import control_panel as control_panel_module

ROOT = Path(__file__).resolve().parents[1]


def _load_script(name: str):
    path = ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_direct_streamlit_ui_literals_are_routed_through_i18n() -> None:
    audit = _load_script("audit_i18n_ui.py")
    findings = audit.audit_tree(ROOT)
    assert not findings, "\n".join(item.render(ROOT) for item in findings)


def test_every_static_ui_source_key_exists_in_english_catalog() -> None:
    source_audit = _load_script("sync_i18n_source_catalog.py")
    referenced = source_audit.collect_source_keys(ROOT)
    english = json.loads((ROOT / "config" / "i18n" / "english.json").read_text(encoding="utf-8"))
    missing = sorted(key for key in referenced if key not in english)
    assert not missing
    assert all(str(english[key]).strip() for key in referenced)


def test_legacy_runtime_expanded_keys_were_removed_from_all_catalogs() -> None:
    cleaner = _load_script("clean_i18n_catalogs.py")
    for path in (ROOT / "config" / "i18n").glob("*.json"):
        catalog = json.loads(path.read_text(encoding="utf-8"))
        polluted = sorted(key for key in catalog if cleaner.should_remove(str(key)))
        assert not polluted, f"{path.name}: {polluted[:5]}"


def test_translated_select_options_keep_the_raw_stored_value(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    class DummyVar:
        key = "choice"

        def get(self, default=None, trace: str = ""):
            return "left"

        def set(self, value, trace: str = "") -> None:
            captured["set"] = value

    handle = SimpleNamespace(
        var=DummyVar(),
        key="widget-key",
        first_mount=True,
        initial_value="left",
    )

    monkeypatch.setattr(
        widgets_module.Widgets,
        "_bind",
        classmethod(lambda cls, *args, **kwargs: (handle, "widget-key", "left")),
    )
    monkeypatch.setattr(widgets_module.Widgets, "_log_widget_call", classmethod(lambda cls, **kwargs: None))
    monkeypatch.setattr(widgets_module.Widgets, "_on_change", classmethod(lambda cls, *args, **kwargs: None))
    monkeypatch.setattr(widgets_module, "_tr", lambda text, **kwargs: f"PL:{text}")

    def fake_selectbox(label, *, options, format_func, key, on_change, **kwargs):
        captured.update(
            label=label,
            options=list(options),
            displayed=[format_func(value) for value in options],
            key=key,
            index=kwargs.get("index"),
        )
        return "left"

    monkeypatch.setattr(widgets_module.st, "selectbox", fake_selectbox)

    widgets_module.Widgets.select(
        object(),
        label="Join type",
        var="choice",
        options=["left", "inner"],
        default="left",
        translate_options=True,
    )

    assert captured["label"] == "PL:Join type"
    assert captured["options"] == ["left", "inner"]
    assert captured["displayed"] == ["PL:left", "PL:inner"]
    assert captured["index"] == 0


def test_manual_language_creation_without_ai_does_not_write_fake_catalog(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    i18n_dir = tmp_path / "i18n"
    i18n_dir.mkdir()
    (i18n_dir / "english.json").write_text(
        json.dumps({"A new label": "A new label"}), encoding="utf-8"
    )

    panel = control_panel_module.ControlPanel(state=None)
    monkeypatch.setattr(control_panel_module.st, "session_state", {})
    monkeypatch.setattr(
        control_panel_module.ControlPanel,
        "_i18n_dir",
        property(lambda self: i18n_dir),
    )
    monkeypatch.setattr(panel, "_get_openai_cfg", lambda: ("", "", "", 0.2, 1.0))

    created, message = panel._create_language_from_english("polski_test")

    assert created is False
    assert "not created" in message.casefold() or "nie został" in message.casefold()
    assert not (i18n_dir / "polski_test.json").exists()


def test_batch_translation_rejects_copied_english_values(monkeypatch: pytest.MonkeyPatch) -> None:
    panel = control_panel_module.ControlPanel(state=None)
    monkeypatch.setattr(panel, "_get_openai_cfg", lambda: ("key", "https://example.invalid/v1", "model", 0.0, 1.0))

    class Response:
        def raise_for_status(self) -> None:
            return None

        def json(self):
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "Save report": "Save report",
                                    "Delete report": "Usuń raport",
                                }
                            )
                        }
                    }
                ]
            }

    monkeypatch.setattr(control_panel_module.requests, "post", lambda *args, **kwargs: Response())
    translated, _ = panel._translate_batch(
        {"Save report": "Save report", "Delete report": "Delete report"},
        "polski",
    )

    assert translated == {"Delete report": "Usuń raport"}


def test_unknown_runtime_expanded_numbers_are_not_catalog_sources() -> None:
    from core.i18n_quality import looks_like_stable_ui_source

    assert not looks_like_stable_ui_source("Rows shown: 42 · Columns: 8")
    assert not looks_like_stable_ui_source("Generated report 20260715")
    assert looks_like_stable_ui_source("Rows shown: {rows} · Columns: {columns}")
    assert looks_like_stable_ui_source("Rows shown: [1] · Columns: [2]")
