from __future__ import annotations

from pathlib import Path

from core import debug as D

ROOT = Path(__file__).resolve().parents[1]


def test_debug_off_stops_all_debug_buffer_writes() -> None:
    original_active = D.is_active()
    original_channel = D.get_channel()
    try:
        D.ui_clear()
        D.set_channel("ui")
        D.set_active(False)

        D.dbg("hidden debug")
        D.info("hidden info")
        D.warn("hidden warning")
        D.error("hidden error")
        D.ui_note("hidden UI note")
        D.dbg_kv("hidden kv", {"value": 1})

        assert D.ui_lines() == []

        D.set_active(True)
        D.info("visible info")
        D.ui_note("visible note")
        D.dbg_kv("visible kv", {"value": 2})
        before = list(D.ui_lines())
        assert before

        D.set_active(False)
        D.info("hidden after disable")
        D.ui_note("hidden note after disable")
        D.dbg_kv("hidden kv after disable", {"value": 3})
        assert D.ui_lines() == before
    finally:
        D.ui_clear()
        D.set_channel(original_channel)
        D.set_active(original_active)


def test_kernel_applies_persisted_debug_state_before_rendering() -> None:
    source = (ROOT / "core" / "kernel.py").read_text(encoding="utf-8")
    run_body = source.split("    def run(self):", 1)[1].split("    def ", 1)[0]
    assert "self._sync_debug_preferences()" in run_body
    assert run_body.index("self._sync_debug_preferences()") < run_body.index("self._layout_name.get")
    assert 'D.setup_debug(enabled=True' not in source
    assert 'self.state.get("debug.active"' in source
    assert "ANKIETERM_DEBUG_FORCE" in source


def test_widget_audit_follows_debug_switch() -> None:
    source = (ROOT / "ui" / "widgets.py").read_text(encoding="utf-8")
    audit = source.split("def _audit_log_event", 1)[1].split("\n\n\n", 1)[0]
    assert "D.is_active()" in audit
    assert "ANKIETERM_WIDGET_AUDIT_FORCE" in audit
    assert "return" in audit


def test_debug_panel_defaults_to_inactive_and_explains_state() -> None:
    source = (ROOT / "ui" / "panels" / "debug_console_panel.py").read_text(encoding="utf-8")
    assert "active: bool = False" in source
    assert "Debug collection is disabled" in source
    assert "No new console, UI-buffer or widget-audit records" in source


def test_legacy_ui_debug_variable_does_not_override_persisted_switch() -> None:
    kernel = (ROOT / "core" / "kernel.py").read_text(encoding="utf-8")
    assert 'os.environ.get("UI_DEBUG"' not in kernel
    assert "ANKIETERM_DEBUG_FORCE" in kernel
