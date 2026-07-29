from __future__ import annotations
from typing import Any, Dict, Optional, List
import importlib, os

from core.shared_var import SharedVar
from core.i18n import _tr
import streamlit as st
from ui.widgets import Widgets as W

from core.panel_factory import resolve_panel_from_spec
from core import debug as D
from core.wrap_registry import WRAPS
from core.telemetry import emit, set_object_status



from core.wrapper_manager import (
    discover_wrappers,
    validate_layout_wrappers,
    apply_wrappers,
    debug_dump_map
)

class UIBinderSAC:
    def __init__(self, state, panel_factory, menu, router, layout=None, layout_name: str = "default"):

        self.state = state
        self.menu = menu
        self.router = router
        self.layout = layout
        self.layout_name = str(layout_name or (layout or {}).get("__layout_name__") or "default")

        self._class_map: Dict[str, str] = discover_wrappers(package="ui.wrappers")
        validate_layout_wrappers(self.layout, self._class_map)
        debug_dump_map("ui.wrappers")

        D.dbg(f"INIT: discovered wrappers = {sorted(self._class_map.keys())}")
        D.dbg(f"INIT: menu items count   = {len(self.layout.get('menu', []))}")  # GET 177

    def _panel_specs_for(self, node: Dict[str, Any]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        if not isinstance(node, dict):
            return out
    
        # [A] node JEST specyfikacją panelu (np. router/menu zwrócił bezpośrednio spec)
        if node.get("class"):  # GET 178
            out.append(node)
    
        # [B] panel: dict
        p = node.get("panel")  # GET 179
        if isinstance(p, dict) and p.get("class"):  # GET 180
            out.append(p)
    
        # [C] panel: list
        if isinstance(p, list):
            for sp in p:
                if isinstance(sp, dict) and sp.get("class"):  # GET 181
                    out.append(sp)
    
        # [D] panels: list
        for sp in (node.get("panels") or []):  # GET 182
            if isinstance(sp, dict) and sp.get("class"):  # GET 183
                out.append(sp)

        return out


    def _test_shared_vars(self):
        import streamlit as st
        
        sv = SharedVar("wrap.mirror_a.Expandable.expanded", default=False, persist=True)
        expanded = bool(sv.get(trace="SVGET_0064"))  # GET 184
        
        new_expanded = st.toggle(_tr("Expanded?"), value=expanded, key="expander_toggle")
        if new_expanded != expanded:
            sv.set(new_expanded, trace="SVSET_0015")   # SET 33

        choice_var = SharedVar("shared.choice", default="A", persist=True)
        c1 = W.select(self, label="Choice1", var=choice_var, options=["A","B","C"])
        c2 = W.select(self, label="Choice2", var=choice_var, options=["A","B","C"])

        c3 = W.select(self, label="Choice", var=choice_var, options=["A","B","C"], widget_id="left")
        c4 = W.select(self, label="Choice", var=choice_var, options=["A","B","C"], widget_id="right")



    def render(self):
        selected_item = self.menu.build(self.layout)
        D.dbg_kv("selected_node.keys", list(selected_item.keys()) if isinstance(selected_item, dict) else type(selected_item))

        if not selected_item:
            st.info(_tr("No menu items configured.")); 
            D.dbg("RENDER: no selected item (menu empty?)")
            return

        # Debug: pokaż skrót wyboru
        sel_key   = selected_item.get("key")  # GET 185
        sel_label = selected_item.get("label") or selected_item.get("title")  # GET 186
        D.dbg(f"RENDER: selected key={sel_key!r} label={sel_label!r}")

        # Router (opcjonalnie)
        node = self.router.resolve_route(selected_item) if self.router else selected_item

        #self._test_shared_vars()

        specs = self._panel_specs_for(node)
        D.dbg(f"RENDER: panels attached to node = {len(specs)}")

        if not specs:
            st.info(_tr("Selected menu item has no panel configuration."))
            return

        # Renderuj panele
        WRAPS.clear()
        for idx, spec in enumerate(specs):
            cls_path  = spec.get("class", "")  # GET 187
            wrappers  = list(spec.get("wrappers") or [])  # GET 188
            w_names   = [w if isinstance(w, str) else w.get("name") for w in wrappers]  # GET 189

            D.dbg(f"RENDER[{idx}]: class={cls_path} wrappers={w_names}")

            pnl = resolve_panel_from_spec(
		spec, 
		self.state,
                menu_key=sel_key, 
                spec_index=idx,
                layout_name=self.layout_name,
            )

            if pnl is None:
                message = f"Panel class not found: {cls_path}"
                st.error(_tr("Panel class not found: {class_path}", class_path=cls_path))
                emit(
                    "ui.panel.resolve.failed",
                    message=message,
                    level="ERROR",
                    source="ui_sac",
                    object_type="panel",
                    object_id=cls_path or f"spec-{idx}",
                    tag="panel-resolve",
                    payload={"menu_key": sel_key, "spec_index": idx, "layout": self.layout_name},
                )
                D.dbg(f"RENDER[{idx}]: resolve_panel_from_spec FAILED for {cls_path}")
                continue

            try:
                wrapped = apply_wrappers(
                    pnl,
                    wrappers,
                    self.state,
                    class_map=self._class_map,
                    on_wrap=lambda name, dotted, args: D.dbg(f"wrap-step: {name} -> {dotted} args={D.ascii_repr(args)}"),
                )
            except Exception as e:
                message = f"Failed to apply wrappers to {cls_path}: {e!r}"
                st.error(
                    _tr(
                        "Failed to apply wrappers to {class_path}: {error}",
                        class_path=cls_path,
                        error=repr(e),
                    )
                )
                emit(
                    "ui.panel.wrap.failed",
                    message=message,
                    level="ERROR",
                    source="ui_sac",
                    object_type="panel",
                    object_id=cls_path or f"spec-{idx}",
                    tag="panel-wrap",
                    payload={"menu_key": sel_key, "spec_index": idx, "layout": self.layout_name},
                )
                D.dbg_exc(f"RENDER[{idx}]")
                continue

            D.dbg(f"RENDER[{idx}]: calling wrapped.render() …")
            try:
                def _wrap_chain_names(obj):
                    chain = []
                    cur = obj
                    # bierz po kolei nazwy wrapperów (od zewnętrznego do wewnętrznego)
                    while hasattr(cur, "inner"):
                        chain.append(cur.__class__.__name__)
                        cur = cur.inner
                    base = cur.__class__.__name__
                    return chain, base  # (wrappery, nazwa panelu bazowego)
                
                try:
                    wrappers_chain, base_cls = _wrap_chain_names(wrapped)
                    meta = {
                        "menu_key": sel_key,
                        "spec_index": idx,
                        "panel_class": base_cls,
                        "panel_class_path": cls_path,
                        "instance_id": getattr(pnl, "_instance_id", getattr(pnl, "key", pnl.__class__.__name__)),
                        "area": getattr(wrapped, "_area", getattr(pnl, "_area", "body")),
                        "wrappers": wrappers_chain,                 # np. ["HeaderWrapperPanel", "ExpandableWrapperPanel", ...]
                        "control_spec": getattr(wrapped, "control_spec", lambda: {})(),  # zmergowany spec
                    }
                    WRAPS.put(meta)
                except Exception:
                    D.dbg_exc("WRAPS.put")

                wrapped.render()
                set_object_status(
                    object_type="panel",
                    object_id=str(getattr(pnl, "_instance_id", cls_path or f"spec-{idx}")),
                    level="SUCCESS",
                    message="Panel rendered successfully.",
                    source="ui_sac",
                    tag="panel-render",
                    extra={"class": cls_path, "menu_key": sel_key, "area": getattr(wrapped, "_area", "body")},
                )
            except Exception as e:
                message = f"Panel render failed for {cls_path}: {e!r}"
                st.error(
                    _tr(
                        "Panel render failed for {class_path}: {error}",
                        class_path=cls_path,
                        error=repr(e),
                    )
                )
                emit(
                    "ui.panel.render.failed",
                    message=message,
                    level="ERROR",
                    source="ui_sac",
                    object_type="panel",
                    object_id=str(getattr(pnl, "_instance_id", cls_path or f"spec-{idx}")),
                    tag="panel-render",
                    payload={
                        "class": cls_path,
                        "menu_key": sel_key,
                        "spec_index": idx,
                        "layout": self.layout_name,
                        "error_type": e.__class__.__name__,
                    },
                )
                D.dbg_exc(f"RENDER[{idx}]") 

        global_specs = list((self.layout or {}).get("global") or [])  # GET 190
        if global_specs:
            D.dbg(f"RENDER: global panels = {len(global_specs)}")
            for gidx, gspec in enumerate(global_specs):
                gcls  = gspec.get("class", "")  # GET 191
                gwrap = list(gspec.get("wrappers") or [])  # GET 192
                D.dbg(f"RENDER[global:{gidx}]: class={gcls}")
    
                try:
                    gpnl = resolve_panel_from_spec(
                        gspec, self.state,
                        menu_key="__global__", spec_index=gidx, layout_name=self.layout_name
                    )
                except Exception as e:
                    message = f"Global panel class not found: {gcls} ({e!r})"
                    st.error(
                        _tr(
                            "Global panel class not found: {class_path} ({error})",
                            class_path=gcls,
                            error=repr(e),
                        )
                    )
                    emit(
                        "ui.global_panel.resolve.failed",
                        message=message,
                        level="ERROR",
                        source="ui_sac",
                        object_type="panel",
                        object_id=gcls or f"global-{gidx}",
                        tag="panel-resolve",
                        payload={"spec_index": gidx, "layout": self.layout_name, "error_type": e.__class__.__name__},
                    )
                    D.dbg_exc("global.resolve")
                    continue
    
                try:
                    gwrapped = apply_wrappers(
                        gpnl, gwrap, self.state,
                        class_map=self._class_map,
                        on_wrap=lambda name, dotted, args: D.dbg(f"wrap-step[global]: {name} -> {dotted} args={D.ascii_repr(args)}"),
                    )
                except Exception as e:
                    message = f"Failed to apply wrappers to global panel {gcls}: {e!r}"
                    st.error(
                        _tr(
                            "Failed to apply wrappers to global panel {class_path}: {error}",
                            class_path=gcls,
                            error=repr(e),
                        )
                    )
                    emit(
                        "ui.global_panel.wrap.failed",
                        message=message,
                        level="ERROR",
                        source="ui_sac",
                        object_type="panel",
                        object_id=gcls or f"global-{gidx}",
                        tag="panel-wrap",
                        payload={"spec_index": gidx, "layout": self.layout_name, "error_type": e.__class__.__name__},
                    )
                    D.dbg_exc("global.wrap")
                    continue
    
                # (opcjonalnie) rejestrować global do WRAPS? Zwykle nie trzeba,
                # ale jeśli chcesz pokazywać także w ControlPanel:
                try:
                    def _wrap_chain_names(obj):
                        chain = []; cur = obj
                        while hasattr(cur, "inner"):
                            chain.append(cur.__class__.__name__); cur = cur.inner
                        return chain, cur.__class__.__name__
                    chain, base = _wrap_chain_names(gwrapped)
                    meta = {
                        "menu_key": "__global__",
                        "spec_index": gidx,
                        "panel_class": base,
                        "panel_class_path": gcls,
                        "instance_id": getattr(gpnl, "_instance_id", gpnl.__class__.__name__),
                        "area": getattr(gwrapped, "_area", getattr(gpnl, "_area", "body")),
                        "wrappers": chain,
                        "control_spec": getattr(gwrapped, "control_spec", lambda: {})(),
                    }
                    WRAPS.put(meta)
                except Exception:
                    D.dbg_exc("global.WRAPS")
    
                # <— BĘDZIE NA DOLE, BO RYSUJEMY PO WSZYSTKIM
                try:
                    gwrapped.render()
                    set_object_status(
                        object_type="panel",
                        object_id=str(getattr(gpnl, "_instance_id", gcls or f"global-{gidx}")),
                        level="SUCCESS",
                        message="Global panel rendered successfully.",
                        source="ui_sac",
                        tag="panel-render",
                        extra={"class": gcls, "layout": self.layout_name, "area": getattr(gwrapped, "_area", "body")},
                    )
                except Exception as exc:
                    message = f"Global panel render failed for {gcls}: {exc!r}"
                    st.error(
                        _tr(
                            "Global panel render failed for {class_path}: {error}",
                            class_path=gcls,
                            error=repr(exc),
                        )
                    )
                    emit(
                        "ui.global_panel.render.failed",
                        message=message,
                        level="ERROR",
                        source="ui_sac",
                        object_type="panel",
                        object_id=str(getattr(gpnl, "_instance_id", gcls or f"global-{gidx}")),
                        tag="panel-render",
                        payload={
                            "class": gcls,
                            "spec_index": gidx,
                            "layout": self.layout_name,
                            "error_type": exc.__class__.__name__,
                        },
                    )
                    D.dbg_exc("global.render")
