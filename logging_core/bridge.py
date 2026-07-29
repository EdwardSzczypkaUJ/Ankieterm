# core/bridge.py
from __future__ import annotations
from core.log_bridge import LogBridge as LogBridge
from core.log_bridge import safe_object_id as safe_object_id

class StatusBridge(LogBridge):
    """Zachowujemy alias dla kompatybilności — wszystko załatwia LogBridge."""
    pass
