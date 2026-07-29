"""Explicit, review-first AI assistance for every native block editor.

AI never runs merely because a provider is configured.  Every block stores an
explicit policy and the editor offers four modes: manual, deterministic local
assistant, AI preferred with a local fallback, and AI required without a
fallback.  Suggestions are represented as small JSON-Pointer changes, shown to
the user and validated against the strict block configuration before they can
be applied.

The module contains no Streamlit code.  It is therefore shared by the Block
Library, project-instance editors, tests and future non-graphical frontends.
"""

from __future__ import annotations

import ast
import hashlib
import json
import math
import re
import warnings
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

import pandas as pd

from survey_studio.ai import (
    AIService,
    AIServiceError,
    StructuredBlockConfigPlan,
    StructuredConfigChange,
)

from .ai_disclosure import configuration_diagnostic, usage_record
from .config_contracts import config_schema, validate_block_config
from .editor_support import dataframe_context
from .transform_aliases import (
    canonical_fill_strategy,
    canonical_operation_type,
    canonicalize_transform_operation,
    canonicalize_transform_operations,
    goal_requests_missing_row_removal,
)

AI_MODES = ("inherit", "manual", "local", "ai_preferred", "ai_required")
CONTEXT_SCOPES = ("schema_only", "profile", "sample_values")

MODE_LABELS = {
    "inherit": "Inherit the project default",
    "manual": "Manual only — never call AI",
    "local": "Local deterministic assistant — no external AI",
    "ai_preferred": "AI preferred — use local fallback when unavailable",
    "ai_required": "AI required — do not fall back silently",
}

CAPABILITIES: dict[str, tuple[str, ...]] = {
    "data_source": ("explain import settings", "validate the import contract", "suggest safe defaults"),
    "data_model": ("suggest data types", "suggest semantic roles", "identify nullable columns"),
    "column_mapping": ("suggest clear column names", "detect collisions", "explain schema changes"),
    "value_mapping": ("identify inconsistent categories", "suggest normalisation", "explain mappings"),
    "transform": ("suggest a cleaning pipeline", "plan missing-value handling", "identify data-quality risks"),
    "filter": ("translate a goal to Condition Tree/SQL", "explain the filter", "check likely selectivity"),
    "aggregation": ("suggest grouping columns", "suggest metrics", "explain the output grain"),
    "join": ("suggest compatible keys", "estimate relationship/cardinality", "warn about row multiplication"),
    "form_schema": ("draft a form", "suggest questions", "review clarity and completeness"),
    "form_rules": ("suggest validation rules", "suggest visibility logic", "review completion rules"),
    "form_publisher": ("review publication settings", "identify privacy risks", "suggest safe defaults"),
    "response_collector": ("review collection mode", "review human-input gates", "identify test/production mixing"),
    "response_adapter": ("suggest output naming", "review metadata fields", "explain tabular output"),
    "preliminary_assessment": ("draft a review rubric", "identify missing evidence", "explain score thresholds"),
    "grouping": ("suggest features and preprocessing", "suggest an algorithm", "review quality metrics"),
    "matching": ("suggest matching features", "choose similar/complementary/mixed", "review weights and limits"),
    "chart": ("plan several visualisations", "choose axes and legends", "review readability"),
    "report": ("design report sections", "draft evidence-based narrative", "plan visualisations"),
    "export": ("suggest a format", "suggest a safe file name", "review portability"),
    "passthrough": ("explain the artifact contract", "review naming", "identify missing metadata"),
}

DEFAULT_GOALS: dict[str, str] = {
    "data_source": "Review the import settings and suggest only changes supported by the detected file/data context.",
    "data_model": "Infer useful data types, semantic roles and nullable rules without changing column names.",
    "column_mapping": "Suggest concise, stable snake_case output names and avoid collisions.",
    "value_mapping": "Find inconsistent categorical labels and propose conservative normalisation mappings.",
    "transform": "Propose a minimal cleaning pipeline, especially safe missing-value handling, with no destructive step unless justified.",
    "filter": "Build a precise filter for the stated business condition and keep Tree, SQL and natural language consistent.",
    "aggregation": "Choose a clear output grain and a small set of useful aggregates.",
    "join": "Identify likely join keys and cardinality; avoid accidental many-to-many row multiplication.",
    "form_schema": "Draft a concise, user-friendly form that collects only data necessary for the stated purpose.",
    "form_rules": "Add clear validation and visibility rules without making the form impossible to complete.",
    "form_publisher": "Review publication, anonymity, token and expiration settings for safe operation.",
    "response_collector": "Choose a collection mode and human-input gate appropriate for production or testing.",
    "response_adapter": "Create a clean tabular response dataset with useful metadata and stable column names.",
    "preliminary_assessment": "Draft a transparent preliminary rubric and clearly require human review.",
    "grouping": "Suggest a defensible grouping configuration and explain how to evaluate the groups.",
    "matching": "Choose features and weights for a transparent similar, complementary or mixed ranking.",
    "chart": "Create a readable, multi-chart visual plan with titles, axes, legends and varied chart types.",
    "report": "Build an evidence-based report that separates facts, interpretation, risks and recommendations.",
    "export": "Choose a portable output format and a clear file name.",
    "passthrough": "Review the artifact name and metadata policy.",
}


