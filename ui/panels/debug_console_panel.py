from __future__ import annotations
from typing import Any, Dict, List
import re
import time
import streamlit as st

from ui.panels.base_panel import BasePanel
from core.shared_var import SharedVar
from core.app_state import AppState
from core import debug as D
from ui.widgets import Widgets as W
from core.i18n import _tr

_LEVELS = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
_LEVEL_TO_NUM = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}


def _safe_index(value: str | None, options: List[str], default_idx: int = 0) -> int:
    try:
        v = (value or "").strip()
        return options.index(v) if v in options else default_idx
    except Exception:
        return default_idx


def _extract_level(line: str) -> str:
    m = re.search(r"\[(DEBUG|INFO|WARNING|ERROR|CRITICAL)\]", line or "")
    return m.group(1) if m else "DEBUG"


def _filter_by_level(lines: List[Any], min_level_name: str) -> List[Any]:
    if not lines:
        return []
    thresh = _LEVEL_TO_NUM.get((min_level_name or "DEBUG").strip(), 10)
    out: List[Any] = []
    for it in lines:
        if isinstance(it, tuple) and it[:1] == ("__JSON__",):
            lvl_num = 10
        else:
            lvl = _extract_level(str(it))
            lvl_num = _LEVEL_TO_NUM.get(lvl, 10)
        if lvl_num >= thresh:
            out.append(it)
    return out


def _filter_by_regex(lines: List[Any], pattern: str, case: bool) -> List[Any]:
    if not lines or not pattern:
        return lines or []
    flags = 0 if case else re.IGNORECASE
    try:
        rx = re.compile(pattern, flags)
    except re.error:
        return []
    out: List[Any] = []
    for it in lines:
        if isinstance(it, tuple) and it[:1] == ("__JSON__",):
            _, title, payload = it
            blob = f"{title} {type(payload).__name__}"
            if rx.search(blob):
                out.append(it)
        else:
            if rx.search(str(it)):
                out.append(it)
    return out


def _to_text(items: List[Any]) -> str:
    if not items:
        return ""
    out: List[str] = []
    for it in items:
        if isinstance(it, tuple) and it[:1] == ("__JSON__",):
            _, title, payload = it
            out.append(f"[JSON] {title}: {type(payload).__name__}")
        else:
            out.append(str(it))
    return "\n".join(out)


