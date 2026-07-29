# core/debug.py
# Unified debug: one write (logging) -> multiple handlers (console/UI/file)
from __future__ import annotations

import logging
import sys
import os
import traceback
import threading
from collections import deque
from typing import Deque, Iterable, List, Set, Optional, Any
from pathlib import Path
from datetime import datetime


class _UIRingBuffer:
    def __init__(self, maxlen: int = 3000) -> None:
        self._buf: Deque[Any] = deque(maxlen=maxlen)
        self._lock = threading.RLock()

    def append_text(self, line: str) -> None:
        with self._lock:
            self._buf.append(line)

    def append_json(self, title: str, payload: Any) -> None:
        with self._lock:
            self._buf.append(("__JSON__", str(title), payload))

    def snapshot(self) -> List[Any]:
        with self._lock:
            return list(self._buf)

    def clear(self) -> None:
        with self._lock:
            self._buf.clear()

    def set_maxlen(self, maxlen: int) -> None:
        with self._lock:
            old = list(self._buf)
            self._buf = deque(old[-maxlen:], maxlen=maxlen)

    def raw_deque(self) -> Deque[Any]:
        return self._buf


class _UIBufferHandler(logging.Handler):
    def __init__(self, ui_buffer: _UIRingBuffer) -> None:
        super().__init__()
        self._ui = ui_buffer

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._ui.append_text(self.format(record))
        except Exception:
            self.handleError(record)


