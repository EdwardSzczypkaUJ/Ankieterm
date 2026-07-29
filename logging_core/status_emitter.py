# logging_core/status_emitter.py
from __future__ import annotations
from typing import Optional
from core.event_bus import EventBus
from core import status as S
from core.log_bridge import safe_object_id

class StatusEmitter:
    def __init__(self, bus: EventBus):
        self.bus = bus

    def upsert(
        self,
        object_type: str,
        object_id: str,
        level: str,
        message: str,
        *,
        comment: str = "",
        tag: str = "",
        source: str = "emitter",
    ) -> None:
        S.upsert(object_type, object_id, level, message, comment=comment, tag=tag, source=source)

    # Wygoda: upsert(self, obj, ...) gdzie obj to instancja
    def upsert_for(
        self,
        obj,
        level: str,
        message: str,
        *,
        comment: str = "",
        tag: str = "",
        source: str = "emitter",
    ) -> None:
        ot, oid = safe_object_id(obj)
        S.upsert(ot, oid, level, message, comment=comment, tag=tag, source=source)
