"""Unified helpers for the project's existing EventBus and Status subsystems.

This module does not replace :mod:`core.event_bus` or :mod:`core.status`.
It provides one small, failure-safe façade so feature code can consistently:

* publish immutable operation events to the EventBus;
* maintain the latest state of an object in Status;
* avoid leaking raw survey answers, prompts, credentials or large data payloads;
* report start/success/failure transitions for longer operations.

Telemetry is deliberately best-effort. A logging failure must never break a user
operation.
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core import event_bus as E
from core import status as S
from core.safe_mask import DEFAULT_SENSITIVE_KEYS, mask_value

__all__ = [
    "OperationSpan",
    "emit",
    "emit_domain_event",
    "operation",
    "set_object_status",
]

_TOPIC_TOKEN_RE = re.compile(r"[^a-zA-Z0-9_.-]+")
_MAX_TEXT = 600
_MAX_ITEMS = 40


def _topic_token(value: Any, fallback: str = "object") -> str:
    token = _TOPIC_TOKEN_RE.sub("_", str(value or "").strip()).strip("._-")
    return token.casefold() or fallback


def _short_text(value: Any, *, limit: int = _MAX_TEXT) -> str:
    text = str(value or "")
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def _compact(value: Any, *, depth: int = 0) -> Any:
    """Return bounded, JSON-friendly metadata after credential masking."""

    if depth > 5:
        return "…"
    masked = mask_value(value, sensitive_keys=DEFAULT_SENSITIVE_KEYS, max_list=_MAX_ITEMS, str_detect=True)
    if isinstance(masked, Mapping):
        output: dict[str, Any] = {}
        for index, (key, item) in enumerate(masked.items()):
            if index >= _MAX_ITEMS:
                output["…"] = "truncated"
                break
            # Raw answers and full prompts are never telemetry fields. Callers
            # should pass counts/lengths instead, but keep a final guard here.
            normalized = str(key).casefold()
            if normalized in {
                "answers",
                "raw_answers",
                "response_body",
                "prompt",
                "request",
                "full_text",
                "dataset",
                "dataframe",
                "frame",
            }:
                if isinstance(item, str):
                    output[str(key)] = {"omitted": True, "length": len(item)}
                elif isinstance(item, Mapping):
                    output[str(key)] = {"omitted": True, "fields": len(item)}
                elif isinstance(item, (list, tuple, set)):
                    output[str(key)] = {"omitted": True, "items": len(item)}
                else:
                    output[str(key)] = "<omitted>"
                continue
            output[str(key)] = _compact(item, depth=depth + 1)
        return output
    if isinstance(masked, (list, tuple, set)):
        sequence = list(masked)
        return [_compact(item, depth=depth + 1) for item in sequence[:_MAX_ITEMS]]
    if isinstance(masked, Path):
        return str(masked)
    if isinstance(masked, str):
        return _short_text(masked)
    if isinstance(masked, (int, float, bool)) or masked is None:
        return masked
    return _short_text(masked)


def _safe_error(exc: BaseException) -> dict[str, str]:
    return {
        "error_type": exc.__class__.__name__,
        "error": _short_text(mask_value(str(exc), sensitive_keys=DEFAULT_SENSITIVE_KEYS, str_detect=True)),
    }


def set_object_status(
    *,
    object_type: str,
    object_id: str,
    level: str,
    message: str,
    source: str,
    tag: str = "",
    comment: str = "",
    extra: Mapping[str, Any] | None = None,
) -> None:
    """Upsert a latest-state record without allowing telemetry to break work."""

    try:
        S.upsert(
            str(object_type or "object"),
            str(object_id or "-"),
            str(level or "INFO").upper(),
            _short_text(message),
            source=str(source or "telemetry"),
            tag=str(tag or ""),
            comment=_short_text(comment),
            extra=_compact(dict(extra or {})),
        )
    except Exception:
        # Status is diagnostic infrastructure; it must stay non-fatal.
        return


def emit(
    topic: str,
    *,
    message: str,
    level: str = "INFO",
    source: str = "telemetry",
    object_type: str = "",
    object_id: str = "",
    tag: str = "",
    payload: Mapping[str, Any] | None = None,
    update_status: bool = True,
) -> None:
    """Publish one EventBus event and optionally update the object's Status."""

    safe_payload = dict(_compact(dict(payload or {})))
    safe_payload["message"] = _short_text(message)
    if tag:
        safe_payload["tag"] = str(tag)
    try:
        E.publish(
            topic=_topic_token(topic, "application.event"),
            payload=safe_payload,
            level=str(level or "INFO").upper(),
            source=str(source or "telemetry"),
            object_type=str(object_type or ""),
            object_id=str(object_id or ""),
        )
    except Exception:
        pass
    if update_status and object_type:
        set_object_status(
            object_type=object_type,
            object_id=object_id or "-",
            level=level,
            message=message,
            source=source,
            tag=tag,
            extra=payload,
        )