# Credential-like fields are blocked by exact semantic names rather than by a
# broad substring test.  ``token_mode`` and ``deduplicate_by_token`` are normal
# business settings of form blocks and must remain editable by assistance.
_SECRET_FIELD_NAMES = frozenset(
    {
        "api_key",
        "apikey",
        "password",
        "passwd",
        "secret",
        "client_secret",
        "private_key",
        "access_token",
        "refresh_token",
        "bearer_token",
        "authorization",
        "auth_token",
    }
)
_SECRET_FIELD_SUFFIXES = (
    "_api_key",
    "_password",
    "_passwd",
    "_secret",
    "_private_key",
    "_access_token",
    "_refresh_token",
    "_auth_token",
)


def config_signature(value: Mapping[str, Any] | None) -> str:
    """Return a stable signature for persisted/draft block configurations."""

    payload = json.dumps(dict(value or {}), ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def pending_config_envelope(
    base_config: Mapping[str, Any] | None,
    draft_config: Mapping[str, Any] | None,
    *,
    source: str = "assistance",
    operation: str = "configuration proposal",
) -> dict[str, Any]:
    """Build a rerun-safe envelope for an applied but not yet saved draft.

    The base signature must always describe the persisted configuration that was
    visible when the proposal was generated.  It deliberately does *not* use the
    AI-policy widgets edited in the same Streamlit rerun.  This fixes the case
    where a user selected ``AI preferred``, generated a proposal and pressed
    Apply before saving the policy: the old implementation treated its own
    unsaved policy fields as an external revision and silently discarded the
    proposal on the next rerun.
    """

    base = deepcopy(dict(base_config or {}))
    draft = deepcopy(dict(draft_config or {}))
    return {
        "config": draft,
        "source_signature": config_signature(base),
        "draft_signature": config_signature(draft),
        "source": str(source or "assistance"),
        "operation": str(operation or "configuration proposal"),
    }


def resolve_pending_config(
    persisted_config: Mapping[str, Any] | None,
    envelope: Mapping[str, Any] | None,
) -> tuple[dict[str, Any], str]:
    """Resolve an editor draft envelope against current persisted state.

    Returns ``(configuration, state)`` where state is one of:

    - ``active``: the unsaved proposal remains applicable;
    - ``saved``: the surrounding Save action persisted the proposal;
    - ``stale``: another revision replaced the persisted configuration;
    - ``missing``: no usable proposal exists.
    """

    persisted = deepcopy(dict(persisted_config or {}))
    if not isinstance(envelope, Mapping):
        return persisted, "missing"
    draft_raw = envelope.get("config")
    if not isinstance(draft_raw, Mapping):
        return persisted, "missing"
    draft = deepcopy(dict(draft_raw))
    current_signature = config_signature(persisted)
    draft_signature = str(envelope.get("draft_signature") or config_signature(draft))
    source_signature = str(envelope.get("source_signature") or "")
    if current_signature == draft_signature:
        return persisted, "saved"
    if source_signature and source_signature != current_signature:
        return persisted, "stale"
    return draft, "active"


def _is_secret_field_name(name: str) -> bool:
    normalized = re.sub(r"[^a-z0-9_]+", "_", str(name or "").strip().casefold()).strip("_")
    return normalized in _SECRET_FIELD_NAMES or any(normalized.endswith(suffix) for suffix in _SECRET_FIELD_SUFFIXES)


@dataclass(slots=True)
class AssistanceExecution:
    plan: StructuredBlockConfigPlan
    source: str
    requested_ai: bool
    provider: str = ""
    model: str = ""
    error: str = ""
    diagnostic: dict[str, Any] | None = None
    repairs: list[str] = field(default_factory=list)
    proposal_validated: bool = False

    def disclosure(self, operation: str) -> dict[str, Any]:
        return usage_record(
            operation=operation,
            requested=self.requested_ai,
            source=self.source,
            provider=self.provider,
            model=self.model,
            error=self.error,
            availability=self.diagnostic or {},
        ).model_dump(mode="json")


def resolved_mode(config: Mapping[str, Any] | None, project_policy: Mapping[str, Any] | None = None) -> str:
    assistance = dict((config or {}).get("ai_assistance") or {})
    mode = str(assistance.get("mode") or "inherit").strip().casefold()
    if mode == "inherit":
        mode = str((project_policy or {}).get("mode") or "manual").strip().casefold()
    return mode if mode in AI_MODES and mode != "inherit" else "manual"


def resolved_context_scope(
    config: Mapping[str, Any] | None,
    project_policy: Mapping[str, Any] | None = None,
) -> str:
    assistance = dict((config or {}).get("ai_assistance") or {})
    scope = str(assistance.get("context_scope") or "").strip().casefold()
    if not scope:
        scope = str((project_policy or {}).get("context_scope") or "profile").strip().casefold()
    return scope if scope in CONTEXT_SCOPES else "profile"


def _safe_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _change(path: str, value: Any, reason: str, confidence: float = 0.85) -> StructuredConfigChange:
    return StructuredConfigChange(
        path=path,
        value_json=_safe_json(value),
        reason=reason,
        confidence=max(0.0, min(1.0, float(confidence))),
    )


_TRANSFORM_OPERATION_PATH = re.compile(r"^/operations/(?:\d+|-)(?:/(?:type|operation|strategy))?$")


_GROUPING_ALGORITHM_ALIASES = {
    "kmeans": "kmeans",
    "k_means": "kmeans",
    "k_mean": "kmeans",
    "kmeans_clustering": "kmeans",
    "mini_batch_kmeans": "mini_batch_kmeans",
    "minibatch_kmeans": "mini_batch_kmeans",
    "mini_batch": "mini_batch_kmeans",
    "agglomerative": "agglomerative",
    "agglomerative_clustering": "agglomerative",
    "hierarchical": "agglomerative",
    "hierarchical_clustering": "agglomerative",
    "dbscan": "dbscan",
    "density_based": "dbscan",
    "birch": "birch",
    "pycaret": "pycaret",
}

_GROUPING_METRIC_ALIASES = {
    "euclidean": "euclidean",
    "l2": "euclidean",
    "euclidean_distance": "euclidean",
    "manhattan": "manhattan",
    "l1": "manhattan",
    "cityblock": "manhattan",
    "cosine": "cosine",
    "cosine_distance": "cosine",
    "cosine_similarity": "cosine",
    "chebyshev": "chebyshev",
    "linf": "chebyshev",
    "minkowski": "minkowski",
}

_GROUPING_QUALITY_ALIASES = {
    "silhouette": "silhouette",
    "silhouette_score": "silhouette",
    "calinski_harabasz": "calinski_harabasz",
    "calinski_harabasz_score": "calinski_harabasz",
    "calinski_harabasz_index": "calinski_harabasz",
    "davies_bouldin": "davies_bouldin",
    "davies_bouldin_score": "davies_bouldin",
    "davies_bouldin_index": "davies_bouldin",
}


def _enum_token(value: Any) -> str:
    text = str(value or "").strip().casefold()
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text)
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return text


