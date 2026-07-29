"""Evidence-based report quality preflight and repair presets.

The preflight does not generate narrative content.  It verifies that a report
configuration gives explicit instructions for separating facts,
interpretations, risks and recommendations, and that recommendations are tied
to evidence.  It is shared by the friendly editor, report runtime metadata and
release tests.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
from typing import Any, Mapping


@dataclass(frozen=True)
class ReportQualityIssue:
    area: str
    severity: str
    code: str
    message: str
    recommendation: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


_SECTION_INSTRUCTIONS: dict[str, str] = {
    "executive_summary": (
        "Present four clearly labelled parts: confirmed FACTS, analytical INTERPRETATIONS, "
        "material RISKS/LIMITATIONS and recommended ACTIONS. Do not merge these categories."
    ),
    "methodology": (
        "Describe only verifiable facts about connected sources, transformations, filters, features, "
        "algorithm parameters, validation metrics and limitations. Do not place recommendations here."
    ),
    "data_quality": (
        "Report record counts, missing values, duplicates, transformations and schema limitations as facts. "
        "Separate observed quality issues from interpretation of their impact."
    ),
    "key_metrics": (
        "Include only values traceable to a dataset, model, chart or artifact. Name the evidence source for "
        "each important metric and avoid unsupported conclusions."
    ),
    "visualizations": (
        "Explain what each chart encodes, its source artifact and the limits of interpretation. Colours, "
        "legends and axes must be described rather than treated as self-explanatory."
    ),
    "ai_interpretation": (
        "Mark every statement as an INTERPRETATION or HYPOTHESIS, state confidence and provide at least one "
        "alternative explanation where reasonable. Never present an interpretation as a measured fact."
    ),
    "evaluator_assessment": (
        "Assess whether the evidence is sufficient for the stated decision. Identify missing evidence, "
        "counterarguments, uncertainty and the human review still required."
    ),
    "findings": (
        "Start every finding with a confirmed FACT and cite the supporting metric, table, chart, model or "
        "artifact. Keep proposed actions out of this section."
    ),
    "risks": (
        "List data, method, preprocessing, stability, generalisation and decision-use risks. Include "
        "counterarguments to the main interpretations and explain their potential impact."
    ),
    "recommendations": (
        "Tie every RECOMMENDATION to one or more cited facts/evidence items. State the objective, expected "
        "effect, owner or next step, implementation condition and material risk."
    ),
    "follow_up_questions": (
        "Identify additional data, stability tests, comparisons, domain validation or monitoring required "
        "before a stronger conclusion or operational decision."
    ),
}

_CLUSTERING_SUFFIX: dict[str, str] = {
    "methodology": (
        " For clustering, explicitly state selected features, missing-value handling, encoding, scaling, "
        "algorithm, number of groups, random seed and the available Silhouette, Calinski-Harabasz and "
        "Davies-Bouldin metrics."
    ),
    "ai_interpretation": (
        " For clustering, describe groups as technical similarity segments, not as objective evaluations of "
        "people, products or organisations."
    ),
    "risks": (
        " For clustering, address feature choice, encoding, requested number of groups, cluster stability, "
        "small groups and the risk of assigning causal or value-laden labels."
    ),
    "recommendations": (
        " For clustering, recommend comparison of alternative group counts and stability/domain validation "
        "before operational use."
    ),
}

_REQUIRED_SECTION_KEYS = (
    "executive_summary",
    "methodology",
    "ai_interpretation",
    "findings",
    "risks",
    "recommendations",
)


def evidence_based_instruction(section_key: str, report_type: str = "general") -> str:
    base = _SECTION_INSTRUCTIONS.get(section_key, "")
    if str(report_type or "").casefold() == "clustering":
        base += _CLUSTERING_SUFFIX.get(section_key, "")
    return base.strip()


def evidence_based_sections(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return current sections with evidence-based instructions filled in."""

    report_type = str(config.get("report_type") or "general")
    sections = [deepcopy(dict(item)) for item in list(config.get("sections") or []) if isinstance(item, Mapping)]
    if not sections:
        from survey_studio.domain import DEFAULT_REPORT_SECTIONS

        sections = [item.model_dump(mode="json") for item in DEFAULT_REPORT_SECTIONS]
    for item in sections:
        key = str(item.get("key") or "")
        recommended = evidence_based_instruction(key, report_type)
        if recommended and not str(item.get("instructions") or "").strip():
            item["instructions"] = recommended
    return sections