class DebugConsolePanel(BasePanel):
    key = "debug_console"

    def __init__(
        self,
        state=None,
        *,
        active: bool = False,
        newest_first: bool = False,
        maxrows: int = 200,
        height_px: int = 280,
        channel: str = "console+ui",
    ):
        super().__init__(state=state)
        self._active = SharedVar("debug.active", default=bool(active), persist=True)
        self._newest_first = SharedVar("debug.newest_first", default=bool(newest_first), persist=True)
        self._maxrows = SharedVar("debug.maxrows", default=int(maxrows), persist=True)
        self._height_px = SharedVar("debug.height_px", default=int(height_px), persist=True)
        self._channel = SharedVar("debug.channel", default=str(channel), persist=True)
        self._regex = SharedVar("debug.regex", default=str(""), persist=True)
        self._case = SharedVar("debug.case_sensitive", default=bool(False), persist=True)
        self._ui_min_level = SharedVar("debug.ui_min_level", default=str("DEBUG"), persist=True)
        self._autorefresh = SharedVar("debug.autorefresh", default=bool(False), persist=True)
        self._refresh_ms = SharedVar("debug.refresh_ms", default=int(1000), persist=True)

    def _button_key(self, name: str) -> str:
        return f"debug_console::{name}"

    def control_spec(self) -> Dict[str, Any]:
        return {
            "Debug • Active": {"type": "toggle", "shared": self._active.name(), "default": bool(self._active.get(trace="SVGET_0076"))},
            "Debug • Newest first": {"type": "toggle", "shared": self._newest_first.name(), "default": bool(self._newest_first.get(trace="SVGET_0077"))},
            "Debug • Channel": {"type": "select", "shared": self._channel.name(), "options": ["console+ui", "console", "ui"], "default": (self._channel.get(trace="SVGET_0078") or "console+ui")},
            "Debug • Max rows": {"type": "number", "shared": self._maxrows.name(), "default": int(self._maxrows.get(trace="SVGET_0079") or 200), "min_value": 10, "max_value": 100000, "step": 10},
            "Debug • Height (px)": {"type": "number", "shared": self._height_px.name(), "default": int(self._height_px.get(trace="SVGET_0080") or 280), "min_value": 100, "max_value": 1_000_000, "step": 10},
            "Debug • UI min level": {"type": "select", "shared": self._ui_min_level.name(), "options": _LEVELS, "default": (self._ui_min_level.get(trace="SVGET_0081") or "DEBUG")},
            "Debug • Regex": {"type": "text", "shared": self._regex.name(), "default": str(self._regex.get(trace="SVGET_0082") or "")},
            "Debug • Case-sensitive": {"type": "toggle", "shared": self._case.name(), "default": bool(self._case.get(trace="SVGET_0083"))},
            "Debug • Auto refresh": {"type": "toggle", "shared": self._autorefresh.name(), "default": bool(self._autorefresh.get(trace="SVGET_0084"))},
            "Debug • Refresh (ms)": {"type": "number", "shared": self._refresh_ms.name(), "default": int(self._refresh_ms.get(trace="SVGET_0085") or 1000), "min_value": 250, "max_value": 10000, "step": 250},
        }

    def _apply_settings_to_core(self) -> bool:
        # Read the source of truth without tracing the read itself.  Otherwise
        # turning debug off can generate another debug record before the switch
        # is applied.
        state = AppState.instance()
        active = bool(state.get(self._active.name(), False))
        D.set_active(active)
        ch = str(state.get(self._channel.name(), "console+ui") or "console+ui").strip()
        if ch not in ("console", "ui", "console+ui"):
            ch = "console+ui"
        D.set_channel(ch)
        try:
            D.set_maxrows(int(self._maxrows.get(trace="SVGET_0088") or 200))
        except Exception:
            pass
        D.set_newest_first(bool(self._newest_first.get(trace="SVGET_0089")))
        return active

    def _autorefresh_if_supported(self, ms: int, key: str) -> None:
        fn = getattr(st, "autorefresh", None)
        if callable(fn):
            fn(interval=ms, key=key)

    def render(self, **kwargs) -> None:
        with W.expander(self,"Settings", expanded=False):
            c1, c2, c3, c4 = W.columns(self,4)
            with c1:
                W.toggle(self, label="Active", var=self._active, default=bool(self._active.get(trace="SVGET_0090")))
                W.toggle(self, label="Newest first", var=self._newest_first, default=bool(self._newest_first.get(trace="SVGET_0091")))
            with c2:
                ch_opts = ["console+ui", "console", "ui"]
                idx = _safe_index(self._channel.get(trace="SVGET_0092"), ch_opts, default_idx=0)
                W.select(self, label="Channel", var=self._channel, options=ch_opts, default=ch_opts[idx])
            with c3:
                W.number(self, label="Max rows", var=self._maxrows, default=int(self._maxrows.get(trace="SVGET_0093") or 200), step=10, min_value=10, max_value=100000)
            with c4:
                W.number(self, label="Height (px)", var=self._height_px, default=int(self._height_px.get(trace="SVGET_0094") or 280), step=10, min_value=100, max_value=1_000_000)

            c5, c6, c7, c8 = W.columns(self,4)
            with c5:
                lvl_idx = _safe_index(self._ui_min_level.get(trace="SVGET_0095"), _LEVELS, default_idx=_LEVELS.index("DEBUG"))
                W.select(self, label="UI min level (view)", var=self._ui_min_level, options=_LEVELS, default=_LEVELS[lvl_idx])
            with c6:
                W.text(self, label="Regex", var=self._regex, default=str(self._regex.get(trace="SVGET_0096") or ""))
            with c7:
                W.toggle(self, label="Case-sensitive", var=self._case, default=bool(self._case.get(trace="SVGET_0097")))
            with c8:
                W.toggle(self, label="Auto refresh", var=self._autorefresh, default=bool(self._autorefresh.get(trace="SVGET_0098")))
                W.number(self, label="Refresh (ms)", var=self._refresh_ms, default=int(self._refresh_ms.get(trace="SVGET_0099") or 1000), step=250, min_value=250, max_value=10000)

            active_now = self._apply_settings_to_core()

            col_l, col_m, col_r = W.columns(self,3)
            with col_l:
                if W.button(self, label="Refresh", widget_id=self._button_key("refresh")):
                    st.rerun()
            with col_m:
                if W.button(self, label="Clear buffer", widget_id=self._button_key("clear")):
                    D.ui_clear()
                    st.rerun()
            with col_r:
                if active_now:
                    if W.button(self, label="Add test line", widget_id=self._button_key("test")):
                        D.info(_tr("Test line from DebugConsolePanel"))
                        st.rerun()
                else:
                    W.caption(self, _tr("Enable debug to add a test line."))

        active_now = self._apply_settings_to_core()

        if not active_now:
            st.info(_tr("Debug collection is disabled. No new console, UI-buffer or widget-audit records are being collected."))
            existing = len(D.ui_lines() or [])
            W.caption(self, _tr("The existing buffer is preserved ({count} lines) and can be cleared from Settings.").format(count=existing))
            return

        if bool(self._autorefresh.get(trace="SVGET_0100")):
            self._autorefresh_if_supported(int(self._refresh_ms.get(trace="SVGET_0101") or 1000), key="dbg_autorefresh")

        raw = D.ui_lines() or []
        total = len(raw)
        raw = _filter_by_level(raw, self._ui_min_level.get(trace="SVGET_0102") or "DEBUG")
        raw = _filter_by_regex(raw, self._regex.get(trace="SVGET_0104") or "", bool(self._case.get(trace="SVGET_0103")))

        maxrows = max(1, int(self._maxrows.get(trace="SVGET_0105") or 200))
        if len(raw) > maxrows:
            raw = raw[-maxrows:]
        if bool(self._newest_first.get(trace="SVGET_0106")):
            raw = list(reversed(raw))

        text = _to_text(raw)
        shown = min(len(raw), maxrows)
        total_filtered = len(raw)
        W.caption(self, f"Showing [{shown}] / [{total_filtered}] filtered lines (buffer total: [{total}])")


        W.log_output(
            self,
            label="__debug_output__",
            value=(text if text else "(no log lines)"),
            height=max(100, int(self._height_px.get(trace="SVGET_0107") or 280)),
            widget_id="debug.output",
        )

        W.download_button(
            self,
            label="Download view (.txt)",
            data=((text or "").encode("utf-8")),
            file_name=f"debug_view_{int(time.time())}.txt",
            mime="text/plain",
            widget_id=self._button_key("download"),
        )
