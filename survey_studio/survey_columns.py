from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from enum import StrEnum
from typing import Any

from .domain import Question, QuestionType
from .storage import safe_id


class ColumnNameStyle(StrEnum):
    """Supported deterministic naming conventions for survey answer columns."""

    BUSINESS = "business"
    SNAKE_CASE = "snake_case"


# Names reserved by the physical response table or by common analytical tools.
# User-facing question columns must never collide with these fields.
RESERVED_COLUMN_NAMES: frozenset[str] = frozenset(
    {
        "response_id",
        "survey_id",
        "respondent_id",
        "submitted_at",
        "consent",
        "is_test",
        "test_batch_id",
        "index",
        "rowid",
        "_rowid_",
        "oid",
    }
)

_STOPWORDS = {
    # Polish question words, pronouns and low-information verbs.
    "a",
    "aby",
    "albo",
    "bardzo",
    "by",
    "byl",
    "byla",
    "bylo",
    "byc",
    "czy",
    "dla",
    "do",
    "gdzie",
    "ile",
    "jak",
    "jaka",
    "jakie",
    "jaki",
    "jakich",
    "jakim",
    "jest",
    "ktora",
    "ktore",
    "ktory",
    "ma",
    "masz",
    "na",
    "o",
    "od",
    "oraz",
    "pan",
    "pani",
    "podaj",
    "podac",
    "prosze",
    "sie",
    "swoj",
    "swoja",
    "swoje",
    "ta",
    "ten",
    "to",
    "twoj",
    "twoja",
    "twoje",
    "ty",
    "w",
    "wedlug",
    "we",
    "wybierz",
    "z",
    "za",
    "ze",
    # English equivalents.
    "an",
    "are",
    "can",
    "could",
    "does",
    "enter",
    "give",
    "how",
    "is",
    "please",
    "select",
    "the",
    "this",
    "what",
    "which",
    "who",
    "your",
}

_GENERIC_VERBS = {
    "oceniasz",
    "ocenia",
    "ocenic",
    "mieszkasz",
    "mieszka",
    "korzystasz",
    "korzysta",
    "polecasz",
    "polecilbys",
    "polecilabys",
    "zgadzasz",
    "uwazasz",
    "preferujesz",
    "chcesz",
    "would",
    "recommend",
    "rate",
    "live",
    "use",
    "prefer",
}


def ascii_fold(value: Any) -> str:
    """Return a lowercase ASCII approximation suitable for identifiers."""

    text = str(value or "").strip().lower().replace("ł", "l")
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(char for char in normalized if not unicodedata.combining(char))


def _tokenize(value: Any) -> list[str]:
    folded = ascii_fold(value)
    return [token for token in re.split(r"[^a-z0-9]+", folded) if token]


def normalize_column_name(value: Any, *, fallback: str = "odpowiedz", max_length: int = 63) -> str:
    """Normalize *value* to a portable snake_case analytical identifier."""

    tokens = _tokenize(value)
    name = "_".join(tokens)
    name = re.sub(r"_+", "_", name).strip("_")
    if not name:
        name = safe_id(fallback, fallback="odpowiedz").lower().replace("-", "_").replace(".", "_")
    if name[0].isdigit():
        name = f"pole_{name}"
    name = name[:max_length].rstrip("_") or "odpowiedz"
    return name


def _contains_any(tokens: set[str], values: Iterable[str]) -> bool:
    return bool(tokens.intersection(values))


