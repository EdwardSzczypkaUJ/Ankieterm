from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import pandas as pd

from .domain import Question, QuestionType, Survey

QUESTION_EDITOR_COLUMNS: tuple[str, ...] = (
    "question_id",
    "label",
    "question_type",
    "required",
    "active",
    "options",
    "min_value",
    "max_value",
    "step",
    "help_text",
    "order",
)

CHOICE_QUESTION_TYPES = {
    QuestionType.SINGLE_CHOICE.value,
    QuestionType.MULTIPLE_CHOICE.value,
}
NUMERIC_QUESTION_TYPES = {
    QuestionType.NUMBER.value,
    QuestionType.RATING.value,
}

# The labels are i18n keys.  The UI translates them when a template is inserted.
QUESTION_TEMPLATES: dict[str, dict[str, Any]] = {
    "text": {
        "name": "Short text question",
        "label": "",
        "question_type": QuestionType.TEXT.value,
    },
    "textarea": {
        "name": "Long text question",
        "label": "",
        "question_type": QuestionType.TEXTAREA.value,
    },
    "number": {
        "name": "Number question",
        "label": "",
        "question_type": QuestionType.NUMBER.value,
        "step": 1,
    },
    "single_choice": {
        "name": "Single-choice question",
        "label": "",
        "question_type": QuestionType.SINGLE_CHOICE.value,
        "options": "Option 1 | Option 2",
    },
    "multiple_choice": {
        "name": "Multiple-choice question",
        "label": "",
        "question_type": QuestionType.MULTIPLE_CHOICE.value,
        "options": "Option 1 | Option 2",
    },
    "boolean": {
        "name": "Yes / no question",
        "label": "",
        "question_type": QuestionType.BOOLEAN.value,
    },
    "date": {
        "name": "Date question",
        "label": "",
        "question_type": QuestionType.DATE.value,
    },
    "rating": {
        "name": "Rating 1–5",
        "label": "How do you rate this?",
        "question_type": QuestionType.RATING.value,
        "min_value": 1,
        "max_value": 5,
        "step": 1,
    },
    "nps": {
        "name": "NPS 0–10",
        "label": "How likely are you to recommend us?",
        "question_type": QuestionType.RATING.value,
        "required": True,
        "min_value": 0,
        "max_value": 10,
        "step": 1,
        "help_text": "0 means not at all likely; 10 means extremely likely.",
    },
    "satisfaction": {
        "name": "Satisfaction 1–5",
        "label": "How satisfied are you?",
        "question_type": QuestionType.RATING.value,
        "required": True,
        "min_value": 1,
        "max_value": 5,
        "step": 1,
    },
    "age": {
        "name": "Respondent age",
        "label": "What is your age?",
        "question_type": QuestionType.NUMBER.value,
        "min_value": 0,
        "max_value": 120,
        "step": 1,
    },
    "email": {
        "name": "E-mail address",
        "label": "E-mail address",
        "question_type": QuestionType.TEXT.value,
        "help_text": "Provide an address only when contact data is necessary for the study.",
    },
}


@dataclass(frozen=True, slots=True)
class SurveyDesignIssue:
    severity: str
    code: str
    message: str
    question_id: str = ""
    question_index: int | None = None
    field: str = ""


def _is_nan(value: Any) -> bool:
    return isinstance(value, float) and math.isnan(value)


def clean_text(value: Any) -> str:
    if value is None or _is_nan(value):
        return ""
    return str(value).strip()


def clean_number(value: Any) -> float | None:
    if value is None or _is_nan(value):
        return None
    text = str(value).strip().replace(",", ".")
    if not text:
        return None
    return float(text)


def clean_bool(value: Any, *, default: bool = False) -> bool:
    if value is None or _is_nan(value):
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().casefold() in {"1", "true", "yes", "y", "tak", "t"}


def parse_options(value: Any) -> list[str]:
    if value is None or _is_nan(value):
        return []
    if isinstance(value, (list, tuple, set)):
        raw = list(value)
    else:
        raw = str(value).replace("\r\n", "\n").replace("\n", "|").split("|")
    result: list[str] = []
    seen: set[str] = set()
    for item in raw:
        option = clean_text(item)
        if not option:
            continue
        marker = option.casefold()
        if marker in seen:
            continue
        seen.add(marker)
        result.append(option)
    return result


