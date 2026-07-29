from __future__ import annotations

from core.app_state import AppState
from ui.panels.debug_console_panel import DebugConsolePanel

state = AppState.instance()
state.set("debug.active", False)
state.set("debug.autorefresh", False)
panel = DebugConsolePanel(state)
panel._instance_id = "tests.debug_console"
panel._key_slot = "tests.debug_console"
panel._area = "body"
panel.render()
