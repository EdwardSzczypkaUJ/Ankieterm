from __future__ import annotations

from typing import Any, Callable

from core import debug as D
from core.app_state import AppState
from core.observable import Observable


class SharedVar:
    """A typed-by-convention value shared through the application state.

    The public API is backward compatible with the original implementation,
    including the optional ``trace`` keyword.  Diagnostic events are emitted
    only when debug mode is active; normal use is silent and inexpensive.
    """

    def __init__(self, name: str, default: Any = None, persist: bool = False):
        if not str(name).strip():
            raise ValueError("SharedVar name cannot be empty")
        self._name = str(name)
        self._state = AppState.instance()

        if self._name not in self._state._store and default is not None:
            self._state.set(self._name, default)
        if persist:
            self._state.set_persistent(self._name, True)

        initial = self._state.get(self._name, default)
        self._obs = Observable(self._state._store, self._name, initial)

    def get(self, default: Any = None, *, trace: str = "") -> Any:
        value = self._state.get(self._name, default)
        if D.is_active():
            D.dbg_kv(
                "sharedvar.get",
                {"name": self._name, "value_repr": repr(value), "trace": trace},
            )
        return value

    def set(self, value: Any, *, trace: str = "") -> None:
        old_value = self._state.get(self._name)
        self._obs.set(value)
        if D.is_active():
            D.dbg_kv(
                "sharedvar.set",
                {
                    "name": self._name,
                    "old_repr": repr(old_value),
                    "new_repr": repr(value),
                    "trace": trace,
                },
            )
        if self._state.is_persistent(self._name):
            self._state.save()

    def ensure_default(self, default: Any) -> "SharedVar":
        if self._name not in self._state._store:
            self._obs.set(default)
            if self._state.is_persistent(self._name):
                self._state.save()
        return self

    def subscribe(self, fn: Callable[[Any], None]) -> None:
        self._obs.subscribe(fn)

    def unsubscribe(self, fn: Callable[[Any], None]) -> None:
        self._obs.unsubscribe(fn)

    def set_persist(self, persistent: bool) -> None:
        self._state.set_persistent(self._name, bool(persistent))

    def is_persistent(self) -> bool:
        return self._state.is_persistent(self._name)

    def name(self) -> str:
        return self._name

    @property
    def key(self) -> str:
        return self._name

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        if not args and not kwargs:
            return self.get()
        if len(args) == 1 and not kwargs:
            self.set(args[0])
            return self.get()
        raise TypeError(
            "SharedVar.__call__ supports zero arguments for get or one positional argument for set"
        )
