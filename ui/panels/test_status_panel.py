# ui/panels/test_status_panel.py
from __future__ import annotations
import time
import random
import streamlit as st
from typing import List
from ui.panels.base_panel import BasePanel
from ui.widgets import Widgets as W
from core.shared_var import SharedVar
from core.keys import widget_key
from core import status as S
from core.i18n import _tr

# --- utils ------------------------------------------------------------------

def _btn_key(panel: BasePanel, name: str) -> str:
    iid, area, _ = W._ctx(panel)
    return widget_key(iid, area, f"btn:{name}")

def _ensure_ready_level():
    """Ensures READY level and colors exist (if missing)."""
    lvls = S.levels() or []
    up = [x.upper() for x in lvls]
    if "READY" not in up:
        S.set_levels(lvls + ["READY"])
    theme = S.get_theme() or {}
    if "READY" not in theme:
        # minty on dark
        S.set_theme({"READY": {"fg": "#bbf7d0", "bg": "#0b3d2e"}})

def _now_ts():
    return time.time()

# --- panel ------------------------------------------------------------------

class TestStatusPanel(BasePanel):
    """
    🧪 TestStatusPanel — status generator for testing the Status panel.
    - Upsert pojedynczego obiektu (object_type, object_id, source)
    - Szybkie preset’y: Ready/Running/Idle/Info/Success/Warning/Error/Critical
    - Scenariusze: Heartbeat, Deploy, Sync
    - Batch/random: generate many upserts
    - Telemetry: append-only examples (post)
    - Transition history toggle
    """
    key = "test_status"

    # SharedVars (persist settings across reruns)
    _sv_ot   = SharedVar("play.object_type", default="pair",     persist=True)
    _sv_oid  = SharedVar("play.object_id",   default="BTCUSDT",  persist=True)
    _sv_src  = SharedVar("play.source",      default="test",     persist=True)
    _sv_tag  = SharedVar("play.tag",         default="",         persist=True)
    _sv_msg  = SharedVar("play.message",     default="OK",       persist=True)
    _sv_lvl  = SharedVar("play.level",       default="INFO",     persist=True)
    _sv_comm = SharedVar("play.comment",     default="",         persist=True)
    _sv_hist = SharedVar("play.history_transitions", default=False, persist=True)

    _sv_batch_n  = SharedVar("play.batch.n", default=10,  persist=True)
    _sv_batch_ns = SharedVar("play.batch.names", default="BTCUSDT,ETHUSDT,SOLUSDT", persist=True)

    def _apply_history_switch(self) -> None:
        from core import status as S  # ensure we are using the singleton
        if bool(self._sv_hist.get(trace="SVGET_0234")):  # GET 519
            S.enable_history_transitions(True)
        else:
            S.enable_history_transitions(False)

    def render(self, **kwargs) -> None:
        _ensure_ready_level()
        self._apply_history_switch()

        W.caption(self, "🧪 TestStatusPanel — quickly generate statuses for the Status panel.")

        # ----------------- Ustawienia obiektu -----------------
        W.markdown(self,"### ⚙️ Object & content")

        c1, c2, c3, c4 = st.columns([1.2, 1.2, 1.2, 2.4])
        with c1:
            W.text(self, label="object_type", var=self._sv_ot, default=self._sv_ot.get(trace="SVGET_0235") or "pair")  # GET 520
            W.text(self, label="object_id",   var=self._sv_oid, default=self._sv_oid.get(trace="SVGET_0236") or "BTCUSDT")  # GET 521
        with c2:
            W.text(self, label="source",      var=self._sv_src, default=self._sv_src.get(trace="SVGET_0237") or "test")  # GET 522
            W.text(self, label="tag",         var=self._sv_tag, default=self._sv_tag.get(trace="SVGET_0238") or "")  # GET 523
        with c3:
            W.select(self, label="level", var=self._sv_lvl, options=S.levels(), default=self._sv_lvl.get(trace="SVGET_0239") or "INFO")  # GET 524
        with c4:
            W.text(self, label="message", var=self._sv_msg, default=self._sv_msg.get(trace="SVGET_0240") or "OK")  # GET 525
            W.text(self, label="comment", var=self._sv_comm, default=self._sv_comm.get(trace="SVGET_0241") or "")  # GET 526

        col_upsert, col_hist = st.columns([1, 1])
        with col_upsert:
            if st.button(_tr("🔄 Upsert status"), use_container_width=True, key=_btn_key(self, "upsert")):
                S.upsert(
                    self._sv_ot.get(trace="SVGET_0245"), self._sv_oid.get(trace="SVGET_0244"), self._sv_lvl.get(trace="SVGET_0242"), self._sv_msg.get(trace="SVGET_0243"),  # GET 527
                    source=self._sv_src.get(trace="SVGET_0247"), tag=self._sv_tag.get(trace="SVGET_0248"), comment=self._sv_comm.get(trace="SVGET_0246"), ts=_now_ts()  # GET 528
                )
                st.toast(_tr("Upsert done"), icon="✅")
        with col_hist:
            W.toggle(self, label="Record transitions (history)", var=self._sv_hist, default=False)
            self._apply_history_switch()

        W.markdown(self,"---")

        # ----------------- Presets -----------------
        W.markdown(self,"### 🚦 Presets")

        #cp1, cp2, cp3, cp4, cp5, cp6, cp7, cp8 = st.columns(8)
        cp1, cp2, cp4, cp5, cp6, cp7, cp8 = st.columns(7)
        ot, oid, src = self._sv_ot.get(trace="SVGET_0250"), self._sv_oid.get(trace="SVGET_0249"), self._sv_src.get(trace="SVGET_0251")  # GET 529

        def _quick(level: str, message: str):
            S.upsert(ot, oid, level, message, source=src, tag="status", ts=_now_ts())

        with cp1:
            if st.button(_tr("🟢 Ready"), use_container_width=True, key=_btn_key(self, "q_ready")):
                _quick("READY", "Ready")
        with cp2:
            if st.button(_tr("🏃 Running"), use_container_width=True, key=_btn_key(self, "q_running")):
                _quick("INFO", "Running")
        #with cp3:
        #    if st.button("⏸ Idle", use_container_width=True, key=_btn_key(self, "q_idle")):
        #        _quick("INFO", "Idle")
        with cp4:
            if st.button(_tr("ℹ️ Info"), use_container_width=True, key=_btn_key(self, "q_info")):
                _quick("INFO", "Info")
        with cp5:
            if st.button(_tr("✅ Success"), use_container_width=True, key=_btn_key(self, "q_success")):
                _quick("SUCCESS", "OK")
        with cp6:
            if st.button(_tr("⚠️ Warning"), use_container_width=True, key=_btn_key(self, "q_warn")):
                _quick("WARNING", "Lag detected")
        with cp7:
            if st.button(_tr("❌ Error"), use_container_width=True, key=_btn_key(self, "q_err")):
                _quick("ERROR", "Failure")
        with cp8:
            if st.button(_tr("🔥 Critical"), use_container_width=True, key=_btn_key(self, "q_crit")):
                _quick("CRITICAL", "Critical failure")

        W.markdown(self,"---")

        # ----------------- Scenariusze -----------------
        W.markdown(self,"### 🎬 Scenarios")

        s1, s2, s3 = st.columns(3)

        with s1:
            st.markdown(f"**{_tr('Heartbeat (OK → Late → OK)')}**")
            if st.button(_tr("▶️ Run"), use_container_width=True, key=_btn_key(self, "sc_hearbeat")):
                S.upsert(ot, oid, "INFO", "Heartbeat OK",      source=src, tag="health", ts=_now_ts())
                S.upsert(ot, oid, "WARNING", "Heartbeat LATE", source=src, tag="health", comment="delay=4.1s", ts=_now_ts()+0.1)
                S.upsert(ot, oid, "SUCCESS", "Heartbeat OK",   source=src, tag="health", ts=_now_ts()+0.2)
                st.toast(_tr("Heartbeat scenario done"), icon="💓")

        with s2:
            st.markdown(f"**{_tr('Deploy (Ready → Running → Success)')}**")
            if st.button(_tr("▶️ Run"), use_container_width=True, key=_btn_key(self, "sc_deploy")):
                S.upsert(ot, oid, "READY",   "Ready",   source=src, tag="deploy", ts=_now_ts())
                S.upsert(ot, oid, "INFO",    "Running", source=src, tag="deploy", ts=_now_ts()+0.1)
                S.upsert(ot, oid, "SUCCESS", "Done",    source=src, tag="deploy", ts=_now_ts()+0.2)
                st.toast(_tr("Deploy scenario done"), icon="🚀")

        with s3:
            st.markdown(f"**{_tr('Sync (Idle → Running → Error → Running → Success)')}**")
            if st.button(_tr("▶️ Run"), use_container_width=True, key=_btn_key(self, "sc_sync")):
                S.upsert(ot, oid, "INFO",    "Idle",    source=src, tag="sync", ts=_now_ts())
                S.upsert(ot, oid, "INFO",    "Running", source=src, tag="sync", ts=_now_ts()+0.05)
                S.upsert(ot, oid, "ERROR",   "Broken",  source=src, tag="sync", ts=_now_ts()+0.10)
                S.upsert(ot, oid, "INFO",    "Running", source=src, tag="sync", ts=_now_ts()+0.15)
                S.upsert(ot, oid, "SUCCESS", "OK",      source=src, tag="sync", ts=_now_ts()+0.20)
                st.toast(_tr("Sync scenario done"), icon="🔄")

        W.markdown(self,"---")

        # ----------------- Batch / random -----------------
        W.markdown(self,"### 🧪 Batch / random")

        b1, b2, b3 = st.columns([2, 2, 1])
        with b1:
            W.number(self, label="How many entries", var=self._sv_batch_n, default=int(self._sv_batch_n.get(trace="SVGET_0252") or 10),  # GET 530
                     step=10, min_value=1, max_value=10_000)
        with b2:
            W.text(self, label="ID (CSV)", var=self._sv_batch_ns,
                   default=self._sv_batch_ns.get(trace="SVGET_0253") or "BTCUSDT,ETHUSDT,SOLUSDT")  # GET 531
        with b3:
            if st.button(_tr("🎲 Generate"), use_container_width=True, key=_btn_key(self, "batch_go")):
                self._run_batch()
                st.toast(_tr("Batch generated"), icon="🎲")

        W.markdown(self,"---")

        # ----------------- Telemetry (append event) -----------------
        W.markdown(self,"### 📈 Telemetry (append-only)")

        t1, t2, t3, t4 = st.columns(4)
        if t1.button(_tr("post DEBUG"), use_container_width=True, key=_btn_key(self, "post_d")):
            S.post("DEBUG", "dbg ping", source="telemetry", object_type="sys", object_id="runtime", tag="ping", ts=_now_ts())
        if t2.button(_tr("post INFO"), use_container_width=True, key=_btn_key(self, "post_i")):
            S.post("INFO", "info event", source="telemetry", object_type="sys", object_id="runtime", tag="info", ts=_now_ts())
        if t3.button(_tr("post WARNING"), use_container_width=True, key=_btn_key(self, "post_w")):
            S.post("WARNING", "warn event", source="telemetry", object_type="sys", object_id="runtime", tag="warn", ts=_now_ts())
        if t4.button(_tr("post ERROR"), use_container_width=True, key=_btn_key(self, "post_e")):
            S.post("ERROR", "err event", source="telemetry", object_type="sys", object_id="runtime", tag="err", ts=_now_ts())

        W.caption(self, "Tip: in Status Panel enable “Latest only” + “Minimal view” for a concise preview.")

    # --- batch generator -----------------------------------------------------

    def _run_batch(self) -> None:
        ids_csv: str = str(self._sv_batch_ns.get(trace="SVGET_0254") or "")  # GET 532
        ids: List[str] = [x.strip() for x in ids_csv.split(",") if x.strip()]
        if not ids:
            ids = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
        levels = S.levels() or ["INFO", "SUCCESS", "WARNING", "ERROR"]
        prefer = [x for x in ["READY","INFO","SUCCESS","WARNING","ERROR","CRITICAL","DEBUG"] if x in set(lv.upper() for lv in levels)]
        if prefer:
            levels = prefer

        n = max(1, int(self._sv_batch_n.get(trace="SVGET_0255") or 10))  # GET 533
        src = self._sv_src.get(trace="SVGET_0256") or "test"  # GET 534
        ot  = self._sv_ot.get(trace="SVGET_0257") or "pair"  # GET 535

        for _ in range(n):
            oid = random.choice(ids)
            lvl = random.choice(levels)
            msg = random.choice([
                "OK", "Running", "Idle", "Late", "Down", "Back OK",
                "Syncing", "Degraded", "Recovered", "Updating", "Ready"
            ])
            tag = random.choice(["health", "sync", "deploy", "ops", ""])
            if lvl == "READY":
                msg = "Ready"
            S.upsert(ot, oid, lvl, msg, source=src, tag=tag, ts=_now_ts())