def _business_base(question: Question) -> str:
    tokens = _tokenize(question.label)
    token_set = set(tokens)
    qtype = str(question.question_type)

    # High-confidence semantic shortcuts make the generated names noticeably
    # more useful than a mechanical slug of the complete question sentence.
    if _contains_any(token_set, {"wiek", "wiekowy", "wiekowa", "lat", "age", "old"}):
        return "wiek"
    if _contains_any(token_set, {"email", "mail"}):
        return "email"
    if _contains_any(token_set, {"telefon", "phone", "mobile"}):
        return "telefon"
    if _contains_any(token_set, {"miasto", "miescie", "miejscowosc", "miejscowosci", "city", "town"}):
        return "miasto"
    if _contains_any(token_set, {"kraj", "country"}):
        return "kraj"
    if _contains_any(token_set, {"plec", "gender", "sex"}):
        return "plec"
    if _contains_any(token_set, {"wyksztalcenie", "education"}):
        return "wyksztalcenie"
    if _contains_any(token_set, {"stanowisko", "position", "jobtitle", "job_title"}):
        return "stanowisko"
    if _contains_any(token_set, {"zawod", "profession", "occupation", "job"}):
        return "zawod"
    if _contains_any(token_set, {"dzial", "department", "team", "zespol"}):
        return "dzial"
    if _contains_any(token_set, {"kanal", "kanaly", "kanalow", "channel", "channels"}):
        return "kanaly"
    if _contains_any(token_set, {"doswiadczenie", "staz", "experience"}):
        return "lata_doswiadczenia" if _contains_any(token_set, {"lat", "years"}) else "doswiadczenie"
    if _contains_any(token_set, {"wynagrodzenie", "pensja", "salary", "income"}):
        return "wynagrodzenie"
    if _contains_any(token_set, {"komentarz", "uwagi", "comment", "comments"}):
        return "komentarz"
    if _contains_any(token_set, {"sugestie", "sugestia", "poprawic", "improve", "improvement"}):
        return "sugestie"
    if _contains_any(token_set, {"rekomendacja", "polecisz", "polecilbys", "recommend", "nps"}):
        if qtype == QuestionType.RATING.value and (question.max_value or 0) >= 10:
            return "nps"
        return "rekomendacja"
    if _contains_any(token_set, {"satysfakcja", "zadowolenie", "zadowolony", "zadowolona", "satisfaction", "satisfied"}):
        return "satysfakcja"
    if _contains_any(token_set, {"data", "date"}) and qtype == QuestionType.DATE.value:
        return "data"

    meaningful = [
        token
        for token in tokens
        if token not in _STOPWORDS and token not in _GENERIC_VERBS and len(token) > 1
    ]

    # Questions asking for an assessment are easier to understand when their
    # analytical field starts with ``ocena``.
    assessment_tokens = {"ocena", "oceniasz", "rating", "rate", "score"}
    if _contains_any(token_set, assessment_tokens):
        if _contains_any(token_set, {"jakosc", "jakosci", "quality"}) and _contains_any(
            token_set, {"obsluga", "obslugi", "service"}
        ):
            return "ocena_jakosci_obslugi"
        core = [token for token in meaningful if token not in assessment_tokens]
        if core:
            return "ocena_" + "_".join(core[:4])
        return "ocena"

    if meaningful:
        return "_".join(meaningful[:5])

    fallback_by_type = {
        QuestionType.RATING.value: "ocena",
        QuestionType.NUMBER.value: "wartosc",
        QuestionType.DATE.value: "data",
        QuestionType.BOOLEAN.value: "odpowiedz_tak_nie",
        QuestionType.SINGLE_CHOICE.value: "wybor",
        QuestionType.MULTIPLE_CHOICE.value: "wybory",
        QuestionType.TEXTAREA.value: "komentarz",
        QuestionType.TEXT.value: "odpowiedz",
    }
    return fallback_by_type.get(qtype, "odpowiedz")


def _unique_name(base: str, used: set[str]) -> str:
    candidate = normalize_column_name(base)
    root = candidate
    suffix = 2
    while candidate.casefold() in used or candidate.casefold() in RESERVED_COLUMN_NAMES:
        marker = f"_{suffix}"
        candidate = f"{root[: max(1, 63 - len(marker))]}{marker}"
        suffix += 1
    used.add(candidate.casefold())
    return candidate


def suggest_column_names(
    questions: Iterable[Question],
    *,
    style: ColumnNameStyle | str = ColumnNameStyle.BUSINESS,
    existing: Mapping[str, str] | None = None,
    preserve_existing: bool = False,
) -> dict[str, str]:
    """Generate deterministic, unique analytical names for survey questions."""

    naming_style = ColumnNameStyle(str(style))
    current = {str(key): str(value) for key, value in (existing or {}).items() if str(value).strip()}
    result: dict[str, str] = {}
    used: set[str] = set(RESERVED_COLUMN_NAMES)

    for question in sorted(questions, key=lambda item: (item.order, item.question_id)):
        if preserve_existing and question.question_id in current:
            base = current[question.question_id]
        elif naming_style == ColumnNameStyle.BUSINESS:
            base = _business_base(question)
        else:
            base = question.label
        result[question.question_id] = _unique_name(base, used)
    return result


def validate_column_names(
    questions: Iterable[Question],
    mapping: Mapping[str, Any],
) -> tuple[dict[str, str], list[str]]:
    """Validate and normalize an editable question-to-column mapping."""

    question_ids = {question.question_id for question in questions}
    normalized: dict[str, str] = {}
    issues: list[str] = []
    used: dict[str, str] = {}

    for question in sorted(questions, key=lambda item: (item.order, item.question_id)):
        raw = str(mapping.get(question.question_id, "") or "").strip()
        if not raw:
            issues.append(f"{question.label}: column name is empty")
            continue
        name = normalize_column_name(raw)
        if raw != name:
            issues.append(f"{question.label}: '{raw}' was normalized to '{name}'")
        key = name.casefold()
        if key in RESERVED_COLUMN_NAMES:
            issues.append(f"{question.label}: '{name}' is reserved")
            continue
        if key in used:
            issues.append(f"{question.label}: '{name}' duplicates the field for '{used[key]}'")
            continue
        used[key] = question.label
        normalized[question.question_id] = name

    unknown = sorted(set(map(str, mapping)) - question_ids)
    if unknown:
        issues.append("Unknown question identifiers were ignored: " + ", ".join(unknown))
    return normalized, issues


def derived_column_name(base_name: str, option: Any) -> str:
    """Return a predictable one-hot column name for a multiple-choice option."""

    base = normalize_column_name(base_name)
    option_name = normalize_column_name(option, fallback="opcja", max_length=32)
    return f"{base[: max(1, 63 - len(option_name) - 2)]}__{option_name}"