@dataclass(slots=True)
class OperationSpan:
    """Mutable metadata returned by :func:`operation` to its caller."""

    metadata: dict[str, Any] = field(default_factory=dict)
    success_message: str = "Operation completed."
    success_level: str = "SUCCESS"

    def add(self, **metadata: Any) -> None:
        self.metadata.update(metadata)

    def complete(self, message: str | None = None, *, level: str | None = None, **metadata: Any) -> None:
        if message:
            self.success_message = str(message)
        if level:
            self.success_level = str(level).upper()
        self.metadata.update(metadata)


@contextmanager
def operation(
    topic: str,
    *,
    object_type: str,
    object_id: str,
    source: str,
    started_message: str,
    success_message: str,
    failure_message: str,
    tag: str = "operation",
    metadata: Mapping[str, Any] | None = None,
) -> Iterator[OperationSpan]:
    """Track a start/success/failure lifecycle in Events and Status."""

    base_topic = _topic_token(topic, "application.operation")
    started = time.perf_counter()
    span = OperationSpan(metadata=dict(metadata or {}), success_message=success_message)
    emit(
        f"{base_topic}.started",
        message=started_message,
        level="INFO",
        source=source,
        object_type=object_type,
        object_id=object_id,
        tag=tag,
        payload=span.metadata,
    )
    try:
        yield span
    except Exception as exc:
        duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
        error = _safe_error(exc)
        payload = dict(span.metadata)
        payload.update(error)
        payload["duration_ms"] = duration_ms
        emit(
            f"{base_topic}.failed",
            message=f"{failure_message}: {error['error']}",
            level="ERROR",
            source=source,
            object_type=object_type,
            object_id=object_id,
            tag=tag,
            payload=payload,
        )
        raise
    else:
        payload = dict(span.metadata)
        payload["duration_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
        emit(
            f"{base_topic}.completed",
            message=span.success_message,
            level=span.success_level,
            source=source,
            object_type=object_type,
            object_id=object_id,
            tag=tag,
            payload=payload,
        )


def emit_domain_event(
    *,
    action: str,
    entity_type: str,
    entity_id: str | None,
    actor_id: str | None = None,
    payload: Mapping[str, Any] | None = None,
    source: str = "studio.repository",
) -> None:
    """Bridge a persisted audit action into the existing Events/Status UI."""

    action_token = _topic_token(action, "change")
    entity_token = _topic_token(entity_type, "entity")
    entity_id = str(entity_id or "-")
    level = "WARNING" if action_token in {"delete", "archive"} else "SUCCESS"
    verbs = {
        "save": "saved",
        "create": "created",
        "update": "updated",
        "submit": "submitted",
        "delete": "deleted",
        "archive": "archived",
        "publish": "published",
        "generate": "generated",
        "materialize": "materialized",
        "import": "imported",
        "export": "exported",
    }
    verb = verbs.get(action_token, action_token.replace("_", " "))
    message = f"{entity_type.replace('_', ' ').title()} {verb}."
    safe_payload = dict(payload or {})
    if actor_id:
        safe_payload["actor_id"] = actor_id
    emit(
        f"studio.{entity_token}.{action_token}",
        message=message,
        level=level,
        source=source,
        object_type=entity_type,
        object_id=entity_id,
        tag=action_token,
        payload=safe_payload,
    )