def _bool_value(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    token = _enum_token(value)
    if token in {"true", "yes", "on", "enabled", "1", "tak"}:
        return True
    if token in {"false", "no", "off", "disabled", "0", "nie"}:
        return False
    return value


def _number_value(value: Any, *, integer: bool) -> Any:
    if isinstance(value, bool):
        return value
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return value
    return int(number) if integer and number.is_integer() else number


def _canonicalize_grouping_change(path: str, value: Any) -> tuple[Any, list[str]]:
    repairs: list[str] = []
    original = value
    if path == "/algorithm":
        token = _enum_token(value)
        value = _GROUPING_ALGORITHM_ALIASES.get(token, token)
    elif path in {"/distance_metric", "/evaluation_distance_metric"}:
        token = _enum_token(value)
        value = _GROUPING_METRIC_ALIASES.get(token, token)
    elif path == "/selection_metric":
        token = _enum_token(value)
        value = _GROUPING_QUALITY_ALIASES.get(token, token)
    elif path == "/evaluation_metrics":
        raw_values = value if isinstance(value, list) else [value]
        value = [_GROUPING_QUALITY_ALIASES.get(_enum_token(item), _enum_token(item)) for item in raw_values]
    elif path == "/categorical_missing_strategy":
        token = _enum_token(value)
        value = {
            "mode": "most_frequent",
            "most_common": "most_frequent",
            "most_frequent_value": "most_frequent",
            "constant_value": "constant",
            "fixed": "constant",
        }.get(token, token)
    elif path == "/categorical_encoding":
        token = _enum_token(value)
        value = {
            "onehot": "one_hot",
            "one_hot_encoding": "one_hot",
            "dummy": "one_hot",
            "dummy_encoding": "one_hot",
            "label": "ordinal",
            "label_encoding": "ordinal",
        }.get(token, token)
    elif path == "/scaling_method":
        token = _enum_token(value)
        value = {
            "standard_scaler": "standard",
            "z_score": "standard",
            "zscore": "standard",
            "min_max": "minmax",
            "minmax_scaler": "minmax",
            "robust_scaler": "robust",
            "disabled": "none",
            "no_scaling": "none",
        }.get(token, token)
    elif path == "/initialization":
        token = _enum_token(value)
        value = {"kmeans_plus_plus": "k-means++", "k_means_plus_plus": "k-means++"}.get(token, token)
    elif path == "/linkage":
        value = _enum_token(value)
    elif path in {"/auto_select_clusters", "/scale", "/fallback_to_kmeans"}:
        value = _bool_value(value)
    elif path in {
        "/n_clusters", "/min_clusters", "/max_clusters", "/seed", "/max_iter",
        "/n_init", "/batch_size", "/min_samples", "/birch_branching_factor",
    }:
        value = _number_value(value, integer=True)
    elif path in {"/tolerance", "/eps", "/minkowski_p", "/birch_threshold"}:
        value = _number_value(value, integer=False)
    elif path in {"/feature_columns", "/exclude_columns"} and isinstance(value, str):
        value = [item.strip() for item in re.split(r"[,;\n]", value) if item.strip()]

    if value != original:
        repairs.append(f"{original!r} -> {value!r}")
    return value, repairs


def _canonicalize_assistance_plan(
    implementation: str,
    plan: StructuredBlockConfigPlan,
    *,
    goal: str,
) -> tuple[StructuredBlockConfigPlan, list[str]]:
    """Repair common provider vocabulary before the proposal reaches Pydantic.

    External models frequently use scikit-learn terms such as
    ``impute_categorical`` and ``most_frequent``.  Ankieterm deliberately
    persists the smaller native contract (``fillna`` and ``mode``).  The
    repair happens before the WYSIWYG proposal is rendered, so the user sees
    and edits the executable operation rather than an invalid JSON draft.
    """

    implementation_key = str(implementation or "").strip().casefold()
    if implementation_key not in {"transform", "grouping"}:
        return plan, []

    changes: list[StructuredConfigChange] = []
    repairs: list[str] = []
    for raw_change in list(plan.changes or []):
        path, value, reason, confidence = decode_change(raw_change)
        canonical_path = path
        local_repairs: list[str] = []

        if implementation_key == "grouping":
            value, local_repairs = _canonicalize_grouping_change(path, value)
        elif path == "/operations":
            value, local_repairs = canonicalize_transform_operations(value, goal=goal)
        elif re.fullmatch(r"/operations/(?:\d+|-)", path) and isinstance(value, Mapping):
            value, local_repairs = canonicalize_transform_operation(value, goal=goal)
        elif _TRANSFORM_OPERATION_PATH.fullmatch(path):
            if path.endswith("/operation"):
                canonical_path = path[: -len("operation")] + "type"
                local_repairs.append("JSON Pointer field 'operation' → 'type'")
            if canonical_path.endswith("/type"):
                original = str(value or "")
                value = canonical_operation_type(value)
                if value == "fillna" and goal_requests_missing_row_removal(goal):
                    value = "drop_missing_rows"
                if str(value) != original:
                    local_repairs.append(f"operation type {original!r} → {value!r}")
            elif canonical_path.endswith("/strategy"):
                original = str(value or "")
                value = canonical_fill_strategy(value)
                if str(value) != original:
                    local_repairs.append(f"fill strategy {original!r} → {value!r}")

        changes.append(_change(canonical_path, value, reason, confidence))
        repairs.extend(f"{canonical_path}: {item}" for item in local_repairs)

    warnings = list(plan.warnings or [])
    if repairs:
        subject = "transformation" if implementation_key == "transform" else "grouping"
        warnings.append(
            f"The assistant used non-native {subject} vocabulary. Ankieterm converted it to the executable contract before review: "
            + "; ".join(repairs)
        )
    return plan.model_copy(update={"changes": changes, "warnings": warnings}), repairs


def _validate_assistance_plan(
    implementation: str,
    config: Mapping[str, Any],
    plan: StructuredBlockConfigPlan,
    *,
    goal: str,
) -> tuple[StructuredBlockConfigPlan, list[str]]:
    canonical, repairs = _canonicalize_assistance_plan(implementation, plan, goal=goal)
    # Applying the complete proposal here catches structural paths and strict
    # contract mismatches before Streamlit tries to mount the native editor.
    apply_assistance_changes(implementation, config, canonical.changes)
    return canonical, repairs


def _snake_case(value: Any) -> str:
    text = str(value or "").strip()
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text)
    text = re.sub(r"[^0-9A-Za-zÀ-ž]+", "_", text, flags=re.UNICODE)
    text = re.sub(r"_+", "_", text).strip("_").casefold()
    if text and text[0].isdigit():
        text = f"field_{text}"
    return text or "field"


