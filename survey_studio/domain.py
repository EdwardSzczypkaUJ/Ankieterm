from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal, TypeAlias
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .storage import safe_id, utc_now


class DomainModel(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_assignment=True, use_enum_values=True)


class QuestionType(StrEnum):
    TEXT = "text"
    TEXTAREA = "textarea"
    NUMBER = "number"
    SINGLE_CHOICE = "single_choice"
    MULTIPLE_CHOICE = "multiple_choice"
    BOOLEAN = "boolean"
    DATE = "date"
    RATING = "rating"


class Question(DomainModel):
    question_id: str = Field(default_factory=lambda: f"q_{uuid4().hex[:10]}")
    label: str
    question_type: QuestionType = QuestionType.TEXT
    required: bool = False
    options: list[str] = Field(default_factory=list)
    help_text: str = ""
    min_value: float | None = None
    max_value: float | None = None
    step: float | None = None
    order: int = 0
    active: bool = True

    @field_validator("question_id")
    @classmethod
    def normalize_question_id(cls, value: str) -> str:
        return safe_id(value, fallback=f"q_{uuid4().hex[:10]}")

    @field_validator("label")
    @classmethod
    def non_empty_label(cls, value: str) -> str:
        value = str(value or "").strip()
        if not value:
            raise ValueError("Question label cannot be empty")
        return value

    @field_validator("options", mode="before")
    @classmethod
    def normalize_options(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            value = [part.strip() for part in value.replace("\n", "|").split("|")]
        return [str(item).strip() for item in value if str(item).strip()]

    @model_validator(mode="after")
    def validate_choice_options(self) -> Question:
        if self.question_type in {QuestionType.SINGLE_CHOICE, QuestionType.MULTIPLE_CHOICE} and not self.options:
            raise ValueError("Choice questions require at least one option")
        if self.min_value is not None and self.max_value is not None and self.min_value > self.max_value:
            raise ValueError("min_value cannot be greater than max_value")
        return self


class SurveyStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class Survey(DomainModel):
    survey_id: str = Field(default_factory=lambda: f"survey_{uuid4().hex[:12]}")
    owner_id: str = "default"
    title: str
    description: str = ""
    status: SurveyStatus = SurveyStatus.DRAFT
    anonymous: bool = True
    consent_text: str = ""
    # Optional stable, machine-friendly analytical names for question columns.
    # The physical question IDs remain unchanged and continue to be used in SQLite.
    column_names: dict[str, str] = Field(default_factory=dict)
    questions: list[Question] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now)
    updated_at: str = Field(default_factory=utc_now)

    @field_validator("survey_id", "owner_id")
    @classmethod
    def normalize_ids(cls, value: str) -> str:
        return safe_id(value)

    @field_validator("title")
    @classmethod
    def non_empty_title(cls, value: str) -> str:
        value = str(value or "").strip()
        if not value:
            raise ValueError("Survey title cannot be empty")
        return value

    @model_validator(mode="after")
    def unique_question_ids(self) -> Survey:
        ids = [q.question_id for q in self.questions]
        if len(ids) != len(set(ids)):
            raise ValueError("Question identifiers must be unique")
        valid_ids = set(ids)
        object.__setattr__(
            self,
            "column_names",
            {
                str(question_id): str(name).strip()
                for question_id, name in self.column_names.items()
                if str(question_id) in valid_ids and str(name).strip()
            },
        )
        self.questions.sort(key=lambda q: (q.order, q.question_id))
        return self


class SurveyResponse(DomainModel):
    response_id: str = Field(default_factory=lambda: f"resp_{uuid4().hex[:16]}")
    survey_id: str
    respondent_id: str | None = None
    consent: bool = False
    answers: dict[str, Any] = Field(default_factory=dict)
    submitted_at: str = Field(default_factory=utc_now)
    # Synthetic responses are explicitly marked so they can be previewed,
    # exported or removed without touching real respondent data.
    is_test: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("response_id", "survey_id")
    @classmethod
    def normalize_ids(cls, value: str) -> str:
        return safe_id(value)


class FilterOperator(StrEnum):
    EQ = "eq"
    NE = "ne"
    GT = "gt"
    GTE = "gte"
    LT = "lt"
    LTE = "lte"
    CONTAINS = "contains"
    NOT_CONTAINS = "not_contains"
    STARTS_WITH = "starts_with"
    ENDS_WITH = "ends_with"
    IN = "in"
    NOT_IN = "not_in"
    BETWEEN = "between"
    NOT_BETWEEN = "not_between"
    LIKE = "like"
    NOT_LIKE = "not_like"
    IS_NULL = "is_null"
    NOT_NULL = "not_null"


# ``Any`` produces an empty JSON Schema node (``{}``).  OpenAI structured
# outputs reject such a node with ``schema must have a 'type' key``.  Filter
# values are intentionally limited to the JSON scalar/list shapes that the
# condition tree, SQL parser and persistence layer actually support.
FilterScalar: TypeAlias = str | int | float | bool | None
FilterValue: TypeAlias = FilterScalar | list[FilterScalar]


