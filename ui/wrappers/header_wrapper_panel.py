from __future__ import annotations
from typing import Dict, Any

from core.shared_var import SharedVar
from .base_wrapper_panel import BaseWrapperPanel
from ui.widgets import Widgets as W  # NEW: use our widgets


class HeaderWrapperPanel(BaseWrapperPanel):
    def __init__(
        self,
        inner,
        state=None,
        *,
        default_title: str = "",
        default_icon: str = "",
        level: int = 3,
        **kwargs,
    ):
        super().__init__(inner, state=state)
        self._def_title = str(default_title or "")
        self._def_icon  = str(default_icon or "")
        self._def_level = int(level or 3)

        self._title = SharedVar(self.key("title"), default=self._def_title, persist=True)
        self._icon  = SharedVar(self.key("icon"),  default=self._def_icon,  persist=True)
        self._level = SharedVar(self.key("level"), default=self._def_level, persist=True)

    def render(self, **kwargs) -> None:
        title = self._title.get(trace="SVGET_0260") or self._def_title  # GET 538
        icon  = self._icon.get(trace="SVGET_0261")  or self._def_icon  # GET 539
        lvl   = self._level.get(trace="SVGET_0262") or self._def_level  # GET 540

        # Layout (body/sidebar) is handled by LayoutWrapperPanel;
        # here we just render a translated header in the current context.
        W.header(title=title, icon=icon, level=lvl)

        if hasattr(self.inner, "render"):
            self.inner.render(**kwargs)

    def control_spec(self) -> Dict[str, Any]:
        s = dict(super().control_spec())
        s.update({
            "Header • Title": {
                "type": "text",
                "shared": self._title.name(),
                "default": self._def_title,
            },
            "Header • Icon": {
                "type": "text",
                "shared": self._icon.name(),
                "default": self._def_icon,
            },
            "Header • Level": {
                "type": "number",
                "shared": self._level.name(),
                "default": self._def_level,
            },
        })
        return s
