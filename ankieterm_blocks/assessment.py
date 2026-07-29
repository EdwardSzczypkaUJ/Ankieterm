"""Evidence-bound preliminary assessment for generic block workflows.

The evaluator is deliberately deterministic.  It does not pretend that a
short form response is a final expert grade.  Instead it applies an explicit,
versioned rubric and returns a transparent first assessment, strengths,
missing evidence and a human-review flag.  Optional AI wording can be added by
another block later without changing the canonical score calculation.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from typing import Any

import pandas as pd

from .config_contracts import PreliminaryAssessmentConfig, PreliminaryCriterionConfig
from .models import safe_slug, utc_now


_TECHNICAL_COLUMNS = {
    "response_id",
    "publication_id",
    "respondent_id",
    "token",
    "consent",
    "status",
    "submitted_at",
    "is_test",
    "test_batch_id",
}


def _blank(value: Any) -> bool:
    if value is None:
        return True
    try:
        if bool(pd.isna(value)):
            return True
    except (TypeError, ValueError):
        pass
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, set, dict)):
        return len(value) == 0
    return False


def _clamp(value: float, lower: float = 0.0, upper: float = 1.0) -> float:
    return min(upper, max(lower, float(value)))


def _criterion_score(value: Any, criterion: PreliminaryCriterionConfig) -> tuple[float | None, str]:
    """Return a normalized score and a short evidence explanation."""

    missing = _blank(value)
    if missing:
        return None, "brak wartości"

    kind = criterion.criterion_type
    if kind == "presence":
        return 1.0, "wartość została podana"

    if kind == "numeric_scale":
        try:
            number = float(value)
        except (TypeError, ValueError):
            return 0.0, "wartość nie jest liczbą"
        span = float(criterion.max_value) - float(criterion.min_value)
        if span <= 0:
            return 0.0, "nieprawidłowy zakres kryterium"
        normalized = _clamp((number - float(criterion.min_value)) / span)
        return normalized, f"{number:g} w zakresie {criterion.min_value:g}–{criterion.max_value:g}"

    if kind == "text_length":
        length = len(str(value).strip())
        target = max(1, int(criterion.target_length))
        normalized = _clamp(length / target)
        return normalized, f"{length} znaków przy celu {target}"

    if kind == "choice_map":
        lookup = {str(key).strip().casefold(): _clamp(float(score)) for key, score in criterion.score_map.items()}
        key = str(value).strip().casefold()
        if key not in lookup:
            return 0.0, "wartość nie ma zdefiniowanej punktacji"
        return lookup[key], f"mapowanie „{value}” → {lookup[key]:.2f}"

    return 0.0, "nieobsługiwany typ kryterium"


def _automatic_completeness_criteria(frame: pd.DataFrame) -> list[PreliminaryCriterionConfig]:
    """Create a transparent completeness-only fallback rubric.

    This fallback is intentionally labelled as completeness.  It never claims
    to evaluate substantive merit when the user has not supplied a rubric.
    """

    candidates = [
        str(column)
        for column in frame.columns
        if str(column).casefold() not in _TECHNICAL_COLUMNS
        and not str(column).startswith("metadata__")
    ]
    return [
        PreliminaryCriterionConfig(
            criterion_id=f"complete_{safe_slug(column, fallback='field')}",
            label=f"Kompletność pola: {column}",
            source_column=column,
            criterion_type="presence",
            weight=1.0,
            required=False,
            pass_score=1.0,
            strength_message=f"Pole „{column}” zostało uzupełnione.",
            improvement_message=f"Uzupełnij pole „{column}”.",
        )
        for column in candidates[:8]
    ]


def _threshold(config: PreliminaryAssessmentConfig, score: float) -> tuple[str, str]:
    selected = None
    for item in sorted(config.thresholds, key=lambda threshold: float(threshold.min_score)):
        if score >= float(item.min_score):
            selected = item
    if selected is None:
        return "Wymaga uzupełnienia", "Brakuje wystarczających dowodów do pozytywnej wstępnej oceny."
    return selected.label, selected.summary


def evaluate_preliminary_assessment(
    frame: pd.DataFrame,
    config: PreliminaryAssessmentConfig | Mapping[str, Any] | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Evaluate every row against an explicit preliminary rubric.

    Returns a tabular result and a structured payload suitable for the
    ``preliminary_assessment`` artifact.  The function is side-effect free and
    is also used by the friendly editor preview and regression tests.
    """

    cfg = config if isinstance(config, PreliminaryAssessmentConfig) else PreliminaryAssessmentConfig.model_validate(config or {})
    source = frame.copy(deep=False)
    criteria = list(cfg.criteria) or _automatic_completeness_criteria(source)
    if not criteria:
        raise ValueError(
            "Wstępna ocena wymaga co najmniej jednego kryterium albo jednej nietechnicznej kolumny do oceny kompletności."
        )

    missing_columns = sorted({item.source_column for item in criteria if item.source_column not in source.columns})
    if missing_columns and cfg.strict_columns:
        raise ValueError("Brakuje kolumn wymaganych przez rubric: " + ", ".join(missing_columns))

    assessed_at = utc_now()
    structured: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    for position, (_, row) in enumerate(source.iterrows(), start=1):
        subject_value = row.get(cfg.subject_id_column) if cfg.subject_id_column in source.columns else None
        subject_id = str(subject_value).strip() if not _blank(subject_value) else f"record_{position:04d}"
        name_value = row.get(cfg.subject_name_column) if cfg.subject_name_column and cfg.subject_name_column in source.columns else None
        subject_name = str(name_value).strip() if not _blank(name_value) else subject_id

        weighted_total = 0.0
        weight_total = 0.0
        evidence_count = 0
        required_missing: list[str] = []
        criterion_details: list[dict[str, Any]] = []
        strengths: list[str] = []
        improvements: list[str] = []

        for criterion in criteria:
            value = row.get(criterion.source_column) if criterion.source_column in source.columns else None
            normalized, evidence = _criterion_score(value, criterion)
            missing = normalized is None
            if not missing:
                evidence_count += 1
            if missing and criterion.required:
                required_missing.append(criterion.label)
            include_weight = not missing or cfg.missing_value_policy == "zero" or criterion.required
            numeric_score = 0.0 if missing else _clamp(float(normalized))
            if include_weight:
                weighted_total += numeric_score * float(criterion.weight)
                weight_total += float(criterion.weight)

            if not missing and numeric_score >= max(0.8, float(criterion.pass_score)):
                strengths.append(criterion.strength_message or f"{criterion.label}: kryterium spełnione.")
            if missing or numeric_score < float(criterion.pass_score):
                improvements.append(
                    criterion.improvement_message
                    or (f"{criterion.label}: brakuje danych." if missing else f"{criterion.label}: wymaga poprawy lub uzupełnienia.")
                )

            criterion_details.append(
                {
                    "criterion_id": criterion.criterion_id,
                    "label": criterion.label,
                    "source_column": criterion.source_column,
                    "criterion_type": criterion.criterion_type,
                    "weight": float(criterion.weight),
                    "required": bool(criterion.required),
                    "source_value": None if _blank(value) or not cfg.include_source_values else value,
                    "normalized_score": round(numeric_score, 6),
                    "evidence": evidence,
                    "passed": bool(not missing and numeric_score >= float(criterion.pass_score)),
                }
            )

        normalized_total = weighted_total / weight_total if weight_total > 0 else 0.0
        score = float(cfg.score_min) + normalized_total * (float(cfg.score_max) - float(cfg.score_min))
        score = round(score, 2)
        level, threshold_summary = _threshold(cfg, score)
        ratio = evidence_count / max(1, len(criteria))
        if required_missing or ratio < 0.5:
            confidence = "niska"
        elif ratio < 0.85:
            confidence = "umiarkowana"
        else:
            confidence = "wysoka"

        if required_missing:
            level = "Wymaga uzupełnienia"
            threshold_summary = "Nie wszystkie wymagane elementy rubryki mają dowody."

        strengths = strengths[: max(0, int(cfg.max_strengths))]
        improvements = improvements[: max(0, int(cfg.max_improvements))]
        summary_parts = [f"{cfg.title}: {score:.1f}/{float(cfg.score_max):g} — {level}.", threshold_summary]
        if strengths:
            summary_parts.append("Mocne strony: " + " ".join(strengths))
        if improvements:
            summary_parts.append("Do poprawy lub uzupełnienia: " + " ".join(improvements))
        summary_parts.append(f"Pewność oceny: {confidence}.")
        summary_parts.append(cfg.disclaimer)
        feedback = " ".join(part.strip() for part in summary_parts if str(part).strip())

        record = {
            "assessment_id": f"assessment_{safe_slug(subject_id, fallback=str(position))}",
            "subject_id": subject_id,
            "subject_name": subject_name,
            "preliminary_score": score,
            "score_max": float(cfg.score_max),
            "preliminary_level": level,
            "confidence": confidence,
            "evidence_count": evidence_count,
            "criteria_count": len(criteria),
            "required_missing": required_missing,
            "strengths": strengths,
            "improvements": improvements,
            "criterion_details": criterion_details,
            "preliminary_feedback": feedback,
            "review_required": bool(cfg.human_review_required),
            "assessed_at": assessed_at,
            "disclaimer": cfg.disclaimer,
        }
        structured.append(record)
        rows.append(
            {
                "assessment_id": record["assessment_id"],
                "subject_id": subject_id,
                "subject_name": subject_name,
                "preliminary_score": score,
                "score_max": float(cfg.score_max),
                "preliminary_level": level,
                "confidence": confidence,
                "evidence_count": evidence_count,
                "criteria_count": len(criteria),
                "required_missing": "; ".join(required_missing),
                "strengths": " ".join(strengths),
                "improvements": " ".join(improvements),
                "criterion_scores_json": json.dumps(
                    {
                        item["criterion_id"]: item["normalized_score"]
                        for item in criterion_details
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                "preliminary_feedback": feedback,
                "review_required": bool(cfg.human_review_required),
                "assessed_at": assessed_at,
            }
        )

    output_frame = pd.DataFrame(rows)
    average_score = round(float(output_frame["preliminary_score"].mean()), 2) if not output_frame.empty else math.nan
    payload = {
        "title": cfg.title,
        "assessment_type": "PRELIMINARY",
        "rubric_version": cfg.rubric_version,
        "score_min": float(cfg.score_min),
        "score_max": float(cfg.score_max),
        "average_score": None if math.isnan(average_score) else average_score,
        "assessment_count": len(structured),
        "publish_to_respondent": bool(cfg.publish_to_respondent),
        "human_review_required": bool(cfg.human_review_required),
        "disclaimer": cfg.disclaimer,
        "criteria": [item.model_dump(mode="python") for item in criteria],
        "assessments": structured,
        "latest": structured[-1] if structured else None,
        "generated_at": assessed_at,
    }
    return output_frame, payload


def feedback_markdown(payload: Mapping[str, Any]) -> str:
    """Render a compact report-ready text block from an assessment payload."""

    title = str(payload.get("title") or "Wstępna ocena")
    assessments = [item for item in list(payload.get("assessments") or []) if isinstance(item, Mapping)]
    lines = [f"## {title}", ""]
    if not assessments:
        lines.append("Nie wygenerowano ocen.")
    for item in assessments:
        lines.extend(
            [
                f"### {item.get('subject_name') or item.get('subject_id') or 'Rekord'}",
                "",
                str(item.get("preliminary_feedback") or ""),
                "",
            ]
        )
    disclaimer = str(payload.get("disclaimer") or "").strip()
    if disclaimer:
        lines.extend(["---", disclaimer])
    return "\n".join(lines).strip()


__all__ = [
    "evaluate_preliminary_assessment",
    "feedback_markdown",
]