def _logical_type(series: pd.Series) -> str:
    if pd.api.types.is_bool_dtype(series.dtype):
        return "boolean"
    if pd.api.types.is_integer_dtype(series.dtype):
        return "integer"
    if pd.api.types.is_numeric_dtype(series.dtype):
        return "number"
    if pd.api.types.is_datetime64_any_dtype(series.dtype):
        return "datetime"
    non_null = series.dropna()
    if len(non_null):
        sample = non_null.astype(str).head(200)
        date_markers = sample.str.contains(r"[-/:]", regex=True).mean()
        if date_markers >= 0.5:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                date_like = pd.to_datetime(sample, errors="coerce").notna().mean()
            if date_like >= 0.9:
                return "datetime"
        unique = int(non_null.nunique(dropna=True))
        if unique <= max(20, int(math.sqrt(max(1, len(series))) * 2)):
            return "category"
    return "string"


def _semantic_role(column: str, series: pd.Series) -> str:
    name = str(column).casefold()
    if any(token in name for token in ("timestamp", "created_at", "updated_at", "date", "time")):
        return "timestamp"
    if name in {"id", "record_id", "customer_id", "respondent_id", "participant_id"} or name.endswith("_id"):
        return "identifier"
    if any(token in name for token in ("target", "label", "outcome", "churn", "response")):
        return "target"
    if name in {"group", "cluster", "segment", "_group_id"} or name.endswith("_group"):
        return "group"
    return "feature"


def _frame_columns(frame: pd.DataFrame | None) -> list[str]:
    return [str(column) for column in frame.columns] if isinstance(frame, pd.DataFrame) else []


