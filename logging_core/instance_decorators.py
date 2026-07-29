from __future__ import annotations
import time
from functools import wraps
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Tuple, Union

# Use your masking utils
from core.safe_mask import DEFAULT_SENSITIVE_KEYS, format_call_args, mask_value
from core import event_bus as E
from core import status as S
from core import debug as D  # ← use your rich debug (dbg, warn, dbg_kv, etc.)

LevelPolicyRet = Union[Tuple[str, Optional[str]], Dict[str, Any], None]

def _build_message(template: Optional[str], ctx: Dict[str, Any]) -> Optional[str]:
    if not template:
        return None
    try:
        return str(template.format(**ctx))
    except Exception:
        D.warn("InstanceEvent: message_template format failed: %r", template)
        return f"[fmt-error] {template}"

def _coerce_policy_result(x: LevelPolicyRet) -> Tuple[str, Optional[str], Optional[Iterable[str]]]:
    if x is None:
        return ("INFO", None, None)
    if isinstance(x, tuple) and len(x) >= 1:
        lvl = str(x[0]).upper()
        msg = str(x[1]) if len(x) >= 2 and x[1] is not None else None
        return (lvl, msg, None)
    if isinstance(x, Mapping):
        lvl = str(x.get("level", "INFO")).upper()  # GET 210
        msg = x.get("message")  # GET 211
        tags = x.get("levels") or x.get("tags") or None  # GET 212
        if msg is not None:
            msg = str(msg)
        return (lvl, msg, tags)
    return ("INFO", None, None)

def _masked_payload_from_ctx(ctx: Dict[str, Any], include_ret: bool, sensitive_keys=DEFAULT_SENSITIVE_KEYS) -> Dict[str, Any]:
    payload: Dict[str, Any] = {}
    if "args" in ctx:
        payload["args"] = mask_value(ctx["args"], sensitive_keys=sensitive_keys)
    if "kwargs" in ctx:
        payload["kwargs"] = mask_value(ctx["kwargs"], sensitive_keys=sensitive_keys)
    if include_ret and "ret" in ctx:
        payload["ret"] = mask_value(ctx["ret"], sensitive_keys=sensitive_keys)
    return payload

def _safe_object_id(self_obj: Any) -> Tuple[str, str]:
    if self_obj is None:
        return "", ""
    ot = getattr(self_obj, "object_type", None) or self_obj.__class__.__name__
    oid = getattr(self_obj, "object_id", None) or getattr(self_obj, "name", None) or "-"
    return str(ot), str(oid)

