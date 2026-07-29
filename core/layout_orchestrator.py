# core/layout_orchestrator.py
from __future__ import annotations
from typing import Any, Dict
from core.wrap_registry import WRAPS
from core import debug as D
from core.wrapper_manager import apply_wrappers

# UPEWNIJ SIĘ: to jest Twój moduł z resolve_panel_from_spec
from core.panel_factory import resolve_panel_from_spec   # <- dostosuj ścieżkę!

def _meta_from_spec(spec: dict, *, menu_key: str, idx: int, area_default: str = "body") -> dict:
    p = spec["panel"]
    wrappers = [w if isinstance(w, str) else w.get("name") for w in (p.get("wrappers") or [])]  # GET 121
    # resolve bez renderu – żeby dostać _instance_id oraz _area
    obj = resolve_panel_from_spec(p, state=None, menu_key=menu_key, spec_index=idx)
    return {
        "instance_id": getattr(obj, "_instance_id", f"{menu_key}.{idx}"),
        "area": getattr(obj, "_area", area_default),
        "menu_key": menu_key,
        "panel_class": obj.__class__.__name__,
        "panel_class_path": p.get("class", ""),  # GET 122
        "wrappers": wrappers,
    }

def preregister_menu_and_globals(layout: dict, state) -> None:
    """Wywołaj to PRZED swoim renderem menu."""
    WRAPS.clear()
    menu_items = layout.get("menu") or []  # GET 123
    globals_items = layout.get("globals") or []  # GET 124

    # prerejestracja menu
    for i, item in enumerate(menu_items):
        if isinstance(item, dict) and "panel" in item:
            meta = _meta_from_spec(item, menu_key=item.get("key", f"menu.{i}"), idx=i)  # GET 125
            WRAPS.add(meta, origin="menu")

    # prerejestracja globals (posortowane po priority)
    globals_items_sorted = sorted(globals_items, key=lambda x: x.get("priority", 1000))  # GET 126
    for j, g in enumerate(globals_items_sorted):
        if isinstance(g, dict) and "panel" in g:
            meta = _meta_from_spec(g, menu_key=g.get("key", f"globals.{j}"), idx=j)  # GET 127
            WRAPS.add(meta, origin="globals")

def render_globals_after_menu(layout: dict, state) -> None:
    """Wywołaj to PO swoim renderze menu (globals mają iść na koniec)."""
    globals_items = layout.get("globals") or []  # GET 128
    globals_items_sorted = sorted(globals_items, key=lambda x: x.get("priority", 1000))  # GET 129
    for j, g in enumerate(globals_items_sorted):
        if isinstance(g, dict) and "panel" in g:
            panel_spec = g["panel"]
            obj = resolve_panel_from_spec(panel_spec, state, menu_key=g.get("key", f"globals.{j}"), spec_index=j)  # GET 130
            obj = apply_wrappers(obj, panel_spec.get("wrappers") or [], state)  # GET 131
            try:
                if hasattr(obj, "control_spec"):
                    from core.wrap_registry import WRAPS as _WRAPS
                    _WRAPS.update_controls(getattr(obj, "_instance_id", ""), obj.control_spec())
            except Exception as exc:
                D.error(f"Cannot register panel controls: {exc}")
            obj.render()
