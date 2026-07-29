# logging_core/event_emitter.py
from __future__ import annotations
from typing import Any, Dict, Iterable
from core import event_bus as E
from core.safe_mask import mask_value, DEFAULT_SENSITIVE_KEYS

class EventEmitter:
    def __init__(self, source: str = "emitter"):
        self.source = source

    def emit(self, topic: str, payload: Dict[str, Any] | None = None, *, level: str = "INFO",
             object_type: str = "", object_id: str = "", mask_keys: Iterable[str] = DEFAULT_SENSITIVE_KEYS):
        E.publish(topic, mask_value(payload or {}, sensitive_keys=mask_keys), level=level, source=self.source,
                  object_type=object_type, object_id=object_id)
