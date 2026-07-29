from __future__ import annotations
import time
from functools import wraps
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Tuple, Union

from core import event_bus as E
from core import status as S
from core.safe_mask import (
    DEFAULT_SENSITIVE_KEYS,
    format_call_args,
    mask_value,
)

LevelPolicyRet = Union[
    Tuple[str, Optional[str]],             # ("WARNING", "msg")
    Dict[str, Any],                        # {"level": "ERROR", "message": "...", "levels": [...]}
    None
]

def _coerce_policy(x: LevelPolicyRet) -> Tuple[str, Optional[str]]:
    if x is None:
        return ("INFO", None)
    if isinstance(x, tuple) and len(x) >= 1:
        lvl = str(x[0]).upper()
        msg = str(x[1]) if len(x) >= 2 and x[1] is not None else None
        return (lvl, msg)
    if isinstance(x, Mapping):
        lvl = str(x.get("level", "INFO")).upper()  # GET 132
        msg = x.get("message")  # GET 133
        return (lvl, (None if msg is None else str(msg)))
    return ("INFO", None)

def _build_message(template: Optional[str], ctx: Dict[str, Any]) -> Optional[str]:
    if not template:
        return None
    try:
        txt = str(template.format(**ctx))
        return txt
    except Exception:
        # Don’t break logging if the template fails
        return f"[fmt-error] {template}"

def _masked_payload(ctx: Dict[str, Any], include_return: bool, sensitive: Iterable[str]) -> Dict[str, Any]:
    p = {
        "args": ctx.get("args"),  # GET 134
        "kwargs": ctx.get("kwargs"),  # GET 135
    }
    if include_return:
        p["ret"] = ctx.get("ret")  # GET 136
    return mask_value(p, sensitive_keys=set(sensitive))

