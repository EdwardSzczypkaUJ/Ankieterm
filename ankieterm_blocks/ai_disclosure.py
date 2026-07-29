"""Transparent AI/local/manual provenance for reports and assisted editors.

The module never stores API keys or raw prompts.  It turns the configured AI
state and the result of one assisted operation into a small, serialisable audit
record that can be shown in the editor, persisted with an artifact and rendered
inside the final HTML report.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from copy import deepcopy
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class AIUsageRecord(BaseModel):
    """One user-facing disclosure item for an AI-capable operation."""

    model_config = ConfigDict(extra="forbid")

    operation: str
    requested: bool = False
    source: Literal["ai", "local", "manual", "none"] = "none"
    outcome: Literal[
        "ai_success",
        "local_requested",
        "local_fallback_not_configured",
        "local_fallback_after_error",
        "manual",
        "not_used",
    ] = "not_used"
    provider: str = ""
    model: str = ""
    reason_code: str = ""
    detail: str = ""
    privacy_note: str = (
        "Only aggregates, schema/profile metadata and chart metadata are eligible for the AI context; "
        "this record never stores an API key or a raw prompt."
    )


def configuration_diagnostic(config: Any) -> dict[str, Any]:
    """Describe AI availability without exposing credentials."""

    provider = str(getattr(config, "provider", "") or "disabled").strip().casefold()
    model = str(getattr(config, "model", "") or "").strip()
    api_key = str(getattr(config, "api_key", "") or "").strip()
    enabled = bool(getattr(config, "enabled", False))
    transport_issues = tuple(getattr(config, "transport_issues", ()) or ())

    if transport_issues:
        first = transport_issues[0]
        detail = str(getattr(first, "detail", "") or "The AI transport configuration is invalid.")
        reason_code = str(getattr(first, "reason_code", "invalid_transport_header") or "invalid_transport_header")
        return {
            "available": False,
            "provider": provider,
            "model": model,
            "reason_code": reason_code,
            "detail": detail,
        }

    if enabled:
        return {
            "available": True,
            "provider": provider,
            "model": model,
            "reason_code": "configured",
            "detail": "AI provider and model are configured.",
        }
    if provider in {"", "none", "disabled"} and api_key:
        return {
            "available": False,
            "provider": provider or "disabled",
            "model": model,
            "reason_code": "provider_disabled_key_present",
            "detail": (
                "An API key is detected, but the AI provider is disabled. "
                "Enable OpenAI in the global provider configuration; the deterministic local method was used for this request."
            ),
        }
    if provider in {"", "none", "disabled"}:
        return {
            "available": False,
            "provider": provider or "disabled",
            "model": model,
            "reason_code": "provider_disabled",
            "detail": (
                "AI provider is disabled. The deterministic local method will be used. "
                "Expand AI provider configuration — global in this block, activate OpenAI or Ollama, and regenerate to use external AI."
            ),
        }
    if provider not in {"ollama", "local"} and not api_key:
        return {
            "available": False,
            "provider": provider,
            "model": model,
            "reason_code": "missing_api_key",
            "detail": (
                "AI was requested, but no API key is configured. The deterministic local fallback will be used. "
                "Enter the key in AI provider configuration — global and regenerate."
            ),
        }
    if not model:
        return {
            "available": False,
            "provider": provider,
            "model": "",
            "reason_code": "missing_model",
            "detail": "AI was requested, but no model is configured. The deterministic local fallback will be used.",
        }
    return {
        "available": False,
        "provider": provider,
        "model": model,
        "reason_code": "not_available",
        "detail": "AI is not available. The deterministic local fallback will be used.",
    }


def usage_record(
    *,
    operation: str,
    requested: bool,
    source: str,
    provider: str = "",
    model: str = "",
    error: str = "",
    availability: Mapping[str, Any] | None = None,
    detail: str = "",
) -> AIUsageRecord:
    """Create a stable disclosure record from an operation result."""

    normalized_source = str(source or "none").strip().casefold()
    if normalized_source not in {"ai", "local", "manual", "none"}:
        normalized_source = "local"
    diagnostic = dict(availability or {})
    provider_value = str(provider or diagnostic.get("provider") or "")
    model_value = str(model or diagnostic.get("model") or "")
    error_text = " ".join(str(error or "").split())

    if normalized_source == "ai":
        outcome = "ai_success"
        reason_code = "ai_success"
        resolved_detail = detail or "The configured AI provider completed this operation."
    elif normalized_source == "manual":
        outcome = "manual"
        reason_code = "manual"
        resolved_detail = detail or "This content was supplied or edited manually."
    elif normalized_source == "local" and not requested:
        outcome = "local_requested"
        reason_code = "local_requested"
        resolved_detail = detail or "AI was not requested; a deterministic local method was used."
    elif normalized_source == "local" and error_text:
        outcome = "local_fallback_after_error"
        reason_code = "provider_error"
        resolved_detail = detail or f"AI was requested but failed; local fallback used. Error: {error_text}"
    elif normalized_source == "local" and requested:
        outcome = "local_fallback_not_configured"
        reason_code = str(diagnostic.get("reason_code") or "not_available")
        resolved_detail = detail or str(
            diagnostic.get("detail")
            or "AI was requested but was not available; a deterministic local fallback was used."
        )
    else:
        outcome = "not_used"
        reason_code = "not_used"
        resolved_detail = detail or "This operation did not use AI."

    return AIUsageRecord(
        operation=str(operation or "AI-capable operation"),
        requested=bool(requested),
        source=normalized_source,  # type: ignore[arg-type]
        outcome=outcome,  # type: ignore[arg-type]
        provider=provider_value,
        model=model_value,
        reason_code=reason_code,
        detail=resolved_detail,
    )


def normalize_usage_records(items: Iterable[Any] | None) -> list[dict[str, Any]]:
    """Validate and deduplicate serialisable records by operation/outcome."""

    output: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for raw in items or []:
        try:
            record = raw if isinstance(raw, AIUsageRecord) else AIUsageRecord.model_validate(raw)
        except Exception:
            continue
        key = (record.operation, record.outcome, record.provider, record.model)
        if key in seen:
            continue
        seen.add(key)
        output.append(record.model_dump(mode="json"))
    return output


def merge_usage_records(*groups: Iterable[Any] | None) -> list[dict[str, Any]]:
    combined: list[Any] = []
    for group in groups:
        combined.extend(deepcopy(list(group or [])))
    return normalize_usage_records(combined)


__all__ = [
    "AIUsageRecord",
    "configuration_diagnostic",
    "merge_usage_records",
    "normalize_usage_records",
    "usage_record",
]
