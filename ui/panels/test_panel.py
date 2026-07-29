from __future__ import annotations

import streamlit as st

from core.i18n import _tr
from ui.panels.base_panel import BasePanel


class TestPanel(BasePanel):
    key = "test"

    def render(self, **kwargs) -> None:
        st.write(_tr("Hello from TestPanel"))
