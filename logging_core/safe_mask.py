# core/safe_mask.py
from __future__ import annotations
from typing import Any, Mapping, Iterable, Dict, List, Set
import re
import dataclasses

__all__ = ["mask_value", "mask_mapping", "format_call_args", "DEFAULT_SENSITIVE_KEYS"]

DEFAULT_SENSITIVE_KEYS: Set[str] = {
    "password", "passwd", "secret", "api_key", "apikey", "token", "access_token",
    "secret_key", "client_secret", "private_key", "bearer", "auth", "authorization"
}

_RE_TOKENISH = re.compile(r"[A-Za-z0-9_\-]{16,}")
_RE_HEXISH   = re.compile(r"^[0-9a-f]{24,}$", re.I)
_RE_JWT      = re.compile(r"^[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+$")

def _looks_sensitive_str(s: str) -> bool:
    s = s.strip()
    if len(s) >= 12 and (_RE_TOKENISH.search(s) or _RE_HEXISH.match(s) or _RE_JWT.match(s)):
        return True
    return False

def _mask_str(s: str, keep: int = 3) -> str:
    if len(s) <= keep * 2:
        return "•" * len(s)
    return s[:keep] + "…" + s[-keep:]

def mask_value(
    v: Any,
    *,
    sensitive_keys: Iterable[str] = DEFAULT_SENSITIVE_KEYS,
    max_list: int = 50,
    str_detect: bool = True,
) -> Any:
    """
    Bezpieczne maskowanie wartości:
    - dict / mapping → maskowanie po kluczach + rekurencja
    - list/tuple/set → przycięcie do max_list + rekurencja
    - dataclass → na dict i dalej
    - string → heurystyka (tokeny), ale tylko gdy str_detect=True
    """
    if dataclasses.is_dataclass(v):
        v = dataclasses.asdict(v)

    if isinstance(v, Mapping):
        return mask_mapping(v, sensitive_keys=sensitive_keys, max_list=max_list, str_detect=str_detect)

    if isinstance(v, (list, tuple, set)):
        seq = list(v)[:max_list]
        return [mask_value(x, sensitive_keys=sensitive_keys, max_list=max_list, str_detect=str_detect) for x in seq] + (["…"] if len(v) > max_list else [])

    if isinstance(v, str):
        return _mask_str(v) if (str_detect and _looks_sensitive_str(v)) else v

    return v

def mask_mapping(
    m: Mapping[str, Any],
    *,
    sensitive_keys: Iterable[str] = DEFAULT_SENSITIVE_KEYS,
    max_list: int = 50,
    str_detect: bool = True,
) -> Dict[str, Any]:
    sk = {str(x).lower() for x in sensitive_keys or []}
    out: Dict[str, Any] = {}
    for k, val in m.items():
        lk = str(k).lower()
        if lk in sk:
            out[k] = "•••"
        else:
            out[k] = mask_value(val, sensitive_keys=sk, max_list=max_list, str_detect=str_detect)
    return out

def format_call_args(
    func, args: tuple, kwargs: dict,
    *,
    sensitive_keys: Iterable[str] = DEFAULT_SENSITIVE_KEYS,
    include_self: bool = False,
) -> Dict[str, Any]:
    """
    Zamienia args/kwargs na mapę {param: masked_value}, respektując nazwane parametry funkcji.
    """
    try:
        sig = getattr(func, "__signature__", None) or __import__("inspect").signature(func)
        bound = sig.bind_partial(*args, **kwargs)
        bound.apply_defaults()
        params = {}
        for name, val in bound.arguments.items():
            if name == "self" and not include_self:
                continue
            params[name] = val
    except Exception:
        # fallback: zgadnij
        params = {"args": list(args), **kwargs}

    return mask_mapping(params, sensitive_keys=sensitive_keys)
