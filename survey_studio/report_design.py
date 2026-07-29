from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import pandas as pd

from core.schema_mapping_registry import SchemaMappingRegistry
from core.value_mapping_registry import ValueMappingRegistry

from .domain import (
    ChartSpec,
    EvaluatorProfile,
    NarrativePlan,
    ReportColumnContract,
    ReportSourceContract,
    ReportTemplate,
    ReportTextBlock,
    ReportTextContent,
)
from .storage import utc_now

_TOKEN_PATTERN = re.compile(r"{{\s*(?:column|field)\s*:\s*([^}]+?)\s*}}", re.IGNORECASE)


def normalized_name(value: str) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(char for char in text if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", "", text.casefold())


def type_family(value: Any) -> str:
    text = str(value or "").casefold()
    try:
        dtype = pd.api.types.pandas_dtype(value)
    except Exception:
        dtype = None
    if dtype is not None:
        if pd.api.types.is_bool_dtype(dtype):
            return "boolean"
        if pd.api.types.is_numeric_dtype(dtype):
            return "numeric"
        if pd.api.types.is_datetime64_any_dtype(dtype):
            return "datetime"
        if pd.api.types.is_string_dtype(dtype) or pd.api.types.is_object_dtype(dtype):
            return "text"
    if any(token in text for token in ("bool", "binary")):
        return "boolean"
    if any(token in text for token in ("int", "float", "decimal", "number", "numeric")):
        return "numeric"
    if any(token in text for token in ("date", "time")):
        return "datetime"
    if text:
        return "text"
    return "unknown"


def compatible_type(expected: str, actual: str) -> bool:
    if expected in {"", "unknown"} or actual in {"", "unknown"}:
        return True
    if expected == actual:
        return True
    return {expected, actual} <= {"boolean", "numeric"}


def split_lines(value: str | Iterable[Any]) -> list[str]:
    if isinstance(value, str):
        # The report editor explicitly describes these fields as "one per
        # line".  A semicolon can be a meaningful part of a conclusion, so it
        # must not silently split one sentence into two list items.
        items = value.replace("\r", "").split("\n")
    else:
        items = list(value)
    return [str(item).strip() for item in items if str(item).strip()]


def content_from_narrative(
    narrative: NarrativePlan | Mapping[str, Any] | None,
    *,
    defaults: ReportTextContent | Mapping[str, Any] | None = None,
) -> ReportTextContent:
    plan = narrative if isinstance(narrative, NarrativePlan) else NarrativePlan.model_validate(narrative or {})
    base = defaults if isinstance(defaults, ReportTextContent) else ReportTextContent.model_validate(defaults or {})
    result = base.model_copy(deep=True)
    if plan.executive_summary:
        result.executive_summary = plan.executive_summary
    if plan.interpretation:
        result.interpretation = plan.interpretation
    if plan.evaluator_assessment:
        result.evaluator_assessment = plan.evaluator_assessment
    if plan.findings:
        result.findings = list(plan.findings)
    if plan.evidence:
        result.evidence = list(plan.evidence)
    if plan.risks:
        result.risks = list(plan.risks)
    if plan.recommendations:
        result.recommendations = list(plan.recommendations)
    if plan.caveats:
        result.caveats = list(plan.caveats)
    if plan.follow_up_questions:
        result.follow_up_questions = list(plan.follow_up_questions)
    return result


def narrative_from_content(content: ReportTextContent | Mapping[str, Any]) -> NarrativePlan:
    current = content if isinstance(content, ReportTextContent) else ReportTextContent.model_validate(content)
    return NarrativePlan(
        executive_summary=current.executive_summary,
        interpretation=current.interpretation,
        evaluator_assessment=current.evaluator_assessment,
        findings=list(current.findings),
        evidence=list(current.evidence),
        risks=list(current.risks),
        recommendations=list(current.recommendations),
        caveats=list(current.caveats),
        follow_up_questions=list(current.follow_up_questions),
    )


def _selection_tree(definition: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(definition, Mapping):
        return None
    for key in ("tree", "condition_tree"):
        candidate = definition.get(key)
        if isinstance(candidate, dict):
            return candidate
    nested = definition.get("definition")
    if isinstance(nested, Mapping):
        return _selection_tree(nested)
    return None


def fields_from_tree(tree: Mapping[str, Any] | None) -> set[str]:
    fields: set[str] = set()

    def walk(node: Any) -> None:
        if not isinstance(node, Mapping):
            return
        if str(node.get("type") or "") == "rule":
            properties = node.get("properties") if isinstance(node.get("properties"), Mapping) else {}
            field_name = str(properties.get("field") or "").strip()
            if field_name:
                fields.add(field_name)
        children = node.get("children1")
        if isinstance(children, Mapping):
            for child in children.values():
                walk(child)
        elif isinstance(children, list):
            for child in children:
                walk(child)

    walk(tree)
    return fields


def fields_from_filter_group(group: Mapping[str, Any] | None) -> set[str]:
    fields: set[str] = set()
    if not isinstance(group, Mapping):
        return fields
    for condition in group.get("conditions", []) or []:
        if isinstance(condition, Mapping) and str(condition.get("column") or "").strip():
            fields.add(str(condition["column"]).strip())
    for nested in group.get("groups", []) or []:
        fields.update(fields_from_filter_group(nested if isinstance(nested, Mapping) else None))
    return fields


def fields_from_text(content: ReportTextContent | Mapping[str, Any] | None) -> set[str]:
    if content is None:
        return set()
    payload = content.model_dump(mode="json") if isinstance(content, ReportTextContent) else dict(content)
    texts: list[str] = []
    for value in payload.values():
        if isinstance(value, str):
            texts.append(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    texts.append(item)
                elif isinstance(item, Mapping):
                    texts.extend(str(part) for part in item.values() if isinstance(part, str))
    return {match.group(1).strip() for text in texts for match in _TOKEN_PATTERN.finditer(text)}


def required_fields(
    *,
    chart_specs: Iterable[ChartSpec] = (),
    selection_definition: Mapping[str, Any] | None = None,
    text_content: ReportTextContent | Mapping[str, Any] | None = None,
) -> dict[str, list[str]]:
    usage: dict[str, list[str]] = {}

    def add(column: str | None, reason: str) -> None:
        name = str(column or "").strip()
        if name:
            usage.setdefault(name, []).append(reason)

    for spec in chart_specs:
        add(spec.x, f"chart:{spec.chart_id}:x")
        add(spec.y, f"chart:{spec.chart_id}:y")
        add(spec.color, f"chart:{spec.chart_id}:color")
    tree = _selection_tree(selection_definition)
    for field_name in fields_from_tree(tree):
        add(field_name, "filter:tree")
    if isinstance(selection_definition, Mapping):
        group = selection_definition.get("filter")
        if isinstance(group, Mapping):
            for field_name in fields_from_filter_group(group):
                add(field_name, "filter:legacy")
    for field_name in fields_from_text(text_content):
        add(field_name, "text:token")
    return usage


def _select_schema_mapping(analysis_dir: Path, dataset_id: str, source_id: str) -> dict[str, Any] | None:
    return SchemaMappingRegistry(analysis_dir).resolve_mapping(dataset_id, source_id or None)


def _select_value_mapping(analysis_dir: Path, dataset_id: str, source_id: str) -> dict[str, Any] | None:
    return ValueMappingRegistry(analysis_dir).resolve_mapping(dataset_id, source_id or None)


def _schema_alias_index(mapping: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Index one schema row by raw, display and semantic names.

    Runtime datasets now expose logical display names.  Report contracts still
    need the original raw name to attach aliases and value-mapping rules, so a
    raw-only lookup would incorrectly treat a mapped column as unrelated.
    """

    output: dict[str, dict[str, Any]] = {}
    for item in (mapping or {}).get("columns", []) or []:
        if not isinstance(item, Mapping):
            continue
        row = dict(item)
        for candidate in (row.get("raw_name"), row.get("display_label"), row.get("semantic_name")):
            name = str(candidate or "").strip()
            if name:
                output.setdefault(name, row)
                output.setdefault(name.casefold(), row)
    return output


def _schema_row(index: Mapping[str, dict[str, Any]], name: str) -> dict[str, Any]:
    return dict(index.get(name) or index.get(name.casefold()) or {})


def build_source_contract(
    analysis_dir: str | Path,
    *,
    dataset_id: str,
    dataset_label: str,
    frame: pd.DataFrame,
    metadata: Mapping[str, Any] | None = None,
    chart_specs: Iterable[ChartSpec] = (),
    selection_definition: Mapping[str, Any] | None = None,
    text_content: ReportTextContent | Mapping[str, Any] | None = None,
    value_mappings_applied: bool = False,
) -> ReportSourceContract:
    analysis = Path(analysis_dir).resolve()
    metadata = dict(metadata or {})
    source_id = str(metadata.get("source_id") or "")
    schema_mapping = _select_schema_mapping(analysis, dataset_id, source_id)
    value_mapping = _select_value_mapping(analysis, dataset_id, source_id)
    schema_index = _schema_alias_index(schema_mapping)
    # A report contract stores mappings which were actually used to construct
    # the report, not every mapping that happened to be active in the project.
    # Otherwise reopening a template could silently change raw response codes.
    value_by_column = (
        dict((value_mapping or {}).get("column_mappings") or {})
        if value_mappings_applied
        else {}
    )
    question_labels = metadata.get("question_labels") if isinstance(metadata.get("question_labels"), Mapping) else {}
    usage = required_fields(
        chart_specs=chart_specs,
        selection_definition=selection_definition,
        text_content=text_content,
    )
    columns: list[ReportColumnContract] = []
    for raw_column in frame.columns:
        name = str(raw_column)
        schema_row = _schema_row(schema_index, name)
        aliases = {
            name,
            str(schema_row.get("raw_name") or "").strip(),
            str(schema_row.get("display_label") or "").strip(),
            str(schema_row.get("semantic_name") or "").strip(),
            str(question_labels.get(name) or question_labels.get(schema_row.get("raw_name")) or "").strip(),
        }
        series = frame[raw_column]
        expected_values: list[str] = []
        unique_count = int(series.nunique(dropna=True))
        family = type_family(series.dtype)
        if unique_count and (
            (family in {"text", "boolean"} and unique_count <= 80)
            or (family == "numeric" and unique_count <= 20)
        ):
            expected_values = [str(value) for value in series.dropna().value_counts().head(40).index.tolist()]
        raw_name = str(schema_row.get("raw_name") or name)
        rules = value_by_column.get(raw_name, value_by_column.get(name, [])) or []
        columns.append(
            ReportColumnContract(
                source_column=name,
                display_label=str(schema_row.get("display_label") or question_labels.get(name) or name),
                semantic_name=str(schema_row.get("semantic_name") or ""),
                dtype=str(series.dtype),
                type_family=family,
                required=name in usage,
                used_by=usage.get(name, []),
                aliases=sorted(alias for alias in aliases if alias),
                expected_values=expected_values,
                value_mapping_name=str((value_mapping or {}).get("mapping_name") or "") if rules else "",
                value_mapping_rules=[dict(rule) for rule in rules if isinstance(rule, Mapping)],
            )
        )

    # A reusable report can refer to a field which is already missing from the
    # source used while saving it (for example, a hand-edited chart or a text
    # token).  Keeping that dependency in the contract is essential: otherwise
    # it disappears and future source changes appear deceptively compatible.
    existing_columns = {column.source_column for column in columns}
    for missing_name in sorted(set(usage) - existing_columns, key=str.casefold):
        columns.append(
            ReportColumnContract(
                source_column=missing_name,
                display_label=missing_name,
                semantic_name="",
                dtype="unknown",
                type_family="unknown",
                required=True,
                used_by=list(usage.get(missing_name, [])),
                aliases=[missing_name],
            )
        )
    fingerprint_payload = [
        {
            "name": column.source_column,
            "dtype": column.dtype,
            "aliases": column.aliases,
        }
        for column in columns
    ]
    fingerprint = hashlib.sha256(
        json.dumps(fingerprint_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return ReportSourceContract(
        dataset_id=dataset_id,
        dataset_label=dataset_label,
        source_id=source_id,
        schema_fingerprint=fingerprint,
        schema_mapping_id=str((schema_mapping or {}).get("mapping_id") or ""),
        schema_mapping_name=str((schema_mapping or {}).get("mapping_name") or ""),
        value_mapping_id=str((value_mapping or {}).get("mapping_id") or "") if value_mappings_applied else "",
        value_mapping_name=str((value_mapping or {}).get("mapping_name") or "") if value_mappings_applied else "",
        value_mappings_applied=bool(value_mappings_applied),
        columns=columns,
    )


@dataclass(slots=True)
class BindingSuggestion:
    source_column: str
    target_column: str = ""
    score: float = 0.0
    method: str = "unresolved"
    required: bool = False
    expected_type: str = "unknown"
    actual_type: str = "unknown"
    used_by: list[str] = field(default_factory=list)
    alternatives: list[str] = field(default_factory=list)

    @property
    def compatible(self) -> bool:
        return bool(self.target_column) and compatible_type(self.expected_type, self.actual_type)

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_column": self.source_column,
            "target_column": self.target_column,
            "score": round(self.score, 3),
            "method": self.method,
            "required": self.required,
            "expected_type": self.expected_type,
            "actual_type": self.actual_type,
            "used_by": ", ".join(self.used_by),
            "alternatives": ", ".join(self.alternatives),
        }


@dataclass(slots=True)
class CompatibilityIssue:
    severity: str
    code: str
    subject: str
    message: str
    expected: str = ""
    actual: str = ""
    suggestion: str = ""
    blocking: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "code": self.code,
            "subject": self.subject,
            "message": self.message,
            "expected": self.expected,
            "actual": self.actual,
            "suggestion": self.suggestion,
            "blocking": self.blocking,
        }


@dataclass(slots=True)
class CompatibilityResult:
    source_dataset_id: str
    target_dataset_id: str
    bindings: dict[str, str]
    suggestions: list[BindingSuggestion]
    issues: list[CompatibilityIssue]
    target_schema_mapping: dict[str, Any] | None = None
    target_value_mapping: dict[str, Any] | None = None

    @property
    def ready(self) -> bool:
        return not any(issue.blocking for issue in self.issues)

    @property
    def errors(self) -> list[CompatibilityIssue]:
        return [issue for issue in self.issues if issue.severity == "error"]

    @property
    def warnings(self) -> list[CompatibilityIssue]:
        return [issue for issue in self.issues if issue.severity == "warning"]

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_dataset_id": self.source_dataset_id,
            "target_dataset_id": self.target_dataset_id,
            "ready": self.ready,
            "bindings": dict(self.bindings),
            "suggestions": [item.as_dict() for item in self.suggestions],
            "issues": [item.as_dict() for item in self.issues],
        }


def _target_descriptors(
    analysis_dir: Path,
    dataset_id: str,
    frame: pd.DataFrame,
    metadata: Mapping[str, Any] | None,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any] | None, dict[str, Any] | None]:
    metadata = dict(metadata or {})
    source_id = str(metadata.get("source_id") or "")
    schema_mapping = _select_schema_mapping(analysis_dir, dataset_id, source_id)
    value_mapping = _select_value_mapping(analysis_dir, dataset_id, source_id)
    schema_index = _schema_alias_index(schema_mapping)
    question_labels = metadata.get("question_labels") if isinstance(metadata.get("question_labels"), Mapping) else {}
    descriptors: dict[str, dict[str, Any]] = {}
    for column in frame.columns:
        name = str(column)
        schema_row = _schema_row(schema_index, name)
        aliases = {
            name,
            str(schema_row.get("raw_name") or "").strip(),
            str(schema_row.get("display_label") or "").strip(),
            str(schema_row.get("semantic_name") or "").strip(),
            str(question_labels.get(name) or question_labels.get(schema_row.get("raw_name")) or "").strip(),
        }
        descriptors[name] = {
            "name": name,
            "dtype": str(frame[column].dtype),
            "type_family": type_family(frame[column].dtype),
            "aliases": sorted(alias for alias in aliases if alias),
            "values": {str(value) for value in frame[column].dropna().value_counts().head(100).index.tolist()},
        }
    return descriptors, schema_mapping, value_mapping


def _candidate_score(source: ReportColumnContract, target: Mapping[str, Any]) -> tuple[float, str]:
    source_aliases = [source.source_column, source.display_label, source.semantic_name, *source.aliases]
    target_aliases = [str(target.get("name") or ""), *[str(item) for item in target.get("aliases", [])]]
    source_clean = [item for item in source_aliases if str(item).strip()]
    target_clean = [item for item in target_aliases if str(item).strip()]
    if source.source_column == target.get("name"):
        score, method = 1.0, "exact"
    elif source.source_column.casefold() == str(target.get("name") or "").casefold():
        score, method = 0.985, "case-insensitive"
    elif normalized_name(source.source_column) == normalized_name(str(target.get("name") or "")):
        score, method = 0.96, "normalized-name"
    else:
        source_norm = {normalized_name(item) for item in source_clean if normalized_name(item)}
        target_norm = {normalized_name(item) for item in target_clean if normalized_name(item)}
        if source_norm & target_norm:
            score, method = 0.93, "schema-alias"
        else:
            ratio = max(
                (
                    SequenceMatcher(None, normalized_name(left), normalized_name(right)).ratio()
                    for left in source_clean
                    for right in target_clean
                    if normalized_name(left) and normalized_name(right)
                ),
                default=0.0,
            )
            score, method = ratio * 0.9, "fuzzy"
    if compatible_type(source.type_family, str(target.get("type_family") or "unknown")):
        score += 0.035
    else:
        score -= 0.2
    return max(0.0, min(score, 1.0)), method


def analyze_template_compatibility(
    analysis_dir: str | Path,
    *,
    template: ReportTemplate,
    target_dataset_id: str,
    target_frame: pd.DataFrame,
    target_metadata: Mapping[str, Any] | None = None,
    manual_bindings: Mapping[str, str] | None = None,
) -> CompatibilityResult:
    contract = template.source_contract
    if contract is None:
        return CompatibilityResult(
            source_dataset_id="",
            target_dataset_id=target_dataset_id,
            bindings={},
            suggestions=[],
            issues=[
                CompatibilityIssue(
                    severity="info",
                    code="legacy_template",
                    subject=template.name,
                    message="Szablon nie zawiera kontraktu źródła. Zostanie powiązany z bieżącym datasetem podczas zapisu.",
                )
            ],
        )
    descriptors, schema_mapping, value_mapping = _target_descriptors(
        Path(analysis_dir).resolve(), target_dataset_id, target_frame, target_metadata
    )
    manual = {str(key): str(value) for key, value in (manual_bindings or {}).items()}
    suggestions: list[BindingSuggestion] = []
    bindings: dict[str, str] = {}
    issues: list[CompatibilityIssue] = []
    if contract.dataset_id and contract.dataset_id != target_dataset_id:
        issues.append(
            CompatibilityIssue(
                severity="info",
                code="source_changed",
                subject=template.name,
                message="Wybrano inne źródło niż zapisane w szablonie; przeprowadzono dopasowanie kolumn i mapowań.",
                expected=contract.dataset_label or contract.dataset_id,
                actual=str((target_metadata or {}).get("display_name") or target_dataset_id),
            )
        )
    used_targets: set[str] = set()
    # Bind fields used by filters, charts and text before optional columns so a
    # weak optional match cannot consume the only sensible required target.
    ordered_columns = sorted(
        contract.columns,
        key=lambda item: (not item.required, -len(item.used_by), item.source_column.casefold()),
    )
    for source in ordered_columns:
        manual_explicit = source.source_column in manual
        requested = manual.get(source.source_column, "").strip() if manual_explicit else ""
        chosen = requested
        method = "manual" if requested else ("manual-unmapped" if manual_explicit else "")
        score = 1.0 if requested and requested in descriptors else 0.0
        alternatives: list[str] = []
        if manual_explicit and requested and requested not in descriptors:
            issues.append(
                CompatibilityIssue(
                    severity="error" if source.required else "warning",
                    code="invalid_manual_target",
                    subject=source.source_column,
                    message="Ręcznie wskazana kolumna docelowa nie istnieje w wybranym źródle.",
                    expected=source.display_label or source.source_column,
                    actual=requested,
                    suggestion="Wybierz kolumnę z listy dostępnych pól albo pozostaw pole nieprzypisane.",
                    blocking=source.required,
                )
            )
            chosen = ""
            method = "invalid-manual"
        if not manual_explicit:
            ranked = sorted(
                (
                    (_candidate_score(source, target), name)
                    for name, target in descriptors.items()
                    if name not in used_targets
                ),
                key=lambda item: (item[0][0], item[1]),
                reverse=True,
            )
            alternatives = [name for (_, name) in ranked[:4]]
            if ranked:
                (score, method), chosen = ranked[0]
                second_score = ranked[1][0][0] if len(ranked) > 1 else 0.0
                threshold = 0.68 if source.required else 0.82
                if score < threshold or (source.required and score - second_score < 0.035 and score < 0.96):
                    chosen = ""
                    method = "ambiguous" if score >= threshold else "unresolved"
        actual_type = descriptors.get(chosen, {}).get("type_family", "unknown") if chosen else "unknown"
        suggestion = BindingSuggestion(
            source_column=source.source_column,
            target_column=chosen,
            score=score,
            method=method or "unresolved",
            required=source.required,
            expected_type=source.type_family,
            actual_type=str(actual_type),
            used_by=list(source.used_by),
            alternatives=alternatives,
        )
        suggestions.append(suggestion)
        if chosen:
            if chosen in used_targets:
                issues.append(
                    CompatibilityIssue(
                        severity="error" if source.required else "warning",
                        code="duplicate_target_binding",
                        subject=source.source_column,
                        message="Ta sama kolumna docelowa została przypisana do więcej niż jednego pola wzorca.",
                        expected=source.source_column,
                        actual=chosen,
                        suggestion="Wybierz osobną kolumnę docelową albo świadomie zmień elementy raportu korzystające z tego pola.",
                        blocking=source.required,
                    )
                )
            bindings[source.source_column] = chosen
            used_targets.add(chosen)
        if source.required and not chosen:
            issues.append(
                CompatibilityIssue(
                    severity="error",
                    code="missing_required_column",
                    subject=source.source_column,
                    message="Nie udało się jednoznacznie dopasować kolumny wymaganej przez szablon.",
                    expected=f"{source.display_label or source.source_column} ({source.type_family})",
                    actual="brak dopasowania",
                    suggestion="Wybierz kolumnę ręcznie w tabeli mapowania.",
                    blocking=True,
                )
            )
        elif chosen and not compatible_type(source.type_family, str(actual_type)):
            issues.append(
                CompatibilityIssue(
                    severity="error" if source.required else "warning",
                    code="type_mismatch",
                    subject=source.source_column,
                    message="Typ kolumny docelowej może nie obsłużyć operacji zapisanych w szablonie.",
                    expected=source.type_family,
                    actual=f"{chosen}: {actual_type}",
                    suggestion="Wybierz inną kolumnę albo zmień wykres/warunek po wczytaniu wzorca.",
                    blocking=source.required,
                )
            )
        elif chosen and source.expected_values:
            target_values = descriptors.get(chosen, {}).get("values", set())
            expected_values = set(source.expected_values)
            missing_values = sorted(expected_values - set(target_values))
            if expected_values and len(missing_values) / len(expected_values) >= 0.5:
                issues.append(
                    CompatibilityIssue(
                        severity="warning",
                        code="value_domain_drift",
                        subject=source.source_column,
                        message="Zakres wartości w nowym źródle istotnie różni się od źródła wzorcowego.",
                        expected=", ".join(sorted(expected_values)[:8]),
                        actual=", ".join(sorted(target_values)[:8]),
                        suggestion="Sprawdź mapowanie wartości oraz filtry kategorii.",
                    )
                )
        if chosen and source.value_mapping_rules:
            target_maps = dict((value_mapping or {}).get("column_mappings") or {})
            if not target_maps.get(chosen):
                issues.append(
                    CompatibilityIssue(
                        severity="warning",
                        code="value_mapping_missing",
                        subject=source.source_column,
                        message="Szablon korzystał z mapowania wartości, a nowe źródło nie ma mapowania dla dopasowanej kolumny.",
                        expected=source.value_mapping_name or "mapowanie zapisane w szablonie",
                        actual="brak",
                        suggestion="Możesz zastosować mapowanie zapisane w szablonie albo utworzyć mapowanie dla nowego źródła.",
                    )
                )
    if contract.schema_mapping_name:
        target_name = str((schema_mapping or {}).get("mapping_name") or "")
        if not target_name:
            issues.append(
                CompatibilityIssue(
                    severity="warning",
                    code="schema_mapping_missing",
                    subject="Schema mapping",
                    message="Nowe źródło nie ma zapisanego mapowania schematu.",
                    expected=contract.schema_mapping_name,
                    actual="brak",
                    suggestion="Potwierdź mapowanie kolumn w raporcie lub zapisz Schema mapping dla źródła.",
                )
            )
        elif target_name != contract.schema_mapping_name:
            issues.append(
                CompatibilityIssue(
                    severity="info",
                    code="schema_mapping_changed",
                    subject="Schema mapping",
                    message="Używane jest inne mapowanie schematu niż w źródle wzorcowym.",
                    expected=contract.schema_mapping_name,
                    actual=target_name,
                )
            )
    if contract.value_mapping_name:
        target_name = str((value_mapping or {}).get("mapping_name") or "")
        if not target_name:
            issues.append(
                CompatibilityIssue(
                    severity="warning",
                    code="value_mapping_missing_global",
                    subject="Value mapping",
                    message="Nowe źródło nie ma zapisanego mapowania wartości używanego przez wzorzec.",
                    expected=contract.value_mapping_name,
                    actual="brak",
                    suggestion="Zastosuj reguły zapisane w szablonie albo utwórz Value mapping dla nowego źródła.",
                )
            )
        elif target_name != contract.value_mapping_name:
            issues.append(
                CompatibilityIssue(
                    severity="info",
                    code="value_mapping_changed",
                    subject="Value mapping",
                    message="Używane jest inne mapowanie wartości niż zapisane w szablonie.",
                    expected=contract.value_mapping_name,
                    actual=target_name,
                )
            )
    return CompatibilityResult(
        source_dataset_id=contract.dataset_id,
        target_dataset_id=target_dataset_id,
        bindings=bindings,
        suggestions=suggestions,
        issues=issues,
        target_schema_mapping=schema_mapping,
        target_value_mapping=value_mapping,
    )


def rename_tree_fields(tree: Mapping[str, Any], bindings: Mapping[str, str]) -> dict[str, Any]:
    result = deepcopy(dict(tree))

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        if str(node.get("type") or "") == "rule":
            properties = node.get("properties")
            if isinstance(properties, dict):
                source = str(properties.get("field") or "")
                if source in bindings and bindings[source]:
                    properties["field"] = bindings[source]
        children = node.get("children1")
        if isinstance(children, dict):
            for child in children.values():
                walk(child)
        elif isinstance(children, list):
            for child in children:
                walk(child)

    walk(result)
    return result


def _rename_filter_group(group: Mapping[str, Any], bindings: Mapping[str, str]) -> dict[str, Any]:
    result = deepcopy(dict(group))
    for condition in result.get("conditions", []) or []:
        if isinstance(condition, dict):
            source = str(condition.get("column") or "")
            if source in bindings and bindings[source]:
                condition["column"] = bindings[source]
    result["groups"] = [
        _rename_filter_group(item, bindings) if isinstance(item, Mapping) else item
        for item in result.get("groups", []) or []
    ]
    return result


def adapt_selection_definition(
    definition: Mapping[str, Any] | None,
    bindings: Mapping[str, str],
) -> dict[str, Any]:
    result = deepcopy(dict(definition or {}))
    for key in ("tree", "condition_tree"):
        if isinstance(result.get(key), Mapping):
            result[key] = rename_tree_fields(result[key], bindings)
    if isinstance(result.get("filter"), Mapping):
        result["filter"] = _rename_filter_group(result["filter"], bindings)
    nested = result.get("definition")
    if isinstance(nested, Mapping):
        result["definition"] = adapt_selection_definition(nested, bindings)
    tree = _selection_tree(result)
    if tree:
        try:
            from .condition_tree import tree_to_natural, tree_to_select, tree_to_sql

            result["where"] = tree_to_sql(tree)
            result["sql"] = tree_to_select(tree)
            result["natural_language"] = tree_to_natural(tree)
        except Exception:
            pass
    return result


def adapt_chart_specs(chart_specs: Iterable[ChartSpec], bindings: Mapping[str, str]) -> list[ChartSpec]:
    output: list[ChartSpec] = []
    for source in chart_specs:
        spec = source.model_copy(deep=True)
        if spec.x in bindings and bindings.get(str(spec.x)):
            spec.x = bindings[str(spec.x)]
        if spec.y in bindings and bindings.get(str(spec.y)):
            spec.y = bindings[str(spec.y)]
        if spec.color in bindings and bindings.get(str(spec.color)):
            spec.color = bindings[str(spec.color)]
        output.append(spec)
    return output


def adapt_text_tokens(value: str, bindings: Mapping[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        source = match.group(1).strip()
        return "{{column:" + str(bindings.get(source) or source) + "}}"

    return _TOKEN_PATTERN.sub(replace, str(value or ""))


def adapt_text_content(
    content: ReportTextContent | Mapping[str, Any],
    bindings: Mapping[str, str],
) -> ReportTextContent:
    result = content if isinstance(content, ReportTextContent) else ReportTextContent.model_validate(content)
    result = result.model_copy(deep=True)
    for field_name in (
        "executive_summary",
        "methodology",
        "data_quality",
        "key_metrics",
        "visualizations",
        "interpretation",
        "evaluator_assessment",
        "footer",
    ):
        setattr(result, field_name, adapt_text_tokens(getattr(result, field_name), bindings))
    for field_name in ("findings", "evidence", "risks", "recommendations", "caveats", "follow_up_questions"):
        setattr(result, field_name, [adapt_text_tokens(item, bindings) for item in getattr(result, field_name)])
    adapted_blocks: list[ReportTextBlock] = []
    for block in result.custom_blocks:
        payload = block.model_dump(mode="json")
        payload["title"] = adapt_text_tokens(block.title, bindings)
        payload["content"] = adapt_text_tokens(block.content, bindings)
        adapted_blocks.append(ReportTextBlock.model_validate(payload))
    result.custom_blocks = adapted_blocks
    return result


def apply_template_value_mappings(
    frame: pd.DataFrame,
    contract: ReportSourceContract | None,
    bindings: Mapping[str, str],
) -> tuple[pd.DataFrame, list[str]]:
    if contract is None:
        return frame.copy(), []
    output = frame.copy()
    messages: list[str] = []
    for column in contract.columns:
        target = str(bindings.get(column.source_column) or "")
        if not target or target not in output.columns or not column.value_mapping_rules:
            continue
        replacements = {
            str(rule.get("from")): rule.get("to")
            for rule in column.value_mapping_rules
            if str(rule.get("from") or "") and rule.get("to") not in {None, ""}
        }
        if not replacements:
            continue
        original = output[target]
        def map_value(value: Any, current: dict[str, Any] = replacements) -> Any:
            return current.get(str(value), value) if not pd.isna(value) else value

        mapped = original.map(map_value)
        changed = int((mapped.astype(str) != original.astype(str)).sum())
        output[target] = mapped
        messages.append(f"{column.source_column} → {target}: zastosowano {changed} zamian wartości.")
    return output, messages


def resolve_text_tokens(value: str, bindings: Mapping[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        source = match.group(1).strip()
        return str(bindings.get(source) or source)

    return _TOKEN_PATTERN.sub(replace, str(value or ""))


def resolve_content_tokens(content: ReportTextContent, bindings: Mapping[str, str]) -> ReportTextContent:
    result = content.model_copy(deep=True)
    for field_name in (
        "executive_summary",
        "methodology",
        "data_quality",
        "key_metrics",
        "visualizations",
        "interpretation",
        "evaluator_assessment",
        "footer",
    ):
        setattr(result, field_name, resolve_text_tokens(getattr(result, field_name), bindings))
    for field_name in ("findings", "evidence", "risks", "recommendations", "caveats", "follow_up_questions"):
        setattr(result, field_name, [resolve_text_tokens(item, bindings) for item in getattr(result, field_name)])
    for block in result.custom_blocks:
        block.title = resolve_text_tokens(block.title, bindings)
        block.content = resolve_text_tokens(block.content, bindings)
    return result


def capture_report_template(
    analysis_dir: str | Path,
    *,
    template: ReportTemplate,
    dataset_id: str,
    dataset_label: str,
    frame: pd.DataFrame,
    metadata: Mapping[str, Any] | None,
    chart_specs: Iterable[ChartSpec],
    selection_definition: Mapping[str, Any] | None,
    filter_description: str,
    text_content: ReportTextContent,
    evaluator_profile: EvaluatorProfile | None,
    title: str,
    description: str,
    inherited_source_contract: ReportSourceContract | None = None,
    source_bindings: Mapping[str, str] | None = None,
    preserve_inherited_value_mappings: bool = False,
    value_mappings_applied: bool = False,
) -> ReportTemplate:
    result = template.model_copy(deep=True)
    result.format_version = max(2, int(result.format_version or 0))
    result.default_title = title
    result.default_description = description
    result.chart_specs = [spec.model_copy(deep=True) for spec in chart_specs]
    result.selection_definition = deepcopy(dict(selection_definition or {}))
    result.filter_description = filter_description
    result.text_defaults = text_content.model_copy(deep=True)
    result.evaluator_profile_id = evaluator_profile.evaluator_id if evaluator_profile else None
    result.evaluator_profile_snapshot = evaluator_profile.model_dump(mode="json") if evaluator_profile else {}
    target_contract = build_source_contract(
        analysis_dir,
        dataset_id=dataset_id,
        dataset_label=dataset_label,
        frame=frame,
        metadata=metadata,
        chart_specs=result.chart_specs,
        selection_definition=result.selection_definition,
        text_content=result.text_defaults,
        # When mappings are inherited from a source template, first capture the
        # raw target contract and then overlay the exact rules used for this
        # report.  A different mapping registered for the target dataset must
        # not silently replace the inherited rules.
        value_mappings_applied=bool(value_mappings_applied and not preserve_inherited_value_mappings),
    )
    if preserve_inherited_value_mappings and inherited_source_contract is not None:
        bindings = {str(key): str(value) for key, value in (source_bindings or {}).items()}
        target_by_name = {column.source_column: column for column in target_contract.columns}
        inherited_any = False
        for inherited_column in inherited_source_contract.columns:
            target_name = str(bindings.get(inherited_column.source_column) or inherited_column.source_column)
            target_column = target_by_name.get(target_name)
            if target_column is None or not inherited_column.value_mapping_rules:
                continue
            target_column.value_mapping_rules = deepcopy(inherited_column.value_mapping_rules)
            target_column.value_mapping_name = (
                inherited_column.value_mapping_name
                or inherited_source_contract.value_mapping_name
            )
            inherited_any = True
        if inherited_any:
            target_contract.value_mapping_id = ""
            target_contract.value_mapping_name = inherited_source_contract.value_mapping_name
            target_contract.value_mappings_applied = True
    result.source_contract = target_contract
    result.updated_at = utc_now()
    return result
