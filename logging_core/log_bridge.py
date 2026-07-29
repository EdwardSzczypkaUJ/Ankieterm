# core/log_bridge.py
from __future__ import annotations
from typing import Any, Tuple, Dict
from core import debug as D
from core import status as S
from core import event_bus as E

__all__ = ["LogBridge", "DEFAULT_LOGGER_NAME", "safe_object_id"]

DEFAULT_LOGGER_NAME = "app"

_LEVEL_METHOD = {
    "DEBUG": D.dbg,
    "INFO":  D.info,
    "WARNING": D.warn,
    "ERROR": D.error,
    "CRITICAL": D.error,
}

def _log_console(level: str, text: str) -> None:
    fn = _LEVEL_METHOD.get((level or "INFO").upper(), D.info)  # GET 220
    fn(text)

def safe_object_id(obj: Any) -> Tuple[str, str]:
    t = (getattr(obj, "__class__", type(obj)).__name__) or "Object"
    for attr in ("id", "name", "symbol", "key", "uid"):
        if hasattr(obj, attr):
            try:
                v = getattr(obj, attr)
                if v is not None:
                    return str(t), str(v)
            except Exception:
                print("err 101")
                pass
    try:
        s = str(obj)
        if len(s) > 80:
            s = s[:77] + "…"
        return str(t), s
    except Exception:
        return str(t), "?"

class LogBridge:
    def __init__(self, logger_name: str = DEFAULT_LOGGER_NAME) -> None:
        self.logger = logger_name

    # ---- eventy/logi ----
    def log(self, level: str, text: str) -> None:
        _log_console(level, text)

    def log_call(self, func: str, args_masked: str) -> None:
        D.dbg(f"[CALL] {func}({args_masked})")

    def log_return(self, func: str, ret_masked: str) -> None:
        D.dbg(f"[RET ] {func} -> {ret_masked}")

    def log_raise(self, func: str, exc: str) -> None:
        D.error(f"[EXC ] {func} !! {exc}")

    # ---- statusy ----
    def upsert_for_object(self, obj: Any, level: str, message: str, comment: str = "", *, tag: str = "", source: str = "decorator") -> None:
        ot, oid = safe_object_id(obj)
        S.upsert(ot, oid, level, message, comment=comment, tag=tag, source=source)

    # ---- eventy ----
    def emit_event(self, topic: str, payload: Dict[str, Any] | None = None, *, level: str = "INFO", source: str = "decorator", obj: Any | None = None) -> None:
        ot = oid = ""
        if obj is not None:
            ot, oid = safe_object_id(obj)
        E.publish(topic, payload or {}, level=level, source=source, object_type=ot, object_id=oid)
