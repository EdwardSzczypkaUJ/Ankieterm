"""Native report implementation for the generic block platform.

The report block owns its dedicated editor and canonical configuration.  It
reuses the proven report domain models, chart planner and renderer as internal
services, without embedding or delegating to an old application panel.  JSON is
only a storage/transport format; it is not the report editing experience.
"""

from __future__ import annotations

import html
from collections.abc import Iterable, Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any

import pandas as pd

from .ai_disclosure import configuration_diagnostic, merge_usage_records, usage_record
from .graph import GraphExporter
from .grouping_quality import (
    grouping_metric_rows,
    grouping_quality_summary,
    normalise_grouping_quality,
)
from .models import GraphViewState, ProjectExecution, ProjectGraph


def _text(value: Any, default: str = "") -> str:
    return str(value if value is not None else default).strip()


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        values: Iterable[Any] = value.replace("\r", "").replace(";", "\n").split("\n")
    elif isinstance(value, Iterable) and not isinstance(value, (bytes, bytearray, Mapping)):
        values = value
    else:
        values = [value]
    return [str(item).strip() for item in values if str(item).strip()]


def _default_graph_labels(language: str) -> dict[str, str]:
    if str(language).casefold().startswith("en"):
        return {
            "section": "Project graph and data lineage",
            "intro": "This diagram comes from the same project model used by the tree, editor and execution engine.",
            "inputs": "Input artifact classes",
            "lineage": "Lineage",
            "class": "Class",
            "count": "Count",
            "instance": "Instance",
            "definition": "Definition",
            "version": "Version",
            "status": "Status",
            "artifacts": "Artifacts",
            "grouping_quality": "Grouping quality",
        }
    return {
        "section": "Graf projektu i pochodzenie danych",
        "intro": "Diagram pochodzi z tego samego modelu projektu, którego używają drzewo, edytor i silnik wykonawczy.",
        "inputs": "Input artifact classes / Klasy artefaktów wejściowych",
        "lineage": "Lineage / pochodzenie danych",
        "class": "Klasa",
        "count": "Liczba",
        "instance": "Instancja",
        "definition": "Definicja",
        "version": "Wersja",
        "status": "Status",
        "artifacts": "Artefakty",
        "grouping_quality": "Jakość grupowania",
    }


def _ai_labels(language: str) -> dict[str, str]:
    if str(language).casefold().startswith("en"):
        return {
            "section": "AI and automation disclosure",
            "intro": (
                "This table states which report operations used an external AI model, which used deterministic local logic, "
                "and whether a requested AI call fell back because configuration or the provider was unavailable."
            ),
            "operation": "Operation",
            "requested": "AI requested",
            "result": "Actual method",
            "provider": "Provider / model",
            "detail": "Disclosure",
            "yes": "yes",
            "no": "no",
            "ai": "external AI",
            "local": "deterministic local method",
            "manual": "manual / edited by user",
            "none": "not used",
            "privacy": "No API key or raw prompt is stored in this report. AI-capable report operations receive aggregates, schema/profile metadata and chart metadata, not the complete raw table.",
        }
    return {
        "section": "Użycie AI i automatyzacji",
        "intro": (
            "Tabela wskazuje, które elementy raportu powstały z użyciem zewnętrznego modelu AI, które utworzył deterministyczny mechanizm lokalny "
            "oraz czy żądane użycie AI zakończyło się fallbackiem z powodu konfiguracji albo błędu dostawcy."
        ),
        "operation": "Operacja",
        "requested": "Żądano AI",
        "result": "Faktyczna metoda",
        "provider": "Dostawca / model",
        "detail": "Informacja",
        "yes": "tak",
        "no": "nie",
        "ai": "zewnętrzne AI",
        "local": "deterministyczny mechanizm lokalny",
        "manual": "ręcznie / edytowane przez użytkownika",
        "none": "nie użyto",
        "privacy": "Raport nie zapisuje klucza API ani pełnego promptu. Operacje AI otrzymują agregaty, profil/schemat danych i metadane wykresów, a nie kompletną surową tabelę.",
    }



