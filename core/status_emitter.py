# logging_core/status_emitter.py
from __future__ import annotations
from typing import Any
from core import status as S
from core.log_bridge import safe_object_id
from core.safe_mask import mask_value, DEFAULT_SENSITIVE_KEYS

class StatusEmitter:
    def __init__(self, source: str = "emitter"):
        self.source = source

    def upsert_for(self, obj: Any, level: str, message: str, *, tag: str = "", comment: str = "", mask_keys=DEFAULT_SENSITIVE_KEYS):
        ot, oid = safe_object_id(obj)
        S.upsert(ot, oid, level, str(mask_value(message, sensitive_keys=mask_keys, str_detect=True)),
                 tag=tag, comment=str(mask_value(comment, sensitive_keys=mask_keys, str_detect=True)), source=self.source)