def event_log(
    *,
    level: str = "INFO",
    topic: Optional[str] = None,
    source: str = "decorator",
    tag: Optional[str] = None,
    log_args: bool = True,
    log_return: bool = False,
    mask_keys: Iterable[str] = DEFAULT_SENSITIVE_KEYS,
    message_template: Optional[str] = None,
    level_policy: Optional[Callable[[Any, Optional[BaseException], Dict[str, Any], float], LevelPolicyRet]] = None,
    on: str = "return",             # "return" | "exception" | "always" | "call"
    attach_object_ids: bool = True, # derive (object_type, object_id) from self if possible
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """
    Simple event logger decorator that publishes to EventBus.
    - Masks sensitive args/kwargs/ret.
    - Allows per-call level policy and message templating.
    - Plays nice with EventsPanel (topic/source/tag/object ids).
    """
    on = (on or "return").lower()
    base_level = (level or "INFO").upper()
    sensitive = set(mask_keys)

    def _default_topic(cls_name: str, method: str) -> str:
        return f"{cls_name}.{method}"

    def _object_ids(self_obj: Any) -> Tuple[str, str]:
        # Same heuristic as elsewhere: use class name / name|object_id attribute if present.
        if self_obj is None:
            return "", ""
        ot = getattr(self_obj, "object_type", None) or self_obj.__class__.__name__
        oid = (
            getattr(self_obj, "object_id", None)
            or getattr(self_obj, "name", None)
            or "-"
        )
        return str(ot), str(oid)

    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(fn)
        def wrapper(*args, **kwargs):
            t0 = time.time()

            # Prepare context
            bound = format_call_args(fn, args, kwargs, sensitive_keys=sensitive, include_self=True)
            cls_name = bound.get("cls_name") or (args[0].__class__.__name__ if args else fn.__qualname__.split(".")[0])  # GET 137
            method = fn.__name__
            self_obj = args[0] if args else kwargs.get("self")  # GET 138
            ctx: Dict[str, Any] = {
                **bound,
                "args": args,
                "kwargs": kwargs,
                "self": self_obj,
                "ret": None,
                "duration_ms": 0.0,
            }

            # Emit on call (optional)
            if on in ("call", "always"):
                _topic = topic or _default_topic(cls_name, method)
                ot, oid = _object_ids(self_obj) if attach_object_ids else ("", "")
                E.publish(
                    topic=f"{_topic}.call",
                    payload={"message": _build_message(message_template, ctx), "duration_ms": 0},
                    level=base_level,
                    source=source,
                    object_type=ot,
                    object_id=oid,
                )

            try:
                ret = fn(*args, **kwargs)
                ctx["ret"] = ret
                ctx["duration_ms"] = (time.time() - t0) * 1000.0

                eff_level = base_level
                msg = _build_message(message_template, ctx)

                if level_policy:
                    L, M = _coerce_policy(level_policy(ret, None, ctx, ctx["duration_ms"]))
                    if L: eff_level = L
                    if M is not None: msg = M

                if on in ("return", "always"):
                    _topic = topic or _default_topic(cls_name, method)
                    ot, oid = _object_ids(self_obj) if attach_object_ids else ("", "")
                    payload = {}
                    if log_args or log_return:
                        payload.update(_masked_payload(ctx, include_return=log_return, sensitive=sensitive))
                    if msg is not None:
                        payload["message"] = msg
                    if tag:
                        payload["tag"] = tag

                    E.publish(
                        topic=f"{_topic}.done",
                        payload=payload,
                        level=eff_level,
                        source=source,
                        object_type=ot,
                        object_id=oid,
                    )
                return ret

            except Exception as e:
                ctx["duration_ms"] = (time.time() - t0) * 1000.0
                eff_level = "ERROR"
                msg = _build_message(message_template, ctx)
                if level_policy:
                    L, M = _coerce_policy(level_policy(None, e, ctx, ctx["duration_ms"]))
                    eff_level = L or "ERROR"
                    if M is not None:
                        msg = M

                if on in ("exception", "always", "return"):
                    _topic = topic or _default_topic(cls_name, method)
                    ot, oid = _object_ids(self_obj) if attach_object_ids else ("", "")
                    payload = {}
                    if log_args:
                        payload.update(_masked_payload(ctx, include_return=False, sensitive=sensitive))
                    if msg is not None:
                        payload["message"] = msg
                    if tag:
                        payload["tag"] = tag

                    E.publish(
                        topic=f"{_topic}.fail",
                        payload=payload,
                        level=eff_level,
                        source=source,
                        object_type=ot,
                        object_id=oid,
                    )
                raise
        return wrapper
    return deco


def status_from_return(
    *,
    expect: str = "tuple",         # "tuple" => (level, msg, comment), "dict" => {"level", "message", "comment"}
    tag: str = "",
    source: str = "decorator",
    self_attr: Optional[str] = None,
    mask_keys: Iterable[str] = DEFAULT_SENSITIVE_KEYS,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """
    Turns a function return into S.upsert.
    - For tuple returns: (level, message[, comment])
    - For dict returns:  {"level":.., "message":.., "comment":..}
    - Masks message/comment text heuristically.
    """
    sensitive = set(mask_keys)
    exp = (expect or "tuple").lower()

    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(fn)
        def wrapper(*args, **kwargs):
            res = fn(*args, **kwargs)

            target = args[0] if args else kwargs.get("self")  # GET 139
            if self_attr and target is not None:
                try:
                    target = getattr(target, self_attr)
                except Exception:
                    pass
            if target is None:
                return res

            level = message = comment = None

            if exp == "tuple" and isinstance(res, tuple) and len(res) >= 2:
                level = str(res[0]).upper()
                message = "" if res[1] is None else str(res[1])
                if len(res) >= 3 and res[2] is not None:
                    comment = str(res[2])

            elif exp == "dict" and isinstance(res, Mapping):
                level = str(res.get("level", "INFO")).upper()  # GET 140
                message = str(res.get("message", "") or "")  # GET 141
                if "comment" in res and res["comment"] is not None:
                    comment = str(res["comment"])

            else:
                return res

            safe_msg = mask_value(message, sensitive_keys=sensitive, str_detect=True) if message is not None else ""
            safe_cmt = mask_value(comment,  sensitive_keys=sensitive, str_detect=True) if comment is not None else ""

            # object ids
            ot = getattr(target, "object_type", None) or target.__class__.__name__
            oid = getattr(target, "object_id", None) or getattr(target, "name", None) or "-"

            S.upsert(ot, oid, level or "INFO", safe_msg, comment=safe_cmt, tag=tag, source=source)
            return res
        return wrapper
    return deco
