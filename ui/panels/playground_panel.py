from __future__ import annotations
from .base_panel import BasePanel
import streamlit as st
from ui.widgets import Widgets as W
from core.shared_var import SharedVar

from core import status as S
from core.i18n import _tr


class PlaygroundPanel(BasePanel):
    key = "playground"
    def render(self, **kwargs) -> None:
        st.caption(_tr("Playground — values synchronized through SharedVar."))
        txt = W.text(self,   label="Text",   var=SharedVar("shared.demo.text",   default="Hello", persist=True))
        sel = W.select(self, label="Choice", var=SharedVar("shared.demo.choice", default="A",     persist=True), options=["A","B","C"])
        tog = W.toggle(self, label="Flag",   var=SharedVar("shared.demo.flag",   default=False,   persist=True))
        st.code(f"text={txt.value()}  choice={sel.value()}  toggle={tog.value()}")

        temp1 =  "Ala"
        temp2 =  "Kot"
        label = _tr(f"[{temp1}] is [{temp2}]")
        st.caption(label)

        # pierwszy stan
        #S.upsert("pair","BTCUSDT","INFO","Heartbeat OK", source="watchdog", tag="health")
        # zmiana (utworzy rekord przejścia)
        #S.upsert("pair","BTCUSDT","WARNING","Heartbeat LATE (4s)", source="watchdog", tag="health", comment="delay=4.1s")
        # ponowna zmiana
        #S.upsert("pair","BTCUSDT","SUCCESS","Heartbeat OK", source="watchdog", tag="health")