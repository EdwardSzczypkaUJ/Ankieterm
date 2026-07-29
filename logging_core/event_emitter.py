# logging_core/event_emitter.py
from __future__ import annotations
from typing import Any, Optional
from core.event_bus import EventBus

class EventEmitter:
    def __init__(self, bus: EventBus):
        self.bus = bus

    def publish(
        self,
        topic: str,
        payload: dict[str, Any] | None = None,
        *,
        level: str = "INFO",
        source: str = "emitter",
        object_type: Optional[str] = None,
        object_id: Optional[str] = None,
    ) -> None:
        self.bus.publish(
            topic=topic,
            payload=payload or {},
            level=level,
            source=source,
            object_type=object_type or "",
            object_id=object_id or "",
        )