def _local_plan(
    implementation: str,
    config: Mapping[str, Any],
    frame: pd.DataFrame | None,
    frames: Mapping[str, pd.DataFrame] | None,
    goal: str,
) -> StructuredBlockConfigPlan:
    implementation = str(implementation or "passthrough").strip().casefold()
    current = deepcopy(dict(config or {}))
    changes: list[StructuredConfigChange] = []
    warnings: list[str] = []
    explanation: list[str] = []
    columns = _frame_columns(frame)

    if implementation == "data_source":
        if current.get("format") in {None, ""}:
            changes.append(_change("/format", "auto", "Let the source reader detect the file format."))
        if "header" not in current:
            changes.append(_change("/header", True, "Most tabular uploads use the first row as column names.", 0.7))
        explanation.append("Reading and execution remain deterministic; the assistant only reviews the import contract.")

    elif implementation == "data_model" and isinstance(frame, pd.DataFrame):
        types = {str(column): _logical_type(frame[column]) for column in frame.columns}
        roles = {str(column): _semantic_role(str(column), frame[column]) for column in frame.columns}
        nullable = {str(column): bool(frame[column].isna().any()) for column in frame.columns}
        changes.extend(
            [
                _change("/types", types, "Inferred from pandas dtypes, cardinality and date-like values."),
                _change("/roles", roles, "Inferred conservatively from column names and data types."),
                _change("/nullable", nullable, "Columns containing missing values must be nullable."),
            ]
        )

    elif implementation == "column_mapping" and columns:
        mapping: dict[str, str] = {}
        used: set[str] = set()
        for column in columns:
            target = _snake_case(column)
            base = target
            suffix = 2
            while target in used:
                target = f"{base}_{suffix}"
                suffix += 1
            used.add(target)
            if target != column:
                mapping[column] = target
        if mapping:
            changes.append(_change("/mapping", mapping, "Normalise column names to unique snake_case identifiers."))
        else:
            explanation.append("Column names are already stable and no rename is necessary.")

    elif implementation == "value_mapping" and isinstance(frame, pd.DataFrame):
        mappings: dict[str, dict[str, Any]] = {}
        for column in frame.columns:
            series = frame[column]
            if not (pd.api.types.is_object_dtype(series.dtype) or isinstance(series.dtype, pd.CategoricalDtype)):
                continue
            values = [str(item) for item in series.dropna().unique().tolist()[:200]]
            canonical: dict[str, str] = {}
            for value in values:
                normalised = " ".join(value.split()).strip()
                key = normalised.casefold()
                if key in canonical and canonical[key] != value:
                    mappings.setdefault(str(column), {})[value] = canonical[key]
                else:
                    canonical[key] = normalised
                if normalised != value:
                    mappings.setdefault(str(column), {})[value] = normalised
        if mappings:
            changes.append(_change("/mappings", mappings, "Merge labels that differ only by whitespace or letter case."))
        else:
            explanation.append("No unambiguous whitespace/case duplicates were detected; semantic remapping needs a user goal.")

    elif implementation == "transform" and isinstance(frame, pd.DataFrame):
        operations = list(current.get("operations") or [])
        missing_columns = [str(column) for column in frame.columns if frame[column].isna().any()]
        remove_rows = goal_requests_missing_row_removal(goal)
        if remove_rows and missing_columns:
            additions = [
                {
                    "operation_id": "ai_drop_missing_rows",
                    "enabled": True,
                    "type": "drop_missing_rows",
                    "columns": missing_columns,
                    "how": "any",
                }
            ]
            reason = "Remove rows containing missing values in the requested columns, exactly as stated in the goal."
        else:
            existing_fill_columns = {
                str(column)
                for operation in operations
                if canonical_operation_type(operation.get("type") or "") == "fillna"
                for column in list(operation.get("columns") or [])
            }
            additions = []
            for column in frame.columns:
                if not frame[column].isna().any() or str(column) in existing_fill_columns:
                    continue
                if pd.api.types.is_numeric_dtype(frame[column].dtype):
                    strategy, value = "median", None
                else:
                    strategy, value = "constant", "<missing>"
                additions.append(
                    {
                        "operation_id": f"ai_fill_{_snake_case(column)}",
                        "enabled": True,
                        "type": "fillna",
                        "columns": [str(column)],
                        "strategy": strategy,
                        "value": value,
                        "add_indicator": True,
                    }
                )
            reason = "Add conservative missing-value operations while preserving an indicator of imputed cells."
        if additions:
            changes.append(_change("/operations", [*operations, *additions], reason))
        else:
            explanation.append("No untreated missing values were detected.")

    elif implementation == "filter":
        if goal.strip():
            # The deterministic NLP parser already used by the original
            # Ankieterm is invoked by the dedicated filter editor.  The generic
            # assistant records the goal so the user can continue there.
            changes.append(_change("/natural_language", goal.strip(), "Use the stated goal in the Tree/SQL/NL filter workspace."))
        else:
            warnings.append("Describe the business condition before asking for a filter suggestion.")

    elif implementation == "aggregation" and isinstance(frame, pd.DataFrame):
        categorical = [
            str(column)
            for column in frame.columns
            if _logical_type(frame[column]) == "category" and frame[column].nunique(dropna=True) <= 30
        ]
        numeric = [str(column) for column in frame.select_dtypes(include="number").columns]
        if categorical:
            changes.append(_change("/group_by", categorical[:2], "Use low-cardinality categorical columns as the output grain."))
        if numeric:
            changes.append(
                _change(
                    "/aggregations",
                    {column: ["count", "mean"] for column in numeric[:4]},
                    "Provide counts and means for the most relevant numeric fields.",
                )
            )

    elif implementation == "join":
        frame_map = dict(frames or {})
        if len(frame_map) >= 2:
            names = list(frame_map)
            left_name = str(current.get("left_dataset") or names[0])
            left_frame = frame_map[left_name] if left_name in frame_map else frame_map[names[0]]
            join_steps: list[dict[str, Any]] = []
            for right_name in names:
                if right_name == left_name:
                    continue
                right = frame_map[right_name]
                common = [str(column) for column in left_frame.columns if column in right.columns]
                likely = next((column for column in common if column.casefold().endswith("_id") or column.casefold() == "id"), None)
                if likely is None and common:
                    likely = common[0]
                if likely is None:
                    warnings.append(f"No common column was found between {left_name!r} and {right_name!r}.")
                    continue
                left_unique = bool(left_frame[likely].is_unique)
                right_unique = bool(right[likely].is_unique)
                relationship = (
                    "one_to_one" if left_unique and right_unique else
                    "one_to_many" if left_unique else
                    "many_to_one" if right_unique else
                    "many_to_many"
                )
                join_steps.append(
                    {
                        "right_dataset": right_name,
                        "how": "left",
                        "on": likely,
                        "left_on": None,
                        "right_on": None,
                        "suffixes": ["_left", "_right"],
                        "relationship": relationship,
                        "drop_right_keys": False,
                    }
                )
            if join_steps:
                changes.extend(
                    [
                        _change("/left_dataset", left_name, "Use the first available dataset as the base table."),
                        _change("/join_steps", join_steps, "Use common identifier-like columns and record the observed cardinality."),
                    ]
                )
        else:
            warnings.append("Connect at least two preview datasets before asking for join-key suggestions.")

    elif implementation == "form_schema":
        if goal.strip():
            current_schema = dict(current.get("form_schema") or {})
            if not str(current_schema.get("purpose") or "").strip():
                current_schema["purpose"] = goal.strip()
                changes.append(_change("/form_schema", current_schema, "Record the stated purpose before drafting questions."))
        warnings.append("Use the dedicated form AI button below to generate structured questions and review them before saving.")

    elif implementation == "form_rules":
        warnings.append("Rule suggestions need the connected form schema; review every generated rule because visibility logic can block completion.")

    elif implementation == "form_publisher":
        changes.extend(
            [
                _change("/token_mode", "optional", "Use optional tokens unless the process explicitly needs per-recipient access."),
                _change("/single_response", True, "Prevent accidental duplicate submissions by default."),
            ]
        )

    elif implementation == "response_collector":
        changes.extend(
            [
                _change("/collection_mode", "submitted_preferred", "Prefer real submitted responses while retaining a controlled fallback."),
                _change("/wait_for_submitted_responses", True, "Make human input an explicit gate for live forms."),
                _change("/generate_demo_responses", False, "Do not mix generated demo rows into a live collection gate."),
            ]
        )

    elif implementation == "response_adapter":
        changes.extend(
            [
                _change("/flatten_answers", True, "A flat dataset is easier to map, filter and report."),
                _change("/include_metadata", True, "Keep response identifiers and timestamps for lineage."),
            ]
        )

    elif implementation == "preliminary_assessment" and columns:
        criteria = []
        for index, column in enumerate(columns[:8], start=1):
            criteria.append(
                {
                    "criterion_id": f"criterion_{index}",
                    "label": f"Completeness of {column}",
                    "source_column": column,
                    "criterion_type": "presence",
                    "weight": 1.0,
                    "required": False,
                    "pass_score": 0.6,
                    "strength_message": f"The field {column} is present.",
                    "improvement_message": f"Complete or verify the field {column}.",
                }
            )
        changes.append(_change("/criteria", criteria, "Create a transparent presence-based starter rubric for human review.", 0.65))

    elif implementation == "grouping" and isinstance(frame, pd.DataFrame):
        candidates = [
            str(column)
            for column in frame.columns
            if _semantic_role(str(column), frame[column]) not in {"identifier", "timestamp", "target"}
        ]
        n_clusters = max(2, min(8, int(round(math.sqrt(max(2, len(frame))) / 2))))
        changes.extend(
            [
                _change("/feature_columns", candidates[:20], "Use non-identifier, non-time and non-target columns as candidate grouping features."),
                _change("/n_clusters", n_clusters, "Use a conservative starting cluster count based on dataset size; validate it with quality metrics.", 0.6),
                _change("/auto_select_clusters", True, "Compare several cluster counts instead of treating the initial value as final."),
                _change("/min_clusters", 2, "Start model comparison at two groups."),
                _change("/max_clusters", max(3, min(10, n_clusters + 3)), "Evaluate a bounded range to keep the run understandable."),
            ]
        )

    elif implementation == "matching" and isinstance(frame, pd.DataFrame):
        feature_columns = [
            str(column)
            for column in frame.columns
            if _semantic_role(str(column), frame[column]) not in {"identifier", "timestamp", "target"}
        ]
        id_column = next(
            (str(column) for column in frame.columns if _semantic_role(str(column), frame[column]) == "identifier"),
            "",
        )
        changes.append(_change("/feature_columns", feature_columns[:20], "Use descriptive non-ID columns for ranking."))
        if id_column:
            changes.append(_change("/id_column", id_column, "Use the detected stable identifier."))
        if "complement" in goal.casefold() or "uzupeł" in goal.casefold():
            changes.append(_change("/strategy", "complementary", "The requested goal explicitly mentions complementary matches."))
        elif "mixed" in goal.casefold() or "miesz" in goal.casefold():
            changes.append(_change("/strategy", "mixed", "The requested goal asks for a mixed ranking."))

    elif implementation == "chart":
        warnings.append("Use the dedicated chart planner below; it can create several editable Plotly specifications with titles, axes and legends.")
        if goal.strip():
            changes.append(_change("/ai_goal", goal.strip(), "Use the stated visual-analysis goal in the dedicated chart planner."))

    elif implementation == "report":
        if goal.strip():
            changes.append(_change("/ai_focus", goal.strip(), "Use the stated goal in AI Report Studio or the deterministic local report builder."))
        warnings.append("Datasets, charts and models remain explicit ProjectGraph connections; AI never creates hidden runtime inputs.")

    elif implementation == "export":
        if not str(current.get("format") or "").strip():
            changes.append(_change("/format", "csv", "CSV is a broadly portable default for tabular data."))
        if not str(current.get("file_name") or "").strip():
            changes.append(_change("/file_name", "ankieterm_export", "Use a clear, filesystem-safe base name."))

    elif implementation == "passthrough":
        if not str(current.get("name") or "").strip():
            changes.append(_change("/name", "artifact", "Give the forwarded artifact a clear name."))

    return StructuredBlockConfigPlan(
        summary=f"Deterministic assistance plan for {implementation}.",
        changes=changes,
        warnings=warnings,
        explanation=explanation,
    )


