from __future__ import annotations
from typing import Dict, Any
import streamlit as st
from core.shared_var import SharedVar
from .base_wrapper_panel import BaseWrapperPanel

def _set_area_deep(obj, value: str) -> None:
    """Wbija _area w całym łańcuchu (self, inner, base) defensywnie."""
    try:
        setattr(obj, "_area", value)
    except Exception:
        pass
    cur = getattr(obj, "inner", None)
    seen = set()
    while cur and id(cur) not in seen:
        seen.add(id(cur))
        try:
            setattr(cur, "_area", value)
        except Exception:
            pass
        cur = getattr(cur, "inner", None)

def _sanitize_area(x: str | None, fallback: str = "body") -> str:
    x = (x or fallback).strip().lower()
    return x if x in ("body", "sidebar") else fallback

class LayoutWrapperPanel(BaseWrapperPanel):
    """
    Wymusza obszar renderu + opcjonalny container().
    Args:
      - area:         'body' | 'sidebar' (startowa wartość)
      - default_area: fallback jeśli brak area
      - container:    bool, domyślnie True
    """
    def __init__(self, inner, state=None, area: str | None = None, default_area: str = "body", container: bool = True, **kwargs):
        super().__init__(inner, state=state)

        # SharedVars – żeby dało się sterować zza ControlPanelu:
        self._area_var   = SharedVar(self.key("area"), default=_sanitize_area(area or default_area), persist=True)
        self._cont_var   = SharedVar(self.key("container"), default=bool(container), persist=True)

        # Ustaw startowe _area na łańcuchu:
        _set_area_deep(self.inner, self._area_var.get(trace="SVGET_0263"))  # GET 541

    def _target(self):
        area = _sanitize_area(self._area_var.get(trace="SVGET_0264"))  # GET 542
        return st.sidebar if area == "sidebar" else st

    def render(self, **kwargs) -> None:
        # Za każdym renderem bierz aktualną wartość i wbij na łańcuch (jeśli ktoś przełączył obszar)
        cur_area = _sanitize_area(self._area_var.get(trace="SVGET_0265"))  # GET 543
        _set_area_deep(self, cur_area)
        _set_area_deep(self.inner, cur_area)

        tgt = self._target()
        use_container = bool(self._cont_var.get(trace="SVGET_0266"))  # GET 544

        if use_container:
            with tgt.container():
                if hasattr(self.inner, "render"):
                    self.inner.render(**kwargs)
        else:
            if hasattr(self.inner, "render"):
                self.inner.render(**kwargs)

    def control_spec(self) -> Dict[str, Any]:
        s = dict(super().control_spec())
        s.update({
            "Layout • Area": {
                "type": "select",
                "options": ["body", "sidebar"],
                "shared": self._area_var.name(),
                "default": self._area_var.get(trace="SVGET_0267"),  # GET 545
            },
            "Layout • Container": {
                "type": "toggle",
                "shared": self._cont_var.name(),
                "default": bool(self._cont_var.get(trace="SVGET_0268")),  # GET 546
            },
        })
        return s