class InstanceEvent:
    """
    Decorator publishing an EventBus record for instance methods.

    Params (subset):
      - message_template: str format with ctx keys (args, kwargs, ret, duration_ms, self, …)
      - level: default level (overridden by level_policy if provided)
      - level_policy(ret, exc, ctx, duration_ms) -> tuple|dict|None
      - topics: override topic(s); default "{Cls}.{method}" (+ .done/.fail/.call by `on`)
      - include_return_in_payload: include masked `ret` in payload
      - extra_payload(args, kwargs, ret, exc, ctx) -> dict (masked & merged)
      - mask_keys: keys to redact in args/kwargs/ret
      - on: "return" | "always" | "exception" | "call"
      - attach_object_ids: include object_type/object_id from self
      - source: event source
      - tag: put in payload["tag"] (for EventsPanel filtering)
    """
    def __init__(
        self,
        *,
        message_template: Optional[str] = None,
        level: str = "INFO",
        level_policy: Optional[Callable[[Any, Optional[BaseException], Dict[str, Any], float], LevelPolicyRet]] = None,
        topics: Union[str, Iterable[str], None] = None,
        include_return_in_payload: bool = False,
        extra_payload: Optional[Callable[[tuple, dict, Any, Optional[BaseException], Dict[str, Any]], Dict[str, Any]]] = None,
        mask_keys: Iterable[str] = DEFAULT_SENSITIVE_KEYS,
        on: str = "return",
        attach_object_ids: bool = True,
        source: str = "decorator",
        tag: Optional[str] = None,
    ):
        self.message_template = message_template
        self.level = (level or "INFO").upper()
        self.level_policy = level_policy
        self.topics = topics
        self.include_return = bool(include_return_in_payload)
        self.extra_payload = extra_payload
        self.mask_keys = set(mask_keys)
        self.on = (on or "return").lower()
        self.attach_oid = bool(attach_object_ids)
        self.source = source
        self.tag = tag

    def _resolve_topics(self, cls_name: str, method: str, outcome: Optional[str] = None) -> Iterable[str]:
        if self.topics is None:
            base = f"{cls_name}.{method}"
            if outcome == "fail":  return (f"{base}.fail", base)
            if outcome == "done":  return (f"{base}.done", base)
            if outcome == "call":  return (f"{base}.call", base)
            return (base,)
        if isinstance(self.topics, str):
            return (self.topics,)
        return tuple(self.topics)

    def __call__(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(fn)
        def wrapper(*args, **kwargs):
            t0 = time.time()
            self_obj = args[0] if args else kwargs.get("self")  # GET 213
            cls_name = self_obj.__class__.__name__ if self_obj is not None else fn.__qualname__.split(".")[0]
            method = fn.__name__

            bound = format_call_args(fn, args, kwargs, sensitive_keys=self.mask_keys, include_self=True)
            ctx: Dict[str, Any] = {**bound, "args": args, "kwargs": kwargs, "self": self_obj, "ret": None, "duration_ms": 0.0, "ctx": {}}

            if self.on in ("call", "always"):
                topics = self._resolve_topics(cls_name, method, "call")
                self._emit(topics, self.level, None, None, ctx, attach=self.attach_oid)

            try:
                ret = fn(*args, **kwargs)
                ctx["ret"] = ret
                ctx["duration_ms"] = (time.time() - t0) * 1000.0

                lvl = self.level
                msg_tpl = _build_message(self.message_template, ctx)
                msg_pol: Optional[str] = None
                if self.level_policy:
                    L, M, _ = _coerce_policy_result(self.level_policy(ret, None, ctx, ctx["duration_ms"]))
                    lvl = L or lvl
                    msg_pol = M
                msg = msg_pol or msg_tpl

                topics = self._resolve_topics(cls_name, method, "done" if self.on in ("return", "always") else None)
                if self.on in ("return", "always"):
                    self._emit(topics, lvl, msg, ret if self.include_return else None, ctx, attach=self.attach_oid)
                return ret

            except Exception as e:
                ctx["duration_ms"] = (time.time() - t0) * 1000.0
                topics = self._resolve_topics(cls_name, method, "fail" if self.on in ("exception", "always", "return") else None)
                if self.on in ("exception", "always", "return"):
                    lvl = "ERROR"
                    msg = _build_message(self.message_template, ctx)
                    if self.level_policy:
                        L, M, _ = _coerce_policy_result(self.level_policy(None, e, ctx, ctx["duration_ms"]))
                        lvl = L or "ERROR"
                        msg = M or msg
                    self._emit(topics, lvl, msg, None, ctx, attach=self.attach_oid, exc=e)
                raise
        return wrapper

    def _emit(
        self,
        topics: Iterable[str],
        level: str,
        message: Optional[str],
        ret: Any,
        ctx: Dict[str, Any],
        *,
        attach: bool,
        exc: Optional[BaseException] = None
    ) -> None:
        self_obj = ctx.get("self")  # GET 214
        ot, oid = _safe_object_id(self_obj) if attach else ("", "")

        payload = {"message": message, "duration_ms": ctx.get("duration_ms")}  # GET 215
        payload.update(_masked_payload_from_ctx(ctx, include_ret=self.include_return, sensitive_keys=self.mask_keys))
        if self.tag:
            payload["tag"] = self.tag

        if callable(self.extra_payload):
            try:
                extra = self.extra_payload(ctx.get("args", ()), ctx.get("kwargs", {}), ctx.get("ret"), exc, ctx)  # GET 216
                if extra:
                    payload.update(mask_value(extra, sensitive_keys=self.mask_keys))
            except Exception as ex:
                D.warn("InstanceEvent.extra_payload failed: %s", ex)

        for topic in topics:
            E.publish(
                topic=topic,
                payload=payload,
                level=level or "INFO",
                source=self.source,
                object_type=ot,
                object_id=oid,
            )

class InstanceStatus:
    """
    Map a method's return value to a STATUS upsert.
      - tuple: (level, message[, comment])
      - dict:  {"level":..,"message":..,"comment":..}
    """
    def __init__(
        self,
        *,
        tag: str = "",
        source: str = "decorator",
        self_attr: Optional[str] = None,
        mask_keys: Iterable[str] = DEFAULT_SENSITIVE_KEYS,
    ):
        self.tag = tag
        self.source = source
        self.self_attr = self_attr
        self.mask_keys = set(mask_keys)

    def __call__(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(fn)
        def wrapper(*args, **kwargs):
            res = fn(*args, **kwargs)

            target = args[0] if args else kwargs.get("self")  # GET 217
            if self.self_attr and target is not None:
                try:
                    target = getattr(target, self.self_attr)
                except Exception:
                    print("err 091")
                    pass
            if target is None:
                return res

            level = message = comment = None
            if isinstance(res, tuple) and len(res) >= 2:
                level = str(res[0]).upper()
                message = "" if res[1] is None else str(res[1])
                if len(res) >= 3 and res[2] is not None:
                    comment = str(res[2])
            elif isinstance(res, Mapping):
                level = str(res.get("level", "INFO")).upper()  # GET 218
                message = str(res.get("message", "") or "")  # GET 219
                if "comment" in res and res["comment"] is not None:
                    comment = str(res["comment"])
            else:
                return res

            safe_msg = mask_value(message, sensitive_keys=self.mask_keys, str_detect=True) if message is not None else ""
            safe_cmt = mask_value(comment,  sensitive_keys=self.mask_keys, str_detect=True) if comment is not None else ""

            ot, oid = _safe_object_id(target)
            S.upsert(ot, oid, level or "INFO", safe_msg, comment=safe_cmt, tag=self.tag, source=self.source)
            return res
        return wrapper