def _context_for_scope(
    frame: pd.DataFrame | None,
    frames: Mapping[str, pd.DataFrame] | None,
    scope: str,
) -> dict[str, Any]:
    output: dict[str, Any] = {"datasets": []}
    for name, item in dict(frames or {}).items():
        if not isinstance(item, pd.DataFrame):
            continue
        if scope == "schema_only":
            context = {
                "row_count": len(item),
                "columns": [
                    {"name": str(column), "dtype": str(item[column].dtype), "nullable": bool(item[column].isna().any())}
                    for column in item.columns
                ],
            }
        else:
            context = dataframe_context(item, max_top_values=8 if scope == "profile" else 15)
            if scope == "sample_values":
                context["sample_rows"] = item.head(5).where(pd.notna(item.head(5)), None).to_dict(orient="records")
        output["datasets"].append({"name": str(name), "context": context})
    if not output["datasets"] and isinstance(frame, pd.DataFrame):
        output["datasets"].append({"name": "dataset", "context": dataframe_context(frame)})
    return output


def execute_assistance(
    *,
    implementation: str,
    config: Mapping[str, Any],
    frame: pd.DataFrame | None,
    frames: Mapping[str, pd.DataFrame] | None,
    workspace_dir: Any,
    mode: str,
    goal: str,
    context_scope: str,
) -> AssistanceExecution:
    """Generate one reviewable and executable assistance plan.

    Every returned plan is canonicalised and applied to a copy of the current
    configuration before it is exposed to the UI.  Consequently an AI answer
    cannot look successful while later leaving an empty transformation
    pipeline merely because it used a foreign alias.
    """

    resolved = str(mode or "manual").strip().casefold()
    if resolved not in {"manual", "local", "ai_preferred", "ai_required"}:
        resolved = "manual"
    service = AIService(workspace_dir)
    diagnostic = configuration_diagnostic(service.config)

    def checked(
        plan: StructuredBlockConfigPlan,
        *,
        source: str,
        requested_ai: bool,
        error: str = "",
    ) -> AssistanceExecution:
        canonical, repairs = _validate_assistance_plan(
            implementation, config, plan, goal=goal
        )
        return AssistanceExecution(
            plan=canonical,
            source=source,
            requested_ai=requested_ai,
            provider=service.config.provider,
            model=service.config.model,
            error=error,
            diagnostic=diagnostic,
            repairs=repairs,
            proposal_validated=True,
        )

    if resolved == "manual":
        return checked(
            StructuredBlockConfigPlan(
                summary="Manual mode is active; no configuration proposal was generated.",
                changes=[],
                warnings=[],
                explanation=["The block will use only values entered by the user."],
            ),
            source="manual",
            requested_ai=False,
        )

    if resolved == "local":
        return checked(
            _local_plan(implementation, config, frame, frames, goal),
            source="local",
            requested_ai=False,
        )

    requested_ai = True
    if not service.available:
        detail = str(diagnostic.get("detail") or "AI is unavailable.")
        if resolved == "ai_required":
            return AssistanceExecution(
                plan=StructuredBlockConfigPlan(
                    summary="AI is required but is not configured.",
                    changes=[],
                    warnings=[detail],
                    explanation=[],
                ),
                source="none",
                requested_ai=True,
                provider=service.config.provider,
                model=service.config.model,
                error=detail,
                diagnostic=diagnostic,
                proposal_validated=True,
            )
        return checked(
            _local_plan(implementation, config, frame, frames, goal),
            source="local",
            requested_ai=True,
            error=detail,
        )

    try:
        ai_plan = service.plan_block_configuration(
            implementation=implementation,
            request=goal,
            current_config=dict(config or {}),
            config_schema=_simplified_schema(config_schema(implementation)),
            context=_context_for_scope(frame, frames, context_scope),
        )
        return checked(ai_plan, source="ai", requested_ai=requested_ai)
    except Exception as exc:
        ai_error = str(exc)
        if resolved == "ai_required":
            return AssistanceExecution(
                plan=StructuredBlockConfigPlan(
                    summary="The required AI request failed; no fallback was applied.",
                    changes=[],
                    warnings=[ai_error],
                    explanation=[],
                ),
                source="none",
                requested_ai=True,
                provider=service.config.provider,
                model=service.config.model,
                error=ai_error,
                diagnostic=diagnostic,
                proposal_validated=False,
            )

        # A provider response can be structurally invalid even though the local
        # deterministic assistant remains usable.  Validate the fallback too;
        # if it fails, surface the combined error instead of pretending that a
        # usable proposal exists.
        try:
            return checked(
                _local_plan(implementation, config, frame, frames, goal),
                source="local",
                requested_ai=True,
                error=ai_error,
            )
        except Exception as fallback_exc:
            combined = f"AI proposal failed: {ai_error}; local fallback failed: {fallback_exc}"
            return AssistanceExecution(
                plan=StructuredBlockConfigPlan(
                    summary="No valid assistance proposal could be produced.",
                    changes=[],
                    warnings=[combined],
                    explanation=[],
                ),
                source="none",
                requested_ai=True,
                provider=service.config.provider,
                model=service.config.model,
                error=combined,
                diagnostic=diagnostic,
                proposal_validated=False,
            )


