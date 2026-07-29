from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

import ui.widgets as widgets_module
from core.app_state import AppState
from core.shared_var import SharedVar
from ui.widgets import WidgetHandle, Widgets, _value_hash


class _Panel:
    _instance_id = "admin::global.control"
    _area = "sidebar"
    _key_slot = "admin::global.control"
    key = "control"


@pytest.fixture()
def isolated_state(monkeypatch):
    previous = AppState._instance
    state = AppState()
    AppState._instance = state
    fake_st = SimpleNamespace(session_state={})
    monkeypatch.setattr(widgets_module, "st", fake_st)
    monkeypatch.setattr(widgets_module, "bump_epoch", lambda **_kwargs: None)
    monkeypatch.setattr(widgets_module, "_audit_log_event", lambda *_args, **_kwargs: None)
    try:
        yield state, fake_st
    finally:
        AppState._instance = previous


def test_first_mount_uses_native_widget_value_without_preseeding_widget_key(isolated_state) -> None:
    _state, fake_st = isolated_state
    shared = SharedVar("admin::projects.sidebar.show", default=True)

    handle, widget_key, initial = Widgets._bind(
        _Panel(),
        var=shared,
        default=False,
        kind="tgl",
        name_suffix=None,
        label="Show panel",
        widget_id="projects.sidebar.show",
    )

    assert handle.first_mount is True
    assert initial is True
    assert widget_key not in fake_st.session_state
    assert fake_st.session_state[handle.bootstrap_key]["expected"] is True


@pytest.mark.parametrize(
    ("shared_key", "expected", "browser_default", "coerce"),
    [
        ("admin::projects.sidebar.title", "Surveys & responses", "", str),
        ("admin::projects.sidebar.icon", "📁", "", str),
        ("admin::projects.sidebar.area", "sidebar", "body", str),
        ("admin::projects.sidebar.container", True, False, bool),
        ("admin::projects.sidebar.show", True, False, bool),
        ("admin::projects.body.title", "Workflow", "", str),
        ("admin::projects.body.icon", "🪄", "", str),
    ],
)
def test_late_framework_default_callback_cannot_overwrite_panel_setting(
    isolated_state,
    shared_key: str,
    expected,
    browser_default,
    coerce,
) -> None:
    _state, fake_st = isolated_state
    shared = SharedVar(shared_key, default=expected)
    widget_key = f"widget::{shared_key}"
    bootstrap_key = f"{widget_key}::bootstrap_guard"
    sv_hash_key = f"{widget_key}::sv_hash"
    widget_hash_key = f"{widget_key}::w_hash"
    fake_st.session_state.update(
        {
            widget_key: browser_default,
            bootstrap_key: {
                "expected": expected,
                "mounted_at": 0.0,
                "remaining_renders": 3,
            },
            sv_hash_key: _value_hash(expected),
            widget_hash_key: _value_hash(expected),
        }
    )
    handle = WidgetHandle(
        var=shared,
        key=widget_key,
        first_mount=False,
        initial_value=expected,
        bootstrap_key=bootstrap_key,
        sv_hash_key=sv_hash_key,
        widget_hash_key=widget_hash_key,
    )

    callback = Widgets._on_change(handle, coerce, framework_default=browser_default)
    callback()

    assert shared.get() == expected
    assert fake_st.session_state[widget_key] == expected
    assert bootstrap_key not in fake_st.session_state


def test_normal_user_change_is_committed_after_bootstrap_guard_is_gone(isolated_state) -> None:
    _state, fake_st = isolated_state
    shared = SharedVar("admin::projects.sidebar.show", default=True)
    widget_key = "widget::show"
    fake_st.session_state[widget_key] = False
    handle = WidgetHandle(var=shared, key=widget_key)

    Widgets._on_change(handle, bool, framework_default=False)()

    assert shared.get() is False


def test_expired_bootstrap_guard_does_not_block_a_real_user_change(isolated_state) -> None:
    _state, fake_st = isolated_state
    shared = SharedVar("admin::projects.sidebar.show", default=True)
    widget_key = "widget::expired-show"
    bootstrap_key = f"{widget_key}::bootstrap_guard"
    fake_st.session_state.update(
        {
            widget_key: False,
            bootstrap_key: {
                "expected": True,
                "mounted_at": time.monotonic() - 10.0,
                "remaining_renders": 3,
            },
        }
    )
    handle = WidgetHandle(
        var=shared,
        key=widget_key,
        bootstrap_key=bootstrap_key,
    )

    Widgets._on_change(handle, bool, framework_default=False)()

    assert shared.get() is False
    assert bootstrap_key not in fake_st.session_state
