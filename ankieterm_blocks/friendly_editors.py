"""User-friendly editors for reusable block definitions and project instances.

The persisted block contract is JSON, but JSON is deliberately not the primary
editing experience. Every built-in implementation owns a dedicated form/table
editor in the new platform. Mature Ankieterm algorithms are called directly as
services; no editor renders or wraps a panel from the pre-block application.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import pandas as pd
import streamlit as st

from core.ai_provider_config import (
    provider_snapshot,
    resolve_ai_env_path,
    save_ai_provider_configuration,
)
from core.i18n import _tr
from survey_studio.source_management import SourceManager

from .ai_disclosure import configuration_diagnostic, merge_usage_records, usage_record
from .ai_history import (
    append_assistance_attempt,
    make_assistance_attempt,
    publish_assistance_attempt,
    read_assistance_attempts,
)
from .ai_assistance import (
    AI_MODES,
    CAPABILITIES,
    CONTEXT_SCOPES,
    DEFAULT_GOALS,
    MODE_LABELS,
    apply_assistance_changes,
    config_signature,
    current_value,
    execute_assistance,
    pending_config_envelope,
    resolve_pending_config,
    resolved_context_scope,
    resolved_mode,
)
from .assistance_application import (
    apply_chart_plan,
    apply_chart_suggestion,
    apply_form_draft,
    apply_report_chart_plan,
    apply_report_narrative,
    canonical_chart_spec,
)
from .assistance_review import (
    change_by_path,
    change_with_value,
    column_mapping_collisions,
    column_mapping_from_review_rows,
    column_mapping_review_rows,
    compact_display,
    data_model_review_rows,
    data_model_values_from_review_rows,
    decode_proposal_changes,
    friendly_field_label,
    records_for_table,
    top_level_changes_from_draft,
    value_mapping_review_rows,
    value_mappings_from_review_rows,
)
from .assessment import evaluate_preliminary_assessment
from .chart_design import (
    chart_quick_editor_rows,
    chart_specs_from_quick_editor,
    complete_chart_plan,
    normalize_chart_orientation,
    repair_chart_spec,
)
from .dataset_context import (
    detect_group_column,
    select_primary_frame,
    set_shared_primary_dataset_ref,
    shared_primary_dataset_ref,
)
from .data_mapping import (
    apply_column_mapping_frame,
    apply_value_mapping_frame,
    column_mapping_from_rows,
    normalise_value_mappings,
    migrate_value_mapping_columns,
    value_key,
    value_mapping_for_column_from_rows,
)
from .data_transformations import (
    DATE_PARTS,
    FILL_STRATEGIES,
    SUPPORTED_TRANSFORM_OPERATIONS,
    apply_transform_operations,
    normalise_transform_operations,
)
from .grouping_engine import (
    SUPPORTED_CATEGORICAL_ENCODERS,
    SUPPORTED_DISTANCE_METRICS,
    SUPPORTED_EVALUATION_METRICS,
    SUPPORTED_GROUPING_ALGORITHMS,
    SUPPORTED_SCALERS,
    fit_grouping_encoder,
    fit_grouping_model,
    resolve_grouping_features,
)
from .grouping_quality import grouping_metric_rows
from .config_contracts import validate_block_config
from .editor_patterns import (
    AIAssistanceDecorator,
    BlockEditorBridge,
    MethodEditorImplementor,
    ConfigIsolationDecorator,
    ErrorBoundaryDecorator,
    InputContractDecorator,
    RequiredInputsDecorator,
)

from .editor_support import (
    ARTIFACT_TYPES,
    clean_text,
    dataframe_context,
    dataframe_for_display,
    split_text,
    value_mappings_from_rows,
    value_mappings_to_rows,
)
from .models import PortSpec

DTYPE_OPTIONS = ["auto", "string", "integer", "number", "boolean", "date", "datetime", "category"]
ROLE_OPTIONS = ["feature", "identifier", "target", "label", "timestamp", "group", "ignore", "metadata"]
JOIN_TYPES = ["left", "inner", "right", "outer", "cross"]
TRANSFORM_OPERATIONS = list(SUPPORTED_TRANSFORM_OPERATIONS)
AGGREGATIONS = ["count", "sum", "mean", "median", "min", "max", "std", "nunique", "first", "last"]
CHART_TYPES = ["bar", "horizontal_bar", "line", "area", "scatter", "histogram", "box", "pie", "heatmap"]
REPORT_SECTION_DEFAULTS = [
    {"key": "executive_summary", "title": "Podsumowanie zarządcze", "enabled": True, "instructions": "", "order": 10},
    {"key": "methodology", "title": "Metodyka i zakres", "enabled": True, "instructions": "", "order": 20},
    {"key": "data_quality", "title": "Jakość danych", "enabled": True, "instructions": "", "order": 30},
    {"key": "key_metrics", "title": "Kluczowe statystyki", "enabled": True, "instructions": "", "order": 40},
    {"key": "visualizations", "title": "Wizualizacje", "enabled": True, "instructions": "", "order": 50},
    {"key": "ai_interpretation", "title": "Interpretacja analityczna", "enabled": True, "instructions": "", "order": 60},
    {"key": "evaluator_assessment", "title": "Ocena z perspektywy profilu", "enabled": True, "instructions": "", "order": 70},
    {"key": "findings", "title": "Najważniejsze wnioski", "enabled": True, "instructions": "", "order": 80},
    {"key": "risks", "title": "Ryzyka i kontrargumenty", "enabled": True, "instructions": "", "order": 90},
    {"key": "recommendations", "title": "Rekomendacje", "enabled": True, "instructions": "", "order": 100},
    {"key": "follow_up_questions", "title": "Pytania do dalszej analizy", "enabled": True, "instructions": "", "order": 110},
    {"key": "appendix", "title": "Aneks techniczny", "enabled": False, "instructions": "", "order": 120},
]

FORM_QUESTION_TEMPLATES: dict[str, dict[str, Any]] = {
    "short_text": {"label": "Nowe pytanie tekstowe", "field_type": "text", "required": False, "options": []},
    "long_text": {"label": "Nowe pytanie opisowe", "field_type": "textarea", "required": False, "options": []},
    "single_choice": {"label": "Nowe pytanie jednokrotnego wyboru", "field_type": "single_choice", "required": False, "options": ["Opcja 1", "Opcja 2"]},
    "multiple_choice": {"label": "Nowe pytanie wielokrotnego wyboru", "field_type": "multiple_choice", "required": False, "options": ["Opcja 1", "Opcja 2"]},
    "select": {"label": "Nowa lista wyboru", "field_type": "select", "required": False, "options": ["Opcja 1", "Opcja 2"]},
    "rating": {"label": "Nowa ocena", "field_type": "rating", "required": False, "options": ["1", "2", "3", "4", "5"]},
    "number": {"label": "Nowe pytanie liczbowe", "field_type": "number", "required": False, "options": []},
    "date": {"label": "Nowe pytanie o datę", "field_type": "date", "required": False, "options": []},
    "email": {"label": "Adres e-mail", "field_type": "email", "required": False, "options": []},
}


def _key(prefix: str, suffix: str) -> str:
    return f"{prefix}::{suffix}"


def _assistant_mode(prefix: str, config: Mapping[str, Any] | None = None) -> str:
    """Return the resolved mode written by the universal assistance panel."""

    value = str(st.session_state.get(_key(prefix, "ai_assistance.effective_mode")) or "").strip().casefold()
    if value in {"manual", "local", "ai_preferred", "ai_required"}:
        return value
    raw = dict((config or {}).get("ai_assistance") or {})
    fallback = str(raw.get("mode") or "manual").strip().casefold()
    return fallback if fallback in {"manual", "local", "ai_preferred", "ai_required"} else "manual"


def _append_assistance_disclosure(
    config: dict[str, Any],
    *,
    operation: str,
    requested: bool,
    source: str,
    provider: str = "",
    model: str = "",
    error: str = "",
    availability: Mapping[str, Any] | None = None,
) -> None:
    assistance = deepcopy(dict(config.get("ai_assistance") or {}))
    assistance["last_source"] = source if source in {"none", "manual", "local", "ai"} else "local"
    assistance["last_provider"] = provider
    assistance["last_model"] = model
    assistance["last_error"] = error
    assistance["disclosure"] = merge_usage_records(
        assistance.get("disclosure"),
        [
            usage_record(
                operation=operation,
                requested=requested,
                source=source,
                provider=provider,
                model=model,
                error=error,
                availability=availability or {},
            ).model_dump(mode="json")
        ],
    )
    config["ai_assistance"] = assistance


def _assistance_identity(context: "BlockEditorContext") -> tuple[str, str]:
    options = dict(context.ui_options or {})
    instance_id = str(options.get("instance_id") or "").strip()
    definition_id = str(options.get("definition_id") or "").strip()
    project_id = str(options.get("project_id") or "").strip()
    if instance_id:
        return "block_instance", f"{project_id}:{instance_id}" if project_id else instance_id
    if definition_id:
        return "block_definition", definition_id
    return "block_editor", hashlib.sha256(context.key_prefix.encode("utf-8")).hexdigest()[:16]


def _assistance_history_path(context: "BlockEditorContext") -> Path:
    configured = str((context.ui_options or {}).get("assistance_history_path") or "").strip()
    return Path(configured) if configured else context.workspace_dir / "ai_assistance_history.jsonl"


def _read_assistance_attempts(context: "BlockEditorContext", *, limit: int = 100) -> list[dict[str, Any]]:
    return read_assistance_attempts(_assistance_history_path(context), limit=limit)


def _record_assistance_attempt(
    context: "BlockEditorContext",
    *,
    phase: str,
    source: str,
    requested_ai: bool,
    provider: str = "",
    model: str = "",
    outcome: str = "",
    error: str = "",
    summary: str = "",
    repairs: Iterable[str] | None = None,
    attempt_id: str = "",
) -> dict[str, Any]:
    """Persist one attempt and publish it to the existing EventBus."""

    object_type, object_id = _assistance_identity(context)
    options = dict(context.ui_options or {})
    record = make_assistance_attempt(
        implementation=context.implementation,
        phase=phase,
        source=source,
        requested_ai=requested_ai,
        provider=provider,
        model=model,
        outcome=outcome,
        error=error,
        summary=summary,
        repairs=repairs,
        attempt_id=attempt_id,
        project_id=str(options.get("project_id") or ""),
        instance_id=str(options.get("instance_id") or ""),
        definition_id=str(options.get("definition_id") or ""),
    )
    history_key = _key(context.key_prefix, "ai_assistance.attempt_history")
    session_records = list(st.session_state.get(history_key) or [])
    if not any(
        str(item.get("attempt_id") or "") == record["attempt_id"]
        for item in session_records
        if isinstance(item, Mapping)
    ):
        session_records.append(record)
        st.session_state[history_key] = session_records[-100:]
        append_assistance_attempt(_assistance_history_path(context), record)
    publish_assistance_attempt(record, object_type=object_type, object_id=object_id)
    return record


def _record_assistance_failure_once(
    context: "BlockEditorContext",
    *,
    phase: str,
    error: Exception | str,
    token: str,
) -> None:
    marker = _key(context.key_prefix, f"ai_assistance.history_once.{phase}.{token}")
    if st.session_state.get(marker):
        return
    st.session_state[marker] = True
    assistance = dict(context.config.get("ai_assistance") or {})
    _record_assistance_attempt(
        context,
        phase=phase,
        source=str(assistance.get("last_source") or "none"),
        requested_ai=str(assistance.get("mode") or "").casefold() in {"ai_preferred", "ai_required"},
        provider=str(assistance.get("last_provider") or ""),
        model=str(assistance.get("last_model") or ""),
        outcome="failed",
        error=str(error),
        attempt_id=f"{phase}:{token}",
    )


def _queue_specialized_editor_draft(
    prefix: str,
    namespace: str,
    config: Mapping[str, Any],
    *,
    source: str,
    operation: str,
    change_count: int = 1,
) -> None:
    """Queue a full strict draft without deleting unrelated widget values.

    Older revisions cleared every widget under the editor prefix before a
    chart/form/report proposal was applied.  On dynamic Streamlit forms this
    could reorder rows, erase values or revive stale defaults.  A dedicated
    draft generation now mounts only the affected semantic editor under a fresh
    namespace; all other form and AI-policy state remains untouched.
    """

    pending_key = _key(prefix, f"{namespace}.pending_config")
    notice_key = _key(prefix, f"{namespace}.pending_notice")
    generation_key = _key(prefix, f"{namespace}.widget_generation")
    draft = deepcopy(dict(config or {}))
    st.session_state[pending_key] = draft
    st.session_state[generation_key] = config_signature(draft)[:14]
    st.session_state[notice_key] = {
        "source": str(source or "assistant"),
        "operation": str(operation or "configuration proposal"),
        "change_count": max(0, int(change_count)),
    }


def _consume_specialized_editor_draft(
    prefix: str,
    namespace: str,
    config: Mapping[str, Any] | None,
) -> tuple[dict[str, Any], str]:
    """Consume a specialised draft and return its stable widget namespace."""

    pending = st.session_state.pop(_key(prefix, f"{namespace}.pending_config"), None)
    result = deepcopy(dict(pending if isinstance(pending, Mapping) else (config or {})))
    generation = str(
        st.session_state.get(_key(prefix, f"{namespace}.widget_generation")) or ""
    ).strip()
    effective_prefix = f"{prefix}::draft::{generation}" if generation else prefix
    notice = st.session_state.pop(_key(prefix, f"{namespace}.pending_notice"), None)
    if isinstance(notice, Mapping):
        st.success(
            _tr(
                "Applied {count} suggested change(s) from {source} to the editor draft ({operation}). Review the normal fields and use Save parameters to persist them.",
                count=int(notice.get("change_count") or 0),
                source=str(notice.get("source") or "assistant").upper(),
                operation=str(notice.get("operation") or "configuration proposal"),
            )
        )
    return result, effective_prefix


def _index(options: list[Any], value: Any, default: int = 0) -> int:
    try:
        return options.index(value)
    except ValueError:
        return max(0, min(default, len(options) - 1)) if options else 0


def _safe_rerun() -> None:
    """Use the available Streamlit rerun API without catching its signal."""

    rerun = getattr(st, "rerun", None)
    if callable(rerun):
        rerun()
        return
    legacy_rerun = getattr(st, "experimental_rerun", None)
    if callable(legacy_rerun):
        legacy_rerun()


def _json_hash(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _lines(values: Iterable[Any] | None) -> str:
    return "\n".join(str(value) for value in (values or []) if str(value).strip())


def _parse_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (bool, int, float, list, dict)):
        return value
    text = str(value).strip()
    if not text:
        return ""
    folded = text.casefold()
    if folded in {"true", "tak", "yes"}:
        return True
    if folded in {"false", "nie", "no"}:
        return False
    if folded in {"null", "none", "brak"}:
        return None
    try:
        return json.loads(text)
    except Exception:
        pass
    try:
        return float(text.replace(",", ".")) if any(char in text for char in ".,eE") else int(text)
    except Exception:
        return text


def _frame_columns(frame: pd.DataFrame | None) -> list[str]:
    return [str(column) for column in frame.columns] if isinstance(frame, pd.DataFrame) else []


def _normalise_frame_map(
    frame: pd.DataFrame | None,
    frames: Mapping[str, pd.DataFrame] | None,
) -> dict[str, pd.DataFrame]:
    output: dict[str, pd.DataFrame] = {}
    for name, value in dict(frames or {}).items():
        if isinstance(value, pd.DataFrame):
            output[str(name)] = value
    if isinstance(frame, pd.DataFrame) and not output:
        output["dataset"] = frame
    return output


def reset_editor_state(prefix: str) -> None:
    """Remove only widget/session keys owned by one friendly editor."""

    for key in list(st.session_state):
        if str(key).startswith(f"{prefix}::"):
            st.session_state.pop(key, None)


def _editor_mapping_draft(
    prefix: str,
    name: str,
    initial: Mapping[str, Any] | None,
) -> tuple[str, dict[str, Any]]:
    """Return a rerun-stable mapping draft owned by one friendly editor.

    Streamlit reruns the whole script when a data-editor cell or the selected
    mapping column changes.  Rebuilding the draft only from persisted config on
    every rerun used to discard edits made in another column before the outer
    ``Save parameters`` button was pressed.  The base signature changes after a
    real save (the project instance revision is also part of ``prefix``), while
    normal widget reruns keep the current draft intact.
    """

    state_key = _key(prefix, f"{name}.draft")
    signature_key = _key(prefix, f"{name}.base_signature")
    canonical = deepcopy(dict(initial or {}))
    signature = _json_hash(canonical)
    if state_key not in st.session_state or st.session_state.get(signature_key) != signature:
        st.session_state[state_key] = canonical
        st.session_state[signature_key] = signature
    current = st.session_state.get(state_key)
    if not isinstance(current, Mapping):
        current = canonical
        st.session_state[state_key] = current
    return state_key, deepcopy(dict(current))


def _store_editor_mapping_draft(state_key: str, value: Mapping[str, Any] | None) -> dict[str, Any]:
    canonical = deepcopy(dict(value or {}))
    st.session_state[state_key] = canonical
    return canonical


def ports_editor(
    ports: list[PortSpec],
    *,
    key_prefix: str,
    label: str,
    disabled: bool = False,
) -> list[PortSpec]:
    """Edit typed ports as a table; malformed blank rows are ignored."""

    rows = [
        {
            _tr("Name"): port.name,
            _tr("Artifact type"): port.artifact_type,
            _tr("Required"): bool(port.required),
            _tr("Multiple"): bool(port.multiple),
            _tr("Accepted alternatives"): ", ".join(port.accepts),
            _tr("Description"): port.description,
        }
        for port in ports
    ]
    edited = st.data_editor(
        rows,
        key=_key(key_prefix, f"ports::{label}"),
        num_rows="dynamic",
        width='stretch',
        disabled=disabled,
        column_config={
            _tr("Artifact type"): st.column_config.SelectboxColumn(options=ARTIFACT_TYPES, required=True),
            _tr("Required"): st.column_config.CheckboxColumn(),
            _tr("Multiple"): st.column_config.CheckboxColumn(),
        },
        hide_index=True,
    )
    if isinstance(edited, pd.DataFrame):
        edited_rows = edited.to_dict(orient="records")
    else:
        edited_rows = list(edited or [])
    result: list[PortSpec] = []
    for row in edited_rows:
        name = clean_text(row.get(_tr("Name")))
        artifact_type = clean_text(row.get(_tr("Artifact type")))
        if not name and not artifact_type:
            continue
        if not name:
            continue
        result.append(
            PortSpec(
                name=name,
                artifact_type=artifact_type or "dataset",
                required=bool(row.get(_tr("Required"), True)),
                multiple=bool(row.get(_tr("Multiple"), False)),
                accepts=split_text(row.get(_tr("Accepted alternatives"))),
                description=clean_text(row.get(_tr("Description"))),
            )
        )
    return result


def render_preview_dataset(
    frame: pd.DataFrame | None,
    *,
    title: str = "Podgląd danych",
    expanded: bool = False,
) -> None:
    if not isinstance(frame, pd.DataFrame):
        st.info(_tr("Select or connect a dataset to see columns, preview and suggestions."))
        return
    c1, c2, c3 = st.columns(3)
    c1.metric(_tr("Records"), len(frame))
    c2.metric(_tr("Columns"), len(frame.columns))
    c3.metric(_tr("Missing values"), int(frame.isna().sum().sum()))
    with st.expander(_tr(title), expanded=expanded):
        display_frame, aliases = dataframe_for_display(frame.head(200))
        if aliases:
            renamed = ", ".join(f"{item['original']} → {item['display']}" for item in aliases)
            st.warning(
                _tr(
                    "Duplicate column names were detected. Temporary display aliases were applied: {aliases}",
                    aliases=renamed,
                )
            )
        st.dataframe(display_frame, width='stretch', hide_index=True)


def _source_type_for_name(name: str, configured: str = "auto") -> str:
    configured = str(configured or "auto").strip().casefold()
    if configured not in {"", "auto"}:
        return {"xlsx": "excel", "xls": "excel", "ndjson": "jsonl"}.get(configured, configured)
    suffix = Path(str(name or "source.csv")).suffix.casefold()
    return {
        ".csv": "csv",
        ".txt": "csv",
        ".tsv": "csv",
        ".xlsx": "excel",
        ".xls": "excel",
        ".xlsm": "excel",
        ".json": "json",
        ".jsonl": "jsonl",
        ".ndjson": "jsonl",
        ".parquet": "parquet",
        ".pq": "parquet",
    }.get(suffix, "csv")


def _application_root(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    for candidate in (resolved, *resolved.parents):
        if (candidate / "ankieterm_blocks").is_dir() and (candidate / "core").is_dir():
            return candidate
    return resolved


def _portable_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def _save_uploaded_source(data: bytes, filename: str, workspace: Path) -> tuple[Path, str]:
    """Store one uploaded source under a content-addressed, portable path."""

    digest = hashlib.sha256(data).hexdigest()
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(filename or "source.csv").name).strip("._") or "source.csv"
    target_dir = workspace.expanduser().resolve() / "uploads" / digest[:16]
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / safe_name
    if not target.exists() or target.stat().st_size != len(data):
        fd, temp_name = tempfile.mkstemp(prefix=f".{safe_name}.", suffix=".tmp", dir=target_dir)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, target)
        finally:
            Path(temp_name).unlink(missing_ok=True)
    return target, digest


def _logical_dtype(series: pd.Series) -> str:
    non_null = series.dropna()
    if pd.api.types.is_bool_dtype(series.dtype):
        return "boolean"
    if pd.api.types.is_integer_dtype(series.dtype):
        return "integer"
    if pd.api.types.is_numeric_dtype(series.dtype):
        return "number"
    if pd.api.types.is_datetime64_any_dtype(series.dtype):
        return "datetime"
    if non_null.empty:
        return "string"
    text = non_null.astype(str).str.strip()
    folded = text.str.casefold()
    if folded.isin({"true", "false", "yes", "no", "tak", "nie", "0", "1"}).mean() >= 0.95:
        return "boolean"
    numeric = pd.to_numeric(text.str.replace(",", ".", regex=False), errors="coerce")
    if float(numeric.notna().mean()) >= 0.95:
        integral = numeric.dropna().map(float.is_integer).all()
        return "integer" if integral else "number"
    dates = pd.to_datetime(text, errors="coerce", dayfirst=True)
    if float(dates.notna().mean()) >= 0.95:
        has_time = text.str.contains(r"\d{1,2}:\d{2}", regex=True).any()
        return "datetime" if has_time else "date"
    unique = int(non_null.nunique(dropna=True))
    return "category" if unique <= min(50, max(12, int(len(non_null) * 0.2))) else "string"


def _schema_rows(frame: pd.DataFrame, configured: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    configured = dict(configured or {})
    rows: list[dict[str, Any]] = []
    for column in frame.columns:
        series = frame[column]
        samples = [str(value) for value in series.dropna().head(3).tolist()]
        rows.append(
            {
                _tr("Column"): str(column),
                _tr("Detected pandas type"): str(series.dtype),
                _tr("Logical type"): str(configured.get(str(column)) or _logical_dtype(series)),
                _tr("Missing values"): int(series.isna().sum()),
                _tr("Distinct values"): int(series.nunique(dropna=True)),
                _tr("Examples"): " · ".join(samples),
            }
        )
    return rows


def _source_manager_read_config(result: Mapping[str, Any], *, filename: str = "source.csv") -> dict[str, Any]:
    separator = result.get("separator") or ("\t" if Path(filename).suffix.casefold() == ".tsv" else ",")
    if separator == "\\t":
        separator = "\t"
    return {
        "delimiter": str(separator),
        "encoding": str(result.get("encoding") or "utf-8"),
        "header": bool(result.get("header", True)),
        "decimal": str(result.get("decimal") or ".")[:1],
        "quotechar": str(result.get("quotechar") or '"')[:1],
        "sheet_name": result.get("sheet_name", 0),
    }



def _source_separator_widget_value(value: Any) -> str:
    text = str(value or "auto")
    if text == "\t":
        return "\\t"
    return text if text in {"auto", ",", ";", "\\t", "|"} else "auto"


def _data_source_editor(
    config: dict[str, Any],
    prefix: str,
    frame: pd.DataFrame | None,
    workspace: Path,
) -> dict[str, Any]:
    """Upload-first source editor with one live, user-controlled import contract.

    Detection only seeds the controls.  Once the user changes ``header``,
    separator or encoding, the preview is rebuilt from those current widget
    values in the same rerun.  Auto-detection is never allowed to overwrite a
    manual choice on every Streamlit refresh.
    """

    result = deepcopy(config)
    current_mode = str(result.get("source_mode") or ("inline" if result.get("records") else "upload")).strip().casefold()
    modes = ["upload", "existing_path", "url", "inline"]
    mode = st.radio(
        _tr("Source mode"),
        modes,
        index=_index(modes, current_mode),
        horizontal=True,
        format_func=lambda value: {
            "upload": _tr("Upload file"),
            "existing_path": _tr("Existing file path"),
            "url": "URL",
            "inline": _tr("Manual table"),
        }.get(value, value),
        key=_key(prefix, "source.mode"),
    )
    result["source_mode"] = mode

    preview = frame.copy() if isinstance(frame, pd.DataFrame) else None
    preview_bytes: bytes | None = None
    preview_path: Path | None = None
    preview_type = str(result.get("format") or "auto")
    source_name = str(result.get("original_filename") or Path(str(result.get("path") or "source.csv")).name)
    detected_now = False
    force_seed = False

    def settings_token() -> str:
        identity = str(
            result.get("content_sha256")
            or result.get("path")
            or result.get("url")
            or source_name
            or mode
        )
        return hashlib.sha256(identity.encode("utf-8", errors="replace")).hexdigest()[:12]

    def setting_key(token: str, field: str) -> str:
        return _key(prefix, f"source.import::{token}::{field}")

    def seed_import_widgets(token: str, *, overwrite: bool = False) -> None:
        state = getattr(st, "session_state", None)
        if state is None:
            return
        values = {
            "separator": _source_separator_widget_value(result.get("separator")),
            "encoding": str(result.get("encoding") or "utf-8"),
            "header": bool(result.get("header", True)),
            "decimal": str(result.get("decimal") or "."),
            "quote": str(result.get("quotechar") or '"')[:1],
            "sheet": str(result.get("sheet_name") if result.get("sheet_name") not in {None, ""} else "0"),
        }
        for field, value in values.items():
            key = setting_key(token, field)
            if overwrite or key not in state:
                state[key] = value

    if mode == "upload":
        uploaded = st.file_uploader(
            _tr("Choose a CSV, Excel, JSON or Parquet file"),
            type=["csv", "txt", "tsv", "xlsx", "xls", "xlsm", "json", "jsonl", "ndjson", "parquet", "pq"],
            key=_key(prefix, "source.upload"),
            help=_tr("The file is copied to managed Ankieterm storage and the saved block uses a portable relative path."),
        )
        if uploaded is not None:
            preview_bytes = uploaded.getvalue()
            source_name = str(uploaded.name)
            preview_type = _source_type_for_name(source_name, "auto")
            digest = hashlib.sha256(preview_bytes).hexdigest()
            detection_marker = _key(prefix, "source.detected-content-sha256")
            state = getattr(st, "session_state", None)
            last_detected = state.get(detection_marker) if state is not None else None
            if digest != last_detected:
                if preview_type == "csv":
                    detected = SourceManager.detect_csv_settings(preview_bytes)
                    result.update(
                        {
                            "separator": detected.get("delimiter", ","),
                            "encoding": detected.get("encoding", "utf-8"),
                            "quotechar": detected.get("quotechar", '"'),
                            "header": bool(detected.get("header", True)),
                        }
                    )
                result["column_types"] = {}
                result["detected_schema"] = {}
                detected_now = True
                force_seed = True
                if state is not None:
                    state[detection_marker] = digest
            result["format"] = preview_type
            result["original_filename"] = source_name
            target, saved_digest = _save_uploaded_source(preview_bytes, source_name, workspace)
            root = _application_root(workspace)
            result["path"] = _portable_path(target, root)
            result["content_sha256"] = saved_digest
            result["managed_upload"] = True
        elif result.get("path"):
            root = _application_root(workspace)
            saved_path = Path(str(result.get("path")))
            preview_path = saved_path if saved_path.is_absolute() else (root / saved_path)
            source_name = str(result.get("original_filename") or preview_path.name)
            preview_type = _source_type_for_name(preview_path.name, str(result.get("format") or "auto"))
            if preview_path.is_file():
                st.caption(_tr("Saved upload: {name}", name=source_name))
            else:
                preview_path = None
    elif mode == "existing_path":
        c1, c2 = st.columns([3, 1])
        result["path"] = c1.text_input(
            _tr("Existing file path"),
            value=str(result.get("path") or ""),
            key=_key(prefix, "source.path"),
        )
        formats = ["auto", "csv", "excel", "json", "jsonl", "parquet"]
        result["format"] = c2.selectbox(
            _tr("Format"),
            formats,
            index=_index(formats, str(result.get("format") or "auto")),
            key=_key(prefix, "source.format"),
        )
        candidate = Path(str(result.get("path") or "")).expanduser()
        if str(result.get("path") or "").strip() and candidate.is_file():
            preview_path = candidate.resolve()
            source_name = preview_path.name
            preview_type = _source_type_for_name(preview_path.name, str(result.get("format") or "auto"))
            if preview_type == "csv" and st.button(
                _tr("Detect CSV settings"), key=_key(prefix, f"source.path.detect::{settings_token()}")
            ):
                detected = SourceManager.detect_path_settings(preview_path, "csv")
                result.update(
                    {
                        "separator": detected.get("delimiter", ","),
                        "encoding": detected.get("encoding", "utf-8"),
                        "quotechar": detected.get("quotechar", '"'),
                        "header": bool(detected.get("header", True)),
                    }
                )
                detected_now = True
                force_seed = True
    elif mode == "url":
        result["url"] = st.text_input(_tr("Read-only URL"), value=str(result.get("url") or ""), key=_key(prefix, "source.url"))
        result["format"] = st.selectbox(
            _tr("Format"),
            ["csv", "json", "jsonl", "parquet"],
            index=_index(["csv", "json", "jsonl", "parquet"], str(result.get("format") or "csv")),
            key=_key(prefix, "source.url.format"),
        )
        preview_type = str(result["format"])
    else:
        records = list(result.get("records") or [])
        if not records and isinstance(frame, pd.DataFrame):
            records = frame.head(100).where(pd.notna(frame.head(100)), None).to_dict(orient="records")
        edited = st.data_editor(records, num_rows="dynamic", width='stretch', hide_index=True, key=_key(prefix, "source.records"))
        result["records"] = edited.to_dict(orient="records") if isinstance(edited, pd.DataFrame) else list(edited or [])
        preview = pd.DataFrame(result["records"]) if result["records"] else None

    token = settings_token()
    if mode in {"upload", "existing_path", "url"}:
        seed_import_widgets(token, overwrite=force_seed)
        with st.expander(_tr("Import settings"), expanded=mode == "upload"):
            c1, c2, c3 = st.columns(3)
            separator_options = ["auto", ",", ";", "\\t", "|"]
            result["separator"] = c1.selectbox(
                _tr("CSV separator"),
                separator_options,
                index=_index(separator_options, _source_separator_widget_value(result.get("separator"))),
                key=setting_key(token, "separator"),
            )
            result["encoding"] = c2.text_input(
                _tr("Encoding"),
                value=str(result.get("encoding") or "utf-8"),
                key=setting_key(token, "encoding"),
            )
            result["header"] = c3.checkbox(
                _tr("First row contains column names"),
                value=bool(result.get("header", True)),
                key=setting_key(token, "header"),
            )
            c4, c5, c6 = st.columns(3)
            result["decimal"] = c4.selectbox(
                _tr("Decimal separator"),
                [".", ","],
                index=_index([".", ","], str(result.get("decimal") or ".")),
                key=setting_key(token, "decimal"),
            )
            result["quotechar"] = c5.selectbox(
                _tr("Quote character"),
                ['"', "'"],
                index=_index(['"', "'"], str(result.get("quotechar") or '"')[:1]),
                key=setting_key(token, "quote"),
            )
            result["sheet_name"] = c6.text_input(
                _tr("Excel sheet"),
                value=str(result.get("sheet_name") if result.get("sheet_name") not in {None, ""} else "0"),
                key=setting_key(token, "sheet"),
            )
            if preview_type == "csv":
                header_mode = _tr("column names") if result["header"] else _tr("ordinary data")
                st.caption(
                    _tr(
                        "Current interpretation: the first row is treated as {mode}. The preview below is rebuilt from this setting.",
                        mode=header_mode,
                    )
                )

    # Crucially, build the preview *after* reading the current import widgets.
    # This makes a checked header option and the displayed table one contract.
    if mode in {"upload", "existing_path"} and (preview_bytes is not None or preview_path is not None):
        try:
            preview = SourceManager.preview_candidate(
                source_type=preview_type,
                config=_source_manager_read_config(result, filename=source_name),
                uploaded_bytes=preview_bytes,
                filename=source_name,
                path=preview_path,
                limit=500,
            )
            if detected_now:
                st.success(_tr("File loaded and settings detected automatically. You can override every detected option."))
        except Exception as exc:
            preview = None
            st.error(f"{_tr('Cannot load dataset')}: {exc}")

    result["name"] = st.text_input(
        _tr("Dataset name"),
        value=str(result.get("name") or (Path(source_name).stem if source_name else "")),
        key=_key(prefix, "source.name"),
    )
    if isinstance(preview, pd.DataFrame):
        if result.get("header", True):
            st.success(
                _tr(
                    "Header applied: {count} column(s) detected: {columns}",
                    count=len(preview.columns),
                    columns=", ".join(str(column) for column in list(preview.columns)[:12]),
                )
            )
        else:
            st.info(
                _tr(
                    "No header is used. Pandas generated column labels: {columns}",
                    columns=", ".join(str(column) for column in list(preview.columns)[:12]),
                )
            )
        render_preview_dataset(preview, title="Imported data preview")
        st.markdown(f"#### {_tr('Detected column types')}")
        st.caption(_tr("Types are inferred from the file. You can override the logical type before saving the block."))
        schema_table = st.data_editor(
            _schema_rows(preview, result.get("column_types")),
            width='stretch',
            hide_index=True,
            disabled=[_tr("Column"), _tr("Detected pandas type"), _tr("Missing values"), _tr("Distinct values"), _tr("Examples")],
            column_config={_tr("Logical type"): st.column_config.SelectboxColumn(options=DTYPE_OPTIONS[1:])},
            key=_key(prefix, f"source.schema::{_json_hash(list(preview.columns))[:12]}"),
        )
        schema_rows = schema_table.to_dict(orient="records") if isinstance(schema_table, pd.DataFrame) else list(schema_table or [])
        result["column_types"] = {
            str(row.get(_tr("Column"))): str(row.get(_tr("Logical type")) or "string")
            for row in schema_rows
            if str(row.get(_tr("Column")) or "").strip()
        }
        result["detected_schema"] = {
            "columns": [str(column) for column in preview.columns],
            "pandas_dtypes": {str(column): str(dtype) for column, dtype in preview.dtypes.items()},
            "rows_preview": int(len(preview)),
            "header": bool(result.get("header", True)),
            "separator": str(result.get("separator") or "auto"),
            "encoding": str(result.get("encoding") or "utf-8"),
        }
        st.caption(
            _tr(
                "The preview uses the settings currently visible above. Click Save parameters to make this exact header, separator and schema available to connected Data Model blocks and project execution."
            )
        )
    elif mode in {"upload", "existing_path"}:
        st.warning(
            _tr(
                "No preview is available yet. Select a valid file and save the Data Source before connecting downstream blocks."
            )
        )
    return result


def _data_model_editor(config: dict[str, Any], prefix: str, frame: pd.DataFrame | None) -> dict[str, Any]:
    result = deepcopy(config)
    st.info(
        _tr(
            "Data Model describes and validates one already assembled dataset. "
            "It assigns types, semantic roles and nullable rules; it does not join multiple sources. "
            "To combine 2..N sources, place a Data Join block before this Data Model."
        )
    )
    if isinstance(frame, pd.DataFrame):
        source_label = str(
            frame.attrs.get("ankieterm_source_label")
            or frame.attrs.get("ankieterm_source_id")
            or "dataset"
        )
        schema_only = bool(frame.attrs.get("ankieterm_schema_only"))
        if schema_only:
            st.error(
                _tr(
                    "Only the saved column schema is available. The connected Data Source could not be read: {error}",
                    error=str(frame.attrs.get("ankieterm_source_error") or _tr("unknown source error")),
                )
            )
            st.caption(
                _tr(
                    "Open the connected Data Source, verify its file path and import settings, then click Save parameters."
                )
            )
        st.caption(
            _tr(
                "Current Data Model input: {source} · {rows} rows · {columns} columns.",
                source=source_label,
                rows=len(frame),
                columns=len(frame.columns),
            )
        )
        if len(frame.columns):
            st.write(
                "**"
                + _tr("Available columns")
                + ":** "
                + ", ".join(f"`{column}`" for column in list(frame.columns)[:30])
            )
        if not schema_only:
            # The Data Model editor must visibly show the same rows that the
            # runtime receives.  A schema table alone made a correctly loaded
            # source look as if it contained no data.
            render_preview_dataset(frame, title="Data Model input preview", expanded=True)
    else:
        st.caption(
            _tr(
                "No dataset is connected yet. You can still define the expected schema manually, "
                "or connect a Data Source / Data Join output in the project editor."
            )
        )
    types = dict(result.get("types") or {})
    roles = dict(result.get("roles") or {})
    nullable = dict(result.get("nullable") or {})
    columns = list(dict.fromkeys([*_frame_columns(frame), *types, *roles, *nullable]))
    rows = [
        {
            _tr("Column"): column,
            _tr("Current type"): str(frame[column].dtype) if isinstance(frame, pd.DataFrame) and column in frame.columns else "—",
            _tr("Target type"): str(types.get(column) or "auto"),
            _tr("Role"): str(roles.get(column) or "feature"),
            _tr("Nullable"): bool(nullable.get(column, True)),
        }
        for column in columns
    ]
    edited = st.data_editor(
        rows,
        num_rows="dynamic",
        width='stretch',
        hide_index=True,
        key=_key(prefix, "model.columns"),
        column_config={
            _tr("Current type"): st.column_config.TextColumn(disabled=True),
            _tr("Target type"): st.column_config.SelectboxColumn(options=DTYPE_OPTIONS),
            _tr("Role"): st.column_config.SelectboxColumn(options=ROLE_OPTIONS),
            _tr("Nullable"): st.column_config.CheckboxColumn(),
        },
    )
    rows = edited.to_dict(orient="records") if isinstance(edited, pd.DataFrame) else list(edited or [])
    result["types"] = {
        clean_text(row.get(_tr("Column"))): clean_text(row.get(_tr("Target type")))
        for row in rows
        if clean_text(row.get(_tr("Column"))) and clean_text(row.get(_tr("Target type"))) not in {"", "auto"}
    }
    result["roles"] = {
        clean_text(row.get(_tr("Column"))): clean_text(row.get(_tr("Role"))) or "feature"
        for row in rows
        if clean_text(row.get(_tr("Column")))
    }
    result["nullable"] = {
        clean_text(row.get(_tr("Column"))): bool(row.get(_tr("Nullable"), True))
        for row in rows
        if clean_text(row.get(_tr("Column")))
    }
    result["strict"] = st.checkbox(_tr("Stop execution when schema validation fails"), value=bool(result.get("strict", True)), key=_key(prefix, "model.strict"))
    return result


def _column_mapping_editor(config: dict[str, Any], prefix: str, frame: pd.DataFrame | None) -> dict[str, Any]:
    """Edit column names with a rerun-stable, language-neutral table draft."""

    result = deepcopy(config)
    state_key, draft = _editor_mapping_draft(prefix, "column_mapping", result.get("mapping") or {})
    mapping = {str(key): str(value) for key, value in dict(draft or {}).items()}
    source_columns = list(dict.fromkeys([*_frame_columns(frame), *mapping]))
    rows = [
        {
            "enabled": True,
            "source_column": column,
            "target_column": mapping.get(column, column),
        }
        for column in source_columns
    ]
    st.caption(
        _tr(
            "Edit the target names below. Changes are kept as a draft across reruns and become project state only after Save parameters."
        )
    )
    edited = st.data_editor(
        rows,
        num_rows="dynamic",
        width='stretch',
        hide_index=True,
        key=_key(prefix, "column_mapping.rows.v2"),
        column_config={
            "enabled": st.column_config.CheckboxColumn(_tr("Enabled")),
            "source_column": st.column_config.TextColumn(_tr("Source column"), disabled=True),
            "target_column": st.column_config.TextColumn(_tr("Target column"), required=True),
        },
    )
    edited_rows = edited.to_dict(orient="records") if isinstance(edited, pd.DataFrame) else list(edited or [])
    mapping = column_mapping_from_rows(edited_rows)
    mapping = _store_editor_mapping_draft(state_key, mapping)
    result["mapping"] = mapping
    result["strict"] = st.checkbox(
        _tr("Fail when a mapped source column is missing"),
        value=bool(result.get("strict", True)),
        key=_key(prefix, "column_mapping.strict"),
    )
    if mapping:
        st.info(
            _tr(
                "Draft column mapping contains {count} rename(s). Use Save parameters to persist it.",
                count=len(mapping),
            )
        )
    if isinstance(frame, pd.DataFrame):
        preview, metadata = apply_column_mapping_frame(frame, mapping, strict=False)
        display_preview, aliases = dataframe_for_display(preview.head(100))
        with st.expander(_tr("Mapping preview"), expanded=True):
            st.caption(
                _tr(
                    "Preview output columns: {columns}",
                    columns=", ".join(str(column) for column in preview.columns),
                )
            )
            if aliases or metadata.get("duplicate_target_columns"):
                renamed = ", ".join(f"{item['original']} → {item['display']}" for item in aliases)
                st.warning(
                    _tr(
                        "This mapping creates duplicate target column names. The preview uses temporary aliases: {aliases}. "
                        "Change the target names before running the block.",
                        aliases=renamed or ", ".join(metadata.get("duplicate_target_columns") or []),
                    )
                )
            st.dataframe(display_preview, width='stretch', hide_index=True)
    return result


def _value_mapping_editor(config: dict[str, Any], prefix: str, frame: pd.DataFrame | None) -> dict[str, Any]:
    """Edit value replacements while preserving drafts across column changes.

    A changed target value automatically enables the row.  Earlier releases
    required users to edit the target *and* discover a separate ``Map``
    checkbox; until both actions happened the outer Save button stayed disabled.
    """

    result = deepcopy(config)
    state_key, draft = _editor_mapping_draft(
        prefix,
        "value_mapping",
        normalise_value_mappings(result.get("mappings") or {}),
    )
    mappings = normalise_value_mappings(draft)
    if not isinstance(frame, pd.DataFrame) or not len(frame.columns):
        result["mappings"] = mappings
        return result

    columns = [str(column) for column in frame.columns]

    # When an upstream Column Mapping renamed a field, migrate any saved value
    # mapping to the new visible name instead of silently keeping an obsolete
    # key that the executor would skip in non-strict mode.
    mappings, migrated = migrate_value_mapping_columns(
        mappings,
        available_columns=columns,
        upstream_column_mapping=frame.attrs.get("ankieterm_column_mapping") or {},
    )
    if migrated:
        st.info(
            _tr(
                "Value mappings were moved to the renamed upstream column(s): {details}.",
                details=", ".join(f"{old} → {new}" for old, new in migrated),
            )
        )

    configured_columns = [column for column in mappings if column in columns]
    default_column = configured_columns[0] if configured_columns else columns[0]
    selected_column = st.selectbox(
        _tr("Column whose values will be mapped"),
        columns,
        index=_index(columns, default_column),
        key=_key(prefix, "value_mapping.column"),
        help=_tr("Values below are read directly from the selected input dataset."),
    )

    source_label = str(frame.attrs.get("ankieterm_source_label") or frame.attrs.get("ankieterm_source_id") or "dataset")
    st.info(
        _tr(
            "Values are loaded from input: {source} · column: {column} · {rows} records.",
            source=source_label,
            column=selected_column,
            rows=len(frame),
        )
    )
    st.caption(
        _tr(
            "Changing a target value enables that mapping automatically. You may edit several columns before using Save parameters."
        )
    )

    current = dict(mappings.get(selected_column) or {})
    counts = frame[selected_column].value_counts(dropna=False)
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw_value, count in counts.head(500).items():
        source_name = value_key(raw_value)
        seen.add(source_name)
        display_value = "<NULL>" if source_name == "<NULL>" else raw_value
        rows.append(
            {
                "map": source_name in current,
                "source_value": display_value,
                "occurrences": int(count),
                "target_value": current.get(source_name, display_value),
            }
        )
    for source_name, target in current.items():
        if str(source_name) in seen:
            continue
        rows.append(
            {
                "map": True,
                "source_value": source_name,
                "occurrences": 0,
                "target_value": target,
            }
        )

    edited = st.data_editor(
        rows,
        num_rows="dynamic",
        width='stretch',
        hide_index=True,
        key=_key(prefix, f"value_mapping.rows.v2::{selected_column}"),
        column_config={
            "map": st.column_config.CheckboxColumn(_tr("Map"), required=True),
            "source_value": st.column_config.TextColumn(_tr("Source value"), disabled=True),
            "occurrences": st.column_config.NumberColumn(_tr("Occurrences"), disabled=True),
            "target_value": st.column_config.TextColumn(_tr("Target value"), required=True),
        },
    )
    edited_rows = edited.to_dict(orient="records") if isinstance(edited, pd.DataFrame) else list(edited or [])
    selected_mapping = value_mapping_for_column_from_rows(
        edited_rows,
        parse_target=_parse_value,
    )
    if selected_mapping:
        mappings[selected_column] = selected_mapping
    else:
        mappings.pop(selected_column, None)
    mappings = _store_editor_mapping_draft(state_key, mappings)
    result["mappings"] = mappings
    result["strict"] = st.checkbox(
        _tr("Fail when a mapped column is missing"),
        value=bool(result.get("strict", False)),
        key=_key(prefix, "value_mapping.strict"),
    )

    configured = [
        {
            _tr("Column"): column,
            _tr("Mapped values"): len(values) if isinstance(values, Mapping) else 0,
        }
        for column, values in mappings.items()
    ]
    if configured:
        st.info(
            _tr(
                "Draft contains {columns} mapped column(s) and {values} value replacement(s). Use Save parameters to persist all of them.",
                columns=len(configured),
                values=sum(int(row[_tr("Mapped values")]) for row in configured),
            )
        )
        with st.expander(_tr("Configured mapping columns"), expanded=True):
            st.dataframe(configured, width='stretch', hide_index=True)

    obsolete = [column for column in mappings if column not in columns]
    if obsolete:
        st.warning(
            _tr(
                "These saved mapping columns are not present in the current input: {columns}. Rename or remove them before execution.",
                columns=", ".join(obsolete),
            )
        )

    if mappings:
        preview, metadata = apply_value_mapping_frame(frame, mappings, strict=False)
        with st.expander(_tr("Value mapping preview"), expanded=True):
            st.caption(
                _tr(
                    "Preview replacements applied: {details}",
                    details=", ".join(
                        f"{column}: {count}" for column, count in dict(metadata.get("mapped_values") or {}).items()
                    ) or _tr("none"),
                )
            )
            st.dataframe(preview.head(100), width='stretch', hide_index=True)
    return result


def _value_mapping_editor_without_frame(config: dict[str, Any], prefix: str) -> dict[str, Any]:
    """Edit saved mappings before an input dataset is materialised."""

    result = deepcopy(config)
    state_key, draft = _editor_mapping_draft(
        prefix,
        "value_mapping_manual",
        normalise_value_mappings(result.get("mappings") or {}),
    )
    mappings = normalise_value_mappings(draft)
    rows: list[dict[str, Any]] = []
    for column, values in mappings.items():
        for source, target in values.items():
            rows.append(
                {
                    "enabled": True,
                    "column": str(column),
                    "source_value": str(source),
                    "target_value": target,
                }
            )

    st.caption(
        _tr(
            "Enter mappings manually. After a dataset is connected, this editor will also show real source values, frequencies and a live preview."
        )
    )
    edited = st.data_editor(
        rows,
        num_rows="dynamic",
        width='stretch',
        hide_index=True,
        key=_key(prefix, "value_mapping.manual_rows.v2"),
        column_config={
            "enabled": st.column_config.CheckboxColumn(_tr("Enabled"), required=True),
            "column": st.column_config.TextColumn(_tr("Column"), required=True),
            "source_value": st.column_config.TextColumn(_tr("Source value"), required=True),
            "target_value": st.column_config.TextColumn(_tr("Target value"), required=True),
        },
    )
    edited_rows = edited.to_dict(orient="records") if isinstance(edited, pd.DataFrame) else list(edited or [])
    rebuilt: dict[str, dict[str, Any]] = {}
    for row in edited_rows:
        if not bool(row.get("enabled", True)):
            continue
        column = clean_text(row.get("column"))
        source = row.get("source_value")
        target = row.get("target_value")
        if not column or source is None or target is None:
            continue
        rebuilt.setdefault(column, {})[str(source)] = _parse_value(target)
    rebuilt = _store_editor_mapping_draft(state_key, rebuilt)
    result["mappings"] = rebuilt
    result["strict"] = st.checkbox(
        _tr("Fail when a mapped column is missing"),
        value=bool(result.get("strict", False)),
        key=_key(prefix, "value_mapping.manual_strict"),
    )
    if rebuilt:
        st.info(
            _tr(
                "Draft contains {columns} mapped column(s). Use Save parameters to persist it.",
                columns=len(rebuilt),
            )
        )
    else:
        st.info(_tr("Add the first row to define a value mapping without a preview dataset."))
    return result



TRANSFORM_OPERATION_LABELS: dict[str, str] = {
    "fillna": "Fill missing values",
    "drop_missing_rows": "Remove rows with missing values",
    "drop_missing_columns": "Remove columns with too many missing values",
    "astype": "Convert data type",
    "strip": "Trim leading and trailing whitespace",
    "lower": "Convert text to lowercase",
    "upper": "Convert text to uppercase",
    "title": "Convert text to title case",
    "normalize_whitespace": "Normalize whitespace",
    "replace_text": "Find and replace text",
    "round": "Round numeric values",
    "clip": "Limit numeric values to a range",
    "absolute": "Use absolute numeric values",
    "arithmetic": "Apply arithmetic operation",
    "scale": "Scale numeric columns",
    "concat": "Join columns as text",
    "coalesce": "Take the first non-missing value",
    "derive": "Create a calculated column",
    "parse_datetime": "Parse date or date-time",
    "date_part": "Extract a date component",
    "sort": "Sort rows",
    "deduplicate": "Remove duplicate rows",
    "select": "Keep selected columns",
    "drop": "Remove selected columns",
}

TRANSFORM_OPERATION_CATEGORIES: dict[str, str] = {
    "fillna": "Missing values",
    "drop_missing_rows": "Missing values",
    "drop_missing_columns": "Missing values",
    "astype": "Types and dates",
    "parse_datetime": "Types and dates",
    "date_part": "Types and dates",
    "strip": "Text cleaning",
    "lower": "Text cleaning",
    "upper": "Text cleaning",
    "title": "Text cleaning",
    "normalize_whitespace": "Text cleaning",
    "replace_text": "Text cleaning",
    "round": "Numeric transformations",
    "clip": "Numeric transformations",
    "absolute": "Numeric transformations",
    "arithmetic": "Numeric transformations",
    "scale": "Numeric transformations",
    "concat": "Columns and calculations",
    "coalesce": "Columns and calculations",
    "derive": "Columns and calculations",
    "sort": "Rows and columns",
    "deduplicate": "Rows and columns",
    "select": "Rows and columns",
    "drop": "Rows and columns",
}

FILL_STRATEGY_LABELS: dict[str, str] = {
    "constant": "A fixed value",
    "zero": "Zero",
    "empty_string": "Empty text",
    "mean": "Mean (numeric)",
    "median": "Median (numeric)",
    "mode": "Most frequent value",
    "min": "Minimum value",
    "max": "Maximum value",
    "forward": "Previous non-missing value (forward fill)",
    "backward": "Next non-missing value (backward fill)",
    "interpolate": "Numeric interpolation",
}


def _transform_operation_label(kind: Any) -> str:
    key = clean_text(kind).casefold()
    return _tr(TRANSFORM_OPERATION_LABELS.get(key, key or "Transformation"))


def _transform_operation_summary(operation: Mapping[str, Any], index: int) -> str:
    kind = clean_text(operation.get("type") or operation.get("operation")).casefold()
    columns = [clean_text(value) for value in operation.get("columns", []) if clean_text(value)]
    suffix = ", ".join(columns[:3])
    if len(columns) > 3:
        suffix += f" (+{len(columns) - 3})"
    if kind in {"derive", "concat", "coalesce", "date_part"}:
        target = clean_text(operation.get("target"))
        if target:
            suffix = f"{suffix} → {target}".strip(" →")
    if kind == "fillna":
        strategy = clean_text(operation.get("strategy") or "constant")
        strategy_label = _tr(FILL_STRATEGY_LABELS.get(strategy, strategy))
        suffix = f"{suffix} · {strategy_label}".strip(" ·")
    return f"{index}. {_transform_operation_label(kind)}" + (f" — {suffix}" if suffix else "")


def _default_transform_operation(kind: str, frame: pd.DataFrame | None) -> dict[str, Any]:
    """Create a useful draft operation from the available dataset schema."""

    kind = clean_text(kind).casefold()
    if kind not in SUPPORTED_TRANSFORM_OPERATIONS:
        kind = "fillna"
    columns = _frame_columns(frame)
    first = columns[0] if columns else ""
    missing_columns = [
        column
        for column in columns
        if isinstance(frame, pd.DataFrame) and bool(frame[column].isna().any())
    ]
    numeric_columns = [
        column
        for column in columns
        if isinstance(frame, pd.DataFrame) and pd.api.types.is_numeric_dtype(frame[column])
    ]
    text_columns = [
        column
        for column in columns
        if isinstance(frame, pd.DataFrame)
        and (
            pd.api.types.is_string_dtype(frame[column])
            or pd.api.types.is_object_dtype(frame[column])
            or isinstance(frame[column].dtype, pd.CategoricalDtype)
        )
    ]
    operation: dict[str, Any] = {
        "operation_id": f"op-{uuid4().hex[:12]}",
        "enabled": True,
        "type": kind,
        "columns": [],
    }
    defaults: dict[str, dict[str, Any]] = {
        "fillna": {
            "columns": missing_columns[:1] or ([first] if first else []),
            "strategy": "constant",
            "value": "Missing",
            "group_by": [],
            "limit": None,
            "add_indicator": False,
            "indicator_suffix": "_was_missing",
        },
        "drop_missing_rows": {"columns": missing_columns[:1], "how": "any", "minimum_non_null": None},
        "drop_missing_columns": {"columns": [], "threshold": 1.0, "protected_columns": []},
        "astype": {"columns": [first] if first else [], "dtype": "string", "errors": "coerce", "date_format": "", "dayfirst": True, "utc": False},
        "strip": {"columns": text_columns[:1] or ([first] if first else [])},
        "lower": {"columns": text_columns[:1] or ([first] if first else [])},
        "upper": {"columns": text_columns[:1] or ([first] if first else [])},
        "title": {"columns": text_columns[:1] or ([first] if first else [])},
        "normalize_whitespace": {"columns": text_columns[:1] or ([first] if first else [])},
        "replace_text": {"columns": text_columns[:1] or ([first] if first else []), "pattern": "", "replacement": "", "regex": False, "case_sensitive": True, "whole_cell": False},
        "round": {"columns": numeric_columns[:1] or ([first] if first else []), "decimals": 2, "errors": "coerce"},
        "clip": {"columns": numeric_columns[:1] or ([first] if first else []), "lower": None, "upper": None, "errors": "coerce"},
        "absolute": {"columns": numeric_columns[:1] or ([first] if first else []), "target_suffix": "", "errors": "coerce"},
        "arithmetic": {"columns": numeric_columns[:1] or ([first] if first else []), "operator": "multiply", "value": 1.0, "target": "", "target_suffix": "", "errors": "coerce", "replace_infinite": True},
        "scale": {"columns": numeric_columns[:1] or ([first] if first else []), "method": "standard", "target_suffix": "", "errors": "coerce", "ddof": 0},
        "concat": {"columns": text_columns[:2] or columns[:2], "target": "combined_text", "separator": " ", "skip_missing": True},
        "coalesce": {"columns": columns[:2], "target": "combined_value"},
        "derive": {"target": "new_column", "expression": ""},
        "parse_datetime": {"columns": [first] if first else [], "target": "", "date_format": "", "dayfirst": True, "utc": False, "errors": "coerce"},
        "date_part": {"columns": [first] if first else [], "part": "year", "target": f"{first}_year" if first else "year"},
        "sort": {"columns": [first] if first else [], "ascending": True, "na_position": "last"},
        "deduplicate": {"columns": [], "keep": "first"},
        "select": {"columns": columns},
        "drop": {"columns": []},
    }
    operation.update(deepcopy(defaults.get(kind, {})))
    return operation


def _transform_draft(prefix: str, config: Mapping[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    state_key = _key(prefix, "transform.operations.draft.v4")
    signature_key = _key(prefix, "transform.operations.base_signature.v4")
    canonical = normalise_transform_operations(config.get("operations") or [])
    signature = _json_hash(canonical)
    if state_key not in st.session_state or st.session_state.get(signature_key) != signature:
        seeded: list[dict[str, Any]] = []
        for operation in canonical:
            item = deepcopy(operation)
            item["operation_id"] = clean_text(item.get("operation_id")) or f"op-{uuid4().hex[:12]}"
            seeded.append(item)
        st.session_state[state_key] = seeded
        st.session_state[signature_key] = signature
    current = st.session_state.get(state_key)
    if not isinstance(current, list):
        current = []
        st.session_state[state_key] = current
    output: list[dict[str, Any]] = []
    for raw in current:
        if not isinstance(raw, Mapping):
            continue
        item = deepcopy(dict(raw))
        item["operation_id"] = clean_text(item.get("operation_id")) or f"op-{uuid4().hex[:12]}"
        output.append(item)
    return state_key, output


def _store_transform_draft(state_key: str, operations: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    canonical = normalise_transform_operations(
        [deepcopy(dict(item)) for item in operations if isinstance(item, Mapping)]
    )
    for item in canonical:
        item["operation_id"] = clean_text(item.get("operation_id")) or f"op-{uuid4().hex[:12]}"
    st.session_state[state_key] = deepcopy(canonical)
    return canonical


def _transform_column_options(frame: pd.DataFrame | None, current: Iterable[Any] | None = None) -> list[str]:
    output: list[str] = []
    for raw in list(current or []) + _frame_columns(frame):
        value = clean_text(raw)
        if value and value not in output:
            output.append(value)
    return output


def _transform_columns_input(
    label: str,
    current: Iterable[Any] | None,
    *,
    frame: pd.DataFrame | None,
    key: str,
    help_text: str = "",
) -> list[str]:
    selected = [clean_text(value) for value in (current or []) if clean_text(value)]
    options = _transform_column_options(frame, selected)
    if options:
        return list(
            st.multiselect(
                _tr(label),
                options=options,
                default=[value for value in selected if value in options],
                key=key,
                help=_tr(help_text) if help_text else None,
            )
        )
    return split_text(
        st.text_input(
            _tr(label),
            value=", ".join(selected),
            key=key,
            help=_tr(help_text) if help_text else None,
            placeholder=_tr("column_a, column_b"),
        )
    )


def _transform_single_column_input(
    label: str,
    current: Any,
    *,
    frame: pd.DataFrame | None,
    key: str,
) -> str:
    current_text = clean_text(current)
    options = _transform_column_options(frame, [current_text] if current_text else [])
    if options:
        choices = [""] + options
        return clean_text(
            st.selectbox(
                _tr(label),
                choices,
                index=_index(choices, current_text, 0),
                key=key,
                format_func=lambda value: _tr("— select —") if value == "" else value,
            )
        )
    return clean_text(st.text_input(_tr(label), value=current_text, key=key))


def _render_transform_output_target(operation: dict[str, Any], *, prefix: str, columns: list[str]) -> dict[str, Any]:
    mode = "target" if clean_text(operation.get("target")) else "suffix" if clean_text(operation.get("target_suffix")) else "overwrite"
    mode = st.radio(
        _tr("Store result"),
        ["overwrite", "suffix", "target"],
        index=_index(["overwrite", "suffix", "target"], mode),
        key=_key(prefix, "output_mode"),
        horizontal=True,
        format_func=lambda value: {
            "overwrite": _tr("Overwrite source columns"),
            "suffix": _tr("Create one output per source column"),
            "target": _tr("Create one named output (one source column only)"),
        }[value],
    )
    if mode == "suffix":
        operation["target_suffix"] = st.text_input(
            _tr("Output suffix"),
            value=clean_text(operation.get("target_suffix")) or "_transformed",
            key=_key(prefix, "target_suffix"),
        )
        operation.pop("target", None)
    elif mode == "target":
        operation["target"] = st.text_input(
            _tr("Output column"),
            value=clean_text(operation.get("target")) or "transformed_value",
            key=_key(prefix, "target"),
        )
        operation.pop("target_suffix", None)
        if len(columns) != 1:
            st.warning(_tr("A single named output requires exactly one source column."))
    else:
        operation.pop("target", None)
        operation.pop("target_suffix", None)
    return operation


def _render_transform_operation(
    operation: dict[str, Any],
    *,
    prefix: str,
    frame: pd.DataFrame | None,
) -> dict[str, Any]:
    item = deepcopy(operation)
    kind_options = list(SUPPORTED_TRANSFORM_OPERATIONS)
    current_kind = clean_text(item.get("type") or "fillna").casefold()
    selected_kind = st.selectbox(
        _tr("Operation type"),
        kind_options,
        index=_index(kind_options, current_kind),
        key=_key(prefix, "type"),
        format_func=_transform_operation_label,
    )
    if selected_kind != current_kind:
        operation_id = clean_text(item.get("operation_id")) or f"op-{uuid4().hex[:12]}"
        enabled = bool(item.get("enabled", True))
        item = _default_transform_operation(selected_kind, frame)
        item["operation_id"] = operation_id
        item["enabled"] = enabled
    item["type"] = selected_kind
    item["enabled"] = st.checkbox(
        _tr("Enabled"),
        value=bool(item.get("enabled", True)),
        key=_key(prefix, "enabled"),
    )
    columns = list(item.get("columns") or [])
    kind = selected_kind

    if kind == "fillna":
        st.info(
            _tr(
                "This operation fills missing cells. It can use a fixed value, statistics, neighbouring values or interpolation."
            )
        )
        apply_all = st.checkbox(
            _tr("Apply to all columns"),
            value=not bool(columns),
            key=_key(prefix, "all_columns"),
        )
        item["columns"] = [] if apply_all else _transform_columns_input(
            "Columns to fill", columns, frame=frame, key=_key(prefix, "columns")
        )
        item["strategy"] = st.selectbox(
            _tr("Fill strategy"),
            list(FILL_STRATEGIES),
            index=_index(list(FILL_STRATEGIES), clean_text(item.get("strategy") or "constant")),
            key=_key(prefix, "strategy"),
            format_func=lambda value: _tr(FILL_STRATEGY_LABELS.get(value, value)),
        )
        strategy = item["strategy"]
        if strategy == "constant":
            raw_value = st.text_input(
                _tr("Replacement value"),
                value="" if item.get("value") is None else str(item.get("value")),
                key=_key(prefix, "value"),
                help=_tr("Numbers, true/false and null are converted to logical values. Other input remains text."),
            )
            item["value"] = _parse_value(raw_value)
        if strategy in {"mean", "median", "mode", "min", "max", "forward", "backward", "interpolate"}:
            item["group_by"] = _transform_columns_input(
                "Calculate or fill separately within groups (optional)",
                item.get("group_by", []),
                frame=frame,
                key=_key(prefix, "group_by"),
            )
            st.caption(
                _tr(
                    "Grouping prevents a value from one group being used to fill another group."
                )
            )
        else:
            item.pop("group_by", None)
        if strategy == "interpolate":
            item["interpolation_method"] = st.selectbox(
                _tr("Interpolation method"),
                ["linear", "index", "nearest"],
                index=_index(
                    ["linear", "index", "nearest"],
                    clean_text(item.get("interpolation_method") or item.get("method") or "linear"),
                ),
                key=_key(prefix, "interpolation_method"),
            )
            item.pop("method", None)
            item["direction"] = st.selectbox(
                _tr("Interpolation direction"),
                ["both", "forward", "backward"],
                index=_index(["both", "forward", "backward"], clean_text(item.get("direction") or "both")),
                key=_key(prefix, "direction"),
            )
        use_limit = st.checkbox(
            _tr("Limit the number of filled cells per column"),
            value=item.get("limit") not in (None, "", 0, "0"),
            key=_key(prefix, "use_limit"),
        )
        item["limit"] = (
            int(
                st.number_input(
                    _tr("Maximum filled cells per column"),
                    min_value=1,
                    value=max(1, int(item.get("limit") or 1)),
                    step=1,
                    key=_key(prefix, "limit"),
                )
            )
            if use_limit
            else None
        )
        item["add_indicator"] = st.checkbox(
            _tr("Add a Boolean indicator showing which values were missing"),
            value=bool(item.get("add_indicator", False)),
            key=_key(prefix, "add_indicator"),
        )
        if item["add_indicator"]:
            item["indicator_suffix"] = st.text_input(
                _tr("Indicator-column suffix"),
                value=clean_text(item.get("indicator_suffix")) or "_was_missing",
                key=_key(prefix, "indicator_suffix"),
            )

    elif kind == "drop_missing_rows":
        apply_all = st.checkbox(
            _tr("Evaluate all columns"), value=not bool(columns), key=_key(prefix, "all_columns")
        )
        item["columns"] = [] if apply_all else _transform_columns_input(
            "Columns used to decide whether a row is missing",
            columns,
            frame=frame,
            key=_key(prefix, "columns"),
        )
        use_minimum = st.checkbox(
            _tr("Require a minimum number of non-missing values"),
            value=item.get("minimum_non_null") not in (None, ""),
            key=_key(prefix, "use_minimum"),
        )
        if use_minimum:
            item["minimum_non_null"] = int(
                st.number_input(
                    _tr("Minimum non-missing values"),
                    min_value=0,
                    value=max(0, int(item.get("minimum_non_null") or 1)),
                    step=1,
                    key=_key(prefix, "minimum_non_null"),
                )
            )
        else:
            item.pop("minimum_non_null", None)
            item["how"] = st.radio(
                _tr("Remove a row when"),
                ["any", "all"],
                index=_index(["any", "all"], clean_text(item.get("how") or "any")),
                key=_key(prefix, "how"),
                horizontal=True,
                format_func=lambda value: _tr("Any selected value is missing") if value == "any" else _tr("All selected values are missing"),
            )

    elif kind == "drop_missing_columns":
        apply_all = st.checkbox(
            _tr("Evaluate all columns"), value=not bool(columns), key=_key(prefix, "all_columns")
        )
        item["columns"] = [] if apply_all else _transform_columns_input(
            "Columns to evaluate", columns, frame=frame, key=_key(prefix, "columns")
        )
        item["threshold"] = float(
            st.slider(
                _tr("Minimum missing-value share for removal"),
                0.0,
                1.0,
                float(item.get("threshold", 1.0)),
                0.05,
                key=_key(prefix, "threshold"),
            )
        )
        st.caption(_tr("Current threshold: {percent}%", percent=round(item["threshold"] * 100, 1)))
        item["protected_columns"] = _transform_columns_input(
            "Columns that must never be removed",
            item.get("protected_columns", []),
            frame=frame,
            key=_key(prefix, "protected_columns"),
        )

    elif kind in {"strip", "lower", "upper", "title", "normalize_whitespace", "round", "clip", "absolute", "arithmetic", "scale", "astype", "select", "drop"}:
        item["columns"] = _transform_columns_input(
            "Columns", columns, frame=frame, key=_key(prefix, "columns")
        )
        if kind == "astype":
            item["dtype"] = st.selectbox(
                _tr("Target data type"),
                DTYPE_OPTIONS[1:],
                index=_index(DTYPE_OPTIONS[1:], clean_text(item.get("dtype") or "string")),
                key=_key(prefix, "dtype"),
            )
            item["errors"] = st.selectbox(
                _tr("Invalid values"),
                ["coerce", "raise", "ignore"],
                index=_index(["coerce", "raise", "ignore"], clean_text(item.get("errors") or "coerce")),
                key=_key(prefix, "errors"),
                format_func=lambda value: {
                    "coerce": _tr("Replace invalid values with missing values"),
                    "raise": _tr("Stop with an error"),
                    "ignore": _tr("Leave invalid values unchanged"),
                }[value],
            )
            if item["dtype"] in {"date", "datetime"}:
                item["date_format"] = st.text_input(
                    _tr("Date format (optional)"),
                    value=clean_text(item.get("date_format") or item.get("format")),
                    key=_key(prefix, "date_format"),
                    placeholder="%Y-%m-%d",
                )
                item["dayfirst"] = st.checkbox(
                    _tr("Day appears before month"),
                    value=bool(item.get("dayfirst", True)),
                    key=_key(prefix, "dayfirst"),
                )
                item["utc"] = st.checkbox(
                    _tr("Convert to UTC"),
                    value=bool(item.get("utc", False)),
                    key=_key(prefix, "utc"),
                )
        elif kind == "round":
            item["decimals"] = int(
                st.number_input(
                    _tr("Decimal places"),
                    min_value=-12,
                    max_value=12,
                    value=int(item.get("decimals") or 0),
                    step=1,
                    key=_key(prefix, "decimals"),
                )
            )
        elif kind == "clip":
            c1, c2 = st.columns(2)
            with c1:
                use_lower = st.checkbox(
                    _tr("Set lower bound"),
                    value=item.get("lower") not in (None, ""),
                    key=_key(prefix, "use_lower"),
                )
                item["lower"] = (
                    float(
                        st.number_input(
                            _tr("Lower bound"),
                            value=float(item.get("lower") or 0.0),
                            key=_key(prefix, "lower"),
                        )
                    )
                    if use_lower
                    else None
                )
            with c2:
                use_upper = st.checkbox(
                    _tr("Set upper bound"),
                    value=item.get("upper") not in (None, ""),
                    key=_key(prefix, "use_upper"),
                )
                item["upper"] = (
                    float(
                        st.number_input(
                            _tr("Upper bound"),
                            value=float(item.get("upper") or 0.0),
                            key=_key(prefix, "upper"),
                        )
                    )
                    if use_upper
                    else None
                )
        elif kind == "arithmetic":
            operators = ["add", "subtract", "multiply", "divide", "power"]
            item["operator"] = st.selectbox(
                _tr("Arithmetic operation"),
                operators,
                index=_index(operators, clean_text(item.get("operator") or "multiply")),
                key=_key(prefix, "operator"),
                format_func=lambda value: _tr({
                    "add": "Add a value",
                    "subtract": "Subtract a value",
                    "multiply": "Multiply by a value",
                    "divide": "Divide by a value",
                    "power": "Raise to a power",
                }[value]),
            )
            item["value"] = _parse_value(
                st.text_input(
                    _tr("Numeric value"),
                    value=str(item.get("value", 1)),
                    key=_key(prefix, "value"),
                )
            )
            item["replace_infinite"] = st.checkbox(
                _tr("Replace infinite results with missing values"),
                value=bool(item.get("replace_infinite", True)),
                key=_key(prefix, "replace_infinite"),
            )
            item = _render_transform_output_target(item, prefix=prefix, columns=item["columns"])
        elif kind == "absolute":
            item = _render_transform_output_target(item, prefix=prefix, columns=item["columns"])
        elif kind == "scale":
            methods = ["standard", "minmax", "robust"]
            item["method"] = st.selectbox(
                _tr("Scaling method"),
                methods,
                index=_index(methods, clean_text(item.get("method") or "standard")),
                key=_key(prefix, "method"),
                format_func=lambda value: {
                    "standard": _tr("Standard score (mean 0, standard deviation 1)"),
                    "minmax": _tr("Min-max range (0 to 1)"),
                    "robust": _tr("Robust scale (median and IQR)"),
                }[value],
            )
            item = _render_transform_output_target(item, prefix=prefix, columns=item["columns"])

    elif kind == "replace_text":
        item["columns"] = _transform_columns_input(
            "Text columns", columns, frame=frame, key=_key(prefix, "columns")
        )
        item["pattern"] = st.text_input(
            _tr("Find"),
            value=str(item.get("pattern") or item.get("search") or item.get("find") or ""),
            key=_key(prefix, "pattern"),
        )
        item["replacement"] = st.text_input(
            _tr("Replace with"),
            value=str(item.get("replacement") or ""),
            key=_key(prefix, "replacement"),
        )
        c1, c2, c3 = st.columns(3)
        with c1:
            item["regex"] = st.checkbox(
                _tr("Regular expression"), value=bool(item.get("regex", False)), key=_key(prefix, "regex")
            )
        with c2:
            item["case_sensitive"] = st.checkbox(
                _tr("Case sensitive"), value=bool(item.get("case_sensitive", True)), key=_key(prefix, "case_sensitive")
            )
        with c3:
            item["whole_cell"] = st.checkbox(
                _tr("Match the whole cell"), value=bool(item.get("whole_cell", False)), key=_key(prefix, "whole_cell")
            )

    elif kind == "parse_datetime":
        column = _transform_single_column_input(
            "Source column", (columns or [""])[0], frame=frame, key=_key(prefix, "column")
        )
        item["columns"] = [column] if column else []
        item["target"] = st.text_input(
            _tr("Output column (leave empty to overwrite)"),
            value=clean_text(item.get("target")),
            key=_key(prefix, "target"),
        )
        item["date_format"] = st.text_input(
            _tr("Date format (optional)"),
            value=clean_text(item.get("date_format") or item.get("format")),
            key=_key(prefix, "date_format"),
            placeholder="%Y-%m-%d",
        )
        item["dayfirst"] = st.checkbox(
            _tr("Day appears before month"),
            value=bool(item.get("dayfirst", True)),
            key=_key(prefix, "dayfirst"),
        )
        item["utc"] = st.checkbox(
            _tr("Convert to UTC"),
            value=bool(item.get("utc", False)),
            key=_key(prefix, "utc"),
        )
        item["errors"] = st.selectbox(
            _tr("Invalid dates"),
            ["coerce", "raise", "ignore"],
            index=_index(["coerce", "raise", "ignore"], clean_text(item.get("errors") or "coerce")),
            key=_key(prefix, "errors"),
        )

    elif kind == "date_part":
        column = _transform_single_column_input(
            "Date column", (columns or [""])[0], frame=frame, key=_key(prefix, "column")
        )
        item["columns"] = [column] if column else []
        item["part"] = st.selectbox(
            _tr("Date component"),
            list(DATE_PARTS),
            index=_index(list(DATE_PARTS), clean_text(item.get("part") or "year")),
            key=_key(prefix, "part"),
        )
        item["target"] = st.text_input(
            _tr("Output column"),
            value=clean_text(item.get("target")) or (f"{column}_{item['part']}" if column else "date_part"),
            key=_key(prefix, "target"),
        )

    elif kind == "derive":
        item["target"] = st.text_input(
            _tr("New column name"),
            value=clean_text(item.get("target")) or "new_column",
            key=_key(prefix, "target"),
        )
        item["expression"] = st.text_area(
            _tr("Pandas expression"),
            value=clean_text(item.get("expression")),
            key=_key(prefix, "expression"),
            help=_tr("Use column names and arithmetic operators, for example: revenue - cost."),
        )
        if isinstance(frame, pd.DataFrame):
            st.caption(_tr("Available columns: {columns}", columns=", ".join(_frame_columns(frame))))

    elif kind in {"concat", "coalesce"}:
        item["columns"] = _transform_columns_input(
            "Source columns (in order)", columns, frame=frame, key=_key(prefix, "columns")
        )
        item["target"] = st.text_input(
            _tr("Output column"),
            value=clean_text(item.get("target")) or ("combined_text" if kind == "concat" else "combined_value"),
            key=_key(prefix, "target"),
        )
        if kind == "concat":
            item["separator"] = st.text_input(
                _tr("Separator"),
                value=str(item.get("separator") if item.get("separator") is not None else " "),
                key=_key(prefix, "separator"),
            )
            item["skip_missing"] = st.checkbox(
                _tr("Skip missing source values"),
                value=bool(item.get("skip_missing", True)),
                key=_key(prefix, "skip_missing"),
            )

    elif kind == "sort":
        item["columns"] = _transform_columns_input(
            "Sort columns (in priority order)", columns, frame=frame, key=_key(prefix, "columns")
        )
        item["ascending"] = st.checkbox(
            _tr("Ascending order"), value=bool(item.get("ascending", True)), key=_key(prefix, "ascending")
        )
        item["na_position"] = st.radio(
            _tr("Missing values"),
            ["last", "first"],
            index=_index(["last", "first"], clean_text(item.get("na_position") or "last")),
            key=_key(prefix, "na_position"),
            horizontal=True,
            format_func=lambda value: _tr("At the end") if value == "last" else _tr("At the beginning"),
        )

    elif kind == "deduplicate":
        item["columns"] = _transform_columns_input(
            "Columns defining a duplicate (leave empty to compare complete rows)",
            columns,
            frame=frame,
            key=_key(prefix, "columns"),
        )
        keep_options = ["first", "last", "false"]
        keep_value = "false" if item.get("keep") is False else clean_text(item.get("keep") or "first")
        item["keep"] = st.selectbox(
            _tr("Rows to keep"),
            keep_options,
            index=_index(keep_options, keep_value),
            key=_key(prefix, "keep"),
            format_func=lambda value: {
                "first": _tr("First occurrence"),
                "last": _tr("Last occurrence"),
                "false": _tr("Remove every duplicated occurrence"),
            }[value],
        )

    return item


def _smart_missing_value_operations(frame: pd.DataFrame) -> list[dict[str, Any]]:
    numeric: list[str] = []
    categorical: list[str] = []
    all_missing: list[str] = []
    for column in frame.columns:
        missing = int(frame[column].isna().sum())
        if not missing:
            continue
        if missing == len(frame):
            all_missing.append(str(column))
        elif pd.api.types.is_numeric_dtype(frame[column]):
            numeric.append(str(column))
        else:
            categorical.append(str(column))
    operations: list[dict[str, Any]] = []
    if numeric:
        item = _default_transform_operation("fillna", frame)
        item.update({"columns": numeric, "strategy": "median"})
        operations.append(item)
    if categorical:
        item = _default_transform_operation("fillna", frame)
        item.update({"columns": categorical, "strategy": "mode"})
        operations.append(item)
    if all_missing:
        item = _default_transform_operation("fillna", frame)
        item.update({"columns": all_missing, "strategy": "constant", "value": "Missing"})
        operations.append(item)
    return operations


def _transform_editor(config: dict[str, Any], prefix: str, frame: pd.DataFrame | None) -> dict[str, Any]:
    """Render the native, ordered, user-friendly Data Transformation Studio."""

    result = deepcopy(config)
    state_key, operations = _transform_draft(prefix, result)

    st.markdown(f"### {_tr('Data Transformation Studio')}")
    st.caption(
        _tr(
            "Build an ordered cleaning and feature-preparation pipeline. Each operation receives the result of the previous operation."
        )
    )
    st.success(
        _tr(
            "Missing values are handled here: choose Fill missing values to use a constant, mean, median, mode, neighbouring value or interpolation."
        )
    )

    if isinstance(frame, pd.DataFrame):
        metrics = st.columns(4)
        metrics[0].metric(_tr("Records"), int(len(frame)))
        metrics[1].metric(_tr("Columns"), int(len(frame.columns)))
        metrics[2].metric(_tr("Missing cells"), int(frame.isna().sum().sum()))
        metrics[3].metric(_tr("Duplicate rows"), int(frame.duplicated().sum()))
    else:
        st.info(
            _tr(
                "No preview dataset is materialised yet. The complete pipeline remains editable and savable; data-driven suggestions and previews appear after a compatible input is connected."
            )
        )

    st.markdown(f"#### {_tr('Quick actions')}")
    st.caption(
        _tr(
            "Choose a common operation below. Buttons are arranged in a compact two-column grid; every operation remains editable after it is added."
        )
    )
    quick_specs = [
        ("fillna", "Fill missing", "🩹", "Fill empty cells with a constant, statistic, neighbouring value or interpolation."),
        ("astype", "Convert type", "🔤", "Convert selected columns to text, numeric, boolean, category or date/time."),
        ("normalize_whitespace", "Clean text", "🧹", "Trim and normalise text without changing unrelated columns."),
        ("deduplicate", "Remove duplicates", "🧬", "Remove repeated records using all columns or a selected key."),
        ("derive", "Calculated column", "➕", "Create a new column from an expression or selected source columns."),
    ]
    for row_start in range(0, len(quick_specs), 2):
        row_specs = quick_specs[row_start : row_start + 2]
        if len(row_specs) == 1:
            kind, label, icon, help_text = row_specs[0]
            if st.button(
                f"{icon} {_tr(label)}",
                key=_key(prefix, f"transform.quick.{kind}"),
                width='stretch',
                help=_tr(help_text),
            ):
                operations.append(_default_transform_operation(kind, frame))
                _store_transform_draft(state_key, operations)
                _safe_rerun()
            continue
        quick_columns = st.columns(2, gap="medium")
        for column, (kind, label, icon, help_text) in zip(quick_columns, row_specs):
            if column.button(
                f"{icon} {_tr(label)}",
                key=_key(prefix, f"transform.quick.{kind}"),
                width='stretch',
                help=_tr(help_text),
            ):
                operations.append(_default_transform_operation(kind, frame))
                _store_transform_draft(state_key, operations)
                _safe_rerun()

    if isinstance(frame, pd.DataFrame) and bool(frame.isna().any().any()):
        if st.button(
            f"✨ {_tr('Build a sensible missing-value plan automatically')}",
            key=_key(prefix, "transform.quick.smart_missing"),
            width='stretch',
        ):
            operations.extend(_smart_missing_value_operations(frame))
            _store_transform_draft(state_key, operations)
            _safe_rerun()

    kind_to_add = st.selectbox(
        _tr("Add another operation"),
        list(SUPPORTED_TRANSFORM_OPERATIONS),
        index=_index(list(SUPPORTED_TRANSFORM_OPERATIONS), "fillna"),
        key=_key(prefix, "transform.add.kind"),
        format_func=_transform_operation_label,
    )
    if st.button(
        f"＋ {_tr('Add operation')}",
        key=_key(prefix, "transform.add.button"),
        width='stretch',
    ):
        operations.append(_default_transform_operation(kind_to_add, frame))
        _store_transform_draft(state_key, operations)
        _safe_rerun()

    execution_options = st.columns(3)
    with execution_options[0]:
        result["strict"] = st.checkbox(
            _tr("Require every configured column to exist"),
            value=bool(result.get("strict", True)),
            key=_key(prefix, "transform.strict"),
            help=_tr("When disabled, missing configured columns are skipped and reported in the operation audit."),
        )
    with execution_options[1]:
        result["on_error"] = st.selectbox(
            _tr("When an operation fails"),
            ["stop", "skip"],
            index=_index(["stop", "skip"], clean_text(result.get("on_error") or "stop")),
            key=_key(prefix, "transform.on_error"),
            format_func=lambda value: _tr("Stop the transformation") if value == "stop" else _tr("Skip the failed operation and continue"),
        )
    with execution_options[2]:
        result["reset_index"] = st.checkbox(
            _tr("Reset row numbers after row operations"),
            value=bool(result.get("reset_index", True)),
            key=_key(prefix, "transform.reset_index"),
        )

    pipeline_tab, preview_tab, quality_tab = st.tabs(
        [_tr("Transformation pipeline"), _tr("Before / after preview"), _tr("Data quality")]
    )

    with pipeline_tab:
        if not operations:
            st.info(_tr("The pipeline is empty. Start with Fill missing values or choose another operation above."))
        for index, raw in enumerate(list(operations)):
            operation = deepcopy(raw)
            operation_id = clean_text(operation.get("operation_id")) or f"op-{uuid4().hex[:12]}"
            operation["operation_id"] = operation_id
            with st.expander(_transform_operation_summary(operation, index + 1), expanded=index == len(operations) - 1):
                actions = st.columns([5, 1, 1, 1, 1])
                with actions[0]:
                    st.caption(
                        _tr(
                            "Category: {category}",
                            category=_tr(TRANSFORM_OPERATION_CATEGORIES.get(clean_text(operation.get("type")), "Other")),
                        )
                    )
                with actions[1]:
                    if st.button("↑", key=_key(prefix, f"transform.{operation_id}.up"), help=_tr("Move up"), disabled=index == 0, width='stretch'):
                        operations[index - 1], operations[index] = operations[index], operations[index - 1]
                        _store_transform_draft(state_key, operations)
                        _safe_rerun()
                with actions[2]:
                    if st.button("↓", key=_key(prefix, f"transform.{operation_id}.down"), help=_tr("Move down"), disabled=index >= len(operations) - 1, width='stretch'):
                        operations[index + 1], operations[index] = operations[index], operations[index + 1]
                        _store_transform_draft(state_key, operations)
                        _safe_rerun()
                with actions[3]:
                    if st.button("⧉", key=_key(prefix, f"transform.{operation_id}.duplicate"), help=_tr("Duplicate"), width='stretch'):
                        duplicate = deepcopy(operation)
                        duplicate["operation_id"] = f"op-{uuid4().hex[:12]}"
                        operations.insert(index + 1, duplicate)
                        _store_transform_draft(state_key, operations)
                        _safe_rerun()
                with actions[4]:
                    if st.button("✕", key=_key(prefix, f"transform.{operation_id}.remove"), help=_tr("Remove"), width='stretch'):
                        operations.pop(index)
                        _store_transform_draft(state_key, operations)
                        _safe_rerun()

                operations[index] = _render_transform_operation(
                    operation,
                    prefix=_key(prefix, f"transform.{operation_id}.form"),
                    frame=frame,
                )

        operations = _store_transform_draft(state_key, operations)
        st.caption(
            _tr(
                "Use the outer Save parameters button to persist this ordered pipeline. The reusable definition is unchanged unless you edit the definition itself."
            )
        )

    with preview_tab:
        if not isinstance(frame, pd.DataFrame):
            st.info(_tr("Connect or select a dataset to calculate the before / after preview."))
        else:
            preview_limit = min(5000, max(100, int(len(frame))))
            sample = frame.head(preview_limit).copy()
            if len(frame) > len(sample):
                st.caption(
                    _tr(
                        "Preview uses the first {rows} records; runtime processes the complete dataset.",
                        rows=len(sample),
                    )
                )
            transformed, metadata = apply_transform_operations(
                sample,
                operations,
                strict=False,
                on_error="skip",
                reset_index=bool(result.get("reset_index", True)),
            )
            metrics = st.columns(4)
            metrics[0].metric(_tr("Output records"), int(len(transformed)), delta=int(metadata.get("record_delta", 0)))
            metrics[1].metric(_tr("Output columns"), int(len(transformed.columns)), delta=int(metadata.get("column_delta", 0)))
            metrics[2].metric(_tr("Missing cells after"), int(transformed.isna().sum().sum()), delta=int(metadata.get("missing_delta", 0)))
            metrics[3].metric(_tr("Enabled operations"), int(metadata.get("enabled_operation_count", 0)))
            before_tab, after_tab, audit_tab = st.tabs([_tr("Before"), _tr("After"), _tr("Operation audit")])
            with before_tab:
                display, _ = dataframe_for_display(sample.head(200))
                st.dataframe(display, width='stretch', hide_index=True)
            with after_tab:
                display, _ = dataframe_for_display(transformed.head(200))
                st.dataframe(display, width='stretch', hide_index=True)
            with audit_tab:
                audit_rows: list[dict[str, Any]] = []
                for item in list(metadata.get("operations") or []):
                    audit_rows.append(
                        {
                            _tr("Step"): item.get("index"),
                            _tr("Operation"): _transform_operation_label(item.get("type")),
                            _tr("Status"): item.get("status"),
                            _tr("Affected"): item.get("affected"),
                            _tr("Records before"): item.get("records_before"),
                            _tr("Records after"): item.get("records_after"),
                            _tr("Missing before"): item.get("missing_before"),
                            _tr("Missing after"): item.get("missing_after"),
                            _tr("Error"): item.get("error", ""),
                        }
                    )
                st.dataframe(pd.DataFrame(audit_rows), width='stretch', hide_index=True)
                failed = [item for item in metadata.get("operations", []) if item.get("status") == "SKIPPED_ERROR"]
                if failed:
                    st.warning(
                        _tr(
                            "{count} draft operation(s) could not be previewed. Fix their parameters before runtime execution.",
                            count=len(failed),
                        )
                    )

    with quality_tab:
        if not isinstance(frame, pd.DataFrame):
            st.info(_tr("Connect a dataset to inspect missing values, duplicate rows and column types."))
        else:
            missing = frame.isna().sum()
            quality_rows = [
                {
                    _tr("Column"): str(column),
                    _tr("Data type"): str(frame[column].dtype),
                    _tr("Missing values"): int(missing[column]),
                    _tr("Missing share (%)"): round((float(missing[column]) / len(frame) * 100.0) if len(frame) else 0.0, 2),
                    _tr("Unique values"): int(frame[column].nunique(dropna=True)),
                }
                for column in frame.columns
            ]
            st.dataframe(pd.DataFrame(quality_rows), width='stretch', hide_index=True)
            st.caption(_tr("Duplicate rows: {count}", count=int(frame.duplicated().sum())))

    operations = _store_transform_draft(state_key, operations)
    result["operations"] = operations
    return result

def _seed_filter_state(config: Mapping[str, Any], prefix: str) -> None:
    """Seed the native condition-tree editor from the 3.3 canonical contract."""

    from survey_studio.condition_tree import ensure_tree

    tree_key = _key(prefix, "builder.tree")
    if tree_key in st.session_state:
        return
    tree = ensure_tree(dict(config.get("condition_tree") or {}))
    st.session_state[tree_key] = tree
    st.session_state[_key(prefix, "friendly.filter.seed")] = _json_hash(tree)
    if str(config.get("sql") or "").strip():
        st.session_state[_key(prefix, "builder.sql")] = str(config.get("sql"))
    if str(config.get("natural_language") or "").strip():
        st.session_state[_key(prefix, "builder.natural_description")] = str(config.get("natural_language"))


def _filter_editor(config: dict[str, Any], prefix: str, frame: pd.DataFrame | None, workspace_dir: Path) -> dict[str, Any]:
    """Edit the canonical Condition Tree and keep SQL/NL as readable projections."""

    if not isinstance(frame, pd.DataFrame):
        raise ValueError(_tr("A dataset input is required before the filter can be edited."))

    result = deepcopy(config)
    from survey_studio.condition_tree import tree_to_natural, tree_to_select
    from survey_studio.filter_ui import RichFilterWorkspace, build_preview
    from survey_studio.profiling import ProfilingService
    from survey_studio.studio import SurveyAnalyticsStudio

    workspace_dir.mkdir(parents=True, exist_ok=True)
    _seed_filter_state(result, prefix)
    studio = SurveyAnalyticsStudio(workspace_dir)

    def set_selection(selected: pd.DataFrame, description: str, definition: dict[str, Any]) -> None:
        st.session_state[_key(prefix, "filter.selection.rows")] = int(len(selected))
        st.session_state[_key(prefix, "filter.selection.description")] = description

    workspace = RichFilterWorkspace(
        studio=studio,
        dataset_id="block_editor_dataset",
        frame=frame,
        key=lambda suffix: _key(prefix, suffix),
        set_selection=set_selection,
        get_profile=lambda: ProfilingService().profile(frame, dataset_id="block_editor_dataset"),
        assistance_mode=_assistant_mode(prefix, result),
    )
    workspace.render()
    tree = workspace.tree
    preview = build_preview(studio, frame, tree)
    result.update(
        {
            "condition_tree": tree,
            "sql": str(st.session_state.get(workspace.sql_key) or tree_to_select(tree)),
            "natural_language": tree_to_natural(tree),
        }
    )
    if preview.errors:
        st.error("; ".join(preview.errors))
    else:
        st.caption(
            _tr(
                "This exact canonical tree will be executed by the block: {rows} of {all_rows} records.",
                rows=len(preview.frame),
                all_rows=len(frame),
            )
        )
    return result


def _filter_editor_without_frame(config: dict[str, Any], prefix: str) -> dict[str, Any]:
    """Configuration-only filter editor used before a dataset is available.

    SQL remains a first-class, user-friendly representation and can be parsed
    into the canonical Condition Tree without knowing the source columns.  The
    full Condition Tree/Value Explorer preview is enabled automatically after a
    dataset input is connected.
    """

    from survey_studio.condition_tree import (
        condition_fields,
        ensure_tree,
        sql_to_tree,
        tree_counts,
        tree_to_natural,
        tree_to_select,
    )

    result = deepcopy(config)
    session_tree_key = _key(prefix, "filter.configuration_only.tree")
    configured_tree = ensure_tree(result.get("condition_tree") or {})
    tree = ensure_tree(st.session_state.get(session_tree_key) or configured_tree)
    default_sql = str(result.get("sql") or tree_to_select(tree))
    default_natural = str(result.get("natural_language") or tree_to_natural(tree))

    st.caption(
        _tr(
            "You can define the filter now using SQL. Connect a dataset later to enable the graphical Condition Tree, Value Explorer and record preview."
        )
    )
    sql_text = st.text_area(
        _tr("SQL filter"),
        value=default_sql,
        height=150,
        key=_key(prefix, "filter.configuration_only.sql"),
        help=_tr("Use a SELECT ... WHERE ... statement or a WHERE expression understood by the filter parser."),
    )
    natural_text = st.text_area(
        _tr("Natural-language description"),
        value=default_natural,
        height=100,
        key=_key(prefix, "filter.configuration_only.nl"),
        help=_tr("This description is stored with the filter. The connected-data editor can regenerate it from the canonical tree."),
    )

    apply_col, restore_col = st.columns(2)
    if apply_col.button(
        _tr("Apply SQL to Condition Tree"),
        key=_key(prefix, "filter.configuration_only.apply_sql"),
        type="primary",
        width='stretch',
    ):
        try:
            tree = ensure_tree(sql_to_tree(sql_text, columns=None))
            st.session_state[session_tree_key] = tree
            st.success(_tr("SQL was converted to the canonical Condition Tree. Save parameters to persist it."))
        except Exception as exc:
            st.error(_tr("SQL could not be converted to the filter tree: {error}", error=exc))
    if restore_col.button(
        _tr("Restore SQL from current tree"),
        key=_key(prefix, "filter.configuration_only.restore_sql"),
        width='stretch',
    ):
        st.session_state[_key(prefix, "filter.configuration_only.sql")] = tree_to_select(tree)
        st.session_state[_key(prefix, "filter.configuration_only.nl")] = tree_to_natural(tree)
        _safe_rerun()

    result["condition_tree"] = ensure_tree(tree)
    result["sql"] = tree_to_select(tree)
    result["natural_language"] = natural_text.strip() or tree_to_natural(tree)

    rules, groups, depth = tree_counts(tree)
    c1, c2, c3 = st.columns(3)
    c1.metric(_tr("Rules"), rules)
    c2.metric(_tr("Groups"), groups)
    c3.metric(_tr("Depth"), depth)
    st.info(tree_to_natural(tree))
    fields = sorted(condition_fields(tree))
    if fields:
        st.caption(f"{_tr('Referenced fields')}: " + ", ".join(fields))
    else:
        st.caption(_tr("The current filter accepts all records."))
    return result


def _aggregation_editor(config: dict[str, Any], prefix: str, frame: pd.DataFrame | None) -> dict[str, Any]:
    result = deepcopy(config)
    columns = _frame_columns(frame)
    result["group_by"] = st.multiselect(_tr("Group by"), columns, default=[value for value in result.get("group_by", []) if value in columns], key=_key(prefix, "aggregation.groups"))
    rows = [
        {_tr("Column"): column, _tr("Aggregation"): operation, _tr("Output name"): ""}
        for column, raw in dict(result.get("aggregations") or {}).items()
        for operation in ([raw] if isinstance(raw, str) else list(raw or []))
    ]
    edited = st.data_editor(
        rows,
        num_rows="dynamic",
        width='stretch',
        hide_index=True,
        key=_key(prefix, "aggregation.rows"),
        column_config={
            _tr("Column"): st.column_config.SelectboxColumn(options=columns or None),
            _tr("Aggregation"): st.column_config.SelectboxColumn(options=AGGREGATIONS),
        },
    )
    rows = edited.to_dict(orient="records") if isinstance(edited, pd.DataFrame) else list(edited or [])
    aggregations: dict[str, Any] = {}
    aliases: dict[str, str] = {}
    for row in rows:
        column = clean_text(row.get(_tr("Column")))
        operation = clean_text(row.get(_tr("Aggregation")))
        if not column or not operation:
            continue
        existing = aggregations.get(column)
        if existing is None:
            aggregations[column] = operation
        elif isinstance(existing, list):
            existing.append(operation)
        else:
            aggregations[column] = [existing, operation]
        alias = clean_text(row.get(_tr("Output name")))
        if alias:
            aliases[f"{column}__{operation}"] = alias
    result["aggregations"] = aggregations
    result["output_aliases"] = aliases
    result["count_name"] = st.text_input(_tr("Count column name"), value=str(result.get("count_name") or "record_count"), key=_key(prefix, "aggregation.count_name"))
    return result


def _join_editor(config: dict[str, Any], prefix: str, frames: Mapping[str, pd.DataFrame]) -> dict[str, Any]:
    """Dedicated step-by-step editor for joining 2..N datasets."""

    result = deepcopy(config)
    names = list(frames)
    if len(names) < 2:
        return result

    st.markdown(f"#### {_tr('JOIN inputs')}")
    st.dataframe(
        [
            {
                _tr("Dataset"): name,
                _tr("Rows"): len(frames[name]),
                _tr("Columns"): len(frames[name].columns),
                _tr("Key candidates"): ", ".join(str(column) for column in frames[name].columns[:12]),
            }
            for name in names
        ],
        width='stretch',
        hide_index=True,
    )
    st.caption(
        _tr(
            "Choose the base dataset, then define each JOIN step. The accumulated result is always the left side of the next step."
        )
    )

    existing_steps = [item for item in list(result.get("join_steps") or []) if isinstance(item, Mapping)]
    base_name = st.selectbox(
        _tr("Base (left) dataset"),
        names,
        index=_index(names, str(result.get("left_dataset") or names[0])),
        key=_key(prefix, "join.left_dataset"),
    )
    result["left_dataset"] = base_name
    maximum_steps = max(1, len(names) - 1)
    default_steps = min(maximum_steps, max(1, len(existing_steps) or maximum_steps))
    step_count = int(
        st.number_input(
            _tr("Number of JOIN steps"),
            min_value=1,
            max_value=maximum_steps,
            value=default_steps,
            step=1,
            key=_key(prefix, "join.step_count"),
        )
    )

    accumulated = frames[base_name].copy()
    used_right: set[str] = set()
    steps: list[dict[str, Any]] = []
    lineage_rows: list[dict[str, Any]] = []
    preview_error: str | None = None

    for index in range(step_count):
        previous = dict(existing_steps[index]) if index < len(existing_steps) else {}
        candidates = [name for name in names if name != base_name and name not in used_right]
        previous_right = str(previous.get("right_dataset") or "")
        if previous_right and previous_right in names and previous_right not in candidates and previous_right != base_name:
            candidates.insert(0, previous_right)
        if not candidates:
            break
        default_right = previous_right if previous_right in candidates else candidates[0]
        with st.expander(
            _tr("JOIN step {number}", number=index + 1),
            expanded=True,
        ):
            c1, c2 = st.columns([2, 1])
            right_name = c1.selectbox(
                _tr("Right dataset"),
                candidates,
                index=_index(candidates, default_right),
                key=_key(prefix, f"join.{index}.right"),
            )
            how = c2.selectbox(
                _tr("Join type"),
                JOIN_TYPES,
                index=_index(JOIN_TYPES, str(previous.get("how") or "left")),
                key=_key(prefix, f"join.{index}.how"),
            )
            right = frames[right_name]
            left_columns = [str(column) for column in accumulated.columns]
            right_columns = [str(column) for column in right.columns]
            common = sorted(set(left_columns) & set(right_columns))
            if how != "cross" and (not left_columns or not right_columns):
                st.error(_tr("JOIN requires columns on both sides unless Cross join is selected."))
                preview_error = _tr("One of the selected datasets has no columns.")
                break

            step: dict[str, Any] = {"right_dataset": right_name, "how": how}
            if how != "cross":
                default_mode = "same" if previous.get("on") or (not previous.get("left_on") and common) else "different"
                key_mode = st.radio(
                    _tr("Join key mode"),
                    ["same", "different"],
                    index=0 if default_mode == "same" else 1,
                    horizontal=True,
                    format_func=lambda value: _tr("Same column name") if value == "same" else _tr("Different left and right keys"),
                    key=_key(prefix, f"join.{index}.key_mode"),
                )
                if key_mode == "same":
                    if not common:
                        st.error(_tr("These datasets have no column with the same name. Use different left and right keys."))
                        left_key = left_columns[0] if left_columns else ""
                        right_key = right_columns[0] if right_columns else ""
                        step["left_on"] = left_key
                        step["right_on"] = right_key
                    else:
                        on = st.selectbox(
                            _tr("Common key"),
                            common,
                            index=_index(common, str(previous.get("on") or common[0])),
                            key=_key(prefix, f"join.{index}.on"),
                        )
                        step["on"] = on
                else:
                    kc1, kc2 = st.columns(2)
                    left_key = kc1.selectbox(
                        _tr("Left key"),
                        left_columns,
                        index=_index(left_columns, str(previous.get("left_on") or (common[0] if common else left_columns[0]))),
                        key=_key(prefix, f"join.{index}.left_on"),
                    )
                    right_key = kc2.selectbox(
                        _tr("Right key"),
                        right_columns,
                        index=_index(right_columns, str(previous.get("right_on") or (left_key if left_key in right_columns else right_columns[0]))),
                        key=_key(prefix, f"join.{index}.right_on"),
                    )
                    step["left_on"] = left_key
                    step["right_on"] = right_key

            c3, c4, c5 = st.columns([1, 1, 1.3])
            previous_suffixes = list(previous.get("suffixes") or ["_left", "_right"])
            while len(previous_suffixes) < 2:
                previous_suffixes.append("_right")
            left_suffix = c3.text_input(
                _tr("Left suffix"),
                value=str(previous_suffixes[0] or "_left"),
                key=_key(prefix, f"join.{index}.left_suffix"),
            )
            right_suffix = c4.text_input(
                _tr("Right suffix"),
                value=str(previous_suffixes[1] or "_right"),
                key=_key(prefix, f"join.{index}.right_suffix"),
            )
            validation_options = ["many_to_many", "one_to_one", "one_to_many", "many_to_one"]
            validation = c5.selectbox(
                _tr("Relationship validation"),
                validation_options,
                index=_index(validation_options, str(previous.get("relationship") or "many_to_many")),
                key=_key(prefix, f"join.{index}.validate"),
                help=_tr("Use one_to_one / one_to_many / many_to_one to detect accidental duplicate keys."),
            )
            drop_right = st.checkbox(
                _tr("Drop duplicate right key after JOIN"),
                value=bool(previous.get("drop_right_keys", False)),
                key=_key(prefix, f"join.{index}.drop_right"),
            )
            step.update(
                suffixes=[left_suffix or "_left", right_suffix or "_right"],
                validate=validation,
                drop_right_keys=drop_right,
            )

            try:
                kwargs: dict[str, Any] = {"how": how, "suffixes": tuple(step["suffixes"])}
                if how != "cross":
                    if step.get("on"):
                        kwargs["on"] = step["on"]
                    else:
                        kwargs["left_on"] = step.get("left_on")
                        kwargs["right_on"] = step.get("right_on")
                    if validation != "many_to_many":
                        kwargs["validate"] = validation
                before_rows = len(accumulated)
                accumulated = accumulated.merge(right, **kwargs)
                if drop_right and kwargs.get("right_on") != kwargs.get("left_on"):
                    right_key = str(kwargs.get("right_on") or "")
                    suffixes = tuple(step["suffixes"])
                    candidates_to_drop = [right_key, f"{right_key}{suffixes[1]}"] if right_key else []
                    accumulated = accumulated.drop(
                        columns=[column for column in candidates_to_drop if column in accumulated.columns],
                        errors="ignore",
                    )
                lineage_rows.append(
                    {
                        _tr("Step"): index + 1,
                        _tr("Left input rows"): before_rows,
                        _tr("Right dataset"): right_name,
                        _tr("Right input rows"): len(right),
                        _tr("Output rows"): len(accumulated),
                        _tr("Output columns"): len(accumulated.columns),
                    }
                )
                st.success(
                    _tr(
                        "Step preview: {rows} rows and {columns} columns.",
                        rows=len(accumulated),
                        columns=len(accumulated.columns),
                    )
                )
            except Exception as exc:
                preview_error = str(exc)
                st.error(f"{_tr('JOIN configuration is not valid')}: {exc}")

        used_right.add(right_name)
        steps.append(step)

    result["join_steps"] = steps

    if lineage_rows:
        st.markdown(f"#### {_tr('JOIN plan and cardinality')}")
        st.dataframe(lineage_rows, width='stretch', hide_index=True)
    if preview_error is None and steps:
        with st.expander(_tr("Final JOIN preview"), expanded=True):
            st.dataframe(accumulated.head(200), width='stretch', hide_index=True)
    return result


def _question_type_value(value: Any) -> str:
    raw = getattr(value, "value", value)
    return str(raw or "text")



def _join_editor_without_frames(config: dict[str, Any], prefix: str) -> dict[str, Any]:
    """Edit JOIN steps manually before two datasets are connected."""

    result = deepcopy(config)
    existing_steps = [dict(item) for item in list(result.get("join_steps") or []) if isinstance(item, Mapping)]
    result["left_dataset"] = st.text_input(
        _tr("Base (left) dataset"),
        value=str(result.get("left_dataset") or ""),
        key=_key(prefix, "join.manual.left_dataset"),
        help=_tr("Use the input-port/dataset name that will become the initial left side of the JOIN."),
    )
    rows: list[dict[str, Any]] = []
    for step in existing_steps:
        suffixes = list(step.get("suffixes") or ["_left", "_right"])
        suffixes = (suffixes + ["_right"])[:2]
        rows.append(
            {
                _tr("Enabled"): True,
                _tr("Right dataset"): str(step.get("right_dataset") or ""),
                _tr("Join type"): str(step.get("how") or "left"),
                _tr("Common key"): str(step.get("on") or ""),
                _tr("Left key"): str(step.get("left_on") or ""),
                _tr("Right key"): str(step.get("right_on") or ""),
                _tr("Relationship"): str(step.get("relationship") or "many_to_many"),
                _tr("Left suffix"): str(suffixes[0]),
                _tr("Right suffix"): str(suffixes[1]),
                _tr("Drop right key"): bool(step.get("drop_right_keys", False)),
            }
        )

    st.caption(
        _tr(
            "Define the JOIN contract manually. After two or more datasets are connected, the editor will list real columns, profile keys and preview every JOIN step."
        )
    )
    edited = st.data_editor(
        rows,
        num_rows="dynamic",
        width='stretch',
        hide_index=True,
        key=_key(prefix, "join.manual.steps"),
        column_config={
            _tr("Enabled"): st.column_config.CheckboxColumn(required=True),
            _tr("Join type"): st.column_config.SelectboxColumn(options=JOIN_TYPES, required=True),
            _tr("Relationship"): st.column_config.SelectboxColumn(
                options=["many_to_many", "one_to_one", "one_to_many", "many_to_one"],
                required=True,
            ),
            _tr("Drop right key"): st.column_config.CheckboxColumn(),
        },
    )
    edited_rows = edited.to_dict(orient="records") if isinstance(edited, pd.DataFrame) else list(edited or [])
    steps: list[dict[str, Any]] = []
    incomplete = 0
    for row in edited_rows:
        if not bool(row.get(_tr("Enabled"), True)):
            continue
        right_dataset = clean_text(row.get(_tr("Right dataset")))
        how = clean_text(row.get(_tr("Join type"))) or "left"
        if not right_dataset:
            incomplete += 1
            continue
        step: dict[str, Any] = {
            "right_dataset": right_dataset,
            "how": how,
            "suffixes": [
                clean_text(row.get(_tr("Left suffix"))) or "_left",
                clean_text(row.get(_tr("Right suffix"))) or "_right",
            ],
            "relationship": clean_text(row.get(_tr("Relationship"))) or "many_to_many",
            "drop_right_keys": bool(row.get(_tr("Drop right key"), False)),
        }
        if how != "cross":
            common_key = clean_text(row.get(_tr("Common key")))
            left_key = clean_text(row.get(_tr("Left key")))
            right_key = clean_text(row.get(_tr("Right key")))
            if common_key:
                step["on"] = common_key
            elif left_key and right_key:
                step["left_on"] = left_key
                step["right_on"] = right_key
            else:
                incomplete += 1
                continue
        steps.append(step)
    result["join_steps"] = steps
    if incomplete:
        st.warning(
            _tr(
                "{count} incomplete JOIN row(s) were not added. Provide a right dataset and either a common key or both left/right keys.",
                count=incomplete,
            )
        )
    if not steps:
        st.info(_tr("Add the first JOIN step. Cross join needs no key; other join types need a common key or separate left/right keys."))
    return result


def _form_schema_editor(config: dict[str, Any], prefix: str, workspace_dir: Path) -> dict[str, Any]:
    """Native form-schema editor using the mature Ankieterm AI service directly."""

    result, prefix = _consume_specialized_editor_draft(prefix, "form", config)
    schema = deepcopy(dict(result.get("form_schema") or {}))
    schema.setdefault("schema_id", "")
    schema.setdefault("anonymous", True)
    schema.setdefault("metadata", {})
    workspace_dir.mkdir(parents=True, exist_ok=True)

    with st.expander(_tr("Generate or extend the form with AI"), expanded=False):
        from survey_studio.ai import AIService

        ai_service = AIService(workspace_dir)
        provider = ai_service.config.provider or "disabled"
        model = ai_service.config.model or "—"
        assistant_mode = _assistant_mode(prefix, result)
        status = {
            "manual": _tr("manual — AI disabled"),
            "local": _tr("local deterministic assistant"),
            "ai_preferred": _tr("AI preferred with local fallback"),
            "ai_required": _tr("AI required without fallback"),
        }[assistant_mode]
        st.caption(_tr("Generator mode: {status} · provider: {provider} · model: {model}", status=status, provider=provider, model=model))
        goal = st.text_area(
            _tr("Form goal in natural language"),
            value=str(result.get("ai_goal") or schema.get("purpose") or ""),
            key=_key(prefix, "form.ai_goal"),
            placeholder=_tr("Example: registration form for a training course with consent, experience level and expectations."),
        )
        result["ai_goal"] = goal
        generation_mode = st.radio(
            _tr("Generation mode"),
            ["replace", "append"],
            horizontal=True,
            format_func=lambda value: _tr("Replace current questions") if value == "replace" else _tr("Append to current questions"),
            key=_key(prefix, "form.ai_mode"),
        )
        generate_label = (
            _tr("Generate form draft locally")
            if assistant_mode == "local"
            else _tr("Generate friendly form draft")
        )
        if st.button(
            generate_label,
            key=_key(prefix, "form.ai_generate"),
            type="primary",
            width='stretch',
            disabled=assistant_mode == "manual",
        ):
            if not goal.strip():
                st.warning(_tr("Describe the form goal first."))
            elif assistant_mode == "ai_required" and not ai_service.available:
                st.error(_tr("AI is required for this operation, but no usable provider/model/API key is configured."))
            else:
                try:
                    generation_error = ""
                    if assistant_mode == "local":
                        plan = ai_service.heuristic_survey(goal)
                        source = "local"
                    else:
                        try:
                            plan = ai_service.draft_survey(goal)
                            source = "ai" if ai_service.available else "local"
                        except Exception as ai_exc:
                            if assistant_mode == "ai_required":
                                raise
                            plan = ai_service.heuristic_survey(goal)
                            source = "local"
                            generation_error = str(ai_exc)
                    applied = apply_form_draft(
                        result,
                        plan,
                        goal=goal,
                        mode="append" if generation_mode == "append" else "replace",
                    )
                    _append_assistance_disclosure(
                        applied,
                        operation="Form draft generation",
                        requested=assistant_mode in {"ai_preferred", "ai_required"},
                        source=source,
                        provider=provider,
                        model=model if model != "—" else "",
                        error=generation_error,
                        availability=configuration_diagnostic(ai_service.config),
                    )
                    st.session_state[_key(prefix, "form.ai_explanation")] = str(plan.explanation or "")
                    _queue_specialized_editor_draft(
                        prefix,
                        "form",
                        applied,
                        source=source,
                        operation="form draft generation",
                        change_count=max(1, len(plan.questions)),
                    )
                    _safe_rerun()
                except Exception as exc:
                    st.error(str(exc))
        if st.session_state.get(_key(prefix, "form.ai_explanation")):
            st.info(str(st.session_state[_key(prefix, "form.ai_explanation")]))

    identity1, identity2 = st.columns([2, 1])
    schema["schema_id"] = identity1.text_input(
        _tr("Schema ID"), value=str(schema.get("schema_id") or ""), key=_key(prefix, "form.schema_id")
    )
    schema["version"] = int(identity2.number_input(
        _tr("Schema version"), min_value=1, value=int(schema.get("version") or 1), step=1, key=_key(prefix, "form.version")
    ))
    schema["name"] = st.text_input(_tr("Form name"), value=str(schema.get("name") or "Nowy formularz"), key=_key(prefix, "form.name"))
    schema["description"] = st.text_area(_tr("Description"), value=str(schema.get("description") or ""), key=_key(prefix, "form.description"))
    schema["purpose"] = st.text_area(_tr("Purpose"), value=str(schema.get("purpose") or ""), key=_key(prefix, "form.purpose"))
    schema["consent_text"] = st.text_area(_tr("Consent text"), value=str(schema.get("consent_text") or ""), key=_key(prefix, "form.consent"))
    schema["anonymous"] = st.checkbox(_tr("Anonymous form"), value=bool(schema.get("anonymous", True)), key=_key(prefix, "form.anonymous"))

    revision = int(st.session_state.get(_key(prefix, "form.editor_revision"), 0))
    sections = list(st.session_state.get(_key(prefix, "form.sections.seed"), schema.get("sections") or []))
    section_rows = [
        {
            _tr("Section ID"): str(section.get("section_id") or f"section_{index + 1}"),
            _tr("Title"): str(section.get("title") or ""),
            _tr("Description"): str(section.get("description") or ""),
            _tr("Order"): int(section.get("order") or (index + 1) * 10),
            _tr("Enabled"): bool(section.get("enabled", True)),
        }
        for index, section in enumerate(sections)
        if isinstance(section, Mapping)
    ]
    edited_sections = st.data_editor(
        section_rows,
        num_rows="dynamic",
        width='stretch',
        hide_index=True,
        key=_key(prefix, f"form.sections.{revision}"),
        column_config={_tr("Enabled"): st.column_config.CheckboxColumn(), _tr("Order"): st.column_config.NumberColumn(step=10)},
    )
    section_rows = edited_sections.to_dict(orient="records") if isinstance(edited_sections, pd.DataFrame) else list(edited_sections or [])
    clean_sections = [
        {
            "section_id": clean_text(row.get(_tr("Section ID"))) or f"section_{index + 1}",
            "title": clean_text(row.get(_tr("Title"))),
            "description": clean_text(row.get(_tr("Description"))),
            "order": int(row.get(_tr("Order")) or (index + 1) * 10),
            "enabled": bool(row.get(_tr("Enabled"), True)),
            "fields": [],
        }
        for index, row in enumerate(section_rows)
        if clean_text(row.get(_tr("Title"))) or clean_text(row.get(_tr("Section ID")))
    ]
    if not clean_sections:
        clean_sections = [{"section_id": "main", "title": _tr("Main section"), "description": "", "order": 10, "enabled": True, "fields": []}]

    fields_key = _key(prefix, "form.fields.seed")
    fields = list(st.session_state.get(fields_key, []))
    if not fields:
        fields = [
            dict(field)
            for section in sections
            if isinstance(section, Mapping)
            for field in list(section.get("fields") or [])
            if isinstance(field, Mapping)
        ]
        st.session_state[fields_key] = deepcopy(fields)

    st.markdown(f"### {_tr('Questions')}")
    st.caption(
        _tr(
            "Use Add question for a guided form. Each question has its own card with type, section, options, validation and ordering. "
            "Bulk table editing remains available as an optional mode."
        )
    )
    template_labels = {
        "short_text": _tr("Short text"),
        "long_text": _tr("Long text"),
        "single_choice": _tr("Single choice"),
        "multiple_choice": _tr("Multiple choice"),
        "select": _tr("Select list"),
        "rating": _tr("Rating"),
        "number": _tr("Number"),
        "date": _tr("Date"),
        "email": _tr("E-mail"),
    }
    add1, add2 = st.columns([2, 1])
    template_id = add1.selectbox(
        _tr("Question type or template"),
        list(FORM_QUESTION_TEMPLATES),
        format_func=lambda value: template_labels.get(value, value),
        key=_key(prefix, "form.add_question_template"),
    )
    add_label = _tr("Add first question") if not fields else _tr("Add question")
    if add2.button(
        f"➕ {add_label}",
        key=_key(prefix, "form.add_question"),
        type="primary",
        width='stretch',
    ):
        used_ids = {str(item.get("field_id") or "") for item in fields if isinstance(item, Mapping)}
        counter = len(fields) + 1
        field_id = f"question_{counter}"
        while field_id in used_ids:
            counter += 1
            field_id = f"question_{counter}"
        template = deepcopy(FORM_QUESTION_TEMPLATES[template_id])
        fields.append(
            {
                "field_id": field_id,
                "section_id": clean_sections[0]["section_id"],
                "label": _tr(str(template["label"])),
                "field_type": str(template["field_type"]),
                "required": bool(template.get("required", False)),
                "options": list(template.get("options") or []),
                "default": None,
                "help_text": "",
                "order": (len(fields) + 1) * 10,
                "metadata": {},
            }
        )
        st.session_state[fields_key] = fields
        st.session_state[_key(prefix, "form.editor_revision")] = revision + 1
        _safe_rerun()

    editor_mode = st.radio(
        _tr("Question editing mode"),
        ["cards", "bulk"],
        horizontal=True,
        format_func=lambda value: _tr("Question cards") if value == "cards" else _tr("Bulk table"),
        key=_key(prefix, "form.question_editor_mode"),
    )
    field_types = ["text", "textarea", "number", "date", "datetime", "boolean", "single_choice", "multiple_choice", "select", "rating", "scale", "email", "phone", "file"]
    section_options = [row["section_id"] for row in clean_sections]
    clean_fields: list[dict[str, Any]] = []

    if editor_mode == "cards":
        if not fields:
            st.info(_tr("The form has no questions yet. Use Add first question above."))
        for index, raw_field in enumerate(fields):
            field = dict(raw_field) if isinstance(raw_field, Mapping) else {}
            field_id = clean_text(field.get("field_id")) or f"question_{index + 1}"
            title = clean_text(field.get("label")) or _tr("Untitled question")
            field_type = _question_type_value(field.get("field_type") or "text")
            with st.expander(f"{index + 1}. {title} · {field_type}", expanded=index == 0):
                identity, kind = st.columns([2, 1])
                label_value = identity.text_input(
                    _tr("Question / label"),
                    value=title if title != _tr("Untitled question") else "",
                    key=_key(prefix, f"form.question.{revision}.{field_id}.label"),
                )
                type_value = kind.selectbox(
                    _tr("Type"),
                    field_types,
                    index=_index(field_types, field_type),
                    key=_key(prefix, f"form.question.{revision}.{field_id}.type"),
                )
                section_col, required_col, order_col = st.columns([2, 1, 1])
                section_value = section_col.selectbox(
                    _tr("Section"),
                    section_options,
                    index=_index(section_options, str(field.get("section_id") or section_options[0])),
                    key=_key(prefix, f"form.question.{revision}.{field_id}.section"),
                )
                required_value = required_col.checkbox(
                    _tr("Required"),
                    value=bool(field.get("required", False)),
                    key=_key(prefix, f"form.question.{revision}.{field_id}.required"),
                )
                order_value = int(order_col.number_input(
                    _tr("Order"),
                    min_value=0,
                    value=int(field.get("order") or (index + 1) * 10),
                    step=10,
                    key=_key(prefix, f"form.question.{revision}.{field_id}.order"),
                ))
                help_value = st.text_input(
                    _tr("Help text"),
                    value=str(field.get("help_text") or ""),
                    key=_key(prefix, f"form.question.{revision}.{field_id}.help"),
                )
                option_types = {"single_choice", "multiple_choice", "select", "rating", "scale"}
                options_value = list(field.get("options") or [])
                if type_value in option_types:
                    options_text = st.text_area(
                        _tr("Options — one per line"),
                        value="\n".join(str(value) for value in options_value),
                        key=_key(prefix, f"form.question.{revision}.{field_id}.options"),
                    )
                    options_value = split_text(options_text)
                default_value = st.text_input(
                    _tr("Default value"),
                    value="" if field.get("default") is None else str(field.get("default")),
                    key=_key(prefix, f"form.question.{revision}.{field_id}.default"),
                )
                b1, b2, b3, b4 = st.columns(4)
                if b1.button(
                    _tr("Move up"),
                    key=_key(prefix, f"form.question.{revision}.{field_id}.up"),
                    disabled=index == 0,
                    width='stretch',
                ):
                    fields[index - 1], fields[index] = fields[index], fields[index - 1]
                    st.session_state[fields_key] = fields
                    st.session_state[_key(prefix, "form.editor_revision")] = revision + 1
                    _safe_rerun()
                if b2.button(
                    _tr("Move down"),
                    key=_key(prefix, f"form.question.{revision}.{field_id}.down"),
                    disabled=index >= len(fields) - 1,
                    width='stretch',
                ):
                    fields[index + 1], fields[index] = fields[index], fields[index + 1]
                    st.session_state[fields_key] = fields
                    st.session_state[_key(prefix, "form.editor_revision")] = revision + 1
                    _safe_rerun()
                if b3.button(
                    _tr("Duplicate"),
                    key=_key(prefix, f"form.question.{revision}.{field_id}.duplicate"),
                    width='stretch',
                ):
                    duplicate = deepcopy(field)
                    duplicate["field_id"] = f"{field_id}_copy_{len(fields) + 1}"
                    duplicate["label"] = f"{title} — {_tr('copy')}"
                    fields.insert(index + 1, duplicate)
                    st.session_state[fields_key] = fields
                    st.session_state[_key(prefix, "form.editor_revision")] = revision + 1
                    _safe_rerun()
                if b4.button(
                    _tr("Delete"),
                    key=_key(prefix, f"form.question.{revision}.{field_id}.delete"),
                    width='stretch',
                ):
                    fields.pop(index)
                    st.session_state[fields_key] = fields
                    st.session_state[_key(prefix, "form.editor_revision")] = revision + 1
                    _safe_rerun()
                clean_fields.append(
                    {
                        "field_id": field_id,
                        "section_id": section_value,
                        "label": clean_text(label_value),
                        "field_type": type_value,
                        "required": required_value,
                        "options": options_value,
                        "default": _parse_value(default_value),
                        "help_text": clean_text(help_value),
                        "order": order_value,
                        "metadata": dict(field.get("metadata") or {}),
                    }
                )
    else:
        field_rows = [
            {
                _tr("Field ID"): str(field.get("field_id") or f"field_{index + 1}"),
                _tr("Section ID"): str(field.get("section_id") or clean_sections[0]["section_id"]),
                _tr("Question / label"): str(field.get("label") or ""),
                _tr("Type"): _question_type_value(field.get("field_type") or "text"),
                _tr("Required"): bool(field.get("required", False)),
                _tr("Options"): "\n".join(str(value) for value in field.get("options", []) if str(value).strip()),
                _tr("Default value"): field.get("default"),
                _tr("Help text"): str(field.get("help_text") or ""),
                _tr("Order"): int(field.get("order") or (index + 1) * 10),
            }
            for index, field in enumerate(fields)
            if isinstance(field, Mapping)
        ]
        edited_fields = st.data_editor(
            field_rows,
            num_rows="dynamic",
            width='stretch',
            hide_index=True,
            key=_key(prefix, f"form.fields.{revision}"),
            column_config={
                _tr("Section ID"): st.column_config.SelectboxColumn(options=section_options or None),
                _tr("Type"): st.column_config.SelectboxColumn(options=field_types),
                _tr("Required"): st.column_config.CheckboxColumn(),
                _tr("Order"): st.column_config.NumberColumn(step=10),
            },
        )
        field_rows = edited_fields.to_dict(orient="records") if isinstance(edited_fields, pd.DataFrame) else list(edited_fields or [])
        clean_fields = [
            {
                "field_id": clean_text(row.get(_tr("Field ID"))) or f"field_{index + 1}",
                "section_id": clean_text(row.get(_tr("Section ID"))) or clean_sections[0]["section_id"],
                "label": clean_text(row.get(_tr("Question / label"))),
                "field_type": clean_text(row.get(_tr("Type"))) or "text",
                "required": bool(row.get(_tr("Required"), False)),
                "options": split_text(row.get(_tr("Options"))),
                "default": _parse_value(row.get(_tr("Default value"))),
                "help_text": clean_text(row.get(_tr("Help text"))),
                "order": int(row.get(_tr("Order")) or (index + 1) * 10),
                "metadata": {},
            }
            for index, row in enumerate(field_rows)
            if clean_text(row.get(_tr("Question / label"))) or clean_text(row.get(_tr("Field ID")))
        ]

    section_ids = {section["section_id"] for section in clean_sections}
    for field in clean_fields:
        if field["section_id"] not in section_ids:
            field["section_id"] = clean_sections[0]["section_id"]
    st.session_state[fields_key] = deepcopy(clean_fields)
    schema["sections"] = [
        {
            **section,
            "fields": [deepcopy(field) for field in sorted(clean_fields, key=lambda item: item["order"]) if field["section_id"] == section["section_id"]],
        }
        for section in sorted(clean_sections, key=lambda item: item["order"])
    ]
    result["form_schema"] = schema
    return result

def _form_rules_editor(config: dict[str, Any], prefix: str) -> dict[str, Any]:
    result = deepcopy(config)
    rows = []
    for index, rule in enumerate(list(result.get("rules") or [])):
        if not isinstance(rule, Mapping):
            continue
        rows.append(
            {
                _tr("Rule ID"): rule.get("rule_id") or f"rule_{index + 1}",
                _tr("Rule type"): rule.get("rule_type") or "validation",
                _tr("Source field"): rule.get("source_field") or "",
                _tr("Operator"): rule.get("operator") or "eq",
                _tr("Value"): rule.get("value") if rule.get("value") is not None else "",
                _tr("Target field / section"): rule.get("target") or "",
                _tr("Action"): rule.get("action") or "show",
                _tr("Message"): rule.get("message") or "",
                _tr("Enabled"): bool(rule.get("enabled", True)),
            }
        )
    edited = st.data_editor(
        rows,
        num_rows="dynamic",
        width='stretch',
        hide_index=True,
        key=_key(prefix, "form_rules.rows"),
        column_config={
            _tr("Rule type"): st.column_config.SelectboxColumn(options=["validation", "visibility", "dependency", "transition", "completion"]),
            _tr("Operator"): st.column_config.SelectboxColumn(options=["eq", "ne", "gt", "gte", "lt", "lte", "contains", "in", "is_empty", "not_empty"]),
            _tr("Action"): st.column_config.SelectboxColumn(options=["show", "hide", "require", "disable", "jump", "finish", "error"]),
            _tr("Enabled"): st.column_config.CheckboxColumn(),
        },
    )
    rows = edited.to_dict(orient="records") if isinstance(edited, pd.DataFrame) else list(edited or [])
    result["rules"] = [
        {
            "rule_id": clean_text(row.get(_tr("Rule ID"))) or f"rule_{index + 1}",
            "rule_type": clean_text(row.get(_tr("Rule type"))) or "validation",
            "source_field": clean_text(row.get(_tr("Source field"))),
            "operator": clean_text(row.get(_tr("Operator"))) or "eq",
            "value": _parse_value(row.get(_tr("Value"))),
            "target": clean_text(row.get(_tr("Target field / section"))),
            "action": clean_text(row.get(_tr("Action"))) or "show",
            "message": clean_text(row.get(_tr("Message"))),
            "enabled": bool(row.get(_tr("Enabled"), True)),
        }
        for index, row in enumerate(rows)
        if clean_text(row.get(_tr("Source field"))) or clean_text(row.get(_tr("Target field / section")))
    ]
    result.setdefault("metadata", {})
    return result

def _publisher_editor(config: dict[str, Any], prefix: str) -> dict[str, Any]:
    result = deepcopy(config)
    c1, c2, c3 = st.columns(3)
    modes = ["none", "optional", "required", "per_recipient"]
    result["token_mode"] = c1.selectbox(_tr("Token mode"), modes, index=_index(modes, str(result.get("token_mode") or "optional")), key=_key(prefix, "publisher.token"))
    result["base_url"] = c2.text_input(_tr("Base URL"), value=str(result.get("base_url") or ""), key=_key(prefix, "publisher.url"))
    result["expires_after_days"] = int(c3.number_input(_tr("Expiration in days (0 = none)"), min_value=0, value=int(result.get("expires_after_days") or 0), key=_key(prefix, "publisher.expiry")))
    c4, c5 = st.columns(2)
    result["allow_anonymous"] = c4.checkbox(_tr("Allow anonymous responses"), value=bool(result.get("allow_anonymous", True)), key=_key(prefix, "publisher.anonymous"))
    result["single_response"] = c5.checkbox(_tr("One response per token"), value=bool(result.get("single_response", True)), key=_key(prefix, "publisher.single"))
    result["success_message"] = st.text_area(_tr("Success message"), value=str(result.get("success_message") or "Dziękujemy za odpowiedź."), key=_key(prefix, "publisher.success"))
    return result


def _collector_editor(config: dict[str, Any], prefix: str) -> dict[str, Any]:
    result = deepcopy(config)
    modes = ["submitted_preferred", "submitted_only", "configured_only", "merge"]
    labels = {
        "submitted_preferred": _tr("Use submitted responses; fall back to configured/demo responses when none exist"),
        "submitted_only": _tr("Use only responses submitted through the published form"),
        "configured_only": _tr("Use only configured or generated test responses"),
        "merge": _tr("Merge submitted and configured/test responses"),
    }
    current_mode = str(result.get("collection_mode") or "submitted_preferred")
    result["collection_mode"] = st.selectbox(
        _tr("Response source"),
        modes,
        index=_index(modes, current_mode),
        format_func=lambda value: labels.get(value, value),
        key=_key(prefix, "collector.mode"),
    )

    wait_col, minimum_col = st.columns([2, 1])
    result["wait_for_submitted_responses"] = wait_col.checkbox(
        _tr("Pause the project until a real form response is submitted"),
        value=bool(result.get("wait_for_submitted_responses", True)),
        key=_key(prefix, "collector.wait_for_submitted"),
        help=_tr(
            "When enabled, configured examples and generated demo responses cannot bypass the form. "
            "The project publishes the form, pauses at the collector and resumes only after the required number of real submissions exists."
        ),
    )
    result["minimum_submitted_responses"] = int(
        minimum_col.number_input(
            _tr("Minimum submitted responses"),
            min_value=1,
            max_value=1_000_000,
            value=max(1, int(result.get("minimum_submitted_responses") or 1)),
            disabled=not bool(result["wait_for_submitted_responses"]),
            key=_key(prefix, "collector.minimum_submitted"),
        )
    )
    if result["wait_for_submitted_responses"]:
        st.info(
            _tr(
                "This collector is an interactive gate. Any selected downstream block or flow first runs the form branch, "
                "shows the published form and continues from the collector after submission."
            )
        )

    fresh_col, latest_col = st.columns(2)
    result["require_new_submission"] = fresh_col.checkbox(
        _tr("Require a new response for every requested run"),
        value=bool(result.get("require_new_submission", False)),
        disabled=not bool(result["wait_for_submitted_responses"]),
        key=_key(prefix, "collector.require_new_submission"),
        help=_tr(
            "Use this for workflows such as matching one selected customer. A previous response cannot be reused "
            "silently: the selected block/flow publishes or reuses the current form, pauses, and waits for a response "
            "that this collector has not processed before."
        ),
    )
    result["use_latest_submitted_response_only"] = latest_col.checkbox(
        _tr("Process only the newest submitted response"),
        value=bool(result.get("use_latest_submitted_response_only", False)),
        disabled=not bool(result["wait_for_submitted_responses"]),
        key=_key(prefix, "collector.latest_submitted_only"),
        help=_tr(
            "Recommended for one-person matching. Batch survey collectors should leave this disabled so all selected responses remain available."
        ),
    )
    if result["require_new_submission"]:
        st.warning(
            _tr(
                "Fresh-response mode is active. Even when previous responses and READY artifacts exist, a downstream request will execute this collector and stop until a new form submission is available."
            )
        )

    c1, c2, c3 = st.columns(3)
    result["generate_demo_responses"] = c1.checkbox(
        _tr("Generate demo responses"),
        value=bool(result.get("generate_demo_responses", False)),
        key=_key(prefix, "collector.demo"),
        disabled=bool(result["wait_for_submitted_responses"]),
        help=_tr("Demo responses are available only when the interactive gate is disabled."),
    )
    result["demo_response_count"] = int(
        c2.number_input(
            _tr("Demo response count"),
            min_value=1,
            max_value=10000,
            value=int(result.get("demo_response_count") or 10),
            key=_key(prefix, "collector.count"),
            disabled=bool(result["wait_for_submitted_responses"]),
        )
    )
    result["deduplicate_by_token"] = c3.checkbox(
        _tr("Deduplicate by token"),
        value=bool(result.get("deduplicate_by_token", True)),
        key=_key(prefix, "collector.dedupe"),
    )
    result["include_test_responses"] = st.checkbox(
        _tr("Include imported test responses in collector runs"),
        value=bool(result.get("include_test_responses", False)),
        key=_key(prefix, "collector.include_test_responses"),
        help=_tr(
            "Disabled by default. Enable it only while testing a project with the importable test-response database. "
            "Test responses are marked is_test and remain separate from real submissions."
        ),
    )
    if result["include_test_responses"]:
        st.warning(
            _tr(
                "Test-response mode is enabled. Imported test records can unlock this collector; do not use this setting for a production form."
            )
        )
    if result["wait_for_submitted_responses"]:
        # Keep the persisted configuration unambiguous.  Test fixtures remain
        # editable after the gate is disabled, but they can never be mistaken
        # for a client/respondent submission while the gate is active.
        result["generate_demo_responses"] = False
    else:
        # Keep the configuration valid when a user disables the gate after
        # previously enabling fresh-response semantics.
        result["require_new_submission"] = False

    responses = list(result.get("responses") or [])
    if responses:
        st.warning(
            _tr(
                "Configured responses are test fixtures. They are ignored by the interactive gate and cannot unlock a live form workflow."
            )
        )
        edited = st.data_editor(
            responses,
            num_rows="dynamic",
            width='stretch',
            hide_index=True,
            key=_key(prefix, "collector.responses"),
        )
        result["responses"] = edited.to_dict(orient="records") if isinstance(edited, pd.DataFrame) else list(edited or [])
    else:
        st.caption(_tr("Real responses are collected at runtime. Optional fixtures can be used only after disabling the interactive gate."))
    return result

def _response_adapter_editor(config: dict[str, Any], prefix: str) -> dict[str, Any]:
    result = deepcopy(config)
    result["include_metadata"] = st.checkbox(_tr("Include response metadata"), value=bool(result.get("include_metadata", False)), key=_key(prefix, "response_adapter.metadata"))
    result["flatten_answers"] = st.checkbox(_tr("Flatten answers into columns"), value=bool(result.get("flatten_answers", True)), key=_key(prefix, "response_adapter.flatten"))
    result["column_prefix"] = st.text_input(_tr("Optional answer column prefix"), value=str(result.get("column_prefix") or ""), key=_key(prefix, "response_adapter.prefix"))
    return result



def _score_map_text(value: Any) -> str:
    if not isinstance(value, Mapping):
        return ""
    return "; ".join(f"{key}={float(score):g}" for key, score in value.items())


def _parse_score_map_text(value: Any) -> dict[str, float]:
    if isinstance(value, Mapping):
        return {str(key): float(score) for key, score in value.items()}
    text = str(value or "").strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
        if isinstance(parsed, Mapping):
            return {str(key): float(score) for key, score in parsed.items()}
    except Exception:
        pass
    output: dict[str, float] = {}
    for raw in re.split(r"[;\n]+", text):
        item = raw.strip()
        if not item:
            continue
        if "=" not in item:
            raise ValueError(_tr("Use value=score pairs, for example Tak=1; Nie=0."))
        key, score = item.split("=", 1)
        number = float(score.strip().replace(",", "."))
        if not 0.0 <= number <= 1.0:
            raise ValueError(_tr("Mapped assessment scores must be between 0 and 1."))
        output[key.strip()] = number
    return output


def _preliminary_assessment_editor(
    config: dict[str, Any],
    prefix: str,
    frame: pd.DataFrame | None,
) -> dict[str, Any]:
    """Dedicated rubric editor for an immediate, non-final assessment."""

    result = deepcopy(config)
    st.info(
        _tr(
            "This block creates a transparent preliminary assessment. It must not be presented as a final expert grade; human review remains explicit."
        )
    )
    c1, c2, c3 = st.columns([2, 1, 1])
    result["title"] = c1.text_input(
        _tr("Assessment title"),
        value=str(result.get("title") or "Wstępna ocena pracy"),
        key=_key(prefix, "assessment.title"),
    )
    result["rubric_version"] = c2.text_input(
        _tr("Rubric version"),
        value=str(result.get("rubric_version") or "1"),
        key=_key(prefix, "assessment.rubric-version"),
    )
    result["missing_value_policy"] = c3.selectbox(
        _tr("Missing value policy"),
        ["zero", "ignore"],
        index=_index(["zero", "ignore"], str(result.get("missing_value_policy") or "zero")),
        format_func=lambda value: _tr("Count as zero") if value == "zero" else _tr("Ignore optional missing evidence"),
        key=_key(prefix, "assessment.missing-policy"),
    )

    columns = _frame_columns(frame)
    id_options = ["", *columns]
    c4, c5 = st.columns(2)
    current_id = str(result.get("subject_id_column") or "response_id")
    if current_id not in id_options:
        id_options.append(current_id)
    result["subject_id_column"] = c4.selectbox(
        _tr("Subject / response ID column"),
        id_options,
        index=_index(id_options, current_id),
        format_func=lambda value: _tr("Use row number") if not value else value,
        key=_key(prefix, "assessment.subject-id"),
    )
    current_name = str(result.get("subject_name_column") or "")
    if current_name not in id_options:
        id_options.append(current_name)
    result["subject_name_column"] = c5.selectbox(
        _tr("Optional subject name column"),
        id_options,
        index=_index(id_options, current_name),
        format_func=lambda value: _tr("No separate name") if not value else value,
        key=_key(prefix, "assessment.subject-name"),
    )

    c6, c7, c8, c9 = st.columns(4)
    result["score_min"] = float(c6.number_input(
        _tr("Minimum score"),
        value=float(result.get("score_min") or 0.0),
        key=_key(prefix, "assessment.score-min"),
    ))
    result["score_max"] = float(c7.number_input(
        _tr("Maximum score"),
        value=float(result.get("score_max") or 100.0),
        key=_key(prefix, "assessment.score-max"),
    ))
    result["publish_to_respondent"] = c8.checkbox(
        _tr("Show assessment to respondent after submission"),
        value=bool(result.get("publish_to_respondent", True)),
        key=_key(prefix, "assessment.publish"),
    )
    result["human_review_required"] = c9.checkbox(
        _tr("Require human review"),
        value=bool(result.get("human_review_required", True)),
        key=_key(prefix, "assessment.review"),
    )
    c10, c11, c12, c13 = st.columns(4)
    result["strict_columns"] = c10.checkbox(
        _tr("Fail when rubric columns are missing"),
        value=bool(result.get("strict_columns", False)),
        key=_key(prefix, "assessment.strict"),
    )
    result["include_source_values"] = c11.checkbox(
        _tr("Include source values in technical artifact"),
        value=bool(result.get("include_source_values", False)),
        help=_tr("Keep this disabled for sensitive or personal answers."),
        key=_key(prefix, "assessment.source-values"),
    )
    result["max_strengths"] = int(c12.number_input(
        _tr("Maximum strengths"),
        min_value=0,
        max_value=20,
        value=int(result.get("max_strengths") or 3),
        key=_key(prefix, "assessment.max-strengths"),
    ))
    result["max_improvements"] = int(c13.number_input(
        _tr("Maximum improvements"),
        min_value=0,
        max_value=20,
        value=int(result.get("max_improvements") or 3),
        key=_key(prefix, "assessment.max-improvements"),
    ))
    result["disclaimer"] = st.text_area(
        _tr("Preliminary assessment disclaimer"),
        value=str(result.get("disclaimer") or ""),
        height=90,
        key=_key(prefix, "assessment.disclaimer"),
    )

    st.markdown(f"#### {_tr('Assessment rubric criteria')}")
    st.caption(
        _tr(
            "Each criterion is bound to a real input column. Scores are normalized to 0..1 and combined using weights."
        )
    )
    criterion_types = ["presence", "numeric_scale", "text_length", "choice_map"]
    criteria_rows = []
    for index, item in enumerate(list(result.get("criteria") or [])):
        if not isinstance(item, Mapping):
            continue
        criteria_rows.append(
            {
                _tr("Criterion ID"): str(item.get("criterion_id") or f"criterion_{index + 1}"),
                _tr("Criterion label"): str(item.get("label") or ""),
                _tr("Source column"): str(item.get("source_column") or ""),
                _tr("Criterion type"): str(item.get("criterion_type") or "presence"),
                _tr("Weight"): float(item.get("weight") or 1.0),
                _tr("Required evidence"): bool(item.get("required", False)),
                _tr("Minimum value"): float(item.get("min_value") or 0.0),
                _tr("Maximum value"): float(item.get("max_value") or 1.0),
                _tr("Target text length"): int(item.get("target_length") or 80),
                _tr("Value to score map"): _score_map_text(item.get("score_map")),
                _tr("Pass score 0..1"): float(item.get("pass_score") if item.get("pass_score") is not None else 0.6),
                _tr("Strength message"): str(item.get("strength_message") or ""),
                _tr("Improvement message"): str(item.get("improvement_message") or ""),
            }
        )
    edited = st.data_editor(
        criteria_rows,
        num_rows="dynamic",
        width='stretch',
        hide_index=True,
        key=_key(prefix, "assessment.criteria"),
        column_config={
            _tr("Source column"): st.column_config.SelectboxColumn(options=columns or None),
            _tr("Criterion type"): st.column_config.SelectboxColumn(options=criterion_types),
            _tr("Required evidence"): st.column_config.CheckboxColumn(),
            _tr("Weight"): st.column_config.NumberColumn(min_value=0.0, step=0.1),
            _tr("Pass score 0..1"): st.column_config.NumberColumn(min_value=0.0, max_value=1.0, step=0.05),
        },
    )
    rows = edited.to_dict(orient="records") if isinstance(edited, pd.DataFrame) else list(edited or [])
    parsed_criteria: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        label = clean_text(row.get(_tr("Criterion label")))
        source_column = clean_text(row.get(_tr("Source column")))
        if not label and not source_column:
            continue
        criterion_type = clean_text(row.get(_tr("Criterion type"))) or "presence"
        score_map = _parse_score_map_text(row.get(_tr("Value to score map"))) if criterion_type == "choice_map" else {}
        parsed_criteria.append(
            {
                "criterion_id": clean_text(row.get(_tr("Criterion ID"))) or f"criterion_{index + 1}",
                "label": label or source_column,
                "source_column": source_column,
                "criterion_type": criterion_type,
                "weight": float(row.get(_tr("Weight")) or 0.0),
                "required": bool(row.get(_tr("Required evidence"), False)),
                "min_value": float(row.get(_tr("Minimum value")) or 0.0),
                "max_value": float(row.get(_tr("Maximum value")) or 1.0),
                "target_length": int(row.get(_tr("Target text length")) or 80),
                "score_map": score_map,
                "pass_score": float(row.get(_tr("Pass score 0..1")) if row.get(_tr("Pass score 0..1")) is not None else 0.6),
                "strength_message": clean_text(row.get(_tr("Strength message"))),
                "improvement_message": clean_text(row.get(_tr("Improvement message"))),
            }
        )
    result["criteria"] = parsed_criteria

    st.markdown(f"#### {_tr('Score interpretation thresholds')}")
    threshold_rows = [
        {
            _tr("Minimum score"): float(item.get("min_score") or 0.0),
            _tr("Level label"): str(item.get("label") or ""),
            _tr("Summary"): str(item.get("summary") or ""),
        }
        for item in list(result.get("thresholds") or [])
        if isinstance(item, Mapping)
    ]
    thresholds = st.data_editor(
        threshold_rows,
        num_rows="dynamic",
        width='stretch',
        hide_index=True,
        key=_key(prefix, "assessment.thresholds"),
    )
    threshold_values = thresholds.to_dict(orient="records") if isinstance(thresholds, pd.DataFrame) else list(thresholds or [])
    result["thresholds"] = [
        {
            "min_score": float(row.get(_tr("Minimum score")) or 0.0),
            "label": clean_text(row.get(_tr("Level label"))),
            "summary": clean_text(row.get(_tr("Summary"))),
        }
        for row in threshold_values
        if clean_text(row.get(_tr("Level label")))
    ]

    if isinstance(frame, pd.DataFrame):
        st.markdown(f"#### {_tr('Preliminary assessment preview')}")
        try:
            preview, payload = evaluate_preliminary_assessment(frame.head(25), result)
            c14, c15, c16 = st.columns(3)
            c14.metric(_tr("Assessed records"), int(payload.get("assessment_count") or 0))
            c15.metric(_tr("Average preliminary score"), payload.get("average_score") if payload.get("average_score") is not None else "—")
            c16.metric(_tr("Human review"), _tr("Required") if result.get("human_review_required", True) else _tr("Optional"))
            display_columns = [
                column
                for column in (
                    "subject_id",
                    "preliminary_score",
                    "preliminary_level",
                    "confidence",
                    "strengths",
                    "improvements",
                )
                if column in preview.columns
            ]
            st.dataframe(preview[display_columns].head(25), width='stretch', hide_index=True)
        except Exception as exc:
            st.warning(f"{_tr('Assessment preview is unavailable')}: {exc}")
    return result

def _grouping_editor(config: dict[str, Any], prefix: str, frame: pd.DataFrame | None) -> dict[str, Any]:
    """Render the complete Record Grouping Studio without requiring JSON.

    The form deliberately exposes algorithm, distance, preprocessing, quality
    and output settings.  Raw JSON remains an optional project-level expert
    tool and is never required for ordinary clustering work.
    """

    result = deepcopy(config)
    columns = _frame_columns(frame)
    numeric_columns = (
        [str(column) for column in frame.select_dtypes(include="number").columns]
        if isinstance(frame, pd.DataFrame)
        else []
    )
    categorical_columns = [column for column in columns if column not in numeric_columns]

    st.markdown(f"#### {_tr('Record Grouping Studio')}")
    st.caption(
        _tr(
            "Configure the clustering algorithm, distance measure, preprocessing, feature set, quality metrics and outputs here. "
            "Normal users do not need to edit JSON."
        )
    )

    algorithm_tab, features_tab, quality_tab, preview_tab = st.tabs(
        [
            _tr("Algorithm and parameters"),
            _tr("Features and preprocessing"),
            _tr("Quality and outputs"),
            _tr("Preview grouping"),
        ]
    )

    algorithm_labels = {
        "kmeans": _tr("KMeans — general-purpose centroid clustering"),
        "mini_batch_kmeans": _tr("MiniBatch KMeans — faster for larger datasets"),
        "agglomerative": _tr("Agglomerative — hierarchical clustering"),
        "dbscan": _tr("DBSCAN — density-based groups and noise"),
        "birch": _tr("BIRCH — incremental clustering for larger datasets"),
        "pycaret": _tr("PyCaret clustering — optional backend"),
    }
    metric_labels = {
        "euclidean": _tr("Euclidean (L2)"),
        "manhattan": _tr("Manhattan (L1)"),
        "cosine": _tr("Cosine distance"),
        "chebyshev": _tr("Chebyshev"),
        "minkowski": _tr("Minkowski"),
    }

    with algorithm_tab:
        algorithm = st.selectbox(
            _tr("Clustering algorithm"),
            list(SUPPORTED_GROUPING_ALGORITHMS),
            index=_index(list(SUPPORTED_GROUPING_ALGORITHMS), str(result.get("algorithm") or "kmeans")),
            format_func=lambda value: algorithm_labels.get(value, value),
            key=_key(prefix, "grouping.algorithm"),
        )
        result["algorithm"] = algorithm

        descriptions = {
            "kmeans": _tr("Choose KMeans for compact groups around centroids. It uses Euclidean distance."),
            "mini_batch_kmeans": _tr("MiniBatch KMeans approximates KMeans using small batches and is useful for larger datasets."),
            "agglomerative": _tr("Agglomerative clustering builds a hierarchy of groups and supports several linkage and distance choices."),
            "dbscan": _tr("DBSCAN discovers dense regions automatically. Records labelled -1 are noise; the number of groups is not fixed."),
            "birch": _tr("BIRCH builds a compact clustering tree and can handle larger datasets incrementally."),
            "pycaret": _tr("PyCaret is optional. When it is unavailable, an explicit KMeans fallback can be enabled."),
        }
        st.info(descriptions.get(algorithm, ""))

        uses_fixed_groups = algorithm in {"kmeans", "mini_batch_kmeans", "agglomerative", "birch", "pycaret"}
        if uses_fixed_groups:
            top1, top2 = st.columns(2)
            result["n_clusters"] = int(
                top1.number_input(
                    _tr("Number of groups"),
                    min_value=2,
                    max_value=500,
                    value=max(2, int(result.get("n_clusters") or 3)),
                    key=_key(prefix, "grouping.clusters"),
                )
            )
            supports_search = algorithm in {"kmeans", "mini_batch_kmeans", "agglomerative", "birch"}
            result["auto_select_clusters"] = top2.checkbox(
                _tr("Select the number of groups automatically"),
                value=bool(result.get("auto_select_clusters", False)) if supports_search else False,
                disabled=not supports_search,
                key=_key(prefix, "grouping.auto_clusters"),
                help=_tr("The editor evaluates a range of group counts and selects the best value using the chosen quality measure."),
            )
            if result["auto_select_clusters"]:
                a1, a2, a3 = st.columns(3)
                result["min_clusters"] = int(
                    a1.number_input(
                        _tr("Minimum groups"),
                        min_value=2,
                        max_value=500,
                        value=max(2, int(result.get("min_clusters") or 2)),
                        key=_key(prefix, "grouping.min_clusters"),
                    )
                )
                result["max_clusters"] = int(
                    a2.number_input(
                        _tr("Maximum groups"),
                        min_value=result["min_clusters"],
                        max_value=500,
                        value=max(result["min_clusters"], int(result.get("max_clusters") or 10)),
                        key=_key(prefix, "grouping.max_clusters"),
                    )
                )
                selection_metrics = list(SUPPORTED_EVALUATION_METRICS)
                result["selection_metric"] = a3.selectbox(
                    _tr("Group-count selection measure"),
                    selection_metrics,
                    index=_index(selection_metrics, str(result.get("selection_metric") or "silhouette")),
                    format_func=lambda value: {
                        "silhouette": _tr("Silhouette — higher is better"),
                        "calinski_harabasz": _tr("Calinski-Harabasz — higher is better"),
                        "davies_bouldin": _tr("Davies-Bouldin — lower is better"),
                    }.get(value, value),
                    key=_key(prefix, "grouping.selection_metric"),
                )
        else:
            result["auto_select_clusters"] = False

        if algorithm in {"kmeans", "mini_batch_kmeans"}:
            p1, p2, p3, p4 = st.columns(4)
            init_values = ["k-means++", "random"]
            result["initialization"] = p1.selectbox(
                _tr("Centroid initialization"),
                init_values,
                index=_index(init_values, str(result.get("initialization") or "k-means++")),
                key=_key(prefix, "grouping.initialization"),
            )
            result["n_init"] = int(
                p2.number_input(
                    _tr("Initialization runs"),
                    min_value=1,
                    max_value=1000,
                    value=max(1, int(result.get("n_init") or 10)),
                    key=_key(prefix, "grouping.n_init"),
                )
            )
            result["max_iter"] = int(
                p3.number_input(
                    _tr("Maximum iterations"),
                    min_value=10,
                    max_value=100000,
                    value=max(10, int(result.get("max_iter") or 200)),
                    key=_key(prefix, "grouping.max_iter"),
                )
            )
            result["tolerance"] = float(
                p4.number_input(
                    _tr("Convergence tolerance"),
                    min_value=0.00000001,
                    max_value=1.0,
                    value=float(result.get("tolerance") or 0.0001),
                    format="%.8f",
                    key=_key(prefix, "grouping.tolerance"),
                )
            )
            if algorithm == "mini_batch_kmeans":
                result["batch_size"] = int(
                    st.number_input(
                        _tr("Mini-batch size"),
                        min_value=10,
                        max_value=1000000,
                        value=max(10, int(result.get("batch_size") or 256)),
                        key=_key(prefix, "grouping.batch_size"),
                    )
                )
            result["distance_metric"] = "euclidean"
            st.caption(_tr("KMeans variants use Euclidean distance; this is fixed by the algorithm."))

        elif algorithm == "agglomerative":
            p1, p2 = st.columns(2)
            linkages = ["ward", "complete", "average", "single"]
            linkage = p1.selectbox(
                _tr("Linkage strategy"),
                linkages,
                index=_index(linkages, str(result.get("linkage") or "ward")),
                format_func=lambda value: {
                    "ward": _tr("Ward — minimize within-group variance"),
                    "complete": _tr("Complete — farthest points"),
                    "average": _tr("Average — average pair distance"),
                    "single": _tr("Single — nearest points"),
                }.get(value, value),
                key=_key(prefix, "grouping.linkage"),
            )
            result["linkage"] = linkage
            metrics = list(SUPPORTED_DISTANCE_METRICS)
            current_metric = "euclidean" if linkage == "ward" else str(result.get("distance_metric") or "euclidean")
            result["distance_metric"] = p2.selectbox(
                _tr("Distance measure"),
                metrics,
                index=_index(metrics, current_metric),
                format_func=lambda value: metric_labels.get(value, value),
                disabled=linkage == "ward",
                key=_key(prefix, "grouping.distance_metric.agglomerative"),
            )
            if linkage == "ward":
                result["distance_metric"] = "euclidean"
                st.caption(_tr("Ward linkage requires Euclidean distance."))

        elif algorithm == "dbscan":
            p1, p2, p3 = st.columns(3)
            metrics = list(SUPPORTED_DISTANCE_METRICS)
            result["distance_metric"] = p1.selectbox(
                _tr("Distance measure"),
                metrics,
                index=_index(metrics, str(result.get("distance_metric") or "euclidean")),
                format_func=lambda value: metric_labels.get(value, value),
                key=_key(prefix, "grouping.distance_metric.dbscan"),
            )
            result["eps"] = float(
                p2.number_input(
                    _tr("Neighbourhood radius (eps)"),
                    min_value=0.000001,
                    max_value=1000000.0,
                    value=float(result.get("eps") or 0.5),
                    key=_key(prefix, "grouping.eps"),
                )
            )
            result["min_samples"] = int(
                p3.number_input(
                    _tr("Minimum samples in a dense region"),
                    min_value=2,
                    max_value=1000000,
                    value=max(2, int(result.get("min_samples") or 5)),
                    key=_key(prefix, "grouping.min_samples"),
                )
            )
            if result["distance_metric"] == "minkowski":
                result["minkowski_p"] = float(
                    st.number_input(
                        _tr("Minkowski power p"),
                        min_value=1.0,
                        max_value=20.0,
                        value=float(result.get("minkowski_p") or 2.0),
                        key=_key(prefix, "grouping.minkowski_p"),
                    )
                )

        elif algorithm == "birch":
            p1, p2 = st.columns(2)
            result["birch_threshold"] = float(
                p1.number_input(
                    _tr("BIRCH radius threshold"),
                    min_value=0.000001,
                    max_value=1000000.0,
                    value=float(result.get("birch_threshold") or 0.5),
                    key=_key(prefix, "grouping.birch_threshold"),
                )
            )
            result["birch_branching_factor"] = int(
                p2.number_input(
                    _tr("BIRCH branching factor"),
                    min_value=2,
                    max_value=1000000,
                    value=max(2, int(result.get("birch_branching_factor") or 50)),
                    key=_key(prefix, "grouping.birch_branching"),
                )
            )
            result["distance_metric"] = "euclidean"

        elif algorithm == "pycaret":
            p1, p2 = st.columns(2)
            pycaret_models = ["kmeans", "ap", "meanshift", "sc", "hclust", "dbscan", "optics", "birch", "kmodes"]
            result["pycaret_estimator"] = p1.selectbox(
                _tr("PyCaret estimator"),
                pycaret_models,
                index=_index(pycaret_models, str(result.get("pycaret_estimator") or "kmeans")),
                key=_key(prefix, "grouping.pycaret_estimator"),
            )
            result["fallback_to_kmeans"] = p2.checkbox(
                _tr("Fall back to native KMeans when PyCaret is unavailable"),
                value=bool(result.get("fallback_to_kmeans", True)),
                key=_key(prefix, "grouping.fallback"),
            )

        result["seed"] = int(
            st.number_input(
                _tr("Random seed"),
                value=int(result.get("seed") or 42),
                key=_key(prefix, "grouping.seed"),
            )
        )

    with features_tab:
        if isinstance(frame, pd.DataFrame):
            m1, m2, m3, m4 = st.columns(4)
            m1.metric(_tr("Records"), len(frame))
            m2.metric(_tr("Available columns"), len(columns))
            m3.metric(_tr("Numeric columns"), len(numeric_columns))
            m4.metric(_tr("Categorical columns"), len(categorical_columns))
            defaults = [value for value in result.get("feature_columns", []) if value in columns]
            if not defaults:
                defaults = [column for column in columns if column not in set(result.get("exclude_columns", []))]
            result["feature_columns"] = st.multiselect(
                _tr("Features used for grouping"),
                columns,
                default=defaults,
                key=_key(prefix, "grouping.features"),
                help=_tr("Only these columns are passed to the grouping algorithm."),
            )
            result["exclude_columns"] = st.multiselect(
                _tr("Explicitly excluded columns"),
                columns,
                default=[value for value in result.get("exclude_columns", []) if value in columns],
                key=_key(prefix, "grouping.exclude"),
            )
        else:
            st.info(
                _tr(
                    "No preview dataset is connected. Enter expected feature names manually; the lists will become selectable after data is available."
                )
            )
            result["feature_columns"] = split_text(
                st.text_area(
                    _tr("Expected feature columns — one per line"),
                    value=_lines(result.get("feature_columns", [])),
                    key=_key(prefix, "grouping.features.manual"),
                )
            )
            result["exclude_columns"] = split_text(
                st.text_area(
                    _tr("Excluded columns — one per line"),
                    value=_lines(result.get("exclude_columns", [])),
                    key=_key(prefix, "grouping.exclude.manual"),
                )
            )

        st.markdown(f"##### {_tr('Missing values and encoding')}")
        p1, p2, p3 = st.columns(3)
        numeric_missing = ["median", "mean", "zero"]
        categorical_missing = ["constant", "most_frequent"]
        encoders = list(SUPPORTED_CATEGORICAL_ENCODERS)
        result["numeric_missing_strategy"] = p1.selectbox(
            _tr("Numeric missing-value strategy"),
            numeric_missing,
            index=_index(numeric_missing, str(result.get("numeric_missing_strategy") or "median")),
            format_func=lambda value: {
                "median": _tr("Median"),
                "mean": _tr("Mean"),
                "zero": _tr("Zero"),
            }.get(value, value),
            key=_key(prefix, "grouping.numeric_missing"),
        )
        result["categorical_missing_strategy"] = p2.selectbox(
            _tr("Categorical missing-value strategy"),
            categorical_missing,
            index=_index(categorical_missing, str(result.get("categorical_missing_strategy") or "constant")),
            format_func=lambda value: {
                "constant": _tr("Dedicated missing category"),
                "most_frequent": _tr("Most frequent value"),
            }.get(value, value),
            key=_key(prefix, "grouping.categorical_missing"),
        )
        result["categorical_encoding"] = p3.selectbox(
            _tr("Categorical encoding"),
            encoders,
            index=_index(encoders, str(result.get("categorical_encoding") or "one_hot")),
            format_func=lambda value: {
                "one_hot": _tr("One-hot encoding"),
                "ordinal": _tr("Ordinal integer encoding"),
            }.get(value, value),
            key=_key(prefix, "grouping.categorical_encoding"),
        )
        if result["categorical_missing_strategy"] == "constant":
            result["categorical_missing_value"] = st.text_input(
                _tr("Missing category label"),
                value=str(result.get("categorical_missing_value") or "<missing>"),
                key=_key(prefix, "grouping.missing_label"),
            )

        st.markdown(f"##### {_tr('Numeric scaling')}")
        scalers = list(SUPPORTED_SCALERS)
        scaling_method = st.selectbox(
            _tr("Scaling method"),
            scalers,
            index=_index(
                scalers,
                str(result.get("scaling_method") or ("standard" if result.get("scale", True) else "none")),
            ),
            format_func=lambda value: {
                "standard": _tr("Standard score (mean 0, standard deviation 1)"),
                "minmax": _tr("Min-max to the 0–1 range"),
                "robust": _tr("Robust scaling using median and IQR"),
                "none": _tr("No numeric scaling"),
            }.get(value, value),
            key=_key(prefix, "grouping.scaling_method"),
        )
        result["scaling_method"] = scaling_method
        result["scale"] = scaling_method != "none"
        if algorithm in {"kmeans", "mini_batch_kmeans", "agglomerative", "dbscan", "birch"} and scaling_method == "none":
            st.warning(_tr("Distance-based algorithms are usually easier to interpret when numeric features are scaled."))

    with quality_tab:
        st.markdown(f"##### {_tr('Clustering quality')}")
        available_quality = list(SUPPORTED_EVALUATION_METRICS)
        current_quality = [
            value for value in result.get("evaluation_metrics", available_quality) if value in available_quality
        ]
        result["evaluation_metrics"] = st.multiselect(
            _tr("Quality measures to calculate"),
            available_quality,
            default=current_quality or available_quality,
            format_func=lambda value: {
                "silhouette": _tr("Silhouette score"),
                "calinski_harabasz": _tr("Calinski-Harabasz index"),
                "davies_bouldin": _tr("Davies-Bouldin index"),
            }.get(value, value),
            key=_key(prefix, "grouping.quality_metrics"),
        )
        evaluation_metrics = list(SUPPORTED_DISTANCE_METRICS)
        result["evaluation_distance_metric"] = st.selectbox(
            _tr("Distance used for the silhouette score"),
            evaluation_metrics,
            index=_index(
                evaluation_metrics,
                str(result.get("evaluation_distance_metric") or result.get("distance_metric") or "euclidean"),
            ),
            format_func=lambda value: metric_labels.get(value, value),
            key=_key(prefix, "grouping.evaluation_distance"),
        )
        st.caption(
            _tr(
                "Silhouette and Calinski-Harabasz are better when higher. Davies-Bouldin is better when lower. "
                "Quality measures support comparison but do not replace domain interpretation."
            )
        )

        st.markdown(f"##### {_tr('Output contract')}")
        out1, out2 = st.columns(2)
        result["group_column"] = out1.text_input(
            _tr("Output group column"),
            value=str(result.get("group_column") or "_group_id"),
            key=_key(prefix, "grouping.column"),
        )
        out2.markdown(
            "\n".join(
                [
                    f"**{_tr('Published outputs')}**",
                    "- `grouped_dataset` — " + _tr("input rows with the group column"),
                    "- `model` — " + _tr("encoder, algorithm parameters and reusable model metadata"),
                    "- `statistics` — " + _tr("group profiles and quality measures"),
                ]
            )
        )
        if algorithm in {"agglomerative", "dbscan"}:
            st.warning(
                _tr(
                    "This algorithm cannot reliably assign unrelated future records using the fitted model. "
                    "For reusable prediction, prefer KMeans, MiniBatch KMeans or BIRCH."
                )
            )

    with preview_tab:
        if not isinstance(frame, pd.DataFrame) or frame.empty:
            st.info(_tr("Connect or upload a preview dataset to test the grouping configuration before saving."))
        else:
            selected_features = resolve_grouping_features(frame, result)
            st.write(
                _tr(
                    "Preview uses {rows} records and {features} selected feature(s).",
                    rows=len(frame),
                    features=len(selected_features),
                )
            )
            st.code(", ".join(selected_features) if selected_features else _tr("No features selected"))
            if st.button(
                _tr("Run grouping preview"),
                key=_key(prefix, "grouping.preview.run"),
                type="primary",
                disabled=not selected_features,
            ):
                try:
                    preview_frame = frame.head(5000).copy()
                    prepared = fit_grouping_encoder(preview_frame, selected_features, result)
                    preview_config = deepcopy(result)
                    if preview_config.get("algorithm") == "pycaret":
                        if not preview_config.get("fallback_to_kmeans", True):
                            raise RuntimeError(
                                _tr("PyCaret preview is unavailable without the optional PyCaret environment.")
                            )
                        preview_config["algorithm"] = "kmeans"
                        st.warning(_tr("The preview uses native KMeans because PyCaret is optional."))
                    fitted = fit_grouping_model(prepared.matrix, preview_config)
                    preview_result = preview_frame.copy()
                    preview_result[str(result.get("group_column") or "_group_id")] = fitted.labels.astype(int)
                    group_counts = (
                        preview_result[str(result.get("group_column") or "_group_id")]
                        .value_counts(dropna=False)
                        .sort_index()
                        .rename_axis(_tr("Group"))
                        .reset_index(name=_tr("Records"))
                    )
                    q1, q2, q3, q4, q5 = st.columns(5)
                    q1.metric(_tr("Detected groups"), int(fitted.quality.get("cluster_count") or 0))
                    q2.metric(_tr("Noise records"), int(fitted.quality.get("noise_count") or 0))
                    q3.metric(
                        _tr("Silhouette"),
                        f"{fitted.quality['silhouette']:.4f}" if fitted.quality.get("silhouette") is not None else "—",
                    )
                    q4.metric(
                        _tr("Calinski-Harabasz"),
                        f"{fitted.quality['calinski_harabasz']:.4f}"
                        if fitted.quality.get("calinski_harabasz") is not None
                        else "—",
                    )
                    q5.metric(
                        _tr("Davies-Bouldin"),
                        f"{fitted.quality['davies_bouldin']:.4f}"
                        if fitted.quality.get("davies_bouldin") is not None
                        else "—",
                    )
                    unavailable_quality: list[str] = []
                    for metric_key, metric_label in (
                        ("silhouette", _tr("Silhouette")),
                        ("calinski_harabasz", _tr("Calinski-Harabasz")),
                        ("davies_bouldin", _tr("Davies-Bouldin")),
                    ):
                        if fitted.quality.get(metric_key) is not None:
                            continue
                        reason = str(
                            fitted.quality.get(f"{metric_key}_error")
                            or fitted.quality.get("evaluation_note")
                            or _tr("calculation unavailable")
                        )
                        unavailable_quality.append(f"{metric_label}: {reason}")
                    if unavailable_quality:
                        st.caption(_tr("Unavailable quality measures: {details}", details="; ".join(unavailable_quality)))
                    metric_rows = []
                    for metric in grouping_metric_rows(fitted.quality):
                        value = metric.get("value")
                        metric_rows.append(
                            {
                                _tr("Metric"): metric.get("label"),
                                _tr("Status"): metric.get("status"),
                                _tr("Value"): (
                                    f"{float(value):.6g}" if value is not None else "—"
                                ),
                                _tr("Interpretation direction"): {
                                    "higher_is_better": _tr("Higher is better"),
                                    "lower_is_better": _tr("Lower is better"),
                                }.get(
                                    str(metric.get("direction") or ""),
                                    str(metric.get("direction") or ""),
                                ),
                                _tr("Unavailability reason"): str(
                                    metric.get("reason") or ""
                                ),
                            }
                        )
                    st.dataframe(
                        pd.DataFrame(metric_rows),
                        width="stretch",
                        hide_index=True,
                    )
                    st.markdown(f"##### {_tr('Group sizes')}")
                    st.dataframe(group_counts, width='stretch', hide_index=True)
                    if fitted.search_results:
                        search_rows = [
                            {
                                _tr("Number of groups"): item.get("n_clusters"),
                                _tr("Selection score"): item.get("score"),
                                _tr("Silhouette"): dict(item.get("quality") or {}).get("silhouette"),
                                _tr("Calinski-Harabasz"): dict(item.get("quality") or {}).get("calinski_harabasz"),
                                _tr("Davies-Bouldin"): dict(item.get("quality") or {}).get("davies_bouldin"),
                            }
                            for item in fitted.search_results
                        ]
                        st.markdown(f"##### {_tr('Automatic group-count search')}")
                        st.dataframe(search_rows, width='stretch', hide_index=True)
                    st.markdown(f"##### {_tr('Grouped data preview')}")
                    display_preview, _display_aliases = dataframe_for_display(preview_result.head(100))
                    st.dataframe(
                        display_preview,
                        width='stretch',
                        hide_index=True,
                    )
                    st.success(_tr("The preview completed successfully. Save parameters to use this configuration in the project."))
                except Exception as exc:
                    st.error(f"{_tr('Grouping preview failed')}: {exc}")

    return result


def _matching_editor(
    config: dict[str, Any],
    prefix: str,
    frame: pd.DataFrame | None,
    frames: Mapping[str, pd.DataFrame] | None = None,
) -> dict[str, Any]:
    """Dedicated editor for all-pairs and client-to-candidate matching."""

    result = deepcopy(config)
    frame_map = dict(frames or {})
    candidate_frame = frame if isinstance(frame, pd.DataFrame) else None
    query_frame: pd.DataFrame | None = None
    for fallback_name, candidate in frame_map.items():
        if not isinstance(candidate, pd.DataFrame):
            continue
        attrs = dict(getattr(candidate, "attrs", {}) or {})
        port = str(attrs.get("ankieterm_input_port") or fallback_name).strip().casefold()
        if port in {"queries", "query", "profiles", "clients"}:
            query_frame = candidate
        elif port in {"candidates", "dataset", "records"} and candidate_frame is None:
            candidate_frame = candidate
    if candidate_frame is None and frame_map:
        candidate_frame = next(iter(frame_map.values()))
    if query_frame is None and len(frame_map) > 1:
        for candidate in frame_map.values():
            if candidate is not candidate_frame:
                query_frame = candidate
                break

    columns = _frame_columns(candidate_frame)
    query_columns = _frame_columns(query_frame)
    st.markdown(f"#### {_tr('Whom should the system match?')}")
    modes = ["manual_profile", "query_dataset", "selected_record", "all_records"]
    mode_labels = {
        "manual_profile": _tr("Values selected by the current client"),
        "query_dataset": _tr("One or more clients from the query dataset"),
        "selected_record": _tr("One selected record from the candidate dataset"),
        "all_records": _tr("Every candidate against every other candidate"),
    }
    current_mode = str(result.get("query_mode") or "manual_profile")
    result["query_mode"] = st.selectbox(
        _tr("Matching query mode"),
        modes,
        index=_index(modes, current_mode),
        format_func=lambda value: mode_labels.get(value, value),
        key=_key(prefix, "matching.query_mode"),
    )

    c1, c2, c3, c4 = st.columns(4)
    strategies = ["similar", "complementary", "mixed"]
    result["strategy"] = c1.selectbox(
        _tr("Matching strategy"),
        strategies,
        index=_index(strategies, str(result.get("strategy") or "similar")),
        key=_key(prefix, "matching.strategy"),
    )
    result["top_n_per_record"] = int(
        c2.number_input(
            _tr("Matches per client"),
            min_value=1,
            max_value=100,
            value=int(result.get("top_n_per_record") or 5),
            key=_key(prefix, "matching.topn"),
        )
    )
    result["minimum_score"] = float(
        c3.slider(
            _tr("Minimum final score"),
            0.0,
            1.0,
            float(result.get("minimum_score") or 0.0),
            0.01,
            key=_key(prefix, "matching.minimum_score"),
        )
    )
    result["mixed_similarity_weight"] = float(
        c4.slider(
            _tr("Similarity weight in mixed mode"),
            0.0,
            1.0,
            float(result.get("mixed_similarity_weight") or 0.65),
            0.05,
            key=_key(prefix, "matching.weight"),
        )
    )

    excluded_defaults = {
        str(result.get("id_column") or ""),
        str(result.get("name_column") or ""),
        str(result.get("group_column") or "_group_id"),
    }
    default_features = [value for value in result.get("feature_columns", []) if value in columns]
    if not default_features:
        default_features = [column for column in columns if column not in excluded_defaults]
    result["feature_columns"] = st.multiselect(
        _tr("Features used for matching"),
        columns,
        default=default_features,
        key=_key(prefix, "matching.features"),
    )
    result["anchor_features"] = st.multiselect(
        _tr("Similarity / anchor features"),
        result["feature_columns"],
        default=[
            value
            for value in (result.get("anchor_features") or result.get("similar_features") or [])
            if value in result["feature_columns"]
        ],
        key=_key(prefix, "matching.anchor"),
    )
    result["complementary_features"] = st.multiselect(
        _tr("Complementary features"),
        result["feature_columns"],
        default=[
            value
            for value in result.get("complementary_features", [])
            if value in result["feature_columns"]
        ],
        key=_key(prefix, "matching.complementary"),
    )

    c5, c6, c7 = st.columns(3)
    result["id_column"] = c5.selectbox(
        _tr("Candidate ID column"),
        [""] + columns,
        index=_index([""] + columns, str(result.get("id_column") or "")),
        key=_key(prefix, "matching.id"),
    )
    result["name_column"] = c6.selectbox(
        _tr("Candidate display name column"),
        [""] + columns,
        index=_index([""] + columns, str(result.get("name_column") or "")),
        key=_key(prefix, "matching.name"),
    )
    result["carry_columns"] = c7.multiselect(
        _tr("Candidate columns copied to the result"),
        columns,
        default=[value for value in result.get("carry_columns", []) if value in columns],
        key=_key(prefix, "matching.carry"),
    )

    mode = result["query_mode"]
    if mode == "manual_profile":
        st.markdown(f"#### {_tr('Client profile')}")
        p1, p2 = st.columns(2)
        result["manual_profile_id"] = p1.text_input(
            _tr("Client/profile ID"),
            value=str(result.get("manual_profile_id") or "CLIENT"),
            key=_key(prefix, "matching.manual.id"),
        )
        result["manual_profile_name"] = p2.text_input(
            _tr("Client/profile name"),
            value=str(result.get("manual_profile_name") or _tr("Current client")),
            key=_key(prefix, "matching.manual.name"),
        )
        profile = dict(result.get("manual_profile") or {})
        profile_columns = st.columns(2)
        for index, feature in enumerate(result["feature_columns"]):
            container = profile_columns[index % len(profile_columns)]
            series = candidate_frame[feature] if isinstance(candidate_frame, pd.DataFrame) and feature in candidate_frame.columns else None
            current = profile.get(feature)
            if isinstance(series, pd.Series) and pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series):
                numeric = pd.to_numeric(series, errors="coerce")
                default = float(current) if current not in {None, ""} else float(numeric.median()) if numeric.notna().any() else 0.0
                profile[feature] = container.number_input(
                    feature,
                    value=default,
                    key=_key(prefix, f"matching.manual.{feature}"),
                )
            elif isinstance(series, pd.Series):
                raw_options = [value for value in series.dropna().astype(str).drop_duplicates().tolist()]
                raw_options = sorted(raw_options, key=str.casefold)
                options: list[Any] = raw_options + ([None] if series.isna().any() else [])
                labels = {None: _tr("No answer / missing value")}
                selected = current if current in options else (options[0] if options else "")
                if options and len(options) <= 100:
                    profile[feature] = container.selectbox(
                        feature,
                        options,
                        index=_index(options, selected),
                        format_func=lambda value, labels=labels: labels.get(value, str(value)),
                        key=_key(prefix, f"matching.manual.{feature}"),
                    )
                else:
                    profile[feature] = container.text_input(
                        feature,
                        value="" if current is None else str(current),
                        key=_key(prefix, f"matching.manual.{feature}"),
                    )
            else:
                profile[feature] = container.text_input(
                    feature,
                    value="" if current is None else str(current),
                    key=_key(prefix, f"matching.manual.{feature}"),
                )
        result["manual_profile"] = profile
        st.caption(
            _tr(
                "This client profile is a test/runtime query. It is not appended to the candidate CSV and does not require a consent column."
            )
        )

    elif mode == "query_dataset":
        st.markdown(f"#### {_tr('Client query dataset')}")
        if not isinstance(query_frame, pd.DataFrame):
            st.warning(
                _tr(
                    "Connect a second dataset to the 'queries' input. Every row in that dataset will receive its own ranking."
                )
            )
        else:
            st.caption(
                _tr(
                    "Connected query dataset: {rows} rows and {columns} columns.",
                    rows=len(query_frame),
                    columns=len(query_frame.columns),
                )
            )
            render_preview_dataset(query_frame, title="Client query input preview")
            missing_features = [feature for feature in result["feature_columns"] if feature not in query_columns]
            if missing_features:
                st.warning(
                    _tr(
                        "The query dataset does not contain configured feature(s): {features}",
                        features=", ".join(missing_features),
                    )
                )
        q1, q2 = st.columns(2)
        result["query_id_column"] = q1.selectbox(
            _tr("Client ID column"),
            [""] + query_columns,
            index=_index([""] + query_columns, str(result.get("query_id_column") or "")),
            key=_key(prefix, "matching.query.id"),
        )
        result["query_name_column"] = q2.selectbox(
            _tr("Client display name column"),
            [""] + query_columns,
            index=_index([""] + query_columns, str(result.get("query_name_column") or "")),
            key=_key(prefix, "matching.query.name"),
        )

    elif mode == "selected_record":
        st.markdown(f"#### {_tr('Select the client record')}")
        if isinstance(candidate_frame, pd.DataFrame) and len(candidate_frame):
            id_column = str(result.get("id_column") or "")
            if id_column and id_column in candidate_frame.columns:
                options = candidate_frame[id_column].fillna("").astype(str).tolist()
            else:
                options = [str(index) for index in range(len(candidate_frame))]
            current = str(result.get("selected_record_value") or "")
            result["selected_record_value"] = st.selectbox(
                _tr("Client record"),
                options,
                index=_index(options, current),
                key=_key(prefix, "matching.selected_record"),
            )
        else:
            st.warning(_tr("Connect the candidate dataset before selecting a client record."))

    else:
        st.info(
            _tr(
                "All-pairs mode creates a ranking for every record and can grow quadratically. Use it for community analysis, not for one client form submission."
            )
        )

    c8, c9, c10, c11 = st.columns(4)
    result["exclude_self"] = c8.checkbox(
        _tr("Exclude the same record"),
        value=bool(result.get("exclude_self", True)),
        key=_key(prefix, "matching.exclude_self"),
    )
    result["same_group_only"] = c9.checkbox(
        _tr("Match only inside the same group"),
        value=bool(result.get("same_group_only", False)),
        key=_key(prefix, "matching.same_group"),
    )
    result["group_column"] = c10.selectbox(
        _tr("Group column"),
        [""] + columns,
        index=_index([""] + columns, str(result.get("group_column") or "")),
        key=_key(prefix, "matching.group_column"),
    )
    result["max_records"] = int(
        c11.number_input(
            _tr("Candidate safety limit"),
            min_value=1,
            max_value=100000,
            value=int(result.get("max_records") or 2000),
            key=_key(prefix, "matching.limit"),
        )
    )
    result["max_queries"] = int(
        st.number_input(
            _tr("Client profile safety limit"),
            min_value=1,
            max_value=100000,
            value=int(result.get("max_queries") or 1000),
            key=_key(prefix, "matching.query_limit"),
        )
    )

    if isinstance(candidate_frame, pd.DataFrame):
        with st.expander(_tr("Matching preview"), expanded=False):
            if st.button(
                _tr("Calculate preview now"),
                key=_key(prefix, "matching.preview.run"),
                width='stretch',
            ):
                try:
                    from .matching import rank_queries_against_candidates, rank_record_pairs

                    preview_candidates = candidate_frame.head(min(len(candidate_frame), int(result["max_records"]))).copy()
                    common = {
                        "feature_columns": list(result["feature_columns"]),
                        "strategy": str(result["strategy"]),
                        "anchor_features": list(result["anchor_features"]),
                        "complementary_features": list(result["complementary_features"]),
                        "mixed_similarity_weight": float(result["mixed_similarity_weight"]),
                        "group_column": str(result.get("group_column") or "") or None,
                        "same_group_only": bool(result.get("same_group_only", False)),
                    }
                    if mode == "all_records":
                        preview = rank_record_pairs(
                            preview_candidates,
                            id_column=str(result.get("id_column") or "") or None,
                            name_column=str(result.get("name_column") or "") or None,
                            top_n_per_record=int(result["top_n_per_record"]),
                            max_records=int(result["max_records"]),
                            **common,
                        )
                    else:
                        if mode == "manual_profile":
                            queries = pd.DataFrame(
                                [
                                    {
                                        **dict(result.get("manual_profile") or {}),
                                        "__client_id__": str(result.get("manual_profile_id") or "CLIENT"),
                                        "__client_name__": str(result.get("manual_profile_name") or "Klient"),
                                    }
                                ]
                            )
                            query_id = "__client_id__"
                            query_name = "__client_name__"
                        elif mode == "selected_record":
                            selected = str(result.get("selected_record_value") or "")
                            id_column = str(result.get("id_column") or "")
                            if id_column and id_column in preview_candidates.columns:
                                queries = preview_candidates.loc[
                                    preview_candidates[id_column].fillna("").astype(str) == selected
                                ].head(1)
                            else:
                                queries = preview_candidates.iloc[[int(selected)]]
                            query_id = id_column or None
                            query_name = str(result.get("name_column") or "") or None
                        else:
                            if not isinstance(query_frame, pd.DataFrame):
                                raise ValueError(_tr("The queries input is not connected."))
                            queries = query_frame.head(int(result["max_queries"])).copy()
                            query_id = str(result.get("query_id_column") or "") or None
                            query_name = str(result.get("query_name_column") or "") or None
                        preview = rank_queries_against_candidates(
                            preview_candidates,
                            queries,
                            candidate_id_column=str(result.get("id_column") or "") or None,
                            candidate_name_column=str(result.get("name_column") or "") or None,
                            query_id_column=query_id,
                            query_name_column=query_name,
                            top_n_per_query=int(result["top_n_per_record"]),
                            minimum_score=float(result["minimum_score"]),
                            exclude_same_id=bool(result.get("exclude_self", True)),
                            include_candidate_columns=list(result.get("carry_columns") or []),
                            include_query_columns=list(result["feature_columns"]),
                            max_candidates=int(result["max_records"]),
                            max_queries=int(result["max_queries"]),
                            **common,
                        )
                    st.session_state[_key(prefix, "matching.preview.result")] = preview
                except Exception as exc:
                    st.error(str(exc))
            preview = st.session_state.get(_key(prefix, "matching.preview.result"))
            if isinstance(preview, pd.DataFrame):
                st.dataframe(preview.head(100), width='stretch', hide_index=True)
                st.caption(_tr("Preview rows: {rows}", rows=len(preview)))
    return result


def _apply_chart_spec_to_state(prefix: str, spec: Mapping[str, Any]) -> None:
    """Queue a chart suggestion for the next rerun.

    Streamlit forbids changing a widget-owned key after that widget has already
    been rendered in the current run.  Suggestions therefore update a pending
    seed and rotate the primary-editor revision instead of mutating live widget
    state.
    """

    fields = [
        "title",
        "chart_type",
        "x",
        "y",
        "color",
        "aggregation",
        "orientation",
        "top_n",
        "x_axis_title",
        "y_axis_title",
        "legend_title",
        "legend_mode",
        "legend_position",
        "color_mode",
        "explanation",
    ]
    st.session_state[_key(prefix, "chart.pending_spec")] = {
        field: deepcopy(spec.get(field)) for field in fields if field in spec
    }
    revision_key = _key(prefix, "chart.primary_revision")
    st.session_state[revision_key] = int(st.session_state.get(revision_key, 0)) + 1



def _chart_column_options(columns: Iterable[str], current: Any, *, allow_none: bool = True) -> list[Any]:
    """Return stable column choices without discarding a saved unknown value."""

    values: list[Any] = [None] if allow_none else []
    for column in columns:
        if column not in values:
            values.append(column)
    if current not in (None, "") and current not in values:
        values.append(current)
    return values



def _chart_summary_rows(specs: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Build the visible chart-set summary from the *live edited* specs.

    The summary used to be rendered from the seed collection before Streamlit
    widgets below it returned their current values.  It therefore showed stale
    titles, axes and descriptions until an unrelated rerun.  Keeping this in a
    small helper makes it explicit that the table must be populated only after
    all per-chart editors have produced their current draft.
    """

    rows: list[dict[str, Any]] = []
    for index, raw_spec in enumerate(specs):
        item = dict(raw_spec or {})
        rows.append(
            {
                "#": index + 1,
                _tr("Enabled"): bool(item.get("enabled", True)),
                _tr("Title"): item.get("title") or _tr("Chart"),
                _tr("Type"): item.get("chart_type") or "bar",
                "X": item.get("x") or "—",
                "Y": item.get("y") or "—",
                _tr("Color"): item.get("color") or "—",
                _tr("Aggregation"): item.get("aggregation") or "count",
                _tr("Description"): item.get("explanation") or "—",
            }
        )
    return rows

def _chart_quick_table_editor(
    specs: list[dict[str, Any]],
    *,
    prefix: str,
    revision: int,
    columns: list[str],
    key_suffix: str,
    include_apply: bool = False,
) -> tuple[list[dict[str, Any]], list[int]]:
    """Render an editable WYSIWYG chart table and return the live draft.

    The table is intentionally the primary editor for the most common chart
    parameters.  Detailed expanders below it handle axis labels, legend
    semantics and previews without duplicating the table-owned widgets.
    """

    rows = chart_quick_editor_rows(specs)
    if include_apply:
        for row in rows:
            row["apply"] = bool(row.get("apply", True))
    frame = pd.DataFrame(rows)
    if frame.empty:
        return [deepcopy(dict(item)) for item in specs], []

    saved_values = {
        str(value)
        for item in specs
        for value in (item.get("x"), item.get("y"), item.get("color"))
        if value not in (None, "")
    }
    column_options = [""] + list(dict.fromkeys([*columns, *sorted(saved_values - set(columns))]))
    column_config: dict[str, Any] = {
        "_row": None,
        "enabled": st.column_config.CheckboxColumn(_tr("Enabled"), width="small"),
        "title": st.column_config.TextColumn(_tr("Title"), width="large", required=True),
        "chart_type": st.column_config.SelectboxColumn(
            _tr("Chart type"), options=CHART_TYPES, width="medium", required=True
        ),
        "x": st.column_config.SelectboxColumn("X", options=column_options, width="medium"),
        "y": st.column_config.SelectboxColumn("Y", options=column_options, width="medium"),
        "color": st.column_config.SelectboxColumn(
            _tr("Color / series"), options=column_options, width="medium"
        ),
        "aggregation": st.column_config.SelectboxColumn(
            _tr("Aggregation"),
            options=["count", "sum", "mean", "median", "min", "max", "none"],
            width="small",
            required=True,
        ),
        "orientation": st.column_config.SelectboxColumn(
            _tr("Orientation"), options=["v", "h"], width="small", required=True
        ),
        "top_n": st.column_config.NumberColumn(
            _tr("Top N"), min_value=1, max_value=1000, step=1, width="small"
        ),
    }
    if include_apply:
        column_config["apply"] = st.column_config.CheckboxColumn(_tr("Use"), width="small")
        column_order = [
            "apply", "enabled", "title", "chart_type", "x", "y", "color",
            "aggregation", "orientation", "top_n",
        ]
    else:
        column_order = [
            "enabled", "title", "chart_type", "x", "y", "color",
            "aggregation", "orientation", "top_n",
        ]

    edited = st.data_editor(
        frame,
        key=_key(prefix, f"chart.quick_table.{key_suffix}.{revision}"),
        width='stretch',
        hide_index=True,
        num_rows="fixed",
        column_order=column_order,
        column_config=column_config,
    )
    records = edited.to_dict(orient="records") if isinstance(edited, pd.DataFrame) else rows
    records = sorted(records, key=lambda row: int(row.get("_row", 0)))
    selected = [
        int(row.get("_row", index))
        for index, row in enumerate(records)
        if not include_apply or bool(row.get("apply", False))
    ]
    return chart_specs_from_quick_editor(specs, records), selected


def _chart_spec_expander_editor(
    spec: Mapping[str, Any],
    *,
    prefix: str,
    index: int,
    revision: int,
    columns: list[str],
    frame: pd.DataFrame | None,
    workspace_dir: Path,
    chart_height: int = 520,
) -> tuple[dict[str, Any], str | None]:
    """Render a full WYSIWYG editor and preview for one chart."""

    raw = deepcopy(dict(spec or {}))
    enabled = bool(raw.get("enabled", True))
    try:
        item = canonical_chart_spec(raw)
    except Exception:
        item = {
            "title": str(raw.get("title") or "Chart"),
            "chart_type": str(raw.get("chart_type") or "bar"),
            "x": raw.get("x"),
            "y": raw.get("y"),
            "color": raw.get("color"),
            "aggregation": str(raw.get("aggregation") or "count"),
            "orientation": normalize_chart_orientation(raw.get("orientation"), chart_type=raw.get("chart_type")),
            "top_n": int(raw.get("top_n") or 20),
            "x_axis_title": str(raw.get("x_axis_title") or ""),
            "y_axis_title": str(raw.get("y_axis_title") or ""),
            "legend_title": str(raw.get("legend_title") or ""),
            "legend_mode": str(raw.get("legend_mode") or "auto"),
            "legend_position": str(raw.get("legend_position") or "bottom"),
            "color_mode": str(raw.get("color_mode") or "auto"),
            "explanation": str(raw.get("explanation") or ""),
        }
    item["enabled"] = enabled
    item["orientation"] = normalize_chart_orientation(item.get("orientation"), chart_type=item.get("chart_type"))
    key_root = _key(prefix, f"chart.item.{revision}.{index}")
    label = f"📊 {index + 1}. {item.get('title') or _tr('Chart')} · {item.get('chart_type') or 'bar'}"
    action: str | None = None
    with st.expander(label, expanded=index == 0):
        st.caption(_tr(
            "The common parameters are editable both in the quick table and in this chart card. "
            "Use the synchronization button after detailed edits to refresh the table above."
        ))
        st.markdown(f"##### {_tr('Common chart parameters')}")
        common1, common2 = st.columns([1, 4])
        item["enabled"] = common1.checkbox(_tr("Enabled"), value=bool(item.get("enabled", True)), key=f"{key_root}.enabled")
        item["title"] = common2.text_input(_tr("Title"), value=str(item.get("title") or _tr("Chart")), key=f"{key_root}.title")
        core1, core2, core3, core4 = st.columns(4)
        item["chart_type"] = core1.selectbox(_tr("Chart type"), CHART_TYPES, index=_index(CHART_TYPES, str(item.get("chart_type") or "bar")), key=f"{key_root}.chart_type")
        x_options = _chart_column_options(columns, item.get("x"))
        y_options = _chart_column_options(columns, item.get("y"))
        color_options = _chart_column_options(columns, item.get("color"))
        format_column = lambda value: _tr("None") if value is None else str(value)
        item["x"] = core2.selectbox("X", x_options, index=_index(x_options, item.get("x")), format_func=format_column, key=f"{key_root}.x")
        item["y"] = core3.selectbox("Y", y_options, index=_index(y_options, item.get("y")), format_func=format_column, key=f"{key_root}.y")
        item["color"] = core4.selectbox(_tr("Color / series"), color_options, index=_index(color_options, item.get("color")), format_func=format_column, key=f"{key_root}.color")
        core5, core6, core7 = st.columns(3)
        aggregations = ["count", "sum", "mean", "median", "min", "max", "none"]
        item["aggregation"] = core5.selectbox(_tr("Aggregation"), aggregations, index=_index(aggregations, str(item.get("aggregation") or "count")), key=f"{key_root}.aggregation")
        orientations = ["v", "h"]
        item["orientation"] = core6.selectbox(
            _tr("Orientation"), orientations,
            index=_index(orientations, normalize_chart_orientation(item.get("orientation"), chart_type=item.get("chart_type"))),
            format_func=lambda value: _tr("Vertical") if value == "v" else _tr("Horizontal"),
            key=f"{key_root}.orientation",
        )
        item["top_n"] = int(core7.number_input(_tr("Top N"), min_value=1, max_value=1000, step=1, value=max(1, min(1000, int(item.get("top_n") or 20))), key=f"{key_root}.top_n"))
        if st.button(_tr("Synchronize these detailed parameters with the quick table"), key=f"{key_root}.sync", type="primary", width='stretch'):
            action = "sync"
        st.markdown(f"##### {_tr('Axis titles, legend and interpretation')}")
        title1, title2, title3 = st.columns(3)
        item["x_axis_title"] = title1.text_input(_tr("X axis title"), value=str(item.get("x_axis_title") or ""), key=f"{key_root}.x_axis_title")
        item["y_axis_title"] = title2.text_input(_tr("Y axis title"), value=str(item.get("y_axis_title") or ""), key=f"{key_root}.y_axis_title")
        item["legend_title"] = title3.text_input(_tr("Legend title"), value=str(item.get("legend_title") or ""), key=f"{key_root}.legend_title")
        legend1, legend2, legend3 = st.columns(3)
        legend_modes = ["auto", "always", "never"]
        legend_positions = ["bottom", "right", "top"]
        color_modes = ["auto", "discrete", "continuous"]
        item["legend_mode"] = legend1.selectbox(_tr("Legend visibility"), legend_modes, index=_index(legend_modes, str(item.get("legend_mode") or "auto")), key=f"{key_root}.legend_mode")
        item["legend_position"] = legend2.selectbox(_tr("Legend position"), legend_positions, index=_index(legend_positions, str(item.get("legend_position") or "bottom")), key=f"{key_root}.legend_position")
        item["color_mode"] = legend3.selectbox(_tr("Color interpretation"), color_modes, index=_index(color_modes, str(item.get("color_mode") or "auto")), key=f"{key_root}.color_mode")
        item["explanation"] = st.text_area(_tr("Description / interpretation used in the report"), value=str(item.get("explanation") or ""), key=f"{key_root}.explanation")
        action_cols = st.columns(4)
        if action_cols[0].button(_tr("Move up"), key=f"{key_root}.up", disabled=index == 0, width='stretch'): action = "up"
        if action_cols[1].button(_tr("Move down"), key=f"{key_root}.down", width='stretch'): action = "down"
        if action_cols[2].button(_tr("Duplicate chart"), key=f"{key_root}.duplicate", width='stretch'): action = "duplicate"
        if action_cols[3].button(_tr("Remove chart"), key=f"{key_root}.remove", width='stretch'): action = "remove"
        if isinstance(frame, pd.DataFrame) and bool(item.get("enabled", True)):
            try:
                from survey_studio.charts import ChartService
                from survey_studio.domain import ChartSpec
                preview_spec, repair_notes = repair_chart_spec(item, frame, fallback_index=index)
                if repair_notes:
                    with st.expander(_tr("Automatic preview repairs"), expanded=False):
                        for note in repair_notes: st.caption(f"• {note}")
                figure = ChartService(workspace_dir).build(frame, ChartSpec.model_validate(preview_spec))
                figure.update_layout(
                    autosize=True,
                    height=max(320, min(1000, int(chart_height or 520))),
                    margin={"l": 45, "r": 25, "t": 70, "b": 105},
                )
                st.plotly_chart(figure, width='stretch', key=f"{key_root}.preview")
            except Exception as exc:
                st.warning(_tr("Chart preview is not available yet: {error}", error=exc))
    item["orientation"] = normalize_chart_orientation(item.get("orientation"), chart_type=item.get("chart_type"))
    return item, action

def _chart_editor(config: dict[str, Any], prefix: str, frame: pd.DataFrame | None, workspace_dir: Path) -> dict[str, Any]:
    """WYSIWYG multi-chart designer with reviewable AI/local proposals."""

    result, prefix = _consume_specialized_editor_draft(prefix, "chart", config)
    columns = _frame_columns(frame)
    seed_key = _key(prefix, "chart.collection.seed")
    revision_key = _key(prefix, "chart.collection_revision")
    revision = int(st.session_state.get(revision_key, 0))
    seeded = st.session_state.get(seed_key)
    persisted_collection = [
        deepcopy(dict(item))
        for item in list(result.get("specs") or [])
        if isinstance(item, Mapping)
    ]
    if not persisted_collection and isinstance(result.get("spec"), Mapping) and dict(result.get("spec") or {}):
        persisted_collection = [{**deepcopy(dict(result["spec"])), "enabled": True}]
    collection = [
        deepcopy(dict(item))
        for item in list(seeded if isinstance(seeded, list) else persisted_collection)
        if isinstance(item, Mapping)
    ]
    pending = st.session_state.pop(_key(prefix, "chart.pending_spec"), None)
    if isinstance(pending, Mapping):
        if collection:
            collection[0].update(deepcopy(dict(pending)))
        else:
            collection = [{**deepcopy(dict(pending)), "enabled": True}]

    with st.container(border=True):
        st.markdown(f"### 🎨 {_tr('Visual dashboard designer')}")
        st.caption(
            _tr(
                "This block publishes one responsive chart gallery. Use the editable chart table for common parameters, "
                "then open a chart below for legends, axis titles, interpretation and preview."
            )
        )
        d1, d2, d3 = st.columns([2, 1, 1])
        result["dashboard_title"] = d1.text_input(
            _tr("Dashboard title"),
            value=str(result.get("dashboard_title") or ""),
            key=_key(prefix, "chart.dashboard.title"),
        )
        visual_styles = [
            "vibrant", "ocean", "sunset", "pastel", "forest", "professional", "minimal", "dark"
        ]
        result["visual_style"] = d2.selectbox(
            _tr("Visual style"),
            visual_styles,
            index=_index(visual_styles, str(result.get("visual_style") or "vibrant")),
            key=_key(prefix, "chart.dashboard.style"),
        )
        result["dashboard_columns"] = int(
            d3.selectbox(
                _tr("Dashboard columns"),
                [1, 2, 3],
                index=_index([1, 2, 3], int(result.get("dashboard_columns") or 2)),
                key=_key(prefix, "chart.dashboard.columns"),
            )
        )
        d4, d5, d6, d7 = st.columns([1.4, 1, 1, 1])
        result["auto_recommend"] = d4.checkbox(
            _tr("Automatically complete a sparse dashboard"),
            value=bool(result.get("auto_recommend", True)),
            key=_key(prefix, "chart.dashboard.auto"),
        )
        result["minimum_chart_count"] = int(
            d5.number_input(
                _tr("Minimum charts"),
                min_value=1,
                max_value=12,
                value=int(result.get("minimum_chart_count") or 4),
                key=_key(prefix, "chart.dashboard.minimum"),
            )
        )
        result["maximum_chart_count"] = int(
            d6.number_input(
                _tr("Maximum charts"),
                min_value=int(result["minimum_chart_count"]),
                max_value=12,
                value=max(int(result["minimum_chart_count"]), int(result.get("maximum_chart_count") or 6)),
                key=_key(prefix, "chart.dashboard.maximum"),
            )
        )
        result["chart_height"] = int(
            d7.number_input(
                _tr("Chart height"),
                min_value=320,
                max_value=1000,
                step=20,
                value=max(320, min(1000, int(result.get("chart_height") or 520))),
                key=_key(prefix, "chart.dashboard.height"),
            )
        )

    # Keep the current live set in the draft before AI/local planning is applied.
    if collection:
        result["specs"] = [deepcopy(dict(item)) for item in collection]
        result["spec"] = {key: deepcopy(value) for key, value in collection[0].items() if key != "enabled"}

    if isinstance(frame, pd.DataFrame):
        from survey_studio.ai import AIService
        from survey_studio.charts import ChartService
        from survey_studio.domain import ChartSpec

        service = ChartService(workspace_dir)
        ai_service = AIService(workspace_dir)
        assistant_mode = _assistant_mode(prefix, result)
        suggestion_key = _key(prefix, "chart.suggestions")
        suggestion_meta_key = _key(prefix, "chart.suggestion_meta")
        suggestion_explanation_key = _key(prefix, "chart.suggestion_explanation")
        suggestion_source_key = _key(prefix, "chart.suggestion_source")
        suggestion_warning_key = _key(prefix, "chart.suggestion_warnings")
        suggestion_revision_key = _key(prefix, "chart.suggestion_revision")
        assistance_expanded = bool(
            st.session_state.get(suggestion_key) or st.session_state.get(suggestion_explanation_key)
        )
        with st.expander(f"🤖 {_tr('Chart design proposals — local or AI')}", expanded=assistance_expanded):
            # Historical label retained for translation/catalog continuity.
            st.caption(_tr("Chart advice and AI planning"))
            ai_status = {
                "manual": _tr("manual — explicit local proposal is still available"),
                "local": _tr("local deterministic recommendations"),
                "ai_preferred": _tr("AI preferred with transparent local completion"),
                "ai_required": _tr("AI required without silent local replacement"),
            }[assistant_mode]
            st.caption(
                _tr(
                    "Mode: {status} · provider: {provider} · model: {model}",
                    status=ai_status,
                    provider=ai_service.config.provider or "disabled",
                    model=ai_service.config.model or "—",
                )
            )
            goal = st.text_area(
                _tr("What should the charts explain?"),
                value=str(
                    result.get("ai_goal")
                    or _tr("Show the most important distributions, differences between groups and relationships useful for decisions.")
                ),
                key=_key(prefix, "chart.ai_goal"),
            )
            result["ai_goal"] = goal
            recommend_col, ai_col = st.columns(2)
            if recommend_col.button(
                _tr("Generate deterministic chart proposals"),
                key=_key(prefix, "chart.local_suggest"),
                width='stretch',
            ):
                local = service.recommend(frame, max_charts=int(result["maximum_chart_count"]))
                completion = complete_chart_plan(
                    [],
                    frame,
                    local_suggestions=local,
                    minimum=int(result["minimum_chart_count"]),
                    maximum=int(result["maximum_chart_count"]),
                )
                st.session_state[suggestion_key] = completion.specs
                st.session_state[suggestion_source_key] = "local"
                st.session_state[suggestion_warning_key] = completion.warnings
                st.session_state[suggestion_meta_key] = {
                    "requested_ai": False,
                    "source": "local",
                    "provider": ai_service.config.provider or "",
                    "model": ai_service.config.model or "",
                    "error": "",
                    "diagnostic": configuration_diagnostic(ai_service.config),
                }
                st.session_state[suggestion_explanation_key] = _tr(
                    "The proposal was generated deterministically from actual column types and cardinalities."
                )
                st.session_state[suggestion_revision_key] = int(st.session_state.get(suggestion_revision_key, 0)) + 1
                _safe_rerun()

            if ai_col.button(
                _tr("Generate chart proposals with AI"),
                key=_key(prefix, "chart.ai_suggest"),
                width='stretch',
                disabled=assistant_mode in {"manual", "local"},
            ):
                if assistant_mode == "ai_required" and not ai_service.available:
                    st.error(_tr("AI is required, but no usable provider/model/API key is configured."))
                else:
                    try:
                        plan = ai_service.plan_charts(goal, dataframe_context(frame))
                        local = service.recommend(frame, max_charts=int(result["maximum_chart_count"]))
                        if assistant_mode == "ai_required" and not plan.charts:
                            raise RuntimeError(_tr("The AI model returned no chart specifications."))
                        completion = complete_chart_plan(
                            plan.charts,
                            frame,
                            local_suggestions=local if assistant_mode == "ai_preferred" else (),
                            minimum=(
                                int(result["minimum_chart_count"])
                                if assistant_mode == "ai_preferred"
                                else max(1, min(len(plan.charts), int(result["maximum_chart_count"])))
                            ),
                            maximum=int(result["maximum_chart_count"]),
                        )
                        if not completion.specs or (
                            assistant_mode == "ai_required" and completion.supplemented_count
                        ):
                            raise RuntimeError(_tr("The AI model returned no executable chart specifications."))
                        source = "ai+local" if completion.supplemented_count else "ai"
                        st.session_state[suggestion_key] = completion.specs
                        st.session_state[suggestion_source_key] = source
                        st.session_state[suggestion_warning_key] = completion.warnings
                        st.session_state[suggestion_explanation_key] = str(
                            plan.explanation
                            or _tr("AI chart proposals were validated against the current dataset and completed where necessary.")
                        )
                        st.session_state[suggestion_meta_key] = {
                            "requested_ai": True,
                            "source": source,
                            "provider": ai_service.config.provider or "",
                            "model": ai_service.config.model or "",
                            "error": "",
                            "diagnostic": configuration_diagnostic(ai_service.config),
                        }
                        st.session_state[suggestion_revision_key] = int(st.session_state.get(suggestion_revision_key, 0)) + 1
                        _safe_rerun()
                    except Exception as exc:
                        if assistant_mode == "ai_preferred":
                            local = service.recommend(frame, max_charts=int(result["maximum_chart_count"]))
                            completion = complete_chart_plan(
                                [],
                                frame,
                                local_suggestions=local,
                                minimum=int(result["minimum_chart_count"]),
                                maximum=int(result["maximum_chart_count"]),
                            )
                            st.session_state[suggestion_key] = completion.specs
                            st.session_state[suggestion_source_key] = "local"
                            st.session_state[suggestion_warning_key] = completion.warnings
                            st.session_state[suggestion_explanation_key] = _tr(
                                "AI failed; a deterministic executable proposal is shown instead."
                            )
                            st.session_state[suggestion_meta_key] = {
                                "requested_ai": True,
                                "source": "local",
                                "provider": ai_service.config.provider or "",
                                "model": ai_service.config.model or "",
                                "error": str(exc),
                                "diagnostic": configuration_diagnostic(ai_service.config),
                            }
                            st.session_state[suggestion_revision_key] = int(st.session_state.get(suggestion_revision_key, 0)) + 1
                            _safe_rerun()
                        else:
                            st.error(str(exc))

            suggestions = [
                deepcopy(dict(item))
                for item in list(st.session_state.get(suggestion_key, []))
                if isinstance(item, Mapping)
            ]
            if suggestions:
                source = str(st.session_state.get(suggestion_source_key) or "local")
                st.markdown(f"#### {_tr('Review the proposed charts')}")
                st.caption(
                    _tr(
                        "Edit the proposal directly in the table. Every selected row has a concrete type, X/Y fields, series and aggregation before it can be applied."
                    )
                )
                explanation = st.session_state.get(suggestion_explanation_key)
                if explanation:
                    st.info(str(explanation))
                warnings = [str(item) for item in list(st.session_state.get(suggestion_warning_key, [])) if str(item)]
                if warnings:
                    with st.expander(_tr("Validation and automatic repairs"), expanded=False):
                        for warning in warnings:
                            st.caption(f"• {warning}")
                suggestion_revision = int(st.session_state.get(suggestion_revision_key, 0))
                reviewed_suggestions, selected_indices = _chart_quick_table_editor(
                    suggestions,
                    prefix=prefix,
                    revision=suggestion_revision,
                    columns=columns,
                    key_suffix="proposal",
                    include_apply=True,
                )
                selected_specs = [
                    reviewed_suggestions[index]
                    for index in selected_indices
                    if 0 <= index < len(reviewed_suggestions)
                ]
                if reviewed_suggestions:
                    preview_labels = [
                        f"{index + 1}. {item.get('title') or _tr('Chart')} · {item.get('chart_type') or 'bar'} "
                        f"· X={item.get('x') or '—'} · Y={item.get('y') or '—'}"
                        for index, item in enumerate(reviewed_suggestions)
                    ]
                    preview_label = st.selectbox(
                        _tr("Preview proposed chart"),
                        preview_labels,
                        key=_key(prefix, f"chart.proposal_preview.{suggestion_revision}"),
                    )
                    preview_index = preview_labels.index(preview_label)
                    try:
                        figure = service.build(frame, ChartSpec.model_validate(reviewed_suggestions[preview_index]))
                        figure.update_layout(
                            autosize=True,
                            height=max(360, min(700, int(result.get("chart_height") or 520))),
                            margin={"l": 45, "r": 25, "t": 70, "b": 105},
                        )
                        st.plotly_chart(
                            figure,
                            width='stretch',
                            key=_key(prefix, f"chart.proposal_figure.{suggestion_revision}.{preview_index}"),
                        )
                    except Exception as exc:
                        st.warning(_tr("Proposed chart preview failed: {error}", error=exc))

                meta = dict(st.session_state.get(suggestion_meta_key) or {})
                # Legacy labels retained for documentation search: Apply selected suggestion to the editor;
                # Apply the whole plan as the chart set. The new workflow supports selective replace or append.
                replace_col, append_col = st.columns(2)
                if replace_col.button(
                    _tr("Replace chart set with selected proposals"),
                    key=_key(prefix, "chart.apply_plan.replace"),
                    type="primary",
                    width='stretch',
                    disabled=not bool(selected_specs),
                ):
                    try:
                        applied = apply_chart_plan(result, selected_specs, replace=True)
                        _append_assistance_disclosure(
                            applied,
                            operation="Chart planning",
                            requested=bool(meta.get("requested_ai")),
                            source=str(meta.get("source") or source),
                            provider=str(meta.get("provider") or ""),
                            model=str(meta.get("model") or ""),
                            error=str(meta.get("error") or ""),
                            availability=dict(meta.get("diagnostic") or {}),
                        )
                        _queue_specialized_editor_draft(
                            prefix,
                            "chart",
                            applied,
                            source=str(meta.get("source") or source),
                            operation="reviewed chart plan",
                            change_count=len(selected_specs),
                        )
                        _safe_rerun()
                    except Exception as exc:
                        st.error(_tr("The reviewed chart plan could not be applied: {error}", error=exc))
                if append_col.button(
                    _tr("Append selected proposals to current charts"),
                    key=_key(prefix, "chart.apply_plan.append"),
                    width='stretch',
                    disabled=not bool(selected_specs),
                ):
                    try:
                        applied = apply_chart_plan(result, selected_specs, replace=False)
                        _append_assistance_disclosure(
                            applied,
                            operation="Chart planning",
                            requested=bool(meta.get("requested_ai")),
                            source=str(meta.get("source") or source),
                            provider=str(meta.get("provider") or ""),
                            model=str(meta.get("model") or ""),
                            error=str(meta.get("error") or ""),
                            availability=dict(meta.get("diagnostic") or {}),
                        )
                        _queue_specialized_editor_draft(
                            prefix,
                            "chart",
                            applied,
                            source=str(meta.get("source") or source),
                            operation="appended reviewed chart proposals",
                            change_count=len(selected_specs),
                        )
                        _safe_rerun()
                    except Exception as exc:
                        st.error(_tr("The selected chart proposals could not be appended: {error}", error=exc))
                st.caption(
                    _tr(
                        "Apply updates the ordinary chart editor below. Review each chart below, adjust the final parameters, and use Save parameters to persist them."
                    )
                )
    else:
        st.info(_tr("Connect a dataset to enable column selection, chart proposals and live previews."))

    with st.expander(_tr("Charts produced by this block"), expanded=True):
        if collection:
            st.markdown(f"#### {_tr('Quick chart editor')}")
            st.caption(
                _tr(
                    "This table is editable. Change chart title, type, X, Y, series, aggregation, orientation or Top N directly here."
                )
            )
            quick_specs, _unused = _chart_quick_table_editor(
                collection,
                prefix=prefix,
                revision=revision,
                columns=columns,
                key_suffix="collection",
                include_apply=False,
            )
        else:
            quick_specs = []
            st.info(_tr("No charts are configured yet. Generate proposals or add a blank chart below."))

        st.markdown(f"#### {_tr('Detailed chart editors and previews')}")
        edited_specs: list[dict[str, Any]] = []
        structural_action: tuple[int, str] | None = None
        # One full-width chart editor per row prevents narrow Plotly previews.
        preview_columns = 1
        preview_containers = st.columns(preview_columns)
        for index, item in enumerate(quick_specs):
            with preview_containers[index % preview_columns]:
                edited_item, action = _chart_spec_expander_editor(
                    item,
                    prefix=prefix,
                    index=index,
                    revision=revision,
                    columns=columns,
                    frame=frame,
                    workspace_dir=workspace_dir,
                    chart_height=max(320, min(1000, int(result.get("chart_height") or 520))),
                )
            edited_specs.append(edited_item)
            if action and structural_action is None:
                structural_action = (index, action)

        # Retain a live summary object for diagnostics and backwards-compatible
        # regression coverage; the visible table itself is now editable.
        live_summary_rows = _chart_summary_rows(edited_specs)
        # _chart_summary_rows(edited_specs) is intentionally computed from live values.
        # Legacy compatibility marker: summary_placeholder.dataframe
        # The visible replacement is an editable st.data_editor table.

        if structural_action is not None:
            index, action = structural_action
            updated = [deepcopy(dict(item)) for item in edited_specs]
            if action == "up" and index > 0:
                updated[index - 1], updated[index] = updated[index], updated[index - 1]
            elif action == "down" and index < len(updated) - 1:
                updated[index + 1], updated[index] = updated[index], updated[index + 1]
            elif action == "duplicate":
                duplicate = deepcopy(updated[index])
                duplicate["title"] = _tr("{title} — copy", title=str(duplicate.get("title") or _tr("Chart")))
                updated.insert(index + 1, duplicate)
            elif action == "remove":
                updated.pop(index)
            st.session_state[seed_key] = updated
            st.session_state[revision_key] = revision + 1
            _safe_rerun()

        local_col, blank_col, clear_col = st.columns(3)
        if local_col.button(
            _tr("Build a complete local chart set"),
            key=_key(prefix, "chart.collection.local"),
            width='stretch',
            disabled=not isinstance(frame, pd.DataFrame),
        ):
            from survey_studio.charts import ChartService

            local = ChartService(workspace_dir).recommend(
                frame, max_charts=int(result.get("maximum_chart_count") or 6)
            )
            completion = complete_chart_plan(
                [],
                frame,
                local_suggestions=local,
                minimum=int(result.get("minimum_chart_count") or 4),
                maximum=int(result.get("maximum_chart_count") or 6),
            )
            st.session_state[seed_key] = completion.specs
            st.session_state[revision_key] = revision + 1
            _safe_rerun()
        if blank_col.button(
            _tr("Add a blank chart"),
            key=_key(prefix, "chart.collection.add_blank"),
            width='stretch',
        ):
            blank = {
                "enabled": True,
                "title": _tr("New chart"),
                "chart_type": "bar",
                "x": columns[0] if columns else None,
                "y": None,
                "color": None,
                "aggregation": "count",
                "orientation": "v",
                "top_n": 20,
                "x_axis_title": "",
                "y_axis_title": "",
                "legend_title": "",
                "legend_mode": "auto",
                "legend_position": "bottom",
                "color_mode": "auto",
                "explanation": "",
            }
            st.session_state[seed_key] = [*edited_specs, blank]
            st.session_state[revision_key] = revision + 1
            _safe_rerun()
        if clear_col.button(
            _tr("Clear chart set"),
            key=_key(prefix, "chart.collection.clear"),
            width='stretch',
            disabled=not bool(edited_specs),
        ):
            st.session_state[seed_key] = []
            st.session_state[revision_key] = revision + 1
            _safe_rerun()

        if edited_specs:
            result["specs"] = edited_specs
            result["spec"] = {
                key: deepcopy(value)
                for key, value in edited_specs[0].items()
                if key != "enabled"
            }
            st.caption(
                _tr(
                    "This block will generate {count} enabled charts in one self-contained chart artifact.",
                    count=sum(bool(item.get("enabled", True)) for item in edited_specs),
                )
            )
        else:
            result["specs"] = []
            result["spec"] = {}
    return result


def _default_evaluator(config: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "name": "Analityk neutralny",
        "role": "Analityk danych i badań",
        "perspective": "Oceniaj wyniki neutralnie, oddzielając fakty od hipotez.",
        "target_audience": str(config.get("target_audience") or "Osoby podejmujące decyzje"),
        "decision_context": str(config.get("decision_context") or "Wsparcie decyzji i planowania dalszych działań"),
        "priorities": [],
        "tone": str(config.get("evaluator_tone") or "neutral"),
        "evidence_standard": "balanced",
        "risk_attitude": "balanced",
        "require_counterarguments": True,
        "require_confidence": True,
        "minimum_evidence_points": 2,
        "custom_instructions": "",
        **dict(config.get("evaluator_profile") or {}),
    }


def _apply_narrative_state(prefix: str, narrative: Mapping[str, Any]) -> None:
    """Queue generated narrative without mutating rendered widget keys."""

    scalar_fields = ["executive_summary", "interpretation", "evaluator_assessment"]
    list_fields = ["findings", "evidence", "risks", "recommendations", "caveats", "follow_up_questions"]
    pending: dict[str, Any] = {
        field: str(narrative.get(field) or "") for field in scalar_fields if field in narrative
    }
    pending.update(
        {
            field: [str(item) for item in list(narrative.get(field) or []) if str(item).strip()]
            for field in list_fields
            if field in narrative
        }
    )
    st.session_state[_key(prefix, "report.pending_narrative")] = pending
    revision_key = _key(prefix, "report.content_revision")
    st.session_state[revision_key] = int(st.session_state.get(revision_key, 0)) + 1



def render_report_type_setup(
    config: Mapping[str, Any],
    prefix: str,
) -> tuple[dict[str, Any], str, dict[str, Any]]:
    """Render the first guided step of a native Report editor.

    The project inspector calls this before the connection wizard so ordinary
    users see the logical order: choose report type -> connect inputs -> edit
    content.  The standalone Block Library editor calls the same helper inside
    ``_report_editor``.  The widget keys and strict configuration are shared.
    """

    result = deepcopy(dict(config or {}))
    try:
        from ankieterm_blocks.report_design import report_type_catalog

        report_types = report_type_catalog()
    except Exception:
        report_types = [
            {
                "key": "general",
                "name": "General analytical report",
                "description": "A general report for decisions, evidence, risks and recommendations.",
                "preset_key": "",
            }
        ]
    report_type_keys = [str(item.get("key") or "general") for item in report_types]
    report_type_by_key = {str(item.get("key") or "general"): item for item in report_types}
    previous_report_type = str(result.get("report_type") or "general")
    if previous_report_type not in report_type_keys:
        previous_report_type = "general" if "general" in report_type_keys else report_type_keys[0]

    st.markdown(f"### 1. {_tr('Choose the report type')}")
    st.caption(
        _tr(
            "Choose the analytical purpose first. The next step connects the real datasets, charts and models; the report type never replaces those graph connections."
        )
    )
    selected_report_type = st.selectbox(
        _tr("Report type"),
        report_type_keys,
        index=_index(report_type_keys, previous_report_type),
        format_func=lambda value: _tr(str(report_type_by_key[value].get("name") or value)),
        key=_key(prefix, "report.type"),
        help=_tr(
            "Choose Clustering and segmentation for a clustering report, Survey or form results for response analysis, or another type matching the decision problem."
        ),
    )
    result["report_type"] = selected_report_type
    selected_meta = dict(report_type_by_key.get(selected_report_type, {}))
    recommended_preset = str(selected_meta.get("preset_key") or "")
    if selected_report_type != previous_report_type:
        result["design_preset"] = recommended_preset
        st.session_state[_key(prefix, "report.design.preset")] = recommended_preset
    if selected_meta.get("description"):
        st.caption(_tr(str(selected_meta.get("description") or "")))
    expected_inputs = {
        "general": _tr("Expected input: at least one dataset; charts and text are optional."),
        "clustering": _tr("Expected input: grouped dataset, optional matching dataset, grouping model and charts."),
        "matching": _tr("Expected input: matching result or candidate dataset, plus ranking charts."),
        "survey": _tr("Expected input: response dataset, optional form publication and response charts."),
        "data_quality": _tr("Expected input: audited dataset and optional data-quality charts or text evidence."),
        "operational": _tr("Expected input: operational dataset, KPI charts and optional prepared text."),
        "custom": _tr("Connect any compatible datasets, charts, forms, models or text artifacts required by the custom report."),
    }
    st.info(expected_inputs.get(selected_report_type, expected_inputs["general"]))

    preset_col, mode_col = st.columns([1.55, 1])
    preset_apply_mode = mode_col.radio(
        _tr("Apply report-type preset"),
        ["fill_empty", "replace"],
        index=0,
        format_func=lambda value: (
            _tr("Preserve my existing text")
            if value == "fill_empty"
            else _tr("Replace report settings with the preset")
        ),
        key=_key(prefix, f"report.type_preset.mode.{selected_report_type}"),
    )
    if preset_col.button(
        _tr("Apply recommended settings for this report type"),
        key=_key(prefix, f"report.type_preset.apply.{selected_report_type}"),
        type="primary",
        width='stretch',
    ):
        try:
            from ankieterm_blocks.report_design import apply_report_type_defaults

            merged = apply_report_type_defaults(
                result,
                selected_report_type,
                replace=preset_apply_mode == "replace",
            )
            reset_editor_state(prefix)
            st.session_state[_key(prefix, "report.pending_complete_design")] = merged
            _safe_rerun()
        except Exception as exc:
            st.error(_tr("The report-type preset could not be applied: {error}", error=exc))
    preset_col.caption(
        _tr(
            "The preset fills title, methodology, theme, AI focus and chart defaults. Input connections remain explicit ProjectGraph edges."
        )
    )
    return result, selected_report_type, selected_meta

def _report_primary_dataset_selector(
    result: dict[str, Any],
    prefix: str,
    frames: Mapping[str, pd.DataFrame] | None,
    ui_options: Mapping[str, Any] | None,
) -> tuple[dict[str, Any], pd.DataFrame | None]:
    """Select one deterministic primary dataset for report design and runtime.

    The graph may feed several datasets into ``Report.datasets``.  The old
    editor simply used the first dictionary entry, so a matching/raw dataset
    could hide the grouping output and make ``_group_id`` appear missing.  The
    selection is now explicit, report-type aware and synchronised through the
    existing SharedVar layer.  Only the stable artifact reference is shared;
    raw frames remain in the artifact/preview layer.
    """

    frame_map = dict(frames or {})
    if not frame_map:
        return result, None
    options = dict(ui_options or {})
    project_id = str(options.get("project_id") or "")
    instance_id = str(options.get("instance_id") or "")
    persisted_ref = str(result.get("primary_dataset_ref") or "").strip()
    shared_ref = (
        shared_primary_dataset_ref(project_id, instance_id, persisted_ref)
        if project_id and instance_id
        else persisted_ref
    )
    auto_ref, auto_frame, descriptors = select_primary_frame(
        frame_map,
        result,
        shared_ref=shared_ref,
    )
    descriptor_by_ref = {
        str(item.get("ref") or ""): item
        for item in descriptors
        if str(item.get("ref") or "")
    }
    frame_by_ref: dict[str, pd.DataFrame] = {}
    for label, frame in frame_map.items():
        candidate_ref, candidate, candidate_descriptors = select_primary_frame(
            {str(label): frame},
            {**result, "primary_dataset_ref": ""},
        )
        if candidate_ref and isinstance(candidate, pd.DataFrame):
            frame_by_ref[candidate_ref] = candidate
        for item in candidate_descriptors:
            descriptor_by_ref.setdefault(str(item.get("ref") or ""), item)
    refs = list(descriptor_by_ref)
    if not refs:
        return result, auto_frame
    selected_default = persisted_ref if persisted_ref in refs else shared_ref if shared_ref in refs else auto_ref
    if selected_default not in refs:
        selected_default = refs[0]
    selector_key = _key(prefix, "report.primary_dataset_ref")
    if selector_key not in st.session_state or st.session_state.get(selector_key) not in refs:
        st.session_state[selector_key] = selected_default

    st.markdown(f"#### {_tr('Primary dataset for report and AI')}")
    st.caption(
        _tr(
            "The report can receive several datasets. Choose the one used for profiling, AI design, automatic charts and the main narrative. Other connected datasets remain available as supporting inputs."
        )
    )

    def _format(reference: str) -> str:
        item = descriptor_by_ref.get(reference, {})
        artifact_type = str(item.get("artifact_type") or "dataset")
        group_column = str(item.get("group_column") or "")
        suffix = f" · {_tr('group column')}: {group_column}" if group_column else ""
        return (
            f"{item.get('label') or reference} · {artifact_type} · "
            f"{int(item.get('rows') or 0)}×{len(list(item.get('columns') or []))}{suffix}"
        )

    selected_ref = st.selectbox(
        _tr("Main dataset"),
        refs,
        format_func=_format,
        key=selector_key,
        help=_tr(
            "For a clustering report choose grouped_dataset (or another dataset containing the configured group column)."
        ),
    )
    result["primary_dataset_ref"] = str(selected_ref)
    if project_id and instance_id:
        set_shared_primary_dataset_ref(project_id, instance_id, str(selected_ref))
    selected_frame = frame_by_ref.get(str(selected_ref))
    if selected_frame is None:
        # Re-run the pure selector with an explicit reference to avoid relying
        # on labels or insertion order.
        _ref, selected_frame, _ = select_primary_frame(
            frame_map,
            {**result, "primary_dataset_ref": str(selected_ref)},
        )
    descriptor = descriptor_by_ref.get(str(selected_ref), {})
    detected_group = detect_group_column(selected_frame, config=result)
    if detected_group:
        result["group_column"] = detected_group
    if str(result.get("report_type") or "general") == "clustering":
        if detected_group:
            st.success(
                _tr(
                    "Clustering dataset selected. Group column detected: {column}.",
                    column=detected_group,
                )
            )
        else:
            st.error(
                _tr(
                    "The selected primary dataset does not contain the grouping column. Select the Grouping.grouped_dataset output or run Grouping with prerequisites. Available columns: {columns}",
                    columns=", ".join(str(item) for item in list(descriptor.get("columns") or [])) or "—",
                )
            )
    return result, selected_frame


def _report_editor(
    config: dict[str, Any],
    prefix: str,
    frame: pd.DataFrame | None,
    workspace_dir: Path,
    *,
    report_type_pre_rendered: bool = False,
    frames: Mapping[str, pd.DataFrame] | None = None,
    ui_options: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    result, prefix = _consume_specialized_editor_draft(prefix, "report", config)

    pending_config = st.session_state.pop(_key(prefix, "report.pending_complete_design"), None)
    if isinstance(pending_config, Mapping):
        result = deepcopy(dict(pending_config))

    pending_narrative = st.session_state.pop(_key(prefix, "report.pending_narrative"), None)
    if isinstance(pending_narrative, Mapping):
        for field, value in pending_narrative.items():
            result[str(field)] = deepcopy(value)
    pending_charts = st.session_state.pop(_key(prefix, "report.pending_charts"), None)
    if isinstance(pending_charts, list):
        result["charts"] = [deepcopy(dict(item)) for item in pending_charts if isinstance(item, Mapping)]

    content_revision = int(st.session_state.get(_key(prefix, "report.content_revision"), 0))
    charts_revision = int(st.session_state.get(_key(prefix, "report.charts_revision"), 0))

    def content_key(suffix: str) -> str:
        return _key(prefix, f"report.content.{content_revision}.{suffix}")

    def queue_charts(specs: Iterable[Mapping[str, Any]]) -> None:
        st.session_state[_key(prefix, "report.pending_charts")] = [
            deepcopy(dict(item)) for item in specs if isinstance(item, Mapping)
        ]
        revision_key = _key(prefix, "report.charts_revision")
        st.session_state[revision_key] = int(st.session_state.get(revision_key, 0)) + 1

    # Placeholders created before the tabs remain visually first while their
    # content is computed from the final values returned by all specialised
    # editors below.
    quality_builder = st.container()
    design_builder = st.container()

    ai_service = None
    ai_service_error = ""
    try:
        from survey_studio.ai import AIService

        ai_service = AIService(workspace_dir)
    except Exception as exc:
        ai_service_error = str(exc)
    assistant_mode = _assistant_mode(prefix, result)

    if report_type_pre_rendered:
        selected_report_type = str(result.get("report_type") or "general")
        try:
            from ankieterm_blocks.report_design import report_type_catalog

            selected_report_type_meta = next(
                (
                    dict(item)
                    for item in report_type_catalog()
                    if str(item.get("key") or "general") == selected_report_type
                ),
                {},
            )
        except Exception:
            selected_report_type_meta = {}
    else:
        result, selected_report_type, selected_report_type_meta = render_report_type_setup(result, prefix)

    result, selected_primary_frame = _report_primary_dataset_selector(
        result,
        prefix,
        frames,
        ui_options,
    )
    if isinstance(selected_primary_frame, pd.DataFrame):
        frame = selected_primary_frame

    general_tab, sections_tab, content_tab, evaluator_tab, charts_tab = st.tabs(
        [_tr("Report settings"), _tr("Sections and titles"), _tr("Editable content"), _tr("Evaluator and AI"), _tr("Charts in report")]
    )
    with general_tab:
        st.caption(
            _tr(
                "The report type is selected above. This tab controls the title, language, theme and automatic dashboard settings."
            )
        )

        c1, c2 = st.columns([2, 1])
        result["title"] = c1.text_input(_tr("Report title"), value=str(result.get("title") or "Raport"), key=_key(prefix, "report.title"))
        result["template_name"] = c2.text_input(_tr("Template name"), value=str(result.get("template_name") or "Raport Ankieterm"), key=_key(prefix, "report.template"))
        result["description"] = st.text_area(_tr("Report description"), value=str(result.get("description") or ""), key=_key(prefix, "report.description"))
        try:
            from survey_studio.report_themes import list_report_themes

            themes = [item.key for item in list_report_themes()]
        except Exception:
            themes = ["professional", "executive", "minimal", "academic", "modern", "dark"]
        c3, c4, c5, c6 = st.columns(4)
        result["theme"] = c3.selectbox(_tr("Theme"), themes, index=_index(themes, str(result.get("theme") or "professional")), key=_key(prefix, "report.theme"))
        result["language"] = c4.selectbox(_tr("Report language"), ["pl", "en"], index=_index(["pl", "en"], str(result.get("language") or "pl")), key=_key(prefix, "report.language"))
        result["include_raw_table"] = c5.checkbox(_tr("Include raw table"), value=bool(result.get("include_raw_table", False)), key=_key(prefix, "report.raw"))
        result["include_methodology"] = c6.checkbox(_tr("Include methodology"), value=bool(result.get("include_methodology", True)), key=_key(prefix, "report.methodology_toggle"))
        result["include_filters"] = st.checkbox(_tr("Include filter and selection description"), value=bool(result.get("include_filters", True)), key=_key(prefix, "report.filters"))
        result["author"] = st.text_input(_tr("Author"), value=str(result.get("author") or "Ankieterm"), key=_key(prefix, "report.author"))
        with st.expander(_tr("Report export formats"), expanded=False):
            result["generate_pdf"] = st.checkbox(
                _tr("Generate PDF together with HTML"),
                value=bool(result.get("generate_pdf", True)),
                key=_key(prefix, "report.generate_pdf"),
                help=_tr(
                    "The PDF is rendered from the final HTML after charts, quality checks, AI disclosure, ProjectGraph and lineage are added."
                ),
            )
            st.caption(
                _tr(
                    "HTML remains the interactive source. PDF is a printable A4 snapshot generated with WeasyPrint."
                )
            )
        with st.expander(_tr("Automatic visual dashboard"), expanded=True):
            v1, v2, v3, v4 = st.columns([1.5, 1, 1, 1])
            result["auto_visualizations"] = v1.checkbox(
                _tr("Complete missing visualisations automatically"),
                value=bool(result.get("auto_visualizations", True)),
                key=_key(prefix, "report.auto_visualizations"),
            )
            result["minimum_chart_count"] = int(
                v2.number_input(
                    _tr("Minimum charts"),
                    min_value=1,
                    max_value=12,
                    value=int(result.get("minimum_chart_count") or 4),
                    key=_key(prefix, "report.minimum_charts"),
                )
            )
            result["maximum_chart_count"] = int(
                v3.number_input(
                    _tr("Maximum charts"),
                    min_value=int(result["minimum_chart_count"]),
                    max_value=12,
                    value=max(int(result["minimum_chart_count"]), int(result.get("maximum_chart_count") or 6)),
                    key=_key(prefix, "report.maximum_charts"),
                )
            )
            result["dashboard_columns"] = int(
                v4.selectbox(
                    _tr("Dashboard columns"),
                    [1, 2, 3],
                    index=_index([1, 2, 3], int(result.get("dashboard_columns") or 2)),
                    key=_key(prefix, "report.dashboard_columns"),
                )
            )
        with st.expander(_tr("Project graph section"), expanded=False):
            result["project_graph_title"] = st.text_input(
                _tr("Project graph section title"),
                value=str(result.get("project_graph_title") or ""),
                key=_key(prefix, "report.graph_title"),
                help=_tr("Leave empty to use the title appropriate for the selected report language."),
            )
            result["project_graph_description"] = st.text_area(
                _tr("Project graph section description"),
                value=str(result.get("project_graph_description") or ""),
                key=_key(prefix, "report.graph_description"),
                help=_tr("This text is stored in the block definition and does not depend on the current UI language."),
            )

    with sections_tab:
        sections = list(result.get("sections") or REPORT_SECTION_DEFAULTS)
        rows = [
            {
                _tr("Enabled"): bool(item.get("enabled", True)),
                _tr("Section key"): item.get("key") or "",
                _tr("Section title"): item.get("title") or "",
                _tr("Instructions"): item.get("instructions") or "",
                _tr("Order"): int(item.get("order") or (index + 1) * 10),
            }
            for index, item in enumerate(sections)
            if isinstance(item, Mapping)
        ]
        edited = st.data_editor(
            rows,
            num_rows="dynamic",
            width='stretch',
            hide_index=True,
            key=_key(prefix, "report.sections"),
            column_config={_tr("Enabled"): st.column_config.CheckboxColumn(), _tr("Order"): st.column_config.NumberColumn(step=10)},
        )
        rows = edited.to_dict(orient="records") if isinstance(edited, pd.DataFrame) else list(edited or [])
        result["sections"] = sorted(
            [
                {
                    "key": clean_text(row.get(_tr("Section key"))) or f"section_{index + 1}",
                    "title": clean_text(row.get(_tr("Section title"))) or clean_text(row.get(_tr("Section key"))),
                    "enabled": bool(row.get(_tr("Enabled"), True)),
                    "instructions": clean_text(row.get(_tr("Instructions"))),
                    "order": int(row.get(_tr("Order")) or (index + 1) * 10),
                }
                for index, row in enumerate(rows)
                if clean_text(row.get(_tr("Section key"))) or clean_text(row.get(_tr("Section title")))
            ],
            key=lambda item: item["order"],
        )
        st.caption(_tr("Section titles are saved explicitly, so changing the UI language cannot make them disappear."))

    with content_tab:
        for field, label in [
            ("executive_summary", "Executive summary"),
            ("methodology", "Methodology"),
            ("data_quality", "Data quality"),
            ("key_metrics", "Key metrics"),
            ("visualizations", "Visualizations introduction"),
            ("interpretation", "Analytical interpretation"),
            ("evaluator_assessment", "Evaluator assessment"),
        ]:
            result[field] = st.text_area(
                _tr(label),
                value=str(result.get(field) or ""),
                key=content_key(f"text.{field}"),
                height=120,
            )
        for field, label in [
            ("findings", "Findings"),
            ("evidence", "Evidence"),
            ("risks", "Risks and counterarguments"),
            ("recommendations", "Recommendations"),
            ("caveats", "Caveats"),
            ("follow_up_questions", "Follow-up questions"),
        ]:
            text_value = st.text_area(
                _tr(label) + " — " + _tr("one item per line"),
                value=_lines(result.get(field) or []),
                key=content_key(f"list.{field}"),
                height=120,
            )
            result[field] = split_text(text_value)
        result["footer"] = st.text_area(_tr("Footer"), value=str(result.get("footer") or ""), key=content_key("footer"))
        custom = [
            {
                _tr("Enabled"): bool(item.get("enabled", True)),
                _tr("Title"): item.get("title") or "",
                _tr("Content"): item.get("content") or "",
                _tr("Style"): item.get("style") or "plain",
                _tr("Order"): int(item.get("order") or 200),
            }
            for item in list(result.get("custom_blocks") or [])
            if isinstance(item, Mapping)
        ]
        edited_custom = st.data_editor(
            custom,
            num_rows="dynamic",
            width='stretch',
            hide_index=True,
            key=_key(prefix, "report.custom_blocks"),
            column_config={
                _tr("Enabled"): st.column_config.CheckboxColumn(),
                _tr("Style"): st.column_config.SelectboxColumn(options=["plain", "callout", "warning", "quote"]),
                _tr("Order"): st.column_config.NumberColumn(step=10),
            },
        )
        custom = edited_custom.to_dict(orient="records") if isinstance(edited_custom, pd.DataFrame) else list(edited_custom or [])
        result["custom_blocks"] = [
            {
                "title": clean_text(item.get(_tr("Title"))) or _tr("Custom section"),
                "content": clean_text(item.get(_tr("Content"))),
                "style": clean_text(item.get(_tr("Style"))) or "plain",
                "order": int(item.get(_tr("Order")) or 200),
                "enabled": bool(item.get(_tr("Enabled"), True)),
            }
            for item in custom
            if clean_text(item.get(_tr("Title"))) or clean_text(item.get(_tr("Content")))
        ]

    with evaluator_tab:
        ai_diagnostic = configuration_diagnostic(ai_service.config) if ai_service is not None else {
            "available": False,
            "provider": "unavailable",
            "model": "",
            "reason_code": "service_error",
            "detail": ai_service_error or "The AI service could not be initialised.",
        }
        st.caption(
            _tr(
                "Report assistant provider: {provider} · model: {model}",
                provider=ai_diagnostic.get("provider") or "disabled",
                model=ai_diagnostic.get("model") or "—",
            )
        )

        evaluator = _default_evaluator(result)
        c1, c2 = st.columns(2)
        evaluator["name"] = c1.text_input(_tr("Evaluator profile name"), value=str(evaluator.get("name") or ""), key=_key(prefix, "report.eval.name"))
        evaluator["role"] = c2.text_input(_tr("Role"), value=str(evaluator.get("role") or ""), key=_key(prefix, "report.eval.role"))
        evaluator["perspective"] = st.text_area(_tr("Perspective"), value=str(evaluator.get("perspective") or ""), key=_key(prefix, "report.eval.perspective"))
        c3, c4 = st.columns(2)
        evaluator["target_audience"] = c3.text_input(_tr("Target audience"), value=str(evaluator.get("target_audience") or ""), key=_key(prefix, "report.eval.audience"))
        evaluator["decision_context"] = c4.text_input(_tr("Decision context"), value=str(evaluator.get("decision_context") or ""), key=_key(prefix, "report.eval.decision"))
        evaluator["priorities"] = split_text(st.text_area(_tr("Priorities — one per line"), value=_lines(evaluator.get("priorities") or []), key=_key(prefix, "report.eval.priorities")))
        c5, c6, c7 = st.columns(3)
        evaluator["tone"] = c5.selectbox(_tr("Tone"), ["neutral", "executive", "critical", "supportive", "technical"], index=_index(["neutral", "executive", "critical", "supportive", "technical"], str(evaluator.get("tone") or "neutral")), key=_key(prefix, "report.eval.tone"))
        evaluator["evidence_standard"] = c6.selectbox(_tr("Evidence standard"), ["exploratory", "balanced", "strict"], index=_index(["exploratory", "balanced", "strict"], str(evaluator.get("evidence_standard") or "balanced")), key=_key(prefix, "report.eval.evidence"))
        evaluator["risk_attitude"] = c7.selectbox(_tr("Risk attitude"), ["conservative", "balanced", "opportunity"], index=_index(["conservative", "balanced", "opportunity"], str(evaluator.get("risk_attitude") or "balanced")), key=_key(prefix, "report.eval.risk"))
        c8, c9, c10 = st.columns(3)
        evaluator["require_counterarguments"] = c8.checkbox(_tr("Require counterarguments"), value=bool(evaluator.get("require_counterarguments", True)), key=_key(prefix, "report.eval.counter"))
        evaluator["require_confidence"] = c9.checkbox(_tr("Require confidence assessment"), value=bool(evaluator.get("require_confidence", True)), key=_key(prefix, "report.eval.confidence"))
        evaluator["minimum_evidence_points"] = int(c10.number_input(_tr("Minimum evidence points"), min_value=0, max_value=20, value=int(evaluator.get("minimum_evidence_points") or 2), key=_key(prefix, "report.eval.minimum")))
        evaluator["custom_instructions"] = st.text_area(_tr("Custom evaluator instructions"), value=str(evaluator.get("custom_instructions") or ""), key=_key(prefix, "report.eval.custom"))
        result["evaluator_profile"] = evaluator
        result["target_audience"] = evaluator["target_audience"]
        result["decision_context"] = evaluator["decision_context"]
        result["evaluator_tone"] = evaluator["tone"]
        with st.expander(f"🤖 {_tr('Narrative assistance and runtime AI')}", expanded=False):
            assistant_mode = _assistant_mode(prefix, result)
            result["use_ai"] = bool(
                dict(result.get("ai_assistance") or {}).get("allow_runtime_ai")
                and assistant_mode in {"ai_preferred", "ai_required"}
            )
            st.checkbox(
                _tr("Use configured AI for narrative during Run project"),
                value=bool(result["use_ai"]),
                key=_key(prefix, "report.use_ai.readonly"),
                disabled=True,
                help=_tr("Change this in the Assistance and AI section above."),
            )
            if result["use_ai"] and bool(ai_diagnostic.get("available")):
                st.success(
                    _tr(
                        "AI is requested and configured. The report will identify the provider/model and will disclose any fallback after a provider error."
                    )
                )
            elif result["use_ai"]:
                st.warning(
                    _tr(
                        "AI is requested but unavailable: {reason} The deterministic local fallback will be used and this fact will be disclosed in the report.",
                        reason=ai_diagnostic.get("detail") or ai_service_error or _tr("AI is not configured."),
                    )
                )
            else:
                st.info(
                    _tr(
                        "AI is not requested for the narrative. The deterministic local method and manually edited content will be marked as non-AI in the report."
                    )
                )
            result["ai_focus"] = st.text_area(
                _tr("AI focus for report construction"),
                value=str(result.get("ai_focus") or "Zbuduj raport oparty wyłącznie na agregatach, profilu danych i metadanych wykresów. Oddziel fakty, interpretacje i rekomendacje."),
                key=_key(prefix, "report.ai_focus"),
            )
            if isinstance(frame, pd.DataFrame):
                if st.button(
                    _tr("Generate evidence-based narrative"),
                    key=_key(prefix, "report.generate_narrative"),
                    type="primary",
                    width='stretch',
                    disabled=assistant_mode == "manual",
                ):
                    try:
                        from survey_studio.profiling import ProfilingService

                        profile_service = ProfilingService()
                        profile = profile_service.profile(frame, dataset_id="block_report_preview")
                        context = {
                            "profile": profile_service.compact_context(profile),
                            "chart_specs": list(result.get("charts") or []),
                            "report_title": result.get("title"),
                            "report_description": result.get("description"),
                        }
                        if ai_service is None:
                            raise RuntimeError(ai_service_error or _tr("AI/local narrative service is unavailable."))
                        if assistant_mode == "ai_required":
                            if not ai_service.available:
                                raise RuntimeError(_tr("AI is required for this operation, but no usable provider/model/API key is configured."))
                            narrative_plan = ai_service.narrative(
                                report_goal=result["ai_focus"],
                                context=context,
                                evaluator_profile=evaluator,
                            )
                            generated_meta = {
                                "source": "ai",
                                "provider": ai_service.config.provider,
                                "model": ai_service.config.model,
                                "error": "",
                            }
                        else:
                            generated = ai_service.narrative_with_fallback(
                                report_goal=result["ai_focus"],
                                context=context,
                                prefer_ai=assistant_mode == "ai_preferred",
                                evaluator_profile=evaluator,
                            )
                            narrative_plan = generated.narrative
                            generated_meta = {
                                "source": generated.source,
                                "provider": generated.provider,
                                "model": generated.model,
                                "error": generated.error,
                            }
                        applied = apply_report_narrative(
                            result,
                            narrative_plan,
                            source=str(generated_meta.get("source") or "local"),
                            provider=str(generated_meta.get("provider") or ""),
                            model=str(generated_meta.get("model") or ""),
                            error=str(generated_meta.get("error") or ""),
                        )
                        _append_assistance_disclosure(
                            applied,
                            operation="Narrative generation",
                            requested=assistant_mode in {"ai_preferred", "ai_required"},
                            source=str(generated_meta.get("source") or "local"),
                            provider=str(generated_meta.get("provider") or ""),
                            model=str(generated_meta.get("model") or ""),
                            error=str(generated_meta.get("error") or ""),
                            availability=ai_diagnostic,
                        )
                        _queue_specialized_editor_draft(
                            prefix,
                            "report",
                            applied,
                            source=str(generated_meta.get("source") or "local"),
                            operation="report narrative generation",
                            change_count=1 + sum(
                                len(list(getattr(narrative_plan, field, []) or []))
                                for field in (
                                    "findings",
                                    "evidence",
                                    "risks",
                                    "recommendations",
                                    "caveats",
                                    "follow_up_questions",
                                )
                            ),
                        )
                        _safe_rerun()
                    except Exception as exc:
                        st.error(str(exc))
                meta = {
                    "source": str(result.get("narrative_source") or "manual"),
                    "provider": str(result.get("narrative_provider") or ""),
                    "model": str(result.get("narrative_model") or ""),
                    "error": str(result.get("narrative_error") or ""),
                }
                if meta["source"] not in {"", "manual"}:
                    st.caption(
                        _tr(
                            "Narrative source: {source} · provider: {provider} · model: {model}",
                            source=meta.get("source") or "local",
                            provider=meta.get("provider") or "—",
                            model=meta.get("model") or "—",
                        )
                    )
                    if meta.get("error"):
                        st.warning(str(meta["error"]))
                with st.expander(_tr("AI and automation disclosure preview"), expanded=False):
                    preview_records = merge_usage_records(
                        result.get("ai_disclosure"),
                        [
                            usage_record(
                                operation="Runtime narrative",
                                requested=bool(result.get("use_ai", False)),
                                source=str(result.get("narrative_source") or ("local" if result.get("generate_narrative_on_run", True) else "manual")),
                                provider=str(result.get("narrative_provider") or ""),
                                model=str(result.get("narrative_model") or ""),
                                error=str(result.get("narrative_error") or ""),
                                availability=ai_diagnostic,
                            )
                        ],
                    )
                    for record in preview_records:
                        icon = "🤖" if record.get("source") == "ai" else "⚙️" if record.get("source") == "local" else "✍️"
                        st.markdown(f"**{icon} {record.get('operation')}** — `{record.get('outcome')}`")
                        st.caption(str(record.get("detail") or ""))
            else:
                st.info(_tr("Connect a dataset to enable local/AI evidence-based narrative generation."))

    with charts_tab:
        report_chart_seed_key = _key(prefix, "report.chart_collection.seed")
        seeded_report_charts = st.session_state.get(report_chart_seed_key)
        report_charts = [
            deepcopy(dict(item))
            for item in list(
                seeded_report_charts
                if isinstance(seeded_report_charts, list)
                else (result.get("charts") or [])
            )
            if isinstance(item, Mapping)
        ]
        if report_charts:
            st.dataframe(
                [
                    {
                        "#": index + 1,
                        _tr("Enabled"): bool(item.get("enabled", True)),
                        _tr("Title"): item.get("title") or _tr("Chart"),
                        _tr("Type"): item.get("chart_type") or "bar",
                        "X": item.get("x") or "—",
                        "Y": item.get("y") or "—",
                        _tr("Color"): item.get("color") or "—",
                    }
                    for index, item in enumerate(report_charts)
                ],
                width='stretch',
                hide_index=True,
            )
            st.caption(
                _tr(
                    "Each generated report-local chart has a full editor below. These charts are created inside the Report block; connected Chart artifacts remain separate project inputs."
                )
            )

        edited_report_charts: list[dict[str, Any]] = []
        report_action: tuple[int, str] | None = None
        report_columns = _frame_columns(frame)
        for index, item in enumerate(report_charts):
            edited_item, action = _chart_spec_expander_editor(
                item,
                prefix=f"{prefix}::report-local",
                index=index,
                revision=charts_revision,
                columns=report_columns,
                frame=frame,
                workspace_dir=workspace_dir,
                chart_height=520,
            )
            edited_report_charts.append(edited_item)
            if action and report_action is None:
                report_action = (index, action)

        if report_action is not None:
            index, action = report_action
            updated = [deepcopy(dict(item)) for item in edited_report_charts]
            if action == "up" and index > 0:
                updated[index - 1], updated[index] = updated[index], updated[index - 1]
            elif action == "down" and index < len(updated) - 1:
                updated[index + 1], updated[index] = updated[index], updated[index + 1]
            elif action == "duplicate":
                duplicate = deepcopy(updated[index])
                duplicate["title"] = _tr("{title} — copy", title=str(duplicate.get("title") or _tr("Chart")))
                updated.insert(index + 1, duplicate)
            elif action == "remove":
                updated.pop(index)
            st.session_state[report_chart_seed_key] = updated
            st.session_state[_key(prefix, "report.charts_revision")] = charts_revision + 1
            _safe_rerun()

        add_report_chart_col, clear_report_chart_col = st.columns(2)
        if add_report_chart_col.button(
            _tr("Add a report-local chart"),
            key=_key(prefix, "report.chart.add_blank"),
            width='stretch',
        ):
            blank = {
                "enabled": True,
                "title": _tr("New report chart"),
                "chart_type": "bar",
                "x": report_columns[0] if report_columns else None,
                "y": None,
                "color": None,
                "aggregation": "count",
                "orientation": "v",
                "top_n": 20,
                "x_axis_title": "",
                "y_axis_title": "",
                "legend_title": "",
                "legend_mode": "auto",
                "legend_position": "bottom",
                "color_mode": "auto",
                "explanation": "",
            }
            st.session_state[report_chart_seed_key] = [*edited_report_charts, blank]
            st.session_state[_key(prefix, "report.charts_revision")] = charts_revision + 1
            _safe_rerun()
        if clear_report_chart_col.button(
            _tr("Clear report-local charts"),
            key=_key(prefix, "report.chart.clear"),
            disabled=not bool(report_charts),
            width='stretch',
        ):
            st.session_state[report_chart_seed_key] = []
            st.session_state[_key(prefix, "report.charts_revision")] = charts_revision + 1
            _safe_rerun()

        result["charts"] = edited_report_charts
        if isinstance(frame, pd.DataFrame):
            from survey_studio.charts import ChartService

            chart_service = ChartService(workspace_dir)
            with st.expander(f"🤖 {_tr('Report-local chart assistance')}", expanded=False):
                st.caption(
                    _tr(
                        "Recommendations are applied to the normal report editor. After applying, open each chart editor above, make manual changes if needed, and use Save parameters."
                    )
                )
                c1, c2 = st.columns(2)
                if c1.button(
                    _tr("Add local chart recommendations"),
                    key=_key(prefix, "report.local_charts"),
                    width='stretch',
                    disabled=assistant_mode == "manual",
                ):
                    try:
                        specs = [
                            item.model_dump(mode="json")
                            for item in chart_service.recommend(frame, max_charts=6)
                        ]
                        applied = apply_report_chart_plan(
                            result,
                            specs,
                            source="local",
                            provider=str(ai_diagnostic.get("provider") or ""),
                            model=str(ai_diagnostic.get("model") or ""),
                        )
                        _append_assistance_disclosure(
                            applied,
                            operation="Report chart planning",
                            requested=False,
                            source="local",
                            provider=str(ai_diagnostic.get("provider") or ""),
                            model=str(ai_diagnostic.get("model") or ""),
                            availability=ai_diagnostic,
                        )
                        _queue_specialized_editor_draft(
                            prefix,
                            "report",
                            applied,
                            source="local",
                            operation="report-local chart recommendations",
                            change_count=len(specs),
                        )
                        _safe_rerun()
                    except Exception as exc:
                        st.error(_tr("Local chart recommendations could not be applied: {error}", error=exc))
                if c2.button(
                    _tr("Plan report charts with AI"),
                    key=_key(prefix, "report.ai_charts"),
                    width='stretch',
                    disabled=assistant_mode not in {"ai_preferred", "ai_required"},
                ):
                    try:
                        if ai_service is None:
                            raise RuntimeError(ai_service_error or _tr("AI chart planning service is unavailable."))
                        if assistant_mode == "ai_required" and not ai_service.available:
                            raise RuntimeError(_tr("AI is required for this operation, but no usable provider/model/API key is configured."))
                        plan = ai_service.plan_charts(str(result.get("ai_focus") or ""), dataframe_context(frame))
                        specs = [item.model_dump(mode="json") for item in plan.charts]
                        source = "ai"
                        error = ""
                        if not specs:
                            if assistant_mode == "ai_required":
                                raise RuntimeError(_tr("The AI model returned no chart specifications."))
                            specs = [item.model_dump(mode="json") for item in chart_service.recommend(frame, max_charts=6)]
                            source = "local"
                            error = _tr("The AI model returned no chart specifications; local recommendations were used.")
                        applied = apply_report_chart_plan(
                            result,
                            specs,
                            source=source,
                            provider=ai_service.config.provider or "",
                            model=ai_service.config.model or "",
                            error=error,
                        )
                        _append_assistance_disclosure(
                            applied,
                            operation="Report chart planning",
                            requested=True,
                            source=source,
                            provider=ai_service.config.provider or "",
                            model=ai_service.config.model or "",
                            error=error,
                            availability=ai_diagnostic,
                        )
                        _queue_specialized_editor_draft(
                            prefix,
                            "report",
                            applied,
                            source=source,
                            operation="AI report chart plan",
                            change_count=len(specs),
                        )
                        _safe_rerun()
                    except Exception as exc:
                        if assistant_mode == "ai_preferred":
                            specs = [item.model_dump(mode="json") for item in chart_service.recommend(frame, max_charts=6)]
                            applied = apply_report_chart_plan(
                                result,
                                specs,
                                source="local",
                                provider=ai_service.config.provider if ai_service is not None else "",
                                model=ai_service.config.model if ai_service is not None else "",
                                error=str(exc),
                            )
                            _append_assistance_disclosure(
                                applied,
                                operation="Report chart planning",
                                requested=True,
                                source="local",
                                provider=ai_service.config.provider if ai_service is not None else "",
                                model=ai_service.config.model if ai_service is not None else "",
                                error=str(exc),
                                availability=ai_diagnostic,
                            )
                            _queue_specialized_editor_draft(
                                prefix,
                                "report",
                                applied,
                                source="local",
                                operation="local fallback report chart plan",
                                change_count=len(specs),
                            )
                            _safe_rerun()
                        else:
                            st.error(str(exc))
                current_source = str(result.get("chart_plan_source") or "manual")
                st.caption(
                    _tr(
                        "Current report-local chart plan source: {source} · provider: {provider} · model: {model}",
                        source=current_source.upper(),
                        provider=str(result.get("chart_plan_provider") or "—"),
                        model=str(result.get("chart_plan_model") or "—"),
                    )
                )
                if result.get("chart_plan_error"):
                    st.warning(str(result.get("chart_plan_error")))
        else:
            st.info(_tr("Connect a dataset to enable local and AI chart recommendations."))

    try:
        from ankieterm_blocks.report_quality import audit_report_quality

        result["quality_preflight"] = audit_report_quality(result)
    except Exception as exc:
        result["quality_preflight"] = {
            "status": "WARN",
            "score": 0,
            "issue_count": 1,
            "issues": [
                {
                    "area": "preflight",
                    "severity": "WARN",
                    "code": "preflight_unavailable",
                    "message": str(exc),
                    "recommendation": _tr("Review the section instructions and evaluator settings manually."),
                }
            ],
        }

    with quality_builder:
        with st.expander(f"🧭 {_tr('Report Quality Preflight')}", expanded=result["quality_preflight"].get("status") != "PASS"):
            quality = dict(result.get("quality_preflight") or {})
            score = int(quality.get("score") or 0)
            status = str(quality.get("status") or "WARN")
            st.caption(
                _tr(
                    "This preflight checks whether the report configuration explicitly separates facts, interpretations, risks and recommendations and ties important conclusions to evidence."
                )
            )
            q1, q2, q3 = st.columns(3)
            q1.metric(_tr("Quality status"), status)
            q2.metric(_tr("Quality score"), f"{score}/100")
            q3.metric(_tr("Issues"), int(quality.get("issue_count") or 0))
            issues = list(quality.get("issues") or [])
            if issues:
                st.dataframe(
                    [
                        {
                            _tr("Severity"): item.get("severity") or "WARN",
                            _tr("Area"): item.get("area") or "",
                            _tr("Problem"): item.get("message") or "",
                            _tr("Recommended correction"): item.get("recommendation") or "",
                        }
                        for item in issues
                    ],
                    width='stretch',
                    hide_index=True,
                )
            else:
                st.success(_tr("The report configuration passes the evidence-quality preflight."))
            fix1, fix2 = st.columns(2)
            if fix1.button(
                _tr("Fill missing evidence-based instructions"),
                key=_key(prefix, "report.quality.fill_missing"),
                width='stretch',
                disabled=not bool(issues),
            ):
                from ankieterm_blocks.report_quality import apply_report_quality_preset

                repaired = apply_report_quality_preset(result, replace_sections=False)
                reset_editor_state(prefix)
                st.session_state[_key(prefix, "report.pending_complete_design")] = repaired
                _safe_rerun()
            if fix2.button(
                _tr("Replace all section instructions with the evidence-based preset"),
                key=_key(prefix, "report.quality.replace"),
                width='stretch',
            ):
                from ankieterm_blocks.report_quality import apply_report_quality_preset

                repaired = apply_report_quality_preset(result, replace_sections=True)
                reset_editor_state(prefix)
                st.session_state[_key(prefix, "report.pending_complete_design")] = repaired
                _safe_rerun()
            st.caption(
                _tr(
                    "The preflight changes only the Report block configuration. It does not rerun grouping, charts or upstream datasets until you save parameters and start Run project."
                )
            )

    with design_builder:
        with st.expander(f"✨ {_tr('AI Report Studio')}", expanded=False):
            st.markdown(f"#### {_tr('AI Report Studio')}")
            st.caption(
                _tr(
                    "Describe the decision and audience. The studio follows the explicit Assistance and AI mode selected above: "
                    "manual, local deterministic, AI preferred with disclosed fallback, or AI required without fallback."
                )
            )
            try:
                from ankieterm_blocks.report_design import (
                    ReportDesignRequest,
                    ReportDesignService,
                    merge_report_blueprint,
                    report_design_presets,
                    report_type_catalog,
                    report_type_preset_key,
                )

                preset_items = report_design_presets()
                preset_keys = [""] + [str(item["key"]) for item in preset_items]
                preset_by_key = {str(item["key"]): item for item in preset_items}
                current_report_type = str(result.get("report_type") or "general")
                report_type_items = report_type_catalog()
                report_type_meta = next(
                    (item for item in report_type_items if str(item.get("key")) == current_report_type),
                    {"name": current_report_type, "description": ""},
                )
                st.markdown(
                    f"**{_tr('Selected report type')}:** "
                    f"{_tr(str(report_type_meta.get('name') or current_report_type))}"
                )
                if report_type_meta.get("description"):
                    st.caption(_tr(str(report_type_meta["description"])))
                current_preset = str(
                    result.get("design_preset")
                    or report_type_preset_key(current_report_type)
                    or ""
                )
                p1, p2 = st.columns([1.3, 2])
                preset_key = p1.selectbox(
                    _tr("Starting report style"),
                    preset_keys,
                    index=_index(preset_keys, current_preset),
                    format_func=lambda key: (
                        _tr("Custom report from description")
                        if not key
                        else f"{preset_by_key[key]['category']} · {preset_by_key[key]['name']}"
                    ),
                    key=_key(prefix, f"report.design.preset.{current_report_type}"),
                    help=_tr(
                        "The starting template controls sections, tone and visual style. You can edit every generated field afterwards."
                    ),
                )
                selected_preset = preset_by_key.get(preset_key, {})
                result["design_preset"] = preset_key
                design_title = p2.text_input(
                    _tr("Proposed report title"),
                    value=str(result.get("title") or selected_preset.get("name") or ""),
                    key=_key(prefix, "report.design.title"),
                )
                design_goal = st.text_area(
                    _tr("What should the report explain and which decision should it support?"),
                    value=str(result.get("ai_focus") or selected_preset.get("goal") or ""),
                    key=_key(prefix, "report.design.goal"),
                    height=110,
                )
                a1, a2 = st.columns(2)
                design_audience = a1.text_input(
                    _tr("Target audience"),
                    value=str(result.get("target_audience") or "Osoby podejmujące decyzje"),
                    key=_key(prefix, "report.design.audience"),
                )
                design_decision = a2.text_input(
                    _tr("Decision context"),
                    value=str(result.get("decision_context") or "Wsparcie decyzji i planowania dalszych działań"),
                    key=_key(prefix, "report.design.decision"),
                )
                b1, b2, b3, b4 = st.columns([1, 1, 1, 1.15])
                tones = ["neutral", "executive", "critical", "supportive", "technical"]
                design_tone = b1.selectbox(
                    _tr("Tone"),
                    tones,
                    index=_index(tones, str(result.get("evaluator_tone") or "executive")),
                    key=_key(prefix, "report.design.tone"),
                )
                design_min = int(
                    b2.number_input(
                        _tr("Minimum charts"),
                        min_value=1,
                        max_value=12,
                        value=int(result.get("minimum_chart_count") or 4),
                        key=_key(prefix, "report.design.minimum"),
                    )
                )
                design_max = int(
                    b3.number_input(
                        _tr("Maximum charts"),
                        min_value=design_min,
                        max_value=12,
                        value=max(design_min, int(result.get("maximum_chart_count") or 6)),
                        key=_key(prefix, "report.design.maximum"),
                    )
                )
                design_mode_label = _tr(MODE_LABELS.get(assistant_mode, assistant_mode))
                b4.text_input(
                    _tr("Design method"),
                    value=design_mode_label,
                    key=_key(prefix, "report.design.method.readonly"),
                    disabled=True,
                    help=_tr("Change this in the Assistance and AI section above."),
                )
                prefer_ai = assistant_mode in {"ai_preferred", "ai_required"}
                apply_modes = ["fill_empty", "replace"]
                apply_mode = st.radio(
                    _tr("How to apply the generated design"),
                    apply_modes,
                    index=0,
                    format_func=lambda value: (
                        _tr("Fill only empty fields and preserve manual work")
                        if value == "fill_empty"
                        else _tr("Replace the current report design")
                    ),
                    horizontal=True,
                    key=_key(prefix, "report.design.apply_mode"),
                )
                if st.button(
                    _tr("Generate complete report design"),
                    key=_key(prefix, "report.design.generate"),
                    type="primary",
                    width='stretch',
                    disabled=not bool(design_goal.strip() or preset_key),
                ):
                    request = ReportDesignRequest(
                        report_type=current_report_type,
                        goal=design_goal,
                        title=design_title,
                        target_audience=design_audience,
                        decision_context=design_decision,
                        preset_key=preset_key,
                        tone=design_tone,
                        prefer_ai=prefer_ai,
                        assistance_mode=assistant_mode,
                        minimum_chart_count=design_min,
                        maximum_chart_count=design_max,
                    )
                    blueprint = ReportDesignService(workspace_dir).generate(request, frame)
                    _append_assistance_disclosure(
                        result,
                        operation="Complete report design",
                        requested=prefer_ai,
                        source=blueprint.source,
                        provider=blueprint.provider,
                        model=blueprint.model,
                        error=blueprint.error,
                        availability=ai_diagnostic,
                    )
                    merged = merge_report_blueprint(result, blueprint, replace=apply_mode == "replace")
                    reset_editor_state(prefix)
                    st.session_state[_key(prefix, "report.pending_complete_design")] = merged
                    st.session_state[_key(prefix, "report.design.last_meta")] = {
                        "source": blueprint.source,
                        "provider": blueprint.provider,
                        "model": blueprint.model,
                        "explanation": blueprint.explanation,
                        "error": blueprint.error,
                        "chart_count": len(list(blueprint.config.get("charts") or [])),
                    }
                    _safe_rerun()
                design_meta = st.session_state.get(_key(prefix, "report.design.last_meta"))
                if isinstance(design_meta, Mapping):
                    source_label = str(design_meta.get("source") or "local").upper()
                    st.success(
                        _tr(
                            "Last report design: {source} · {charts} charts · provider {provider} · model {model}",
                            source=source_label,
                            charts=int(design_meta.get("chart_count") or 0),
                            provider=design_meta.get("provider") or "—",
                            model=design_meta.get("model") or "—",
                        )
                    )
                    if design_meta.get("explanation"):
                        st.caption(str(design_meta["explanation"]))
                    if design_meta.get("error"):
                        st.warning(str(design_meta["error"]))
            except Exception as exc:
                st.warning(_tr("The complete report builder is unavailable: {error}", error=exc))

    return result

def _export_editor(config: dict[str, Any], prefix: str) -> dict[str, Any]:
    result = deepcopy(config)
    formats = ["csv", "xlsx", "json", "jsonl", "parquet", "html", "txt"]
    c1, c2 = st.columns(2)
    result["format"] = c1.selectbox(_tr("Export format"), formats, index=_index(formats, str(result.get("format") or "csv")), key=_key(prefix, "export.format"))
    result["file_name"] = c2.text_input(_tr("File name (optional)"), value=str(result.get("file_name") or ""), key=_key(prefix, "export.file"))
    result["include_index"] = st.checkbox(_tr("Include row index"), value=bool(result.get("include_index", False)), key=_key(prefix, "export.index"))
    return result


def _passthrough_editor(config: dict[str, Any], prefix: str) -> dict[str, Any]:
    result = deepcopy(config)
    result["name"] = st.text_input(_tr("Artifact name"), value=str(result.get("name") or ""), key=_key(prefix, "passthrough.name"))
    result["include_metadata"] = st.checkbox(_tr("Preserve metadata"), value=bool(result.get("include_metadata", True)), key=_key(prefix, "passthrough.metadata"))
    return result



def _business_config_signature(config: Mapping[str, Any] | None) -> str:
    """Return a widget-generation signature for semantic block settings.

    AI policy fields are excluded: changing the provider/mode must not remount
    the ordinary editor and erase unsaved business values.  A real persisted or
    applied configuration change receives a new widget namespace, so stale
    Streamlit state cannot overwrite the new draft.
    """

    payload = deepcopy(dict(config or {}))
    payload.pop("ai_assistance", None)
    return config_signature(payload)[:14]


def _semantic_editor_prefix(prefix: str, config: Mapping[str, Any] | None) -> str:
    return f"{prefix}::semantic::{_business_config_signature(config)}"


def _clear_block_editor_widget_state(prefix: str) -> None:
    """Clear only one native semantic-editor namespace.

    This helper is retained for specialised one-shot editors (for example the
    chart/report designers).  Universal AI Apply no longer clears the complete
    block prefix.  The native editor is instead mounted under a configuration-
    generation key, which prevents the old Streamlit regression where applying
    one suggestion rearranged, emptied or replaced unrelated form values.
    """

    root = f"{prefix}::"
    for key in list(st.session_state):
        if str(key).startswith(root):
            st.session_state.pop(key, None)


def _assistance_pending_config(context: "BlockEditorContext", config: dict[str, Any]) -> dict[str, Any]:
    """Return an applied-but-unsaved proposal across Streamlit reruns.

    The envelope is compared with the persisted block configuration, not with
    the AI mode/goal widgets edited during the same rerun.  This is the key
    distinction that makes Generate -> Apply -> Save reliable even when the user
    selects AI preferred and immediately requests a proposal.
    """

    pending_key = _key(context.key_prefix, "ai_assistance.pending_config")
    pending = st.session_state.get(pending_key)
    resolved, state = resolve_pending_config(config, pending if isinstance(pending, Mapping) else None)
    if state in {"saved", "stale", "missing"}:
        st.session_state.pop(pending_key, None)
    if state in {"saved", "stale"}:
        st.session_state.pop(_key(context.key_prefix, "ai_assistance.applied_notice"), None)
    if state == "stale":
        st.session_state[_key(context.key_prefix, "ai_assistance.pending_notice")] = _tr(
            "A previously applied assistance draft was discarded because the block configuration changed in another revision."
        )
    return resolved



def _proposal_review_token(plan: Any) -> str:
    """Return a stable short token for widget keys of one proposal revision."""

    try:
        payload = plan.model_dump(mode="json")
    except Exception:
        payload = plan
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:12]


def _editor_rows(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, pd.DataFrame):
        return value.to_dict(orient="records")
    return [dict(item) for item in list(value or []) if isinstance(item, Mapping)]


def _render_column_mapping_assistance_review(
    context: "BlockEditorContext",
    result: Mapping[str, Any],
    decoded: list[Any],
    token: str,
) -> tuple[list[Any], set[str]]:
    """Render column-name advice as an editable before/after table."""

    item = change_by_path(decoded, "/mapping")
    if item is None or not isinstance(item.proposed, Mapping):
        return [], set()

    st.markdown(f"##### {_tr('Column rename suggestions')}")
    st.caption(
        _tr(
            "Review every source column and edit the proposed output name before applying it. Only checked rows are transferred to the normal Column Mapping editor."
        )
    )
    if item.reason:
        st.info(item.reason)
    rows = column_mapping_review_rows(
        dict(result.get("mapping") or {}),
        item.proposed,
        reason=item.reason,
        confidence=item.confidence,
    )
    for row in rows:
        row["confidence_pct"] = round(float(row.pop("confidence", 0.0)) * 100.0)
    edited = st.data_editor(
        rows,
        width='stretch',
        hide_index=True,
        num_rows="fixed",
        key=_key(context.key_prefix, f"ai_assistance.review.{token}.column_mapping"),
        column_config={
            "apply": st.column_config.CheckboxColumn(_tr("Apply"), help=_tr("Transfer this rename to the editor draft.")),
            "source_column": st.column_config.TextColumn(_tr("Source column"), disabled=True),
            "current_output_name": st.column_config.TextColumn(_tr("Current output name"), disabled=True),
            "proposed_output_name": st.column_config.TextColumn(_tr("AI/local proposal"), required=True),
            "reason": st.column_config.TextColumn(_tr("Why"), disabled=True),
            "confidence_pct": st.column_config.NumberColumn(_tr("Confidence (%)"), disabled=True, min_value=0, max_value=100),
        },
        disabled=["source_column", "current_output_name", "reason", "confidence_pct"],
    )
    edited_rows = _editor_rows(edited)
    merged = column_mapping_from_review_rows(dict(result.get("mapping") or {}), edited_rows)
    collisions = column_mapping_collisions(merged, _frame_columns(context.frame))
    if collisions:
        st.error(
            _tr(
                "The proposed names are not unique: {details}. Correct the highlighted proposal names before applying them.",
                details="; ".join(f"{target} ← {', '.join(sources)}" for target, sources in collisions.items()),
            )
        )
        return [], {"/mapping"}
    selected = [change_with_value(item.raw, merged)] if merged != dict(result.get("mapping") or {}) else []
    return selected, {"/mapping"}


def _render_value_mapping_assistance_review(
    context: "BlockEditorContext",
    result: Mapping[str, Any],
    decoded: list[Any],
    token: str,
) -> tuple[list[Any], set[str]]:
    """Render categorical-value advice as a readable mapping table."""

    item = change_by_path(decoded, "/mappings")
    if item is None or not isinstance(item.proposed, Mapping):
        return [], set()

    st.markdown(f"##### {_tr('Value normalisation suggestions')}")
    st.caption(
        _tr(
            "The original value, the currently configured result and the proposed replacement are shown separately. You may edit the replacement before applying it."
        )
    )
    if item.reason:
        st.info(item.reason)
    rows = value_mapping_review_rows(
        dict(result.get("mappings") or {}),
        item.proposed,
        reason=item.reason,
        confidence=item.confidence,
    )
    for row in rows:
        row["confidence_pct"] = round(float(row.pop("confidence", 0.0)) * 100.0)
        # Streamlit tables handle a homogeneous text proposal column more
        # predictably than mixed categorical/numeric values.  The pure merge
        # helper restores the provider value type where appropriate.
        row["proposed_mapped_value"] = compact_display(row.get("proposed_mapped_value"))
        row["current_mapped_value"] = compact_display(row.get("current_mapped_value"))
    edited = st.data_editor(
        rows,
        width='stretch',
        hide_index=True,
        num_rows="fixed",
        key=_key(context.key_prefix, f"ai_assistance.review.{token}.value_mapping"),
        column_config={
            "apply": st.column_config.CheckboxColumn(_tr("Apply")),
            "column": st.column_config.TextColumn(_tr("Column"), disabled=True),
            "source_value": st.column_config.TextColumn(_tr("Original value"), disabled=True),
            "current_mapped_value": st.column_config.TextColumn(_tr("Current mapped value"), disabled=True),
            "proposed_mapped_value": st.column_config.TextColumn(_tr("AI/local proposal"), required=True),
            "reason": st.column_config.TextColumn(_tr("Why"), disabled=True),
            "confidence_pct": st.column_config.NumberColumn(_tr("Confidence (%)"), disabled=True, min_value=0, max_value=100),
        },
        disabled=["column", "source_value", "current_mapped_value", "reason", "confidence_pct"],
    )
    edited_rows = _editor_rows(edited)
    merged = value_mappings_from_review_rows(
        dict(result.get("mappings") or {}),
        item.proposed,
        edited_rows,
    )
    selected = [change_with_value(item.raw, merged)] if merged != dict(result.get("mappings") or {}) else []
    return selected, {"/mappings"}


def _render_data_model_assistance_review(
    context: "BlockEditorContext",
    result: Mapping[str, Any],
    decoded: list[Any],
    token: str,
) -> tuple[list[Any], set[str]]:
    """Show type, role and nullable advice in one column-oriented matrix."""

    type_item = change_by_path(decoded, "/types")
    role_item = change_by_path(decoded, "/roles")
    nullable_item = change_by_path(decoded, "/nullable")
    if not any((type_item, role_item, nullable_item)):
        return [], set()

    st.markdown(f"##### {_tr('Column model suggestions')}")
    st.caption(
        _tr(
            "Each column can accept type, semantic-role and nullable suggestions independently. Uncheck only the cells you do not want to transfer."
        )
    )
    for item in (type_item, role_item, nullable_item):
        if item is not None and item.reason:
            st.caption(f"• {item.reason}")
    rows = data_model_review_rows(
        dict(result.get("types") or {}),
        dict(result.get("roles") or {}),
        dict(result.get("nullable") or {}),
        type_item.proposed if type_item and isinstance(type_item.proposed, Mapping) else {},
        role_item.proposed if role_item and isinstance(role_item.proposed, Mapping) else {},
        nullable_item.proposed if nullable_item and isinstance(nullable_item.proposed, Mapping) else {},
    )
    edited = st.data_editor(
        rows,
        width='stretch',
        hide_index=True,
        num_rows="fixed",
        key=_key(context.key_prefix, f"ai_assistance.review.{token}.data_model"),
        column_config={
            "column": st.column_config.TextColumn(_tr("Column"), disabled=True),
            "apply_type": st.column_config.CheckboxColumn(_tr("Use type")),
            "current_type": st.column_config.TextColumn(_tr("Current type"), disabled=True),
            "proposed_type": st.column_config.SelectboxColumn(_tr("Proposed type"), options=DTYPE_OPTIONS),
            "apply_role": st.column_config.CheckboxColumn(_tr("Use role")),
            "current_role": st.column_config.TextColumn(_tr("Current role"), disabled=True),
            "proposed_role": st.column_config.SelectboxColumn(_tr("Proposed role"), options=ROLE_OPTIONS),
            "apply_nullable": st.column_config.CheckboxColumn(_tr("Use nullable")),
            "current_nullable": st.column_config.CheckboxColumn(_tr("Current nullable"), disabled=True),
            "proposed_nullable": st.column_config.CheckboxColumn(_tr("Proposed nullable")),
        },
        disabled=["column", "current_type", "current_role", "current_nullable"],
    )
    merged_types, merged_roles, merged_nullable = data_model_values_from_review_rows(
        dict(result.get("types") or {}),
        dict(result.get("roles") or {}),
        dict(result.get("nullable") or {}),
        _editor_rows(edited),
    )
    selected: list[Any] = []
    if type_item is not None and merged_types != dict(result.get("types") or {}):
        selected.append(change_with_value(type_item.raw, merged_types))
    if role_item is not None and merged_roles != dict(result.get("roles") or {}):
        selected.append(change_with_value(role_item.raw, merged_roles))
    if nullable_item is not None and merged_nullable != dict(result.get("nullable") or {}):
        selected.append(change_with_value(nullable_item.raw, merged_nullable))
    return selected, {path for path in ("/types", "/roles", "/nullable") if change_by_path(decoded, path) is not None}


def _proposal_options(context: "BlockEditorContext", path: str, proposed: Any) -> list[Any]:
    leaf = str(path or "").rsplit("/", 1)[-1]
    if leaf in {"algorithm"}:
        return list(SUPPORTED_GROUPING_ALGORITHMS)
    if leaf in {"distance_metric", "metric"}:
        return list(SUPPORTED_DISTANCE_METRICS)
    if leaf == "scaler":
        return list(SUPPORTED_SCALERS)
    if leaf in {"categorical_encoder", "encoder"}:
        return list(SUPPORTED_CATEGORICAL_ENCODERS)
    if leaf == "strategy" and context.implementation == "matching":
        return ["similar", "complementary", "mixed"]
    if leaf == "format" and context.implementation == "export":
        return ["csv", "xlsx", "json", "jsonl", "parquet", "html", "txt"]
    if leaf == "format" and context.implementation == "data_source":
        return ["auto", "csv", "excel", "json", "jsonl", "parquet"]
    if leaf == "chart_type":
        return CHART_TYPES
    if leaf in {"feature_columns", "group_by", "columns"}:
        return _frame_columns(context.frame)
    if isinstance(proposed, str):
        return [proposed]
    return []


def _render_generic_assistance_change(
    context: "BlockEditorContext",
    item: Any,
    token: str,
) -> Any | None:
    """Render a non-specialised change without exposing JSON as the main UI."""

    path_token = hashlib.sha256(str(item.path).encode("utf-8")).hexdigest()[:10]
    label = _tr(friendly_field_label(context.implementation, item.path))
    with st.container(border=True):
        enabled = st.checkbox(
            _tr("Apply this suggestion"),
            value=True,
            key=_key(context.key_prefix, f"ai_assistance.review.{token}.{path_token}.apply"),
        )
        st.markdown(f"**{label}** · {_tr('confidence')} {item.confidence:.0%}")
        if item.reason:
            st.caption(item.reason)

        current_col, proposed_col = st.columns(2)
        current_col.caption(_tr("Current setting"))
        current_col.write(compact_display(item.current))
        proposed_col.caption(_tr("Proposed setting"))

        proposed = deepcopy(item.proposed)
        widget_key = _key(context.key_prefix, f"ai_assistance.review.{token}.{path_token}.value")
        options = _proposal_options(context, item.path, proposed)
        if isinstance(proposed, bool):
            proposed = proposed_col.checkbox(_tr("Enabled"), value=proposed, key=widget_key)
        elif isinstance(proposed, int) and not isinstance(proposed, bool):
            proposed = proposed_col.number_input(_tr("Proposed value"), value=int(proposed), step=1, key=widget_key)
        elif isinstance(proposed, float):
            proposed = proposed_col.number_input(_tr("Proposed value"), value=float(proposed), key=widget_key)
        elif isinstance(proposed, str):
            if len(options) > 1:
                proposed = proposed_col.selectbox(
                    _tr("Proposed value"),
                    options,
                    index=_index(options, proposed),
                    key=widget_key,
                )
            elif len(proposed) > 90 or "\n" in proposed:
                proposed = proposed_col.text_area(_tr("Proposed text"), value=proposed, height=100, key=widget_key)
            else:
                proposed = proposed_col.text_input(_tr("Proposed value"), value=proposed, key=widget_key)
        elif isinstance(proposed, list) and all(not isinstance(value, (Mapping, list, tuple)) for value in proposed):
            available = list(dict.fromkeys([*options, *[str(value) for value in proposed]]))
            if available:
                proposed = proposed_col.multiselect(
                    _tr("Proposed values"),
                    available,
                    default=[value for value in proposed if value in available],
                    key=widget_key,
                )
            else:
                proposed_col.write(" · ".join(compact_display(value) for value in proposed) or "—")
        else:
            proposed_col.dataframe(records_for_table(proposed), width='stretch', hide_index=True)
            st.caption(
                _tr(
                    "This structured proposal will be transferred to the normal block editor, where every parameter remains editable before Save parameters."
                )
            )

        with st.expander(_tr("Technical proposal details — optional"), expanded=False):
            st.caption(f"JSON Pointer: {item.path}")
            detail_current, detail_proposed = st.columns(2)
            detail_current.code(json.dumps(item.current, ensure_ascii=False, indent=2, default=str), language="json")
            detail_proposed.code(json.dumps(proposed, ensure_ascii=False, indent=2, default=str), language="json")

    return change_with_value(item.raw, proposed) if enabled else None


def _render_native_assistance_draft(
    context: "BlockEditorContext",
    result: Mapping[str, Any],
    plan: Any,
    token: str,
) -> list[Any]:
    """Render the AI/local proposal through the block's real native editor.

    The provider contract is JSON-Pointer based, but ordinary users review and
    edit a full semantic form: mappings are tables, grouping is the Grouping
    Studio, charts are chart cards, reports are the report designer, and so on.
    The draft lives under an isolated widget namespace and is never persisted
    until the surrounding Save parameters action is used.
    """

    try:
        proposed = apply_assistance_changes(
            context.implementation,
            result,
            list(plan.changes or []),
        )
    except Exception as exc:
        st.error(_tr("The complete proposed configuration is invalid: {error}", error=exc))
        _record_assistance_failure_once(
            context,
            phase="complete_proposal_validation",
            error=exc,
            token=token,
        )
        return []

    draft_key = _key(context.key_prefix, f"ai_assistance.review.{token}.native_draft")
    seed_key = _key(context.key_prefix, f"ai_assistance.review.{token}.native_seed")
    proposal_signature = config_signature(proposed)
    if st.session_state.get(seed_key) != proposal_signature or not isinstance(
        st.session_state.get(draft_key), Mapping
    ):
        st.session_state[draft_key] = deepcopy(proposed)
        st.session_state[seed_key] = proposal_signature

    st.markdown(f"##### {_tr('Editable proposal in the normal block editor')}")
    st.caption(
        _tr(
            "The fields below are the same user-friendly controls used for ordinary block editing. Correct any parameter here, then apply the edited draft to the main editor. Raw JSON is not required."
        )
    )

    proposal_prefix = f"{context.key_prefix}::ai_native::{token}"
    proposal_workspace = context.workspace_dir / "proposal_preview" / token
    try:
        proposal_workspace.mkdir(parents=True, exist_ok=True)
    except OSError:
        proposal_workspace = context.workspace_dir
    proposal_context = replace(
        context,
        config=deepcopy(dict(st.session_state[draft_key])),
        key_prefix=proposal_prefix,
        workspace_dir=proposal_workspace,
        ui_options={
            **deepcopy(dict(context.ui_options or {})),
            "assistance_preview": True,
            "report_type_pre_rendered": False,
        },
    )
    try:
        edited = editor_for(context.implementation).render_form(proposal_context)
        edited = validate_block_config(context.implementation, edited)
    except Exception as exc:
        st.error(_tr("The native proposal editor could not render this draft: {error}", error=exc))
        _record_assistance_failure_once(
            context,
            phase="native_proposal_editor",
            error=exc,
            token=token,
        )
        return []

    st.session_state[draft_key] = deepcopy(edited)
    changes = top_level_changes_from_draft(
        result,
        edited,
        reason="Reviewed and edited in the native block proposal editor.",
        confidence=1.0,
    )
    if changes:
        st.success(
            _tr(
                "The editable proposal currently changes {count} block setting group(s). Use Apply below to transfer this exact draft to the main editor.",
                count=len(changes),
            )
        )
    else:
        st.info(_tr("The editable proposal currently matches the saved configuration."))
    return changes


def _render_friendly_assistance_review(
    context: "BlockEditorContext",
    result: Mapping[str, Any],
    plan: Any,
) -> list[Any]:
    """Render a WYSIWYG proposal first and a per-change checklist second."""

    decoded = decode_proposal_changes(result, list(plan.changes or []))
    token = _proposal_review_token(plan)
    if not decoded:
        return []

    native_tab, checklist_tab = st.tabs(
        [
            _tr("Edit the complete proposal"),
            _tr("Review individual suggestions"),
        ]
    )

    with native_tab:
        native_changes = _render_native_assistance_draft(context, result, plan, token)

    with checklist_tab:
        selected: list[Any] = []
        handled: set[str] = set()

        if context.implementation == "column_mapping":
            items, paths = _render_column_mapping_assistance_review(context, result, decoded, token)
            selected.extend(items)
            handled.update(paths)
        elif context.implementation == "value_mapping":
            items, paths = _render_value_mapping_assistance_review(context, result, decoded, token)
            selected.extend(items)
            handled.update(paths)
        elif context.implementation == "data_model":
            items, paths = _render_data_model_assistance_review(context, result, decoded, token)
            selected.extend(items)
            handled.update(paths)

        for item in decoded:
            if item.path in handled:
                continue
            rendered = _render_generic_assistance_change(context, item, token)
            if rendered is not None:
                selected.append(rendered)

        with st.expander(_tr("Complete technical proposal JSON — expert use only"), expanded=False):
            st.json(plan.model_dump(mode="json"))

    apply_mode = st.radio(
        _tr("What should Apply transfer to the main editor?"),
        ["native", "selected"],
        index=0,
        format_func=lambda value: (
            _tr("The complete draft edited in the normal block editor")
            if value == "native"
            else _tr("Only the individually checked suggestions")
        ),
        horizontal=True,
        key=_key(context.key_prefix, f"ai_assistance.review.{token}.apply_mode"),
    )
    return native_changes if apply_mode == "native" else selected


def _ai_provider_widget_token(snapshot: Any) -> str:
    payload = "|".join(
        [
            str(getattr(snapshot, "env_path", "")),
            str(getattr(snapshot, "provider", "disabled")),
            str(getattr(snapshot, "model", "")),
            str(bool(getattr(snapshot, "openai_key_present", False))),
            str(getattr(snapshot, "openai_base_url", "")),
            str(getattr(snapshot, "ollama_host", "")),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:10]


def _render_inline_ai_provider_setup(
    context: "BlockEditorContext",
    *,
    effective_mode: str,
    diagnostic: Mapping[str, Any],
) -> None:
    """Expose the global provider where the user actually asks for AI.

    Credentials remain global and are never copied into a block definition or
    project JSON.  The compact setup writes the same application ``.env`` used
    by the full MML settings panel, so a provider configured in one block is
    immediately available to every AI-capable editor after the rerun.
    """

    try:
        snapshot = provider_snapshot(resolve_ai_env_path())
    except Exception as exc:
        st.error(_tr("The AI provider configuration could not be read: {error}", error=exc))
        return

    unavailable = not bool(diagnostic.get("available"))
    should_expand = effective_mode in {"ai_preferred", "ai_required"} and unavailable
    with st.expander(
        f"🔑 {_tr('AI provider configuration — global')}",
        expanded=should_expand,
    ):
        st.caption(
            _tr(
                "This configuration is shared by all blocks. API keys are stored only in the application .env file and are never written to a block, project or report."
            )
        )
        st.caption(_tr("Configuration file: {path}", path=str(snapshot.env_path)))
        if str(getattr(snapshot, "validation_detail", "") or "").strip():
            st.error(
                _tr(
                    "The stored AI transport configuration is invalid: {error}",
                    error=str(snapshot.validation_detail),
                )
            )
            st.caption(
                _tr(
                    "Re-enter the API key/identifier in this panel. Prompt text, column names and descriptions may contain Unicode; only credential values sent as HTTP headers must be ASCII."
                )
            )
            key_source = str(getattr(snapshot, "openai_key_source", "") or "")
            if key_source.startswith("process:"):
                st.warning(
                    _tr(
                        "The effective API key comes from process environment variable {name}. It has priority over the .env file; update or remove that variable before restarting the application.",
                        name=key_source.split(":", 1)[1],
                    )
                )

        process_provider = str(os.environ.get("MML_PROVIDER") or os.environ.get("AI_PROVIDER") or "").strip()
        if process_provider and process_provider.casefold() != str(snapshot.provider).casefold():
            st.warning(
                _tr(
                    "The process environment sets provider '{provider}' and has priority over the .env file. Remove or change that environment variable before relying on the saved value.",
                    provider=process_provider,
                )
            )

        if snapshot.provider == "disabled" and snapshot.openai_key_present:
            st.info(
                _tr(
                    "An OpenAI API key is already detected, but the provider is disabled. You can enable OpenAI without entering the key again."
                )
            )
            if st.button(
                _tr("Enable OpenAI using the detected key"),
                key=_key(context.key_prefix, "ai_provider.enable_detected_openai"),
                type="primary",
                width='stretch',
            ):
                try:
                    save_ai_provider_configuration(
                        provider="openai",
                        model=snapshot.model or "gpt-4.1-mini",
                        temperature=snapshot.temperature,
                        openai_base_url=snapshot.openai_base_url,
                        env_path=snapshot.env_path,
                    )
                    st.session_state[_key(context.key_prefix, "ai_provider.saved_notice")] = _tr(
                        "OpenAI was enabled. The editor will reload the provider configuration."
                    )
                    _safe_rerun()
                except Exception as exc:
                    st.error(_tr("The AI provider could not be enabled: {error}", error=exc))

        token = _ai_provider_widget_token(snapshot)
        providers = ["disabled", "openai", "ollama"]
        provider_labels = {
            "disabled": _tr("Disabled — use only deterministic local assistance"),
            "openai": _tr("OpenAI or OpenAI-compatible endpoint"),
            "ollama": _tr("Local Ollama"),
        }
        provider = st.selectbox(
            _tr("Provider"),
            providers,
            index=_index(providers, snapshot.provider if snapshot.provider in providers else "disabled"),
            format_func=lambda value: provider_labels[value],
            key=_key(context.key_prefix, f"ai_provider.provider.{token}"),
        )

        model = snapshot.model
        temperature = snapshot.temperature
        api_key = ""
        base_url = snapshot.openai_base_url
        ollama_host = snapshot.ollama_host
        if provider != "disabled":
            model = st.text_input(
                _tr("Model"),
                value=snapshot.model or ("gpt-4.1-mini" if provider == "openai" else "llama3.1"),
                key=_key(context.key_prefix, f"ai_provider.model.{token}"),
            )
            temperature = st.slider(
                _tr("Temperature"),
                min_value=0.0,
                max_value=2.0,
                value=float(snapshot.temperature),
                step=0.05,
                key=_key(context.key_prefix, f"ai_provider.temperature.{token}"),
                help=_tr("Models that reject temperature are retried automatically without this parameter."),
            )

        if provider == "openai":
            api_key = st.text_input(
                _tr("API key"),
                value="",
                type="password",
                placeholder=(
                    _tr("A key is already configured — leave blank to keep it")
                    if snapshot.openai_key_present
                    else "sk-..."
                ),
                key=_key(context.key_prefix, f"ai_provider.openai_key.{token}"),
            )
            base_url = st.text_input(
                _tr("Base URL"),
                value=snapshot.openai_base_url or "https://api.openai.com/v1",
                key=_key(context.key_prefix, f"ai_provider.base_url.{token}"),
            )
            st.caption(
                _tr("API key status: invalid — re-enter the key")
                if str(getattr(snapshot, "validation_detail", "") or "").strip()
                else (
                    _tr("API key status: configured")
                    if snapshot.openai_key_present
                    else _tr("API key status: missing")
                )
            )
        elif provider == "ollama":
            ollama_host = st.text_input(
                _tr("Ollama URL"),
                value=snapshot.ollama_host or "http://localhost:11434",
                key=_key(context.key_prefix, f"ai_provider.ollama_host.{token}"),
            )

        if st.button(
            _tr("Save and activate this provider"),
            key=_key(context.key_prefix, f"ai_provider.save.{token}"),
            type="primary",
            width='stretch',
        ):
            if provider != "disabled" and not str(model or "").strip():
                st.error(_tr("Enter a model name before enabling the provider."))
            elif provider == "openai" and not snapshot.openai_key_present and not str(api_key or "").strip():
                st.error(_tr("Enter an OpenAI API key or configure one in the process environment."))
            else:
                try:
                    saved = save_ai_provider_configuration(
                        provider=provider,
                        model=str(model or "").strip(),
                        temperature=float(temperature),
                        openai_api_key=str(api_key or "").strip(),
                        openai_base_url=str(base_url or "").strip(),
                        ollama_host=str(ollama_host or "").strip(),
                        env_path=snapshot.env_path,
                    )
                    st.session_state[_key(context.key_prefix, "ai_provider.saved_notice")] = _tr(
                        "AI provider settings were saved: {provider} / {model}.",
                        provider=saved.provider,
                        model=saved.model or "—",
                    )
                    _safe_rerun()
                except Exception as exc:
                    st.error(_tr("The AI provider settings could not be saved: {error}", error=exc))

        notice = st.session_state.pop(_key(context.key_prefix, "ai_provider.saved_notice"), None)
        if notice:
            st.success(str(notice))


def _render_ai_assistance_panel(context: "BlockEditorContext") -> dict[str, Any]:
    """Render the universal assistance policy inside one collapsible block.

    Every native editor receives this exact control through the shared
    ``AIAssistanceDecorator``.  The expander keeps ordinary forms compact while
    automatically reopening whenever a proposal or an applied draft needs the
    user's attention.
    """

    expanded = any(
        bool(st.session_state.get(_key(context.key_prefix, suffix)))
        for suffix in (
            "ai_assistance.plan",
            "ai_assistance.pending_config",
            "ai_assistance.pending_notice",
            "ai_assistance.applied_notice",
        )
    )
    configured_mode = resolved_mode(
        context.config,
        dict(context.ui_options.get("project_ai_policy") or {}),
    )
    if configured_mode in {"ai_preferred", "ai_required"}:
        try:
            from survey_studio.ai import AIService

            expanded = expanded or not AIService(context.workspace_dir).available
        except Exception:
            expanded = True
    with st.expander(
        f"🤖 {_tr('Assistance and AI settings')}",
        expanded=expanded,
    ):
        return _render_ai_assistance_panel_body(context)


def _render_ai_assistance_panel_body(context: "BlockEditorContext") -> dict[str, Any]:
    """Render the explicit AI/local/manual policy for one block."""

    # AIAssistanceDecorator renders the normal semantic editor first and passes
    # its complete live draft here.  Do not resolve pending state a second time
    # and do not fall back to persisted JSON: doing so was the historical cause
    # of Streamlit values being reordered, removed or restored unexpectedly.
    result = deepcopy(dict(context.config or {}))
    assistance = deepcopy(dict(result.get("ai_assistance") or {}))
    project_policy = deepcopy(dict(context.ui_options.get("project_ai_policy") or {}))

    st.markdown(f"#### {_tr('Assistance and AI')}")
    capabilities = CAPABILITIES.get(context.implementation, CAPABILITIES["passthrough"])
    st.caption(
        _tr(
            "This control is available for every native block. AI never changes the project silently: it proposes a reviewable configuration diff, and the normal Save parameters action remains required."
        )
    )
    st.caption(" · ".join(_tr(item) for item in capabilities))

    mode_options = list(AI_MODES)
    mode_widget_key = _key(context.key_prefix, "ai_assistance.mode")
    pending_mode_key = _key(context.key_prefix, "ai_assistance.pending_mode")
    pending_mode = st.session_state.pop(pending_mode_key, None)
    if pending_mode in mode_options:
        st.session_state[mode_widget_key] = pending_mode
    mode = st.selectbox(
        _tr("How should this block be assisted?"),
        mode_options,
        index=_index(mode_options, str(assistance.get("mode") or "inherit")),
        format_func=lambda value: _tr(MODE_LABELS[value]),
        key=mode_widget_key,
        help=_tr(
            "Manual never calls AI. Local uses deterministic rules. AI preferred falls back locally and records the reason. AI required does not hide provider failures."
        ),
    )
    assistance["mode"] = mode
    effective_mode = resolved_mode({"ai_assistance": assistance}, project_policy)
    st.session_state[_key(context.key_prefix, "ai_assistance.effective_mode")] = effective_mode

    scope_options = list(CONTEXT_SCOPES)
    scope_labels = {
        "schema_only": _tr("Schema only — names, types and missing-value flags"),
        "profile": _tr("Compact profile — schema, counts and top categories"),
        "sample_values": _tr("Profile plus five sample rows — explicit opt-in"),
    }
    scope = st.selectbox(
        _tr("Context available to the assistant"),
        scope_options,
        index=_index(scope_options, str(assistance.get("context_scope") or resolved_context_scope(result, project_policy))),
        format_func=lambda value: scope_labels[value],
        key=_key(context.key_prefix, "ai_assistance.context_scope"),
    )
    assistance["context_scope"] = scope
    if scope == "sample_values":
        st.warning(
            _tr(
                "Sample values may be sent to the configured provider. Do not use this option for personal, confidential or legally protected data unless the provider and processing basis are appropriate."
            )
        )
    else:
        st.caption(
            _tr(
                "By default the assistant receives a compact profile, not the complete raw dataset. API keys and secrets are never included."
            )
        )

    goal = st.text_area(
        _tr("What should the assistant help with?"),
        value=str(assistance.get("goal") or DEFAULT_GOALS.get(context.implementation, "")),
        key=_key(context.key_prefix, "ai_assistance.goal"),
        height=88,
        placeholder=_tr("Describe the decision, desired output and constraints."),
    )
    assistance["goal"] = goal

    runtime_supported = context.implementation in {"report"}
    if runtime_supported:
        assistance["allow_runtime_ai"] = st.checkbox(
            _tr("Allow this block to call AI during project execution"),
            value=bool(assistance.get("allow_runtime_ai", False)),
            key=_key(context.key_prefix, "ai_assistance.allow_runtime_ai"),
            help=_tr(
                "For Report this may generate narrative during Run project. The result and any local fallback are disclosed in the report."
            ),
        )
    else:
        assistance["allow_runtime_ai"] = False
        st.caption(
            _tr(
                "This block executes deterministically. AI/local assistance can design or validate its configuration, but does not replace the runtime algorithm."
            )
        )

    result["ai_assistance"] = assistance
    if context.implementation == "report":
        result["use_ai"] = bool(
            assistance.get("allow_runtime_ai")
            and effective_mode in {"ai_preferred", "ai_required"}
        )

    # Availability is diagnostic only; it never triggers a provider call.
    try:
        from survey_studio.ai import AIService

        service = AIService(context.workspace_dir)
        diagnostic = configuration_diagnostic(service.config)
    except Exception as exc:
        diagnostic = {
            "available": False,
            "provider": "disabled",
            "model": "",
            "reason_code": "initialisation_error",
            "detail": str(exc),
        }

    status_cols = st.columns(4)
    status_cols[0].metric(_tr("Effective mode"), _tr(MODE_LABELS.get(effective_mode, effective_mode)))
    status_cols[1].metric(_tr("AI provider"), str(diagnostic.get("provider") or "disabled"))
    status_cols[2].metric(_tr("Model"), str(diagnostic.get("model") or "—"))
    status_cols[3].metric(
        _tr("AI availability"),
        _tr("Available") if bool(diagnostic.get("available")) else _tr("Unavailable"),
    )
    if effective_mode in {"ai_preferred", "ai_required"} and not bool(diagnostic.get("available")):
        message = str(diagnostic.get("detail") or _tr("AI is not configured."))
        if effective_mode == "ai_required":
            st.error(message)
        else:
            st.warning(message)

    quick_cols = st.columns(2)
    if effective_mode != "local":
        if quick_cols[0].button(
            _tr("Use local assistance for this block"),
            key=_key(context.key_prefix, "ai_assistance.quick_local"),
            width='stretch',
        ):
            st.session_state[pending_mode_key] = "local"
            _safe_rerun()
    else:
        quick_cols[0].success(_tr("Local assistance is active."))

    if bool(diagnostic.get("available")):
        if effective_mode not in {"ai_preferred", "ai_required"}:
            if quick_cols[1].button(
                _tr("Use configured AI for this block"),
                key=_key(context.key_prefix, "ai_assistance.quick_ai"),
                type="primary",
                width='stretch',
            ):
                st.session_state[pending_mode_key] = "ai_preferred"
                _safe_rerun()
        else:
            quick_cols[1].success(_tr("Configured AI is selected."))
    else:
        quick_cols[1].info(_tr("Configure an AI provider below to use external AI."))

    _render_inline_ai_provider_setup(
        context,
        effective_mode=effective_mode,
        diagnostic=diagnostic,
    )

    pending_notice = st.session_state.pop(_key(context.key_prefix, "ai_assistance.pending_notice"), None)
    if pending_notice:
        st.warning(str(pending_notice))
    applied_notice = st.session_state.get(_key(context.key_prefix, "ai_assistance.applied_notice"))
    if isinstance(applied_notice, Mapping):
        st.success(
            _tr(
                "Applied {count} assistance change(s) to the editor draft from {source}. Review the normal fields and use Save parameters to persist them.",
                count=int(applied_notice.get("change_count") or 0),
                source=str(applied_notice.get("source") or "assistant").upper(),
            )
        )

    actions = st.columns([1.3, 1, 1])
    generate_clicked = actions[0].button(
        _tr("Generate a configuration proposal"),
        key=_key(context.key_prefix, "ai_assistance.generate"),
        type="primary" if effective_mode != "manual" else "secondary",
        width='stretch',
    )
    validate_clicked = actions[1].button(
        _tr("Validate current settings"),
        key=_key(context.key_prefix, "ai_assistance.validate"),
        width='stretch',
    )
    clear_clicked = actions[2].button(
        _tr("Clear proposal"),
        key=_key(context.key_prefix, "ai_assistance.clear"),
        width='stretch',
    )

    plan_key = _key(context.key_prefix, "ai_assistance.plan")
    if clear_clicked:
        st.session_state.pop(plan_key, None)
    if validate_clicked:
        try:
            validate_block_config(context.implementation, result)
            st.success(_tr("The current configuration satisfies the strict block contract."))
        except Exception as exc:
            st.error(_tr("The current configuration is invalid: {error}", error=exc))

    if generate_clicked:
        execution_mode = "local" if effective_mode == "manual" else effective_mode
        if effective_mode == "manual":
            st.info(
                _tr(
                    "Manual mode is active. This explicit request will generate one deterministic local proposal without calling an external AI provider. Choose AI preferred or AI required above to call AI."
                )
            )
        with st.spinner(_tr("Preparing an assistance proposal...")):
            execution = execute_assistance(
                implementation=context.implementation,
                config=result,
                frame=context.frame,
                frames=context.frames,
                workspace_dir=context.workspace_dir,
                mode=execution_mode,
                goal=goal,
                context_scope=scope,
            )
        persisted_config = deepcopy(
            dict(context.ui_options.get("_persisted_config") or {})
        )
        attempt_id = uuid4().hex
        outcome = (
            "ai_success" if execution.source == "ai"
            else "local_fallback" if execution.source == "local" and execution.requested_ai
            else "local_success" if execution.source == "local"
            else "manual" if execution.source == "manual"
            else "failed"
        )
        _record_assistance_attempt(
            context,
            phase="proposal_generation",
            source=execution.source,
            requested_ai=execution.requested_ai,
            provider=execution.provider,
            model=execution.model,
            outcome=outcome,
            error=execution.error,
            summary=execution.plan.summary,
            repairs=execution.repairs,
            attempt_id=attempt_id,
        )
        st.session_state[plan_key] = {
            "attempt_id": attempt_id,
            "plan": execution.plan.model_dump(mode="json"),
            "source": execution.source,
            "requested_ai": execution.requested_ai,
            "provider": execution.provider,
            "model": execution.model,
            "error": execution.error,
            "diagnostic": execution.diagnostic or {},
            "repairs": list(execution.repairs or []),
            "proposal_validated": bool(execution.proposal_validated),
            # The proposal was generated from the complete live editor draft.
            # A separate persisted signature only protects against a genuine
            # save/replacement by another action while the review is open.
            "draft_signature": config_signature(result),
            "persisted_signature": config_signature(persisted_config),
            "base_signature": config_signature(result),
        }

    stored = st.session_state.get(plan_key)
    if isinstance(stored, Mapping):
        from survey_studio.ai import StructuredBlockConfigPlan

        try:
            plan = StructuredBlockConfigPlan.model_validate(stored.get("plan") or {})
        except Exception as exc:
            st.warning(_tr("The stored assistance proposal is invalid: {error}", error=exc))
            _record_assistance_failure_once(
                context,
                phase="stored_proposal_validation",
                error=exc,
                token=str(stored.get("attempt_id") or config_signature(stored)),
            )
            plan = None
        if plan is not None:
            source = str(stored.get("source") or "none")
            source_label = {
                "ai": _tr("AI provider"),
                "local": _tr("Local deterministic assistant"),
                "manual": _tr("Manual"),
                "none": _tr("No result"),
            }.get(source, source)
            st.markdown(f"#### {_tr('Proposed changes')}")
            st.caption(f"{source_label} · {plan.summary}")
            if stored.get("error"):
                st.warning(
                    _tr(
                        "AI was requested but the proposal used another path: {error}",
                        error=str(stored.get("error")),
                    )
                )
            for warning in plan.warnings:
                st.warning(str(warning))
            for line in plan.explanation:
                st.info(str(line))

            persisted_config = deepcopy(
                dict(context.ui_options.get("_persisted_config") or {})
            )
            persisted_changed = bool(
                stored.get("persisted_signature")
                and str(stored.get("persisted_signature"))
                != config_signature(persisted_config)
            )
            draft_changed = bool(
                stored.get("draft_signature")
                and str(stored.get("draft_signature")) != config_signature(result)
            )
            if persisted_changed:
                st.error(
                    _tr(
                        "The block was saved or replaced after this proposal was generated. Discard it and generate a new proposal before applying changes."
                    )
                )
            elif draft_changed:
                st.info(
                    _tr(
                        "You changed normal editor fields after generating this proposal. Selected suggestions will be merged into the current draft; unrelated values will be preserved."
                    )
                )

            selected_changes = _render_friendly_assistance_review(context, result, plan)

            if plan.changes:
                apply_col, discard_col = st.columns([2, 1])
                if apply_col.button(
                    _tr("Apply selected suggestions to the editor draft"),
                    key=_key(context.key_prefix, "ai_assistance.apply"),
                    type="primary",
                    width='stretch',
                    disabled=(not selected_changes) or persisted_changed,
                ):
                    try:
                        applied = apply_assistance_changes(
                            context.implementation,
                            result,
                            selected_changes,
                        )
                        applied_assistance = deepcopy(dict(applied.get("ai_assistance") or assistance))
                        applied_assistance["last_source"] = source if source in {"none", "manual", "local", "ai"} else "local"
                        applied_assistance["last_provider"] = str(stored.get("provider") or "")
                        applied_assistance["last_model"] = str(stored.get("model") or "")
                        applied_assistance["last_error"] = str(stored.get("error") or "")
                        applied_assistance["disclosure"] = merge_usage_records(
                            applied_assistance.get("disclosure"),
                            [
                                usage_record(
                                    operation=f"{context.implementation} configuration assistance",
                                    requested=bool(stored.get("requested_ai")),
                                    source=source,
                                    provider=str(stored.get("provider") or ""),
                                    model=str(stored.get("model") or ""),
                                    error=str(stored.get("error") or ""),
                                    availability=dict(stored.get("diagnostic") or {}),
                                ).model_dump(mode="json")
                            ],
                        )
                        applied["ai_assistance"] = applied_assistance
                        pending_key = _key(context.key_prefix, "ai_assistance.pending_config")
                        persisted_config = deepcopy(
                            dict(context.ui_options.get("_persisted_config") or {})
                        )
                        envelope = pending_config_envelope(
                            persisted_config,
                            applied,
                            source=source,
                            operation=f"{context.implementation} configuration assistance",
                        )
                        st.session_state[pending_key] = envelope
                        st.session_state[_key(context.key_prefix, "ai_assistance.applied_notice")] = {
                            "source": source,
                            "change_count": len(selected_changes),
                            "draft_signature": config_signature(applied),
                        }
                        st.session_state.pop(plan_key, None)
                        st.success(
                            _tr(
                                "Suggestions were applied to the editor draft. Review the normal fields below and use Save parameters to persist them."
                            )
                        )
                        _safe_rerun()
                    except Exception as exc:
                        st.error(_tr("The selected suggestions could not be applied: {error}", error=exc))
                        _record_assistance_attempt(
                            context,
                            phase="proposal_apply",
                            source=source,
                            requested_ai=bool(stored.get("requested_ai")),
                            provider=str(stored.get("provider") or ""),
                            model=str(stored.get("model") or ""),
                            outcome="failed",
                            error=str(exc),
                            summary=plan.summary,
                            repairs=list(stored.get("repairs") or []),
                        )
                if discard_col.button(
                    _tr("Discard proposal"),
                    key=_key(context.key_prefix, "ai_assistance.discard"),
                    width='stretch',
                ):
                    st.session_state.pop(plan_key, None)
                    _safe_rerun()
            else:
                st.caption(_tr("The assistant did not propose any safe configuration change."))

    with st.expander(_tr("AI/local assistance history for this block"), expanded=False):
        persisted_records = list(assistance.get("disclosure") or [])
        session_records = list(st.session_state.get(_key(context.key_prefix, "ai_assistance.attempt_history")) or [])
        durable_records = _read_assistance_attempts(context)
        attempts_by_id: dict[str, dict[str, Any]] = {}
        for item in [*durable_records, *session_records]:
            if isinstance(item, Mapping):
                identifier = str(item.get("attempt_id") or config_signature(item))
                attempts_by_id[identifier] = dict(item)
        if attempts_by_id:
            st.markdown(f"##### {_tr('Generation, validation and Apply attempts')}")
            st.dataframe(list(attempts_by_id.values())[-100:], width='stretch', hide_index=True)
        if persisted_records:
            st.markdown(f"##### {_tr('Applied and saved AI disclosure')}")
            st.dataframe(persisted_records, width='stretch', hide_index=True)
        if not attempts_by_id and not persisted_records:
            st.caption(_tr("No assistance attempt has been recorded yet."))

    return result


@dataclass(slots=True)
class BlockEditorContext:
    """Runtime context shared by all specialised block editors.

    The context is deliberately UI-only.  It contains preview datasets and a
    short workspace path, but it never mutates a definition or project on its
    own.  Every concrete block editor inherits from :class:`BaseBlockEditor`
    and owns the form appropriate for that block's semantics.
    """

    implementation: str
    config: dict[str, Any]
    key_prefix: str
    frame: pd.DataFrame | None
    frames: dict[str, pd.DataFrame]
    workspace_dir: Path
    ui_options: dict[str, Any] = field(default_factory=dict)


class BaseBlockEditor(ABC):
    """Common abstraction for one semantic block editor.

    The concrete class describes the block semantics.  Rendering is delegated
    through a Bridge to its specialised editor implementation. Mature
    Ankieterm algorithms are called as ordinary services, never through an old
    application panel. Decorators supply the shared input contract, typed-input
    guard, configuration isolation and panel-level exception boundary.
    """

    implementation = "passthrough"
    minimum_datasets = 0
    context_slots = 0
    show_primary_preview = False

    def __init__(self) -> None:
        implementor = MethodEditorImplementor(
            renderer=self.render_form,
            component_name=self.__class__.__name__,
        )
        pipeline = RequiredInputsDecorator(
            implementor,
            is_ready=self.is_ready,
            on_missing=self._missing_inputs,
        )
        pipeline = InputContractDecorator(pipeline, render_contract=self.render_input_contract)
        pipeline = AIAssistanceDecorator(
            pipeline,
            render_assistance=_render_ai_assistance_panel,
            # Only the semantic business form is mounted under a configuration
            # generation.  This prevents stale Streamlit widget values from
            # replacing an applied proposal without deleting unrelated state.
            clone_context=lambda context, config: replace(
                context,
                config=config,
                key_prefix=_semantic_editor_prefix(context.key_prefix, config),
            ),
            prepare_config=lambda context: _assistance_pending_config(
                context, deepcopy(dict(context.config or {}))
            ),
            # The assistance panel keeps the stable root prefix and receives
            # the complete live draft returned by the semantic editor.
            clone_assistance_context=lambda context, config: replace(
                context, config=config
            ),
            create_assistance_slot=lambda: st.container(),
        )
        pipeline = ConfigIsolationDecorator(
            pipeline,
            clone_context=lambda context, config: replace(context, config=config),
            get_config=lambda context: context.config,
        )
        pipeline = ErrorBoundaryDecorator(
            pipeline,
            get_config=lambda context: context.config,
            on_error=self._render_error,
        )
        self.bridge = BlockEditorBridge(pipeline)

    @property
    def component_name(self) -> str:
        return self.bridge.component_name

    def is_ready(self, context: BlockEditorContext) -> bool:
        return len(context.frames) >= int(self.minimum_datasets)

    def render_input_contract(self, context: BlockEditorContext) -> None:
        """Show the exact inputs used by this editor before any form fields.

        Missing preview data must never turn the editor into a read-only card.
        Reusable definitions and project instances can be configured before a
        dataset exists; only value discovery, validation and previews depend on
        materialised inputs.
        """

        if not context.frames:
            if self.context_slots:
                st.warning(
                    _tr(
                        "No compatible preview input is selected. You can still edit and save the block parameters below; "
                        "data-driven choices, validation and previews will become available after an input is connected."
                    )
                )
            return
        rows: list[dict[str, Any]] = []
        for fallback_name, frame in context.frames.items():
            attrs = dict(getattr(frame, "attrs", {}) or {})
            rows.append(
                {
                    _tr("Input"): attrs.get("ankieterm_input_port") or fallback_name,
                    _tr("Data source"): attrs.get("ankieterm_source_label") or fallback_name,
                    _tr("Source ID"): attrs.get("ankieterm_source_id") or "—",
                    _tr("Origin"): attrs.get("ankieterm_source_kind") or "dataset",
                    _tr("Rows"): len(frame),
                    _tr("Columns"): len(frame.columns),
                }
            )
        st.markdown(f"#### {_tr('Input data')}")
        st.dataframe(rows, width='stretch', hide_index=True)
        if self.show_primary_preview and isinstance(context.frame, pd.DataFrame):
            render_preview_dataset(context.frame, title="Input data preview")

    def _missing_inputs(self, context: BlockEditorContext) -> dict[str, Any]:
        missing = max(0, int(self.minimum_datasets) - len(context.frames))
        st.info(
            _tr(
                "Configuration-only mode: {missing} of {required} compatible input dataset(s) are still missing. "
                "Parameters remain editable and can be saved now; connect an input to enable value lists, validation, testing and previews.",
                required=self.minimum_datasets,
                missing=missing,
            )
        )
        return self.render_without_inputs(context)

    def render_without_inputs(self, context: BlockEditorContext) -> dict[str, Any]:
        """Render parameters when input artifacts are not materialised yet.

        Most specialised forms already derive their rows from the saved
        configuration and therefore work with ``frame=None``. Editors that
        fundamentally discover values or keys from data override this method
        with a dedicated manual/configuration-only form.
        """

        return self.render_form(context)

    @staticmethod
    def _render_error(context: BlockEditorContext, exc: Exception, component_name: str) -> None:
        st.error(
            _tr(
                "The {component} editor could not be rendered. Your saved configuration was not changed.",
                component=component_name,
            )
        )
        st.exception(exc)

    def render(self, context: BlockEditorContext) -> dict[str, Any]:
        return self.bridge.render(context)

    @abstractmethod
    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        raise NotImplementedError


_EDITOR_REGISTRY: dict[str, BaseBlockEditor] = {}


def register_block_editor(implementation: str):
    """Register exactly one dedicated editor for a built-in implementation."""

    key = str(implementation or "").strip().casefold()
    if not key:
        raise ValueError("Block editor implementation cannot be empty.")

    def decorator(editor_class: type[BaseBlockEditor]) -> type[BaseBlockEditor]:
        if not issubclass(editor_class, BaseBlockEditor):
            raise TypeError("Registered block editors must inherit BaseBlockEditor.")
        if key in _EDITOR_REGISTRY:
            raise ValueError(f"A block editor is already registered for {key!r}.")
        editor_class.implementation = key
        _EDITOR_REGISTRY[key] = editor_class()
        return editor_class

    return decorator


@register_block_editor("data_source")
class DataSourceBlockEditor(BaseBlockEditor):
    implementation = "data_source"

    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        return _data_source_editor(context.config, context.key_prefix, context.frame, context.workspace_dir)


@register_block_editor("data_model")
class DataModelBlockEditor(BaseBlockEditor):
    implementation = "data_model"
    minimum_datasets = 1
    context_slots = 1
    show_primary_preview = True

    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        return _data_model_editor(context.config, context.key_prefix, context.frame)


@register_block_editor("column_mapping")
class ColumnMappingBlockEditor(BaseBlockEditor):
    implementation = "column_mapping"
    minimum_datasets = 1
    context_slots = 1
    show_primary_preview = True

    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        return _column_mapping_editor(context.config, context.key_prefix, context.frame)

    def render_without_inputs(self, context: BlockEditorContext) -> dict[str, Any]:
        return _column_mapping_editor(context.config, context.key_prefix, None)


@register_block_editor("value_mapping")
class ValueMappingBlockEditor(BaseBlockEditor):
    implementation = "value_mapping"
    minimum_datasets = 1
    context_slots = 1

    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        return _value_mapping_editor(context.config, context.key_prefix, context.frame)

    def render_without_inputs(self, context: BlockEditorContext) -> dict[str, Any]:
        return _value_mapping_editor_without_frame(context.config, context.key_prefix)


@register_block_editor("transform")
class TransformBlockEditor(BaseBlockEditor):
    implementation = "transform"
    minimum_datasets = 1
    context_slots = 1
    show_primary_preview = True

    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        return _transform_editor(context.config, context.key_prefix, context.frame)


@register_block_editor("filter")
class FilterBlockEditor(BaseBlockEditor):
    implementation = "filter"
    minimum_datasets = 1
    context_slots = 1

    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        return _filter_editor(context.config, context.key_prefix, context.frame, context.workspace_dir)

    def render_without_inputs(self, context: BlockEditorContext) -> dict[str, Any]:
        return _filter_editor_without_frame(context.config, context.key_prefix)


@register_block_editor("aggregation")
class AggregationBlockEditor(BaseBlockEditor):
    implementation = "aggregation"
    minimum_datasets = 1
    context_slots = 1
    show_primary_preview = True

    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        return _aggregation_editor(context.config, context.key_prefix, context.frame)


@register_block_editor("join")
class JoinBlockEditor(BaseBlockEditor):
    implementation = "join"
    minimum_datasets = 2
    context_slots = 2

    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        return _join_editor(context.config, context.key_prefix, context.frames)

    def render_without_inputs(self, context: BlockEditorContext) -> dict[str, Any]:
        return _join_editor_without_frames(context.config, context.key_prefix)


@register_block_editor("form_schema")
class FormSchemaBlockEditor(BaseBlockEditor):
    implementation = "form_schema"

    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        return _form_schema_editor(context.config, context.key_prefix, context.workspace_dir)


@register_block_editor("form_rules")
class FormRulesBlockEditor(BaseBlockEditor):
    implementation = "form_rules"

    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        return _form_rules_editor(context.config, context.key_prefix)


@register_block_editor("form_publisher")
class FormPublisherBlockEditor(BaseBlockEditor):
    implementation = "form_publisher"

    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        return _publisher_editor(context.config, context.key_prefix)


@register_block_editor("response_collector")
class ResponseCollectorBlockEditor(BaseBlockEditor):
    implementation = "response_collector"

    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        return _collector_editor(context.config, context.key_prefix)


@register_block_editor("response_adapter")
class ResponseAdapterBlockEditor(BaseBlockEditor):
    implementation = "response_adapter"

    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        return _response_adapter_editor(context.config, context.key_prefix)


@register_block_editor("preliminary_assessment")
class PreliminaryAssessmentBlockEditor(BaseBlockEditor):
    implementation = "preliminary_assessment"
    minimum_datasets = 1
    context_slots = 1
    show_primary_preview = True

    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        return _preliminary_assessment_editor(context.config, context.key_prefix, context.frame)


@register_block_editor("grouping")
class GroupingBlockEditor(BaseBlockEditor):
    implementation = "grouping"
    minimum_datasets = 1
    context_slots = 1
    show_primary_preview = True

    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        return _grouping_editor(context.config, context.key_prefix, context.frame)


@register_block_editor("matching")
class MatchingBlockEditor(BaseBlockEditor):
    implementation = "matching"
    minimum_datasets = 1
    context_slots = 2
    show_primary_preview = True

    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        return _matching_editor(context.config, context.key_prefix, context.frame, context.frames)


@register_block_editor("chart")
class ChartBlockEditor(BaseBlockEditor):
    implementation = "chart"
    minimum_datasets = 1
    context_slots = 1
    show_primary_preview = True

    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        return _chart_editor(context.config, context.key_prefix, context.frame, context.workspace_dir)


@register_block_editor("report")
class ReportBlockEditor(BaseBlockEditor):
    implementation = "report"
    context_slots = 1
    show_primary_preview = True

    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        project_id = str(context.ui_options.get("project_id") or "")
        instance_id = str(context.ui_options.get("instance_id") or "")
        shared_ref = (
            shared_primary_dataset_ref(
                project_id,
                instance_id,
                str(context.config.get("primary_dataset_ref") or ""),
            )
            if project_id and instance_id
            else str(context.config.get("primary_dataset_ref") or "")
        )
        _selected_ref, selected_frame, _descriptors = select_primary_frame(
            context.frames,
            context.config,
            shared_ref=shared_ref,
        )
        if isinstance(selected_frame, pd.DataFrame):
            # The same frame is then visible to the specialised report form and
            # to the generic AI assistance decorator rendered afterwards.
            context.frame = selected_frame
        return _report_editor(
            context.config,
            context.key_prefix,
            context.frame,
            context.workspace_dir,
            report_type_pre_rendered=bool(context.ui_options.get("report_type_pre_rendered", False)),
            frames=context.frames,
            ui_options=context.ui_options,
        )


@register_block_editor("export")
class ExportBlockEditor(BaseBlockEditor):
    implementation = "export"
    context_slots = 1

    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        return _export_editor(context.config, context.key_prefix)


@register_block_editor("passthrough")
class PassthroughBlockEditor(BaseBlockEditor):
    implementation = "passthrough"
    context_slots = 1

    def render_form(self, context: BlockEditorContext) -> dict[str, Any]:
        return _passthrough_editor(context.config, context.key_prefix)



def editor_for(implementation: str) -> BaseBlockEditor:
    """Return the specialised editor registered for one implementation."""

    return _EDITOR_REGISTRY.get(str(implementation or "").strip().casefold(), _EDITOR_REGISTRY["passthrough"])


def editor_requirements(implementation: str) -> dict[str, int]:
    editor = editor_for(implementation)
    return {
        "minimum_datasets": int(editor.minimum_datasets),
        "context_slots": int(editor.context_slots),
    }


def editor_metadata(implementation: str) -> dict[str, str]:
    """Describe the concrete editor without exposing its internal state."""

    editor = editor_for(implementation)
    return {
        "implementation": editor.implementation,
        "editor_class": editor.__class__.__name__,
        "architecture": "native-specialised",
        "component": editor.component_name,
    }


def _short_workspace(workspace_dir: str | Path | None, implementation: str, key_prefix: str) -> Path:
    """Create a stable short editor workspace that stays below Windows MAX_PATH.

    The business identity remains in the SHA-256 token while the physical path
    stays intentionally short and separate from project state. This prevents
    Windows path-length failures without embedding widget keys in directories.
    """

    requested = Path(workspace_dir or ".").expanduser()
    root = _application_root(requested)
    token = hashlib.sha256(f"{implementation}|{key_prefix}|{requested}".encode("utf-8")).hexdigest()[:16]
    safe_impl = re.sub(r"[^A-Za-z0-9_.-]+", "_", implementation)[:24] or "editor"
    primary = root / ".editor_workspaces" / f"{safe_impl}_{token}"
    try:
        primary.mkdir(parents=True, exist_ok=True)
        return primary
    except OSError:
        fallback = Path(tempfile.gettempdir()) / "ankieterm_editors" / f"{safe_impl}_{token}"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def render_friendly_config_editor(
    implementation: str,
    config: Mapping[str, Any] | None,
    *,
    key_prefix: str,
    frame: pd.DataFrame | None = None,
    frames: Mapping[str, pd.DataFrame] | None = None,
    workspace_dir: str | Path | None = None,
    ui_options: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Render the specialised, class-based editor for one block implementation."""

    implementation = str(implementation or "passthrough").strip().casefold()
    result = deepcopy(dict(config or {}))
    frame_map = _normalise_frame_map(frame, frames)
    primary = frame if isinstance(frame, pd.DataFrame) else next(iter(frame_map.values()), None)
    if isinstance(primary, pd.DataFrame) and not frame_map:
        frame_map["dataset"] = primary
    workspace = _short_workspace(workspace_dir, implementation, key_prefix)
    editor_options = deepcopy(dict(ui_options or {}))
    # The persisted source of truth is kept separate from the live widget
    # draft.  It is used only to detect a real save/revision while an AI
    # proposal is being reviewed.
    editor_options["_persisted_config"] = deepcopy(result)
    context = BlockEditorContext(
        implementation=implementation,
        config=result,
        key_prefix=key_prefix,
        frame=primary,
        frames=frame_map,
        workspace_dir=workspace,
        ui_options=editor_options,
    )
    editor = editor_for(implementation)
    rendered = editor.render(context)
    try:
        return validate_block_config(implementation, rendered)
    except Exception as exc:
        # Validation belongs to the same panel boundary as rendering. A strict
        # contract/editor mismatch must never take down the whole Block Library.
        editor._render_error(context, exc, f"{editor.component_name} configuration contract")
        try:
            return validate_block_config(implementation, result)
        except Exception:
            return deepcopy(result)

def advanced_json_editor(
    value: Mapping[str, Any] | list[Any],
    *,
    key_prefix: str,
    label: str = "Advanced JSON",
    height: int = 360,
) -> Any:
    """Explicit expert-only JSON editor with validation and no silent writes."""

    state_key = _key(key_prefix, "advanced_json.text")
    signature_key = _key(key_prefix, "advanced_json.signature")
    signature = _json_hash(value)
    if state_key not in st.session_state or st.session_state.get(signature_key) != signature:
        st.session_state[state_key] = json.dumps(value, ensure_ascii=False, indent=2, default=str)
        st.session_state[signature_key] = signature
    text = st.text_area(_tr(label), key=state_key, height=height)
    try:
        parsed = json.loads(text)
        st.caption(_tr("JSON is valid. Use the explicit Apply button in this tab to replace the friendly form values."))
        return parsed
    except Exception as exc:
        st.error(_tr("Invalid JSON: {error}", error=exc))
        return None


__all__ = [
    "BaseBlockEditor",
    "BlockEditorContext",
    "DataSourceBlockEditor",
    "DataModelBlockEditor",
    "ColumnMappingBlockEditor",
    "ValueMappingBlockEditor",
    "TransformBlockEditor",
    "FilterBlockEditor",
    "AggregationBlockEditor",
    "JoinBlockEditor",
    "FormSchemaBlockEditor",
    "FormRulesBlockEditor",
    "FormPublisherBlockEditor",
    "ResponseCollectorBlockEditor",
    "ResponseAdapterBlockEditor",
    "PreliminaryAssessmentBlockEditor",
    "GroupingBlockEditor",
    "MatchingBlockEditor",
    "ChartBlockEditor",
    "ReportBlockEditor",
    "ExportBlockEditor",
    "PassthroughBlockEditor",
    "advanced_json_editor",
    "editor_for",
    "editor_metadata",
    "editor_requirements",
    "ports_editor",
    "render_friendly_config_editor",
    "register_block_editor",
    "render_preview_dataset",
    "reset_editor_state",
]