def replace_with_evidence_based_sections(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    report_type = str(config.get("report_type") or "general")
    sections = evidence_based_sections({**dict(config), "sections": config.get("sections") or []})
    for item in sections:
        recommended = evidence_based_instruction(str(item.get("key") or ""), report_type)
        if recommended:
            item["instructions"] = recommended
    return sections


def evidence_based_evaluator(config: Mapping[str, Any]) -> dict[str, Any]:
    evaluator = deepcopy(dict(config.get("evaluator_profile") or {}))
    evaluator.setdefault("name", "Evidence-based analytical reviewer")
    evaluator.setdefault("role", "Reviewer of evidence, uncertainty and decision recommendations")
    evaluator.setdefault("perspective", "Separate measured facts from interpretation and decision advice.")
    evaluator["evidence_standard"] = "strict"
    evaluator["risk_attitude"] = evaluator.get("risk_attitude") or "balanced"
    evaluator["require_counterarguments"] = True
    evaluator["require_confidence"] = True
    evaluator["minimum_evidence_points"] = max(2, int(evaluator.get("minimum_evidence_points") or 0))
    instruction = (
        "Classify each material statement as FACT, INTERPRETATION, RISK/LIMITATION or RECOMMENDATION. "
        "A FACT must be traceable to a connected dataset, model, metric, chart or artifact. An INTERPRETATION "
        "must state confidence and, where reasonable, an alternative explanation. Every RECOMMENDATION must "
        "cite supporting evidence. Do not claim causality when the evidence only establishes association or similarity."
    )
    current = str(evaluator.get("custom_instructions") or "").strip()
    if instruction.casefold() not in current.casefold():
        evaluator["custom_instructions"] = f"{current}\n\n{instruction}".strip()
    return evaluator


def apply_report_quality_preset(
    config: Mapping[str, Any],
    *,
    replace_sections: bool = False,
) -> dict[str, Any]:
    result = deepcopy(dict(config))
    result["sections"] = (
        replace_with_evidence_based_sections(result)
        if replace_sections
        else evidence_based_sections(result)
    )
    result["evaluator_profile"] = evidence_based_evaluator(result)
    report_type = str(result.get("report_type") or "general")
    focus = str(result.get("ai_focus") or "").strip()
    common = (
        "Explicitly separate confirmed facts, interpretations, risks/limitations and recommendations. "
        "Cite the connected artifact or metric supporting each important finding and recommendation."
    )
    if report_type == "clustering":
        common += (
            " Use the grouped_dataset as the primary source, state the group column, describe all available "
            "clustering quality metrics, and do not present clusters as evaluations of people."
        )
    if common.casefold() not in focus.casefold():
        result["ai_focus"] = f"{focus}\n\n{common}".strip()
    return result


def _contains_all(text: str, words: tuple[str, ...]) -> bool:
    folded = str(text or "").casefold()
    return all(word.casefold() in folded for word in words)


def audit_report_quality(config: Mapping[str, Any]) -> dict[str, Any]:
    """Return detailed quality issues without mutating the configuration."""

    report_type = str(config.get("report_type") or "general")
    sections = {
        str(item.get("key") or ""): dict(item)
        for item in list(config.get("sections") or [])
        if isinstance(item, Mapping)
    }
    issues: list[ReportQualityIssue] = []
    for key in _REQUIRED_SECTION_KEYS:
        item = sections.get(key)
        if not item or not bool(item.get("enabled", True)):
            issues.append(
                ReportQualityIssue(
                    area=f"section:{key}", severity="ERROR", code="missing_section",
                    message=f"Required evidence-based section {key!r} is missing or disabled.",
                    recommendation="Enable the section and apply the evidence-based section preset.",
                )
            )
            continue
        instructions = str(item.get("instructions") or "").strip()
        if not instructions:
            issues.append(
                ReportQualityIssue(
                    area=f"section:{key}", severity="WARN", code="missing_instructions",
                    message=f"Section {item.get('title') or key!r} has no explicit evidence-separation instructions.",
                    recommendation=evidence_based_instruction(key, report_type),
                )
            )
    combined = " ".join(str(item.get("instructions") or "") for item in sections.values())
    for label, words in {
        "facts": ("fact",),
        "interpretations": ("interpret",),
        "risks": ("risk",),
        "recommendations": ("recommend",),
        "evidence": ("evidence",),
    }.items():
        if not _contains_all(combined, words):
            issues.append(
                ReportQualityIssue(
                    area="section_instructions", severity="WARN", code=f"missing_{label}",
                    message=f"The section instructions do not explicitly address {label}.",
                    recommendation="Apply the evidence-based section instructions and review them manually.",
                )
            )
    evaluator = dict(config.get("evaluator_profile") or {})
    if str(evaluator.get("evidence_standard") or "balanced") != "strict":
        issues.append(ReportQualityIssue(
            area="evaluator", severity="WARN", code="evidence_standard",
            message="The evaluator evidence standard is not strict.",
            recommendation="Set evidence_standard to strict for an evidence-based report.",
        ))
    if not bool(evaluator.get("require_counterarguments", False)):
        issues.append(ReportQualityIssue(
            area="evaluator", severity="WARN", code="counterarguments",
            message="Counterarguments are not required.",
            recommendation="Enable require_counterarguments.",
        ))
    if not bool(evaluator.get("require_confidence", False)):
        issues.append(ReportQualityIssue(
            area="evaluator", severity="WARN", code="confidence",
            message="Confidence assessment is not required.",
            recommendation="Enable require_confidence.",
        ))
    if int(evaluator.get("minimum_evidence_points") or 0) < 2:
        issues.append(ReportQualityIssue(
            area="evaluator", severity="WARN", code="minimum_evidence",
            message="Fewer than two evidence points are required for material conclusions.",
            recommendation="Require at least two evidence points.",
        ))
    if report_type == "clustering":
        methodology = " ".join([
            str(config.get("methodology") or ""),
            str(sections.get("methodology", {}).get("instructions") or ""),
            str(config.get("ai_focus") or ""),
        ]).casefold()
        for metric in ("silhouette", "calinski", "davies"):
            if metric not in methodology:
                issues.append(ReportQualityIssue(
                    area="clustering_methodology", severity="WARN", code=f"missing_metric_{metric}",
                    message=f"Clustering report instructions do not mention the {metric.title()} quality metric.",
                    recommendation="Apply the clustering evidence-based preset and report the metric or state why it is unavailable.",
                ))
    severity_rank = {"ERROR": 2, "WARN": 1, "INFO": 0}
    max_rank = max((severity_rank.get(item.severity, 0) for item in issues), default=0)
    score = max(0, 100 - sum(12 if item.severity == "ERROR" else 5 for item in issues))
    status = "FAIL" if max_rank >= 2 else "WARN" if issues else "PASS"
    return {
        "status": status,
        "score": score,
        "issue_count": len(issues),
        "issues": [item.to_dict() for item in issues],
        "checked_sections": list(_REQUIRED_SECTION_KEYS),
        "report_type": report_type,
    }


__all__ = [
    "ReportQualityIssue",
    "apply_report_quality_preset",
    "audit_report_quality",
    "evidence_based_evaluator",
    "evidence_based_instruction",
    "evidence_based_sections",
    "replace_with_evidence_based_sections",
]
