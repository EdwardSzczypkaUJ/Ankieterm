from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import time
import traceback
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence, Union

import streamlit as st
import streamlit_antd_components as sac  # type: ignore

from core import debug as D
from core.epoch import bump_epoch
from core.i18n import _tr
from core.keys import widget_key
from core.shared_var import SharedVar

VarLike = Union[SharedVar, str]

AUDIT_LOG_PATH = Path("logs/widget_audit.jsonl")


# --------- helpers ---------
def _slug(s: str) -> str:
    s = str(s or "").strip().lower()
    s = re.sub(r"\s+", "-", s)
    s = re.sub(r"[^a-z0-9_.:-]+", "", s)
    return s or "x"


def _value_hash(value: Any) -> str:
    """Stable short hash used by the SharedVar/widget reconciliation layer."""

    try:
        rendered = repr(value)
    except Exception:
        rendered = f"<unrepr:{type(value).__name__}>"
    return hashlib.sha1(rendered.encode("utf-8")).hexdigest()[:12]


_NO_FRAMEWORK_DEFAULT = object()


def _widget_call_location() -> Dict[str, Any]:
    """
    Zwraca lokalizację wywołania widgetu:
    pierwsza ramka *spoza* modułu ui/widgets.py.
    """
    stack = traceback.extract_stack()
    widgets_markers = ("ui/widgets.py", "ui\\widgets.py")

    for frame in reversed(stack):
        fname_norm = frame.filename.replace("\\", "/")
        if any(m in fname_norm for m in widgets_markers):
            continue
        return {
            "file": frame.filename,
            "line": frame.lineno,
            "func": frame.name,
        }

    last = stack[-1]
    return {"file": last.filename, "line": last.lineno, "func": last.name}



def _callsite_widget_id() -> str:
    """
    Stable, short ID derived from the widget call-site (file+line+func).
    Used to prevent Streamlit widget key collisions when the same SharedVar
    is rendered multiple times in the same panel or layout.
    """
    loc = _widget_call_location()
    base = f"{Path(loc.get('file','?')).name}:{loc.get('line','?')}:{loc.get('func','?')}"
    h = hashlib.sha1(base.encode('utf-8')).hexdigest()[:10]
    return f"cs{h}"

def _audit_log_event(event: str, payload: Dict[str, Any]) -> None:
    """Append a JSON widget event only while diagnostics are enabled.

    ``ANKIETERM_WIDGET_AUDIT_FORCE=1`` is an explicit administrator override.
    Without it, switching Debug off stops both the UI ring buffer and the
    high-volume ``logs/widget_audit.jsonl`` instrumentation.
    """
    forced = str(os.environ.get("ANKIETERM_WIDGET_AUDIT_FORCE", "")).strip().lower() in {"1", "true", "yes", "on"}
    if not D.is_active() and not forced:
        return
    try:
        rec: Dict[str, Any] = dict(payload or {})
        rec.setdefault("event", event)
        # UTC timestamp for easier correlation
        rec.setdefault(
            "ts",
            _dt.datetime.utcnow().isoformat(timespec="milliseconds") + "Z",
        )
        AUDIT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with AUDIT_LOG_PATH.open("a", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False)
            f.write("\n")
    except Exception:
        # Last resort: swallow – logging must never crash the UI
        pass






@dataclass
class WidgetHandle:
    """Handle returned by widgets: quick access to SharedVar + widget key.

    ``first_mount`` and ``initial_value`` are deliberately carried with the
    handle.  Dynamic controls (for example settings that appear after a menu
    switch) must initialise the native Streamlit widget with the current
    SharedVar value.  Relying only on a pre-written ``session_state`` entry can
    let the browser submit the framework default (empty text, ``False`` or the
    first select option) and overwrite persisted panel settings.
    """

    var: SharedVar
    key: str  # streamlit session key for the widget
    first_mount: bool = False
    initial_value: Any = None
    bootstrap_key: str = ""
    sv_hash_key: str = ""
    widget_hash_key: str = ""

    def value(self, default: Any = None) -> Any:
        # 'controlled widget' – read from st.session_state
        return st.session_state.get(
            self.key,
            self.var.get(default, trace="SVGET_0001"),  # GET
        )

    def set(self, v: Any) -> None:
        # set SharedVar – on_change of other controls + epoch will propagate
        self.var.set(v, trace="SVSET_0001")  # SET


