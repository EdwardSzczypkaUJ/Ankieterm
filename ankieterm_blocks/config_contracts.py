"""Strict native configuration contracts for built-in block implementations.

Ankieterm 3.3 intentionally has no runtime compatibility layer for the 3.0–3.2
block drafts.  Every built-in block stores one canonical configuration shape.
Old aliases (``legacy_*``, flat JOIN keys, ``filter_group``, duplicate form
question fields, panel adapter metadata, and similar shims) are rejected instead
of being interpreted silently.

The contracts are UI-independent.  Dedicated editors, definition storage and
the project runtime all validate against the same models.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .transform_aliases import canonicalize_transform_operation, canonicalize_transform_operations


class NativeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class AIAssistanceSettings(NativeConfig):
    """Explicit per-block policy for editor/runtime AI assistance.

    The setting is deliberately stored with the reusable definition or project
    instance.  AI is never assumed merely because a provider is configured.
    ``inherit`` resolves to the active project policy (or ``manual`` outside a
    project).  The execution of deterministic data blocks remains deterministic;
    AI may propose configuration, explanations or validation, while runtime AI
    is used only by implementations that explicitly support it (for example
    report narrative generation).
    """

    mode: Literal[
        "inherit",
        "manual",
        "local",
        "ai_preferred",
        "ai_required",
    ] = "inherit"
    goal: str = ""
    context_scope: Literal[
        "schema_only",
        "profile",
        "sample_values",
    ] = "profile"
    allow_runtime_ai: bool = False
    last_source: Literal["none", "manual", "local", "ai"] = "none"
    last_provider: str = ""
    last_model: str = ""
    last_error: str = ""
    disclosure: list[dict[str, Any]] = Field(default_factory=list)


class AssistedConfig(NativeConfig):
    """Top-level native block configuration with explicit assistance policy."""

    ai_assistance: AIAssistanceSettings = Field(default_factory=AIAssistanceSettings)


class DataSourceConfig(AssistedConfig):
    source_mode: Literal["upload", "existing_path", "url", "inline"] = "upload"
    name: str = ""
    format: Literal["auto", "csv", "excel", "json", "jsonl", "parquet"] = "auto"
    path: str = ""
    url: str = ""
    records: list[dict[str, Any]] = Field(default_factory=list)
    separator: str = "auto"
    encoding: str = "utf-8"
    header: bool = True
    decimal: str = "."
    quotechar: str = '"'
    sheet_name: int | str = 0
    lines: bool = False
    original_filename: str = ""
    content_sha256: str = ""
    managed_upload: bool = False
    column_types: dict[str, str] = Field(default_factory=dict)
    detected_schema: dict[str, Any] = Field(default_factory=dict)


class DataModelConfig(AssistedConfig):
    types: dict[str, str] = Field(default_factory=dict)
    roles: dict[str, str] = Field(default_factory=dict)
    nullable: dict[str, bool] = Field(default_factory=dict)
    strict: bool = True


class ColumnMappingConfig(AssistedConfig):
    mapping: dict[str, str] = Field(default_factory=dict)
    strict: bool = True


class ValueMappingConfig(AssistedConfig):
    mappings: dict[str, dict[str, Any]] = Field(default_factory=dict)
    strict: bool = False


class TransformOperationConfig(NativeConfig):
    """One ordered operation in the native Data Transformation Studio."""

    operation_id: str = ""
    enabled: bool = True
    type: Literal[
        "fillna",
        "drop_missing_rows",
        "drop_missing_columns",
        "astype",
        "strip",
        "lower",
        "upper",
        "title",
        "normalize_whitespace",
        "replace_text",
        "round",
        "clip",
        "absolute",
        "arithmetic",
        "scale",
        "concat",
        "coalesce",
        "derive",
        "parse_datetime",
        "date_part",
        "sort",
        "deduplicate",
        "select",
        "drop",
    ]
    columns: list[str] = Field(default_factory=list)
    strategy: Literal[
        "constant",
        "zero",
        "empty_string",
        "mean",
        "median",
        "mode",
        "min",
        "max",
        "forward",
        "backward",
        "interpolate",
    ] = "constant"
    value: Any = None
    group_by: list[str] = Field(default_factory=list)
    limit: int | None = Field(default=None, ge=1)
    add_indicator: bool = False
    indicator_suffix: str = "_was_missing"
    interpolation_method: Literal["linear", "index", "nearest"] = "linear"
    direction: Literal["forward", "backward", "both"] = "both"
    how: Literal["any", "all"] = "any"
    minimum_non_null: int | None = Field(default=None, ge=0)
    threshold: float = Field(default=1.0, ge=0.0, le=1.0)
    protected_columns: list[str] = Field(default_factory=list)
    dtype: Literal["string", "integer", "number", "boolean", "date", "datetime", "category"] = "string"
    errors: Literal["coerce", "raise", "ignore"] = "coerce"
    date_format: str = ""
    dayfirst: bool = False
    utc: bool = False
    pattern: str = ""
    replacement: str = ""
    regex: bool = False
    case_sensitive: bool = True
    whole_cell: bool = False
    decimals: int = 0
    lower: float | int | None = None
    upper: float | int | None = None
    operator: Literal["add", "subtract", "multiply", "divide", "power"] = "multiply"
    target: str = ""
    replace_infinite: bool = True
    method: Literal["standard", "minmax", "robust"] = "standard"
    target_suffix: str = ""
    ddof: int = Field(default=0, ge=0, le=1)
    separator: str = " "
    skip_missing: bool = True
    expression: str = ""
    part: Literal[
        "year",
        "quarter",
        "month",
        "month_name",
        "week",
        "day",
        "day_of_week",
        "day_name",
        "hour",
        "minute",
        "date",
    ] = "year"
    ascending: bool | list[bool] = True
    na_position: Literal["first", "last"] = "last"
    keep: Literal["first", "last", "false"] | bool = "first"

    @model_validator(mode="before")
    @classmethod
    def normalise_operation_aliases(cls, value: Any) -> Any:
        if not isinstance(value, Mapping):
            return value
        raw, _repairs = canonicalize_transform_operation(value)
        kind = str(raw.get("type") or "").strip().casefold()
        single = str(raw.pop("column", "") or "").strip()
        columns = raw.get("columns")
        if isinstance(columns, str):
            columns = [part.strip() for part in columns.replace("\n", ",").split(",") if part.strip()]
        else:
            columns = list(columns or [])
        if single and single not in columns:
            columns.insert(0, single)
        raw["columns"] = columns
        strategy = str(raw.get("strategy") or "constant").strip().casefold()
        raw["strategy"] = strategy
        if raw["type"] == "replace_text" and not str(raw.get("pattern") or "").strip():
            raw["pattern"] = str(raw.pop("search", raw.pop("find", "")) or "")
        else:
            raw.pop("search", None)
            raw.pop("find", None)
        if raw["type"] == "parse_datetime" and not str(raw.get("date_format") or "").strip():
            raw["date_format"] = str(raw.pop("format", "") or "")
        else:
            raw.pop("format", None)
        if raw["type"] == "fillna" and raw["strategy"] == "interpolate":
            raw["interpolation_method"] = str(
                raw.get("interpolation_method") or raw.pop("method", "linear") or "linear"
            )
        elif raw["type"] != "scale":
            # ``method`` is a scale parameter; old interpolation drafts used it too.
            raw.pop("method", None)
        if str(raw.get("part") or "").strip().casefold() == "weekday_name":
            raw["part"] = "day_name"
        return raw

    @field_validator("columns", "group_by", "protected_columns")
    @classmethod
    def clean_column_lists(cls, value: list[str]) -> list[str]:
        seen: set[str] = set()
        output: list[str] = []
        for raw in value:
            column = str(raw or "").strip()
            if column and column not in seen:
                output.append(column)
                seen.add(column)
        return output

    @model_validator(mode="after")
    def require_operation_parameters(self) -> "TransformOperationConfig":
        if self.type == "derive" and (not self.target.strip() or not self.expression.strip()):
            raise ValueError("derive requires target and expression")
        if self.type == "replace_text" and not self.pattern:
            raise ValueError("replace_text requires pattern")
        if self.type in {"concat", "coalesce"} and not self.target.strip():
            raise ValueError(f"{self.type} requires target")
        if self.type == "clip" and self.lower is None and self.upper is None:
            raise ValueError("clip requires lower and/or upper")
        return self


class TransformConfig(AssistedConfig):
    operations: list[TransformOperationConfig] = Field(default_factory=list)
    strict: bool = True
    on_error: Literal["stop", "skip"] = "stop"
    reset_index: bool = True

    @model_validator(mode="before")
    @classmethod
    def normalise_operations_before_validation(cls, value: Any) -> Any:
        if not isinstance(value, Mapping):
            return value
        raw = dict(value)
        operations, _repairs = canonicalize_transform_operations(raw.get("operations") or [])
        raw["operations"] = operations
        return raw


class FilterConfig(AssistedConfig):
    condition_tree: dict[str, Any] = Field(
        default_factory=lambda: {
            "type": "group",
            "id": "g-root",
            "children1": {},
            "properties": {"conjunction": "AND", "not": False},
        }
    )
    sql: str = "SELECT * FROM data"
    natural_language: str = ""

    @field_validator("condition_tree")
    @classmethod
    def require_condition_tree(cls, value: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(value, dict) or value.get("type") != "group":
            raise ValueError("condition_tree must be a canonical RAQB group tree")
        return value


class AggregationConfig(AssistedConfig):
    group_by: list[str] = Field(default_factory=list)
    aggregations: dict[str, str | list[str]] = Field(default_factory=dict)
    output_aliases: dict[str, str] = Field(default_factory=dict)
    count_name: str = "record_count"


class JoinStepConfig(NativeConfig):
    right_dataset: str
    how: Literal["left", "inner", "right", "outer", "cross"] = "left"
    on: str | None = None
    left_on: str | None = None
    right_on: str | None = None
    suffixes: list[str] = Field(default_factory=lambda: ["_left", "_right"])
    relationship: Literal["many_to_many", "one_to_one", "one_to_many", "many_to_one"] = "many_to_many"
    drop_right_keys: bool = False

    @field_validator("suffixes")
    @classmethod
    def exactly_two_suffixes(cls, value: list[str]) -> list[str]:
        if len(value) != 2:
            raise ValueError("JOIN suffixes must contain exactly two values")
        return [str(value[0]), str(value[1])]

    @model_validator(mode="after")
    def key_contract(self) -> "JoinStepConfig":
        if self.how == "cross":
            if self.on or self.left_on or self.right_on:
                raise ValueError("CROSS JOIN cannot define join keys")
            return self
        if self.on:
            if self.left_on or self.right_on:
                raise ValueError("Use either on or left_on/right_on, not both")
            return self
        if not self.left_on or not self.right_on:
            raise ValueError("JOIN requires on or both left_on and right_on")
        return self


class JoinConfig(AssistedConfig):
    left_dataset: str = ""
    join_steps: list[JoinStepConfig] = Field(default_factory=list)


class FormFieldConfig(NativeConfig):
    field_id: str
    section_id: str
    label: str
    field_type: str = "text"
    required: bool = False
    options: list[Any] = Field(default_factory=list)
    default: Any = None
    help_text: str = ""
    order: int = 10
    metadata: dict[str, Any] = Field(default_factory=dict)


class FormSectionConfig(NativeConfig):
    section_id: str
    title: str
    description: str = ""
    order: int = 10
    enabled: bool = True
    fields: list[FormFieldConfig] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class FormSchemaDocument(NativeConfig):
    schema_id: str = ""
    name: str = "Nowy formularz"
    description: str = ""
    purpose: str = ""
    sections: list[FormSectionConfig] = Field(default_factory=list)
    anonymous: bool = True
    consent_text: str = ""
    version: int = 1
    metadata: dict[str, Any] = Field(default_factory=dict)


class FormSchemaConfig(AssistedConfig):
    form_schema: FormSchemaDocument = Field(default_factory=FormSchemaDocument)
    ai_goal: str = ""


class FormRuleConfig(NativeConfig):
    rule_id: str
    rule_type: Literal["validation", "visibility", "dependency", "transition", "completion"] = "validation"
    source_field: str = ""
    operator: str = "eq"
    value: Any = None
    target: str = ""
    action: str = "show"
    message: str = ""
    enabled: bool = True


class FormRulesConfig(AssistedConfig):
    rules: list[FormRuleConfig] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class FormPublisherConfig(AssistedConfig):
    token_mode: Literal["none", "optional", "required", "per_recipient"] = "optional"
    base_url: str = ""
    expires_after_days: int = 0
    allow_anonymous: bool = True
    single_response: bool = True
    success_message: str = "Dziękujemy za odpowiedź."


class ResponseCollectorConfig(AssistedConfig):
    collection_mode: Literal[
        "submitted_preferred",
        "submitted_only",
        "configured_only",
        "merge",
    ] = "submitted_preferred"
    generate_demo_responses: bool = False
    demo_response_count: int = 10
    deduplicate_by_token: bool = True
    # Imported/generated responses are marked ``is_test``.  They remain visible
    # in the response database but cannot unlock a live human-input gate unless
    # the project author explicitly enables this test-only switch.
    include_test_responses: bool = False
    # A live form is a human-in-the-loop gate by default.  The gate is based
    # only on responses actually submitted through FormResponseStore; configured
    # examples and generated demo rows can never silently bypass it.
    wait_for_submitted_responses: bool = True
    minimum_submitted_responses: int = 1
    # Some workflows (for example "match this customer") need a fresh answer
    # for every requested run.  Reusing the previous collector artifact would
    # silently calculate the result for the previous person, so the runtime can
    # force the collector back into the execution plan and wait for a response
    # that has not been consumed by this collector before.
    require_new_submission: bool = False
    # A client-profile workflow normally expects one current profile, not the
    # complete historical response table.  Survey/batch workflows keep this
    # disabled and continue to expose every selected response.
    use_latest_submitted_response_only: bool = False
    responses: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator("demo_response_count", "minimum_submitted_responses")
    @classmethod
    def positive_response_counts(cls, value: int) -> int:
        number = int(value)
        if number < 1:
            raise ValueError("Response counts must be positive integers.")
        return number

    @model_validator(mode="after")
    def interactive_gate_contract(self) -> "ResponseCollectorConfig":
        if self.wait_for_submitted_responses and self.collection_mode == "configured_only":
            raise ValueError(
                "An interactive collector cannot use collection_mode='configured_only'; "
                "choose submitted_only, submitted_preferred or merge."
            )
        if self.wait_for_submitted_responses:
            # ``NativeConfig`` validates assignments. A regular assignment
            # inside an ``after`` validator would recursively call the same
            # validator, so normalize this already-validated field directly.
            object.__setattr__(self, "generate_demo_responses", False)
        if self.require_new_submission and not self.wait_for_submitted_responses:
            raise ValueError(
                "require_new_submission needs wait_for_submitted_responses=true; "
                "otherwise there is no human-input gate to request the new answer."
            )
        return self


class ResponseAdapterConfig(AssistedConfig):
    include_metadata: bool = False
    flatten_answers: bool = True
    column_prefix: str = ""


class GroupingConfig(AssistedConfig):
    """Canonical configuration of the native Record Grouping Studio."""

    algorithm: Literal[
        "kmeans",
        "mini_batch_kmeans",
        "agglomerative",
        "dbscan",
        "birch",
        "pycaret",
    ] = "kmeans"
    n_clusters: int = Field(default=3, ge=2, le=500)
    auto_select_clusters: bool = False
    min_clusters: int = Field(default=2, ge=2, le=500)
    max_clusters: int = Field(default=10, ge=2, le=500)
    selection_metric: Literal["silhouette", "calinski_harabasz", "davies_bouldin"] = "silhouette"

    feature_columns: list[str] = Field(default_factory=list)
    exclude_columns: list[str] = Field(default_factory=list)
    numeric_missing_strategy: Literal["median", "mean", "zero"] = "median"
    categorical_missing_strategy: Literal["most_frequent", "constant"] = "constant"
    categorical_missing_value: str = "<missing>"
    categorical_encoding: Literal["one_hot", "ordinal"] = "one_hot"
    scale: bool = True
    scaling_method: Literal["standard", "minmax", "robust", "none"] = "standard"

    distance_metric: Literal["euclidean", "manhattan", "cosine", "chebyshev", "minkowski"] = "euclidean"
    evaluation_distance_metric: Literal["euclidean", "manhattan", "cosine", "chebyshev", "minkowski"] = "euclidean"
    evaluation_metrics: list[Literal["silhouette", "calinski_harabasz", "davies_bouldin"]] = Field(
        default_factory=lambda: ["silhouette", "calinski_harabasz", "davies_bouldin"]
    )

    seed: int = 42
    max_iter: int = Field(default=200, ge=10, le=100000)
    initialization: Literal["k-means++", "random"] = "k-means++"
    n_init: int = Field(default=10, ge=1, le=1000)
    tolerance: float = Field(default=0.0001, gt=0.0)
    batch_size: int = Field(default=256, ge=10, le=1000000)

    linkage: Literal["ward", "complete", "average", "single"] = "ward"
    eps: float = Field(default=0.5, gt=0.0)
    min_samples: int = Field(default=5, ge=2, le=1000000)
    minkowski_p: float = Field(default=2.0, ge=1.0)
    birch_threshold: float = Field(default=0.5, gt=0.0)
    birch_branching_factor: int = Field(default=50, ge=2, le=1000000)

    pycaret_estimator: str = "kmeans"
    fallback_to_kmeans: bool = True
    group_column: str = "_group_id"

    @field_validator("feature_columns", "exclude_columns", "evaluation_metrics")
    @classmethod
    def unique_ordered_values(cls, values: list[str]) -> list[str]:
        result: list[str] = []
        seen: set[str] = set()
        for raw in values:
            value = str(raw).strip()
            if value and value not in seen:
                seen.add(value)
                result.append(value)
        return result

    @model_validator(mode="after")
    def coherent_grouping_settings(self) -> "GroupingConfig":
        if self.max_clusters < self.min_clusters:
            raise ValueError("max_clusters must be greater than or equal to min_clusters.")
        if self.algorithm == "agglomerative" and self.linkage == "ward" and self.distance_metric != "euclidean":
            raise ValueError("Ward linkage requires the Euclidean distance metric.")
        if not self.scale:
            # ``NativeConfig`` validates assignment.  Mutating normally inside
            # an ``after`` validator would recursively invoke this validator.
            object.__setattr__(self, "scaling_method", "none")
        elif self.scaling_method == "none":
            object.__setattr__(self, "scale", False)
        if not self.group_column.strip():
            raise ValueError("group_column cannot be empty.")
        return self


class MatchingConfig(AssistedConfig):
    query_mode: Literal["all_records", "selected_record", "manual_profile", "query_dataset"] = "all_records"
    strategy: Literal["similar", "complementary", "mixed"] = "similar"
    feature_columns: list[str] = Field(default_factory=list)
    similar_features: list[str] = Field(default_factory=list)
    complementary_features: list[str] = Field(default_factory=list)
    anchor_features: list[str] = Field(default_factory=list)
    mixed_similarity_weight: float = 0.65
    top_n_per_record: int = 5
    same_group_only: bool = False
    group_column: str = "_group_id"
    id_column: str = ""
    name_column: str = ""
    selected_record_value: str = ""
    query_id_column: str = ""
    query_name_column: str = ""
    manual_profile_id: str = "CLIENT"
    manual_profile_name: str = "Klient"
    manual_profile: dict[str, Any] = Field(default_factory=dict)
    exclude_self: bool = True
    minimum_score: float = 0.0
    carry_columns: list[str] = Field(default_factory=list)
    max_records: int = 1000
    max_queries: int = 1000

    @field_validator("mixed_similarity_weight", "minimum_score")
    @classmethod
    def score_range(cls, value: float) -> float:
        number = float(value)
        if not 0.0 <= number <= 1.0:
            raise ValueError("Matching weights and score thresholds must be between 0 and 1.")
        return number

    @field_validator("top_n_per_record", "max_records", "max_queries")
    @classmethod
    def positive_limits(cls, value: int) -> int:
        number = int(value)
        if number < 1:
            raise ValueError("Matching limits must be positive integers.")
        return number


class PreliminaryCriterionConfig(NativeConfig):
    criterion_id: str
    label: str
    source_column: str
    criterion_type: Literal["presence", "numeric_scale", "text_length", "choice_map"] = "presence"
    weight: float = 1.0
    required: bool = False
    min_value: float = 0.0
    max_value: float = 1.0
    target_length: int = 80
    score_map: dict[str, float] = Field(default_factory=dict)
    pass_score: float = 0.6
    strength_message: str = ""
    improvement_message: str = ""

    @field_validator("criterion_id", "label", "source_column")
    @classmethod
    def criterion_text(cls, value: str) -> str:
        text = str(value or "").strip()
        if not text:
            raise ValueError("Assessment criterion fields cannot be empty.")
        return text

    @field_validator("weight")
    @classmethod
    def non_negative_weight(cls, value: float) -> float:
        number = float(value)
        if number < 0:
            raise ValueError("Assessment criterion weight cannot be negative.")
        return number

    @field_validator("pass_score")
    @classmethod
    def normalized_pass_score(cls, value: float) -> float:
        number = float(value)
        if not 0.0 <= number <= 1.0:
            raise ValueError("Assessment criterion pass_score must be between 0 and 1.")
        return number

    @field_validator("target_length")
    @classmethod
    def positive_target_length(cls, value: int) -> int:
        number = int(value)
        if number < 1:
            raise ValueError("Assessment text target_length must be positive.")
        return number

    @field_validator("score_map")
    @classmethod
    def normalized_score_map(cls, value: dict[str, float]) -> dict[str, float]:
        output: dict[str, float] = {}
        for key, score in dict(value or {}).items():
            number = float(score)
            if not 0.0 <= number <= 1.0:
                raise ValueError("Assessment score_map values must be between 0 and 1.")
            output[str(key)] = number
        return output

    @model_validator(mode="after")
    def range_contract(self) -> "PreliminaryCriterionConfig":
        if self.criterion_type == "numeric_scale" and float(self.max_value) <= float(self.min_value):
            raise ValueError("numeric_scale requires max_value greater than min_value.")
        if self.criterion_type == "choice_map" and not self.score_map:
            raise ValueError("choice_map requires at least one value mapping.")
        return self


class PreliminaryThresholdConfig(NativeConfig):
    min_score: float
    label: str
    summary: str = ""

    @field_validator("label")
    @classmethod
    def threshold_label(cls, value: str) -> str:
        text = str(value or "").strip()
        if not text:
            raise ValueError("Assessment threshold label cannot be empty.")
        return text


class PreliminaryAssessmentConfig(AssistedConfig):
    title: str = "Wstępna ocena pracy"
    rubric_version: str = "1"
    subject_id_column: str = "response_id"
    subject_name_column: str = ""
    criteria: list[PreliminaryCriterionConfig] = Field(default_factory=list)
    score_min: float = 0.0
    score_max: float = 100.0
    thresholds: list[PreliminaryThresholdConfig] = Field(
        default_factory=lambda: [
            PreliminaryThresholdConfig(
                min_score=0,
                label="Wymaga uzupełnienia",
                summary="Brakuje części wymaganych elementów lub dowodów.",
            ),
            PreliminaryThresholdConfig(
                min_score=50,
                label="Do dalszej weryfikacji",
                summary="Materiał zawiera podstawowe elementy, ale wymaga sprawdzenia lub rozwinięcia.",
            ),
            PreliminaryThresholdConfig(
                min_score=75,
                label="Wstępnie spełnia kryteria",
                summary="Na podstawie dostępnych dowodów materiał wstępnie spełnia większość kryteriów.",
            ),
            PreliminaryThresholdConfig(
                min_score=90,
                label="Wstępnie bardzo dobra",
                summary="Dostępne dowody wskazują na bardzo dobre wstępne spełnienie rubryki.",
            ),
        ]
    )
    missing_value_policy: Literal["zero", "ignore"] = "zero"
    strict_columns: bool = False
    include_source_values: bool = False
    max_strengths: int = 3
    max_improvements: int = 3
    publish_to_respondent: bool = True
    human_review_required: bool = True
    disclaimer: str = (
        "To automatyczna ocena wstępna oparta wyłącznie na zdefiniowanej rubryce i danych z formularza. "
        "Nie zastępuje merytorycznej oceny prowadzącego ani decyzji końcowej."
    )

    @field_validator("score_max")
    @classmethod
    def score_maximum(cls, value: float) -> float:
        return float(value)

    @field_validator("max_strengths", "max_improvements")
    @classmethod
    def non_negative_limits(cls, value: int) -> int:
        number = int(value)
        if number < 0:
            raise ValueError("Assessment list limits cannot be negative.")
        return number

    @model_validator(mode="after")
    def assessment_contract(self) -> "PreliminaryAssessmentConfig":
        if float(self.score_max) <= float(self.score_min):
            raise ValueError("Assessment score_max must be greater than score_min.")
        if not self.thresholds:
            raise ValueError("Assessment requires at least one score threshold.")
        for threshold in self.thresholds:
            if not float(self.score_min) <= float(threshold.min_score) <= float(self.score_max):
                raise ValueError("Assessment thresholds must fit within score_min and score_max.")
        criterion_ids = [item.criterion_id for item in self.criteria]
        if len(criterion_ids) != len(set(criterion_ids)):
            raise ValueError("Assessment criterion_id values must be unique.")
        if self.criteria and sum(float(item.weight) for item in self.criteria) <= 0:
            raise ValueError("Assessment criteria require a positive total weight.")
        return self


class ChartConfig(AssistedConfig):
    spec: dict[str, Any] = Field(default_factory=dict)
    specs: list[dict[str, Any]] = Field(default_factory=list)
    ai_goal: str = ""
    auto_recommend: bool = True
    minimum_chart_count: int = Field(default=4, ge=1, le=12)
    maximum_chart_count: int = Field(default=6, ge=1, le=12)
    dashboard_title: str = ""
    dashboard_columns: int = Field(default=2, ge=1, le=3)
    chart_height: int = Field(default=520, ge=320, le=1000)
    visual_style: Literal[
        "vibrant",
        "professional",
        "minimal",
        "ocean",
        "sunset",
        "pastel",
        "forest",
        "dark",
    ] = "vibrant"

    @model_validator(mode="after")
    def normalize_chart_limits(self) -> "ChartConfig":
        if self.maximum_chart_count < self.minimum_chart_count:
            self.maximum_chart_count = self.minimum_chart_count
        return self


class ReportConfig(AssistedConfig):
    report_type: Literal[
        "general",
        "clustering",
        "matching",
        "survey",
        "data_quality",
        "operational",
        "custom",
    ] = "general"
    template_id: str | None = None
    template_name: str = "Raport Ankieterm"
    title: str = "Raport"
    description: str = ""
    author: str = ""
    language: str = "pl"
    theme: str = "professional"
    style: str = "executive"
    include_raw_table: bool = False
    include_filters: bool = True
    include_methodology: bool = True
    generate_pdf: bool = True
    project_graph_title: str = "Przepływ projektu"
    project_graph_description: str = ""
    sections: list[dict[str, Any]] = Field(default_factory=list)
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
    custom_blocks: list[dict[str, Any]] = Field(default_factory=list)
    charts: list[dict[str, Any]] = Field(default_factory=list)
    evaluator_profile: dict[str, Any] = Field(default_factory=dict)
    target_audience: str = ""
    decision_context: str = ""
    evaluator_tone: str = "neutral"
    use_ai: bool = False
    ai_focus: str = ""
    narrative_source: str = "manual"
    narrative_provider: str = ""
    narrative_model: str = ""
    narrative_error: str = ""
    generate_narrative_on_run: bool = True
    auto_visualizations: bool = True
    minimum_chart_count: int = Field(default=4, ge=1, le=12)
    maximum_chart_count: int = Field(default=6, ge=1, le=12)
    dashboard_columns: int = Field(default=2, ge=1, le=3)
    design_source: Literal["manual", "local", "ai"] = "manual"
    design_provider: str = ""
    design_model: str = ""
    design_error: str = ""
    chart_plan_source: Literal["manual", "local", "ai"] = "manual"
    chart_plan_provider: str = ""
    chart_plan_model: str = ""
    chart_plan_error: str = ""
    design_preset: str = ""
    design_explanation: str = ""
    ai_disclosure: list[dict[str, Any]] = Field(default_factory=list)
    input_text_blocks: list[dict[str, Any]] = Field(default_factory=list)
    # Stable source/output reference selected as the main dataset for profiling,
    # AI report design, automatic charts and the primary narrative.  Additional
    # connected datasets remain available as supporting inputs.
    primary_dataset_ref: str = ""
    # The report does not create this column; it records which grouping column
    # is expected in the selected grouped dataset.
    group_column: str = "_group_id"
    # Detailed, non-blocking evidence-quality audit produced by the friendly editor/runtime.
    quality_preflight: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def normalize_report_chart_limits(self) -> "ReportConfig":
        if self.maximum_chart_count < self.minimum_chart_count:
            self.maximum_chart_count = self.minimum_chart_count
        return self


class ExportConfig(AssistedConfig):
    format: Literal["csv", "xlsx", "json", "jsonl", "parquet", "html", "txt"] = "csv"
    file_name: str = ""
    include_index: bool = False


class PassthroughConfig(AssistedConfig):
    name: str = ""
    include_metadata: bool = True


CONFIG_MODELS: dict[str, type[NativeConfig]] = {
    "data_source": DataSourceConfig,
    "data_model": DataModelConfig,
    "column_mapping": ColumnMappingConfig,
    "value_mapping": ValueMappingConfig,
    "transform": TransformConfig,
    "filter": FilterConfig,
    "aggregation": AggregationConfig,
    "join": JoinConfig,
    "form_schema": FormSchemaConfig,
    "form_rules": FormRulesConfig,
    "form_publisher": FormPublisherConfig,
    "response_collector": ResponseCollectorConfig,
    "response_adapter": ResponseAdapterConfig,
    "grouping": GroupingConfig,
    "matching": MatchingConfig,
    "preliminary_assessment": PreliminaryAssessmentConfig,
    "chart": ChartConfig,
    "report": ReportConfig,
    "export": ExportConfig,
    "passthrough": PassthroughConfig,
}


def validate_block_config(implementation: str, config: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and normalise a complete built-in block configuration.

    Unknown implementations stay extensible and are returned unchanged.  Every
    implementation shipped by Ankieterm is strict and rejects deprecated keys.
    """

    key = str(implementation or "passthrough").strip().casefold()
    model = CONFIG_MODELS.get(key)
    raw = dict(config or {})
    if model is None:
        return raw
    return model.model_validate(raw).model_dump(mode="python")


def config_schema(implementation: str) -> dict[str, Any]:
    model = CONFIG_MODELS.get(str(implementation or "").strip().casefold())
    return model.model_json_schema() if model else {}


__all__ = [
    "CONFIG_MODELS",
    "AIAssistanceSettings",
    "AssistedConfig",
    "NativeConfig",
    "config_schema",
    "validate_block_config",
]
