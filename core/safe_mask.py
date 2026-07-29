from __future__ import annotations

import dataclasses
import inspect
import re
from typing import Any, Dict, Iterable, Mapping, Set

__all__ = ["mask_value", "mask_mapping", "format_call_args", "DEFAULT_SENSITIVE_KEYS"]

DEFAULT_SENSITIVE_KEYS: Set[str] = {
    "password",
    "passwd",
    "secret",
    "api_key",
    "apikey",
    "token",
    "access_token",
    "secret_key",
    "client_secret",
    "private_key",
    "bearer",
    "auth",
    "authorization",
}

_RE_TOKEN_WORD = re.compile(r"\b[A-Za-z0-9_-]{16,}\b")
_RE_TOKEN_STRONG = re.compile(r"^(?=.*[A-Za-z])(?=.*\d)[A-Za-z0-9_-]{16,}$")
_RE_HEXISH = re.compile(r"^[0-9a-f]{24,}$", re.I)
_RE_JWT = re.compile(r"^[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+$")


def _looks_sensitive_str(value: str) -> bool:
    candidate = value.strip()
    if len(candidate) < 12:
        return False
    if _RE_HEXISH.fullmatch(candidate) or _RE_JWT.fullmatch(candidate):
        return True
    return any(_RE_TOKEN_STRONG.fullmatch(chunk) for chunk in _RE_TOKEN_WORD.findall(candidate))


def _mask_str(value: str, keep: int = 3) -> str:
    if len(value) <= keep * 2:
        return "•" * len(value)
    return value[:keep] + "…" + value[-keep:]


def mask_value(
    value: Any,
    *,
    sensitive_keys: Iterable[str] = DEFAULT_SENSITIVE_KEYS,
    max_list: int = 50,
    str_detect: bool = True,
) -> Any:
    """Return a JSON-friendly representation with credentials redacted."""

    if dataclasses.is_dataclass(value):
        value = dataclasses.asdict(value)
    if isinstance(value, Mapping):
        return mask_mapping(value, sensitive_keys=sensitive_keys, max_list=max_list, str_detect=str_detect)
    if isinstance(value, (list, tuple, set)):
        sequence = list(value)
        masked = [
            mask_value(item, sensitive_keys=sensitive_keys, max_list=max_list, str_detect=str_detect)
            for item in sequence[:max_list]
        ]
        if len(sequence) > max_list:
            masked.append("…")
        return masked
    if isinstance(value, str) and str_detect and _looks_sensitive_str(value):
        return _mask_str(value)
    return value


def mask_mapping(
    mapping: Mapping[str, Any],
    *,
    sensitive_keys: Iterable[str] = DEFAULT_SENSITIVE_KEYS,
    max_list: int = 50,
    str_detect: bool = True,
) -> Dict[str, Any]:
    protected = {str(item).casefold() for item in sensitive_keys or []}
    result: Dict[str, Any] = {}
    for key, value in mapping.items():
        normalized = str(key).casefold()
        result[key] = (
            "•••"
            if normalized in protected
            else mask_value(value, sensitive_keys=protected, max_list=max_list, str_detect=str_detect)
        )
    return result


def format_call_args(
    func: Any,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    *,
    sensitive_keys: Iterable[str] = DEFAULT_SENSITIVE_KEYS,
    include_self: bool = False,
) -> Dict[str, Any]:
    try:
        signature = getattr(func, "__signature__", None) or inspect.signature(func)
        bound = signature.bind_partial(*args, **kwargs)
        bound.apply_defaults()
        params = {
            name: value
            for name, value in bound.arguments.items()
            if include_self or name != "self"
        }
    except Exception:
        params = {"args": list(args), **kwargs}
    return mask_mapping(params, sensitive_keys=sensitive_keys)
