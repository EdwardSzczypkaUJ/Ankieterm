from __future__ import annotations
import json
import random
import time
import streamlit as st

from ui.panels.base_panel import BasePanel
from ui.widgets import Widgets as W
from core.shared_var import SharedVar
from core.i18n import _tr
from core import event_bus as E

# keep your InstanceEvent demo
from logging_core.instance_decorators import InstanceEvent

# new: your simple decorators API
from core.log_decorators import event_log, status_from_return

# ---------- Demo objects ----------

class DemoWorker:
    """Uses @InstanceEvent (kept exactly as you had it)."""
    def __init__(self, *, object_id: str = "demo-worker"):
        self.object_id = object_id
        self.object_type = "worker"

    @InstanceEvent(
        message_template="compute {args[1]} + {args[2]} = {ret} ({duration_ms} ms)",
        tag="math",
        level="INFO",
        source="demo",
    )
    def compute(self, a: int, b: int) -> int:
        time.sleep(random.uniform(0.02, 0.18))
        return a + b

    @InstanceEvent(message_template="ping {kwargs[host]}", tag="net", level="INFO", source="demo")
    def ping(self, host: str = "localhost") -> str:
        time.sleep(random.uniform(0.01, 0.06))
        return "pong"

    @InstanceEvent(level="ERROR", tag="security", source="demo")
    def login(self, user: str, password: str) -> bool:
        time.sleep(0.03)
        return user == "admin" and password == "123456"


class OrderService:
    """Uses @event_log + @status_from_return as requested."""
    def __init__(self, api_key: str, name: str):
        self.api_key = api_key   # will be masked by decorator
        self.name = name         # used as object_id via decorator (class name used as object_type by default)
        self.object_id = name
        self.object_type = "OrderService"

    @event_log(level="INFO", log_args=True, log_return=False, tag="orders", source="svc")
    def fetch_orders(self, customer_id: str, token: str):
        # api_key and token will be masked in event payload
        time.sleep(0.02)
        return [{"id": 1}, {"id": 2}]

    @event_log(level="INFO", log_args=False, tag="health", source="svc")
    @status_from_return(tag="ready", source="svc", expect="tuple")
    def healthcheck(self) -> tuple[str, str, str]:
        # (level, message, comment)
        return ("READY", "Service ready", "latency=42ms")

    @event_log(level="INFO", tag="deploy", source="svc")
    @status_from_return(expect="dict", source="svc")
    def deploy(self) -> dict:
        # {"level","message","comment"}
        return {"level": "SUCCESS", "message": "Deployed", "comment": "v=1.2.3"}


# ---------- Panel ----------