class FilterCondition(DomainModel):
    column: str
    operator: FilterOperator = FilterOperator.EQ
    value: FilterValue = None
    value_to: FilterScalar = None
    case_sensitive: bool = False


class FilterGroup(DomainModel):
    combinator: Literal["and", "or"] = "and"
    negated: bool = False
    conditions: list[FilterCondition] = Field(default_factory=list)
    groups: list[FilterGroup] = Field(default_factory=list)

    def is_empty(self) -> bool:
        return not self.conditions and not self.groups


class ChartType(StrEnum):
    BAR = "bar"
    HORIZONTAL_BAR = "horizontal_bar"
    LINE = "line"
    AREA = "area"
    SCATTER = "scatter"
    HISTOGRAM = "histogram"
    BOX = "box"
    PIE = "pie"
    HEATMAP = "heatmap"


class ChartSpec(DomainModel):
    chart_id: str = Field(default_factory=lambda: f"chart_{uuid4().hex[:12]}")
    title: str = "Wykres"
    chart_type: ChartType = ChartType.BAR
    x: str | None = None
    y: str | None = None
    color: str | None = None
    # Empty values mean "derive a semantic title from the selected columns and
    # aggregation".  Explicit values are preserved in saved chart/report
    # templates and can be edited by the user.
    x_axis_title: str = ""
    y_axis_title: str = ""
    legend_title: str = ""
    # ``auto`` shows a semantic legend whenever colour distinguishes categories
    # or series.  ``always`` also labels single-series charts, while ``never``
    # hides both discrete legends and continuous colour scales.
    legend_mode: Literal["auto", "always", "never"] = "auto"
    legend_position: Literal["bottom", "right", "top"] = "bottom"
    # Numeric identifiers such as ``_group_id`` are categories, not continuous
    # measurements.  ``auto`` recognises them and builds a discrete legend.
    color_mode: Literal["auto", "discrete", "continuous"] = "auto"
    aggregation: Literal["count", "sum", "mean", "median", "min", "max", "none"] = "count"
    orientation: Literal["v", "h"] = "v"
    top_n: int = 20
    explanation: str = ""

    @field_validator("orientation", mode="before")
    @classmethod
    def normalize_orientation(cls, value: Any) -> str:
        if value is None:
            return "v"
        token = str(value).strip().casefold().replace("-", "_").replace(" ", "_")
        if token in {"", "null", "none", "auto", "default", "vertical", "portrait", "v"}:
            return "v"
        if token in {"horizontal", "landscape", "horizontal_bar", "h"}:
            return "h"
        return str(value).strip()


class ReportSection(DomainModel):
    key: str
    title: str
    enabled: bool = True
    instructions: str = ""
    order: int = 0


DEFAULT_REPORT_SECTIONS = [
    ReportSection(key="executive_summary", title="Podsumowanie zarządcze", order=10),
    ReportSection(key="methodology", title="Metodyka i zakres", order=20),
    ReportSection(key="data_quality", title="Jakość danych", order=30),
    ReportSection(key="key_metrics", title="Kluczowe statystyki", order=40),
    ReportSection(key="visualizations", title="Wizualizacje", order=50),
    ReportSection(key="ai_interpretation", title="Interpretacja analityczna", order=60),
    ReportSection(key="evaluator_assessment", title="Ocena z perspektywy profilu", order=70),
    ReportSection(key="findings", title="Najważniejsze wnioski", order=80),
    ReportSection(key="risks", title="Ryzyka i kontrargumenty", order=90),
    ReportSection(key="recommendations", title="Rekomendacje", order=100),
    ReportSection(key="follow_up_questions", title="Pytania do dalszej analizy", order=110),
    ReportSection(key="appendix", title="Aneks techniczny", enabled=False, order=120),
]


class ReportTextBlock(DomainModel):
    block_id: str = Field(default_factory=lambda: f"block_{uuid4().hex[:10]}")
    title: str = "Sekcja własna"
    content: str = ""
    enabled: bool = True
    order: int = 200
    style: Literal["plain", "callout", "warning", "quote"] = "plain"


class ReportTextContent(DomainModel):
    executive_summary: str = ""
    methodology: str = ""
    data_quality: str = ""
    key_metrics: str = ""
    visualizations: str = ""
    interpretation: str = ""
    evaluator_assessment: str = ""
    findings: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)
    follow_up_questions: list[str] = Field(default_factory=list)
    footer: str = ""
    custom_blocks: list[ReportTextBlock] = Field(default_factory=list)


