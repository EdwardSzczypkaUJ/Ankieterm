# core/status.py
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Iterable, Tuple, Any
import threading
import time

# =========================
# Public constants / defaults
# =========================

_DEFAULT_LEVELS: List[str] = [
    "DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "CRITICAL"
]

_DEFAULT_THEME: Dict[str, Dict[str, str]] = {
    "DEBUG":    {"fg": "#e5e7eb", "bg": "#374151"},
    "INFO":     {"fg": "#c7d2fe", "bg": "#1e293b"},
    "SUCCESS":  {"fg": "#bbf7d0", "bg": "#064e3b"},
    "WARNING":  {"fg": "#fde68a", "bg": "#7c2d12"},
    "ERROR":    {"fg": "#fecaca", "bg": "#7f1d1d"},
    "CRITICAL": {"fg": "#fed7aa", "bg": "#7c2d12"},
}

# =========================
# Data model
# =========================

@dataclass
class StatusRecord:
    ts: float
    level: str
    message: str
    source: str = ""
    object_type: str = ""
    object_id: str = ""
    tag: str = ""
    comment: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)

    # transition metadata (used only when history_mode == "transitions")
    is_transition: bool = False
    prev_level: str = ""
    prev_message: str = ""
    prev_comment: str = ""


# =========================
# Buffer with upsert + optional transitions
# =========================

class _StatusBuffer:
    def __init__(self, max_len: int = 5000) -> None:
        self._buf: List[StatusRecord] = []
        self._idx: Dict[Tuple[str, str, str], int] = {}
        self._lock = threading.RLock()
        self._max_len = max(1, int(max_len))

    def clear(self) -> None:
        with self._lock:
            self._buf.clear()
            self._idx.clear()

    def set_maxlen(self, n: int) -> None:
        with self._lock:
            self._max_len = max(1, int(n))
            # nie tniemy od razu historii — przycięcie nastąpi przy append

    def _append(self, rec: StatusRecord) -> None:
        self._buf.append(rec)
        # soft cap
        over = len(self._buf) - self._max_len
        if over > 0:
            # przycina z lewej; musimy przebudować indeksy
            self._buf = self._buf[over:]
            # rebuild index
            self._idx.clear()
            for i, r in enumerate(self._buf):
                k = (r.object_type, r.object_id, r.source)
                self._idx[k] = i

    def upsert_with_transition(self, rec: StatusRecord, *, history_mode: str = "none") -> Optional[StatusRecord]:
        """
        Upserts last state for (object_type, object_id, source).
        Returns transition record only when `history_mode == "transitions"` and state changed.
        """
        key = (rec.object_type, rec.object_id, rec.source)
        with self._lock:
            prev_i = self._idx.get(key, -1)  # GET 176
            if prev_i < 0:
                # new path
                self._idx[key] = len(self._buf)
                self._append(rec)
                return None

            prev = self._buf[prev_i]
            changed = (prev.level != rec.level) or (prev.message != rec.message) or (prev.comment != rec.comment)

            # overwrite in place
            self._buf[prev_i] = rec
            self._idx[key] = prev_i

            # no history: return None (pure overwrite)
            if not changed or history_mode != "transitions":
                return None

            # append lightweight transition record
            trans = StatusRecord(
                ts=rec.ts,
                level=rec.level,
                message=rec.message,
                source=rec.source,
                object_type=rec.object_type,
                object_id=rec.object_id,
                tag=rec.tag,
                comment=rec.comment,
                extra=rec.extra,
                is_transition=True,
                prev_level=prev.level,
                prev_message=prev.message,
                prev_comment=prev.comment,
            )
            self._append(trans)
            return trans

    def append_event(self, rec: StatusRecord) -> None:
        """Always append (non-upsert) event — telemetry stream."""
        with self._lock:
            self._append(rec)

    def snapshot(self) -> List[StatusRecord]:
        with self._lock:
            return list(self._buf)

    def latest_per_object(self) -> List[StatusRecord]:
        """Return last record for each (object_type, object_id, source)."""
        with self._lock:
            # _idx maps to last index already; preserve chronological order of those items
            if not self._idx:
                return []
            pairs = sorted(self._idx.items(), key=lambda kv: kv[1])
            return [self._buf[i] for _, i in pairs]


# =========================
# Core singleton
# =========================

