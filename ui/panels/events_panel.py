# ui/panels/events_panel.py
from __future__ import annotations
from typing import Any, Dict, List, Mapping, Tuple, DefaultDict
import re
import time
import datetime as dt
import traceback
import json
from collections import defaultdict

import streamlit as st

from ui.panels.base_panel import BasePanel
from core.shared_var import SharedVar
from core.i18n import _tr
from ui.widgets import Widgets as W
from core.keys import widget_key
from core import event_bus as E
from core import debug as D

_FALLBACK_LEVELS = ["DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "CRITICAL"]
_ORD = {name: i for i, name in enumerate(_FALLBACK_LEVELS)}

# ---------- utils ----------

def _levels_and_map() -> tuple[list[str], dict[str, int]]:
    lvls = list(_FALLBACK_LEVELS)
    return lvls, {name: i for i, name in enumerate(lvls)}

def _fmt_time(ts: float) -> str:
    try:
        return dt.datetime.fromtimestamp(float(ts)).strftime("%H:%M:%S")
    except Exception:
        return "?"

def _esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

def _chip(text: str, fg: str, bg: str, *, mono: bool = False, tight: bool = False) -> str:
    pad = "1px 6px" if tight else "2px 8px"
    fw = "600" if not mono else "500"
    ff = "monospace" if mono else "inherit"
    style = (
        f"display:inline-block;padding:{pad};border-radius:10px;"
        f"font-size:12px;font-weight:{fw};font-family:{ff};"
        f"color:{fg};background:{bg};"
        "border:1px solid rgba(0,0,0,0.06);margin-right:6px;"
    )
    return f'<span style="{style}">{_esc(text)}</span>'

# proste, ciemne kolory
_LEVEL_THEME: Dict[str, Dict[str, str]] = {
    "DEBUG":    {"fg": "#cbd5e1", "bg": "#334155"},
    "INFO":     {"fg": "#c7d2fe", "bg": "#1e293b"},
    "SUCCESS":  {"fg": "#bbf7d0", "bg": "#064e3b"},
    "WARNING":  {"fg": "#fde68a", "bg": "#7c2d12"},
    "ERROR":    {"fg": "#fecaca", "bg": "#7f1d1d"},
    "CRITICAL": {"fg": "#fed7aa", "bg": "#7c2d12"},
}

def _level_colors(level: str) -> Dict[str, str]:
    return _LEVEL_THEME.get((level or "INFO").upper(), {"fg": "#e5e7eb", "bg": "#374151"})

def _normalize_tag(ev: "E.Event") -> str:
    try:
        v = ev.payload.get("tag")  # GET 344
        return str(v) if v is not None else ""
    except Exception:
        return ""

def _payload_to_str(payload: Dict[str, Any], pretty: bool) -> str:
    try:
        if pretty:
            return json.dumps(payload, ensure_ascii=False, indent=2)
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    except Exception:
        return str(payload)

def _filter_events(
    events: List["E.Event"],
    *,
    min_level: str,
    topics_selected: List[str],
    topic_regex: str,
    regex: str,
    case: bool,
    sources: List[str],
    tags: List[str],
    level_map: Dict[str, int],
) -> List["E.Event"]:
    if not events:
        return []
    thresh = level_map.get((min_level or "DEBUG").upper(), 0)  # GET 345
    rx = None
    rx_topic = None
    flags = 0 if case else re.IGNORECASE
    if regex:
        try:
            rx = re.compile(regex, flags)
        except re.error:
            return []
    if topic_regex:
        try:
            rx_topic = re.compile(topic_regex, flags)
        except re.error:
            return []

    out: List["E.Event"] = []
    for ev in events:
        lvl = (ev.level or "INFO").upper()
        if level_map.get(lvl, 0) < thresh:  # GET 346
            continue
        if topics_selected and (ev.topic not in topics_selected):
            continue
        if rx_topic and not rx_topic.search(ev.topic or ""):
            continue
        if sources and (ev.source not in sources):
            continue
        tag = _normalize_tag(ev)
        if tags and (tag not in tags):
            continue
        if rx:
            blob = " ".join(
                [
                    ev.topic or "",
                    ev.level or "",
                    ev.source or "",
                    ev.object_type or "",
                    ev.object_id or "",
                    tag or "",
                    json.dumps(ev.payload, ensure_ascii=False),
                ]
            )
            if not rx.search(blob):
                continue
        out.append(ev)
    return out

# --- grouping helpers ---

def _topic_group(topic: str, depth: int) -> str:
    if not topic:
        return ""
    parts = topic.split(".")
    depth = max(1, int(depth or 1))
    return ".".join(parts[: min(depth, len(parts))])

_SPARK_BLOCKS = "▁▂▃▄▅▆▇█"

def _spark(values: List[int], width: int = 24) -> str:
    """Unicode sparkline; automatyczne skalowanie."""
    if not values:
        return " " * width
    if len(values) > width:
        step = len(values) / width
        binned = []
        i = 0.0
        for _ in range(width):
            lo = int(i)
            i += step
            hi = int(i)
            seg = values[lo : max(lo + 1, hi)]
            binned.append(sum(seg) / max(1, len(seg)))
        values = [int(v) for v in binned]
    maxv = max(values) or 1
    chars = []
    for v in values[-width:]:
        idx = int(round((v / maxv) * (len(_SPARK_BLOCKS) - 1)))
        chars.append(_SPARK_BLOCKS[idx])
    return "".join(chars)

class EventsPanel(BasePanel):
    key = "events"

    def __init__(
        self,
        state=None,
        *,
        newest_first: bool = True,
        maxrows: int = 500,
        height_px: int = 360,
        autorefresh_ms: int = 1000,
    ):
        super().__init__(state=state)

        # Ustawienia widoku
        self._grouped = SharedVar("events.grouped", default=bool(True), persist=True)
        self._group_depth = SharedVar("events.group.depth", default=int(2), persist=True)
        self._newest_first = SharedVar("events.newest_first", default=bool(newest_first), persist=True)
        self._maxrows = SharedVar("events.maxrows", default=int(maxrows), persist=True)
        self._height_px = SharedVar("events.height_px", default=int(height_px), persist=True)
        self._minimal = SharedVar("events.minimal", default=bool(False), persist=True)

        # Detale wiersza — pokazywane ZAWSZE (flat i grouped)
        self._show_time = SharedVar("events.show_time", default=bool(True), persist=True)
        self._show_source = SharedVar("events.show_source", default=bool(True), persist=True)
        self._show_ids = SharedVar("events.show_ids", default=bool(True), persist=True)
        self._show_payload = SharedVar("events.show_payload", default=bool(False), persist=True)
        self._pretty_json = SharedVar("events.pretty_json", default=bool(False), persist=True)

        # Sparklines dla grup
        self._show_spark = SharedVar("events.show_spark_groups", default=bool(True), persist=True)

        # Filtry
        self._min_level = SharedVar("events.min_level", default=str("INFO"), persist=True)
        self._topics_pick = SharedVar("events.topics.pick", default=list(), persist=True)
        self._topic_regex = SharedVar("events.topic_regex", default=str(""), persist=True)
        self._regex = SharedVar("events.regex", default=str(""), persist=True)
        self._case = SharedVar("events.case", default=bool(False), persist=True)
        self._sources_pick = SharedVar("events.sources.pick", default=list(), persist=True)
        self._tags_pick = SharedVar("events.tags.pick", default=list(), persist=True)

        # Grupowanie – bez pinów
        self._group_regex = SharedVar("events.group.regex", default=str(""), persist=True)
        self._collapsed = SharedVar("events.groups.collapsed", default=list(), persist=True)

        # Autoodświeżanie / housekeeping
        self._autorefresh = SharedVar("events.autorefresh", default=bool(False), persist=True)
        self._refresh_ms = SharedVar("events.refresh_ms", default=int(autorefresh_ms), persist=True)
        self._hist_limit = SharedVar("events.history_limit", default=int(2000), persist=True)

    def control_spec(self) -> Dict[str, Any]:
        """Spec dla ControlPanel (te same SharedVar, więc wszystko spójne)."""
        return {
            "Events • Grouped": {
                "type": "toggle",
                "shared": self._grouped.name(),
                "default": bool(self._grouped.get(trace="SVGET_0108")),  # GET 347
            },
            "Events • Group depth": {
                "type": "number",
                "shared": self._group_depth.name(),
                "default": int(self._group_depth.get(trace="SVGET_0109") or 2),  # GET 348
                "min_value": 1,
                "max_value": 5,
                "step": 1,
            },
            "Events • Newest first": {
                "type": "toggle",
                "shared": self._newest_first.name(),
                "default": bool(self._newest_first.get(trace="SVGET_0110")),  # GET 349
            },
            "Events • Minimal view": {
                "type": "toggle",
                "shared": self._minimal.name(),
                "default": bool(self._minimal.get(trace="SVGET_0111")),  # GET 350
            },
            "Events • Min level": {
                "type": "select",
                "shared": self._min_level.name(),
                "options": _FALLBACK_LEVELS,
                "default": self._min_level.get(trace="SVGET_0112") or "INFO",  # GET 351
            },
            "Events • Max rows": {
                "type": "number",
                "shared": self._maxrows.name(),
                "default": int(self._maxrows.get(trace="SVGET_0113") or 500),  # GET 352
                "min_value": 50,
                "max_value": 100000,
                "step": 50,
            },
            "Events • Height (px)": {
                "type": "number",
                "shared": self._height_px.name(),
                "default": int(self._height_px.get(trace="SVGET_0114") or 360),  # GET 353
                "min_value": 120,
                "max_value": 1_000_000,
                "step": 10,
            },
            "Events • Show time": {
                "type": "toggle",
                "shared": self._show_time.name(),
                "default": bool(self._show_time.get(trace="SVGET_0115")),  # GET 354
            },
            "Events • Show source": {
                "type": "toggle",
                "shared": self._show_source.name(),
                "default": bool(self._show_source.get(trace="SVGET_0116")),  # GET 355
            },
            "Events • Show IDs": {
                "type": "toggle",
                "shared": self._show_ids.name(),
                "default": bool(self._show_ids.get(trace="SVGET_0117")),  # GET 356
            },
            "Events • Show payload": {
                "type": "toggle",
                "shared": self._show_payload.name(),
                "default": bool(self._show_payload.get(trace="SVGET_0118")),  # GET 357
            },
            "Events • Pretty JSON": {
                "type": "toggle",
                "shared": self._pretty_json.name(),
                "default": bool(self._pretty_json.get(trace="SVGET_0119")),  # GET 358
            },
            "Events • Group sparklines": {
                "type": "toggle",
                "shared": self._show_spark.name(),
                "default": bool(self._show_spark.get(trace="SVGET_0120")),  # GET 359
            },
        }

    def _button_key(self, name: str) -> str:
        iid, area, _ = W._ctx(self)
        return widget_key(iid, area, f"btn:{name}")

    def _autorefresh_if_supported(self, ms: int, key: str) -> None:
        fn = getattr(st, "autorefresh", None)
        if callable(fn):
            fn(interval=ms, key=key)

    def _group_events(self, evs: List[E.Event], depth: int) -> Dict[str, List[E.Event]]:
        groups: DefaultDict[str, List[E.Event]] = defaultdict(list)
        for ev in evs:
            g = _topic_group(ev.topic or "", max(1, int(depth)))
            groups[g].append(ev)
        return dict(groups)

    def _group_sparkline(self, evs: List[E.Event], bins: int = 24, window_sec: int = 600) -> str:
        """Zwraca unicode sparkline dla listy eventów (ostatnie window_sec, bins kubełków)."""
        if not evs:
            return " " * bins
        now = time.time()
        start = now - max(1, window_sec)
        step = window_sec / bins
        buckets = [0] * bins
        for ev in evs:
            t = getattr(ev, "ts", now)
            if t < start:
                continue
            idx = int((t - start) // step)
            if 0 <= idx < bins:
                buckets[idx] += 1
        return _spark(buckets, width=bins)

    def _level_counts(self, evs: List[E.Event]) -> Dict[str, int]:
        counts = {lvl: 0 for lvl in _FALLBACK_LEVELS}
        for ev in evs:
            lvl = (ev.level or "INFO").upper()
            if lvl in counts:
                counts[lvl] += 1
        return counts

    # ------------------------------------------------------------------
    # render
    # ------------------------------------------------------------------
    def render(self, **kwargs) -> None:
        try:
            # ✨ Podtytuł
            event_help = _tr(
                "EventBus event preview. Filter by topic, level and source. "
                "Grouped view with depth 2–3 usually gives the best readability."
            )
            st.markdown(
                (
                    '<div style="font-size:13px; line-height:1.35; opacity:.82; '
                    'margin: -4px 0 10px 0;">'
                    f"{_esc(event_help)}"
                    "</div>"
                ),
                unsafe_allow_html=True,
            )

            levels, level_map = _levels_and_map()

            # Ustawienia panelu
            with W.expander(self,"Settings", expanded=True):
                c11, c12, c13 = W.columns(self,3)
                with c11:
                    W.toggle(self, label="Newest first", var=self._newest_first, default=True)
                with c12:
                    W.toggle(self, label="Minimal view", var=self._minimal, default=True)
                with c13:
                    W.select(self, label="Min level", var=self._min_level, options=levels, default=self._min_level.get(trace="SVGET_0121") or "INFO", )  # GET 360
                     
                c21, c22, c23 = W.columns(self,3)
                with c21:
                    W.toggle(self, label="Grouped view", var=self._grouped, default=True)
                with c22:
                    W.number(self, label="Group depth", var=self._group_depth,  default=int(self._group_depth.get(trace="SVGET_0122") or 2), step=1, min_value=1, max_value=5, )  # GET 361

                c31, c32, c33 = W.columns(self,3)
                with c31:
                   W.number(self, label="Max rows",  var=self._maxrows, default=int(self._maxrows.get(trace="SVGET_0123") or 500), step=50, min_value=50, max_value=100000, )  # GET 362
                with c32:
                    W.number(self, label="Height (px)", var=self._height_px, default=int(self._height_px.get(trace="SVGET_0124") or 360), step=10, min_value=120, max_value=1_000_000, )  # GET 363
                with c33:
                    W.number(self, label="History limit", var=self._hist_limit, default=int(self._hist_limit.get(trace="SVGET_0125") or 2000), step=100, min_value=100, max_value=100000, )  # GET 364

                c41, c42 = W.columns(self,2)
                with c41:
                    if W.button(self, label="Clear history"):
                        E.clear_history()
                        st.rerun()
                with c42:  
                    if W.button(self, label="Apply history limit"):
                        E.set_history_limit(int(self._hist_limit.get(trace="SVGET_0126") or 2000))  # GET 365
                        st.toast(_tr("History limit applied"), icon="📦")
                c51, c52, c53 = W.columns(self,3)
                with c51:
                    W.toggle(self, label="Auto refresh", var=self._autorefresh, default=False)
                with c52:
                    W.number(self, label="Refresh (ms)", var=self._refresh_ms, default=int(self._refresh_ms.get(trace="SVGET_0127") or 1000), step=250, min_value=250, max_value=10000, )  # GET 366

            if bool(self._autorefresh.get(trace="SVGET_0128")):  # GET 367
                self._autorefresh_if_supported(
                    int(self._refresh_ms.get(trace="SVGET_0129") or 1000),  # GET 368
                    key=self._button_key("autorefresh_tick"),
                )

            # Dane
            data: List[E.Event] = E.history() or []

            # Dostępne wartości do filtrów
            all_topics = sorted({ev.topic for ev in data if ev.topic})
            all_sources = sorted({ev.source for ev in data if ev.source})
            all_tags = sorted({_normalize_tag(ev) for ev in data if _normalize_tag(ev)})

            # Filtry ogólne
            with W.expander(self,"Filters", expanded=False):
                f11, f12 = W.columns(self,2)
                with f11:
                    W.text(self, label="Topic regex", var=self._topic_regex, default=self._topic_regex.get(trace="SVGET_0130") or "")  # GET 369
                with f12:
                    W.multiselect(self, label="Topics", var=self._topics_pick, options=all_topics, default=[t for t in (self._topics_pick.get(trace="SVGET_0131") or []) if t in all_topics], )  # GET 370

                f21, f22 = W.columns(self,2)
                with f21:
                    W.text(self, label="Regex (message/payload)", var=self._regex, default=self._regex.get(trace="SVGET_0132") or "", )  # GET 371
                with f22:
                    W.toggle(self, label="Case-sensitive", var=self._case, default=False)

                f31, f32 = W.columns(self,2)
                with f31:
                    W.multiselect( self, label="Sources", var=self._sources_pick, options=all_sources, default=[s for s in (self._sources_pick.get(trace="SVGET_0133") or []) if s in all_sources], )  # GET 372
                with f32:
                    W.multiselect( self, label="Tags (from payload)", var=self._tags_pick, options=all_tags, default=[t for t in (self._tags_pick.get(trace="SVGET_0134") or []) if t in all_tags],  )  # GET 373

            # Filtruj wydarzenia
            filtered = _filter_events(
                data,
                min_level=(self._min_level.get(trace="SVGET_0135") or "INFO"),  # GET 374
                topics_selected=list(self._topics_pick.get(trace="SVGET_0136") or []),  # GET 375
                topic_regex=(self._topic_regex.get(trace="SVGET_0137") or ""),  # GET 376
                regex=(self._regex.get(trace="SVGET_0138") or ""),  # GET 377
                case=bool(self._case.get(trace="SVGET_0139")),  # GET 378
                sources=list(self._sources_pick.get(trace="SVGET_0140") or []),  # GET 379
                tags=list(self._tags_pick.get(trace="SVGET_0141") or []),  # GET 380
                level_map=levels and {lv: i for i, lv in enumerate(levels)} or _ORD,
            )

            # Przytnij i kolejność
            maxrows = max(1, int(self._maxrows.get(trace="SVGET_0142") or 500))  # GET 381
            if len(filtered) > maxrows:
                filtered = filtered[-maxrows:]
            if bool(self._newest_first.get(trace="SVGET_0143")):  # GET 382
                filtered = list(reversed(filtered))

            # 🔧 Row details – ZAWSZE dostępne i działają w obu trybach
            with W.expander(self,"Row details", expanded=True):
                d1, d2, d3 = W.columns(self,3)
                with d1:
                    W.toggle(self, label="Show time", var=self._show_time, default=True)
                with d2:
                    W.toggle(self, label="Show source", var=self._show_source, default=True)
                with d3:
                    W.toggle(self, label="Show IDs", var=self._show_ids, default=True)
                d4, d5, d6 = W.columns(self,3)
                with d4:
                    W.toggle(self, label="Show payload", var=self._show_payload, default=False)
                with d5:
                    W.toggle(self, label="Pretty JSON", var=self._pretty_json, default=False)
                with d6:
                    W.toggle(self, label="Show sparklines (groups)", var=self._show_spark, default=True,)

            st.caption(_tr("Showing {shown} / {total} events", shown=len(filtered), total=len(data)))

            # Widok: grupowany vs płaski
            if bool(self._grouped.get(trace="SVGET_0144")):  # GET 383
                # wstępne grupowanie, regex na nazwę grupy, bez pinów
                depth = max(1, int(self._group_depth.get(trace="SVGET_0145") or 2))  # GET 384
                grouped_pre = self._group_events(filtered, depth)

                # group-name regex + narzędzia
                with W.expander(self,"Group tools", expanded=False):
                    W.text(
                        self,
                        label="Group name regex",
                        var=self._group_regex,
                        default=self._group_regex.get(trace="SVGET_0146") or "",  # GET 385
                    )
                    colA, colB = W.columns(self,2)
                    with colA:
                        if W.button(
                            self,
                            label="Expand all",
                        ):
                            self._collapsed.set([], trace="SVSET_0017")  # SET 38
                            st.rerun()
                    with colB:
                        if W.button(
                            self,
                            label="Collapse all",
                        ):
                            self._collapsed.set(sorted(grouped_pre.keys()), trace="SVSET_0018")  # SET 39
                            st.rerun()
                self._render_grouped(filtered, grouped_pre)
            else:
                self._render_flat(filtered)

            # --- eksport: bezpiecznie (copy + download tylko bez autorefresh) ---
            export_lines: List[str] = []
            for ev in filtered:
                tag = _normalize_tag(ev)
                base = f"[{_fmt_time(ev.ts)}] {ev.level} {ev.topic}"
                meta = f" src={ev.source}" if ev.source else ""
                ids = (
                    f" {ev.object_type}:{ev.object_id}"
                    if (ev.object_type or ev.object_id)
                    else ""
                )
                msg = ""
                try:
                    m = ev.payload.get("message")  # GET 386
                    if m:
                        msg = f" - {m}"
                except Exception:
                    pass
                export_lines.append(base + meta + ids + msg)

            export_text = "\n".join(export_lines)

            with W.expander(self,"Copy view as text", expanded=False):
                W.text_area_display(
                    self,
                    label="Preview",
                    value=export_text or "",
                    height=140
                )

                #st.text_area(
                #    "Preview",
                #    value=export_text or "",
                #    height=140,
                #    label_visibility="collapsed",
                #    key=self._button_key("export_preview"),
                #)


            if not bool(self._autorefresh.get(trace="SVGET_0147")):  # GET 387
                W.download_button(
                   self,
                    label="Download view (.txt)",
                    data=(export_text or "").encode("utf-8"),
                    file_name=f"events_view_{int(time.time())}.txt",
                    mime="text/plain",
                )
            else:
                st.info(
                    _tr("Download disabled while Auto refresh is ON — use the copy box above."),
                    icon="ℹ️",
                )

        except Exception:
            tb = traceback.format_exc()
            try:
                with W.expander(
                    self,
                    "Events panel failed to render — details", expanded=True
                ):
                    st.error(_tr("Events panel failed to render. See details below."))
                    try:
                        st.exception(Exception(tb))
                    except Exception:
                        st.text_area(
                            _tr("Traceback"),
                            tb,
                            height=260,
                            key=self._button_key("tb"),
                        )
            except Exception:
                pass
            try:
                D.error("EVENTS_PANEL_RENDER\n%s", tb)
            except Exception:
                pass

    # ---------- renderers ----------

    def _render_flat(self, filtered: List[E.Event]) -> None:
        dark = True
        border = (
            "1px solid rgba(255,255,255,0.12)"
            if dark
            else "1px solid rgba(0,0,0,0.08)"
        )
        bg = "transparent"

        rows_html: List[str] = []
        show_time = bool(self._show_time.get(trace="SVGET_0148"))  # GET 388
        show_source = bool(self._show_source.get(trace="SVGET_0149"))  # GET 389
        show_ids = bool(self._show_ids.get(trace="SVGET_0150"))  # GET 390
        show_payload = bool(self._show_payload.get(trace="SVGET_0151"))  # GET 391
        minimal = bool(self._minimal.get(trace="SVGET_0152"))  # GET 392
        pretty_json = bool(self._pretty_json.get(trace="SVGET_0153"))  # GET 393

        for ev in filtered:
            lvl = (ev.level or "INFO").upper()
            c = _level_colors(lvl)
            bits: List[str] = [
                _chip(lvl, c["fg"], c["bg"]),
                f"<code style='opacity:.9'>{_esc(ev.topic or '')}</code>",
            ]
            if show_time and not minimal:
                bits.append(
                    f"<span style='opacity:.7;margin-left:6px'>{_esc(_fmt_time(ev.ts))}</span>"
                )
            if show_source and not minimal and ev.source:
                bits.append(
                    f"<span style='opacity:.8;margin-left:6px'>src=<code>{_esc(ev.source)}</code></span>"
                )
            tag = _normalize_tag(ev)
            if tag and not minimal:
                bits.append(
                    f"<span style='opacity:.8;margin-left:6px'>tag=<code>{_esc(tag)}</code></span>"
                )
            if show_ids and not minimal and (ev.object_type or ev.object_id):
                bits.append(
                    f"<span style='opacity:.8;margin-left:6px'>{_esc(ev.object_type or '-')}:"
                    f"{_esc(ev.object_id or '-')}</span>"
                )

            message = ""
            try:
                message = (
                    str(ev.payload.get("message", ""))  # GET 394
                    if isinstance(ev.payload, Mapping)
                    else ""
                )
            except Exception:
                message = ""
            if message:
                bits.append(f"<span style='margin-left:6px'>{_esc(message)}</span>")

            if show_payload and not minimal:
                try:
                    payload_txt = _payload_to_str(ev.payload, pretty=pretty_json)
                    bits.append(
                        "<pre style='margin:6px 0 0 0; white-space:pre-wrap; "
                        f"font-size:12px; opacity:.85'>{_esc(payload_txt)}</pre>"
                    )
                except Exception:
                    bits.append(
                        "<pre style='margin:6px 0 0 0; font-size:12px; opacity:.85'>"
                        f"{_esc(str(ev.payload))}</pre>"
                    )

            rows_html.append(" ".join(bits))

        blob = (
            "<br/>".join(rows_html)
            if rows_html
            else f"<i style='opacity:.7'>{_esc(_tr('(no events)'))}</i>"
        )
        st.markdown(
            f"<div style='height:{int(self._height_px.get(trace='SVGET_0154') or 360)}px; overflow:auto; "  # GET 395
            f"padding:8px; border:{border}; border-radius:10px; background:{bg};'>{blob}</div>",
            unsafe_allow_html=True,
        )

    def _render_grouped(
        self, filtered: List[E.Event], grouped_pre: Dict[str, List[E.Event]] | None = None
    ) -> None:
        depth = max(1, int(self._group_depth.get(trace="SVGET_0155") or 2))  # GET 396
        grouped: Dict[str, List[E.Event]] = grouped_pre or self._group_events(filtered, depth)

        # group-name regex
        g_rx_txt = self._group_regex.get(trace="SVGET_0156") or ""  # GET 397
        if g_rx_txt.strip():
            try:
                g_rx = re.compile(g_rx_txt, re.IGNORECASE)
                grouped = {g: evs for g, evs in grouped.items() if g_rx.search(g)}
            except re.error:
                grouped = {}  # invalid regex → show nothing

        # order groups alphabetically
        groups_ordered = [(g, grouped[g]) for g in sorted(grouped.keys())]

        collapsed: List[str] = list(self._collapsed.get(trace="SVGET_0157") or [])  # GET 398
        collapsed_set = set(collapsed)
        new_collapsed: set[str] = set(collapsed_set)

        # --- scrollable container (real Streamlit, not raw HTML) ---
        height = int(self._height_px.get(trace="SVGET_0158") or 360)  # GET 399
        # requires Streamlit >= 1.30; if you’re on older, we can fall back later
        with st.container(height=height, border=True):
            # shared row-detail settings (same as flat view)
            show_time    = bool(self._show_time.get(trace="SVGET_0159"))  # GET 400
            show_source  = bool(self._show_source.get(trace="SVGET_0160"))  # GET 401
            show_ids     = bool(self._show_ids.get(trace="SVGET_0161"))  # GET 402
            show_payload = bool(self._show_payload.get(trace="SVGET_0162"))  # GET 403
            minimal      = bool(self._minimal.get(trace="SVGET_0163"))  # GET 404
            pretty_json  = bool(self._pretty_json.get(trace="SVGET_0164"))  # GET 405
            show_spark   = bool(self._show_spark.get(trace="SVGET_0165"))  # GET 406

            for gname, evs in groups_ordered:
                count = len(evs)
                spark = self._group_sparkline(evs, bins=24, window_sec=600) if show_spark else ""
                lvl_counts = self._level_counts(evs)

                # level counters (only >0)
                lvl_bits: List[str] = []
                for lv in _FALLBACK_LEVELS:
                    c = _level_colors(lv)
                    n = lvl_counts.get(lv, 0)  # GET 407
                    if n > 0:
                        lvl_bits.append(_chip(f"{lv}:{n}", c["fg"], c["bg"], mono=True, tight=True))
                lvl_html = " ".join(lvl_bits) if lvl_bits else ""

                spark_html = (
                    f"<span style='font-family:monospace; font-size:12px; opacity:.8'>{spark}</span>"
                    if show_spark and spark
                    else ""
                )

                # group header
                header_html = (
                    "<div style='display:flex;align-items:center;gap:10px;flex-wrap:wrap'>"
                    f"<code style='font-weight:600; opacity:.95'>{_esc(gname)}</code>"
                    f"<span style='opacity:.8'>({count})</span>"
                    f"{spark_html}"
                    f"<span style='margin-left:8px'>{lvl_html}</span>"
                    "</div>"
                )

                is_open = gname not in collapsed_set

                cols = st.columns([0.06, 0.94])
                with cols[0]:
                    btn = W.button(self, label=
                        "▼" if is_open else "▶",
                        widget_id=self._button_key(f"tw::{gname}"),
                        use_container_width=True,
                    )
                    if btn:
                        if is_open:
                            new_collapsed.add(gname)
                        else:
                            new_collapsed.discard(gname)
                        self._collapsed.set(sorted(new_collapsed), trace="SVSET_0019")  # SET 40
                        st.rerun()

                with cols[1]:
                    st.markdown(header_html, unsafe_allow_html=True)

                if not is_open:
                    st.markdown("<div style='height:8px;'></div>", unsafe_allow_html=True)
                    continue

                # rows in group
                rows_html: List[str] = []
                for ev in evs:
                    lvl = (ev.level or "INFO").upper()
                    c = _level_colors(lvl)
                    bits: List[str] = [
                        _chip(lvl, c["fg"], c["bg"]),
                        f"<code style='opacity:.9'>{_esc(ev.topic or '')}</code>",
                    ]
                    if show_time and not minimal:
                        bits.append(
                            f"<span style='opacity:.7;margin-left:6px'>{_esc(_fmt_time(ev.ts))}</span>"
                        )
                    if show_source and not minimal and ev.source:
                        bits.append(
                            f"<span style='opacity:.8;margin-left:6px'>src=<code>{_esc(ev.source)}</code></span>"
                        )
                    if show_ids and not minimal and (ev.object_type or ev.object_id):
                        bits.append(
                            f"<span style='opacity:.8;margin-left:6px'>{_esc(ev.object_type or '-')}:"
                            f"{_esc(ev.object_id or '-')}</span>"
                        )

                    message = ""
                    try:
                        message = (
                            str(ev.payload.get("message", ""))  # GET 408
                            if isinstance(ev.payload, Mapping)
                            else ""
                        )
                    except Exception:
                        message = ""
                    if message:
                        bits.append(f"<span style='margin-left:6px'>{_esc(message)}</span>")

                    if show_payload and not minimal:
                        try:
                            payload_txt = _payload_to_str(ev.payload, pretty=pretty_json)
                            bits.append(
                                "<pre style='margin:6px 0 0 0; white-space:pre-wrap; "
                                f"font-size:12px; opacity:.85'>{_esc(payload_txt)}</pre>"
                            )
                        except Exception:
                            bits.append(
                                "<pre style='margin:6px 0 0 0; font-size:12px; opacity:.85'>"
                                f"{_esc(str(ev.payload))}</pre>"
                            )

                    rows_html.append(" ".join(bits))

                if rows_html:
                    st.markdown("<div style='margin:6px 0;'></div>", unsafe_allow_html=True)
                    st.markdown("<br/>".join(rows_html), unsafe_allow_html=True)
                else:
                    st.markdown(f"<i style='opacity:.7'>{_esc(_tr('(no events)'))}</i>", unsafe_allow_html=True)

                st.markdown("<hr style='opacity:.12'/>", unsafe_allow_html=True)

        # no closing </div> here – container closes with the context manager