class EvaluatorProfile(DomainModel):
    evaluator_id: str = Field(default_factory=lambda: f"eval_{uuid4().hex[:12]}")
    owner_id: str = "default"
    name: str = "Analityk neutralny"
    role: str = "Analityk danych i badań ankietowych"
    perspective: str = "Oceniaj wyniki neutralnie, oddzielając fakty od hipotez."
    target_audience: str = "Osoby podejmujące decyzje na podstawie raportu"
    decision_context: str = "Wsparcie decyzji i planowania dalszych działań"
    priorities: list[str] = Field(default_factory=list)
    tone: Literal["neutral", "executive", "critical", "supportive", "technical"] = "neutral"
    evidence_standard: Literal["exploratory", "balanced", "strict"] = "balanced"
    risk_attitude: Literal["conservative", "balanced", "opportunity"] = "balanced"
    require_counterarguments: bool = True
    require_confidence: bool = True
    minimum_evidence_points: int = 2
    custom_instructions: str = ""
    created_at: str = Field(default_factory=utc_now)
    updated_at: str = Field(default_factory=utc_now)

    @field_validator("evaluator_id", "owner_id")
    @classmethod
    def normalize_evaluator_ids(cls, value: str) -> str:
        return safe_id(value, fallback="default")

    @field_validator("priorities", mode="before")
    @classmethod
    def normalize_priorities(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            value = value.replace("\r", "").replace(";", "\n").split("\n")
        return [str(item).strip() for item in value if str(item).strip()]


class ReportColumnContract(DomainModel):
    source_column: str
    display_label: str = ""
    semantic_name: str = ""
    dtype: str = ""
    type_family: str = "unknown"
    required: bool = False
    used_by: list[str] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)
    expected_values: list[str] = Field(default_factory=list)
    value_mapping_name: str = ""
    value_mapping_rules: list[dict[str, Any]] = Field(default_factory=list)


class ReportSourceContract(DomainModel):
    dataset_id: str = ""
    dataset_label: str = ""
    source_id: str = ""
    schema_fingerprint: str = ""
    schema_mapping_id: str = ""
    schema_mapping_name: str = ""
    value_mapping_id: str = ""
    value_mapping_name: str = ""
    value_mappings_applied: bool = False
    columns: list[ReportColumnContract] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now)


class ReportTemplate(DomainModel):
    template_id: str = Field(default_factory=lambda: f"tpl_{uuid4().hex[:12]}")
    owner_id: str = "default"
    name: str = "Standardowy raport"
    description: str = ""
    format_version: int = 2
    language: str = "pl"
    sections: list[ReportSection] = Field(
        default_factory=lambda: [s.model_copy(deep=True) for s in DEFAULT_REPORT_SECTIONS]
    )
    theme: str = "professional"
    include_raw_table: bool = False
    include_filters: bool = True
    include_methodology: bool = True
    default_title: str = ""
    default_description: str = ""
    source_contract: ReportSourceContract | None = None
    chart_specs: list[ChartSpec] = Field(default_factory=list)
    selection_definition: dict[str, Any] = Field(default_factory=dict)
    filter_description: str = ""
    text_defaults: ReportTextContent = Field(default_factory=ReportTextContent)
    evaluator_profile_id: str | None = None
    evaluator_profile_snapshot: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=utc_now)
    updated_at: str = Field(default_factory=utc_now)


class UserProfile(DomainModel):
    user_id: str = "default"
    display_name: str = "Użytkownik"
    locale: str = "pl"
    preferences: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=utc_now)
    updated_at: str = Field(default_factory=utc_now)

    @field_validator("user_id")
    @classmethod
    def normalize_user_id(cls, value: str) -> str:
        return safe_id(value, fallback="default")


class ReportSpec(DomainModel):
    title: str
    owner_id: str = "default"
    dataset_id: str
    dataset_label: str = ""
    template_id: str | None = None
    description: str = ""
    filter_description: str = ""
    selection_definition: dict[str, Any] = Field(default_factory=dict)
    source_bindings: dict[str, str] = Field(default_factory=dict)
    compatibility_issues: list[dict[str, Any]] = Field(default_factory=list)
    chart_specs: list[ChartSpec] = Field(default_factory=list)
    text_content: ReportTextContent = Field(default_factory=ReportTextContent)
    evaluator_profile_id: str | None = None
    evaluator_profile_name: str = ""
    include_ai_narrative: bool = False
    narrative_source: Literal["ai", "local", "manual"] = "local"
    narrative_provider: str = ""
    narrative_model: str = ""
    created_at: str = Field(default_factory=utc_now)


class FilterPlan(DomainModel):
    explanation: str = ""
    filter: FilterGroup = Field(default_factory=FilterGroup)


class ChartPlan(DomainModel):
    explanation: str = ""
    charts: list[ChartSpec] = Field(default_factory=list)


class SqlPlan(DomainModel):
    explanation: str = ""
    sql: str


class SurveyDraftPlan(DomainModel):
    explanation: str = ""
    title: str
    description: str = ""
    consent_text: str = ""
    questions: list[Question] = Field(default_factory=list)


class NarrativePlan(DomainModel):
    executive_summary: str = ""
    interpretation: str = ""
    evaluator_assessment: str = ""
    findings: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)
    follow_up_questions: list[str] = Field(default_factory=list)
    confidence: str = ""
