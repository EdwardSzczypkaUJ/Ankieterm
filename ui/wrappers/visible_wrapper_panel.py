# ui/wrappers/visible_wrapper_panel.py
from __future__ import annotations

from typing import Any, Dict

from .base_wrapper_panel import BaseWrapperPanel
from core.shared_var import SharedVar
from core import debug as D


class VisibleWrapperPanel(BaseWrapperPanel):
    """
    Wrapper controlling visibility of the inner panel via SharedVar "show".

    - Inherits _instance_id and _key_slot from the inner panel.
    - Own SharedVar:
        <InstanceID>.show
    """

    def __init__(
        self,
        inner: Any,
        state: Any = None,
        *,
        show_default: bool = True,
        _area: str | None = None,
    ) -> None:
        # Initialize BaseWrapperPanel (copies _instance_id, _key_slot)
        super().__init__(inner, state=state, _area=_area)

        # Nice name for debug
        self._name = getattr(inner, "_instance_id", inner.__class__.__name__)

        self._show_default = bool(show_default)
        self._show_var = SharedVar(
            self.key("show"),
            default=self._show_default,
            persist=True,
        )

    @property
    def name(self) -> str:
        return getattr(self, "_name", self.__class__.__name__)

    # --------- control_spec: merge with parent + add one toggle ----------
    def control_spec(self) -> Dict[str, Dict[str, Any]]:
        """
        Merge parent's control_spec (inner panel + other wrappers)
        and add a short "Show panel" toggle for this wrapper.
        """
        spec = dict(super().control_spec())

        label = "Show panel"   # short, will be grouped by ControlPanel anyway
        spec[label] = {
            "type": "toggle",
            "shared": self._show_var.name(),
            "default": bool(self._show_var.get(trace="SVGET_0269")),  # GET 547
        }
        return spec

    def render(self) -> None:
        show = bool(self._show_var.get(trace="SVGET_0270"))  # GET 548
        D.dbg(f"[Visible] {self.name} show={show}")

        if not show:
            return

        self.inner.render()
