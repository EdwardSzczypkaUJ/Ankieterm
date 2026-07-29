from __future__ import annotations

from core.app_state import AppState
from core.status import StatusRecord, get_theme
from ui.panels.status_panel import StatusPanel, _row_html


def test_status_view_schema_upgrade_preserves_existing_user_preferences() -> None:
    previous = AppState._instance
    state = AppState(
        _store={
            "status.minimal": True,
            "status.show_time": False,
            "status.show_source": False,
            "status.show_ids": False,
            "status.show_tag": False,
            "status.show_comment": False,
            "status.show_extra": False,
            "status.view_schema": 1,
        }
    )
    AppState._instance = state
    try:
        panel = StatusPanel(state)
        assert panel._minimal.get() is True
        assert panel._show_time.get() is False
        assert panel._show_source.get() is False
        assert panel._show_ids.get() is False
        assert panel._show_tag.get() is False
        assert panel._show_comment.get() is False
        assert panel._show_extra.get() is False
        assert state.get("status.view_schema") == 4
    finally:
        AppState._instance = previous


def test_status_view_uses_rich_defaults_only_for_missing_keys() -> None:
    previous = AppState._instance
    state = AppState(_store={"status.view_schema": 0})
    AppState._instance = state
    try:
        panel = StatusPanel(state)
        assert panel._minimal.get() is False
        assert panel._show_time.get() is True
        assert panel._show_source.get() is True
        assert panel._show_ids.get() is True
        assert panel._show_tag.get() is True
        assert panel._show_comment.get() is True
        assert panel._show_extra.get() is True
        assert state.get("status.view_schema") == 4
    finally:
        AppState._instance = previous


def test_full_status_row_contains_time_source_object_id_tag_and_comment() -> None:
    record = StatusRecord(
        ts=1_700_000_000.125,
        level="SUCCESS",
        message="Źródło jest gotowe",
        source="source_registry",
        object_type="source",
        object_id="source_123",
        tag="source-ready",
        comment="Walidacja zakończona",
        extra={"request_id": "req-123", "duration_ms": 412},
    )

    html = _row_html(
        record,
        get_theme(),
        minimal=False,
        show_time=True,
        show_source=True,
        show_ids=True,
        show_tag=True,
        show_comment=True,
        show_transition=False,
        show_extra=True,
    )

    assert "2023-" in html
    assert ".125" in html
    assert "source_registry" in html
    assert "source:source_123" in html
    assert "source-ready" in html
    assert "Walidacja zakończona" in html
    assert "req-123" in html
    assert "duration_ms" in html
