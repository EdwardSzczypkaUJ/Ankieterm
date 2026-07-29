from __future__ import annotations

import random
import re
import unicodedata
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .domain import Question, QuestionType, Survey, SurveyResponse
from .storage import utc_now


class TestDataProfile(StrEnum):
    __test__ = False
    MIXED = "mixed"
    BALANCED = "balanced"
    POSITIVE = "positive"
    CRITICAL = "critical"


class SurveyTestDataOptions(BaseModel):
    """Configuration for deterministic synthetic survey responses."""

    model_config = ConfigDict(extra="forbid")

    count: int = Field(default=25, ge=1, le=10_000)
    seed: int = 42
    profile: TestDataProfile = TestDataProfile.MIXED
    optional_missing_rate: float = Field(default=0.05, ge=0.0, le=0.8)
    submitted_within_days: int = Field(default=90, ge=0, le=3650)
    replace_existing_test_data: bool = False

    @field_validator("profile", mode="before")
    @classmethod
    def normalize_profile(cls, value: Any) -> str:
        return str(value or TestDataProfile.MIXED.value)


_POSITIVE_WORDS = {
    "tak",
    "yes",
    "dobrze",
    "bardzo dobrze",
    "zadowolony",
    "zadowolona",
    "pozytywnie",
    "wysoki",
    "wysoka",
    "excellent",
    "good",
    "satisfied",
    "resolved",
    "complete",
    "completed",
}
_NEGATIVE_WORDS = {
    "nie",
    "no",
    "zle",
    "źle",
    "bardzo zle",
    "bardzo źle",
    "niezadowolony",
    "niezadowolona",
    "negatywnie",
    "niski",
    "niska",
    "poor",
    "bad",
    "dissatisfied",
    "unresolved",
    "incomplete",
}

_CITIES = [
    "Warszawa",
    "Kraków",
    "Wrocław",
    "Poznań",
    "Gdańsk",
    "Łódź",
    "Katowice",
    "Lublin",
    "Szczecin",
    "Rzeszów",
]
_NAMES = ["Anna", "Jan", "Marta", "Piotr", "Katarzyna", "Tomasz", "Ola", "Michał", "Natalia", "Paweł"]
_DEPARTMENTS = ["Sprzedaż", "Obsługa klienta", "IT", "Finanse", "HR", "Operacje", "Marketing"]
_PROFESSIONS = ["Specjalista", "Analityk", "Menedżer", "Konsultant", "Koordynator", "Inżynier"]
_COMMENTS_POSITIVE = [
    "Proces był jasny i sprawny.",
    "Najbardziej doceniam szybkość obsługi.",
    "Ogólne doświadczenie było bardzo dobre.",
    "Nie mam dodatkowych uwag.",
]
_COMMENTS_NEUTRAL = [
    "Doświadczenie było zgodne z oczekiwaniami.",
    "Część elementów działa dobrze, część wymaga dopracowania.",
    "Trudno wskazać jeden najważniejszy czynnik.",
    "Warto zebrać więcej opinii przed podjęciem decyzji.",
]
_COMMENTS_CRITICAL = [
    "Największym problemem był zbyt długi czas oczekiwania.",
    "Informacje były niejednoznaczne i wymagały doprecyzowania.",
    "Proces powinien być prostszy i bardziej przewidywalny.",
    "Potrzebna jest lepsza komunikacja na każdym etapie.",
]


def _ascii(value: Any) -> str:
    text = str(value or "").lower().replace("ł", "l")
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(char for char in normalized if not unicodedata.combining(char))


def _tokens(value: Any) -> set[str]:
    return {token for token in re.split(r"[^a-z0-9]+", _ascii(value)) if token}


def _profile_position(profile: TestDataProfile) -> float:
    return {
        TestDataProfile.CRITICAL: 0.22,
        TestDataProfile.BALANCED: 0.50,
        TestDataProfile.POSITIVE: 0.78,
        TestDataProfile.MIXED: 0.50,
    }[profile]


def _bounded_number(rng: random.Random, question: Question, profile: TestDataProfile) -> int | float:
    tokens = _tokens(question.label)
    minimum = float(question.min_value) if question.min_value is not None else 0.0
    maximum = float(question.max_value) if question.max_value is not None else 100.0

    if {"wiek", "lat", "age"}.intersection(tokens):
        minimum = max(minimum, 18.0 if question.min_value is None else minimum)
        maximum = min(maximum, 85.0 if question.max_value is None else maximum)
    elif {"doswiadczenie", "staz", "experience"}.intersection(tokens):
        maximum = min(maximum, 45.0 if question.max_value is None else maximum)
    elif str(question.question_type) == QuestionType.RATING.value:
        minimum = float(question.min_value if question.min_value is not None else 1)
        maximum = float(question.max_value if question.max_value is not None else 10)

    if maximum < minimum:
        maximum = minimum
    if maximum == minimum:
        value = minimum
    elif profile == TestDataProfile.MIXED:
        value = rng.uniform(minimum, maximum)
    else:
        target = minimum + (maximum - minimum) * _profile_position(profile)
        spread = max((maximum - minimum) / 5.0, 0.5)
        value = min(maximum, max(minimum, rng.gauss(target, spread)))

    step = float(question.step or 1.0)
    if step > 0:
        value = minimum + round((value - minimum) / step) * step
        value = min(maximum, max(minimum, value))
    return int(value) if float(value).is_integer() else round(float(value), 4)


