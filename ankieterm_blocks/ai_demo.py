"""Readiness and provenance helpers for examples that demonstrate live AI.

An AI example must not silently present deterministic local output as evidence
of external-model quality.  These helpers keep that distinction explicit and
are shared by the project overview and execution screens.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from core.ai_provider_config import AIProviderSnapshot, provider_snapshot


@dataclass(frozen=True, slots=True)
class AIDemoReadiness:
    is_ai_example: bool
    requires_external_provider: bool
    allow_local_fallback: bool
    configured: bool
    provider: str
    model: str
    reason_code: str
    detail: str
    quality_score_kind: str = "report_template_quality"

    @property
    def run_blocked(self) -> bool:
        return bool(self.is_ai_example and self.requires_external_provider and not self.configured)


def evaluate_ai_demo_readiness(
    project: Any,
    snapshot: AIProviderSnapshot | None = None,
) -> AIDemoReadiness:
    """Return a credential-free readiness result for one project.

    ``project`` only needs a ``metadata`` attribute or mapping key.  The helper
    deliberately does not perform a network call during a normal Streamlit
    render; an explicit *Test provider* action handles connectivity separately.
    """

    if isinstance(project, Mapping):
        metadata = dict(project.get("metadata") or {})
    else:
        metadata = dict(getattr(project, "metadata", {}) or {})
    is_example = bool(metadata.get("ai_example"))
    demo = dict(metadata.get("ai_demo") or {})
    requires = bool(demo.get("requires_external_provider", is_example))
    fallback = bool(demo.get("allow_local_fallback", False))
    quality_kind = str(demo.get("quality_score_kind") or "report_template_quality")

    snap = snapshot or provider_snapshot()
    configured = bool(snap.enabled)
    if configured:
        reason_code = "configured"
        detail = f"External AI is configured: {snap.provider} / {snap.model}."
    elif str(snap.validation_detail or "").strip():
        reason_code = str(snap.validation_reason_code or "invalid_transport_configuration")
        detail = str(snap.validation_detail)
    elif snap.provider == "openai" and not snap.openai_key_present:
        reason_code = "missing_api_key"
        detail = "OpenAI is selected, but no API key is available."
    elif snap.provider == "ollama":
        reason_code = "missing_model"
        detail = "Ollama is selected, but no model is configured."
    else:
        reason_code = "provider_not_configured"
        detail = "No external AI provider is configured."

    return AIDemoReadiness(
        is_ai_example=is_example,
        requires_external_provider=requires,
        allow_local_fallback=fallback,
        configured=configured,
        provider=str(snap.provider or "disabled"),
        model=str(snap.model or ""),
        reason_code=reason_code,
        detail=detail,
        quality_score_kind=quality_kind,
    )


__all__ = ["AIDemoReadiness", "evaluate_ai_demo_readiness"]
