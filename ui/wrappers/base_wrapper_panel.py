# ui/wrappers/base_wrapper_panel.py
from __future__ import annotations
from typing import Any, Dict

from ui.panels.base_panel import BasePanel


class BaseWrapperPanel(BasePanel):
    """
    Base for all wrapper panels.

    - wraps another panel (`inner`)
    - shares `_instance_id` with the inner panel (so all wrappers in the chain
      use exactly the same logical panel ID for widget keys)
    - delegates `render()` and `control_spec()` by default
    """

    def __init__(self, inner, state=None, _area: str | None = None, **kwargs) -> None:
        # Call BasePanel with state only
        super().__init__(state=state)

        # The panel we wrap
        self.inner = inner

        # Share instance id with the inner-most panel if it has one
        if hasattr(inner, "_instance_id"):
            self._instance_id = inner._instance_id

        # Area hint (body/sidebar) – propagated by wrapper_manager
        if _area is not None:
            self._area = _area

        # Optional: stable key-slot for the whole chain
        if not hasattr(self, "_key_slot") and hasattr(inner, "_key_slot"):
            self._key_slot = inner._key_slot

    # --- default delegation ---

    def render(self, **kwargs) -> None:
        if hasattr(self.inner, "render"):
            self.inner.render(**kwargs)

    def control_spec(self) -> Dict[str, Any]:
        base: Dict[str, Any] = {}
        if hasattr(self.inner, "control_spec"):
            try:
                base = dict(self.inner.control_spec() or {})
            except Exception:
                base = {}
        return base