def _option_sentiment(option: str) -> int:
    normalized = _ascii(option).strip()
    if normalized in {_ascii(item) for item in _POSITIVE_WORDS}:
        return 1
    if normalized in {_ascii(item) for item in _NEGATIVE_WORDS}:
        return -1
    if any(_ascii(item) in normalized for item in _POSITIVE_WORDS if len(_ascii(item)) > 2):
        return 1
    if any(_ascii(item) in normalized for item in _NEGATIVE_WORDS if len(_ascii(item)) > 2):
        return -1
    return 0


def _choice_weights(options: list[str], profile: TestDataProfile) -> list[float]:
    if profile in {TestDataProfile.MIXED, TestDataProfile.BALANCED}:
        return [1.0] * len(options)
    weights: list[float] = []
    for option in options:
        sentiment = _option_sentiment(option)
        if profile == TestDataProfile.POSITIVE:
            weights.append(4.0 if sentiment > 0 else 0.7 if sentiment < 0 else 1.5)
        else:
            weights.append(4.0 if sentiment < 0 else 0.7 if sentiment > 0 else 1.5)
    return weights


def _text_value(question: Question, rng: random.Random, index: int, profile: TestDataProfile) -> str:
    tokens = _tokens(question.label)
    if {"imie", "name"}.intersection(tokens):
        return rng.choice(_NAMES)
    if {"email", "mail"}.intersection(tokens):
        return f"test.respondent.{index + 1:04d}@example.invalid"
    if {"telefon", "phone", "mobile"}.intersection(tokens):
        return f"+48 500 {rng.randint(100, 999)} {rng.randint(100, 999)}"
    if {"miasto", "miejscowosc", "city", "town"}.intersection(tokens):
        return rng.choice(_CITIES)
    if {"dzial", "department", "team", "zespol"}.intersection(tokens):
        return rng.choice(_DEPARTMENTS)
    if {"zawod", "stanowisko", "profession", "occupation", "job"}.intersection(tokens):
        return rng.choice(_PROFESSIONS)

    if profile == TestDataProfile.POSITIVE:
        pool = _COMMENTS_POSITIVE
    elif profile == TestDataProfile.CRITICAL:
        pool = _COMMENTS_CRITICAL
    elif profile == TestDataProfile.BALANCED:
        pool = _COMMENTS_NEUTRAL
    else:
        pool = _COMMENTS_POSITIVE + _COMMENTS_NEUTRAL + _COMMENTS_CRITICAL
    return rng.choice(pool)


def _question_value(
    question: Question,
    rng: random.Random,
    index: int,
    profile: TestDataProfile,
) -> Any:
    qtype = str(question.question_type)
    if qtype in {QuestionType.NUMBER.value, QuestionType.RATING.value}:
        return _bounded_number(rng, question, profile)
    if qtype == QuestionType.SINGLE_CHOICE.value:
        return rng.choices(question.options, weights=_choice_weights(question.options, profile), k=1)[0]
    if qtype == QuestionType.MULTIPLE_CHOICE.value:
        options = list(question.options)
        if not options:
            return []
        maximum = min(len(options), 3)
        count = rng.randint(1 if question.required else 0, maximum)
        if count == 0:
            return []
        # Weighted sampling without replacement.
        chosen: list[str] = []
        candidates = options[:]
        weights = _choice_weights(candidates, profile)
        for _ in range(count):
            picked = rng.choices(candidates, weights=weights, k=1)[0]
            position = candidates.index(picked)
            chosen.append(picked)
            candidates.pop(position)
            weights.pop(position)
        return chosen
    if qtype == QuestionType.BOOLEAN.value:
        probability = {
            TestDataProfile.POSITIVE: 0.78,
            TestDataProfile.CRITICAL: 0.28,
            TestDataProfile.BALANCED: 0.50,
            TestDataProfile.MIXED: 0.50,
        }[profile]
        return rng.random() < probability
    if qtype == QuestionType.DATE.value:
        today = datetime.now(UTC).date()
        return (today - timedelta(days=rng.randint(0, 365))).isoformat()
    return _text_value(question, rng, index, profile)


def generate_test_responses(
    survey: Survey,
    options: SurveyTestDataOptions,
    *,
    batch_id: str | None = None,
) -> list[SurveyResponse]:
    """Build valid, deterministic synthetic responses without persisting them."""

    active_questions = [question for question in survey.questions if question.active]
    if not active_questions:
        raise ValueError("The survey must contain at least one active question before test data can be generated.")

    rng = random.Random(options.seed)
    batch = batch_id or f"test_{uuid4().hex[:12]}"
    generated_at = utc_now()
    now = datetime.now(UTC)
    responses: list[SurveyResponse] = []

    for index in range(options.count):
        answers: dict[str, Any] = {}
        for question in active_questions:
            if not question.required and rng.random() < options.optional_missing_rate:
                answers[question.question_id] = [] if str(question.question_type) == QuestionType.MULTIPLE_CHOICE.value else None
                continue
            answers[question.question_id] = _question_value(question, rng, index, options.profile)

        submitted_at = now - timedelta(
            seconds=rng.randint(0, max(0, options.submitted_within_days) * 24 * 60 * 60)
        )
        responses.append(
            SurveyResponse(
                survey_id=survey.survey_id,
                respondent_id=None if survey.anonymous else f"test_respondent_{index + 1:05d}",
                consent=bool(survey.consent_text),
                answers=answers,
                submitted_at=submitted_at.isoformat(timespec="seconds").replace("+00:00", "Z"),
                is_test=True,
                metadata={
                    "test_batch_id": batch,
                    "generator": "survey_studio",
                    "seed": options.seed,
                    "profile": str(options.profile),
                    "generated_at": generated_at,
                },
            )
        )

    responses.sort(key=lambda item: item.submitted_at)
    return responses
