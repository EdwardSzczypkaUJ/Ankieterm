from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Pattern, Tuple

from core import debug as D
from core.safe_mask import DEFAULT_SENSITIVE_KEYS, mask_value

__all__ = [
    "Event",
    "EventBus",
    "publish",
    "subscribe",
    "unsubscribe",
    "history",
    "set_history_limit",
    "clear_history",
]


@dataclass(slots=True)
class Event:
    topic: str
    payload: Dict[str, Any] = field(default_factory=dict)
    ts: float = field(default_factory=time.time)
    level: str = "INFO"
    source: str = "event"
    object_type: str = ""
    object_id: str = ""


class EventBus:
    """Small, thread-safe synchronous pub/sub bus with bounded history."""

    def __init__(self, history_limit: int = 2000) -> None:
        self._subs: List[Tuple[Callable[[Event], None], Optional[Pattern[str]], Optional[str]]] = []
        self._lock = threading.RLock()
        self._hist: List[Event] = []
        self._limit = max(1, int(history_limit))

    def set_history_limit(self, value: int) -> None:
        with self._lock:
            self._limit = max(1, int(value))
            self._hist = self._hist[-self._limit :]

    def subscribe(self, pattern: str | Pattern[str], handler: Callable[[Event], None]) -> None:
        if not callable(handler):
            raise TypeError("handler must be callable")
        regex: Optional[Pattern[str]] = None
        exact: Optional[str] = None
        if isinstance(pattern, str):
            if "*" in pattern or "?" in pattern:
                regex = re.compile("^" + re.escape(pattern).replace(r"\*", ".*").replace(r"\?", ".") + "$")
            else:
                exact = pattern
        else:
            regex = pattern
        with self._lock:
            entry = (handler, regex, exact)
            if entry not in self._subs:
                self._subs.append(entry)

    def unsubscribe(self, handler: Callable[[Event], None]) -> None:
        with self._lock:
            self._subs = [entry for entry in self._subs if entry[0] is not handler]

    def publish(self, event: Event) -> None:
        with self._lock:
            self._hist.append(event)
            self._hist = self._hist[-self._limit :]
            subscribers = list(self._subs)
        D.dbg(f"[EVENT] {event.topic} ({event.level}) {event.payload.get('message', '')}")
        for handler, regex, exact in subscribers:
            try:
                if regex is not None and regex.match(event.topic):
                    handler(event)
                elif exact is not None and exact == event.topic:
                    handler(event)
            except Exception as exc:
                D.error(f"[EVENT] subscriber failed on {event.topic}: {exc}")

    def history(self) -> List[Event]:
        with self._lock:
            return list(self._hist)

    def clear_history(self) -> None:
        with self._lock:
            self._hist.clear()


_BUS = EventBus()


def publish(
    topic: str,
    payload: Dict[str, Any] | None = None,
    *,
    level: str = "INFO",
    source: str = "event",
    object_type: str = "",
    object_id: str = "",
    mask_keys=DEFAULT_SENSITIVE_KEYS,
) -> Event:
    masked = mask_value(payload or {}, sensitive_keys=mask_keys) if payload else {}
    event = Event(
        topic=str(topic),
        payload=masked,
        level=str(level),
        source=str(source),
        object_type=str(object_type),
        object_id=str(object_id),
    )
    _BUS.publish(event)
    return event


def subscribe(pattern: str | Pattern[str], handler: Callable[[Event], None]) -> None:
    _BUS.subscribe(pattern, handler)


def unsubscribe(handler: Callable[[Event], None]) -> None:
    _BUS.unsubscribe(handler)


def history() -> List[Event]:
    return _BUS.history()


def set_history_limit(value: int) -> None:
    _BUS.set_history_limit(value)


def clear_history() -> None:
    _BUS.clear_history()