class _StatusCore:
    def __init__(self) -> None:
        self._active: bool = True
        self._newest_first: bool = True
        self._maxrows: int = 500
        self._levels: List[str] = list(_DEFAULT_LEVELS)

        self._theme: Dict[str, Dict[str, str]] = dict(_DEFAULT_THEME)

        self._scope: str = ""
        self._clear_on_scope_change: bool = True

        # history mode: "none" (default) or "transitions"
        self._history: str = "none"

        self._buf = _StatusBuffer(max_len=10_000)
        self._lock = threading.RLock()

    # ---- configuration ----

    def set_active(self, v: bool) -> None: self._active = bool(v)
    def is_active(self) -> bool: return self._active

    def set_newest_first(self, v: bool) -> None: self._newest_first = bool(v)
    def is_newest_first(self) -> bool: return self._newest_first

    def set_maxrows(self, n: int) -> None:
        self._maxrows = max(1, int(n))
        self._buf.set_maxlen(max(self._maxrows * 20, 5000))  # bufor roboczy większy niż widok

    def get_maxrows(self) -> int: return self._maxrows

    def set_levels(self, levels: Iterable[str]) -> None:
        norm = []
        seen = set()
        for x in (levels or []):
            u = str(x or "").upper().strip()
            if u and u not in seen:
                seen.add(u); norm.append(u)
        self._levels = norm or list(_DEFAULT_LEVELS)

    def levels(self) -> List[str]:
        return list(self._levels)

    def set_theme(self, mapping: Dict[str, Dict[str, str]]) -> None:
        if isinstance(mapping, dict):
            self._theme.update({str(k).upper(): dict(v) for k, v in mapping.items()})

    def get_theme(self) -> Dict[str, Dict[str, str]]:
        return dict(self._theme)

    def set_scope(self, scope: str, *, clear_on_change: bool = True) -> None:
        scope = str(scope or "")
        with self._lock:
            if scope != self._scope and clear_on_change:
                self._buf.clear()
            self._scope = scope
            self._clear_on_scope_change = bool(clear_on_change)

    def get_scope(self) -> str: return self._scope

    def clear(self) -> None:
        self._buf.clear()

    # ---- history mode ----

    def set_history(self, mode: str) -> None:
        mode = (mode or "none").lower()
        if mode not in ("none", "transitions"):
            mode = "none"
        self._history = mode

    def get_history(self) -> str:
        return self._history

    # ---- data access ----

    def items(self) -> List[StatusRecord]:
        data = self._buf.snapshot()
        # cut to maxrows (tail) first
        maxrows = self._maxrows
        if len(data) > maxrows:
            data = data[-maxrows:]
        if self._newest_first:
            data = list(reversed(data))
        return data

    def latest(self) -> List[StatusRecord]:
        data = self._buf.latest_per_object()
        if self._newest_first:
            data = list(reversed(data))
        # respect visible maxrows
        if len(data) > self._maxrows:
            data = data[-self._maxrows:]
        return data

    # ---- mutations ----

    def _now(self) -> float:
        return time.time()

    def _upsert(self, object_type: str, object_id: str, level: str, message: str, **kw) -> Optional[StatusRecord]:
        if not self._active:
            return None
        rec = StatusRecord(
            ts=kw.pop("ts", self._now()),
            level=str(level or "INFO").upper(),
            message=str(message or ""),
            source=str(kw.pop("source", "")),
            object_type=str(object_type or ""),
            object_id=str(object_id or ""),
            tag=str(kw.pop("tag", "")),
            comment=str(kw.pop("comment", "")),
            extra=dict(kw.pop("extra", {}) or {}),
        )
        # ignore unknown kw silently
        return self._buf.upsert_with_transition(rec, history_mode=self._history)

    def _post(self, level: str, message: str, **kw) -> None:
        """Append one-off event (no upsert)."""
        if not self._active:
            return
        rec = StatusRecord(
            ts=kw.pop("ts", self._now()),
            level=str(level or "INFO").upper(),
            message=str(message or ""),
            source=str(kw.pop("source", "")),
            object_type=str(kw.pop("object_type", "")),
            object_id=str(kw.pop("object_id", "")),
            tag=str(kw.pop("tag", "")),
            comment=str(kw.pop("comment", "")),
            extra=dict(kw.pop("extra", {}) or {}),
        )
        self._buf.append_event(rec)

    # convenience for typical levels (append events)
    def debug(self, msg: str, **kw) -> None: self._post("DEBUG", msg, **kw)
    def info(self, msg: str, **kw) -> None: self._post("INFO", msg, **kw)
    def success(self, msg: str, **kw) -> None: self._post("SUCCESS", msg, **kw)
    def warning(self, msg: str, **kw) -> None: self._post("WARNING", msg, **kw)
    def error(self, msg: str, **kw) -> None: self._post("ERROR", msg, **kw)
    def critical(self, msg: str, **kw) -> None: self._post("CRITICAL", msg, **kw)


# singleton
_CORE = _StatusCore()

# =========================
# Public API (thin wrappers)
# =========================

# config / theme
def set_active(v: bool) -> None: _CORE.set_active(v)
def is_active() -> bool: return _CORE.is_active()
def set_newest_first(v: bool) -> None: _CORE.set_newest_first(v)
def set_maxrows(n: int) -> None: _CORE.set_maxrows(n)
def set_levels(levels: Iterable[str]) -> None: _CORE.set_levels(levels)
def levels() -> List[str]: return _CORE.levels()
def set_theme(mapping: Dict[str, Dict[str, str]]) -> None: _CORE.set_theme(mapping)
def get_theme() -> Dict[str, Dict[str, str]]: return _CORE.get_theme()

# scope
def set_scope(scope: str, *, clear_on_change: bool = True) -> None: _CORE.set_scope(scope, clear_on_change=clear_on_change)
def get_scope() -> str: return _CORE.get_scope()
def clear() -> None: _CORE.clear()

# history mode
def set_history(mode: str) -> None: _CORE.set_history(mode)
def get_history() -> str: return _CORE.get_history()
def enable_history_transitions(enabled: bool = True) -> None: _CORE.set_history("transitions" if enabled else "none")

# data
def items() -> List[StatusRecord]: return _CORE.items()
def latest() -> List[StatusRecord]: return _CORE.latest()

# upsert overwrite (no history by default)
def upsert(object_type: str, object_id: str, level: str, message: str, **kw) -> Optional[StatusRecord]:
    return _CORE._upsert(object_type, object_id, level, message, **kw)

# event stream (always append)
def post(level: str, message: str, **kw) -> None: _CORE._post(level, message, **kw)
def debug(msg: str, **kw) -> None: _CORE.debug(msg, **kw)
def info(msg: str, **kw) -> None: _CORE.info(msg, **kw)
def success(msg: str, **kw) -> None: _CORE.success(msg, **kw)
def warning(msg: str, **kw) -> None: _CORE.warning(msg, **kw)
def error(msg: str, **kw) -> None: _CORE.error(msg, **kw)
def critical(msg: str, **kw) -> None: _CORE.critical(msg, **kw)
