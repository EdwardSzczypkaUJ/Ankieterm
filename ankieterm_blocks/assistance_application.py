"""Pure application helpers for AI/local editor proposals.

The provider/service layer only *advises*.  These helpers are the single place
where dedicated editor proposals are merged into canonical native block
configuration.  They contain no Streamlit code, so every advice/apply path can
be regression-tested without a browser.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from typing import Any, Literal

from survey_studio.domain import ChartSpec, NarrativePlan, SurveyDraftPlan

from .config_contracts import validate_block_config

_CHART_FIELDS = (
    "title",
    "chart_type",
    "x",
    "y",
    "color",
    "aggregation",
    "orientation",
    "top_n",
    "x_axis_title",
    "y_axis_title",
    "legend_title",
    "legend_mode",
    "legend_position",
    "color_mode",
    "explanation",
)


def canonical_chart_spec(spec: Mapping[str, Any] | ChartSpec) -> dict[str, Any]:
    """Validate and return only fields understood by the native Chart editor."""

    model = spec if isinstance(spec, ChartSpec) else ChartSpec.model_validate(dict(spec or {}))
    payload = model.model_dump(mode="json")
    return {field: deepcopy(payload.get(field)) for field in _CHART_FIELDS}


def apply_chart_suggestion(
    config: Mapping[str, Any] | None,
    suggestion: Mapping[str, Any] | ChartSpec,
    *,
    target: Literal["primary", "replace_set", "append_set"] = "primary",
) -> dict[str, Any]:
    """Merge one chart suggestion into a strict ChartConfig draft."""

    result = deepcopy(dict(config or {}))
    spec = canonical_chart_spec(suggestion)
    if target == "primary":
        result["spec"] = spec
        # Runtime prefers ``specs`` when a multi-chart collection exists.
        # Keep the first executable chart synchronized with the primary form,
        # otherwise the user sees the AI proposal in the editor while the old
        # first chart is still executed and published.
        existing_raw = list(result.get("specs") or [])
        if existing_raw:
            existing = [
                canonical_chart_spec(item)
                for item in existing_raw
                if isinstance(item, Mapping)
            ]
            if existing:
                existing[0] = deepcopy(spec)
                result["specs"] = existing
    elif target == "replace_set":
        result["specs"] = [spec]
    elif target == "append_set":
        existing = [canonical_chart_spec(item) for item in list(result.get("specs") or []) if isinstance(item, Mapping)]
        result["specs"] = [*existing, spec]
    else:  # pragma: no cover - Literal protects callers
        raise ValueError(f"Unsupported chart suggestion target: {target!r}")
    return validate_block_config("chart", result)


def apply_chart_plan(
    config: Mapping[str, Any] | None,
    suggestions: Sequence[Mapping[str, Any] | ChartSpec],
    *,
    replace: bool = True,
) -> dict[str, Any]:
    """Merge a complete chart plan into the chart-set draft."""

    result = deepcopy(dict(config or {}))
    planned = [canonical_chart_spec(item) for item in suggestions]
    if not planned:
        raise ValueError("A chart plan must contain at least one valid chart specification.")
    if replace:
        result["specs"] = planned
    else:
        existing = [canonical_chart_spec(item) for item in list(result.get("specs") or []) if isinstance(item, Mapping)]
        result["specs"] = [*existing, *planned]
    # Make the first planned chart visible in the primary editor as well.  This
    # removes the confusing state where a plan was accepted but the fields above
    # still displayed the previous chart.
    result["spec"] = deepcopy(planned[0])
    return validate_block_config("chart", result)


def apply_form_draft(
    config: Mapping[str, Any] | None,
    plan: SurveyDraftPlan | Mapping[str, Any],
    *,
    goal: str,
    mode: Literal["replace", "append"] = "replace",
) -> dict[str, Any]:
    """Merge a structured survey/form draft into the canonical FormSchemaConfig."""

    result = deepcopy(dict(config or {}))
    structured = plan if isinstance(plan, SurveyDraftPlan) else SurveyDraftPlan.model_validate(dict(plan or {}))
    schema = deepcopy(dict(result.get("form_schema") or {}))
    sections = [deepcopy(dict(item)) for item in list(schema.get("sections") or []) if isinstance(item, Mapping)]
    if not sections:
        sections = [
            {
                "section_id": "main",
                "title": "Main section",
                "description": "",
                "order": 10,
                "enabled": True,
                "fields": [],
                "metadata": {},
            }
        ]
    existing_fields = [
        deepcopy(dict(field))
        for section in sections
        for field in list(section.get("fields") or [])
        if isinstance(field, Mapping)
    ]
    generated_fields = [
        {
            "field_id": str(question.question_id),
            "section_id": "main",
            "label": str(question.label),
            "field_type": str(getattr(question.question_type, "value", question.question_type)),
            "required": bool(question.required),
            "options": list(question.options or []),
            "default": None,
            "help_text": str(question.help_text or ""),
            "order": int(question.order or (index + 1) * 10),
            "metadata": {},
        }
        for index, question in enumerate(structured.questions)
    ]
    fields = [*existing_fields, *generated_fields] if mode == "append" else generated_fields

    section_by_id = {str(item.get("section_id") or "main"): item for item in sections}
    if "main" not in section_by_id:
        main = {
            "section_id": "main",
            "title": "Main section",
            "description": "",
            "order": 10,
            "enabled": True,
            "fields": [],
            "metadata": {},
        }
        sections.insert(0, main)
        section_by_id["main"] = main
    for section in sections:
        section["fields"] = []
    for field in fields:
        section_id = str(field.get("section_id") or "main")
        if section_id not in section_by_id:
            section_id = "main"
            field["section_id"] = section_id
        section_by_id[section_id].setdefault("fields", []).append(field)

    schema.update(
        {
            "name": str(structured.title or schema.get("name") or "New form"),
            "description": str(structured.description or schema.get("description") or ""),
            "purpose": str(goal or schema.get("purpose") or ""),
            "consent_text": str(structured.consent_text or schema.get("consent_text") or ""),
            "sections": sections,
        }
    )
    result["ai_goal"] = str(goal or "")
    result["form_schema"] = schema
    return validate_block_config("form_schema", result)


def apply_report_narrative(
    config: Mapping[str, Any] | None,
    narrative: NarrativePlan | Mapping[str, Any],
    *,
    source: str,
    provider: str = "",
    model: str = "",
    error: str = "",
) -> dict[str, Any]:
    """Merge generated narrative and provenance into a strict ReportConfig."""

    result = deepcopy(dict(config or {}))
    structured = narrative if isinstance(narrative, NarrativePlan) else NarrativePlan.model_validate(dict(narrative or {}))
    payload = structured.model_dump(mode="json")
    for field in ("executive_summary", "interpretation", "evaluator_assessment"):
        if field in payload:
            result[field] = str(payload.get(field) or "")
    for field in ("findings", "evidence", "risks", "recommendations", "caveats", "follow_up_questions"):
        if field in payload:
            result[field] = [str(item) for item in list(payload.get(field) or []) if str(item).strip()]
    result["narrative_source"] = str(source or "local")
    result["narrative_provider"] = str(provider or "")
    result["narrative_model"] = str(model or "")
    result["narrative_error"] = str(error or "")
    return validate_block_config("report", result)


def apply_report_chart_plan(
    config: Mapping[str, Any] | None,
    suggestions: Sequence[Mapping[str, Any] | ChartSpec],
    *,
    source: str,
    provider: str = "",
    model: str = "",
    error: str = "",
) -> dict[str, Any]:
    """Merge report-local chart specifications and their provenance."""

    result = deepcopy(dict(config or {}))
    result["charts"] = [canonical_chart_spec(item) for item in suggestions]
    result["chart_plan_source"] = str(source or "local")
    result["chart_plan_provider"] = str(provider or "")
    result["chart_plan_model"] = str(model or "")
    result["chart_plan_error"] = str(error or "")
    return validate_block_config("report", result)


__all__ = [
    "apply_chart_plan",
    "apply_chart_suggestion",
    "apply_form_draft",
    "apply_report_chart_plan",
    "apply_report_narrative",
    "canonical_chart_spec",
]
