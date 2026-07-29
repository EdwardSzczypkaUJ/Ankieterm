# logging_core/redaction.py
from __future__ import annotations
import inspect
from typing import Any, Iterable, Mapping
__all__ = ["DEFAULT_SENSITIVE_KEYS", "mask_value", "format_call_args"]


"""
Shim for redaction utilities.

- If core.safe_mask exists, we re-export its functions.
- Otherwise we provide safe fallbacks:
    * DEFAULT_SENSITIVE_KEYS
    * mask_value(obj, sensitive_keys, str_detect)
    * format_call_args(fn, args, kwargs, sensitive_keys, include_self)
"""


DEFAULT_SENSITIVE_KEYS = {
    "password", "passwd", "secret", "api_key", "apikey", "token",
    "authorization", "auth", "bearer", "private_key", "client_secret",
}

def _should_redact_key(k: str, sensitive_keys: Iterable[str]) -> bool:
    k = (k or "").lower()
    sens = {str(x).lower() for x in (sensitive_keys or [])}
    return k in sens

def _mask_primitive(x: Any) -> Any:
    # Keep types intact for non-strings; for strings replace with ***
    if isinstance(x, str):
        return "***"
    return "***"

def mask_value(
    obj: Any,
    *,
    sensitive_keys: Iterable[str] = DEFAULT_SENSITIVE_KEYS,
    str_detect: bool = False,
) -> Any:
    """
    Recursively mask values under sensitive keys; optionally mask strings if they *look* like secrets.
    """
    try:
        # dict-like
        if isinstance(obj, Mapping):
            out = {}
            for k, v in obj.items():
                if _should_redact_key(str(k), sensitive_keys):
                    out[k] = _mask_primitive(v)
                else:
                    out[k] = mask_value(v, sensitive_keys=sensitive_keys, str_detect=str_detect)
            return out

        # list/tuple/set
        if isinstance(obj, (list, tuple, set)):
            t = type(obj)
            return t(mask_value(v, sensitive_keys=sensitive_keys, str_detect=str_detect) for v in obj)

        # strings: heuristic masking when str_detect=True
        if isinstance(obj, str) and str_detect:
            s = obj.strip()
            # very simple heuristics (JWT, long hex/base64-like, etc.)
            looks_secret = (
                s.count(".") == 2 and all(len(p) > 5 for p in s.split("."))  # JWT-ish
            ) or (len(s) >= 24)  # longish token
            return "***" if looks_secret else obj

        # everything else: leave as-is
        return obj
    except Exception:
        # best effort — never break caller
        return "***"

def format_call_args(
    fn,
    args: tuple,
    kwargs: dict,
    *,
    sensitive_keys: Iterable[str] = DEFAULT_SENSITIVE_KEYS,
    include_self: bool = False,
) -> dict:
    """
    Bind call to function signature and return dict with positional names.
    Self (first arg) included only when include_self=True.
    Sensitive kwargs are masked.
    """
    out = {}
    try:
        sig = inspect.signature(fn)
        try:
            bound = sig.bind_partial(*args, **kwargs)
        except TypeError:
            # fallback to naive mapping
            bound = None

        # Build named mapping
        if bound is not None:
            bound.apply_defaults()
            for name, val in bound.arguments.items():
                if name == "self" and not include_self:
                    continue
                if _should_redact_key(name, sensitive_keys):
                    out[name] = _mask_primitive(val)
                else:
                    out[name] = mask_value(val, sensitive_keys=sensitive_keys, str_detect=True)
        else:
            # No binding possible — expose raw, masked
            if include_self and args:
                out["self"] = args[0]
            out["args"] = mask_value(args, sensitive_keys=sensitive_keys, str_detect=True)
            out["kwargs"] = mask_value(kwargs, sensitive_keys=sensitive_keys, str_detect=True)

        # Always keep raw args/kwargs (masked) for decorators that expect them
        out.setdefault("args", mask_value(args, sensitive_keys=sensitive_keys, str_detect=True))
        out.setdefault("kwargs", mask_value(kwargs, sensitive_keys=sensitive_keys, str_detect=True))
        return out
    except Exception:
        # Non-fatal; return minimal info
        return {
            "args": mask_value(args, sensitive_keys=sensitive_keys, str_detect=True),
            "kwargs": mask_value(kwargs, sensitive_keys=sensitive_keys, str_detect=True),
        }
