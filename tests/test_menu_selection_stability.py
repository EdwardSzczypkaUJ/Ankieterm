from __future__ import annotations

from contextlib import nullcontext
from typing import Any

import core.sac_menu as menu_module
from core.sac_menu import SacMenu

LAYOUT = {
    "__layout_name__": "menu-test",
    "menu": [
        {
            "key": "about",
            "label": "About",
            "panel": {"class": "tests.About"},
        },
        {
            "key": "projects",
            "label": "Surveys & responses",
            "panel": {"class": "tests.Projects"},
        },
    ],
}


class _FakeStreamlit:
    def __init__(self) -> None:
        self.session_state: dict[str, Any] = {}
        self.sidebar = nullcontext()


def _keys() -> tuple[str, str, str]:
    layout = LAYOUT["__layout_name__"]
    return (
        f"__menu_sel_key__::{layout}",
        f"__menu_sel_widget__::{layout}",
        f"__menu_sel_synced_idx__::{layout}",
    )


def test_widget_click_wins_without_passing_conflicting_sac_state(monkeypatch) -> None:
    fake_st = _FakeStreamlit()
    observed: list[tuple[int, int]] = []

    def fake_menu(*_args, index: int, key: str, **_kwargs):
        observed.append((index, fake_st.session_state[key]))
        return fake_st.session_state[key]

    monkeypatch.setattr(menu_module, "st", fake_st)
    monkeypatch.setattr(menu_module.sac, "menu", fake_menu)

    menu = SacMenu()
    assert menu.build(LAYOUT)["key"] == "about"

    logical_key, widget_key, sync_key = _keys()
    assert fake_st.session_state[logical_key] == "about"
    assert fake_st.session_state[widget_key] == 0
    assert fake_st.session_state[sync_key] == 0

    # A browser interaction updates the widget index before Python reruns.
    fake_st.session_state[widget_key] = 1
    assert menu.build(LAYOUT)["key"] == "projects"
    assert fake_st.session_state[logical_key] == "projects"
    assert fake_st.session_state[sync_key] == 1

    # SAC must receive equal ``index`` and ``stValue`` in every render.  The
    # upstream React component otherwise emits both values and oscillates.
    assert observed == [(0, 0), (1, 1)]


def test_programmatic_navigation_synchronizes_widget_before_render(monkeypatch) -> None:
    fake_st = _FakeStreamlit()
    observed: list[tuple[int, int]] = []

    def fake_menu(*_args, index: int, key: str, **_kwargs):
        observed.append((index, fake_st.session_state[key]))
        return index

    monkeypatch.setattr(menu_module, "st", fake_st)
    monkeypatch.setattr(menu_module.sac, "menu", fake_menu)

    menu = SacMenu()
    menu.build(LAYOUT)
    logical_key, widget_key, sync_key = _keys()

    fake_st.session_state[logical_key] = "projects"
    fake_st.session_state[widget_key] = 0
    fake_st.session_state[sync_key] = 0

    assert menu.build(LAYOUT)["key"] == "projects"
    assert observed[-1] == (1, 1)


def test_stale_component_return_cannot_route_back_to_old_option(monkeypatch) -> None:
    fake_st = _FakeStreamlit()

    def fake_menu(*_args, index: int, key: str, **_kwargs):
        assert index == fake_st.session_state[key]
        return 0  # delayed/stale response from the previously selected item

    monkeypatch.setattr(menu_module, "st", fake_st)
    monkeypatch.setattr(menu_module.sac, "menu", fake_menu)

    logical_key, widget_key, sync_key = _keys()
    fake_st.session_state[logical_key] = "projects"
    fake_st.session_state[widget_key] = 1
    fake_st.session_state[sync_key] = 1

    selected = SacMenu().build(LAYOUT)
    assert selected["key"] == "projects"
    assert fake_st.session_state[logical_key] == "projects"


def test_reconciliation_rules_distinguish_user_and_programmatic_changes() -> None:
    assert SacMenu._reconcile_indices(logical_idx=0, widget_idx=1, last_synced_idx=0) == 1
    assert SacMenu._reconcile_indices(logical_idx=1, widget_idx=0, last_synced_idx=0) == 1
    assert SacMenu._reconcile_indices(logical_idx=1, widget_idx=1, last_synced_idx=0) == 1


def test_language_change_keeps_the_committed_menu_selection(monkeypatch) -> None:
    fake_st = _FakeStreamlit()
    current_language = {"value": "english"}

    def fake_menu(*_args, index: int, key: str, **_kwargs):
        assert index == fake_st.session_state[key]
        return index

    monkeypatch.setattr(menu_module, "st", fake_st)
    monkeypatch.setattr(menu_module.sac, "menu", fake_menu)
    monkeypatch.setattr(menu_module, "get_lang", lambda: current_language["value"])

    menu = SacMenu()
    menu.build(LAYOUT)
    logical_key, widget_key, sync_key = _keys()
    fake_st.session_state[widget_key] = 1
    assert menu.build(LAYOUT)["key"] == "projects"

    current_language["value"] = "polski"
    assert menu.build(LAYOUT)["key"] == "projects"
    assert fake_st.session_state[logical_key] == "projects"
    assert fake_st.session_state[widget_key] == 1
    assert fake_st.session_state[sync_key] == 1


def test_retired_widget_epoch_cannot_switch_ready_and_templates_back(monkeypatch) -> None:
    fake_st = _FakeStreamlit()
    rendered_keys: list[str] = []

    def fake_menu(*_args, index: int, key: str, **_kwargs):
        rendered_keys.append(key)
        return fake_st.session_state[key]

    monkeypatch.setattr(menu_module, "st", fake_st)
    monkeypatch.setattr(menu_module.sac, "menu", fake_menu)

    layout = {
        "__layout_name__": "ready-template-test",
        "menu": [
            {"key": "projects.ready", "label": "Ready projects", "panel": {"class": "tests.Ready"}},
            {"key": "projects.templates", "label": "Templates", "panel": {"class": "tests.Templates"}},
        ],
    }
    menu = SacMenu()
    assert menu.build(layout)["key"] == "projects.ready"
    old_browser_key = rendered_keys[-1]

    # Browser click on Templates. The next render must retire the old key.
    fake_st.session_state[old_browser_key] = 1
    assert menu.build(layout)["key"] == "projects.templates"
    current_browser_key = rendered_keys[-1]
    assert current_browser_key != old_browser_key

    # Delayed callback from the retired Ready-projects component arrives later.
    fake_st.session_state[old_browser_key] = 0
    assert menu.build(layout)["key"] == "projects.templates"
    assert rendered_keys[-1] == current_browser_key