def _grouping_quality_labels(language: str) -> dict[str, str]:
    if str(language).casefold().startswith("en"):
        return {
            "section": "Clustering quality",
            "intro": (
                "These measures describe geometric separation and compactness "
                "of the current grouping result. They support comparison but "
                "do not replace domain validation."
            ),
            "source": "Grouping source",
            "engine": "Engine / algorithm",
            "metric": "Metric",
            "status": "Status",
            "value": "Value",
            "direction": "Interpretation direction",
            "reason": "Unavailability reason",
            "higher_is_better": "higher is better",
            "lower_is_better": "lower is better",
        }
    return {
        "section": "Jakość grupowania",
        "intro": (
            "Miary opisują geometryczną separację i zwartość aktualnego "
            "wyniku grupowania. Wspierają porównanie, ale nie zastępują "
            "walidacji domenowej."
        ),
        "source": "Źródło grupowania",
        "engine": "Silnik / algorytm",
        "metric": "Miara",
        "status": "Status",
        "value": "Wartość",
        "direction": "Kierunek interpretacji",
        "reason": "Przyczyna niedostępności",
        "higher_is_better": "wyższa wartość jest lepsza",
        "lower_is_better": "niższa wartość jest lepsza",
    }


def _grouping_quality_contracts(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    contracts: list[dict[str, Any]] = []
    configured = config.get("grouping_quality")
    raw_contracts = (
        [configured]
        if isinstance(configured, Mapping)
        else list(configured or [])
    )
    for raw in raw_contracts:
        if not isinstance(raw, Mapping):
            continue
        contract = normalise_grouping_quality(
            raw,
            engine=str(raw.get("engine") or ""),
            algorithm=str(raw.get("algorithm") or ""),
        )
        for key in (
            "source_instance_id",
            "source_definition_id",
            "source_name",
            "source_artifact_type",
        ):
            if raw.get(key) not in (None, ""):
                contract[key] = raw.get(key)
        contracts.append(contract)
    return contracts

def _redact_ai_detail(value: Any, limit: int = 360) -> str:
    import re

    text = " ".join(str(value or "").split())
    text = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+", r"\1[REDACTED]", text)
    text = re.sub(r"(?i)\bsk-[A-Za-z0-9_-]{8,}\b", "[REDACTED_API_KEY]", text)
    return text[:limit]


def _build_sections(raw_sections: Any):
    from survey_studio.domain import DEFAULT_REPORT_SECTIONS, ReportSection

    output: list[ReportSection] = []
    for index, raw in enumerate(raw_sections or []):
        if not isinstance(raw, Mapping):
            continue
        payload = dict(raw)
        payload.setdefault("key", f"section_{index + 1}")
        payload.setdefault("title", payload["key"])
        payload.setdefault("enabled", True)
        payload.setdefault("order", (index + 1) * 10)
        try:
            output.append(ReportSection.model_validate(payload))
        except Exception:
            continue
    if not output:
        return [item.model_copy(deep=True) for item in DEFAULT_REPORT_SECTIONS]
    return sorted(output, key=lambda item: (int(item.order), item.key))


def _build_charts(raw_charts: Any):
    from survey_studio.domain import ChartSpec

    charts: list[ChartSpec] = []
    for index, raw in enumerate(raw_charts or []):
        if not isinstance(raw, Mapping) or raw.get("enabled") is False:
            continue
        payload = dict(raw)
        payload.setdefault("chart_id", f"block_chart_{index + 1}")
        payload.setdefault("title", f"Wykres {index + 1}")
        payload.setdefault("chart_type", "bar")
        try:
            charts.append(ChartSpec.model_validate(payload))
        except Exception:
            # A single stale chart binding must not erase the remaining report.
            continue
    return charts




def _complete_chart_plan(
    frame: pd.DataFrame,
    charts: list[Any],
    config: Mapping[str, Any],
    project_dir: Path,
) -> list[Any]:
    """Complete a sparse report with deterministic, colorful visualisations."""

    if not bool(config.get("auto_visualizations", True)) or frame.empty or len(frame.columns) == 0:
        return charts
    minimum = max(1, int(config.get("minimum_chart_count") or 4))
    maximum = max(minimum, min(12, int(config.get("maximum_chart_count") or 6)))
    if len(charts) >= minimum:
        return charts[:maximum]

    from survey_studio.charts import ChartService

    seen = {
        (
            str(item.chart_type),
            str(item.x or ""),
            str(item.y or ""),
            str(item.color or ""),
            str(item.aggregation or ""),
        )
        for item in charts
    }
    for item in ChartService(project_dir).recommend(frame, max_charts=maximum):
        key = (
            str(item.chart_type),
            str(item.x or ""),
            str(item.y or ""),
            str(item.color or ""),
            str(item.aggregation or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        charts.append(item)
        if len(charts) >= maximum:
            break
    return charts[:maximum]

def _build_evaluator(config: Mapping[str, Any]):
    from survey_studio.domain import EvaluatorProfile

    raw = config.get("evaluator_profile")
    if not isinstance(raw, Mapping):
        raw = {
            "name": config.get("evaluator_name") or "Analityk neutralny",
            "role": config.get("evaluator_role") or "Analityk danych i badań ankietowych",
            "perspective": config.get("evaluator_perspective")
            or "Oceniaj wyniki neutralnie, oddzielając fakty od hipotez.",
            "target_audience": config.get("target_audience")
            or "Osoby podejmujące decyzje na podstawie raportu",
            "decision_context": config.get("decision_context")
            or "Wsparcie decyzji i planowania dalszych działań",
            "tone": config.get("evaluator_tone") or "neutral",
        }
    try:
        return EvaluatorProfile.model_validate(dict(raw))
    except Exception:
        return EvaluatorProfile()


def _content_from_config(config: Mapping[str, Any]):
    from survey_studio.domain import ReportTextBlock, ReportTextContent

    custom_blocks: list[ReportTextBlock] = []
    for index, raw in enumerate(config.get("custom_blocks") or []):
        if not isinstance(raw, Mapping):
            continue
        payload = dict(raw)
        payload.setdefault("title", f"Sekcja własna {index + 1}")
        payload.setdefault("order", 200 + index * 10)
        try:
            custom_blocks.append(ReportTextBlock.model_validate(payload))
        except Exception:
            continue
    for index, raw in enumerate(config.get("input_text_blocks") or []):
        if isinstance(raw, Mapping):
            title = _text(raw.get("title"), f"Tekst wejściowy {index + 1}")
            body = _text(raw.get("content") or raw.get("text"))
        else:
            title = f"Tekst wejściowy {index + 1}"
            body = _text(raw)
        if body:
            custom_blocks.append(
                ReportTextBlock(
                    title=title,
                    content=body,
                    style="plain",
                    order=300 + index * 10,
                )
            )
    return ReportTextContent(
        executive_summary=_text(config.get("executive_summary")),
        methodology=_text(config.get("methodology")),
        data_quality=_text(config.get("data_quality")),
        key_metrics=_text(config.get("key_metrics")),
        visualizations=_text(config.get("visualizations")),
        interpretation=_text(config.get("interpretation")),
        evaluator_assessment=_text(config.get("evaluator_assessment")),
        findings=_string_list(config.get("findings")),
        evidence=_string_list(config.get("evidence")),
        risks=_string_list(config.get("risks")),
        recommendations=_string_list(config.get("recommendations")),
        caveats=_string_list(config.get("caveats")),
        follow_up_questions=_string_list(config.get("follow_up_questions")),
        footer=_text(config.get("footer")),
        custom_blocks=custom_blocks,
    )


def _merge_generated_narrative(content: Any, generated: Any) -> Any:
    """Fill blank user fields; never overwrite manually edited report text."""

    narrative = generated.narrative
    for field in ("executive_summary", "interpretation", "evaluator_assessment"):
        if not getattr(content, field, ""):
            setattr(content, field, getattr(narrative, field, ""))
    for field in ("findings", "evidence", "risks", "recommendations", "caveats", "follow_up_questions"):
        if not getattr(content, field, []):
            setattr(content, field, list(getattr(narrative, field, []) or []))
    return content


def _ensure_baseline_content(
    content: Any,
    *,
    project: ProjectGraph,
    frame: pd.DataFrame,
    language: str = "pl",
) -> Any:
    english = str(language).casefold().startswith("en")
    missing = int(frame.isna().sum().sum()) if not frame.empty else 0
    if not content.executive_summary:
        content.executive_summary = (
            f'Project “{project.name}” completed the workflow and produced {len(frame):,} records '
            f'with {len(frame.columns)} columns.'
            if english
            else f"Projekt „{project.name}” zakończył przepływ i przygotował wynik obejmujący "
            f"{len(frame):,} rekordów oraz {len(frame.columns)} kolumn."
        )
    if not content.methodology:
        content.methodology = (
            "The result was produced by a typed graph of versioned blocks. "
            "The lineage section identifies definitions, versions and execution artifacts."
            if english
            else "Wynik powstał w typowanym grafie wersjonowanych klocków. "
            "Sekcja pochodzenia danych wskazuje definicje, wersje i artefakty wykonania."
        )
    if not content.data_quality:
        content.data_quality = (
            f"Total missing values in the final dataset: {missing:,}."
            if english
            else f"Łączna liczba brakujących wartości w końcowym zbiorze: {missing:,}."
        )
    if not content.key_metrics:
        content.key_metrics = (
            f"Records: {len(frame):,}; columns: {len(frame.columns)}."
            if english
            else f"Liczba rekordów: {len(frame):,}; liczba kolumn: {len(frame.columns)}."
        )
    if not content.footer:
        content.footer = (
            "Generated in Ankieterm — a generic platform of versioned blocks."
            if english
            else "Wygenerowano w Ankieterm — generycznej platformie wersjonowanych klocków."
        )
    return content


def generate_rich_report(
    *,
    project_dir: str | Path,
    project: ProjectGraph,
    execution: ProjectExecution,
    frame: pd.DataFrame,
    config: dict[str, Any],
    exporter: GraphExporter,
    input_summary: dict[str, Any] | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Generate Ankieterm's full multi-format report with graph and lineage.

    Every user-facing report field configured by the friendly block editor is
    mapped to the classic report domain model.  Manual content has precedence;
    the existing AI/local narrative engine only fills still-empty fields.
    """

    from survey_studio.ai import AIService
    from survey_studio.domain import ReportSpec, ReportTemplate, UserProfile
    from survey_studio.profiling import ProfilingService
    from survey_studio.reports import ReportBuilder

    project_path = Path(project_dir).resolve()
    ai_service = AIService(project_path)
    ai_diagnostic = configuration_diagnostic(ai_service.config)
    from .ai_assistance import resolved_mode

    assistance_mode = resolved_mode(
        config,
        dict(project.metadata.get("ai_policy") or {}),
    )
    assistance_settings = dict(config.get("ai_assistance") or {})
    legacy_use_ai = bool(config.get("use_ai", False))
    runtime_ai_allowed = bool(assistance_settings.get("allow_runtime_ai", False)) or legacy_use_ai
    runtime_ai_requested = legacy_use_ai or (
        runtime_ai_allowed and assistance_mode in {"ai_preferred", "ai_required"}
    )
    runtime_ai_required = (
        bool(assistance_settings.get("allow_runtime_ai", False))
        and assistance_mode == "ai_required"
    )
    language = _text(config.get("language"), "pl") or "pl"
    dataset_id = _text(config.get("dataset_id"), project.project_id)
    dataset_label = _text(config.get("dataset_label"), "Końcowy zbiór projektu")
    profiling = ProfilingService(project_path)
    profile = profiling.profile(frame, dataset_id=dataset_id)
    charts = _build_charts(config.get("charts"))
    charts = _complete_chart_plan(frame, charts, config, project_path)
    sections = _build_sections(config.get("sections"))
    evaluator = _build_evaluator(config)
    content = _content_from_config(config)
    grouping_quality_contracts = _grouping_quality_contracts(config)
    if charts and not content.visualizations:
        content.visualizations = (
            f"Raport zawiera {len(charts)} wizualizacje dobrane do typów danych i celu analizy. "
            "Wykresy należy interpretować łącznie z opisem metodologii i ograniczeń."
            if not str(language).casefold().startswith("en")
            else f"The report contains {len(charts)} visualisations selected for the data types and analytical goal. "
            "Interpret them together with the methodology and limitations."
        )

    narrative_meta = {
        "source": _text(config.get("narrative_source"), "manual" if any(content.model_dump().values()) else "local"),
        "provider": _text(config.get("narrative_provider")),
        "model": _text(config.get("narrative_model")),
        "error": "",
    }
    # Use the same evidence-based engine as classic Ankieter.  AI is contacted
    # only when the user explicitly selected it; otherwise the deterministic
    # local fallback produces a narrative from aggregates/profile metadata.
    generate_narrative = bool(config.get("generate_narrative_on_run", True)) and not frame.empty
    if generate_narrative:
        try:
            context = {
                "profile": ProfilingService.compact_context(profile),
                "chart_specs": [item.model_dump(mode="json") for item in charts],
                "report_title": config.get("title") or project.name,
                "report_description": config.get("description") or project.description,
                "input_summary": dict(input_summary or {}),
                "grouping_quality": grouping_quality_contracts,
            }
            report_goal = _text(
                config.get("ai_focus"),
                "Zbuduj raport oparty wyłącznie na agregatach, profilu danych i metadanych wykresów. "
                "Oddziel fakty, interpretacje i rekomendacje.",
            )
            if runtime_ai_required:
                if not ai_service.available:
                    raise RuntimeError(
                        str(
                            ai_diagnostic.get("detail")
                            or "AI is required during report execution, but no usable provider/model/API key is configured."
                        )
                    )
                narrative_plan = ai_service.narrative(
                    report_goal=report_goal,
                    context=context,
                    evaluator_profile=evaluator,
                )
                from survey_studio.ai import NarrativeGeneration

                generated = NarrativeGeneration(
                    narrative=narrative_plan,
                    source="ai",
                    provider=str(ai_service.config.provider or ""),
                    model=str(ai_service.config.model or ""),
                )
            else:
                generated = ai_service.narrative_with_fallback(
                    report_goal=report_goal,
                    context=context,
                    prefer_ai=runtime_ai_requested,
                    evaluator_profile=evaluator,
                )
            content = _merge_generated_narrative(content, generated)
            narrative_meta = {
                "source": generated.source,
                "provider": generated.provider,
                "model": generated.model,
                "error": generated.error,
            }
        except Exception as exc:
            narrative_meta["error"] = str(exc)
            if runtime_ai_required:
                raise
    content = _ensure_baseline_content(content, project=project, frame=frame, language=language)

    ai_disclosure = merge_usage_records(
        config.get("ai_disclosure"),
        [
            usage_record(
                operation="Report design",
                requested=bool(str(config.get("design_source") or "") == "ai"),
                source=str(config.get("design_source") or "manual"),
                provider=str(config.get("design_provider") or ""),
                model=str(config.get("design_model") or ""),
                error=str(config.get("design_error") or ""),
                availability=ai_diagnostic,
                detail=str(config.get("design_explanation") or ""),
            ),
            usage_record(
                operation="Chart planning",
                requested=bool(str(config.get("chart_plan_source") or "") == "ai" or runtime_ai_requested),
                source=str(config.get("chart_plan_source") or ("local" if config.get("auto_visualizations", True) else "manual")),
                provider=str(config.get("chart_plan_provider") or ""),
                model=str(config.get("chart_plan_model") or ""),
                error=str(config.get("chart_plan_error") or ""),
                availability=ai_diagnostic,
            ),
            usage_record(
                operation="Report narrative",
                requested=runtime_ai_requested,
                source=str(narrative_meta.get("source") or "local"),
                provider=str(narrative_meta.get("provider") or ""),
                model=str(narrative_meta.get("model") or ""),
                error=str(narrative_meta.get("error") or config.get("narrative_error") or ""),
                availability=ai_diagnostic,
            ),
        ],
    )

    title = _text(config.get("title"), project.name)
    description = _text(config.get("description"), project.description)
    template = ReportTemplate(
        name=_text(config.get("template_name"), "Raport projektu Ankieterm"),
        description=_text(
            config.get("template_description"),
            "Bogaty raport Ankietera z edytowalnymi sekcjami, wykresami, grafem projektu i lineage.",
        ),
        language=language,
        sections=sections,
        theme=_text(config.get("theme"), "professional"),
        include_raw_table=bool(config.get("include_raw_table", False)),
        include_filters=bool(config.get("include_filters", True)),
        include_methodology=bool(config.get("include_methodology", True)),
        default_title=title,
        default_description=description,
        chart_specs=[item.model_copy(deep=True) for item in charts],
        selection_definition=deepcopy(dict(config.get("selection_definition") or {})),
        filter_description=_text(config.get("filter_description")),
        text_defaults=content.model_copy(deep=True),
        evaluator_profile_id=evaluator.evaluator_id,
        evaluator_profile_snapshot=evaluator.model_dump(mode="json"),
    )
    spec = ReportSpec(
        title=title,
        description=description,
        dataset_id=dataset_id,
        dataset_label=dataset_label,
        template_id=template.template_id,
        filter_description=_text(config.get("filter_description")),
        selection_definition=deepcopy(dict(config.get("selection_definition") or {})),
        source_bindings={str(k): str(v) for k, v in dict(config.get("source_bindings") or {}).items()},
        chart_specs=charts,
        text_content=content,
        evaluator_profile_id=evaluator.evaluator_id,
        evaluator_profile_name=evaluator.name,
        include_ai_narrative=narrative_meta["source"] == "ai",
        narrative_source=(
            narrative_meta["source"] if narrative_meta["source"] in {"ai", "local", "manual"} else "local"
        ),
        narrative_provider=narrative_meta["provider"],
        narrative_model=narrative_meta["model"],
    )
    author = UserProfile(
        display_name=_text(config.get("author"), "Ankieterm"),
        locale=language,
    )
    artifacts = ReportBuilder(project_path).build(
        frame,
        spec=spec,
        profile=profile,
        template=template,
        content=content,
        evaluator_profile=evaluator,
        author=author,
    )

    labels = _default_graph_labels(language)
    labels["section"] = _text(config.get("project_graph_title"), labels["section"])
    labels["intro"] = _text(config.get("project_graph_description"), labels["intro"])
    saved_view: GraphViewState | None = None
    view_path = project_path / "view.json"
    if view_path.is_file():
        try:
            import json as _json

            payload = _json.loads(view_path.read_text(encoding="utf-8"))
            saved_view = GraphViewState.model_validate(payload)
        except Exception:
            saved_view = None
    report_view, _ = exporter.reconcile_view(project, saved_view)
    graph_layout_source = "saved_project_view" if saved_view is not None else "automatic_layout"
    svg = exporter.to_svg(project, report_view)
    from .report_graph_snapshot import render_project_graph_snapshot

    graph_snapshot = render_project_graph_snapshot(
        project_dir=project_path,
        project=project,
        execution=execution,
        view=report_view,
        output_path=artifacts.html.parent / "project_graph_ui.png",
        language=language,
    )
    if graph_snapshot.status == "READY" and graph_snapshot.path:
        graph_snapshot_path = Path(str(graph_snapshot.path))
        graph_visual = (
            '<figure class="project-graph-figure">'
            '<img class="project-graph-ui-snapshot" '
            'data-ankieterm-graph-snapshot="true" '
            f'src="{html.escape(graph_snapshot_path.name)}" '
            f'alt="{html.escape(labels["section"])}">'
            '</figure>'
        )
    else:
        graph_visual = (
            f'<div class="project-graph-svg">{svg}</div>'
            '<p class="muted">'
            + html.escape(
                "Exact ProjectGraph frontend snapshot unavailable; "
                "the canonical static fallback was used. "
                + str(graph_snapshot.error or "")
            )
            + '</p>'
        )
    grouping_quality_by_instance = {
        str(item.get("source_instance_id") or ""): item
        for item in grouping_quality_contracts
        if str(item.get("source_instance_id") or "")
    }
    lineage_rows = []
    for instance_id in execution.plan:
        instance = project.instances.get(instance_id)
        step = execution.steps.get(instance_id)
        if not instance or not step:
            continue
        grouping_quality_text = grouping_quality_summary(
            grouping_quality_by_instance.get(str(instance_id))
        ) if str(instance_id) in grouping_quality_by_instance else "—"
        lineage_rows.append(
            "<tr>"
            f"<td>{html.escape(instance.name)}</td>"
            f"<td>{html.escape(instance.definition_id)}</td>"
            f"<td>{html.escape(str(instance.resolved_version or instance.definition_version or '?'))}</td>"
            f"<td>{html.escape(str(step.status))}</td>"
            f"<td>{html.escape(', '.join(step.output_artifact_ids))}</td>"
            f"<td>{html.escape(grouping_quality_text)}</td>"
            "</tr>"
        )
    summary_rows = "".join(
        f"<tr><td>{html.escape(str(kind))}</td><td>{int(count)}</td></tr>"
        for kind, count in sorted((input_summary or {}).items())
    )
    ai_labels = _ai_labels(language)
    ai_rows: list[str] = []
    for record in ai_disclosure:
        source = str(record.get("source") or "none")
        provider_model = " / ".join(
            item for item in [str(record.get("provider") or ""), str(record.get("model") or "")] if item
        ) or "—"
        detail = _redact_ai_detail(record.get("detail") or record.get("reason_code") or "")
        ai_rows.append(
            "<tr>"
            f"<td><strong>{html.escape(str(record.get('operation') or '—'))}</strong></td>"
            f"<td>{html.escape(ai_labels['yes'] if record.get('requested') else ai_labels['no'])}</td>"
            f"<td>{html.escape(ai_labels.get(source, source))}</td>"
            f"<td>{html.escape(provider_model)}</td>"
            f"<td>{html.escape(detail)}</td>"
            "</tr>"
        )
    quality = dict(config.get("quality_preflight") or {})
    if not quality:
        try:
            from .report_quality import audit_report_quality

            quality = audit_report_quality(config)
        except Exception as exc:
            quality = {"status": "WARN", "score": 0, "issues": [{"message": str(exc), "recommendation": ""}]}
    quality_rows = []
    for item in list(quality.get("issues") or []):
        quality_rows.append(
            "<tr>"
            f"<td>{html.escape(str(item.get('severity') or 'WARN'))}</td>"
            f"<td>{html.escape(str(item.get('area') or ''))}</td>"
            f"<td>{html.escape(str(item.get('message') or ''))}</td>"
            f"<td>{html.escape(str(item.get('recommendation') or ''))}</td>"
            "</tr>"
        )
    quality_title = "Report quality preflight" if str(language).casefold().startswith("en") else "Kontrola jakości raportu"
    quality_intro = (
        "Configuration review separating facts, interpretations, risks and recommendations."
        if str(language).casefold().startswith("en")
        else "Kontrola konfiguracji rozdzielającej fakty, interpretacje, ryzyka i rekomendacje."
    )
    quality_section = f"""
<section id="ankieterm-report-quality">
  <h2>{html.escape(quality_title)}</h2>
  <p>{html.escape(quality_intro)}</p>
  <p><strong>Status:</strong> {html.escape(str(quality.get('status') or 'WARN'))} · <strong>Score:</strong> {int(quality.get('score') or 0)}/100</p>
  {('<table class="raw-table"><thead><tr><th>Severity</th><th>Area</th><th>Problem</th><th>Recommended correction</th></tr></thead><tbody>' + ''.join(quality_rows) + '</tbody></table>') if quality_rows else '<p>No configuration-quality issues were detected.</p>'}
</section>
"""

    grouping_labels = _grouping_quality_labels(language)
    grouping_quality_rows_html: list[str] = []
    for contract in grouping_quality_contracts:
        source_name = str(
            contract.get("source_name")
            or contract.get("source_instance_id")
            or "Grouping"
        )
        engine_algorithm = " / ".join(
            value
            for value in [
                str(contract.get("engine") or ""),
                str(contract.get("algorithm") or ""),
            ]
            if value
        ) or "—"
        for row in grouping_metric_rows(contract):
            value_text = (
                f"{float(row['value']):.6g}"
                if row.get("status") == "READY" and row.get("value") is not None
                else "—"
            )
            direction = grouping_labels.get(str(row.get("direction") or ""), str(row.get("direction") or ""))
            grouping_quality_rows_html.append(
                "<tr>"
                f"<td>{html.escape(source_name)}</td>"
                f"<td>{html.escape(engine_algorithm)}</td>"
                f"<td><strong>{html.escape(str(row.get('label') or row.get('metric') or ''))}</strong></td>"
                f"<td>{html.escape(str(row.get('status') or 'UNAVAILABLE'))}</td>"
                f"<td>{html.escape(value_text)}</td>"
                f"<td>{html.escape(direction)}</td>"
                f"<td>{html.escape(str(row.get('reason') or ''))}</td>"
                "</tr>"
            )
    grouping_quality_section = (
        f"""
<section id="ankieterm-grouping-quality">
  <h2>{html.escape(grouping_labels['section'])}</h2>
  <p>{html.escape(grouping_labels['intro'])}</p>
  <table class="raw-table">
    <thead><tr><th>{html.escape(grouping_labels['source'])}</th><th>{html.escape(grouping_labels['engine'])}</th><th>{html.escape(grouping_labels['metric'])}</th><th>{html.escape(grouping_labels['status'])}</th><th>{html.escape(grouping_labels['value'])}</th><th>{html.escape(grouping_labels['direction'])}</th><th>{html.escape(grouping_labels['reason'])}</th></tr></thead>
    <tbody>{''.join(grouping_quality_rows_html)}</tbody>
  </table>
</section>
"""
        if grouping_quality_rows_html
        else ""
    )

    ai_section = f"""
<section id="ankieterm-ai-disclosure">
  <h2>{html.escape(ai_labels['section'])}</h2>
  <p>{html.escape(ai_labels['intro'])}</p>
  <table class="raw-table">
    <thead><tr><th>{html.escape(ai_labels['operation'])}</th><th>{html.escape(ai_labels['requested'])}</th><th>{html.escape(ai_labels['result'])}</th><th>{html.escape(ai_labels['provider'])}</th><th>{html.escape(ai_labels['detail'])}</th></tr></thead>
    <tbody>{''.join(ai_rows)}</tbody>
  </table>
  <p class="muted">{html.escape(ai_labels['privacy'])}</p>
</section>
"""

    graph_section = f"""
<section id="ankieterm-project-graph">
  <h2>{html.escape(labels['section'])}</h2>
  <p>{html.escape(labels['intro'])}</p>
  <p class="muted">Layout source: {html.escape(graph_layout_source)} · graph revision {int(project.graph_revision)} · view revision {int(report_view.view_revision)}</p>
  {graph_visual}
  <h3>{html.escape(labels['inputs'])}</h3>
  <table class="raw-table">
    <thead><tr><th>{html.escape(labels['class'])}</th><th>{html.escape(labels['count'])}</th></tr></thead>
    <tbody>{summary_rows}</tbody>
  </table>
  <h3>{html.escape(labels['lineage'])}</h3>
  <table class="raw-table">
    <thead><tr><th>{html.escape(labels['instance'])}</th><th>{html.escape(labels['definition'])}</th><th>{html.escape(labels['version'])}</th><th>{html.escape(labels['status'])}</th><th>{html.escape(labels['artifacts'])}</th><th>{html.escape(labels['grouping_quality'])}</th></tr></thead>
    <tbody>{''.join(lineage_rows)}</tbody>
  </table>
</section>
"""
    rendered = artifacts.html.read_text(encoding="utf-8")
    pdf_print_style = """
<style id="ankieterm-final-pdf-style">
@page { size: A4; margin: 12mm; }
#ankieterm-final-report-appendix,
#ankieterm-report-quality,
#ankieterm-grouping-quality,
#ankieterm-ai-disclosure,
#ankieterm-project-graph {
  display: block !important;
  visibility: visible !important;
  opacity: 1 !important;
  max-height: none !important;
  overflow: visible !important;
}
.project-graph-ui-snapshot,
.project-graph-svg svg {
  display: block !important;
  width: 100% !important;
  max-width: 100% !important;
  height: auto !important;
}
table { break-inside: auto; font-size: 8.5pt; }
tr, article.figure, .metric, .callout, .project-graph-figure {
  break-inside: avoid;
}
h1, h2, h3 { break-after: avoid; }
</style>
"""
    if "</head>" in rendered and "ankieterm-final-pdf-style" not in rendered:
        rendered = rendered.replace("</head>", pdf_print_style + "</head>", 1)
    marker = "</main>"
    appendix = (
        '<div id="ankieterm-final-report-appendix">'
        + quality_section
        + grouping_quality_section
        + ai_section
        + graph_section
        + "</div>"
    )
    rendered = (
        rendered.replace(marker, appendix + marker, 1)
        if marker in rendered
        else rendered + appendix
    )
    artifacts.html.write_text(rendered, encoding="utf-8")

    configuration_path = artifacts.html.parent / "report_configuration.json"
    import json

    configuration_path.write_text(
        json.dumps(
            {
                "title": title,
                "language": language,
                "theme": template.theme,
                "section_titles": {item.key: item.title for item in sections},
                "chart_count": len(charts),
                "narrative": narrative_meta,
                "ai_disclosure": ai_disclosure,
                "quality_preflight": quality,
                "grouping_quality": grouping_quality_contracts,
                "project_graph": {
                    "layout_source": graph_layout_source,
                    "graph_revision": int(project.graph_revision),
                    "view_revision": int(report_view.view_revision),
                    "node_count": len(project.instances),
                    "connection_count": len(project.connections),
                    "snapshot": graph_snapshot.as_dict(),
                },
                "evaluator_profile": evaluator.name,
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )

    from .report_pdf import finalize_rich_report_exports

    pdf_export = finalize_rich_report_exports(
        artifacts,
        generate_pdf=bool(config.get("generate_pdf", True)),
    )
    bundle = artifacts.as_dict()
    formats = dict(bundle.get("formats") or {})
    formats.update(
        {
            "html": str(artifacts.html),
            "pdf": (
                str(artifacts.pdf)
                if getattr(artifacts, "pdf", None)
                else None
            ),
            "bundle": str(artifacts.bundle),
        }
    )
    bundle["formats"] = formats
    bundle["html_path"] = str(artifacts.html)
    bundle["pdf_path"] = (
        str(artifacts.pdf)
        if getattr(artifacts, "pdf", None)
        else None
    )
    bundle["configuration"] = str(configuration_path)
    bundle["pdf_export"] = pdf_export.as_dict()
    return artifacts.html, bundle


__all__ = ["generate_rich_report"]
