from __future__ import annotations

import streamlit as st

from core.i18n import _tr
from core.shared_var import SharedVar
from ui.panels.base_panel import BasePanel
from ui.widgets import Widgets as W


class SharedValuesTestPanel(BasePanel):
    """Diagnostic panel demonstrating two-way SharedVar synchronization.

    The panel deliberately exposes both a human-readable widget label and the
    technical SharedVar key.  This makes the test useful even when a theme,
    translation catalog, or wrapper title has been customized by the user.
    Multiple instances bind to the same three SharedVars, so editing one view
    must update the other view after the normal Streamlit rerun.
    """

    key = "shared-values-test"

    _TEXT_KEY = "shared.demo.text"
    _CHOICE_KEY = "shared.demo.choice"
    _FLAG_KEY = "shared.demo.flag"

    def __init__(
        self,
        state=None,
        instance_id: str | None = None,
        *,
        view_name: str = "A",
        description: str = "",
    ) -> None:
        super().__init__(state=state, instance_id=instance_id)
        self.view_name = str(view_name or "A").strip() or "A"
        self.description = str(description or "").strip()
        self._text = SharedVar(self._TEXT_KEY, default="Hello", persist=True)
        self._choice = SharedVar(self._CHOICE_KEY, default="A", persist=True)
        self._flag = SharedVar(self._FLAG_KEY, default=False, persist=True)

    @staticmethod
    def _technical_name(label: str, shared_key: str) -> None:
        # This line is intentionally rendered directly instead of being sent to
        # the automatic translator: the SharedVar identifier is application
        # metadata and must remain byte-for-byte stable.
        st.markdown(
            f"**{_tr(label)}**  \n"
            f"<span style='font-size:0.82rem; opacity:0.78'>SharedVar: "
            f"<code>{shared_key}</code></span>",
            unsafe_allow_html=True,
        )

    def render(self, **kwargs) -> None:
        st.caption(f"{_tr('Synchronized view')}: {self.view_name}")
        W.caption(
            self,
            self.description
            or "The widgets below share exactly the same values with the other test view.",
        )

        self._technical_name("Shared text", self._TEXT_KEY)
        text_handle = W.text(
            self,
            label="Shared text",
            var=self._text,
            default="Hello",
            widget_id=f"shared-values-{self.view_name}-text",
            help="Edit the value here and verify that the other Shared Values view receives it.",
        )

        self._technical_name("Shared choice", self._CHOICE_KEY)
        choice_handle = W.select(
            self,
            label="Shared choice",
            var=self._choice,
            options=["A", "B", "C"],
            default="A",
            widget_id=f"shared-values-{self.view_name}-choice",
        )

        self._technical_name("Shared flag", self._FLAG_KEY)
        flag_handle = W.toggle(
            self,
            label="Shared flag",
            var=self._flag,
            default=False,
            widget_id=f"shared-values-{self.view_name}-flag",
        )

        with W.expander(self, "Current synchronized state", expanded=False):
            st.json(
                {
                    "view": self.view_name,
                    self._TEXT_KEY: text_handle.value(),
                    self._CHOICE_KEY: choice_handle.value(),
                    self._FLAG_KEY: flag_handle.value(),
                },
                expanded=True,
            )