def options_to_text(value: Any) -> str:
    return " | ".join(parse_options(value))


def new_question_row(
    question_type: str = QuestionType.TEXT.value,
    *,
    order: int = 0,
    label: str = "",
    template: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    source = dict(template or {})
    qtype = clean_text(source.get("question_type") or question_type) or QuestionType.TEXT.value
    row = {
        "question_id": f"q_{uuid4().hex[:10]}",
        "label": clean_text(source.get("label", label)),
        "question_type": qtype,
        "required": clean_bool(source.get("required"), default=False),
        "active": clean_bool(source.get("active"), default=True),
        "options": options_to_text(source.get("options")),
        "min_value": clean_number(source.get("min_value")),
        "max_value": clean_number(source.get("max_value")),
        "step": clean_number(source.get("step")),
        "help_text": clean_text(source.get("help_text")),
        "order": int(order),
    }
    if qtype == QuestionType.RATING.value:
        row["min_value"] = 1 if row["min_value"] is None else row["min_value"]
        row["max_value"] = 5 if row["max_value"] is None else row["max_value"]
        row["step"] = 1 if row["step"] is None else row["step"]
    return row


def question_to_row(question: Question, *, order: int | None = None) -> dict[str, Any]:
    return {
        "question_id": question.question_id,
        "label": question.label,
        "question_type": str(question.question_type),
        "required": bool(question.required),
        "active": bool(question.active),
        "options": " | ".join(question.options),
        "min_value": question.min_value,
        "max_value": question.max_value,
        "step": question.step,
        "help_text": question.help_text,
        "order": int(question.order if order is None else order),
    }


def questions_to_rows(questions: Iterable[Question]) -> list[dict[str, Any]]:
    return [question_to_row(question, order=index) for index, question in enumerate(questions)]


def normalize_question_row(row: Mapping[str, Any], *, index: int) -> dict[str, Any]:
    qtype = clean_text(row.get("question_type")) or QuestionType.TEXT.value
    if qtype not in {item.value for item in QuestionType}:
        qtype = QuestionType.TEXT.value
    normalized = {
        "question_id": clean_text(row.get("question_id")) or f"q_{uuid4().hex[:10]}",
        "label": clean_text(row.get("label")),
        "question_type": qtype,
        "required": clean_bool(row.get("required"), default=False),
        "active": clean_bool(row.get("active"), default=True),
        "options": options_to_text(row.get("options")),
        "min_value": clean_number(row.get("min_value")),
        "max_value": clean_number(row.get("max_value")),
        "step": clean_number(row.get("step")),
        "help_text": clean_text(row.get("help_text")),
        "order": index,
    }
    if qtype == QuestionType.RATING.value:
        normalized["min_value"] = 1 if normalized["min_value"] is None else normalized["min_value"]
        normalized["max_value"] = 5 if normalized["max_value"] is None else normalized["max_value"]
        normalized["step"] = 1 if normalized["step"] is None else normalized["step"]
    return normalized


def normalize_question_rows(rows: pd.DataFrame | Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    records = rows.to_dict(orient="records") if isinstance(rows, pd.DataFrame) else list(rows)
    return [normalize_question_row(row, index=index) for index, row in enumerate(records)]


def question_rows_frame(rows: Sequence[Mapping[str, Any]]) -> pd.DataFrame:
    normalized = normalize_question_rows(rows)
    return pd.DataFrame.from_records(normalized, columns=list(QUESTION_EDITOR_COLUMNS))


def validate_question_rows(
    rows: pd.DataFrame | Sequence[Mapping[str, Any]],
    *,
    for_publish: bool = False,
) -> list[SurveyDesignIssue]:
    normalized = normalize_question_rows(rows)
    issues: list[SurveyDesignIssue] = []
    if not normalized:
        issues.append(
            SurveyDesignIssue(
                severity="error" if for_publish else "warning",
                code="no_questions",
                message="The survey does not contain any questions.",
                field="questions",
            )
        )
        return issues

    seen_ids: set[str] = set()
    labels: dict[str, list[int]] = {}
    active_count = 0
    for index, row in enumerate(normalized):
        question_id = row["question_id"]
        if question_id in seen_ids:
            issues.append(
                SurveyDesignIssue(
                    "error",
                    "duplicate_question_id",
                    "Question identifiers must be unique.",
                    question_id=question_id,
                    question_index=index,
                    field="question_id",
                )
            )
        seen_ids.add(question_id)
        label = clean_text(row["label"])
        if not label:
            issues.append(
                SurveyDesignIssue(
                    "error",
                    "missing_label",
                    "Enter the question text.",
                    question_id=question_id,
                    question_index=index,
                    field="label",
                )
            )
        else:
            labels.setdefault(label.casefold(), []).append(index)

        if row["active"]:
            active_count += 1

        qtype = row["question_type"]
        options = parse_options(row["options"])
        if qtype in CHOICE_QUESTION_TYPES:
            if not options:
                issues.append(
                    SurveyDesignIssue(
                        "error",
                        "missing_options",
                        "A choice question requires at least one option.",
                        question_id=question_id,
                        question_index=index,
                        field="options",
                    )
                )
            elif len(options) == 1:
                issues.append(
                    SurveyDesignIssue(
                        "warning",
                        "single_option",
                        "A choice question normally needs at least two options.",
                        question_id=question_id,
                        question_index=index,
                        field="options",
                    )
                )

        if qtype in NUMERIC_QUESTION_TYPES:
            minimum = row["min_value"]
            maximum = row["max_value"]
            step = row["step"]
            if minimum is not None and maximum is not None and minimum > maximum:
                issues.append(
                    SurveyDesignIssue(
                        "error",
                        "invalid_range",
                        "The minimum value cannot be greater than the maximum value.",
                        question_id=question_id,
                        question_index=index,
                        field="min_value",
                    )
                )
            if step is not None and step <= 0:
                issues.append(
                    SurveyDesignIssue(
                        "error",
                        "invalid_step",
                        "The step must be greater than zero.",
                        question_id=question_id,
                        question_index=index,
                        field="step",
                    )
                )

    for duplicate_indices in labels.values():
        if len(duplicate_indices) <= 1:
            continue
        for index in duplicate_indices:
            row = normalized[index]
            issues.append(
                SurveyDesignIssue(
                    "warning",
                    "duplicate_label",
                    "Another question has the same label. Keep the wording unambiguous.",
                    question_id=row["question_id"],
                    question_index=index,
                    field="label",
                )
            )

    if for_publish and active_count == 0:
        issues.append(
            SurveyDesignIssue(
                "error",
                "no_active_questions",
                message="The published survey must contain at least one active question.",
                field="questions",
            )
        )
    return issues


def rows_to_questions(
    rows: pd.DataFrame | Sequence[Mapping[str, Any]],
    *,
    for_publish: bool = False,
) -> list[Question]:
    normalized = normalize_question_rows(rows)
    issues = [
        issue for issue in validate_question_rows(normalized, for_publish=for_publish) if issue.severity == "error"
    ]
    if issues:
        details = "; ".join(
            f"#{(issue.question_index or 0) + 1}: {issue.message}"
            if issue.question_index is not None
            else issue.message
            for issue in issues
        )
        raise ValueError(details)

    questions: list[Question] = []
    for index, row in enumerate(normalized):
        qtype = row["question_type"]
        questions.append(
            Question(
                question_id=row["question_id"],
                label=row["label"],
                question_type=qtype,
                required=row["required"],
                active=row["active"],
                options=parse_options(row["options"]) if qtype in CHOICE_QUESTION_TYPES else [],
                min_value=row["min_value"] if qtype in NUMERIC_QUESTION_TYPES else None,
                max_value=row["max_value"] if qtype in NUMERIC_QUESTION_TYPES else None,
                step=row["step"] if qtype in NUMERIC_QUESTION_TYPES else None,
                help_text=row["help_text"],
                order=index,
            )
        )
    return questions


def survey_structure_signature(survey: Survey | Sequence[Question]) -> tuple[tuple[Any, ...], ...]:
    questions = survey.questions if isinstance(survey, Survey) else list(survey)
    return tuple(
        (
            question.question_id,
            question.label,
            str(question.question_type),
            question.required,
            tuple(question.options),
            question.min_value,
            question.max_value,
            question.step,
            question.help_text,
            question.active,
            question.order,
        )
        for question in questions
    )