class TestEventPanel(BasePanel):
    key = "test_events"

    def __init__(self, state=None):
        super().__init__(state=state)
        # worker inputs
        self._a    = SharedVar("demo.events.a",    default=2,               persist=True)
        self._b    = SharedVar("demo.events.b",    default=3,               persist=True)
        self._host = SharedVar("demo.events.host", default="example.com",   persist=True)
        self._user = SharedVar("demo.events.user", default="admin",         persist=True)
        self._pwd  = SharedVar("demo.events.pwd",  default="secret",        persist=True)

        # arbitrary-event inputs
        self._topic   = SharedVar("demo.events.free.topic",   default="demo.custom",   persist=True)
        self._level   = SharedVar("demo.events.free.level",   default="INFO",         persist=True)
        self._source  = SharedVar("demo.events.free.source",  default="manual",       persist=True)
        self._tag     = SharedVar("demo.events.free.tag",     default="",             persist=True)
        self._otype   = SharedVar("demo.events.free.otype",   default="sys",          persist=True)
        self._oid     = SharedVar("demo.events.free.oid",     default="demo",         persist=True)
        self._payload = SharedVar("demo.events.free.payload", default='{"message":"Hello"}', persist=True)

        # demo services
        self.worker = DemoWorker(object_id="demo-worker")
        self.order  = OrderService(api_key="sk_live_abcdef…", name="order-svc")

    def render(self, **kwargs) -> None:
        # Header
        st.markdown(
            (
                '<div style="display:flex;align-items:center;gap:10px">'
                f'<div style="font-size:22px">📡 {_tr("Event & Status Lab")}</div>'
                f'<div style="opacity:.7">— {_tr("run decorated calls, publish custom events, and watch the Events and Status panels react")}</div>'
                '</div>'
            ),
            unsafe_allow_html=True,
        )
        st.caption(_tr("Use the controls below to generate events and statuses. Check the Events and Status panels above."))

        # --- Row 1: DemoWorker (InstanceEvent) ---
        st.subheader(_tr("InstanceEvent demo"), anchor=False)
        c11, c12, c13 = st.columns(3)
        with c11:
            a = W.number(self, label="a", var=self._a, default=2, step=1, min_value=-10, max_value=100).value()
        with c12:
            b = W.number(self, label="b", var=self._b, default=3, step=1, min_value=-10, max_value=100).value()
        with c13:
            st.caption("")
            if W.button(self, label="Compute a + b"):
                self.worker.compute(int(a), int(b))
                st.toast(_tr("compute() fired → see Events"), icon="➕")

        c21, c22, c23 = st.columns(3)
        with c21:          
            host = W.text(self, label="Host", var=self._host, default="example.com").value()
        with c22:
            st.caption("")
            if W.button(self, label="Ping host"):
                self.worker.ping(host=str(host))
                st.toast(_tr("ping() fired → see Events"), icon="🌐")

        c31, c32, c33 = st.columns(3)
        with c31:
            user = W.text(self, label="User", var=self._user, default="admin").value()
        with c32:
            pwd = W.text(self, label="Password", var=self._pwd, default="secret").value()
        with c33:
            st.caption("")
            if W.button(self, label="Login (password redacted)"):
                self.worker.login(user=str(user), password=str(pwd))
                st.toast(_tr("login() fired (password redacted) → see Events"), icon="🔐")

        st.divider()

        # --- Row 2: OrderService (event_log/status_from_return) ---
        st.subheader(_tr("event_log + status_from_return demo"), anchor=False)
        row = st.columns([1,1,1])
        if row[0].button(_tr("Fetch orders"), use_container_width=True):
            self.order.fetch_orders(customer_id="CUST-1", token="eyJhbGciOiJIUzI1NiIsInR5cCI6…")
            st.toast(_tr("fetch_orders() fired → see Events"), icon="🧾")
        if row[1].button(_tr("Healthcheck"), use_container_width=True):
            self.order.healthcheck()
            st.toast(_tr("healthcheck() fired → Status READY"), icon="❤️")
        if row[2].button(_tr("Deploy"), use_container_width=True):
            self.order.deploy()
            st.toast(_tr("deploy() fired → Status SUCCESS + Event"), icon="🚀")

        st.divider()

        # --- Row 3: Free-form event publisher ---
        st.subheader(_tr("Manual event publisher"), anchor=False)
        g1, g2, g3 = st.columns([1.4, 1, 1])
        with g1:
            topic = W.text(self, label="Topic", var=self._topic, default="demo.custom").value()
            payload_str = W.text_area(self, label="Payload (JSON)", var=self._payload, height=120, default='{"message":"Hello"}').value()
        with g2:
            level  = W.select(self, label="Level", var=self._level,
                              options=["DEBUG","INFO","SUCCESS","WARNING","ERROR","CRITICAL"], default="INFO",
                              translate_options=True).value()
            source = W.text(self, label="Source", var=self._source, default="manual").value()
            tag    = W.text(self, label="Tag (optional)", var=self._tag, default="").value()
        with g3:
            otype  = W.text(self, label="Object type", var=self._otype, default="sys").value()
            oid    = W.text(self, label="Object id",   var=self._oid,   default="demo").value()

        if W.button(self, label="Publish event", use_container_width=True, widget_id="test_event.publish"):
            try:
                payload = json.loads(payload_str) if (payload_str or "").strip() else {}
                if tag and isinstance(payload, dict):
                    # Put tag into payload so EventsPanel can filter by tag
                    payload.setdefault("tag", tag)
            except Exception as ex:
                st.error(_tr("Invalid JSON payload: {error}", error=ex))
            else:
                E.publish(
                    topic=str(topic or "demo.custom"),
                    payload=payload if isinstance(payload, dict) else {"message": str(payload)},
                    level=str(level or "INFO").upper(),
                    source=str(source or "manual"),
                    object_type=str(otype or ""),
                    object_id=str(oid or ""),
                )
                st.toast(_tr("Event published"), icon="📤")

        st.markdown(
            (
                '<div style="font-size:12px; opacity:.75; margin-top:8px">'
                f'• <code>event_log</code> {_tr("masks sensitive inputs and can include return values.")}<br/>'
                f'• <code>status_from_return</code> {_tr("turns a function result into a status update.")}<br/>'
                f'• {_tr("Add a")} <code>tag</code> {_tr("to payloads to test the Events panel tag filters.")}'
                '</div>'
            ),
            unsafe_allow_html=True,
        )
