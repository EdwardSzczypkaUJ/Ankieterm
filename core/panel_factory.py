from __future__ import annotations
from typing import Any, Dict
import importlib
from core import debug as D

def _import_class(dotted: str):
    mod, cls = dotted.rsplit(".", 1)
    return getattr(importlib.import_module(mod), cls)

def resolve_panel_from_spec(spec: Dict[str, Any], state, *, menu_key: str | None = None, spec_index: int | None = None, layout_name: str | None = None) -> Any:
    cls_path = spec.get("class", "")  # GET 144
    D.dbg(f"panel_factory: resolving {cls_path}" )
    try:
        cls = _import_class(cls_path)
    except Exception:
        D.dbg_exc("import_class")
        raise

    args = spec.get("args", {}) or {}  # GET 145
    obj = None
    for ctor in (
        lambda: cls(state=state, **args),
        lambda: cls(state, **args),
        lambda: cls(**args),
        lambda: cls(),
    ):
        try:
            obj = ctor()
            break
        except TypeError:
            continue
    if obj is None:
        raise TypeError(f"Cannot construct panel {cls_path} with args={args}")

    layout_prefix = ((layout_name or "default").strip() or "default")

    # meta
    try: setattr(obj, "_area", (spec.get("area") or "body").strip().lower())  # GET 146
    except Exception as exc:
        D.error(f"Cannot assign panel area for {cls_path}: {exc}")

    # stabilne/unikalne _instance_id:
    try:
        if "id" in spec:
            stable_id = str(spec["id"])
        else:
            stable_id = f"{obj.__class__.__name__}@{(menu_key or 'menu')}.{(spec_index if spec_index is not None else 0)}"
        setattr(obj, "_instance_id", f"{layout_prefix}::{stable_id}")
    except Exception as exc:
        D.error(f"Cannot assign panel instance id for {cls_path}: {exc}")

# >>> NOWE: stabilny SLOT do kluczy widgetów (niezależny od area)
    try:
        stable_slot = str(spec.get('id') or f"{(menu_key or 'menu')}.{(spec_index if spec_index is not None else 0)}")
        setattr(obj, "_key_slot", f"{layout_prefix}::{stable_slot}")
    except Exception as exc:
        D.error(f"Cannot assign panel key slot for {cls_path}: {exc}")

    msg = f"panel_factory: OK -> {obj.__class__.__name__} area={getattr(obj, '_area', '?')} layout={layout_prefix} iid={getattr(obj, '_instance_id', '?')}"
    D.dbg(msg)
    return obj