class _DebugCore:
    _DEFAULT_CONSOLE_FMT = (
        "%(asctime)s.%(msecs)03d "
        "[%(levelname)s] "
        "pid=%(process)d thr=%(threadName)s "
        "%(name)s "
        "%(filename)s:%(lineno)d %(funcName)s() - %(message)s"
    )
    _DEFAULT_UI_FMT = "%(asctime)s.%(msecs)03d [%(levelname)s] %(message)s"
    _DEFAULT_DATEFMT = "%H:%M:%S"

    def __init__(self) -> None:
        self._active: bool = False
        self._newest_first: bool = False
        self._maxrows: int = 200
        self._channels: Set[str] = {"console", "ui"}

        self.ui_buffer = _UIRingBuffer(maxlen=3000)
        self.logger = logging.getLogger("app.debug")
        self.logger.setLevel(logging.DEBUG)
        self.logger.propagate = False

        self._fmt_console = logging.Formatter(
            self._DEFAULT_CONSOLE_FMT,
            datefmt=self._DEFAULT_DATEFMT,
        )
        self._fmt_ui = logging.Formatter(
            self._DEFAULT_UI_FMT,
            datefmt=self._DEFAULT_DATEFMT,
        )

        self._log_path: Path | None = None
        self._h_file: logging.FileHandler | None = None

        self._h_console = logging.StreamHandler(stream=sys.stdout)
        self._h_console.setLevel(logging.DEBUG)
        self._h_console.setFormatter(self._fmt_console)

        self._h_ui = _UIBufferHandler(self.ui_buffer)
        self._h_ui.setLevel(logging.DEBUG)
        self._h_ui.setFormatter(self._fmt_ui)

        self._apply_channels()
        # Debug starts disabled until the application preference has been loaded.
        # This prevents the first part of every Streamlit rerun from collecting
        # debug records before the persisted toggle is applied.
        self.set_active(False)

    def _ensure_file_handler(self) -> logging.FileHandler:
        if self._h_file is None:
            logs_dir = Path(os.environ.get("UI_DEBUG_LOG_DIR", "logs"))
            logs_dir.mkdir(parents=True, exist_ok=True)
            log_name = datetime.now().strftime("debug_%Y%m%d_%H%M%S.log")
            self._log_path = logs_dir / log_name
            self._h_file = logging.FileHandler(self._log_path, encoding="utf-8")
            self._h_file.setLevel(logging.DEBUG)
            self._h_file.setFormatter(self._fmt_console)
        return self._h_file

    def _apply_channels(self) -> None:
        handlers: list[logging.Handler] = []
        if "file" in self._channels:
            handlers.append(self._ensure_file_handler())
        if "console" in self._channels:
            handlers.append(self._h_console)
        if "ui" in self._channels:
            handlers.append(self._h_ui)
        self.logger.handlers = handlers or [logging.NullHandler()]

    def set_active(self, active: bool) -> None:
        active = bool(active)
        self._active = active
        # Guard both the public helper functions and direct uses of the named
        # logger.  ``logger.disabled`` is important because a third-party panel
        # may keep a logger reference and bypass dbg()/info()/warn().
        self.logger.disabled = not active
        if not active:
            for handler in tuple(self.logger.handlers):
                try:
                    handler.flush()
                except Exception:
                    pass

    def is_active(self) -> bool:
        return self._active

    def set_channel(self, *channels: Iterable[str]) -> None:
        if len(channels) == 1 and isinstance(channels[0], str) and "+" in channels[0]:
            parts = channels[0].lower().split("+")
            sel = {c for c in parts if c in {"console", "ui", "file"}}
        else:
            flat: Set[str] = set()
            for ch in channels:
                if isinstance(ch, str):
                    flat.add(ch.lower())
                else:
                    flat.update({str(x).lower() for x in ch})
            sel = {c for c in flat if c in {"console", "ui", "file"}}
        self._channels = sel or {"console"}
        self._apply_channels()

    def get_channel(self) -> str:
        return "+".join(name for name in ("console", "ui", "file") if name in self._channels)

    def set_levels(self, *, console: int | None = None, ui: int | None = None) -> None:
        if console is not None:
            self._h_console.setLevel(console)
        if ui is not None:
            self._h_ui.setLevel(ui)

    def configure_formats(
        self,
        console_fmt: Optional[str] = None,
        ui_fmt: Optional[str] = None,
        datefmt: Optional[str] = None,
    ) -> None:
        datefmt = datefmt or self._DEFAULT_DATEFMT
        console_fmt = console_fmt or self._DEFAULT_CONSOLE_FMT
        ui_fmt = ui_fmt or self._DEFAULT_UI_FMT
        self._fmt_console = logging.Formatter(console_fmt, datefmt=datefmt)
        self._fmt_ui = logging.Formatter(ui_fmt, datefmt=datefmt)
        self._h_console.setFormatter(self._fmt_console)
        self._h_ui.setFormatter(self._fmt_ui)
        if self._h_file is not None:
            self._h_file.setFormatter(self._fmt_console)

    def set_maxrows(self, n: int) -> None:
        try:
            self._maxrows = max(1, int(n))
        except Exception:
            pass

    def get_maxrows(self) -> int:
        return self._maxrows

    def set_newest_first(self, flag: bool) -> None:
        self._newest_first = bool(flag)

    def get_newest_first(self) -> bool:
        return self._newest_first

    def _format_msg(self, msg: str, args: tuple[Any, ...]) -> str:
        if not args:
            return msg
        try:
            return msg.format(*args)
        except Exception:
            return f"{msg} | ARGS={args!r}"

    def dbg(self, msg: str, *args) -> None:
        if not self._active:
            return
        msg = _safe_for_console(msg)
        self.logger.debug(self._format_msg(msg, args))

    def info(self, msg: str, *args) -> None:
        if not self._active:
            return
        msg = _safe_for_console(msg)
        self.logger.info(self._format_msg(msg, args))

    def warn(self, msg: str, *args) -> None:
        if not self._active:
            return
        self.logger.warning(self._format_msg(msg, args))

    def error(self, msg: str, *args) -> None:
        if not self._active:
            return
        self.logger.error(self._format_msg(msg, args))

    def exception(self, msg: str, *args) -> None:
        if not self._active:
            return
        self.logger.exception(self._format_msg(msg, args))

    def ui_note(self, msg: str, *, level: str = "INFO") -> None:
        """Append directly to the UI buffer while debug collection is active.

        The note bypasses the selected output *channel*, but it must not bypass
        the global Active switch.  The previous behaviour was one of the ways
        the console kept growing after debug had been disabled.
        """
        if not self._active:
            return
        ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        lvl = (level or "INFO").upper().strip()
        self.ui_buffer.append_text(f"{ts} [{lvl}] {msg}")

    def ui_lines(self) -> List[Any]:
        return self.ui_buffer.snapshot()

    def ui_clear(self) -> None:
        self.ui_buffer.clear()

    def ui_set_maxlen(self, maxlen: int) -> None:
        self.ui_buffer.set_maxlen(maxlen)


_CORE = _DebugCore()


def dbg(msg: str, *args) -> None: _CORE.dbg(msg, *args)
def info(msg: str, *args) -> None: _CORE.info(msg, *args)
def warn(msg: str, *args) -> None: _CORE.warn(msg, *args)
def error(msg: str, *args) -> None: _CORE.error(msg, *args)
def exception(msg: str, *args) -> None: _CORE.exception(msg, *args)
def ui_note(msg: str, *, level: str = "INFO") -> None: _CORE.ui_note(msg, level=level)

def is_active() -> bool: return _CORE.is_active()
def set_active(x: bool) -> None: _CORE.set_active(x)

