"""Durable, secret-free history for AI/local assistance attempts.

The existing EventBus remains the live event channel.  This module adds a
small JSONL audit trail for a block definition or project instance so failures
are still visible after a Streamlit rerun, even when no proposal was applied or
saved.  It never stores prompts, API keys, raw datasets or full configurations.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from core.telemetry import emit as emit_telemetry


def make_assistance_attempt(
    *,
    implementation: str,
    phase: str,
    source: str,
    requested_ai: bool,
    provider: str = "",
    model: str = "",
    outcome: str = "",
    error: str = "",
    summary: str = "",
    repairs: Iterable[str] | None = None,
    attempt_id: str = "",
    project_id: str = "",
    instance_id: str = "",
    definition_id: str = "",
) -> dict[str, Any]:
    return {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "attempt_id": attempt_id or uuid4().hex,
        "phase": str(phase or "assistance"),
        "implementation": str(implementation or "passthrough"),
        "requested_ai": bool(requested_ai),
        "source": str(source or "none"),
        "outcome": str(outcome or ("failed" if error else "completed")),
        "provider": str(provider or ""),
        "model": str(model or ""),
        "summary": " ".join(str(summary or "").split())[:500],
        "error": " ".join(str(error or "").split())[:1000],
        "repairs": [str(item)[:500] for item in list(repairs or [])[:40]],
        "project_id": str(project_id or ""),
        "instance_id": str(instance_id or ""),
        "definition_id": str(definition_id or ""),
    }


def append_assistance_attempt(path: str | Path, record: Mapping[str, Any]) -> bool:
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(dict(record), ensure_ascii=False, default=str) + "\n")
        return True
    except OSError:
        return False


def read_assistance_attempts(path: str | Path, *, limit: int = 100) -> list[dict[str, Any]]:
    target = Path(path)
    try:
        lines = target.read_text(encoding="utf-8").splitlines()[-max(1, int(limit)) :]
    except OSError:
        return []
    records: list[dict[str, Any]] = []
    for line in lines:
        try:
            raw = json.loads(line)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(raw, Mapping):
            records.append(dict(raw))
    return records


def publish_assistance_attempt(
    record: Mapping[str, Any],
    *,
    object_type: str,
    object_id: str,
) -> None:
    item = dict(record)
    emit_telemetry(
        f"ai.assistance.{item.get('outcome') or 'completed'}",
        message=(
            str(item.get("error") or "")
            or str(item.get("summary") or "")
            or f"AI assistance {item.get('phase') or 'operation'}"
        )[:600],
        level="ERROR" if item.get("error") else "INFO",
        source="ankieterm_blocks.ai_history",
        object_type=str(object_type or "block_editor"),
        object_id=str(object_id or "-"),
        tag="ai_assistance",
        payload=item,
        update_status=False,
    )


__all__ = [
    "append_assistance_attempt",
    "make_assistance_attempt",
    "publish_assistance_attempt",
    "read_assistance_attempts",
]
