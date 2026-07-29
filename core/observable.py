from __future__ import annotations
from typing import Any, Callable, List, Dict
import logging

class Observable:
    """
    Lekki obserwator operujący na wspólnym store (dict).
    Nie dotyka pliku – tylko pamięć; zapisem zarządza AppState.
    """
    def __init__(self, store: Dict[str, Any], key: str, initial: Any = None):
        self._store = store
        self._key = key
        if initial is not None and key not in store:
            store[key] = initial
        self._subs: List[Callable[[Any], None]] = []

    def get(self) -> Any:
        return self._store.get(self._key)  # GET 142

    def set(self, value: Any) -> None:
        old = self._store.get(self._key)  # GET 143
        self._store[self._key] = value
        if old != value:
            for fn in list(self._subs):
                try:
                    fn(value)
                except Exception:
                    logging.getLogger(__name__).exception("Observable subscriber failed for %s", self._key)

    def subscribe(self, fn: Callable[[Any], None]) -> None:
        if fn not in self._subs:
            self._subs.append(fn)

    def unsubscribe(self, fn: Callable[[Any], None]) -> None:
        if fn in self._subs:
            self._subs.remove(fn)