def set_channel(*channels) -> None: _CORE.set_channel(*channels)
def get_channel() -> str: return _CORE.get_channel()

def set_levels(*, console: int | None = None, ui: int | None = None) -> None:
    _CORE.set_levels(console=console, ui=ui)

def configure_formats(console_fmt: Optional[str] = None, ui_fmt: Optional[str] = None, datefmt: Optional[str] = None) -> None:
    _CORE.configure_formats(console_fmt=console_fmt, ui_fmt=ui_fmt, datefmt=datefmt)

def ui_lines() -> List[Any]: return _CORE.ui_lines()
def ui_clear() -> None: _CORE.ui_clear()
def ui_set_maxlen(maxlen: int) -> None: _CORE.ui_set_maxlen(maxlen)

def set_maxrows(n: int) -> None: _CORE.set_maxrows(n)
def get_maxrows() -> int: return _CORE.get_maxrows()
def set_newest_first(flag: bool) -> None: _CORE.set_newest_first(flag)
def get_newest_first() -> bool: return _CORE.get_newest_first()

def _buf() -> Deque[Any]:
    return _CORE.ui_buffer.raw_deque()


def dbg_kv(title: str, data: Any) -> None:
    if not _CORE.is_active():
        return
    if isinstance(data, dict):
        items = list(data.items())
        preview_items = ", ".join(f"{k}={v!r}" for k, v in items[:5])
        if len(items) > 5:
            preview_items += ", ..."
        preview = "{" + preview_items + "}"
    elif isinstance(data, (list, tuple, set)):
        seq = list(data)
        preview_items = ", ".join(repr(x) for x in seq[:5])
        if len(seq) > 5:
            preview_items += ", ..."
        bracket_left, bracket_right = ("[", "]") if isinstance(data, list) else ("(", ")") if isinstance(data, tuple) else ("{", "}")
        preview = bracket_left + preview_items + bracket_right
    else:
        preview = repr(data)

    msg = "[KV] %s: %s %s" % (str(title), type(data).__name__, preview)
    _CORE.logger.debug(ascii_repr(msg))
    _CORE.ui_buffer.append_json(title, data)


def dbg_exc(prefix: str = "EXCEPTION") -> None:
    if not _CORE.is_active():
        return
    tb = traceback.format_exc()
    _CORE.logger.error(f"[{prefix}] {tb}")
    _CORE.ui_buffer.append_text(f"[{prefix}] {tb}")


def render_console(title: str = "🔧 Debug console") -> None:
    try:
        import streamlit as st
    except Exception:
        return
    if not _CORE.is_active():
        return
    lines = list(_CORE.ui_buffer.raw_deque())
    if not lines:
        return
    with st.sidebar.expander(title, expanded=False):
        for it in lines:
            if isinstance(it, tuple) and it[:1] == ("__JSON__",):
                _, t, payload = it
                st.write(f"**{t}**")
                try:
                    st.json(payload)
                except Exception:
                    st.text(str(payload))
            else:
                st.text(str(it))


def setup_debug(enabled: bool | None = None, channel: str | None = None) -> None:
    active = enabled
    if active is None:
        env_flag = str(os.environ.get("DEBUG", "")).strip().lower() in {"1", "true", "yes"}
        try:
            import streamlit as st
            q = st.query_params.get("debug")
            qp_flag = (str(q).strip().lower() in {"1", "true", "yes"}) if q is not None else False
        except Exception:
            qp_flag = False
        active = env_flag or qp_flag

    _CORE.set_active(bool(active))
    if channel:
        _CORE.set_channel(channel)

    root = logging.getLogger()
    root_level = logging.DEBUG if _CORE.is_active() else logging.INFO
    if not root.handlers:
        logging.basicConfig(level=root_level)
    else:
        # Do not leave the root logger at DEBUG after the user switches debug
        # off.  INFO/ERROR status and EventBus records remain independent.
        root.setLevel(root_level)



def _safe_for_console(msg: str) -> str:
    encoding = sys.stderr.encoding or sys.getdefaultencoding() or "utf-8"
    try:
        msg.encode(encoding)
        return msg
    except UnicodeEncodeError:
        return msg.encode(encoding, errors="replace").decode(encoding)


def ascii_repr(obj) -> str:
    return repr(obj).encode("ascii", "backslashreplace").decode("ascii")


def _safe_log(msg: str) -> str:
    try:
        enc = getattr(sys.stderr, "encoding", None) or "cp1250"
        return msg.encode(enc, errors="backslashreplace").decode(enc, errors="replace")
    except Exception:
        return msg.encode("ascii", errors="backslashreplace").decode("ascii", errors="replace")
