"""AI-assisted report blueprint generation for native report blocks.

The service builds a complete, strict ``ReportConfig`` fragment.  It reuses
Ankieterm's proven profiling, chart-planning, evaluator and narrative services,
but it remains safe when no external AI provider is configured: a deterministic
local blueprint is always available.  Only aggregate/profile context is passed
to an optional model; raw rows are never included by this module.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any, Literal

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from .ai_disclosure import configuration_diagnostic, merge_usage_records, usage_record
from .editor_support import dataframe_context


class ReportDesignRequest(BaseModel):
    """User intent captured by the friendly AI report builder."""

    model_config = ConfigDict(extra="forbid")

    report_type: Literal[
        "general",
        "clustering",
        "matching",
        "survey",
        "data_quality",
        "operational",
        "custom",
    ] = "general"
    goal: str = ""
    title: str = ""
    target_audience: str = "Osoby podejmujące decyzje"
    decision_context: str = "Wsparcie decyzji i planowania dalszych działań"
    preset_key: str = ""
    tone: Literal["neutral", "executive", "critical", "supportive", "technical"] = "executive"
    prefer_ai: bool = True
    assistance_mode: Literal["manual", "local", "ai_preferred", "ai_required"] = "ai_preferred"
    minimum_chart_count: int = Field(default=4, ge=1, le=12)
    maximum_chart_count: int = Field(default=6, ge=1, le=12)


class ReportDesignBlueprint(BaseModel):
    """Complete native report-configuration fragment plus provenance."""

    model_config = ConfigDict(extra="forbid")

    config: dict[str, Any] = Field(default_factory=dict)
    source: Literal["ai", "local"] = "local"
    provider: str = ""
    model: str = ""
    explanation: str = ""
    error: str = ""


def _first_sentence(value: str, *, limit: int = 100) -> str:
    text = " ".join(str(value or "").split()).strip(" .:;,-")
    if not text:
        return "Raport analityczny"
    sentence = text.split(".", 1)[0].strip()
    if len(sentence) > limit:
        sentence = sentence[: limit - 1].rstrip() + "…"
    return sentence[0].upper() + sentence[1:] if sentence else "Raport analityczny"


def _default_sections() -> list[dict[str, Any]]:
    from survey_studio.domain import DEFAULT_REPORT_SECTIONS

    return [item.model_dump(mode="json") for item in DEFAULT_REPORT_SECTIONS]


def _preset_catalog() -> tuple[dict[str, Any], dict[str, Any]]:
    """Return lightweight report and evaluator presets from classic Ankieter."""

    try:
        from survey_studio.report_examples import sample_evaluator_profiles, sample_report_catalog

        blueprints = {item.key: item for item in sample_report_catalog()}
        evaluators = sample_evaluator_profiles("native_report_builder")
        return blueprints, evaluators
    except Exception:
        return {}, {}


def report_design_presets() -> list[dict[str, str]]:
    """Public, serialisable preset catalog used by the friendly editor."""

    blueprints, _ = _preset_catalog()
    return [
        {
            "key": str(item.key),
            "name": str(item.name),
            "category": str(item.category),
            "description": str(item.description),
            "goal": str(item.goal),
            "theme": str(item.theme),
        }
        for item in blueprints.values()
    ]


_REPORT_TYPE_CATALOG: tuple[dict[str, str], ...] = (
    {
        "key": "general",
        "name": "General analytical report",
        "description": "A general report for decisions, evidence, risks and recommendations.",
        "preset_key": "universal_decision_brief",
    },
    {
        "key": "clustering",
        "name": "Clustering and segmentation",
        "description": "Cluster sizes, profiles, model quality, limitations and practical use of segments.",
        "preset_key": "clustering_segmentation",
    },
    {
        "key": "matching",
        "name": "Similarity and matching",
        "description": "Similarity, complementarity or mixed rankings with explanations and uncertainty.",
        "preset_key": "matching_similarity",
    },
    {
        "key": "survey",
        "name": "Survey or form results",
        "description": "Response structure, data quality, distributions, group differences and recommendations.",
        "preset_key": "survey_form_results",
    },
    {
        "key": "data_quality",
        "name": "Data quality audit",
        "description": "Completeness, consistency, duplicates, lineage and readiness for analysis.",
        "preset_key": "universal_quality",
    },
    {
        "key": "operational",
        "name": "Operational KPI report",
        "description": "Volumes, deviations, SLA/KPI review, owners and actions for the next cycle.",
        "preset_key": "customer_operations",
    },
    {
        "key": "custom",
        "name": "Custom report",
        "description": "Start from a free description without applying a predefined analytical type.",
        "preset_key": "",
    },
)


def report_type_catalog() -> list[dict[str, str]]:
    """Return stable high-level report types shown before advanced templates."""

    return [dict(item) for item in _REPORT_TYPE_CATALOG]


def report_type_preset_key(report_type: str) -> str:
    """Resolve a high-level report type to the corresponding report-design preset."""

    key = str(report_type or "general").strip().casefold()
    return next(
        (str(item["preset_key"]) for item in _REPORT_TYPE_CATALOG if item["key"] == key),
        "",
    )


_REPORT_TYPE_DEFAULTS: dict[str, dict[str, Any]] = {
    "general": {
        "title": "Analytical report",
        "description": "Decision-oriented summary of the connected datasets and visualisations.",
        "theme": "professional",
        "style": "executive",
        "methodology": "Describe the connected data sources, transformations, analytical methods and limitations.",
        "ai_focus": "Explain the most important patterns, evidence, risks and recommended actions.",
        "minimum_chart_count": 4,
        "maximum_chart_count": 6,
        "dashboard_columns": 2,
    },
    "clustering": {
        "title": "Clustering and segmentation report",
        "description": "Cluster sizes, profiles, model quality, limitations and practical use of the segments.",
        "theme": "operational",
        "style": "technical",
        "methodology": "Describe preprocessing, selected features, clustering algorithm, number of clusters, model diagnostics and limitations.",
        "ai_focus": "Explain cluster sizes and profiles, distinguishing features, model quality, uncertainty and practical uses of the segments.",
        "minimum_chart_count": 4,
        "maximum_chart_count": 6,
        "dashboard_columns": 2,
    },
    "matching": {
        "title": "Similarity and matching report",
        "description": "Ranked similar, complementary or mixed matches with explanations and uncertainty.",
        "theme": "workshop",
        "style": "technical",
        "methodology": "Describe candidate preparation, similarity/complementarity strategy, feature weights, thresholds and ranking limitations.",
        "ai_focus": "Explain the strongest matches, common and complementary features, ranking uncertainty and safe next actions.",
        "minimum_chart_count": 4,
        "maximum_chart_count": 6,
        "dashboard_columns": 2,
    },
    "survey": {
        "title": "Survey and form results",
        "description": "Response structure, data quality, distributions, group differences and recommendations.",
        "theme": "storytelling",
        "style": "executive",
        "methodology": "Describe the form, collection period, response counts, transformations, filters and analysis limitations.",
        "ai_focus": "Summarise response patterns, group differences, missing data, risks and practical recommendations.",
        "minimum_chart_count": 4,
        "maximum_chart_count": 7,
        "dashboard_columns": 2,
    },
    "data_quality": {
        "title": "Data quality audit",
        "description": "Completeness, consistency, duplicates, lineage and readiness for analysis.",
        "theme": "technical",
        "style": "critical",
        "methodology": "Describe profiling rules, completeness checks, type validation, duplicates, lineage and acceptance thresholds.",
        "ai_focus": "Prioritise data-quality problems, business impact, remediation owners and evidence for readiness decisions.",
        "minimum_chart_count": 3,
        "maximum_chart_count": 6,
        "dashboard_columns": 2,
    },
    "operational": {
        "title": "Operational KPI report",
        "description": "Volumes, deviations, KPI/SLA review, owners and actions for the next cycle.",
        "theme": "executive",
        "style": "executive",
        "methodology": "Describe metric definitions, time window, filters, aggregation logic, targets and limitations.",
        "ai_focus": "Highlight KPI deviations, operational causes, risks, owners and next actions.",
        "minimum_chart_count": 4,
        "maximum_chart_count": 7,
        "dashboard_columns": 2,
    },
    "custom": {
        "title": "Custom report",
        "description": "A report configured from the selected inputs and a user-defined analytical goal.",
        "theme": "professional",
        "style": "neutral",
        "methodology": "Describe the connected inputs, analysis steps and limitations relevant to the custom goal.",
        "ai_focus": "Follow the user-defined report goal and distinguish evidence from interpretation.",
        "minimum_chart_count": 3,
        "maximum_chart_count": 6,
        "dashboard_columns": 2,
    },
}


def report_type_defaults(report_type: str) -> dict[str, Any]:
    """Return a copy of the friendly defaults for one high-level report type."""

    key = str(report_type or "general").strip().casefold()
    defaults = deepcopy(_REPORT_TYPE_DEFAULTS.get(key, _REPORT_TYPE_DEFAULTS["general"]))
    defaults["report_type"] = key if key in _REPORT_TYPE_DEFAULTS else "general"
    defaults["design_preset"] = report_type_preset_key(defaults["report_type"])
    return defaults


def apply_report_type_defaults(
    current: Mapping[str, Any] | None,
    report_type: str,
    *,
    replace: bool = False,
) -> dict[str, Any]:
    """Apply the selected report-type preset without silently erasing manual work."""

    result = deepcopy(dict(current or {}))
    defaults = report_type_defaults(report_type)
    if replace:
        result.update(defaults)
        return result
    always_update = {"report_type", "design_preset", "theme", "style", "minimum_chart_count", "maximum_chart_count", "dashboard_columns"}
    for key, value in defaults.items():
        existing = result.get(key)
        empty = existing is None or existing == "" or existing == [] or existing == {}
        if key in always_update or empty:
            result[key] = deepcopy(value)
    return result


def _deduplicate_charts(items: list[dict[str, Any]], maximum: int) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for raw in items:
        if not isinstance(raw, Mapping):
            continue
        item = deepcopy(dict(raw))
        key = (
            str(item.get("chart_type") or ""),
            str(item.get("x") or ""),
            str(item.get("y") or ""),
            str(item.get("color") or ""),
            str(item.get("aggregation") or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        item.setdefault("enabled", True)
        output.append(item)
        if len(output) >= max(1, int(maximum)):
            break
    return output


class ReportDesignService:
    """Build complete report designs using AI when available and local fallback."""

    def __init__(self, workspace_dir: str | Path | None = None) -> None:
        self.workspace_dir = Path(workspace_dir).resolve() if workspace_dir else None

    def generate(
        self,
        request: ReportDesignRequest | Mapping[str, Any],
        frame: pd.DataFrame | None = None,
    ) -> ReportDesignBlueprint:
        from survey_studio.ai import AIService
        from survey_studio.charts import ChartService
        from survey_studio.profiling import ProfilingService

        req = request if isinstance(request, ReportDesignRequest) else ReportDesignRequest.model_validate(request)
        data = frame if isinstance(frame, pd.DataFrame) else pd.DataFrame()
        assistance_mode = str(req.assistance_mode or ("ai_preferred" if req.prefer_ai else "local"))
        wants_ai = assistance_mode in {"ai_preferred", "ai_required"}
        requires_ai = assistance_mode == "ai_required"
        presets, evaluators = _preset_catalog()
        effective_preset_key = str(req.preset_key or report_type_preset_key(req.report_type) or "")
        preset = presets.get(effective_preset_key)

        goal = str(req.goal or (getattr(preset, "goal", "") if preset else "")).strip()
        if not goal:
            goal = "Zbuduj czytelny raport decyzyjny: pokaż kluczowe rozkłady, różnice, ryzyka i konkretne rekomendacje."
        title = str(req.title or (getattr(preset, "name", "") if preset else "")).strip() or _first_sentence(goal)
        theme = str(getattr(preset, "theme", "professional") if preset else "professional")
        description = str(getattr(preset, "description", "") if preset else "").strip() or goal
        evaluator_key = str(getattr(preset, "evaluator_key", "executive") if preset else "executive")
        evaluator = evaluators.get(evaluator_key)
        if evaluator is None and evaluators:
            evaluator = next(iter(evaluators.values()))
        evaluator_payload = evaluator.model_dump(mode="json") if evaluator is not None else {
            "name": "Analityk decyzyjny",
            "role": "Analityk danych i raportowania",
            "perspective": "Oddzielaj fakty od interpretacji i wskazuj niepewność.",
            "target_audience": req.target_audience,
            "decision_context": req.decision_context,
            "priorities": ["najważniejsze różnice", "ryzyka", "rekomendowane działania"],
            "tone": req.tone,
            "evidence_standard": "balanced",
            "risk_attitude": "balanced",
            "require_counterarguments": True,
            "require_confidence": True,
            "minimum_evidence_points": 2,
            "custom_instructions": "Każdą rekomendację powiąż z dowodem lub jasno oznaczoną hipotezą.",
        }
        evaluator_payload["target_audience"] = req.target_audience
        evaluator_payload["decision_context"] = req.decision_context
        evaluator_payload["tone"] = req.tone

        chart_service = ChartService(self.workspace_dir)
        local_charts = (
            [item.model_dump(mode="json") for item in chart_service.recommend(data, max_charts=req.maximum_chart_count)]
            if not data.empty and len(data.columns)
            else []
        )
        charts = list(local_charts)
        chart_explanation = "Lokalny plan wykresów utworzony z typów i rozkładów kolumn."
        source = "local"
        provider = ""
        model = ""
        error = ""
        chart_source = "local"
        chart_provider = ""
        chart_model = ""
        chart_error = ""

        ai_service = AIService(self.workspace_dir)
        ai_availability = configuration_diagnostic(ai_service.config)
        if requires_ai and not ai_service.available:
            raise RuntimeError(str(ai_availability.get("detail") or "AI is required, but no usable provider/model/API key is configured."))
        if not data.empty and len(data.columns) and wants_ai:
            try:
                plan = ai_service.plan_charts(goal, dataframe_context(data))
                planned = [item.model_dump(mode="json") for item in plan.charts]
                if planned:
                    charts = planned + local_charts
                    chart_explanation = str(plan.explanation or chart_explanation)
                    source = "ai"
                    provider = ai_service.config.provider
                    model = ai_service.config.model
                    chart_source = "ai"
                    chart_provider = provider
                    chart_model = model
                elif requires_ai:
                    raise RuntimeError("The AI model returned no chart specifications.")
                else:
                    chart_error = "The AI model returned no chart specifications; local recommendations completed the design."
            except Exception as exc:
                error = str(exc)
                chart_error = str(exc)
                if requires_ai:
                    raise

        charts = _deduplicate_charts(charts, req.maximum_chart_count)
        # If AI returned a very small plan, complete it with local recommendations.
        if len(charts) < req.minimum_chart_count:
            charts = _deduplicate_charts(charts + local_charts, req.maximum_chart_count)

        narrative: dict[str, Any] = {}
        narrative_source = "local"
        narrative_provider = ""
        narrative_model = ""
        narrative_error = ""
        if not data.empty and len(data.columns):
            try:
                profiling = ProfilingService()
                profile = profiling.profile(data, dataset_id="native_report_builder")
                narrative_context = {
                    "profile": profiling.compact_context(profile),
                    "chart_specs": charts,
                    "report_title": title,
                    "report_description": description,
                }
                if requires_ai:
                    narrative_plan = ai_service.narrative(
                        report_goal=goal,
                        context=narrative_context,
                        evaluator_profile=evaluator_payload,
                    )
                    narrative = narrative_plan.model_dump(mode="json")
                    narrative_source = "ai"
                    narrative_provider = str(ai_service.config.provider or "")
                    narrative_model = str(ai_service.config.model or "")
                else:
                    generated = ai_service.narrative_with_fallback(
                        report_goal=goal,
                        context=narrative_context,
                        prefer_ai=wants_ai,
                        evaluator_profile=evaluator_payload,
                    )
                    narrative = generated.narrative.model_dump(mode="json")
                    narrative_source = str(generated.source or "local")
                    narrative_provider = str(generated.provider or "")
                    narrative_model = str(generated.model or "")
                    narrative_error = str(generated.error or "")
                if narrative_source == "ai":
                    source = "ai"
                    provider = narrative_provider or provider
                    model = narrative_model or model
                elif wants_ai and not ai_service.available and not narrative_error:
                    narrative_error = str(ai_availability.get("detail") or "AI is not configured.")
            except Exception as exc:
                narrative_error = str(exc)
                if requires_ai:
                    raise
        if not narrative:
            narrative = {
                "executive_summary": "Projekt raportu został przygotowany. Wykonanie raportu uzupełni treść na podstawie profilu danych i wyników klocków.",
                "interpretation": "Interpretacja zostanie oparta na agregatach, wykresach i jawnych ograniczeniach danych.",
                "evaluator_assessment": "Ocena ma charakter wspierający decyzję i wymaga weryfikacji przez właściciela procesu.",
                "findings": [],
                "evidence": [],
                "risks": ["Wnioski zależą od jakości, kompletności i reprezentatywności danych wejściowych."],
                "recommendations": ["Zweryfikuj najważniejsze ustalenia z właścicielem danych przed podjęciem decyzji."],
                "caveats": [],
                "follow_up_questions": [],
            }

        disclosure = merge_usage_records(
            [
                usage_record(
                    operation="Report structure and section preset",
                    requested=False,
                    source="local",
                    detail="The report structure is created from the selected deterministic Ankieterm preset and remains editable.",
                ),
                usage_record(
                    operation="Chart planning",
                    requested=wants_ai,
                    source=chart_source,
                    provider=chart_provider,
                    model=chart_model,
                    error=chart_error,
                    availability=ai_availability,
                ),
                usage_record(
                    operation="Narrative draft",
                    requested=wants_ai,
                    source=narrative_source,
                    provider=narrative_provider,
                    model=narrative_model,
                    error=narrative_error,
                    availability=ai_availability,
                ),
            ]
        )

        config: dict[str, Any] = {
            "report_type": str(req.report_type or "general"),
            "title": title,
            "template_name": title,
            "description": description,
            "theme": theme,
            "style": "executive" if req.tone == "executive" else req.tone,
            "sections": _default_sections(),
            "target_audience": req.target_audience,
            "decision_context": req.decision_context,
            "evaluator_tone": req.tone,
            "evaluator_profile": evaluator_payload,
            "use_ai": wants_ai,
            "ai_focus": goal,
            "charts": charts,
            "auto_visualizations": True,
            "minimum_chart_count": int(req.minimum_chart_count),
            "maximum_chart_count": int(req.maximum_chart_count),
            "dashboard_columns": 2,
            "visualizations": (
                f"Dashboard zawiera {len(charts)} wizualizacje dobrane do celu raportu. "
                "Każdy wykres powinien mieć opis znaczenia i ograniczeń."
            ),
            "design_source": source,
            "design_provider": provider,
            "design_model": model,
            "design_error": "; ".join(item for item in [error, narrative_error] if item),
            "chart_plan_source": chart_source,
            "chart_plan_provider": chart_provider,
            "chart_plan_model": chart_model,
            "chart_plan_error": chart_error,
            "design_preset": effective_preset_key,
            "design_explanation": " ".join(
                part for part in [chart_explanation, narrative_error or error] if str(part).strip()
            ),
            "narrative_source": narrative_source,
            "narrative_provider": narrative_provider,
            "narrative_model": narrative_model,
            "narrative_error": narrative_error,
            "ai_disclosure": disclosure,
            "generate_narrative_on_run": True,
        }
        for field in (
            "executive_summary",
            "interpretation",
            "evaluator_assessment",
            "findings",
            "evidence",
            "risks",
            "recommendations",
            "caveats",
            "follow_up_questions",
        ):
            config[field] = deepcopy(narrative.get(field, "" if field in {"executive_summary", "interpretation", "evaluator_assessment"} else []))

        explanation = (
            f"Projekt raportu: {source.upper()}. Wykresy: {len(charts)}. "
            f"Narracja: {narrative_source.upper()}."
        )
        combined_error = "; ".join(item for item in [error, narrative_error] if item)
        return ReportDesignBlueprint(
            config=config,
            source="ai" if source == "ai" else "local",
            provider=provider,
            model=model,
            explanation=explanation,
            error=combined_error,
        )


def merge_report_blueprint(
    current: Mapping[str, Any] | None,
    blueprint: ReportDesignBlueprint | Mapping[str, Any],
    *,
    replace: bool = False,
) -> dict[str, Any]:
    """Apply a generated design without silently overwriting manual work."""

    result = deepcopy(dict(current or {}))
    resolved = blueprint if isinstance(blueprint, ReportDesignBlueprint) else ReportDesignBlueprint.model_validate(blueprint)
    generated = deepcopy(resolved.config)
    if replace:
        result.update(generated)
        return result

    always_update = {
        "report_type",
        "design_source",
        "design_provider",
        "design_model",
        "design_error",
        "chart_plan_source",
        "chart_plan_provider",
        "chart_plan_model",
        "chart_plan_error",
        "design_preset",
        "design_explanation",
        "narrative_source",
        "narrative_provider",
        "narrative_model",
        "narrative_error",
        "ai_disclosure",
        "auto_visualizations",
        "minimum_chart_count",
        "maximum_chart_count",
        "dashboard_columns",
        "generate_narrative_on_run",
    }
    for key, value in generated.items():
        existing = result.get(key)
        empty = existing is None or existing == "" or existing == [] or existing == {}
        if key in always_update or empty:
            result[key] = deepcopy(value)
    return result


__all__ = [
    "ReportDesignBlueprint",
    "ReportDesignRequest",
    "ReportDesignService",
    "merge_report_blueprint",
    "report_design_presets",
    "report_type_catalog",
    "report_type_preset_key",
    "report_type_defaults",
    "apply_report_type_defaults",
]
