# ui/wrappers/expandable_wrapper_panel.py
from __future__ import annotations
from typing import Dict, Any
import streamlit as st
from core.shared_var import SharedVar
from .base_wrapper_panel import BaseWrapperPanel
from ui.widgets import Widgets as W

class ExpandableWrapperPanel(BaseWrapperPanel):
    def __init__(self, inner, state=None, *, default_label: str = "", expanded_default: bool = False, **kwargs):
        super().__init__(inner, state=state)
        self._lbl = SharedVar(self.key("label"),    default=str(default_label or ""), persist=True)
        self._exp = SharedVar(self.key("expanded"), default=bool(expanded_default),   persist=True)

    def render(self, **kwargs):
        #tgt = st.sidebar if self._resolved_area() == "sidebar" else st
        label = self._lbl.get(trace="SVGET_0258") or " "  # GET 536
        expanded = bool(self._exp.get(trace="SVGET_0259") or False)  # GET 537
        try:
            #with st.expander(label, expanded=expanded):
            with W.expander(self, label, expanded=expanded):
                self.inner.render(**kwargs)
        except Exception:
            W.caption(self,label)
            if hasattr(self.inner, "render"):
                self.inner.render(**kwargs)

    def control_spec(self) -> Dict[str, Any]:
        s = dict(super().control_spec())
        s.update({
            "Expandable • Label":    {"type": "text",   "shared": self._lbl.name(), "default": ""},
            "Expandable • Expanded": {"type": "toggle", "shared": self._exp.name(), "default": False},
        })
        return s