class Widgets:
    # ------------ common / plumbing ------------

    @staticmethod
    def _ctx(panel):
        """
        Resolve widget context:

        - iid:      stable per panel instance (BasePanel._instance_id)
        - area:     layout area ("body", "sidebar", "root" ...)
        - key_slot: logical slot for the panel (panel.key / _key_slot)
        """
        if panel is None:
            # Generic context for "global" widgets
            return "app", "root", "global"

        cls = panel.__class__
        iid = getattr(panel, "_instance_id", cls.__name__)
        area = getattr(panel, "_area", "body")
        key_slot = (
            getattr(panel, "_key_slot", None)
            or getattr(panel, "key", None)
            or cls.__name__
        )

        return iid, area, str(key_slot)

    @staticmethod
    def _anon_key(panel, kind: str, label: str, widget_id: Optional[str]) -> str:
        """
        Key generator for widgets WITHOUT SharedVar.

        Still provides rich, debuggable keys with:
        - kind
        - panel key
        - panel class
        - global widget index
        - optional instance label / widget_id
        """
        iid, area, _ = Widgets._ctx(panel)

        panel_cls = panel.__class__.__name__ if panel is not None else "Global"

        # IMPORTANT:
        # Many panels define `key = "..."` as a *class attribute* for routing.
        # However BasePanel also historically had a `key(...)` *method*.
        # If a panel does NOT override `key` as a string, `getattr(panel, "key")`
        # resolves to a bound method whose string representation includes a memory
        # address, making widget keys unstable across reruns.
        #
        # Therefore, for anonymous widgets (buttons, etc.) we always prefer the
        # stable `_key_slot` provided by the panel factory / wrapper chain.
        panel_key = getattr(panel, "_key_slot", None)

        if not panel_key:
            k = getattr(panel, "key", None)
            panel_key = k if (k is not None and not callable(k)) else None

        panel_key = panel_key or panel_cls

        inst = widget_id or (label and _slug(label)) or "inst"

        suffix_parts = [
            str(kind),
            f"inst={_slug(inst)}",
            f"pn={_slug(panel_key)}",
            f"pc={_slug(panel_cls)}",
        ]
        suffix = "|".join(suffix_parts)

        return widget_key(iid, area, suffix)


    @staticmethod
    def _resolve_var(var: VarLike, default: Any = None) -> SharedVar:
        if isinstance(var, SharedVar):
            if default is not None:
                # Make sure default is set once, if not already
                var.ensure_default(default)
            return var
        # var = SharedVar name (str)
        return SharedVar(str(var), default=default)

    @staticmethod
    def _seed_once(k: str, v: Any) -> None:
        if k not in st.session_state:
            st.session_state[k] = v

    @classmethod
    def _log_widget_call(
        cls,
        kind: str,
        panel,
        key: Optional[str],
        meta: Dict[str, Any],
    ) -> None:
        """
        Central logging for widget calls.

        kind  – widget type (text_input, selectbox, slider, button, ...)
        panel – panel instance or None
        key   – widget key (may be None)
        meta  – extra parameters (label, options, defaults, ...)
        """
        try:
            if panel is not None:
                iid, area, _ = cls._ctx(panel)
            else:
                iid, area, _ = "global", "root", "global"
        except Exception:
            iid, area = "?", "?"

        loc = _widget_call_location()
        meta_safe = dict(meta or {})
        # make sure location is both:
        # - top-level (for convenience)
        # - inside meta["location"] (your script checks there first)
        meta_safe.setdefault("location", loc)

        payload: Dict[str, Any] = {
            "kind": kind,
            "key": key,
            "iid": iid,
            "area": area,
            "location": loc,
            "meta": meta_safe,
        }

        # Existing debug channel
        D.dbg_kv("widget.call", payload)

        # JSONL for your analyser
        _audit_log_event("widget_call", payload)



    @classmethod
    def _bind(
        cls,
        panel,
        *,
        var: VarLike,
        default: Any,
        kind: str,
        name_suffix: Optional[str],
        label: str,
        widget_id: Optional[str],
    ) -> tuple[WidgetHandle, str, Any]:
        """
        Common widget binding:
        - decide widget key (rich, globally unique)
        - seed st.session_state[...] in a safe way
        - log binding to JSONL
        - return handle + key + initial value
        """
        # 1) Resolve SharedVar from VarLike
        sv = cls._resolve_var(var, default=default)

        # 2) Determine a stable var name for the key
        var_name_attr = getattr(sv, "name", None)
        if callable(var_name_attr):
            var_name = var_name_attr()
        else:
            var_name = var_name_attr or "var"

        shared_key = getattr(sv, "key", None) or var_name

        # 3) Resolve panel context (iid, area, key_slot)
        iid, area, key_slot = cls._ctx(panel)

        # Ensure per-call-site uniqueness when widget_id is not provided
        if widget_id is None:
            widget_id = _callsite_widget_id()

        panel_cls = panel.__class__.__name__ if panel is not None else "Global"
        panel_key = (
            getattr(panel, "_key_slot", None)
            or getattr(panel, "key", None)
            or key_slot
            or panel_cls
        )

        # 4) Build logical suffix for widget_key – includes:
        #    - widget kind
        #    - SharedVar name
        #    - panel key
        #    - panel class
        #    - global widget index

        parts = [
            str(kind),
            f"sv={_slug(shared_key)}",
            f"pn={_slug(panel_key)}",
            f"pc={_slug(panel_cls)}",
        ]
        if name_suffix:
            parts.append(f"sfx={_slug(str(name_suffix))}")
        if widget_id:
            parts.append(f"id={_slug(str(widget_id))}")

        suffix = "|".join(parts)

        # 5) Real widget key
        wkey = widget_key(iid, area, suffix)

        # 6) Log binding for offline analysis
        callsite = _widget_call_location()
        cls._log_binding_event(
            shared_key=shared_key,
            widget_key_str=wkey,
            iid=iid,
            area=area,
            panel=panel,
            kind=kind,
            title=label,
            callsite=callsite,
        )

        # The handle is completed after reconciliation, because first-mount
        # metadata is part of the widget contract.

        # 7) Safe session_state sync (SharedVar <-> Streamlit widget)
        #
        # Root cause of "snap back"/auto-overwrite was aggressive pushing of the
        # SharedVar value into Streamlit's widget state during reruns.
        #
        # Policy:
        #   - If the widget key is missing -> seed from SharedVar (initial value).
        #   - Otherwise keep the current widget value (user edit-in-progress),
        #     UNLESS the SharedVar changed *and* the widget was not modified since
        #     the previous render.
        #
        # This still keeps multiple widgets bound to the same SharedVar in sync,
        # but prevents the "self-overwriting" effect while typing.

        missing = object()
        sv_hash_key = f"{wkey}::sv_hash"
        w_hash_key = f"{wkey}::w_hash"
        bootstrap_key = f"{wkey}::bootstrap_guard"

        current = sv.get(default, trace="SVGET_BIND")  # GET
        cur_sv_hash = _value_hash(current)

        existing = st.session_state.get(wkey, missing)  # GET
        first_mount = existing is missing
        if first_mount:
            init_val = current

            # IMPORTANT: do not pre-write the native widget key here.  For a
            # dynamically introduced widget Streamlit's browser-side default
            # may otherwise win the first reconciliation and invoke on_change
            # with "", False or options[0].  The individual widget passes
            # ``init_val`` through its native ``value``/``index``/``default``
            # argument on first mount instead.
            st.session_state[sv_hash_key] = cur_sv_hash
            st.session_state[w_hash_key] = _value_hash(init_val)
            st.session_state[bootstrap_key] = {
                "expected": init_val,
                "mounted_at": time.monotonic(),
                "remaining_renders": 3,
            }

            D.dbg_kv(
                "widget.sync",
                {"key": wkey, "source": "first-mount-native-value", "value": repr(init_val)},
            )
            _audit_log_event(
                "sync",
                {
                    "shared_key": str(shared_key),
                    "widget_key": wkey,
                    "source": "first-mount-native-value",
                },
            )
        else:
            init_val = existing

            # Keep a short-lived guard for late browser callbacks from the
            # first mount.  It is removed after a few clean renders or a small
            # time window; normal user edits remain unaffected.
            guard = st.session_state.get(bootstrap_key)
            if isinstance(guard, dict):
                remaining = int(guard.get("remaining_renders", 0) or 0) - 1
                age = max(0.0, time.monotonic() - float(guard.get("mounted_at", 0.0) or 0.0))
                if remaining <= 0 or age > 5.0:
                    st.session_state.pop(bootstrap_key, None)
                else:
                    guard["remaining_renders"] = remaining
                    st.session_state[bootstrap_key] = guard

            last_sv_hash = st.session_state.get(sv_hash_key)  # GET
            last_w_hash  = st.session_state.get(w_hash_key)   # GET

            # If we have legacy session_state without hashes (or Streamlit cleaned them),
            # establish a baseline so we can correctly detect "dirty" edits.
            if last_sv_hash is None:
                last_sv_hash = cur_sv_hash
                st.session_state[sv_hash_key] = last_sv_hash
            if last_w_hash is None:
                last_w_hash = _value_hash(existing)
                st.session_state[w_hash_key] = last_w_hash

            existing_hash = _value_hash(existing)
            sv_changed = (cur_sv_hash != last_sv_hash)
            widget_dirty = (existing_hash != last_w_hash)

            if sv_changed and (not widget_dirty):
                init_val = current
                st.session_state[wkey] = init_val
                D.dbg_kv(
                    "widget.sync",
                    {
                        "key": wkey,
                        "source": "sync-from-sharedvar",
                        "sv": repr(current),
                        "prev_sv_hash": last_sv_hash,
                        "cur_sv_hash": cur_sv_hash,
                    },
                )
                _audit_log_event("sync", {"shared_key": str(shared_key), "widget_key": wkey, "source": "sync-from-sharedvar"})
            else:
                D.dbg_kv(
                    "widget.sync",
                    {
                        "key": wkey,
                        "source": "keep-existing",
                        "sv_changed": sv_changed,
                        "widget_dirty": widget_dirty,
                        "widget_value": repr(existing),
                        "sv": repr(current),
                    },
                )

            # Update hashes for next render (post decision)
            st.session_state[sv_hash_key] = cur_sv_hash
            st.session_state[w_hash_key] = _value_hash(st.session_state.get(wkey, init_val))

        handle = WidgetHandle(
            var=sv,
            key=wkey,
            first_mount=bool(first_mount),
            initial_value=init_val,
            bootstrap_key=bootstrap_key,
            sv_hash_key=sv_hash_key,
            widget_hash_key=w_hash_key,
        )
        return handle, wkey, init_val

    @staticmethod
    def _simple_key(
        panel,
        *,
        kind: str,
        label: Optional[str] = None,
        widget_id: Optional[str] = None,
    ) -> str:
        """
        Thin wrapper over _anon_key so that *all* widgets,
        even those without SharedVar, share the same rich key scheme.
        """
        return Widgets._anon_key(panel, kind=kind, label=label or "", widget_id=widget_id)

    # ---------- unified on_change for live widgets ----------

    @classmethod
    def _log_binding_event(
        cls,
        *,
        shared_key: str,
        widget_key_str: str,
        iid: str,
        area: str,
        panel,
        kind: str,
        title: str,
        callsite: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Single place to log 'binding' events for widget_audit.jsonl.
        """
        if panel is not None:
            panel_iid = getattr(panel, "_instance_id", iid) or iid
        else:
            panel_iid = iid or "global"

        payload: Dict[str, Any] = {
            "shared_key": str(shared_key),
            "widget_key": str(widget_key_str),
            "panel_iid": str(panel_iid),
            "area": str(area or "<area>"),
            "title": str(title or ""),
            "kind": str(kind or "<kind>"),
        }

        # JSONL for your audit script
        _audit_log_event("binding", payload)

        # Keep existing debug channel too (optional but handy)
        try:
            D.dbg_kv("widget.binding", payload)
        except Exception:
            pass

    @classmethod
    def _on_change(
        cls,
        handle: WidgetHandle,
        coerce: Callable[[Any], Any],
        *,
        framework_default: Any = _NO_FRAMEWORK_DEFAULT,
    ) -> Callable[[], None]:
        """
        Unified on_change callback.
        """
        def cb():
            raw = st.session_state.get(handle.key, None)  # GET

            try:
                new_val = coerce(raw)
            except Exception as e:
                D.dbg_kv("widget.on_change.coerce_error", {
                    "key": handle.key,
                    "raw_value": repr(raw),
                    "coerce": getattr(coerce, "__name__", repr(coerce)),
                    "error": repr(e),
                })
                D.dbg_exc("WIDGET_ON_CHANGE_COERCE")
                return

            # Current value in SharedVar (source of truth)
            try:
                old_val = handle.var.get(trace="SVGET_0003")  # GET
            except Exception as e:
                old_val = None
                D.dbg_kv("widget.on_change.var_get_error", {
                    "key": handle.key,
                    "error": repr(e),
                })

            # A dynamically mounted widget can occasionally report its native
            # framework default before the browser has applied the value sent
            # by Python.  The debug incident that motivated this guard changed
            # panel titles to "", moved a sidebar to the first select option
            # and disabled visibility/container toggles in one callback burst.
            guard = st.session_state.get(handle.bootstrap_key) if handle.bootstrap_key else None
            if isinstance(guard, dict):
                expected = guard.get("expected")
                mounted_at = float(guard.get("mounted_at", 0.0) or 0.0)
                guard_age = max(0.0, time.monotonic() - mounted_at) if mounted_at else 0.0
                guard_is_fresh = mounted_at <= 0.0 or guard_age <= 2.0
                looks_like_bootstrap_default = (
                    guard_is_fresh
                    and framework_default is not _NO_FRAMEWORK_DEFAULT
                    and new_val == framework_default
                    and new_val != expected
                    and old_val == expected
                )
                if looks_like_bootstrap_default:
                    st.session_state[handle.key] = expected
                    if handle.sv_hash_key:
                        st.session_state[handle.sv_hash_key] = _value_hash(expected)
                    if handle.widget_hash_key:
                        st.session_state[handle.widget_hash_key] = _value_hash(expected)
                    st.session_state.pop(handle.bootstrap_key, None)
                    D.dbg_kv(
                        "widget.on_change.bootstrap_rejected",
                        {
                            "key": handle.key,
                            "expected": repr(expected),
                            "received": repr(new_val),
                            "framework_default": repr(framework_default),
                        },
                    )
                    shared_name = str(getattr(handle.var, "key", "<unknown>"))
                    _audit_log_event(
                        "bootstrap_rejected",
                        {
                            "shared_key": shared_name,
                            "widget_key": handle.key,
                            "expected": repr(expected),
                            "received": repr(new_val),
                        },
                    )
                    try:
                        from core.telemetry import emit

                        emit(
                            "ui.widget.bootstrap_default_rejected",
                            message="A late framework-default callback was rejected before it could change a panel setting.",
                            level="WARNING",
                            source="ui.widgets",
                            object_type="widget_setting",
                            object_id=shared_name,
                            tag="widget-state-guard",
                            payload={
                                "widget_key_sha1": hashlib.sha1(handle.key.encode("utf-8")).hexdigest()[:12],
                                "expected_type": type(expected).__name__,
                                "received_type": type(new_val).__name__,
                            },
                            update_status=False,
                        )
                    except Exception:
                        pass
                    return
                # A real edit (or an acknowledgement carrying the expected
                # value) disarms the first-mount guard.
                st.session_state.pop(handle.bootstrap_key, None)

            if new_val == old_val:
                D.dbg_kv("widget.on_change.noop", {
                    "key": handle.key,
                    "value": repr(new_val),
                })
                return

            handle.var.set(new_val, trace="SVSET_0002")  # SET
            bump_epoch(reason="widget.on_change", key=handle.key)


            shared_key = (
                getattr(handle.var, "key", None)
                or getattr(handle.var, "name", None)
                or "<unknown>"
            )

            _audit_log_event(
                "on_change",
                {
                    "shared_key": str(shared_key),
                    "widget_key": handle.key,
                },
            )

            D.dbg_kv("widget.on_change.update", {
                "key": handle.key,
                "old_value": repr(old_val),
                "new_value": repr(new_val),
            })

        return cb

    # ------------ individual widgets (thin, DRY) ------------

    @classmethod
    def text(
        cls,
        panel,
        *,
        label: str,
        var: VarLike,
        default: str = "",
        name: Optional[str] = None,
        widget_id: Optional[str] = None,
        password: bool = False,
        placeholder: str = "",
        help: str = "",
    ) -> WidgetHandle:
        """
        Universal text field.
        """
        h, wkey, _ = cls._bind(
            panel,
            var=var,
            default=str(default),
            kind="txt",
            name_suffix=name,
            label=label,
            widget_id=widget_id,
        )

        var_name_attr = getattr(h.var, "name", None)
        if callable(var_name_attr):
            var_name = var_name_attr()
        else:
            var_name = var_name_attr or str(var)

        cls._log_widget_call(
            kind="text_input",
            panel=panel,
            key=wkey,
            meta={
                "label": label,
                "var_name": var_name,
                "default": default,
                "password": password,
                "widget_id": widget_id,
                "placeholder": placeholder,
                "help": help,
            },
        )

        t_label       = _tr(label)
        t_help        = _tr(help) if help else None
        t_placeholder = _tr(placeholder) if placeholder else None

        if password:
            show_key = f"{wkey}::show"
            show = st.session_state.get(show_key, False)  # GET

            cols = st.columns([0.8, 0.2])
            with cols[0]:
                text_kwargs: Dict[str, Any] = {}
                if h.first_mount:
                    text_kwargs["value"] = str(h.initial_value or "")
                st.text_input(
                    t_label,
                    key=wkey,
                    type=("password" if not show else "default"),
                    placeholder=t_placeholder,
                    help=t_help,
                    on_change=cls._on_change(h, str, framework_default=""),
                    **text_kwargs,
                )
            with cols[1]:
                st.checkbox(
                    _tr("Show"),
                    key=show_key,
                    value=show,
                    help=_tr("Show / hide secret value"),
                )
        else:
            text_kwargs = {}
            if h.first_mount:
                text_kwargs["value"] = str(h.initial_value or "")
            st.text_input(
                t_label,
                key=wkey,
                placeholder=t_placeholder,
                help=t_help,
                on_change=cls._on_change(h, str, framework_default=""),
                **text_kwargs,
            )

        return h

    @classmethod
    def text_area(
        cls,
        panel,
        *,
        label: str,
        var: VarLike,
        default: str = "",
        height: Optional[int] = None,
        name: Optional[str] = None,
        widget_id: Optional[str] = None,
    ) -> WidgetHandle:
        h, wkey, _ = cls._bind(
            panel,
            var=var,
            default=str(default),
            kind="txa",
            name_suffix=name,
            label=label,
            widget_id=widget_id,
        )

        var_name_attr = getattr(h.var, "name", None)
        if callable(var_name_attr):
            var_name = var_name_attr()
        else:
            var_name = var_name_attr or str(var)

        cls._log_widget_call(
            kind="text_area",
            panel=panel,
            key=wkey,
            meta={
                "label": label,
                "var_name": var_name,
                "default": default,
                "height": height,
                "widget_id": widget_id,
            },
        )

        t_label = _tr(label)
        text_area_kwargs: Dict[str, Any] = {}
        if h.first_mount:
            text_area_kwargs["value"] = str(h.initial_value or "")
        st.text_area(
            t_label,
            key=wkey,
            height=height,
            on_change=cls._on_change(h, str, framework_default=""),
            **text_area_kwargs,
        )
        return h

    @classmethod
    def text_area_display(
        cls,
        panel,
        *,
        label: str,
        value: str,
        height: int | None = None,
        widget_id: str | None = None,
    ) -> None:
        """
        Read-only multiline text.
        """
        wkey = cls._simple_key(
            panel,
            kind="txa_disp",
            label=label,
            widget_id=widget_id,
        )

        cls._log_widget_call(
            kind="text_area_display",
            panel=panel,
            key=wkey,
            meta={
                "label": label,
                "value_preview": value[:120],
                "height": height,
                "widget_id": widget_id,
            },
        )

        st.text_area(_tr(label), value, height=height, key=wkey)

    @classmethod
    def file_uploader(
        cls,
        panel,
        *,
        label: str,
        type: Optional[Sequence[str]] = None,
        accept_multiple_files: bool = False,
        widget_id: str | None = None,
        help_text: str | None = None,
    ):
        """
        Wrapper around st.file_uploader using the project widget key system.
        Intended for browse/upload use cases in configuration panels.
        """
        wkey = cls._simple_key(
            panel,
            kind="upl",
            label=label,
            widget_id=widget_id,
        )

        cls._log_widget_call(
            kind="file_uploader",
            panel=panel,
            key=wkey,
            meta={
                "label": label,
                "type": list(type) if type else None,
                "accept_multiple_files": accept_multiple_files,
                "widget_id": widget_id,
            },
        )

        t_label = _tr(label)
        return st.file_uploader(
            t_label,
            type=list(type) if type else None,
            accept_multiple_files=accept_multiple_files,
            key=wkey,
            help=_tr(help_text) if help_text else None,
        )


    @classmethod
    def number(
        cls,
        panel,
        *,
        label: str,
        var: VarLike,
        default: float = 0.0,
        step: Optional[float] = None,
        min_value: Optional[float] = None,
        max_value: Optional[float] = None,
        name: Optional[str] = None,
        widget_id: Optional[str] = None,
    ) -> WidgetHandle:
        # Streamlit requires value/min/max/step to use one numerical type.  A
        # large part of the legacy control panel describes integer settings
        # with integer bounds, while analytical controls use floats.
        supplied_numeric = [item for item in (step, min_value, max_value) if item is not None]
        integer_mode = (
            all(isinstance(item, int) and not isinstance(item, bool) for item in supplied_numeric)
            if supplied_numeric
            else isinstance(default, int) and not isinstance(default, bool)
        )
        cast: Callable[[Any], Any] = int if integer_mode else float
        normalized_default = cast(default)

        h, wkey, cur = cls._bind(
            panel,
            var=var,
            default=normalized_default,
            kind="num",
            name_suffix=name,
            label=label,
            widget_id=widget_id,
        )

        var_name_attr = getattr(h.var, "name", None)
        if callable(var_name_attr):
            var_name = var_name_attr()
        else:
            var_name = var_name_attr or str(var)

        cls._log_widget_call(
            kind="number_input",
            panel=panel,
            key=wkey,
            meta={
                "label": label,
                "var_name": var_name,
                "default": default,
                "step": step,
                "min_value": min_value,
                "max_value": max_value,
                "widget_id": widget_id,
                "numeric_mode": "integer" if integer_mode else "float",
            },
        )

        # --- NORMALIZE SHAREDVAR, not session_state -------------------
        clamped = cast(cur)
        typed_min = cast(min_value) if min_value is not None else None
        typed_max = cast(max_value) if max_value is not None else None
        typed_step = cast(step) if step is not None else None
        if typed_min is not None:
            clamped = max(typed_min, clamped)
        if typed_max is not None:
            clamped = min(typed_max, clamped)

        if clamped != cur or type(clamped) is not type(cur):
            # Update source-of-truth only, epoch will make widgets re-seed.
            h.var.set(clamped, trace="SVSET_CLAMP_NUM")
            bump_epoch(reason="widget.clamp.num", key=wkey)
        # --------------------------------------------------------------

        t_label = _tr(label)
        number_kwargs: Dict[str, Any] = {}
        if h.first_mount:
            number_kwargs["value"] = clamped
        framework_number_default = typed_min if typed_min is not None else cast(0)
        st.number_input(
            t_label,
            key=wkey,
            step=typed_step,
            min_value=typed_min,
            max_value=typed_max,
            on_change=cls._on_change(
                h,
                cast,
                framework_default=framework_number_default,
            ),
            **number_kwargs,
        )
        return h

    @classmethod
    def slider(
        cls,
        panel,
        *,
        label: str,
        var: VarLike,
        min_value: float,
        max_value: float,
        default: Optional[float] = None,
        step: Optional[float] = None,
        name: Optional[str] = None,
        widget_id: Optional[str] = None,
    ) -> WidgetHandle:
        base = float(default if default is not None else min_value)
        h, wkey, cur = cls._bind(
            panel,
            var=var,
            default=base,
            kind="sld",
            name_suffix=name,
            label=label,
            widget_id=widget_id,
        )

        var_name_attr = getattr(h.var, "name", None)
        if callable(var_name_attr):
            var_name = var_name_attr()
        else:
            var_name = var_name_attr or str(var)

        cls._log_widget_call(
            kind="slider",
            panel=panel,
            key=wkey,
            meta={
                "label": label,
                "var_name": var_name,
                "default": default,
                "min_value": min_value,
                "max_value": max_value,
                "step": step,
                "widget_id": widget_id,
            },
        )

        # --- NORMALIZE SHAREDVAR, not session_state -------------------
        clamped = float(cur)
        clamped = max(float(min_value), min(float(max_value), clamped))
        if clamped != cur:
            h.var.set(clamped, trace="SVSET_CLAMP_SLD")
            bump_epoch(reason="widget.clamp.slider", key=wkey)
        # --------------------------------------------------------------

        t_label = _tr(label)
        slider_kwargs: Dict[str, Any] = {}
        if h.first_mount:
            slider_kwargs["value"] = float(clamped)
        st.slider(
            t_label,
            min_value=float(min_value),
            max_value=float(max_value),
            step=step,
            key=wkey,
            on_change=cls._on_change(
                h,
                float,
                framework_default=float(min_value),
            ),
            **slider_kwargs,
        )
        return h

    @classmethod
    def select(
        cls,
        panel,
        *,
        label: str,
        var: VarLike,
        options: Sequence[str],
        default: Optional[str] = None,
        name: Optional[str] = None,
        widget_id: Optional[str] = None,
        format_func: Optional[Callable[[str], str]] = None,
        translate_options: bool = False,
    ) -> WidgetHandle:
        dflt = default if default is not None else (options[0] if options else "")
        h, wkey, cur = cls._bind(
            panel,
            var=var,
            default=dflt,
            kind="sel",
            name_suffix=name,
            label=label,
            widget_id=widget_id,
        )

        var_name_attr = getattr(h.var, "name", None)
        if callable(var_name_attr):
            var_name = var_name_attr()
        else:
            var_name = var_name_attr or str(var)

        cls._log_widget_call(
            kind="selectbox",
            panel=panel,
            key=wkey,
            meta={
                "label": label,
                "var_name": var_name,
                "default": dflt,
                "options": list(options),
                "widget_id": widget_id,
                "translate_options": translate_options,
            },
        )

        # --- NORMALIZE SHAREDVAR, not session_state -------------------
        if options and cur not in options:
            h.var.set(dflt, trace="SVSET_CLAMP_SEL")
            bump_epoch(reason="widget.clamp.select", key=wkey)
        # --------------------------------------------------------------

        option_list = list(options)
        selected_value = cur if cur in option_list else dflt
        select_kwargs: Dict[str, Any] = {}
        if h.first_mount and option_list:
            select_kwargs["index"] = option_list.index(selected_value)

        t_label = _tr(label)
        option_formatter = format_func or (
            (lambda value: _tr(str(value))) if translate_options else str
        )
        st.selectbox(
            t_label,
            options=option_list,
            format_func=option_formatter,
            key=wkey,
            on_change=cls._on_change(
                h,
                str,
                framework_default=(option_list[0] if option_list else ""),
            ),
            **select_kwargs,
        )
        return h


    @classmethod
    def multiselect(
        cls,
        panel,
        *,
        label: str,
        var: VarLike,
        options: Sequence[str],
        default: Optional[Sequence[str]] = None,
        name: Optional[str] = None,
        widget_id: Optional[str] = None,
        format_func: Optional[Callable[[str], str]] = None,
        translate_options: bool = False,
    ) -> WidgetHandle:
        dflt = list(default) if default is not None else []
        h, wkey, cur = cls._bind(
            panel,
            var=var,
            default=dflt,
            kind="msl",
            name_suffix=name,
            label=label,
            widget_id=widget_id,
        )

        var_name_attr = getattr(h.var, "name", None)
        if callable(var_name_attr):
            var_name = var_name_attr()
        else:
            var_name = var_name_attr or str(var)

        cls._log_widget_call(
            kind="multiselect",
            panel=panel,
            key=wkey,
            meta={
                "label": label,
                "var_name": var_name,
                "default": dflt,
                "options": list(options),
                "widget_id": widget_id,
                "translate_options": translate_options,
            },
        )

        # --- NORMALIZE SHAREDVAR, not session_state -------------------
        cur_list = list(cur or [])
        filtered = [o for o in cur_list if o in options]
        if filtered != cur_list:
            h.var.set(filtered, trace="SVSET_CLAMP_MSEL")
            bump_epoch(reason="widget.clamp.multiselect", key=wkey)
        # --------------------------------------------------------------

        multiselect_kwargs: Dict[str, Any] = {}
        if h.first_mount:
            multiselect_kwargs["default"] = list(filtered)

        t_label = _tr(label)
        option_formatter = format_func or (
            (lambda value: _tr(str(value))) if translate_options else str
        )
        st.multiselect(
            t_label,
            options=list(options),
            format_func=option_formatter,
            key=wkey,
            on_change=cls._on_change(h, list, framework_default=[]),
            **multiselect_kwargs,
        )
        return h


    @classmethod
    def toggle(
        cls,
        panel,
        *,
        label: str,
        var: VarLike,
        default: bool = False,
        name: Optional[str] = None,
        widget_id: Optional[str] = None,
    ) -> WidgetHandle:
        h, wkey, _ = cls._bind(
            panel,
            var=var,
            default=bool(default),
            kind="tgl",
            name_suffix=name,
            label=label,
            widget_id=widget_id,
        )

        var_name_attr = getattr(h.var, "name", None)
        if callable(var_name_attr):
            var_name = var_name_attr()
        else:
            var_name = var_name_attr or str(var)

        cls._log_widget_call(
            kind="toggle",
            panel=panel,
            key=wkey,
            meta={
                "label": label,
                "var_name": var_name,
                "default": default,
                "widget_id": widget_id,
            },
        )

        toggle_kwargs: Dict[str, Any] = {}
        if h.first_mount:
            toggle_kwargs["value"] = bool(h.initial_value)

        t_label = _tr(label)
        st.toggle(
            t_label,
            key=wkey,
            on_change=cls._on_change(h, bool, framework_default=False),
            **toggle_kwargs,
        )
        return h

    @classmethod
    def radio(
        cls,
        panel,
        *,
        label: str,
        var: VarLike,
        options: Sequence[str],
        default: Optional[str] = None,
        horizontal: bool = False,
        name: Optional[str] = None,
        widget_id: Optional[str] = None,
        format_func: Optional[Callable[[str], str]] = None,
        translate_options: bool = False,
    ) -> WidgetHandle:
        dflt = default if default is not None else (options[0] if options else "")
        h, wkey, cur = cls._bind(
            panel,
            var=var,
            default=dflt,
            kind="rad",
            name_suffix=name,
            label=label,
            widget_id=widget_id,
        )

        var_name_attr = getattr(h.var, "name", None)
        if callable(var_name_attr):
            var_name = var_name_attr()
        else:
            var_name = var_name_attr or str(var)

        cls._log_widget_call(
            kind="radio",
            panel=panel,
            key=wkey,
            meta={
                "label": label,
                "var_name": var_name,
                "default": dflt,
                "options": list(options),
                "horizontal": horizontal,
                "widget_id": widget_id,
                "translate_options": translate_options,
            },
        )

        # --- NORMALIZE SHAREDVAR, not session_state -------------------
        if options and cur not in options:
            h.var.set(dflt, trace="SVSET_CLAMP_RAD")
            bump_epoch(reason="widget.clamp.radio", key=wkey)
        # --------------------------------------------------------------

        option_list = list(options)
        selected_value = cur if cur in option_list else dflt
        radio_kwargs: Dict[str, Any] = {}
        if h.first_mount and option_list:
            radio_kwargs["index"] = option_list.index(selected_value)

        t_label = _tr(label)
        option_formatter = format_func or (
            (lambda value: _tr(str(value))) if translate_options else str
        )
        st.radio(
            t_label,
            options=option_list,
            format_func=option_formatter,
            horizontal=horizontal,
            key=wkey,
            on_change=cls._on_change(
                h,
                str,
                framework_default=(option_list[0] if option_list else ""),
            ),
            **radio_kwargs,
        )
        return h

    @classmethod
    def date_input(
        cls,
        panel,
        *,
        label: str,
        var: VarLike,
        default: Optional[_dt.date] = None,
        name: Optional[str] = None,
        widget_id: Optional[str] = None,
    ) -> WidgetHandle:
        dflt = default or _dt.date.today()
        h, wkey, _ = cls._bind(
            panel,
            var=var,
            default=dflt,
            kind="dat",
            name_suffix=name,
            label=label,
            widget_id=widget_id,
        )

        var_name_attr = getattr(h.var, "name", None)
        if callable(var_name_attr):
            var_name = var_name_attr()
        else:
            var_name = var_name_attr or str(var)

        cls._log_widget_call(
            kind="date_input",
            panel=panel,
            key=wkey,
            meta={
                "label": label,
                "var_name": var_name,
                "default": dflt,
                "widget_id": widget_id,
            },
        )

        date_kwargs: Dict[str, Any] = {}
        if h.first_mount:
            date_kwargs["value"] = h.initial_value

        t_label = _tr(label)
        st.date_input(
            t_label,
            key=wkey,
            on_change=cls._on_change(h, lambda x: x),
            **date_kwargs,
        )
        return h

    @classmethod
    def time_input(
        cls,
        panel,
        *,
        label: str,
        var: VarLike,
        default: Optional[_dt.time] = None,
        name: Optional[str] = None,
        widget_id: Optional[str] = None,
    ) -> WidgetHandle:
        dflt = default or _dt.time(9, 0, 0)
        h, wkey, _ = cls._bind(
            panel,
            var=var,
            default=dflt,
            kind="tim",
            name_suffix=name,
            label=label,
            widget_id=widget_id,
        )

        var_name_attr = getattr(h.var, "name", None)
        if callable(var_name_attr):
            var_name = var_name_attr()
        else:
            var_name = var_name_attr or str(var)

        cls._log_widget_call(
            kind="time_input",
            panel=panel,
            key=wkey,
            meta={
                "label": label,
                "var_name": var_name,
                "default": dflt,
                "widget_id": widget_id,
            },
        )

        time_kwargs: Dict[str, Any] = {}
        if h.first_mount:
            time_kwargs["value"] = h.initial_value

        t_label = _tr(label)
        st.time_input(
            t_label,
            key=wkey,
            on_change=cls._on_change(h, lambda x: x),
            **time_kwargs,
        )
        return h

    @classmethod
    def color_picker(
        cls,
        panel,
        *,
        label: str,
        var: VarLike,
        default: str = "#000000",
        name: Optional[str] = None,
        widget_id: Optional[str] = None,
    ) -> WidgetHandle:
        h, wkey, _ = cls._bind(
            panel,
            var=var,
            default=str(default),
            kind="col",
            name_suffix=name,
            label=label,
            widget_id=widget_id,
        )

        var_name_attr = getattr(h.var, "name", None)
        if callable(var_name_attr):
            var_name = var_name_attr()
        else:
            var_name = var_name_attr or str(var)

        cls._log_widget_call(
            kind="color_picker",
            panel=panel,
            key=wkey,
            meta={
                "label": label,
                "var_name": var_name,
                "default": default,
                "widget_id": widget_id,
            },
        )

        color_kwargs: Dict[str, Any] = {}
        if h.first_mount:
            color_kwargs["value"] = str(h.initial_value or default)

        t_label = _tr(label)
        st.color_picker(
            t_label,
            key=wkey,
            on_change=cls._on_change(h, str, framework_default="#000000"),
            **color_kwargs,
        )
        return h

    # helper: read value without creating widget
    @staticmethod
    def value(var: VarLike, default: Any = None) -> Any:
        sv = var if isinstance(var, SharedVar) else SharedVar(var, default=default)
        return sv.get(default, trace="SVGET_0004")  # GET

    # ---------- layout / containers ----------

    @staticmethod
    @contextmanager
    def expander(*args, **kwargs):
        """
        Compatible forms:
        - W.expander("Label", expanded=False)
        - W.expander(panel, "Label", expanded=False)
        """
        expanded = kwargs.pop("expanded", False)
        if kwargs:
            raise TypeError(f"Unexpected keyword arguments: {', '.join(kwargs.keys())}")

        if len(args) == 1:
            label = args[0]
        elif len(args) >= 2:
            label = args[1]
        else:
            raise TypeError("Widgets.expander() missing required argument: 'label'")

        with st.expander(_tr(str(label)), expanded=expanded):
            yield

    @staticmethod
    def columns(*args):
        """
        Compatible forms:
        - W.columns([1, 2])
        - W.columns(panel, [1, 2])
        """
        if len(args) == 1:
            spec = args[0]
        elif len(args) >= 2:
            spec = args[1]
        else:
            raise TypeError("Widgets.columns() missing required argument: 'spec'")
        return st.columns(spec)

    @staticmethod
    def caption(*args, **kwargs) -> None:
        text = kwargs.pop("text", None)
        if kwargs:
            raise TypeError(f"Unexpected keyword arguments: {', '.join(kwargs.keys())}")
        if text is None:
            if len(args) == 1:
                text = args[0]
            elif len(args) >= 2:
                text = args[1]
            else:
                raise TypeError("Widgets.caption() missing required positional argument: 'text'")
        st.caption(_tr(str(text)))

    @classmethod
    def log_output(
        cls,
        panel,
        *,
        label: str,
        value: Any,
        height: int = 280,
        widget_id: str | None = None,
    ) -> None:
        """Render a read-only, scrollable log view.

        Debug output is a display value rather than editable application state.
        The content digest is included in the key so a refreshed buffer cannot
        be replaced by stale Streamlit widget state.
        """
        text = str(value if value is not None else "")
        try:
            safe_height = max(100, int(height or 280))
        except (TypeError, ValueError):
            safe_height = 280

        base_key = cls._simple_key(
            panel,
            kind="log",
            label=label,
            widget_id=widget_id,
        )
        content_digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]
        wkey = f"{base_key}|content={content_digest}"

        cls._log_widget_call(
            kind="log_output",
            panel=panel,
            key=wkey,
            meta={
                "label": label,
                "height": safe_height,
                "widget_id": widget_id,
                "read_only": True,
            },
        )

        hidden_label = str(label or "").startswith("__")
        rendered_label = _tr("Log output") if hidden_label else _tr(str(label))
        st.text_area(
            rendered_label,
            value=text,
            height=safe_height,
            disabled=True,
            key=wkey,
            label_visibility="collapsed" if hidden_label else "visible",
        )

    @staticmethod
    def header(*args, **kwargs) -> None:
        icon = kwargs.pop("icon", "")
        level = kwargs.pop("level", 3)
        title = kwargs.pop("title", None)
        if kwargs:
            raise TypeError(f"Unexpected keyword arguments: {', '.join(kwargs.keys())}")

        if title is None:
            if len(args) == 1:
                title = args[0]
            elif len(args) >= 2:
                title = args[1]
            else:
                raise TypeError("Widgets.header() missing required argument: 'title'")

        t_title = _tr(str(title))
        icon_str = str(icon or "").strip()
        label = f"{icon_str} {t_title}".strip()
        try:
            lvl = int(level or 3)
        except Exception:
            lvl = 3
        lvl = max(1, min(6, lvl))
        if label:
            st.markdown(f"{'#' * lvl} {label}")

    @staticmethod
    def write(*args) -> None:
        obj = args[0] if len(args) == 1 else args[1] if len(args) >= 2 else None
        if isinstance(obj, str):
            st.write(_tr(obj))
        else:
            st.write(obj)

    @staticmethod
    def markdown(*args, **kwargs) -> None:
        text = kwargs.pop("text", None)
        if kwargs:
            raise TypeError(f"Unexpected keyword arguments: {', '.join(kwargs.keys())}")
        if text is None:
            if len(args) == 1:
                text = args[0]
            elif len(args) >= 2:
                text = args[1]
            else:
                raise TypeError("Widgets.markdown() missing required positional argument: 'text'")
        if text is None:
            return
        s = str(text)
        if "<" not in s or ">" not in s:
            st.markdown(_tr(s))
            return
        pattern = r"(<code>.*?</code>|</?[^>]+>)"
        tag_map = {}
        out_parts = []
        counter = 1
        pos = 0
        for m in re.finditer(pattern, s, flags=re.DOTALL):
            start, end = m.start(), m.end()
            if start > pos:
                out_parts.append(s[pos:start])
            html_fragment = m.group(0)
            placeholder = f"[{counter}]"
            counter += 1
            tag_map[placeholder] = html_fragment
            out_parts.append(placeholder)
            pos = end
        if pos < len(s):
            out_parts.append(s[pos:])
        template = "".join(out_parts)
        translated = _tr(template)
        for placeholder, html_fragment in tag_map.items():
            translated = translated.replace(placeholder, html_fragment)
        st.markdown(translated, unsafe_allow_html=True)

    @staticmethod
    def tr(text: str) -> str:
        return _tr(text)

    @staticmethod
    def info(*args, **kwargs) -> None:
        text = kwargs.pop("text", None)
        if kwargs:
            raise TypeError(f"Unexpected keyword arguments: {', '.join(kwargs.keys())}")
        if text is None:
            if len(args) == 1:
                text = args[0]
            elif len(args) >= 2:
                text = args[1]
            else:
                raise TypeError("Widgets.info() missing required argument: 'text'")
        st.info(_tr(str(text)))

    @staticmethod
    def warning(*args, **kwargs) -> None:
        text = kwargs.pop("text", None)
        if kwargs:
            raise TypeError(f"Unexpected keyword arguments: {', '.join(kwargs.keys())}")
        if text is None:
            if len(args) == 1:
                text = args[0]
            elif len(args) >= 2:
                text = args[1]
            else:
                raise TypeError("Widgets.warning() missing required argument: 'text'")
        st.warning(_tr(str(text)))

    @staticmethod
    def error(*args, **kwargs) -> None:
        text = kwargs.pop("text", None)
        if kwargs:
            raise TypeError(f"Unexpected keyword arguments: {', '.join(kwargs.keys())}")
        if text is None:
            if len(args) == 1:
                text = args[0]
            elif len(args) >= 2:
                text = args[1]
            else:
                raise TypeError("Widgets.error() missing required argument: 'text'")
        st.error(_tr(str(text)))

    @staticmethod
    def success(*args, **kwargs) -> None:
        text = kwargs.pop("text", None)
        if kwargs:
            raise TypeError(f"Unexpected keyword arguments: {', '.join(kwargs.keys())}")
        if text is None:
            if len(args) == 1:
                text = args[0]
            elif len(args) >= 2:
                text = args[1]
            else:
                raise TypeError("Widgets.success() missing required argument: 'text'")
        st.success(_tr(str(text)))

    @staticmethod
    @contextmanager
    def spinner(*args, **kwargs):
        text = kwargs.pop("text", None)
        if kwargs:
            raise TypeError(f"Unexpected keyword arguments: {', '.join(kwargs.keys())}")
        if text is None:
            if len(args) == 1:
                text = args[0]
            elif len(args) >= 2:
                text = args[1]
            else:
                raise TypeError("Widgets.spinner() missing required argument: 'text'")
        with st.spinner(_tr(str(text))):
            yield

    # ---------- buttons ----------

    @classmethod
    def button(
        cls,
        panel,
        *,
        label: str,
        width: str | int | None = None,
        use_container_width: bool | None = None,
        widget_id: str | None = None,
        disabled: bool = False,
        help: str | None = None,
    ) -> bool:
        resolved_width: str | int = (
            width
            if width is not None
            else ("stretch" if bool(use_container_width) else "content")
        )

        wkey = cls._simple_key(
            panel,
            kind="btn",
            label=label,
            widget_id=widget_id,
        )

        cls._log_widget_call(
            kind="button",
            panel=panel,
            key=wkey,
            meta={
                "label": label,
                "widget_id": widget_id,
                "width": resolved_width,
                "use_container_width": use_container_width,
                "disabled": disabled,
                "help": help,
            },
        )

        return st.button(
            _tr(label),
            key=wkey,
            width=resolved_width,
            disabled=disabled,
            help=_tr(help) if help else None,
        )

    @classmethod
    def download_button(
        cls,
        panel,
        *,
        label: str,
        data: bytes,
        file_name: str,
        mime: str,
        use_container_width: bool = True,
        widget_id: str | None = None,
    ) -> None:
        wkey = cls._simple_key(
            panel,
            kind="dwn",
            label=label,
            widget_id=widget_id,
        )

        cls._log_widget_call(
            kind="download_button",
            panel=panel,
            key=wkey,
            meta={
                "label": label,
                "file_name": file_name,
                "mime": mime,
                "widget_id": widget_id,
                "use_container_width": use_container_width,
            },
        )

        st.download_button(
            _tr(label),
            data=data,
            file_name=file_name,
            mime=mime,
            use_container_width=use_container_width,
            key=wkey,
        )


    @classmethod
    def confirm_delete(
        cls,
        panel,
        *,
        title: str,
        message: str,
        state_key: str,
        widget_id: str | None = None,
    ) -> bool | None:
        target = st.session_state.get(state_key)
        if target is None:
            return None

        result_key = f"{state_key}.result"
        payload_key = f"{state_key}.payload"

        confirm_widget_id = f"{widget_id or state_key}.confirm"
        cancel_widget_id = f"{widget_id or state_key}.cancel"

        w_confirm = cls._simple_key(
            panel,
            kind="btn",
            label="Delete",
            widget_id=confirm_widget_id,
        )
        w_cancel = cls._simple_key(
            panel,
            kind="btn",
            label="Cancel",
            widget_id=cancel_widget_id,
        )

        cls._log_widget_call(
            kind="confirm_delete",
            panel=panel,
            key=f"{w_confirm}|{w_cancel}",
            meta={
                "title": title,
                "message": message,
                "state_key": state_key,
                "widget_id": widget_id,
            },
        )

        @st.dialog(_tr(title))
        def _dialog() -> None:
            st.warning(_tr(message))
            c1, c2 = st.columns(2)

            with c1:
                if st.button(_tr("Cancel"), key=w_cancel):
                    st.session_state[payload_key] = target
                    st.session_state[state_key] = None
                    st.session_state[result_key] = False
                    st.rerun()

            with c2:
                if st.button(_tr("Delete"), key=w_confirm, type="primary"):
                    st.session_state[payload_key] = target
                    st.session_state[state_key] = None
                    st.session_state[result_key] = True
                    st.rerun()

        _dialog()
        return st.session_state.pop(result_key, None)

    # ---------- session helpers ----------

    @staticmethod
    def session_get(key: str, default: Any = None) -> Any:
        return st.session_state.get(key, default)  # GET

    @staticmethod
    def session_set(key: str, value: Any) -> None:
        st.session_state[key] = value

    # ---------- password sugar ----------

    @classmethod
    def password(
        cls,
        panel,
        *,
        label: str,
        var: VarLike,
        default: str = "",
        name: Optional[str] = None,
        widget_id: Optional[str] = None,
        placeholder: Optional[str] = None,
        help: Optional[str] = None,
    ) -> WidgetHandle:
        """
        Sugar for password fields – uses text(..., password=True).
        """
        return cls.text(
            panel,
            label=label,
            var=var,
            default=default,
            name=name,
            widget_id=widget_id,
            placeholder=placeholder or "",
            help=help or "",
            password=True,
        )

    # ---------- tree (AntD) ----------

    @classmethod
    def tree(
        cls,
        panel,
        *,
        items,
        return_index: bool = True,
        checkbox: bool = False,
        show_line: bool = True,
        open_all: bool = True,
        widget_id: Optional[str] = None,
    ):
        """
        Thin wrapper over streamlit_antd_components.tree.
        """
        wkey = cls._simple_key(
            panel,
            kind="tree",
            label=None,
            widget_id=widget_id,
        )

        cls._log_widget_call(
            kind="tree",
            panel=panel,
            key=wkey,
            meta={
                "checkbox": checkbox,
                "return_index": return_index,
                "show_line": show_line,
                "open_all": open_all,
                "widget_id": widget_id,
                "items_count": len(items) if items is not None else None,
            },
        )

        return sac.tree(
            items=items,
            checkbox=checkbox,
            return_index=return_index,
            show_line=show_line,
            open_all=open_all,
            key=wkey,
        )

    # ---------- misc display helpers ----------

    @staticmethod
    def code(content: str, language: str | None = None) -> None:
        """
        Thin wrapper over st.code.
        """
        if isinstance(content, str):
            st.code(content, language=language)
        else:
            st.code(str(content), language=language)

    @staticmethod
    def json(obj: Any) -> None:
        """
        Thin wrapper over st.json.
        """
        st.json(obj)

    @staticmethod
    def exception(exc: Any) -> None:
        """
        Thin wrapper over st.exception – for debug panels.
        """
        st.exception(exc)


