from __future__ import annotations

import json
import os
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Dict, Optional, Set

from core import debug as D


DISK_PERSIST_ENABLED = True


@dataclass
class AppState:
    """Thread-safe process state with an opt-in persistent subset.

    The on-disk schema remains compatible with the legacy implementation:
    ``{"data": {...}, "keys": [...]}``.  Writes are atomic, so interruption
    cannot leave a partially written JSON file.
    """

    _instance: ClassVar["AppState | None"] = None

    _store: Dict[str, Any] = field(default_factory=dict)
    _persistent_keys: Set[str] = field(default_factory=set, repr=False)
    _persist_path: Optional[str] = None
    _loaded_path: Optional[str] = None
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    _last_saved_keys: Set[str] = field(default_factory=set, repr=False)

    @classmethod
    def instance(cls) -> "AppState":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def configure(cls, persist_path: Optional[str]) -> "AppState":
        instance = cls.instance()
        normalized = str(Path(persist_path).expanduser()) if persist_path else None
        with instance._lock:
            instance._persist_path = normalized
            if DISK_PERSIST_ENABLED and normalized and instance._loaded_path != normalized:
                instance._load_from_disk()
        return instance

    @property
    def lock(self) -> threading.RLock:
        return self._lock

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._store.get(key, default)

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._store[str(key)] = value

    def is_persistent(self, key: str) -> bool:
        with self._lock:
            return str(key) in self._persistent_keys

    def set_persistent(self, key: str, persistent: bool) -> None:
        normalized = str(key)
        changed = False
        with self._lock:
            if persistent and normalized not in self._persistent_keys:
                self._persistent_keys.add(normalized)
                changed = True
            elif not persistent and normalized in self._persistent_keys:
                self._persistent_keys.remove(normalized)
                changed = True
        if changed:
            self.save()

    def _load_from_disk(self) -> None:
        path_value = self._persist_path
        self._loaded_path = path_value
        if not DISK_PERSIST_ENABLED or not path_value:
            return
        path = Path(path_value)
        if not path.is_file():
            return
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("state file must contain a JSON object")
            file_store = payload.get("data") or {}
            file_keys = payload.get("keys") or []
            if not isinstance(file_store, dict) or not isinstance(file_keys, list):
                raise ValueError("invalid state file structure")
            self._store.update(file_store)
            self._persistent_keys = {str(key) for key in file_keys}
            self._last_saved_keys = set(self._store)
        except Exception as exc:
            D.error(f"Nie udało się wczytać stanu aplikacji z {path}: {exc}")

    def save(self) -> None:
        if not DISK_PERSIST_ENABLED or not self._persist_path:
            return
        with self._lock:
            path = Path(self._persist_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            current_keys = set(self._store)
            new_keys = current_keys - self._last_saved_keys
            if new_keys and D.is_active():
                D.dbg_kv("AppState.new_keys", sorted(new_keys))
            self._last_saved_keys = current_keys
            payload = {
                "data": {key: self._store.get(key) for key in sorted(self._persistent_keys)},
                "keys": sorted(self._persistent_keys),
            }
            serialized = json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n"

            fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
            temporary = Path(temporary_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(serialized)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, path)
            except Exception as exc:
                D.error(f"Nie udało się zapisać stanu aplikacji do {path}: {exc}")
            finally:
                temporary.unlink(missing_ok=True)
