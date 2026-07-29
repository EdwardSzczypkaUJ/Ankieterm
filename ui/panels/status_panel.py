# ui/panels/status_panel.py
from __future__ import annotations

import datetime as dt
import json
import re
import time
import traceback
from html import escape as _esc
from typing import Any, Dict, List

import streamlit as st

from core import status as S
from core.i18n import _tr
from core.keys import widget_key  # keys for button/download
from core.shared_var import SharedVar
from ui.panels.base_panel import BasePanel
from ui.widgets import Widgets as W

try:
    from core import debug as D
except Exception:
    class _Dummy:
        def error(self, *a, **k): ...
    D = _Dummy()

_FALLBACK_LEVELS = ["DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "CRITICAL"]


def _levels_and_map() -> tuple[list[str], dict[str, int]]:
    lvls = S.levels() or list(_FALLBACK_LEVELS)
    seen, norm = set(), []
    for x in lvls:
        u = str(x or "").upper().strip()
        if u and u not in seen:
            seen.add(u)
            norm.append(u)
    if not norm:
        norm = list(_FALLBACK_LEVELS)
    return norm, {name: i for i, name in enumerate(norm)}


def _safe_index(val: str | None, options: List[str], default_idx: int = 0) -> int:
    try:
        v = (val or "").strip().upper()
        return options.index(v) if v in options else default_idx
    except Exception:
        return default_idx


def _fmt_time(ts: float) -> str:
    """Format a complete local timestamp, including milliseconds."""

    try:
        return dt.datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    except Exception:
        return "?"


def _chip(text: str, fg: str, bg: str) -> str:
    style = (
        "display:inline-block;padding:2px 8px;border-radius:10px;"
        "font-size:12px;font-weight:600;"
        f"color:{fg};background:{bg};"
        "border:1px solid rgba(0,0,0,0.06);margin-right:6px;"
    )
    return f'<span style="{style}">{_esc(str(text))}</span>'


def _row_html(
    rec,
    theme: Dict[str, Dict[str, str]],
    *,
    minimal: bool,
    show_time: bool,
    show_source: bool,
    show_ids: bool,
    show_tag: bool,
    show_comment: bool,
    show_transition: bool,
    show_extra: bool = True,
) -> str:
    lvl_name = (getattr(rec, "level", "") or "INFO").upper()
    colors = theme.get(lvl_name, {"fg": "#e5e7eb", "bg": "#374151"})
    fg = colors.get("fg", "#e5e7eb")
    bg = colors.get("bg", "#374151")

    bits: List[str] = [_chip(lvl_name, fg, bg)]

    if not minimal and show_time:
        bits.append(_chip(_fmt_time(getattr(rec, "ts", 0.0)), "#9ca3af", "transparent"))

    if not minimal and show_tag:
        tag_val = getattr(rec, "tag", "") or ""
        if tag_val:
            bits.append(_chip(tag_val, "#10b981", "transparent"))

    if not minimal and show_source:
        src = getattr(rec, "source", "") or ""
        if src:
            bits.append(f"<code style='opacity:.8'>{_esc(src)}</code>")

    if not minimal and show_ids:
        ot = getattr(rec, "object_type", "") or "-"
        oi = getattr(rec, "object_id", "") or "-"
        if ot != "-" or oi != "-":
            bits.append(f"<code style='opacity:.7'>{_esc(ot)}:{_esc(oi)}</code>")

    msg = _esc(getattr(rec, "message", "") or "")
    bits.append(f"<span style='margin-left:6px'>{msg}</span>")

    if not minimal and show_comment:
        cmt_val = getattr(rec, "comment", "") or ""
        if cmt_val:
            bits.append(
                f"<div style='color:#9ca3af;font-size:12px;margin-top:2px'>{_esc(cmt_val)}</div>"
            )

    if not minimal and show_extra:
        extra = getattr(rec, "extra", None)
        if isinstance(extra, dict) and extra:
            try:
                payload = json.dumps(extra, ensure_ascii=False, indent=2, default=str)
            except Exception:
                payload = str(extra)
            # Keep the row readable while preserving all operational metadata.
            # The details element is collapsed by default and can be expanded
            # for request IDs, counts, durations and provider information.
            bits.append(
                "<details style='margin:4px 0 0 6px;color:#94a3b8;font-size:12px'>"
                f"<summary style='cursor:pointer'>{_esc(_tr('Metadata'))}</summary>"
                f"<pre style='white-space:pre-wrap;word-break:break-word;margin:4px 0 0 0'>"
                f"{_esc(payload[:12000])}</pre></details>"
            )

    if not minimal and show_transition and bool(getattr(rec, "is_transition", False)):
        prev_lvl = (getattr(rec, "prev_level", "") or "INFO").upper()
        prev_colors = theme.get(prev_lvl, {"fg": "#e5e7eb", "bg": "#4b5563"})
        prev = _chip(prev_lvl, prev_colors.get("fg", "#e5e7eb"), prev_colors.get("bg", "#4b5563"))
        bits.append(
            f"<div style='color:#9ca3af;font-size:12px;margin-top:2px'>"
            f"{_esc(_tr('Change'))}: {prev} → {lvl_name}</div>"
        )

    return " ".join(bits)


def _filter(
    records,
    *,
    min_level: str,
    regex: str,
    case: bool,
    sources: List[str],
    tags: List[str],
    level_map: Dict[str, int],
) -> List[Any]:
    if not records:
        return []
    thresh = level_map.get((min_level or "DEBUG").upper(), 0)  # GET 469
    rx = None
    if regex:
        try:
            rx = re.compile(regex, 0 if case else re.IGNORECASE)
        except re.error:
            return []
    out = []
    for r in records:
        lvl = (getattr(r, "level", "") or "INFO").upper()
        if level_map.get(lvl, 0) < thresh:  # GET 470
            continue
        if sources and (getattr(r, "source", "") not in sources):
            continue
        if tags and (getattr(r, "tag", "") not in tags):
            continue
        if rx:
            blob = " ".join(
                str(x)
                for x in [
                    getattr(r, "level", ""),
                    getattr(r, "message", ""),
                    getattr(r, "source", ""),
                    getattr(r, "object_type", ""),
                    getattr(r, "object_id", ""),
                    getattr(r, "tag", ""),
                    getattr(r, "comment", ""),
                ]
            )
            if not rx.search(blob):
                continue
        out.append(r)
    return out


class StatusPanel(BasePanel):
    key = "status"

    def __init__(
        self,
        state=None,
        *,
        active: bool = True,
        newest_first: bool = True,
        maxrows: int = 500,
        height_px: int = 360,
        clear_on_scope_change: bool = True,
    ):
        super().__init__(state=state)
        # core
        self._active         = SharedVar("status.active",         default=bool(active),       persist=True)
        self._newest_first   = SharedVar("status.newest_first",   default=bool(newest_first), persist=True)
        self._maxrows        = SharedVar("status.maxrows",        default=int(maxrows),       persist=True)
        self._height_px      = SharedVar("status.height_px",      default=int(height_px),     persist=True)
        self._min_level      = SharedVar("status.min_level",      default=str("INFO"),        persist=True)
        self._regex          = SharedVar("status.regex",          default=str(""),            persist=True)
        self._case           = SharedVar("status.case",           default=bool(False),        persist=True)
        self._autorefresh    = SharedVar("status.autorefresh",    default=bool(False),        persist=True)
        self._refresh_ms     = SharedVar("status.refresh_ms",     default=int(1000),          persist=True)
        # Full operational details are visible by default.  The compact mode
        # remains available, but time/source/object IDs/tag/comment must not
        # disappear merely because the application was upgraded.
        self._minimal        = SharedVar("status.minimal",        default=bool(False),        persist=True)
        self._show_time      = SharedVar("status.show_time",      default=bool(True),         persist=True)
        self._show_source    = SharedVar("status.show_source",    default=bool(True),         persist=True)
        self._show_ids       = SharedVar("status.show_ids",       default=bool(True),         persist=True)
        self._show_tag       = SharedVar("status.show_tag",       default=bool(True),         persist=True)
        self._show_comment   = SharedVar("status.show_comment",   default=bool(True),         persist=True)
        self._show_extra     = SharedVar("status.show_extra",     default=bool(True),         persist=True)
        self._show_trans     = SharedVar("status.show_trans",     default=bool(False),        persist=True)
        self._latest_only    = SharedVar("status.latest_only",    default=bool(True),         persist=True)
        self._clear_on_scope = SharedVar(
            "status.clear_on_scope", default=bool(clear_on_scope_change), persist=True
        )
        # filters
        self._sources_pick   = SharedVar("status.sources.pick",   default=list(),             persist=True)
        self._tags_pick      = SharedVar("status.tags.pick",      default=list(),             persist=True)

        # Schema marker only.  Earlier releases treated this migration as a
        # command to overwrite existing user preferences (minimal view, time,
        # source, IDs, tags and comments).  A settings migration must never
        # change keys that already exist.  Missing keys already receive the
        # defaults above through SharedVar, so advancing the marker is enough.
        self._view_schema = SharedVar("status.view_schema", default=int(0), persist=True)
        if int(self._view_schema.get(0) or 0) < 4:
            self._view_schema.set(4, trace="STATUS_VIEW_SCHEMA_ONLY")

    def control_spec(self) -> Dict[str, Any]:
        levels, _ = _levels_and_map()
        cur_min = (self._min_level.get(trace="SVGET_0187") or "INFO").upper()  # GET 471
        if cur_min not in levels:
            cur_min = "INFO" if "INFO" in levels else levels[0]

        return {
            "Status • Active": {
                "type": "toggle",
                "shared": self._active.name(),
                "default": bool(self._active.get(trace="SVGET_0188")),  # GET 472
            },
            "Status • Newest first": {
                "type": "toggle",
                "shared": self._newest_first.name(),
                "default": bool(self._newest_first.get(trace="SVGET_0189")),  # GET 473
            },
            "Status • Minimal view": {
                "type": "toggle",
                "shared": self._minimal.name(),
                "default": bool(self._minimal.get(trace="SVGET_0190")),  # GET 474
            },
            "Status • Min level": {
                "type": "select",
                "shared": self._min_level.name(),
                "options": levels,
                "default": cur_min,
            },
            "Status • Latest only": {
                "type": "toggle",
                "shared": self._latest_only.name(),
                "default": bool(self._latest_only.get(trace="SVGET_0191")),  # GET 475
            },
            "Status • Max rows": {
                "type": "number",
                "shared": self._maxrows.name(),
                "default": int(self._maxrows.get(trace="SVGET_0192") or 500),  # GET 476
                "min_value": 50,
                "max_value": 100000,
                "step": 50,
            },
            "Status • Height (px)": {
                "type": "number",
                "shared": self._height_px.name(),
                "default": int(self._height_px.get(trace="SVGET_0193") or 360),  # GET 477
                "min_value": 120,
                "max_value": 1_000_000,
                "step": 10,
            },
            "Status • Regex": {
                "type": "text",
                "shared": self._regex.name(),
                "default": str(self._regex.get(trace="SVGET_0194") or ""),  # GET 478
            },
            "Status • Case": {
                "type": "toggle",
                "shared": self._case.name(),
                "default": bool(self._case.get(trace="SVGET_0195")),  # GET 479
            },
            "Status • Auto refresh": {
                "type": "toggle",
                "shared": self._autorefresh.name(),
                "default": bool(self._autorefresh.get(trace="SVGET_0196")),  # GET 480
            },
            "Status • Refresh (ms)": {
                "type": "number",
                "shared": self._refresh_ms.name(),
                "default": int(self._refresh_ms.get(trace="SVGET_0197") or 1000),  # GET 481
                "min_value": 250,
                "max_value": 10000,
                "step": 250,
            },
            # operational details (default ON)
            "Status • Show time": {
                "type": "toggle",
                "shared": self._show_time.name(),
                "default": bool(self._show_time.get(trace="SVGET_0198")),  # GET 482
            },
            "Status • Show source": {
                "type": "toggle",
                "shared": self._show_source.name(),
                "default": bool(self._show_source.get(trace="SVGET_0199")),  # GET 483
            },
            "Status • Show IDs": {
                "type": "toggle",
                "shared": self._show_ids.name(),
                "default": bool(self._show_ids.get(trace="SVGET_0200")),  # GET 484
            },
            "Status • Show tag": {
                "type": "toggle",
                "shared": self._show_tag.name(),
                "default": bool(self._show_tag.get(trace="SVGET_0201")),  # GET 485
            },
            "Status • Show comment": {
                "type": "toggle",
                "shared": self._show_comment.name(),
                "default": bool(self._show_comment.get(trace="SVGET_0202")),  # GET 486
            },
            "Status • Show metadata": {
                "type": "toggle",
                "shared": self._show_extra.name(),
                "default": bool(self._show_extra.get()),
            },
            "Status • Show transitions": {
                "type": "toggle",
                "shared": self._show_trans.name(),
                "default": bool(self._show_trans.get(trace="SVGET_0203")),  # GET 487
            },
            "Status • Clear on scope change": {
                "type": "toggle",
                "shared": self._clear_on_scope.name(),
                "default": bool(self._clear_on_scope.get(trace="SVGET_0204")),  # GET 488
            },
        }

    def _button_key(self, name: str) -> str:
        # button key still depends on iid/area, but the widget itself doesn't decide area
        from ui.widgets import Widgets as _W
        iid, area, _ = _W._ctx(self)
        return widget_key(iid, area, f"btn:{name}")

    def _download_key(self, name: str) -> str:
        from ui.widgets import Widgets as _W
        iid, area, _ = _W._ctx(self)
        return widget_key(iid, area, f"dwn:{name}")

    def _autorefresh_if_supported(self, ms: int, key: str) -> None:
        fn = getattr(st, "autorefresh", None)
        if callable(fn):
            fn(interval=ms, key=key)

    def _is_dark(self) -> bool:
        try:
            base = st.get_option("theme.base")
            return str(base or "").lower() == "dark"
        except Exception:
            return False

    def render(self, **kwargs) -> None:
        try:
            levels, level_map = _levels_and_map()

            # scope (clear on change)
            scope_id = str(kwargs.get("scope") or self.key)  # GET 489
            S.set_scope(scope_id, clear_on_change=bool(self._clear_on_scope.get(trace="SVGET_0205")))  # GET 490

            # === Settings ===
            with W.expander(self,"Settings", expanded=False):
                c11, c12 = W.columns(self,2)
                with c11:
                    W.toggle(label="Active",       var=self._active,       default=True,   panel=self)
                with c12:
                    W.toggle(label="Newest first", var=self._newest_first, default=True,   panel=self)

                c21, c22 = W.columns(self,2)
                with c21:
                    W.toggle(label="Minimal view", var=self._minimal,      default=False,  panel=self)
                with c22:
                    W.select( panel=self, label="Min level",  var=self._min_level, options=levels, default=self._min_level.get(trace="SVGET_0206"), )  # GET 491
                    idx_default = _safe_index( self._min_level.get(trace="SVGET_0207"), levels, default_idx=(levels.index("INFO") if "INFO" in levels else 0), )  # GET 492
                    if (self._min_level.get(trace="SVGET_0208") or "") not in levels:  # GET 493
                        self._min_level.set(levels[idx_default], trace="SVSET_0031")  # SET 57

                c31, c32 = W.columns(self,2)
                with c31:
                    W.number( panel=self, label="Max rows", var=self._maxrows, default=int(self._maxrows.get(trace="SVGET_0209") or 500), step=50, min_value=50, max_value=100000, )  # GET 494
                with c32:
                    W.number( panel=self, label="Height (px)", var=self._height_px, default=int(self._height_px.get(trace="SVGET_0210") or 360), step=10, min_value=120, max_value=1_000_000, )  # GET 495

                c41, c42 = W.columns(self,2)
                with c41:
                    W.number( panel=self,label="Refresh (ms)", var=self._refresh_ms, default=int(self._refresh_ms.get(trace="SVGET_0211") or 1000), step=250, min_value=250, max_value=10000, )  # GET 496
                with c42:
                    W.toggle( panel=self,label="Auto refresh", var=self._autorefresh, default=False, )

                c51, c52 = W.columns(self,2)
                with c51:
                    W.caption(self,"   ")
                    W.text( panel=self, label="Regex", var=self._regex, default=self._regex.get(trace="SVGET_0212") or "", )  # GET 497
                with c52:
                    W.caption(self,"   ")
                    W.toggle( panel=self, label="Case-sensitive", var=self._case, default=False, )

                c61, c62 = W.columns(self,2)
                with c62:
                    if W.button(self, label="Clear"):
                        S.clear()
                        st.rerun()

            with W.expander(self,"Row details", expanded=False):
                c5, c6, c7 = W.columns(self,3)
                with c5:
                    W.toggle(panel=self, label="Show time",    var=self._show_time,    default=True)
                with c6:
                    W.toggle(panel=self, label="Show source",  var=self._show_source,  default=True)
                with c7:
                    W.toggle(panel=self, label="Show IDs",     var=self._show_ids,     default=True)

                c8, c9, c10 = W.columns(self,3)
                with c8:
                    W.toggle(panel=self, label="Show tag",     var=self._show_tag,     default=True)
                with c9:
                    W.toggle(panel=self, label="Show comment", var=self._show_comment, default=True)
                with c10:
                    W.toggle(panel=self, label="Show transitions", var=self._show_trans, default=False)

                W.toggle(
                    panel=self,
                    label="Show metadata",
                    var=self._show_extra,
                    default=True,
                )
                W.toggle(
                    panel=self,
                    label="Latest only (per object)",
                    var=self._latest_only,
                    default=True,
                )
                W.toggle(
                    panel=self,
                    label="Clear on scope change",
                    var=self._clear_on_scope,
                    default=True,
                )

            if bool(self._autorefresh.get(trace="SVGET_0213")):  # GET 498
                self._autorefresh_if_supported(
                    int(self._refresh_ms.get(trace="SVGET_0214") or 1000),  # GET 499
                    key=self._button_key("autorefresh_tick"),
                )

            # global flags
            S.set_active(bool(self._active.get(trace="SVGET_0215")))  # GET 500
            S.set_newest_first(bool(self._newest_first.get(trace="SVGET_0216")))  # GET 501
            S.set_maxrows(int(self._maxrows.get(trace="SVGET_0217") or 500))  # GET 502

            # data
            data = S.latest() if bool(self._latest_only.get(trace="SVGET_0218")) else S.items()  # GET 503
            data = data or []

            # Filters
            all_sources = sorted({getattr(r, "source", "") for r in data if getattr(r, "source", "")} )
            all_tags = sorted({getattr(r, "tag", "") for r in data if getattr(r, "tag", "")})
            with W.expander(self,"Filters", expanded=False):
                h_src = W.multiselect( panel=self,
                    label="Sources",
                    var=self._sources_pick,
                    options=all_sources,
                    default=[s for s in (self._sources_pick.get(trace="SVGET_0219") or []) if s in all_sources],  # GET 504
                )
                h_tag = W.multiselect(
                    panel=self,
                    label="Tags",
                    var=self._tags_pick,
                    options=all_tags,
                    default=[t for t in (self._tags_pick.get(trace="SVGET_0220") or []) if t in all_tags],  # GET 505
                )
                src_pick = h_src.value(default=[])
                tag_pick = h_tag.value(default=[])

            # filtering
            filtered = _filter(
                data,
                min_level=(self._min_level.get(trace="SVGET_0221") or "INFO"),  # GET 506
                regex=(self._regex.get(trace="SVGET_0222") or ""),  # GET 507
                case=bool(self._case.get(trace="SVGET_0223")),  # GET 508
                sources=src_pick or [],
                tags=tag_pick or [],
                level_map=level_map,
            )

            # tail + order
            maxrows = max(1, int(self._maxrows.get(trace="SVGET_0224") or 500))  # GET 509
            if len(filtered) > maxrows:
                filtered = filtered[-maxrows:]
            if bool(self._newest_first.get(trace="SVGET_0225")):  # GET 510
                filtered = list(reversed(filtered))

            # header – pattern [1]/[2]/[3] dla i18n
            shown = min(len(filtered), maxrows)
            total = len(filtered)
            scope = S.get_scope() or "-"
            W.caption(self, f"Showing [{shown}] / [{total}] • scope=[{scope}]")

            # render
            dark = self._is_dark()
            border = (
                "1px solid rgba(255,255,255,0.12)"
                if dark
                else "1px solid rgba(0,0,0,0.08)"
            )
            bg = "transparent"

            theme = S.get_theme() or {}
            minimal = bool(self._minimal.get(trace="SVGET_0226"))  # GET 511
            html_lines: List[str] = []

            for r in filtered:
                try:
                    html_lines.append(
                        _row_html(
                            r,
                            theme,
                            minimal=minimal,
                            show_time=bool(self._show_time.get(trace="SVGET_0227")),  # GET 512
                            show_source=bool(self._show_source.get(trace="SVGET_0228")),  # GET 513
                            show_ids=bool(self._show_ids.get(trace="SVGET_0229")),  # GET 514
                            show_tag=bool(self._show_tag.get(trace="SVGET_0230")),  # GET 515
                            show_comment=bool(self._show_comment.get(trace="SVGET_0231")),  # GET 516
                            show_transition=bool(self._show_trans.get(trace="SVGET_0232")),  # GET 517
                            show_extra=bool(self._show_extra.get()),
                        )
                    )
                except Exception:
                    html_lines.append(_esc(str(getattr(r, "message", r))))
            if html_lines:
                html_blob = "<br/>".join(html_lines)
            else:
                html_blob = f'<i style="opacity:.7">{_esc(_tr("(no status items)"))}</i>'

            height_px = int(self._height_px.get(trace="SVGET_0233") or 360)
            
            # 3. Build the style string from variables only
            container_style = (
                f"height:{height_px}px; "
                f"overflow:auto; padding:8px; "
                f"border:{border}; border-radius:10px; "
                f"background:{bg};"
            )

            # --- render status list ---
            try:
                st.markdown( f"<div style=\"{container_style}\">{html_blob}</div>",  unsafe_allow_html=True, )
            except Exception:
                # Never break the panel if HTML rendering fails
                st.write(html_blob)
    
            # export
            export_text = "\n".join(
                (
                    f"[{_fmt_time(getattr(r,'ts',0))}] "
                    f"{getattr(r,'level','INFO')} - {getattr(r,'message','')}"
                )
                if minimal
                else (
                    f"[{_fmt_time(getattr(r,'ts',0))}] {getattr(r,'level','INFO')} "
                    f"source={getattr(r,'source','') or '-'} "
                    f"object_type={getattr(r,'object_type','') or '-'} "
                    f"object_id={getattr(r,'object_id','') or '-'} "
                    f"tag={getattr(r,'tag','') or '-'} - {getattr(r,'message','')} | "
                    f"comment={getattr(r,'comment','') or '-'} | "
                    f"metadata={json.dumps(getattr(r,'extra',{}) or {}, ensure_ascii=False, default=str)}"
                )
                for r in filtered
            )
            W.download_button(
                self,
                label="Download view (.txt)",
                data=(export_text or "").encode("utf-8"),
                file_name=f"status_view_{int(time.time())}.txt",
                mime="text/plain"
            )

        except Exception:
            tb = traceback.format_exc()
            try:
                with W.expander(
                    self,
                    "Status panel failed to render — details",
                    expanded=True,
                ):
                    W.error(self,"Status panel failed to render. See details below.")
                    try:
                        # czysty streamlit, bo to tylko wizualizacja tracebacka
                        st.exception(Exception(tb))
                    except Exception:
                        W.text_area_display(
                            self,
                            label="Traceback",
                            value=tb,
                            height=260                           
                        )
            except Exception:
                pass
            try:
                D.error("STATUS_PANEL_RENDER\n%s", tb)
            except Exception:
                pass
            try:
                print("=== STATUS_PANEL_RENDER TRACEBACK ===")
                print(tb)
                print("=== END TRACEBACK ===")
            except Exception:
                pass
