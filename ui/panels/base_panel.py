# ui/panels/base_panel.py
from __future__ import annotations
from typing import Any, ClassVar, Dict


class BasePanel:
    """
    Base class for all panels.

    Responsibilities:
    - holds `state`
    - defines a stable `_instance_id` per instance
    - defines a stable `_key_slot` used for widget key scoping
    - exposes `control_spec()` for ControlPanel
    """

    key: ClassVar[str] = "panel"
    _global_counter: ClassVar[int] = 0

    def __init__(self, state: Any = None, instance_id: str | None = None) -> None:
        self.state = state

        # Stable instance ID:
        #   - if provided explicitly -> use it
        #   - else auto-generate once
        if instance_id is not None:
            self._instance_id = str(instance_id)
        elif not hasattr(self, "_instance_id"):
            BasePanel._global_counter += 1
            self._instance_id = f"{self.__class__.__name__}.{BasePanel._global_counter}"

        # Stable key-slot used by Widgets._ctx
        if not hasattr(self, "_key_slot"):
            self._key_slot = f"panel:{self._instance_id}"

    # default: no controls
    def control_spec(self) -> Dict[str, Any]:
        return {}

    # ------------------------------------------------------------------
    def key(self, name: str) -> str:
        """
        Build a namespaced key for SharedVar.

        Example:
            self._instance_id = "AboutPanel.1"
            self.key("title") -> "AboutPanel.1.title"
        """
        base = getattr(self, "_instance_id", self.__class__.__name__)
        return f"{base}.{name}"