def _simplified_schema(schema: Mapping[str, Any]) -> dict[str, Any]:
    """Keep the provider context compact while preserving allowed fields."""

    properties = dict(schema.get("properties") or {})
    output: dict[str, Any] = {"type": "object", "properties": {}}
    for name, raw in properties.items():
        if name == "ai_assistance":
            continue
        item = dict(raw or {})
        compact = {key: item[key] for key in ("type", "enum", "default", "minimum", "maximum") if key in item}
        if "$ref" in item:
            compact["$ref"] = item["$ref"]
        if "items" in item:
            compact["items"] = item["items"]
        if "anyOf" in item:
            compact["anyOf"] = item["anyOf"]
        output["properties"][name] = compact
    return output


def _json_compatible_literal(value: Any) -> Any:
    if isinstance(value, tuple):
        return [_json_compatible_literal(item) for item in value]
    if isinstance(value, list):
        return [_json_compatible_literal(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_compatible_literal(item) for key, item in value.items()}
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _decode_provider_value(raw: str, *, path: str) -> Any:
    """Decode value_json while tolerating unquoted scalar enum values."""

    text = str(raw or "").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError as json_exc:
        if not text:
            return ""
        try:
            literal = ast.literal_eval(text)
        except (SyntaxError, ValueError):
            if text[:1] in {"{", "[", '"', "'"} or text[-1:] in {"}", "]"}:
                raise ValueError(f"Invalid JSON value for {path}: {json_exc}") from json_exc
            return text
        return _json_compatible_literal(literal)


def decode_change(change: StructuredConfigChange | Mapping[str, Any]) -> tuple[str, Any, str, float]:
    item = change if isinstance(change, StructuredConfigChange) else StructuredConfigChange.model_validate(change)
    value = _decode_provider_value(item.value_json, path=item.path)
    return item.path, value, item.reason, float(item.confidence)


def _pointer_tokens(path: str) -> list[str]:
    text = str(path or "").strip()
    if not text.startswith("/"):
        raise ValueError("Assistance change paths must be JSON Pointers beginning with '/'.")
    tokens = text.split("/")[1:]
    return [token.replace("~1", "/").replace("~0", "~") for token in tokens]


def _set_pointer(document: Any, path: str, value: Any) -> None:
    tokens = _pointer_tokens(path)
    if not tokens:
        raise ValueError("Replacing the entire configuration is not allowed.")
    if tokens[0] == "ai_assistance":
        raise ValueError("The assistant cannot modify its own policy.")

    current = document
    for position, token in enumerate(tokens[:-1]):
        next_token = tokens[position + 1]
        if isinstance(current, list):
            index = int(token)
            if index < 0 or index > len(current):
                raise IndexError(f"List index out of range in {path!r}.")
            if index == len(current):
                current.append([] if next_token == "-" or next_token.isdigit() else {})
            current = current[index]
        elif isinstance(current, dict):
            if token not in current or not isinstance(current[token], (dict, list)):
                current[token] = [] if next_token == "-" or next_token.isdigit() else {}
            current = current[token]
        else:
            raise TypeError(f"Cannot traverse {path!r} through a scalar value.")

    final = tokens[-1]
    if _is_secret_field_name(final):
        raise ValueError("AI assistance cannot write credentials or secrets.")
    if isinstance(current, list):
        if final == "-":
            current.append(deepcopy(value))
        else:
            index = int(final)
            if index < 0 or index > len(current):
                raise IndexError(f"List index out of range in {path!r}.")
            if index == len(current):
                current.append(deepcopy(value))
            else:
                current[index] = deepcopy(value)
    elif isinstance(current, dict):
        current[final] = deepcopy(value)
    else:
        raise TypeError(f"Cannot set {path!r} on a scalar value.")


def apply_assistance_changes(
    implementation: str,
    config: Mapping[str, Any],
    changes: Iterable[StructuredConfigChange | Mapping[str, Any]],
) -> dict[str, Any]:
    """Apply selected changes and validate the complete strict block contract."""

    result = deepcopy(dict(config or {}))
    for raw in changes:
        path, value, _reason, _confidence = decode_change(raw)
        _set_pointer(result, path, value)
    return validate_block_config(implementation, result)


def current_value(config: Mapping[str, Any], path: str) -> Any:
    current: Any = config
    for token in _pointer_tokens(path):
        if isinstance(current, Mapping):
            current = current.get(token)
        elif isinstance(current, list):
            try:
                current = current[int(token)]
            except (ValueError, IndexError):
                return None
        else:
            return None
    return current


__all__ = [
    "AI_MODES",
    "CAPABILITIES",
    "CONTEXT_SCOPES",
    "DEFAULT_GOALS",
    "MODE_LABELS",
    "AssistanceExecution",
    "apply_assistance_changes",
    "config_signature",
    "current_value",
    "pending_config_envelope",
    "resolve_pending_config",
    "execute_assistance",
    "resolved_context_scope",
    "resolved_mode",
]
