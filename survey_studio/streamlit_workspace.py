from __future__ import annotations

import json
from collections import Counter
from copy import deepcopy
from pathlib import Path
from typing import Any
from uuid import uuid4

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from core.i18n import _tr
from core.telemetry import emit, operation, set_object_status
from survey_studio.domain import (
    ChartSpec,
    ChartType,
    EvaluatorProfile,
    Question,
    QuestionType,
    ReportSection,
    ReportSpec,
    ReportTemplate,
    ReportTextBlock,
    ReportTextContent,
    Survey,
    SurveyStatus,
    UserProfile,
)
from survey_studio.profiling import ProfilingService
from survey_studio.report_design import (
    adapt_chart_specs,
    adapt_selection_definition,
    adapt_text_content,
    analyze_template_compatibility,
    apply_template_value_mappings,
    capture_report_template,
    content_from_narrative,
    narrative_from_content,
    split_lines,
)
from survey_studio.report_themes import REPORT_THEME_KEYS, get_report_theme, report_theme_catalog
from survey_studio.storage import safe_id, utc_now
from survey_studio.studio import SurveyAnalyticsStudio
from survey_studio.survey_columns import ColumnNameStyle
from survey_studio.survey_designer import (
    CHOICE_QUESTION_TYPES,
    NUMERIC_QUESTION_TYPES,
    QUESTION_TEMPLATES,
    SurveyDesignIssue,
    new_question_row,
    normalize_question_rows,
    options_to_text,
    question_rows_frame,
    questions_to_rows,
    rows_to_questions,
    survey_structure_signature,
    validate_question_rows,
)
from survey_studio.survey_test_data import SurveyTestDataOptions, TestDataProfile
from survey_studio.surveys import SurveyValidationError
from ui.panels.base_panel import BasePanel


_CHART_TYPE_LABELS = {
    ChartType.BAR.value: "Bar chart",
    ChartType.HORIZONTAL_BAR.value: "Horizontal bar chart",
    ChartType.LINE.value: "Line chart",
    ChartType.AREA.value: "Area chart",
    ChartType.SCATTER.value: "Scatter plot",
    ChartType.HISTOGRAM.value: "Histogram",
    ChartType.BOX.value: "Box plot",
    ChartType.PIE.value: "Pie chart",
    ChartType.HEATMAP.value: "Heatmap",
}
_AGGREGATION_LABELS = {
    "count": "Count",
    "sum": "Sum",
    "mean": "Average",
    "median": "Median",
    "min": "Minimum",
    "max": "Maximum",
    "none": "None",
}
_ORIENTATION_LABELS = {"v": "Vertical", "h": "Horizontal"}
_BLOCK_STYLE_LABELS = {
    "plain": "Plain",
    "callout": "Callout",
    "warning": "Warning",
    "quote": "Quote",
}


def _choice_label(value: Any, labels: dict[str, str]) -> str:
    raw = str(value or "")
    return _tr(labels.get(raw, raw))


def _choice_value(value: Any, labels: dict[str, str]) -> str:
    rendered = str(value or "").strip()
    if rendered in labels:
        return rendered
    for raw, source in labels.items():
        if rendered in {source, _tr(source)}:
            return raw
    return rendered


@st.cache_data(show_spinner=False, max_entries=24)
def _cached_dataset(analysis_dir: str, dataset_id: str, fingerprint: str) -> pd.DataFrame:
    del fingerprint
    return SurveyAnalyticsStudio(analysis_dir).datasets.load(dataset_id)


class SurveyStudioWorkspace(BasePanel):
    """Integrated Streamlit workspace for surveys, analytics and reporting."""

    key = "projects"
    _QUESTION_TYPES = {
        QuestionType.TEXT.value: "Short text",
        QuestionType.TEXTAREA.value: "Long text",
        QuestionType.NUMBER.value: "Number",
        QuestionType.SINGLE_CHOICE.value: "Single choice",
        QuestionType.MULTIPLE_CHOICE.value: "Multiple choice",
        QuestionType.BOOLEAN.value: "Yes / no",
        QuestionType.DATE.value: "Date",
        QuestionType.RATING.value: "Rating",
    }

    def __init__(self, state, instance_id: str | None = None) -> None:
        super().__init__(state=state, instance_id=instance_id)

    def _analysis_candidates(self) -> list[Path]:
        root = Path(str(self.state.get("projects_root", "Projects") or "Projects")).expanduser().resolve()
        if not root.exists():
            return []
        candidates: set[Path] = set()
        for marker in root.rglob("meta.json"):
            candidates.add(marker.parent.resolve())
        for workflow in root.rglob(".workflow"):
            if workflow.is_dir():
                candidates.add(workflow.parent.resolve())
        return sorted(candidates, key=lambda path: str(path).casefold())

    def _resolve_analysis(self) -> str | None:
        active = self.state.get("workflow.active_analysis", None)
        if active and Path(str(active)).exists():
            return str(Path(str(active)).resolve())
        candidates = self._analysis_candidates()
        if len(candidates) == 1:
            active = str(candidates[0])
            self.state.set("workflow.active_analysis", active)
            return active
        return None

    @staticmethod
    def _hash(value: str) -> str:
        import hashlib

        return hashlib.sha1(value.encode("utf-8")).hexdigest()[:10]

    @staticmethod
    def _frame_fingerprint(frame: pd.DataFrame) -> str:
        import hashlib

        sample = frame.head(2000)
        try:
            values = pd.util.hash_pandas_object(sample, index=True).values.tobytes()
        except Exception:
            values = sample.astype(str).to_csv(index=True).encode("utf-8")
        metadata = json.dumps(
            {
                "rows": len(frame),
                "columns": [str(column) for column in frame.columns],
                "dtypes": [str(dtype) for dtype in frame.dtypes],
            },
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
        return hashlib.sha256(metadata + values).hexdigest()

    def _k(self, analysis_dir: str, suffix: str) -> str:
        return f"projects.analytics.{self._hash(analysis_dir)}.{suffix}"

    def _analysis_picker(self, active: str | None) -> str | None:
        candidates = self._analysis_candidates()
        if active and Path(active) not in candidates and Path(active).exists():
            candidates.append(Path(active))
        if not candidates:
            st.warning(_tr("No analysis was found. Create one in the Projects tree."))
            return None
        try:
            current_dir = Path.cwd()
        except FileNotFoundError:
            current_dir = Path(__file__).resolve().parents[1]
        labels = {
            str(path): str(path.relative_to(current_dir)) if current_dir in path.parents else str(path)
            for path in candidates
        }
        current = active if active in labels else str(candidates[0])
        selected = st.selectbox(
            _tr("Active analysis"),
            options=list(labels),
            index=list(labels).index(current),
            format_func=lambda value: labels[value],
            key=f"{self._instance_id}.analysis_picker",
        )
        if selected != active:
            self.state.set("workflow.active_analysis", selected)
            self.state.set("workflow.active_step", None)
        return selected

    def _studio(self, analysis_dir: str) -> SurveyAnalyticsStudio:
        return SurveyAnalyticsStudio(analysis_dir)

    def _profile(
        self, studio: SurveyAnalyticsStudio, frame: pd.DataFrame, dataset_id: str, *, force: bool = False
    ) -> dict[str, Any]:
        view_fingerprint = studio.datasets.view_fingerprint(dataset_id)
        frame_fingerprint = self._frame_fingerprint(frame)
        key = self._k(
            str(studio.analysis_dir),
            f"profile.{dataset_id}.{view_fingerprint[:12]}.{frame_fingerprint[:12]}",
        )
        if force or key not in st.session_state:
            with operation(
                "profiling.generate",
                object_type="dataset",
                object_id=dataset_id,
                source="studio.profiling",
                started_message="Generating a dataset profile.",
                success_message="The dataset profile was generated.",
                failure_message="Could not generate the dataset profile",
                tag="profiling",
                metadata={"rows": len(frame), "columns": len(frame.columns), "force": force},
            ) as span:
                profile = studio.profiling.profile(frame, dataset_id=dataset_id)
                studio.profiling.save(profile)
                span.add(
                    quality_score=profile.get("overview", {}).get("quality_score"),
                    warning_count=len(profile.get("warnings") or []),
                )
                st.session_state[key] = profile
        return st.session_state[key]

    def _dataset_picker(
        self, studio: SurveyAnalyticsStudio, *, key_suffix: str
    ) -> tuple[str | None, pd.DataFrame | None, dict[str, Any] | None]:
        all_metadata = studio.datasets.list_metadata()
        metadata = [
            item for item in all_metadata if studio.datasets.is_analytical_metadata(item)
        ]
        if not metadata:
            metadata = all_metadata
        if not metadata:
            st.info(_tr("No datasets are available. Add a source or collect the first survey responses."))
            return (None, None, None)
        by_id = {str(item["dataset_id"]): item for item in metadata}
        ids = list(by_id)
        names = {
            dataset_id: str(item.get("display_name") or studio.datasets.display_name(item))
            for dataset_id, item in by_id.items()
        }
        duplicate_names = Counter(names.values())

        def visible_label(dataset_id: str) -> str:
            name = names[dataset_id]
            if duplicate_names[name] <= 1:
                return name
            kind = str(by_id[dataset_id].get("display_kind") or studio.datasets.display_kind(by_id[dataset_id]))
            return f"{name} · {kind}"

        preferred = studio.datasets.active_dataset_id()
        default_index = ids.index(preferred) if preferred in ids else 0
        dataset_id = st.selectbox(
            _tr("Dataset"),
            options=ids,
            index=default_index,
            format_func=visible_label,
            key=self._k(str(studio.analysis_dir), f"dataset_picker.{key_suffix}"),
        )
        studio.datasets.registry.set_active(dataset_id)
        meta = dict(by_id[dataset_id])
        fingerprint = studio.datasets.view_fingerprint(dataset_id)
        meta["_view_fingerprint"] = fingerprint
        try:
            frame = _cached_dataset(str(studio.analysis_dir), dataset_id, fingerprint)
            cached_mapping = frame.attrs.get("survey_studio_mapping_report", {})
            mapping_summary = (
                dict(cached_mapping)
                if isinstance(cached_mapping, dict) and cached_mapping
                else studio.datasets.last_mapping_report(dataset_id) or studio.datasets.mapping_summary(dataset_id)
            )
            meta["mapping_summary"] = mapping_summary
            st.session_state[self._k(str(studio.analysis_dir), f"dataset.mapping_summary.{dataset_id}")] = (
                mapping_summary
            )
            meta["raw_columns"] = list(mapping_summary.get("raw_columns") or meta.get("columns") or [])
            meta["columns"] = [str(column) for column in frame.columns]
            meta["columns_count"] = len(frame.columns)
            meta["dtypes"] = {str(column): str(dtype) for column, dtype in frame.dtypes.items()}
            meta["logical_view"] = True
        except Exception as exc:
            emit(
                "dataset.load.failed",
                message=f"Could not load dataset: {exc}",
                level="ERROR",
                source="studio.datasets",
                object_type="dataset",
                object_id=dataset_id,
                tag="dataset-load",
                payload={"display_name": names.get(dataset_id), "error_type": exc.__class__.__name__},
            )
            st.error(_tr("Could not load dataset: {error}", error=exc))
            return (dataset_id, None, meta)
        mapping_summary = meta.get("mapping_summary") if isinstance(meta.get("mapping_summary"), dict) else {}
        schema_name = str(mapping_summary.get("schema_mapping_name") or "").strip()
        values_name = str(mapping_summary.get("value_mapping_name") or "").strip()
        if schema_name or values_name:
            active_parts = []
            if schema_name:
                if mapping_summary.get("schema_mapping_automatic"):
                    active_parts.append(_tr("column names: survey question labels (automatic)"))
                else:
                    active_parts.append(_tr("column names: {name}", name=schema_name))
            if values_name:
                active_parts.append(_tr("values: {name}", name=values_name))
            st.caption(_tr("Active project mappings: {mappings}", mappings=" · ".join(active_parts)))
        mapping_warnings = list(mapping_summary.get("warnings") or [])
        if mapping_warnings:
            with st.expander(_tr("Mapping and source compatibility"), expanded=False):
                for warning in mapping_warnings:
                    message = str(warning.get("message") if isinstance(warning, dict) else warning)
                    severity = str(warning.get("severity") if isinstance(warning, dict) else "warning")
                    if severity == "info":
                        st.info(message)
                    else:
                        st.warning(message)
        set_object_status(
            object_type="dataset",
            object_id=dataset_id,
            level="WARNING" if mapping_warnings else "SUCCESS",
            message=(
                "Dataset loaded with mapping compatibility warnings."
                if mapping_warnings
                else "Dataset loaded and ready for analysis."
            ),
            source="studio.datasets",
            tag="dataset-ready",
            extra={
                "display_name": names.get(dataset_id),
                "rows": len(frame),
                "columns": len(frame.columns),
                "schema_mapping_id": mapping_summary.get("schema_mapping_id"),
                "value_mapping_id": mapping_summary.get("value_mapping_id"),
                "mapping_warning_count": len(mapping_warnings),
            },
        )
        return (dataset_id, frame, meta)

    @staticmethod
    def _column_labels(metadata: dict[str, Any] | None, columns: list[str]) -> dict[str, str]:
        metadata = metadata or {}
        output: dict[str, str] = {}
        mapping_summary = metadata.get("mapping_summary")
        if isinstance(mapping_summary, dict):
            mapped_labels = mapping_summary.get("column_labels")
            if isinstance(mapped_labels, dict):
                for column in columns:
                    if mapped_labels.get(column):
                        output[column] = str(mapped_labels[column])
        question_labels = metadata.get("question_labels")
        if not isinstance(question_labels, dict):
            return output
        aliases = (mapping_summary or {}).get("column_aliases") if isinstance(mapping_summary, dict) else {}
        for raw_column, label in question_labels.items():
            effective = str((aliases or {}).get(raw_column) or raw_column)
            if effective in columns and effective not in output:
                output[effective] = str(label)
        for column in columns:
            if column in question_labels and column not in output:
                output[column] = str(question_labels[column])
                continue
            prefix, separator, suffix = column.partition("__")
            if separator and prefix in question_labels and column not in output:
                output[column] = f"{question_labels[prefix]} — {suffix.replace('_', ' ')}"
        return output

    def _current_user(self, studio: SurveyAnalyticsStudio) -> UserProfile:
        user_id = str(st.session_state.get(self._k(str(studio.analysis_dir), "user_id"), "default") or "default")
        return studio.repository.get_user(user_id) or studio.repository.save_user(UserProfile(user_id=user_id))

    def _render_dashboard(self, studio: SurveyAnalyticsStudio) -> None:
        surveys = studio.repository.list_surveys()
        datasets = studio.datasets.list_metadata()
        reports = studio.repository.list_reports(limit=100)
        responses = studio.repository.response_count()
        c1, c2, c3, c4 = st.columns(4)
        c1.metric(_tr("Surveys"), len(surveys))
        c2.metric(_tr("Responses"), responses)
        c3.metric(_tr("Datasets"), len(datasets))
        c4.metric(_tr("Reports"), len(reports))
        st.subheader(_tr("Project status"))
        left, right = st.columns([1.25, 1])
        with left:
            if datasets:
                rows = [
                    {
                        _tr("Dataset"): item.get("display_name") or studio.datasets.display_name(item),
                        "ID": item.get("dataset_id"),
                        _tr("Type"): item.get("display_kind") or studio.datasets.display_kind(item),
                        _tr("Rows"): item.get("row_count")
                        or item.get("rows_preview")
                        or item.get("preview_meta", {}).get("rows_preview"),
                        _tr("Columns"): item.get("columns_count") or len(item.get("columns") or []),
                        "Status": item.get("status"),
                    }
                    for item in datasets
                ]
                st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
            else:
                st.info(_tr("The project does not have any datasets yet."))
        with right:
            st.markdown(_tr("**Integrations**"))
            st.write(_tr("✅ Safe SQL (local, read-only)"))
            st.write(_tr("✅ Visual and nested filters"))
            st.write(_tr("✅ HTML / DOCX / XLSX / ZIP reports"))
            st.write(_tr("✅ Per-user templates"))
            st.write(
                _tr("✅ AI and speech")
                if studio.ai.available
                else _tr("⚪ AI and speech — configure an API key or Ollama")
            )
            if st.button(_tr("Repair portable paths"), key=self._k(str(studio.analysis_dir), "repair_paths")):
                with operation(
                    "dataset.repair_paths",
                    object_type="analysis",
                    object_id=studio.analysis_dir.name,
                    source="studio.datasets",
                    started_message="Checking and repairing portable dataset paths.",
                    success_message="Portable dataset paths were checked.",
                    failure_message="Could not repair portable dataset paths",
                    tag="dataset-paths",
                ) as span:
                    repaired = studio.datasets.repair_portable_paths()
                    span.add(repaired_count=len(repaired))
                if repaired:
                    st.success(_tr("Repaired {count} paths.", count=len(repaired)))
                    _cached_dataset.clear()
                else:
                    st.info(_tr("No paths requiring repair were found."))
        if surveys:
            st.subheader(_tr("Survey activity"))
            survey_rows = [
                {
                    _tr("Survey"): survey.title,
                    "Status": survey.status,
                    _tr("Questions"): len(survey.questions),
                    _tr("Responses"): studio.repository.response_count(survey.survey_id),
                    _tr("Last updated"): survey.updated_at,
                }
                for survey in surveys
            ]
            st.dataframe(pd.DataFrame(survey_rows), width="stretch", hide_index=True)

    @staticmethod
    def _questions_to_rows(survey: Survey) -> list[dict[str, Any]]:
        return questions_to_rows(survey.questions)

    @staticmethod
    def _rows_to_questions(rows: pd.DataFrame | list[dict[str, Any]]) -> list[Question]:
        return rows_to_questions(rows)

    def _survey_editor_keys(self, studio: SurveyAnalyticsStudio) -> dict[str, str]:
        analysis = str(studio.analysis_dir)
        return {
            "selection": self._k(analysis, "survey.editor.selection"),
            "pending": self._k(analysis, "survey.editor.pending_selection"),
            "revision": self._k(analysis, "survey.editor.selector_revision"),
            "selector_base": self._k(analysis, "survey.editor.selector"),
            "legacy_selector": self._k(analysis, "survey.editor.selected"),
            "loaded": self._k(analysis, "survey.editor.loaded"),
            "rows": self._k(analysis, "survey.editor.rows"),
            "builder_revision": self._k(analysis, "survey.editor.builder_revision"),
            "bulk_revision": self._k(analysis, "survey.editor.bulk_revision"),
            "mode": self._k(analysis, "survey.editor.mode"),
            "previous_mode": self._k(analysis, "survey.editor.previous_mode"),
            "flash": self._k(analysis, "survey.editor.flash"),
            "metadata_revision": self._k(analysis, "survey.editor.metadata_revision"),
            "generation_pending": self._k(analysis, "survey.generator.pending"),
            "generation_goal": self._k(analysis, "survey.generator.goal"),
            "generation_mode": self._k(analysis, "survey.generator.mode"),
            "generation_form": self._k(analysis, "survey.generator.form"),
        }

    def _consume_survey_selection(self, studio: SurveyAnalyticsStudio, valid_ids: set[str]) -> tuple[str, str]:
        """Apply queued selection before the selectbox is instantiated.

        Streamlit forbids mutating a widget key after that widget has been
        rendered.  The editor therefore keeps a canonical non-widget value and
        uses a revisioned selectbox key only for presentation.
        """

        keys = self._survey_editor_keys(studio)
        state = st.session_state
        if keys["selection"] not in state and keys["legacy_selector"] in state:
            legacy = str(state.get(keys["legacy_selector"]) or "")
            state[keys["selection"]] = legacy if legacy in valid_ids else ""
        if keys["pending"] in state:
            pending = str(state.pop(keys["pending"]) or "")
            state[keys["selection"]] = pending if pending in valid_ids else ""
            state.pop(keys["loaded"], None)
            state.pop(keys["rows"], None)
        selected = str(state.get(keys["selection"], "") or "")
        if selected not in valid_ids:
            selected = ""
            state[keys["selection"]] = ""
        revision = int(state.get(keys["revision"], 0) or 0)
        return selected, f"{keys['selector_base']}.{revision}"

    def _queue_survey_selection(self, studio: SurveyAnalyticsStudio, survey_id: str | None) -> None:
        keys = self._survey_editor_keys(studio)
        st.session_state[keys["pending"]] = str(survey_id or "")
        st.session_state[keys["revision"]] = int(st.session_state.get(keys["revision"], 0) or 0) + 1

    @staticmethod
    def _survey_status_label(status: str) -> str:
        return {
            SurveyStatus.DRAFT.value: "Draft",
            SurveyStatus.PUBLISHED.value: "Published",
            SurveyStatus.ARCHIVED.value: "Archived",
        }.get(str(status), str(status))

    def _bump_survey_editor_views(self, keys: dict[str, str], *views: str) -> None:
        targets = views or ("builder", "bulk", "metadata")
        mapping = {
            "builder": "builder_revision",
            "bulk": "bulk_revision",
            "metadata": "metadata_revision",
        }
        for view in targets:
            key_name = mapping.get(view)
            if not key_name:
                continue
            state_key = keys[key_name]
            st.session_state[state_key] = int(st.session_state.get(state_key, 0) or 0) + 1

    def _set_survey_flash(self, keys: dict[str, str], level: str, message: str) -> None:
        st.session_state[keys["flash"]] = {"level": level, "message": message}

    def _render_survey_flash(self, keys: dict[str, str]) -> None:
        payload = st.session_state.pop(keys["flash"], None)
        if not isinstance(payload, dict):
            return
        message = _tr(str(payload.get("message") or ""))
        level = str(payload.get("level") or "info").casefold()
        if level == "success":
            st.success(message)
        elif level == "warning":
            st.warning(message)
        elif level == "error":
            st.error(message)
        else:
            st.info(message)

    def _render_survey_storage_info(
        self,
        studio: SurveyAnalyticsStudio,
        survey: Survey | None = None,
        *,
        expanded: bool = False,
    ) -> None:
        """Explain the authoritative and derived storage locations in the UI."""

        manifest = studio.surveys.storage_manifest(survey.survey_id if survey else None)
        st.caption(
            _tr(
                "Survey definitions and responses are stored inside the current analysis. The analytical response dataset is a rebuildable copy used by Data Modeler, Profiling, Filters, Charts and Reports."
            )
        )
        if survey is None:
            st.info(
                _tr(
                    "Authoritative survey storage: {database}. Create or select a survey to see the exact analytical response dataset path.",
                    database=manifest["database_path"],
                )
            )
        else:
            st.info(
                _tr(
                    "Authoritative survey storage: {database}. Analytical response copy: {dataset}.",
                    database=manifest["database_path"],
                    dataset=manifest["analytical_dataset_path"],
                )
            )
        with st.expander(_tr("Where survey data are stored"), expanded=expanded):
            st.markdown(_tr("**Authoritative survey database**"))
            st.code(str(manifest["database_path"]), language=None)
            st.caption(
                _tr(
                    "Survey definitions are stored in the `surveys` table (`definition_json`). Submitted answers are stored in the `responses` table (`answers_json`)."
                )
            )
            if survey is None:
                st.info(
                    _tr(
                        "Choose or create a survey to see its exact analytical dataset and metadata paths."
                    )
                )
                return

            st.markdown(_tr("**Analytical response dataset**"))
            st.code(str(manifest["analytical_dataset_path"]), language=None)
            st.caption(
                _tr(
                    "This compressed CSV contains one row per submitted response. Question IDs are stable physical keys; analytical screens use saved analytical names or, when no names are saved, the question wording."
                )
            )
            details = pd.DataFrame(
                [
                    {
                        _tr("Element"): _tr("Dataset ID"),
                        _tr("Location / value"): manifest["dataset_id"],
                    },
                    {
                        _tr("Element"): _tr("Dataset metadata"),
                        _tr("Location / value"): manifest["dataset_metadata_path"],
                    },
                    {
                        _tr("Element"): _tr("Source metadata"),
                        _tr("Location / value"): manifest["source_metadata_path"],
                    },
                    {
                        _tr("Element"): _tr("Saved survey CSV exports"),
                        _tr("Location / value"): manifest["survey_exports_path"],
                    },
                ]
            )
            st.dataframe(details, width="stretch", hide_index=True)
            st.warning(
                _tr(
                    "The survey-definition JSON export contains the questionnaire structure, author and lifecycle metadata. It is not a table of respondent answers and should not be selected as the response source in Data Modeler."
                )
            )
            st.info(
                _tr(
                    "For a complete backup, copy the whole analysis directory. At minimum preserve the SQLite database, `.workflow/studio/data`, `.workflow/datasets` and `.workflow/sources`."
                )
            )

    def _localized_question_template(self, template_key: str, *, order: int) -> dict[str, Any]:
        source = deepcopy(QUESTION_TEMPLATES.get(template_key) or QUESTION_TEMPLATES["text"])
        for field in ("label", "help_text"):
            value = str(source.get(field) or "").strip()
            if value:
                source[field] = _tr(value)
        options = str(source.get("options") or "").strip()
        if options:
            source["options"] = " | ".join(_tr(part.strip()) for part in options.split("|") if part.strip())
        return new_question_row(
            str(source.get("question_type") or QuestionType.TEXT.value),
            order=order,
            template=source,
        )

    def _append_question_template(
        self,
        keys: dict[str, str],
        template_key: str,
    ) -> None:
        rows = normalize_question_rows(st.session_state.get(keys["rows"], []))
        rows.append(self._localized_question_template(template_key, order=len(rows)))
        st.session_state[keys["rows"]] = normalize_question_rows(rows)
        self._bump_survey_editor_views(keys, "bulk")
        self._set_survey_flash(keys, "success", "A new question was added to the draft.")

    def _process_pending_survey_generation(
        self,
        studio: SurveyAnalyticsStudio,
        user: UserProfile,
        *,
        keys: dict[str, str],
    ) -> None:
        """Execute a queued survey-generation request before rendering its form.

        The request is intentionally queued by ``st.form_submit_button`` and
        consumed on the next rerun.  This separates the browser click from the
        potentially long AI call and avoids the old failure mode where a text
        area had not yet committed its value while the button was still
        disabled.  The pending payload contains only the request text in
        session memory; telemetry receives its length, never the raw prompt.
        """

        payload = st.session_state.pop(keys["generation_pending"], None)
        if not isinstance(payload, dict):
            return

        goal = str(payload.get("goal") or "").strip()
        generation_mode = str(payload.get("mode") or "new").strip().lower()
        target_survey_id = str(payload.get("survey_id") or "").strip()
        request_id = str(payload.get("request_id") or f"survey-generation-{uuid4().hex[:12]}")

        if not goal:
            self._set_survey_flash(keys, "warning", "Describe the survey before generating a draft.")
            st.rerun()

        target_survey = (
            studio.repository.get_survey(target_survey_id)
            if generation_mode == "append" and target_survey_id
            else None
        )
        if generation_mode == "append" and target_survey is None:
            generation_mode = "new"

        fallback_error = ""
        generation_source = "local"
        success_message = "A survey draft was generated."
        try:
            with st.spinner(_tr("Generating survey draft...")):
                with operation(
                    "survey.generate_from_natural_language",
                    object_type="survey" if target_survey else "analysis",
                    object_id=target_survey.survey_id if target_survey else studio.analysis_dir.name,
                    source="survey.designer",
                    started_message="Generating a survey draft from natural language.",
                    success_message="A survey draft was generated from natural language.",
                    failure_message="Could not generate the survey draft",
                    tag="survey-ai",
                    metadata={
                        "owner_id": user.user_id,
                        "request_id": request_id,
                        "request_length": len(goal),
                        "provider": studio.ai.config.provider,
                        "model": studio.ai.config.model,
                        "ai_available": studio.ai.available,
                        "mode": generation_mode,
                    },
                ) as span:
                    try:
                        plan = studio.ai.draft_survey(goal, owner_context=user.preferences)
                        generation_source = "ai" if studio.ai.available else "local"
                    except Exception as exc:
                        # Generating a usable draft is more important than making
                        # the whole designer depend on one provider call. Keep the
                        # provider failure visible and create the deterministic
                        # local starter survey as an explicit fallback.
                        fallback_error = str(exc)
                        plan = studio.ai.heuristic_survey(goal)
                        generation_source = "local_fallback"
                        emit(
                            "survey.generate.fallback",
                            message="AI survey generation failed; a local draft was created.",
                            level="WARNING",
                            source="survey.designer",
                            object_type="ai_request",
                            object_id=request_id,
                            tag="survey-ai-fallback",
                            payload={
                                "provider": studio.ai.config.provider,
                                "model": studio.ai.config.model,
                                "request_length": len(goal),
                                "error_type": type(exc).__name__,
                            },
                        )

                    if generation_mode == "append" and target_survey is not None:
                        rows = normalize_question_rows(st.session_state.get(keys["rows"], []))
                        for question in plan.questions:
                            rows.append(
                                new_question_row(
                                    str(question.question_type),
                                    order=len(rows),
                                    template=question.model_dump(mode="json"),
                                )
                            )
                        st.session_state[keys["rows"]] = normalize_question_rows(rows)
                        self._bump_survey_editor_views(keys, "builder", "bulk")
                        span.add(
                            question_count=len(plan.questions),
                            generation_mode="append",
                            generation_source=generation_source,
                        )
                        success_message = (
                            "Generated questions were appended to the current draft. Review and save them."
                        )
                    else:
                        draft = studio.surveys.create_survey(
                            title=plan.title,
                            owner_id=user.user_id,
                            description=plan.description,
                            consent_text=plan.consent_text,
                            questions=plan.questions,
                        )
                        span.add(
                            survey_id=draft.survey_id,
                            question_count=len(draft.questions),
                            generation_mode="new",
                            generation_source=generation_source,
                        )
                        self._queue_survey_selection(studio, draft.survey_id)
                        success_message = plan.explanation or "A survey draft was generated."
        except Exception:
            # The operation context has already stored the full, masked error in
            # Events and Status.  Keep the panel alive and show an actionable,
            # static message instead of failing the whole workspace render.
            self._set_survey_flash(
                keys,
                "error",
                "Could not generate the survey draft. See Events and Status for diagnostic details.",
            )
            st.rerun()

        # The form has not been instantiated in this rerun, so its text value
        # can be cleared safely without triggering Streamlit's widget-state
        # mutation exception.
        st.session_state.pop(keys["generation_goal"], None)
        if fallback_error:
            self._set_survey_flash(
                keys,
                "warning",
                "AI generation failed, so a local survey draft was created. Review it before saving.",
            )
        else:
            self._set_survey_flash(keys, "success", success_message)
        st.rerun()

    def _render_survey_creation_tools(
        self,
        studio: SurveyAnalyticsStudio,
        user: UserProfile,
        *,
        selected_survey: Survey | None,
        keys: dict[str, str],
    ) -> None:
        analysis_id = studio.analysis_dir.name
        self._process_pending_survey_generation(studio, user, keys=keys)
        with st.expander(_tr("Create, generate or import a survey"), expanded=selected_survey is None):
            st.markdown(_tr("#### Blank or demonstration survey"))
            st.caption(
                _tr(
                    "A blank survey can be saved without questions. Add the first question later in the guided builder or bulk table."
                )
            )
            if st.button(
                _tr("Create a blank survey"),
                type="primary",
                width="stretch",
                key=self._k(str(studio.analysis_dir), "survey.create.blank"),
            ):
                with operation(
                    "survey.create",
                    object_type="analysis",
                    object_id=analysis_id,
                    source="survey.designer",
                    started_message="Creating a new survey draft.",
                    success_message="A new survey draft was created.",
                    failure_message="Could not create a survey draft",
                    tag="survey-create",
                    metadata={"owner_id": user.user_id, "mode": "blank"},
                ) as span:
                    draft = studio.surveys.create_survey(title=_tr("New survey"), owner_id=user.user_id)
                    span.add(survey_id=draft.survey_id, question_count=0)
                self._queue_survey_selection(studio, draft.survey_id)
                self._set_survey_flash(keys, "success", "A blank survey was created. You can now add questions.")
                st.rerun()

            if st.button(
                _tr("Create a demonstration survey"),
                width="stretch",
                key=self._k(str(studio.analysis_dir), "survey.create.demo"),
            ):
                with operation(
                    "survey.create_demo",
                    object_type="analysis",
                    object_id=analysis_id,
                    source="survey.designer",
                    started_message="Creating a demonstration survey.",
                    success_message="The demonstration survey was created.",
                    failure_message="Could not create the demonstration survey",
                    tag="survey-demo",
                    metadata={"owner_id": user.user_id},
                ) as span:
                    draft = studio.surveys.create_demo_survey(owner_id=user.user_id)
                    span.add(survey_id=draft.survey_id, question_count=len(draft.questions))
                self._queue_survey_selection(studio, draft.survey_id)
                self._set_survey_flash(keys, "success", "The demonstration survey was created.")
                st.rerun()

            st.divider()
            st.markdown(_tr("#### Generate from a description"))
            generation_modes = ["new"] + (["append"] if selected_survey is not None else [])
            if str(st.session_state.get(keys["generation_mode"], "new")) not in generation_modes:
                st.session_state[keys["generation_mode"]] = "new"
            with st.form(keys["generation_form"], clear_on_submit=False):
                goal = st.text_area(
                    _tr("Research goal"),
                    placeholder=_tr(
                        "For example: measure employee satisfaction, workload, manager support and intention to leave."
                    ),
                    key=keys["generation_goal"],
                )
                generation_mode = st.radio(
                    _tr("Generation mode"),
                    options=generation_modes,
                    format_func=lambda value: _tr(
                        "Create a new survey"
                        if value == "new"
                        else "Append generated questions to the current draft"
                    ),
                    key=keys["generation_mode"],
                )
                submitted = st.form_submit_button(
                    _tr("Generate draft"),
                    type="primary",
                    width="stretch",
                )

            if submitted:
                normalized_goal = str(goal or "").strip()
                if not normalized_goal:
                    st.warning(_tr("Describe the survey before generating a draft."))
                else:
                    st.session_state[keys["generation_pending"]] = {
                        "request_id": f"survey-generation-{uuid4().hex[:12]}",
                        "goal": normalized_goal,
                        "mode": generation_mode,
                        "survey_id": selected_survey.survey_id if selected_survey is not None else "",
                    }
                    st.rerun()

            st.divider()
            st.markdown(_tr("#### Import JSON"))
            st.caption(_tr("Import a previously exported Survey JSON file as a new draft."))
            uploaded = st.file_uploader(
                _tr("Survey JSON file"),
                type=["json"],
                key=self._k(str(studio.analysis_dir), "survey.import.file"),
            )
            if st.button(
                _tr("Import as a new survey"),
                disabled=uploaded is None,
                width="stretch",
                key=self._k(str(studio.analysis_dir), "survey.import.run"),
            ):
                try:
                    raw = json.loads(uploaded.getvalue().decode("utf-8-sig"))
                    payload = raw.get("survey", raw) if isinstance(raw, dict) else raw
                    imported = Survey.model_validate(payload)
                    imported.survey_id = f"survey_{uuid4().hex[:12]}"
                    imported.owner_id = user.user_id
                    imported.status = SurveyStatus.DRAFT
                    imported.created_at = utc_now()
                    imported.updated_at = utc_now()
                    imported.title = f"{imported.title} — {_tr('imported')}"
                    with operation(
                        "survey.import",
                        object_type="analysis",
                        object_id=analysis_id,
                        source="survey.designer",
                        started_message="Importing a survey definition.",
                        success_message="The survey definition was imported.",
                        failure_message="Could not import the survey definition",
                        tag="survey-import",
                        metadata={"owner_id": user.user_id, "question_count": len(imported.questions)},
                    ):
                        studio.repository.save_survey(imported)
                        studio.surveys.materialize_responses(imported.survey_id, set_active=False)
                        _cached_dataset.clear()
                    self._queue_survey_selection(studio, imported.survey_id)
                    self._set_survey_flash(keys, "success", "The survey was imported as a new draft.")
                    st.rerun()
                except Exception as exc:
                    st.error(_tr("Could not import survey JSON: {error}", error=exc))

    def _render_question_add_bar(
        self,
        studio: SurveyAnalyticsStudio,
        survey: Survey,
        keys: dict[str, str],
    ) -> None:
        rows = normalize_question_rows(st.session_state.get(keys["rows"], []))
        with st.container(border=True):
            st.markdown(_tr("#### Add a question"))
            st.caption(
                _tr(
                    "Choose a basic type or a ready-made question. The new question is added to the end of the draft and can be edited immediately."
                )
            )
            template_keys = list(QUESTION_TEMPLATES)
            c1, c2 = st.columns([3, 1])
            template_key = c1.selectbox(
                _tr("Question type or template"),
                options=template_keys,
                format_func=lambda value: _tr(str(QUESTION_TEMPLATES[value]["name"])),
                key=self._k(str(studio.analysis_dir), f"survey.question_template.{survey.survey_id}"),
            )
            button_label = "Add the first question" if not rows else "Add question"
            if c2.button(
                _tr(button_label),
                type="primary" if not rows else "secondary",
                width="stretch",
                key=self._k(str(studio.analysis_dir), f"survey.add_question.{survey.survey_id}"),
            ):
                self._append_question_template(keys, template_key)
                st.rerun()

    def _render_guided_question_builder(
        self,
        studio: SurveyAnalyticsStudio,
        survey: Survey,
        keys: dict[str, str],
    ) -> None:
        rows = normalize_question_rows(st.session_state.get(keys["rows"], []))
        if not rows:
            st.info(
                _tr(
                    "This survey is empty. Use ‘Add the first question’ above, or switch to the bulk table and add a row."
                )
            )
            return

        revision = int(st.session_state.get(keys["builder_revision"], 0) or 0)
        updated_rows = deepcopy(rows)
        for index, row in enumerate(rows):
            question_id = str(row["question_id"])
            base = self._k(
                str(studio.analysis_dir),
                f"survey.question.{survey.survey_id}.{question_id}.{revision}",
            )
            with st.container(border=True):
                header, controls = st.columns([3, 2])
                label_preview = str(row.get("label") or "").strip() or _tr("Untitled question")
                header.markdown(f"**{index + 1}. {label_preview}**")
                header.caption(
                    f"{_tr(self._QUESTION_TYPES.get(str(row['question_type']), str(row['question_type'])))} · "
                    f"{_tr('Required') if row['required'] else _tr('Optional')} · "
                    f"{_tr('Active') if row['active'] else _tr('Inactive')}"
                )
                move_up, move_down, duplicate, remove = controls.columns(4)
                if move_up.button(
                    "↑",
                    disabled=index == 0,
                    help=_tr("Move question up"),
                    key=f"{base}.move_up",
                ):
                    rows[index - 1], rows[index] = rows[index], rows[index - 1]
                    st.session_state[keys["rows"]] = normalize_question_rows(rows)
                    self._bump_survey_editor_views(keys, "bulk")
                    st.rerun()
                if move_down.button(
                    "↓",
                    disabled=index >= len(rows) - 1,
                    help=_tr("Move question down"),
                    key=f"{base}.move_down",
                ):
                    rows[index + 1], rows[index] = rows[index], rows[index + 1]
                    st.session_state[keys["rows"]] = normalize_question_rows(rows)
                    self._bump_survey_editor_views(keys, "bulk")
                    st.rerun()
                if duplicate.button(
                    "⧉",
                    help=_tr("Duplicate question"),
                    key=f"{base}.duplicate",
                ):
                    copied = deepcopy(row)
                    copied["question_id"] = f"q_{uuid4().hex[:10]}"
                    if copied.get("label"):
                        copied["label"] = f"{copied['label']} — {_tr('copy')}"
                    rows.insert(index + 1, copied)
                    st.session_state[keys["rows"]] = normalize_question_rows(rows)
                    self._bump_survey_editor_views(keys, "bulk")
                    self._set_survey_flash(keys, "success", "The question was duplicated.")
                    st.rerun()
                if remove.button(
                    "✕",
                    help=_tr("Remove question from the draft"),
                    key=f"{base}.remove",
                ):
                    rows.pop(index)
                    st.session_state[keys["rows"]] = normalize_question_rows(rows)
                    self._bump_survey_editor_views(keys, "bulk")
                    self._set_survey_flash(
                        keys,
                        "warning",
                        "The question was removed from the draft. Save the survey to make the removal permanent.",
                    )
                    st.rerun()

                first, second = st.columns([2, 1])
                label = first.text_input(
                    _tr("Question text"),
                    value=str(row.get("label") or ""),
                    placeholder=_tr("Enter the wording seen by the respondent"),
                    key=f"{base}.label",
                )
                qtype_options = list(self._QUESTION_TYPES)
                qtype = second.selectbox(
                    _tr("Question type"),
                    options=qtype_options,
                    index=qtype_options.index(str(row["question_type"])),
                    format_func=lambda value: _tr(self._QUESTION_TYPES[value]),
                    key=f"{base}.type",
                )

                required_col, active_col = st.columns(2)
                required = required_col.toggle(
                    _tr("Required answer"),
                    value=bool(row.get("required")),
                    key=f"{base}.required",
                )
                active = active_col.toggle(
                    _tr("Active question"),
                    value=bool(row.get("active", True)),
                    key=f"{base}.active",
                )

                help_text = st.text_input(
                    _tr("Help text for the respondent"),
                    value=str(row.get("help_text") or ""),
                    placeholder=_tr("Optional explanation, example or instruction"),
                    key=f"{base}.help",
                )
                options = str(row.get("options") or "")
                minimum = row.get("min_value")
                maximum = row.get("max_value")
                step = row.get("step")

                if qtype in CHOICE_QUESTION_TYPES:
                    options = st.text_area(
                        _tr("Answer options"),
                        value=options_to_text(options),
                        placeholder=_tr("One option per line or separated by |"),
                        help=_tr("Duplicate and empty options are removed when the survey is saved."),
                        key=f"{base}.options",
                    )
                elif qtype in NUMERIC_QUESTION_TYPES:
                    range_cols = st.columns(3)
                    minimum = range_cols[0].number_input(
                        _tr("Minimum"),
                        value=minimum,
                        key=f"{base}.minimum",
                    )
                    maximum = range_cols[1].number_input(
                        _tr("Maximum"),
                        value=maximum,
                        key=f"{base}.maximum",
                    )
                    step = range_cols[2].number_input(
                        _tr("Step"),
                        value=float(step) if step is not None else None,
                        min_value=0.000001,
                        key=f"{base}.step",
                    )

                updated_rows[index] = {
                    **row,
                    "label": label,
                    "question_type": qtype,
                    "required": required,
                    "active": active,
                    "options": options,
                    "min_value": minimum,
                    "max_value": maximum,
                    "step": step,
                    "help_text": help_text,
                    "order": index,
                }
        st.session_state[keys["rows"]] = normalize_question_rows(updated_rows)

    def _render_bulk_question_editor(
        self,
        studio: SurveyAnalyticsStudio,
        survey: Survey,
        keys: dict[str, str],
    ) -> None:
        rows = normalize_question_rows(st.session_state.get(keys["rows"], []))
        st.info(
            _tr(
                "Use the final empty row or the plus control in the table to add a question. This also works when the survey has no questions."
            )
        )
        revision = int(st.session_state.get(keys["bulk_revision"], 0) or 0)
        frame = question_rows_frame(rows)
        type_labels = {value: _tr(label) for value, label in self._QUESTION_TYPES.items()}
        label_types = {label: value for value, label in type_labels.items()}
        if not frame.empty:
            frame["question_type"] = frame["question_type"].map(type_labels).fillna(frame["question_type"])
        edited = st.data_editor(
            frame,
            num_rows="dynamic",
            width="stretch",
            hide_index=True,
            column_order=[
                "label",
                "question_type",
                "required",
                "active",
                "options",
                "min_value",
                "max_value",
                "step",
                "help_text",
            ],
            disabled=["question_id", "order"],
            column_config={
                "question_id": None,
                "order": None,
                "label": st.column_config.TextColumn(_tr("Question"), required=True, width="large"),
                "question_type": st.column_config.SelectboxColumn(
                    _tr("Type"),
                    options=list(type_labels.values()),
                    required=True,
                ),
                "required": st.column_config.CheckboxColumn(_tr("Required")),
                "active": st.column_config.CheckboxColumn(_tr("Active")),
                "options": st.column_config.TextColumn(_tr("Options separated by |"), width="large"),
                "min_value": st.column_config.NumberColumn(_tr("Minimum")),
                "max_value": st.column_config.NumberColumn(_tr("Maximum")),
                "step": st.column_config.NumberColumn(_tr("Step")),
                "help_text": st.column_config.TextColumn(_tr("Help text"), width="large"),
            },
            key=self._k(
                str(studio.analysis_dir),
                f"survey.questions.bulk.{survey.survey_id}.{revision}",
            ),
        )
        raw_records = edited.to_dict(orient="records")
        for record in raw_records:
            displayed_type = str(record.get("question_type") or "")
            record["question_type"] = label_types.get(displayed_type, displayed_type)
        generated_ids = any(not str(record.get("question_id") or "").strip() for record in raw_records)
        st.session_state[keys["rows"]] = normalize_question_rows(raw_records)
        if generated_ids:
            self._bump_survey_editor_views(keys, "bulk", "builder")
            st.rerun()

    def _render_question_preview(
        self,
        studio: SurveyAnalyticsStudio,
        survey: Survey,
        rows: list[dict[str, Any]],
        *,
        title: str,
        description: str,
        consent_text: str,
    ) -> None:
        with st.expander(_tr("Live respondent preview"), expanded=False):
            st.markdown(f"### {title.strip() or _tr('Untitled survey')}")
            if description.strip():
                st.write(description)
            if not rows:
                st.info(_tr("Add at least one question to see the response form preview."))
                return
            preview_revision = self._hash(json.dumps(rows, ensure_ascii=False, sort_keys=True, default=str))
            for index, row in enumerate(rows):
                label = str(row.get("label") or "").strip() or f"{_tr('Question')} {index + 1}"
                label += " *" if row.get("required") else ""
                help_text = str(row.get("help_text") or "") or None
                key = self._k(
                    str(studio.analysis_dir),
                    f"survey.preview.{survey.survey_id}.{row['question_id']}.{preview_revision}",
                )
                qtype = str(row.get("question_type") or QuestionType.TEXT.value)
                options = [
                    part.strip() for part in str(row.get("options") or "").replace("\n", "|").split("|") if part.strip()
                ]
                if qtype == QuestionType.TEXTAREA.value:
                    st.text_area(label, help=help_text, disabled=True, key=key)
                elif qtype == QuestionType.NUMBER.value:
                    kwargs: dict[str, Any] = {
                        "label": label,
                        "help": help_text,
                        "disabled": True,
                        "value": None,
                        "key": key,
                    }
                    if row.get("min_value") is not None:
                        kwargs["min_value"] = float(row["min_value"])
                    if row.get("max_value") is not None:
                        kwargs["max_value"] = float(row["max_value"])
                    if row.get("step") is not None:
                        kwargs["step"] = float(row["step"])
                    st.number_input(**kwargs)
                elif qtype == QuestionType.SINGLE_CHOICE.value:
                    st.selectbox(
                        label,
                        options=[_tr("— select —")] + (options or [_tr("No options configured")]),
                        help=help_text,
                        disabled=True,
                        key=key,
                    )
                elif qtype == QuestionType.MULTIPLE_CHOICE.value:
                    st.multiselect(
                        label,
                        options=options or [_tr("No options configured")],
                        help=help_text,
                        disabled=True,
                        key=key,
                    )
                elif qtype == QuestionType.BOOLEAN.value:
                    st.checkbox(label, help=help_text, disabled=True, key=key)
                elif qtype == QuestionType.DATE.value:
                    st.date_input(label, value=None, help=help_text, disabled=True, key=key)
                elif qtype == QuestionType.RATING.value:
                    minimum = int(row.get("min_value") if row.get("min_value") is not None else 1)
                    maximum = int(row.get("max_value") if row.get("max_value") is not None else 5)
                    if minimum <= maximum:
                        st.slider(
                            label,
                            min_value=minimum,
                            max_value=maximum,
                            value=minimum,
                            step=max(1, int(row.get("step") or 1)),
                            help=help_text,
                            disabled=True,
                            key=key,
                        )
                    else:
                        st.error(_tr("The rating range is invalid."))
                else:
                    st.text_input(label, help=help_text, disabled=True, key=key)
            if consent_text.strip():
                st.checkbox(
                    consent_text,
                    disabled=True,
                    key=self._k(
                        str(studio.analysis_dir),
                        f"survey.preview.{survey.survey_id}.{preview_revision}.consent",
                    ),
                )
            st.button(
                _tr("Submit response"),
                disabled=True,
                key=self._k(
                    str(studio.analysis_dir),
                    f"survey.preview.{survey.survey_id}.{preview_revision}.submit",
                ),
            )

    def _render_survey_design_issues(self, issues: list[SurveyDesignIssue]) -> None:
        errors = [issue for issue in issues if issue.severity == "error"]
        warnings = [issue for issue in issues if issue.severity == "warning"]
        if not errors and not warnings:
            st.success(_tr("The question draft is valid."))
            return
        with st.expander(
            _tr(
                "Validation: {errors} errors, {warnings} warnings",
                errors=len(errors),
                warnings=len(warnings),
            ),
            expanded=bool(errors),
        ):
            for issue in errors + warnings:
                prefix = (
                    _tr("Question {number}", number=(issue.question_index or 0) + 1)
                    if issue.question_index is not None
                    else _tr("Survey")
                )
                message = f"{prefix}: {_tr(issue.message)}"
                # Draft validation is guidance, not a runtime failure.  Keep
                # the panel usable while a new question is still incomplete.
                st.warning(message)

    @staticmethod
    def _survey_draft_signature(
        *,
        title: str,
        description: str,
        consent_text: str,
        anonymous: bool,
        rows: list[dict[str, Any]],
    ) -> str:
        return json.dumps(
            {
                "title": title.strip(),
                "description": description,
                "consent_text": consent_text,
                "anonymous": bool(anonymous),
                "questions": normalize_question_rows(rows),
            },
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        )

    def _build_survey_candidate(
        self,
        survey: Survey,
        *,
        title: str,
        description: str,
        consent_text: str,
        anonymous: bool,
        rows: list[dict[str, Any]],
        for_publish: bool = False,
    ) -> Survey:
        if not title.strip():
            raise ValueError(_tr("The survey title cannot be empty."))
        questions = rows_to_questions(rows, for_publish=for_publish)
        payload = survey.model_dump(mode="json")
        payload.update(
            title=title.strip(),
            description=description,
            consent_text=consent_text,
            anonymous=bool(anonymous),
            questions=[question.model_dump(mode="json") for question in questions],
        )
        return Survey.model_validate(payload)

    def _save_survey_from_editor(
        self,
        studio: SurveyAnalyticsStudio,
        survey: Survey,
        keys: dict[str, str],
        *,
        title: str,
        description: str,
        consent_text: str,
        anonymous: bool,
        rows: list[dict[str, Any]],
        action: str,
        allow_structure_change: bool,
    ) -> None:
        for_publish = action == "publish" or (action == "save" and str(survey.status) == SurveyStatus.PUBLISHED.value)
        try:
            candidate = self._build_survey_candidate(
                survey,
                title=title,
                description=description,
                consent_text=consent_text,
                anonymous=anonymous,
                rows=rows,
                for_publish=for_publish,
            )
            response_count = studio.repository.response_count(survey.survey_id, scope="real")
            test_response_count = studio.repository.response_count(survey.survey_id, scope="test")
            structure_changed = survey_structure_signature(survey) != survey_structure_signature(candidate)
            if response_count and structure_changed and not allow_structure_change:
                raise ValueError(
                    _tr(
                        "This survey already has responses. Confirm the structural change before saving questions or answer options."
                    )
                )

            topic = {
                "save": "survey.save",
                "publish": "survey.publish",
                "archive": "survey.archive",
                "draft": "survey.move_to_draft",
            }[action]
            success_message = {
                "save": "The survey was saved.",
                "publish": "The survey was saved and published.",
                "archive": "The survey was saved and archived.",
                "draft": "The survey was saved and moved to draft status.",
            }[action]
            with operation(
                topic,
                object_type="survey",
                object_id=survey.survey_id,
                source="survey.designer",
                started_message=f"Starting survey action: {action}.",
                success_message=success_message,
                failure_message=f"Could not complete survey action: {action}",
                tag=f"survey-{action}",
                metadata={
                    "question_count": len(candidate.questions),
                    "response_count": response_count,
                    "test_response_count": test_response_count,
                    "structure_changed": structure_changed,
                },
            ) as span:
                if action == "draft":
                    candidate.status = SurveyStatus.DRAFT
                studio.repository.save_survey(candidate)
                if action == "publish":
                    candidate = studio.surveys.publish(candidate.survey_id)
                elif action == "archive":
                    candidate = studio.surveys.archive(candidate.survey_id)
                response_dataset = studio.surveys.materialize_responses(candidate.survey_id, set_active=False)
                _cached_dataset.clear()
                span.add(
                    status=str(candidate.status),
                    active_questions=sum(q.active for q in candidate.questions),
                    response_dataset_id=response_dataset.get("dataset_id"),
                    response_dataset_columns=response_dataset.get("columns_count"),
                )

            st.session_state[keys["rows"]] = questions_to_rows(candidate.questions)
            st.session_state[keys["loaded"]] = candidate.survey_id
            self._bump_survey_editor_views(keys, "builder", "bulk", "metadata")
            self._set_survey_flash(keys, "success", success_message)
            st.rerun()
        except Exception as exc:
            st.error(_tr("Could not save survey: {error}", error=exc))

    def _duplicate_survey_callback(
        self,
        studio: SurveyAnalyticsStudio,
        survey_id: str,
        owner_id: str,
        keys: dict[str, str],
        draft_payload: dict[str, Any] | None = None,
    ) -> None:
        try:
            with operation(
                "survey.duplicate",
                object_type="survey",
                object_id=survey_id,
                source="survey.designer",
                started_message="Duplicating the survey.",
                success_message="The survey was duplicated.",
                failure_message="Could not duplicate the survey",
                tag="survey-duplicate",
                metadata={"owner_id": owner_id},
            ) as span:
                if draft_payload:
                    duplicate = Survey.model_validate(draft_payload)
                    duplicate.survey_id = f"survey_{uuid4().hex[:12]}"
                    duplicate.owner_id = owner_id
                    duplicate.title = f"{duplicate.title} — {_tr('copy')}"
                    duplicate.status = SurveyStatus.DRAFT
                    duplicate.created_at = utc_now()
                    duplicate.updated_at = utc_now()
                    studio.repository.save_survey(duplicate)
                    studio.surveys.materialize_responses(duplicate.survey_id, set_active=False)
                else:
                    duplicate = studio.surveys.duplicate_survey(survey_id, owner_id=owner_id)
                _cached_dataset.clear()
                span.add(new_survey_id=duplicate.survey_id, question_count=len(duplicate.questions))
            self._queue_survey_selection(studio, duplicate.survey_id)
            self._set_survey_flash(keys, "success", "The survey was duplicated.")
        except Exception as exc:
            self._set_survey_flash(keys, "error", f"Could not duplicate the survey: {exc}")

    def _delete_survey_callback(
        self,
        studio: SurveyAnalyticsStudio,
        survey_id: str,
        owner_id: str,
        title: str,
        response_count: int,
        keys: dict[str, str],
    ) -> None:
        try:
            with operation(
                "survey.delete",
                object_type="survey",
                object_id=survey_id,
                source="survey.designer",
                started_message="Deleting the survey.",
                success_message="The survey was deleted.",
                failure_message="Could not delete the survey",
                tag="survey-delete",
                metadata={"owner_id": owner_id, "title": title, "responses": response_count},
            ):
                studio.surveys.delete_survey(survey_id, actor_id=owner_id)
                _cached_dataset.clear()
            self._queue_survey_selection(studio, None)
            self._set_survey_flash(keys, "success", "The survey was deleted.")
        except Exception as exc:
            self._set_survey_flash(keys, "error", f"Could not delete the survey: {exc}")

    def _render_survey_designer(self, studio: SurveyAnalyticsStudio, user: UserProfile) -> None:
        surveys = studio.repository.list_surveys(user.user_id)
        options = [survey.survey_id for survey in surveys]
        canonical_selection, selector_key = self._consume_survey_selection(studio, set(options))
        selected_id = st.selectbox(
            _tr("Survey to edit"),
            options=[""] + options,
            index=([""] + options).index(canonical_selection),
            format_func=lambda value: (
                _tr("— choose or create a survey —")
                if not value
                else next(
                    (
                        f"{item.title} · {_tr(self._survey_status_label(str(item.status)))} · "
                        f"{len(item.questions)} {_tr('questions')}"
                    )
                    for item in surveys
                    if item.survey_id == value
                )
            ),
            key=selector_key,
        )
        keys = self._survey_editor_keys(studio)
        if selected_id != canonical_selection:
            st.session_state[keys["selection"]] = selected_id
            st.session_state.pop(keys["loaded"], None)
            st.session_state.pop(keys["rows"], None)
            self._bump_survey_editor_views(keys, "builder", "bulk", "metadata")

        survey = studio.repository.get_survey(selected_id) if selected_id else None
        if selected_id and not survey:
            st.error(_tr("Survey not found."))
            set_object_status(
                object_type="survey",
                object_id=selected_id,
                level="ERROR",
                message="The selected survey could not be found.",
                source="survey.designer",
                tag="survey-missing",
            )
            survey = None

        if survey and st.session_state.get(keys["loaded"]) != survey.survey_id:
            st.session_state[keys["loaded"]] = survey.survey_id
            st.session_state[keys["rows"]] = questions_to_rows(survey.questions)
            self._bump_survey_editor_views(keys, "builder", "bulk", "metadata")

        self._render_survey_flash(keys)
        self._render_survey_creation_tools(
            studio,
            user,
            selected_survey=survey,
            keys=keys,
        )

        if survey is None:
            self._render_survey_storage_info(studio, None, expanded=False)
            st.info(
                _tr("Choose an existing survey or create a blank, demonstration, generated or imported survey above.")
            )
            return

        rows = normalize_question_rows(st.session_state.get(keys["rows"], []))
        real_response_count = studio.repository.response_count(survey.survey_id, scope="real")
        test_response_count = studio.repository.response_count(survey.survey_id, scope="test")
        total_response_count = real_response_count + test_response_count
        # Structural-change confirmation is intentionally based only on real
        # respondent data. Synthetic rows can be regenerated after a schema
        # change and must not make the designer unnecessarily restrictive.
        response_count = real_response_count
        active_count = sum(bool(row.get("active")) for row in rows)
        metrics = st.columns(5)
        metrics[0].metric(_tr("Status"), _tr(self._survey_status_label(str(survey.status))))
        metrics[1].metric(_tr("Questions"), len(rows))
        metrics[2].metric(_tr("Active questions"), active_count)
        metrics[3].metric(_tr("Real responses"), real_response_count)
        metrics[4].metric(_tr("Test responses"), test_response_count)

        self._render_survey_storage_info(studio, survey, expanded=True)

        if real_response_count:
            st.warning(
                _tr(
                    "This survey already has {count} real responses. Changing question wording, types or answer options can change the interpretation of historical data.",
                    count=real_response_count,
                )
            )
        if test_response_count:
            st.caption(
                _tr(
                    "The survey also contains {count} synthetic test responses. They do not block structural editing and can be regenerated.",
                    count=test_response_count,
                )
            )

        metadata_revision = int(st.session_state.get(keys["metadata_revision"], 0) or 0)
        metadata_base = self._k(
            str(studio.analysis_dir),
            f"survey.metadata.{survey.survey_id}.{metadata_revision}",
        )
        title = st.text_input(_tr("Title"), value=survey.title, key=f"{metadata_base}.title")
        description = st.text_area(
            _tr("Description and introduction"),
            value=survey.description,
            placeholder=_tr("Explain the purpose, estimated completion time and how the answers will be used."),
            key=f"{metadata_base}.description",
        )
        consent_text = st.text_area(
            _tr("Consent text"),
            value=survey.consent_text,
            placeholder=_tr("Leave empty when explicit consent is not required."),
            key=f"{metadata_base}.consent",
        )
        anonymous = st.toggle(
            _tr("Anonymous responses"),
            value=survey.anonymous,
            key=f"{metadata_base}.anonymous",
        )

        self._render_question_add_bar(studio, survey, keys)
        mode_options = ["guided", "bulk"]
        mode = st.radio(
            _tr("Question editing mode"),
            options=mode_options,
            format_func=lambda value: _tr("Guided question builder" if value == "guided" else "Bulk table editor"),
            horizontal=True,
            key=keys["mode"],
        )
        previous_mode = st.session_state.get(keys["previous_mode"])
        if previous_mode != mode:
            st.session_state[keys["previous_mode"]] = mode
            self._bump_survey_editor_views(keys, "bulk" if mode == "bulk" else "builder")

        if mode == "bulk":
            self._render_bulk_question_editor(studio, survey, keys)
        else:
            self._render_guided_question_builder(studio, survey, keys)

        rows = normalize_question_rows(st.session_state.get(keys["rows"], []))
        issues = validate_question_rows(rows, for_publish=False)
        self._render_survey_design_issues(issues)
        self._render_question_preview(
            studio,
            survey,
            rows,
            title=title,
            description=description,
            consent_text=consent_text,
        )

        baseline_signature = self._survey_draft_signature(
            title=survey.title,
            description=survey.description,
            consent_text=survey.consent_text,
            anonymous=survey.anonymous,
            rows=questions_to_rows(survey.questions),
        )
        current_signature = self._survey_draft_signature(
            title=title,
            description=description,
            consent_text=consent_text,
            anonymous=anonymous,
            rows=rows,
        )
        dirty = baseline_signature != current_signature
        if dirty:
            st.warning(_tr("There are unsaved changes in the survey draft."))
        else:
            st.caption(_tr("The editor matches the last saved version."))

        candidate: Survey | None = None
        try:
            candidate = self._build_survey_candidate(
                survey,
                title=title,
                description=description,
                consent_text=consent_text,
                anonymous=anonymous,
                rows=rows,
            )
        except Exception:
            candidate = None
        structure_changed = bool(
            candidate and survey_structure_signature(survey) != survey_structure_signature(candidate)
        )
        allow_structure_change = True
        if response_count and structure_changed:
            allow_structure_change = st.checkbox(
                _tr("I understand that structural changes can affect the interpretation of existing responses."),
                key=self._k(str(studio.analysis_dir), f"survey.structure_confirm.{survey.survey_id}"),
            )

        st.markdown(_tr("#### Save and lifecycle"))
        primary = st.columns(2)
        if primary[0].button(
            _tr("Save changes" if str(survey.status) != SurveyStatus.DRAFT.value else "Save draft"),
            type="primary",
            width="stretch",
            key=self._k(str(studio.analysis_dir), f"survey.save.{survey.survey_id}"),
        ):
            self._save_survey_from_editor(
                studio,
                survey,
                keys,
                title=title,
                description=description,
                consent_text=consent_text,
                anonymous=anonymous,
                rows=rows,
                action="save",
                allow_structure_change=allow_structure_change,
            )
        publish_issues = validate_question_rows(rows, for_publish=True)
        publish_disabled = any(issue.severity == "error" for issue in publish_issues) or not title.strip()
        if primary[1].button(
            _tr("Save and publish"),
            width="stretch",
            disabled=publish_disabled,
            key=self._k(str(studio.analysis_dir), f"survey.publish.{survey.survey_id}"),
        ):
            self._save_survey_from_editor(
                studio,
                survey,
                keys,
                title=title,
                description=description,
                consent_text=consent_text,
                anonymous=anonymous,
                rows=rows,
                action="publish",
                allow_structure_change=allow_structure_change,
            )

        lifecycle = st.columns(3)
        if lifecycle[0].button(
            _tr("Reload saved version"),
            width="stretch",
            disabled=not dirty,
            key=self._k(str(studio.analysis_dir), f"survey.reload.{survey.survey_id}"),
        ):
            st.session_state[keys["rows"]] = questions_to_rows(survey.questions)
            self._bump_survey_editor_views(keys, "builder", "bulk", "metadata")
            self._set_survey_flash(keys, "success", "The saved survey version was restored in the editor.")
            st.rerun()

        if str(survey.status) == SurveyStatus.PUBLISHED.value:
            if lifecycle[1].button(
                _tr("Move to draft"),
                width="stretch",
                key=self._k(str(studio.analysis_dir), f"survey.to_draft.{survey.survey_id}"),
            ):
                self._save_survey_from_editor(
                    studio,
                    survey,
                    keys,
                    title=title,
                    description=description,
                    consent_text=consent_text,
                    anonymous=anonymous,
                    rows=rows,
                    action="draft",
                    allow_structure_change=allow_structure_change,
                )
        else:
            lifecycle[1].caption(_tr("Publishing makes the survey available in Collect responses."))

        if lifecycle[2].button(
            _tr("Archive"),
            width="stretch",
            disabled=str(survey.status) == SurveyStatus.ARCHIVED.value,
            key=self._k(str(studio.analysis_dir), f"survey.archive.{survey.survey_id}"),
        ):
            self._save_survey_from_editor(
                studio,
                survey,
                keys,
                title=title,
                description=description,
                consent_text=consent_text,
                anonymous=anonymous,
                rows=rows,
                action="archive",
                allow_structure_change=allow_structure_change,
            )

        with st.expander(_tr("Analytical column names"), expanded=False):
            if dirty:
                st.info(
                    _tr(
                        "Save the current survey changes before generating analytical column names, so the generator uses the visible question definition."
                    )
                )
            else:
                self._render_survey_column_names(studio, survey, ui_scope="designer")

        st.markdown(_tr("#### Copy, export and deletion"))
        st.caption(
            _tr(
                "The JSON export below contains the survey definition, not respondent answers. Use the Responses tab or the automatic ‘Responses: …’ dataset for analytical data."
            )
        )
        secondary = st.columns(2)
        secondary[0].button(
            _tr("Duplicate"),
            width="stretch",
            key=self._k(str(studio.analysis_dir), f"survey.duplicate.{survey.survey_id}"),
            on_click=self._duplicate_survey_callback,
            args=(
                studio,
                survey.survey_id,
                user.user_id,
                keys,
                candidate.model_dump(mode="json") if candidate else None,
            ),
        )

        export_survey = candidate or survey
        secondary[1].download_button(
            _tr("Export current survey definition (JSON)" if candidate else "Export saved survey definition (JSON)"),
            json.dumps(export_survey.model_dump(mode="json"), ensure_ascii=False, indent=2),
            file_name=f"{safe_id(export_survey.title)}.json",
            mime="application/json",
            width="stretch",
            key=self._k(str(studio.analysis_dir), f"survey.export.{survey.survey_id}"),
        )

        with st.expander(_tr("Danger zone"), expanded=False):
            st.warning(
                _tr(
                    "Deleting a survey also deletes its stored responses from the survey database. Export anything you need first."
                )
            )
            confirm = st.checkbox(
                _tr("Confirm deletion"),
                key=self._k(str(studio.analysis_dir), f"survey.delete.confirm.{survey.survey_id}"),
            )
            st.button(
                _tr("Delete survey"),
                disabled=not confirm,
                type="primary",
                width="stretch",
                key=self._k(str(studio.analysis_dir), f"survey.delete.{survey.survey_id}"),
                on_click=self._delete_survey_callback,
                args=(
                    studio,
                    survey.survey_id,
                    user.user_id,
                    survey.title,
                    total_response_count,
                    keys,
                ),
            )

    def _question_widget(self, question: Question, survey_id: str) -> Any:
        label = question.label + (" *" if question.required else "")
        key = self._k(survey_id, f"answer.{question.question_id}")
        qtype = str(question.question_type)
        help_text = question.help_text or None
        if qtype == QuestionType.TEXTAREA.value:
            return st.text_area(label, help=help_text, key=key)
        if qtype == QuestionType.NUMBER.value:
            kwargs: dict[str, Any] = {"label": label, "help": help_text, "key": key, "value": None}
            if question.min_value is not None:
                kwargs["min_value"] = float(question.min_value)
            if question.max_value is not None:
                kwargs["max_value"] = float(question.max_value)
            if question.step is not None:
                kwargs["step"] = float(question.step)
            return st.number_input(**kwargs)
        if qtype == QuestionType.SINGLE_CHOICE.value:
            return st.selectbox(
                label,
                options=[None] + question.options,
                format_func=lambda value: _tr("— select —") if value is None else value,
                help=help_text,
                key=key,
            )
        if qtype == QuestionType.MULTIPLE_CHOICE.value:
            return st.multiselect(label, options=question.options, help=help_text, key=key)
        if qtype == QuestionType.BOOLEAN.value:
            return st.checkbox(label, help=help_text, key=key)
        if qtype == QuestionType.DATE.value:
            return st.date_input(label, value=None, help=help_text, key=key)
        if qtype == QuestionType.RATING.value:
            minimum = int(question.min_value if question.min_value is not None else 1)
            maximum = int(question.max_value if question.max_value is not None else 10)
            return st.slider(
                label,
                min_value=minimum,
                max_value=maximum,
                value=minimum,
                step=int(question.step or 1),
                help=help_text,
                key=key,
            )
        return st.text_input(label, help=help_text, key=key)

    def _render_survey_collection(self, studio: SurveyAnalyticsStudio) -> None:
        surveys = studio.repository.list_surveys()
        if not surveys:
            st.info(_tr("No surveys are available to display."))
            return
        include_drafts = st.toggle(
            _tr("Draft preview mode"), value=False, key=self._k(str(studio.analysis_dir), "survey.collect.drafts")
        )
        available = [
            survey for survey in surveys if include_drafts or str(survey.status) == SurveyStatus.PUBLISHED.value
        ]
        if not available:
            st.info(_tr("There are no published surveys."))
            return
        selected = st.selectbox(
            _tr("Choose a survey"),
            options=[survey.survey_id for survey in available],
            format_func=lambda value: next(s.title for s in available if s.survey_id == value),
            key=self._k(str(studio.analysis_dir), "survey.collect.selected"),
        )
        survey = next(s for s in available if s.survey_id == selected)
        st.header(survey.title)
        if survey.description:
            st.write(survey.description)
        self._render_survey_storage_info(studio, survey, expanded=False)
        with st.form(self._k(str(studio.analysis_dir), f"survey.form.{survey.survey_id}"), clear_on_submit=True):
            respondent_id = None
            if not survey.anonymous:
                respondent_id = st.text_input(_tr("Respondent identifier"))
            answers = {
                question.question_id: self._question_widget(question, survey.survey_id)
                for question in survey.questions
                if question.active
            }
            consent = st.checkbox(survey.consent_text or _tr("I confirm submission of my response"))
            submitted = st.form_submit_button(_tr("Submit response"), type="primary")
        if submitted:
            try:
                with operation(
                    "survey.response.submit",
                    object_type="survey",
                    object_id=survey.survey_id,
                    source="survey.collection",
                    started_message="Validating and saving a survey response.",
                    success_message="The survey response was saved.",
                    failure_message="Could not save the survey response",
                    tag="survey-response",
                    metadata={
                        "question_count": len(answers),
                        "anonymous": survey.anonymous,
                        "consent": bool(consent),
                        "draft_preview": include_drafts,
                    },
                ) as span:
                    response = studio.surveys.submit_response(
                        survey.survey_id,
                        answers,
                        respondent_id=respondent_id,
                        consent=consent,
                        allow_draft=include_drafts,
                    )
                    span.add(response_id=response.response_id)
                _cached_dataset.clear()
                st.success(_tr("Thank you. The response was saved."))
            except SurveyValidationError as exc:
                for message in exc.errors.values():
                    st.error(message)
            except Exception as exc:
                st.error(str(exc))

    def _render_survey_column_names(
        self,
        studio: SurveyAnalyticsStudio,
        survey: Survey,
        *,
        ui_scope: str = "responses",
    ) -> None:
        """Editable analytical/export names for question columns."""

        analysis_key = str(studio.analysis_dir)
        prefix = self._k(analysis_key, f"survey.column_names.{safe_id(ui_scope)}.{survey.survey_id}")
        revision_key = f"{prefix}.revision"
        rows_key = f"{prefix}.rows"
        loaded_key = f"{prefix}.loaded"
        message_key = f"{prefix}.message"

        if st.session_state.get(loaded_key) != survey.updated_at or rows_key not in st.session_state:
            local = studio.surveys.local_column_name_suggestions(
                survey.survey_id,
                style=ColumnNameStyle.BUSINESS,
            )
            st.session_state[rows_key] = [
                {
                    "question_id": question.question_id,
                    "question": question.label,
                    "type": str(question.question_type),
                    "column_name": str(survey.column_names.get(question.question_id) or local[question.question_id]),
                    "saved": bool(question.question_id in survey.column_names),
                }
                for question in survey.questions
            ]
            st.session_state[loaded_key] = survey.updated_at
            st.session_state.setdefault(revision_key, 0)

        message = st.session_state.pop(message_key, None)
        if isinstance(message, tuple) and len(message) == 2:
            level, text = message
            getattr(st, str(level), st.info)(_tr(str(text)))

        st.caption(
            _tr(
                "Column names are logical aliases used by Data Modeler, filters, charts, reports and CSV export. Physical question IDs remain unchanged in SQLite."
            )
        )
        if not survey.questions:
            st.info(_tr("Add at least one question before generating column names."))
            return

        controls = st.columns([1.2, 1.0, 1.0])
        style = controls[0].selectbox(
            _tr("Naming style"),
            options=[ColumnNameStyle.BUSINESS.value, ColumnNameStyle.SNAKE_CASE.value],
            format_func=lambda value: _tr(
                {
                    ColumnNameStyle.BUSINESS.value: "Short business names",
                    ColumnNameStyle.SNAKE_CASE.value: "Full question in snake_case",
                }[value]
            ),
            key=f"{prefix}.style",
        )
        use_ai = controls[1].toggle(
            _tr("Refine with AI when available"),
            value=bool(studio.ai.available),
            key=f"{prefix}.use_ai",
        )
        generate_clicked = controls[2].button(
            _tr("Generate suggestions"),
            key=f"{prefix}.generate",
            width="stretch",
        )

        if generate_clicked:
            with operation(
                "survey.column_names.generate",
                object_type="survey",
                object_id=survey.survey_id,
                source="survey.responses",
                started_message="Generating survey column name suggestions.",
                success_message="Survey column name suggestions were generated.",
                failure_message="Could not generate survey column names",
                tag="survey-column-names",
                metadata={"style": style, "use_ai": bool(use_ai), "question_count": len(survey.questions)},
            ) as span:
                result = studio.ai.suggest_survey_column_names(
                    survey,
                    style=style,
                    use_ai=bool(use_ai),
                )
                st.session_state[rows_key] = [
                    {
                        "question_id": question.question_id,
                        "question": question.label,
                        "type": str(question.question_type),
                        "column_name": result.names[question.question_id],
                        "saved": False,
                    }
                    for question in survey.questions
                ]
                st.session_state[revision_key] = int(st.session_state.get(revision_key, 0)) + 1
                span.add(source=result.source, fallback_error=bool(result.error))
                if result.error:
                    st.session_state[message_key] = (
                        "warning",
                        "AI was unavailable or returned invalid names. Local deterministic suggestions were used.",
                    )
                else:
                    st.session_state[message_key] = (
                        "success",
                        "Column name suggestions were generated.",
                    )
            st.rerun()

        revision = int(st.session_state.get(revision_key, 0))
        editor_frame = pd.DataFrame(st.session_state.get(rows_key, []))
        edited = st.data_editor(
            editor_frame,
            key=f"{prefix}.editor.{revision}",
            width="stretch",
            hide_index=True,
            disabled=["question_id", "question", "type", "saved"],
            column_config={
                "question_id": st.column_config.TextColumn(_tr("Physical question ID")),
                "question": st.column_config.TextColumn(_tr("Question"), width="large"),
                "type": st.column_config.TextColumn(_tr("Type")),
                "column_name": st.column_config.TextColumn(
                    _tr("Analytical column name"),
                    help=_tr("Portable ASCII snake_case name used by analytics and exports."),
                    required=True,
                    width="medium",
                ),
                "saved": st.column_config.CheckboxColumn(_tr("Already saved")),
            },
        )

        save_col, reset_col = st.columns(2)
        save_clicked = save_col.button(
            _tr("Save column names"),
            type="primary",
            key=f"{prefix}.save",
            width="stretch",
        )
        reset_clicked = reset_col.button(
            _tr("Use question text again"),
            key=f"{prefix}.reset",
            width="stretch",
        )

        if save_clicked:
            mapping = {
                str(row.get("question_id") or ""): str(row.get("column_name") or "")
                for row in edited.to_dict(orient="records")
            }
            try:
                with operation(
                    "survey.column_names.save",
                    object_type="survey",
                    object_id=survey.survey_id,
                    source="survey.responses",
                    started_message="Saving survey column names.",
                    success_message="Survey column names were saved.",
                    failure_message="Could not save survey column names",
                    tag="survey-column-names",
                    metadata={"question_count": len(mapping)},
                ) as span:
                    saved, issues = studio.surveys.set_column_names(survey.survey_id, mapping)
                    span.add(saved_count=len(saved.column_names), normalization_notes=len(issues))
                _cached_dataset.clear()
                st.session_state.pop(loaded_key, None)
                st.session_state[message_key] = ("success", "Column names were saved and the analytical dataset was refreshed.")
                st.rerun()
            except Exception as exc:
                st.error(_tr("Could not save column names: {error}", error=exc))

        if reset_clicked:
            with operation(
                "survey.column_names.reset",
                object_type="survey",
                object_id=survey.survey_id,
                source="survey.responses",
                started_message="Resetting survey column names.",
                success_message="Survey column names were reset to question text.",
                failure_message="Could not reset survey column names",
                tag="survey-column-names",
            ):
                studio.surveys.reset_column_names(survey.survey_id)
            _cached_dataset.clear()
            st.session_state.pop(loaded_key, None)
            st.session_state[message_key] = ("success", "Question text will again be used as the logical column name.")
            st.rerun()

        schema = studio.surveys.response_dataset_schema(survey.survey_id)
        dictionary = pd.DataFrame(
            [
                {
                    _tr("Question"): item["label"],
                    _tr("Analytical column name"): item["column_name"],
                    _tr("Physical question ID"): item["question_id"],
                    _tr("Type"): item["question_type"],
                }
                for item in schema["question_schema"]
            ]
        )
        if not dictionary.empty:
            st.caption(_tr("Current saved dictionary"))
            st.dataframe(dictionary, width="stretch", hide_index=True)

    def _render_survey_csv_export(
        self,
        studio: SurveyAnalyticsStudio,
        survey: Survey,
    ) -> None:
        prefix = self._k(str(studio.analysis_dir), f"survey.csv_export.{survey.survey_id}")
        st.caption(
            _tr(
                "Export uses the current survey definition and responses stored in SQLite. It does not export the questionnaire definition as respondent data."
            )
        )

        row1 = st.columns(3)
        naming_mode = row1[0].selectbox(
            _tr("Column names in CSV"),
            options=["business", "question", "physical"],
            format_func=lambda value: _tr(
                {
                    "business": "Generated / saved analytical names",
                    "question": "Full question text",
                    "physical": "Physical question IDs",
                }[value]
            ),
            key=f"{prefix}.naming",
        )
        response_scope = row1[1].selectbox(
            _tr("Responses to export"),
            options=["all", "real", "test"],
            format_func=lambda value: _tr(
                {
                    "all": "Real and test responses",
                    "real": "Real responses only",
                    "test": "Test responses only",
                }[value]
            ),
            key=f"{prefix}.scope",
        )
        delimiter_name = row1[2].selectbox(
            _tr("CSV delimiter"),
            options=["comma", "semicolon", "tab"],
            format_func=lambda value: _tr(
                {"comma": "Comma (,)", "semicolon": "Semicolon (;)", "tab": "Tab"}[value]
            ),
            key=f"{prefix}.delimiter",
        )
        delimiter = {"comma": ",", "semicolon": ";", "tab": "\t"}[delimiter_name]

        row2 = st.columns(3)
        include_metadata = row2[0].toggle(
            _tr("Include technical response metadata"),
            value=True,
            key=f"{prefix}.metadata",
        )
        include_one_hot = row2[1].toggle(
            _tr("Expand multiple-choice answers to 0/1 columns"),
            value=False,
            key=f"{prefix}.one_hot",
        )
        encoding = row2[2].selectbox(
            _tr("Encoding"),
            options=["utf-8-sig", "utf-8"],
            format_func=lambda value: _tr("UTF-8 with BOM") if value == "utf-8-sig" else "UTF-8",
            key=f"{prefix}.encoding",
        )

        export_frame = studio.surveys.export_responses_dataframe(
            survey.survey_id,
            naming_mode=naming_mode,
            include_metadata=include_metadata,
            include_one_hot=include_one_hot,
            response_scope=response_scope,
        )
        st.caption(
            _tr(
                "Export preview: {rows} rows and {columns} columns.",
                rows=len(export_frame),
                columns=len(export_frame.columns),
            )
        )
        if export_frame.shape[1]:
            st.dataframe(export_frame.head(10), width="stretch", hide_index=True)
        else:
            st.info(_tr("The survey has no question columns yet."))

        payload = studio.surveys.responses_csv_bytes(
            survey.survey_id,
            naming_mode=naming_mode,
            include_metadata=include_metadata,
            include_one_hot=include_one_hot,
            response_scope=response_scope,
            delimiter=delimiter,
            encoding=encoding,
        )
        file_suffix = f"{safe_id(response_scope)}_{safe_id(naming_mode)}"
        actions = st.columns(3)
        actions[0].download_button(
            _tr("Download responses CSV"),
            payload,
            file_name=f"responses_{safe_id(survey.title)}_{file_suffix}.csv",
            mime="text/csv",
            key=f"{prefix}.download",
            width="stretch",
        )

        schema = studio.surveys.response_dataset_schema(survey.survey_id)
        dictionary = pd.DataFrame(
            [
                {
                    "question_id": item["question_id"],
                    "question": item["label"],
                    "column_name": item["column_name"],
                    "type": item["question_type"],
                    "required": item["required"],
                    "options": " | ".join(map(str, item["options"])),
                }
                for item in schema["question_schema"]
            ]
        )
        actions[1].download_button(
            _tr("Download column dictionary CSV"),
            dictionary.to_csv(index=False).encode("utf-8-sig"),
            file_name=f"responses_{safe_id(survey.title)}_dictionary.csv",
            mime="text/csv",
            key=f"{prefix}.dictionary",
            width="stretch",
        )
        save_clicked = actions[2].button(
            _tr("Save CSV copy in project"),
            key=f"{prefix}.save_project",
            width="stretch",
        )
        if save_clicked:
            try:
                with operation(
                    "survey.responses.export_csv",
                    object_type="survey",
                    object_id=survey.survey_id,
                    source="survey.responses",
                    started_message="Exporting survey responses to CSV.",
                    success_message="Survey responses were exported to CSV.",
                    failure_message="Could not export survey responses to CSV",
                    tag="survey-export",
                    metadata={
                        "naming_mode": naming_mode,
                        "response_scope": response_scope,
                        "include_metadata": bool(include_metadata),
                        "include_one_hot": bool(include_one_hot),
                    },
                ) as span:
                    manifest = studio.surveys.save_responses_csv(
                        survey.survey_id,
                        naming_mode=naming_mode,
                        include_metadata=include_metadata,
                        include_one_hot=include_one_hot,
                        response_scope=response_scope,
                        delimiter=delimiter,
                        encoding=encoding,
                    )
                    span.add(**manifest)
                st.success(_tr("CSV was saved inside the project: {path}", path=manifest["path"]))
            except Exception as exc:
                st.error(_tr("Could not export CSV: {error}", error=exc))

        if export_frame.empty:
            st.info(
                _tr(
                    "The CSV contains a header even when no responses have been collected, so it can be used as a data-entry template."
                )
            )

    def _render_survey_test_data(
        self,
        studio: SurveyAnalyticsStudio,
        survey: Survey,
        user: UserProfile,
    ) -> None:
        prefix = self._k(str(studio.analysis_dir), f"survey.test_data.{survey.survey_id}")
        message_key = f"{prefix}.message"
        preview_key = f"{prefix}.preview"
        message = st.session_state.pop(message_key, None)
        if isinstance(message, tuple) and len(message) == 2:
            level, text = message
            getattr(st, str(level), st.info)(_tr(str(text)))

        real_count = studio.repository.response_count(survey.survey_id, scope="real")
        test_count = studio.repository.response_count(survey.survey_id, scope="test")
        metrics = st.columns(3)
        metrics[0].metric(_tr("Real responses"), real_count)
        metrics[1].metric(_tr("Test responses"), test_count)
        metrics[2].metric(_tr("Total responses"), real_count + test_count)
        st.warning(
            _tr(
                "Generated records are synthetic and are marked as test data. Replacing or deleting test data never removes real respondent responses."
            )
        )

        with st.form(f"{prefix}.form"):
            row1 = st.columns(3)
            count = int(
                row1[0].number_input(
                    _tr("Number of test responses"),
                    min_value=1,
                    max_value=10_000,
                    value=25,
                    step=1,
                )
            )
            seed = int(
                row1[1].number_input(
                    _tr("Random seed"),
                    min_value=0,
                    max_value=2_147_483_647,
                    value=42,
                    step=1,
                )
            )
            profile = row1[2].selectbox(
                _tr("Response profile"),
                options=[item.value for item in TestDataProfile],
                format_func=lambda value: _tr(
                    {
                        TestDataProfile.MIXED.value: "Mixed",
                        TestDataProfile.BALANCED.value: "Balanced",
                        TestDataProfile.POSITIVE.value: "Mostly positive",
                        TestDataProfile.CRITICAL.value: "Mostly critical",
                    }[value]
                ),
            )
            row2 = st.columns(3)
            missing_rate = float(
                row2[0].slider(
                    _tr("Missing values in optional questions"),
                    min_value=0,
                    max_value=50,
                    value=5,
                    step=1,
                    format="%d%%",
                )
            ) / 100.0
            days = int(
                row2[1].number_input(
                    _tr("Submission dates within the last days"),
                    min_value=0,
                    max_value=3650,
                    value=90,
                    step=1,
                )
            )
            replace = row2[2].toggle(
                _tr("Replace existing test responses"),
                value=False,
            )
            preview_clicked = st.form_submit_button(_tr("Preview test data"))
            generate_clicked = st.form_submit_button(_tr("Generate and save test responses"), type="primary")

        options = SurveyTestDataOptions(
            count=count,
            seed=seed,
            profile=profile,
            optional_missing_rate=missing_rate,
            submitted_within_days=days,
            replace_existing_test_data=replace,
        )
        if preview_clicked:
            try:
                st.session_state[preview_key] = studio.surveys.preview_test_responses(
                    survey.survey_id,
                    options,
                    naming_mode="business",
                    limit=10,
                )
            except Exception as exc:
                st.error(_tr("Could not generate a test-data preview: {error}", error=exc))

        if generate_clicked:
            try:
                with operation(
                    "survey.test_data.generate",
                    object_type="survey",
                    object_id=survey.survey_id,
                    source="survey.responses",
                    started_message="Generating synthetic survey responses.",
                    success_message="Synthetic survey responses were generated.",
                    failure_message="Could not generate synthetic survey responses",
                    tag="survey-test-data",
                    metadata={
                        "count": options.count,
                        "seed": options.seed,
                        "profile": str(options.profile),
                        "replace_existing_test_data": options.replace_existing_test_data,
                    },
                ) as span:
                    result = studio.surveys.generate_test_responses(
                        survey.survey_id,
                        options,
                        actor_id=user.user_id,
                    )
                    span.add(**result)
                _cached_dataset.clear()
                st.session_state.pop(preview_key, None)
                st.session_state[message_key] = (
                    "success",
                    "Test responses were generated and the analytical dataset was refreshed.",
                )
                st.rerun()
            except Exception as exc:
                st.error(_tr("Could not generate test responses: {error}", error=exc))

        preview = st.session_state.get(preview_key)
        if isinstance(preview, pd.DataFrame):
            st.caption(_tr("Preview only — these rows have not been saved."))
            st.dataframe(preview, width="stretch", hide_index=True)

        with st.expander(_tr("Delete generated test responses"), expanded=False):
            confirm = st.checkbox(
                _tr("I understand that only records marked as test data will be deleted."),
                key=f"{prefix}.delete_confirm",
            )
            delete_clicked = st.button(
                _tr("Delete all test responses"),
                disabled=not confirm or test_count == 0,
                key=f"{prefix}.delete",
            )
            if delete_clicked:
                with operation(
                    "survey.test_data.delete",
                    object_type="survey",
                    object_id=survey.survey_id,
                    source="survey.responses",
                    started_message="Deleting synthetic survey responses.",
                    success_message="Synthetic survey responses were deleted.",
                    failure_message="Could not delete synthetic survey responses",
                    tag="survey-test-data",
                    metadata={"existing_test_count": test_count},
                ) as span:
                    removed = studio.surveys.delete_test_responses(survey.survey_id, actor_id=user.user_id)
                    span.add(removed=removed)
                _cached_dataset.clear()
                st.session_state[message_key] = ("success", "All test responses were deleted. Real responses were preserved.")
                st.rerun()

    def _render_survey_responses(self, studio: SurveyAnalyticsStudio) -> None:
        surveys = studio.repository.list_surveys()
        if not surveys:
            st.info(_tr("No surveys are available."))
            return
        selected = st.selectbox(
            _tr("Survey"),
            options=[survey.survey_id for survey in surveys],
            format_func=lambda value: next(s.title for s in surveys if s.survey_id == value),
            key=self._k(str(studio.analysis_dir), "survey.responses.selected"),
        )
        survey = next(s for s in surveys if s.survey_id == selected)
        user = self._current_user(studio)

        all_count = studio.repository.response_count(selected, scope="all")
        real_count = studio.repository.response_count(selected, scope="real")
        test_count = studio.repository.response_count(selected, scope="test")
        metrics = st.columns(5)
        metrics[0].metric(_tr("Responses"), all_count)
        metrics[1].metric(_tr("Real responses"), real_count)
        metrics[2].metric(_tr("Test responses"), test_count)
        metrics[3].metric(_tr("Questions"), len(survey.questions))
        metrics[4].metric(_tr("Status"), str(survey.status))

        self._render_survey_storage_info(studio, survey, expanded=True)

        response_scope = st.radio(
            _tr("Rows shown in the table"),
            options=["all", "real", "test"],
            format_func=lambda value: _tr(
                {
                    "all": "Real and test responses",
                    "real": "Real responses only",
                    "test": "Test responses only",
                }[value]
            ),
            horizontal=True,
            key=self._k(str(studio.analysis_dir), f"survey.responses.scope.{selected}"),
        )
        view_mode = st.radio(
            _tr("Response table view"),
            options=["answers", "answers_metadata", "physical"],
            format_func=lambda value: _tr(
                {
                    "answers": "Question answers only",
                    "answers_metadata": "Question answers and technical response metadata",
                    "physical": "Physical storage columns (diagnostic)",
                }[value]
            ),
            key=self._k(str(studio.analysis_dir), f"survey.responses.view.{selected}"),
        )
        naming_mode = "physical"
        if view_mode != "physical":
            naming_mode = st.selectbox(
                _tr("Column names in the table"),
                options=["business", "question"],
                format_func=lambda value: _tr(
                    {
                        "business": "Generated / saved analytical names",
                        "question": "Full question text",
                    }[value]
                ),
                key=self._k(str(studio.analysis_dir), f"survey.responses.naming.{selected}"),
            )

        include_metadata = view_mode == "answers_metadata" or view_mode == "physical"
        visible_frame = studio.surveys.responses_display_dataframe(
            selected,
            include_one_hot=True,
            include_metadata=include_metadata,
            naming_mode=naming_mode,
            response_scope=response_scope,
        )
        if visible_frame.shape[1] == 0:
            st.info(_tr("This survey does not yet contain any question fields."))
        else:
            st.dataframe(visible_frame, width="stretch", hide_index=True)
            if visible_frame.empty:
                st.info(_tr("No responses match the selected real/test scope."))

        schema = studio.surveys.response_dataset_schema(selected)
        with st.expander(_tr("Question-to-column dictionary"), expanded=False):
            dictionary_rows = []
            for question in schema["question_schema"]:
                dictionary_rows.append(
                    {
                        _tr("Question"): question["label"],
                        _tr("Analytical column name"): question["column_name"],
                        _tr("Physical key"): question["answer_column"],
                        _tr("Type"): question["question_type"],
                    }
                )
            if dictionary_rows:
                st.dataframe(pd.DataFrame(dictionary_rows), width="stretch", hide_index=True)
            else:
                st.info(_tr("No questions have been defined yet."))

        with st.expander(_tr("Column name generator"), expanded=False):
            self._render_survey_column_names(studio, survey)

        with st.expander(_tr("CSV export"), expanded=False):
            self._render_survey_csv_export(studio, survey)

        with st.expander(_tr("Synthetic test data generator"), expanded=False):
            self._render_survey_test_data(studio, survey, user)

        if st.button(
            _tr("Refresh analytics dataset"),
            key=self._k(str(studio.analysis_dir), f"survey.materialize.{selected}"),
        ):
            with operation(
                "survey.responses.materialize",
                object_type="survey",
                object_id=selected,
                source="survey.responses",
                started_message="Refreshing the analytical response dataset.",
                success_message="The analytical response dataset was refreshed.",
                failure_message="Could not refresh the analytical response dataset",
                tag="survey-materialize",
                metadata={"response_count": all_count},
            ) as span:
                meta = studio.surveys.materialize_responses(selected)
                span.add(dataset_id=meta.get("dataset_id"), row_count=meta.get("row_count"))
            _cached_dataset.clear()
            st.success(_tr("Saved dataset {dataset_id}.", dataset_id=meta["dataset_id"]))

    def _render_surveys(self, studio: SurveyAnalyticsStudio) -> None:
        user = self._current_user(studio)
        tabs = st.tabs([_tr("Designer"), _tr("Collect responses"), _tr("Responses")])
        with tabs[0]:
            self._render_survey_designer(studio, user)
        with tabs[1]:
            self._render_survey_collection(studio)
        with tabs[2]:
            self._render_survey_responses(studio)

    def _render_analysis_home(self, studio: SurveyAnalyticsStudio) -> None:
        """Single landing view for an analysis.

        The project tree no longer exposes artificial ``Dashboard`` or
        ``Surveys & responses`` child nodes. Their functionality is preserved
        here as tabs displayed after selecting the analysis itself.
        """

        user = self._current_user(studio)
        tabs = st.tabs(
            [
                _tr("Overview"),
                _tr("Survey designer"),
                _tr("Collect responses"),
                _tr("Responses"),
            ]
        )
        with tabs[0]:
            self._render_dashboard(studio)
        with tabs[1]:
            self._render_survey_designer(studio, user)
        with tabs[2]:
            self._render_survey_collection(studio)
        with tabs[3]:
            self._render_survey_responses(studio)

    def _set_selection(
        self,
        studio: SurveyAnalyticsStudio,
        dataset_id: str,
        frame: pd.DataFrame,
        description: str,
        definition: dict[str, Any],
    ) -> None:
        prefix = self._k(str(studio.analysis_dir), f"selection.{dataset_id}")
        st.session_state[f"{prefix}.frame"] = frame
        st.session_state[f"{prefix}.description"] = description
        st.session_state[f"{prefix}.definition"] = definition
        st.session_state[f"{prefix}.view_fingerprint"] = studio.datasets.view_fingerprint(dataset_id)

    def _get_selection(
        self, studio: SurveyAnalyticsStudio, dataset_id: str, original: pd.DataFrame
    ) -> tuple[pd.DataFrame, str, dict[str, Any]]:
        prefix = self._k(str(studio.analysis_dir), f"selection.{dataset_id}")
        current_fingerprint = studio.datasets.view_fingerprint(dataset_id)
        stored_fingerprint = str(st.session_state.get(f"{prefix}.view_fingerprint", "") or "")
        if stored_fingerprint and stored_fingerprint != current_fingerprint:
            for suffix in ("frame", "description", "definition", "view_fingerprint"):
                st.session_state.pop(f"{prefix}.{suffix}", None)
            return original, _tr("No additional filter — source or mapping changed"), {}
        return (
            st.session_state.get(f"{prefix}.frame", original),
            str(st.session_state.get(f"{prefix}.description", _tr("No additional filter"))),
            dict(st.session_state.get(f"{prefix}.definition", {})),
        )

    def _render_data(self, studio: SurveyAnalyticsStudio) -> None:
        """Render the project filter step without a second project selector.

        The selected dataset belongs to the active analysis.  A single canonical
        filter tree is shared by the visual builder, value explorer, SQL and
        natural-language controls.
        """

        dataset_id, frame, metadata = self._dataset_picker(studio, key_suffix="filters")
        if dataset_id is None or frame is None:
            return

        c1, c2, c3, c4 = st.columns(4)
        c1.metric(_tr("Rows"), len(frame))
        c2.metric(_tr("Columns"), len(frame.columns))
        c3.metric(_tr("Missing cells"), int(frame.isna().sum().sum()))
        c4.metric(_tr("Memory"), f"{frame.memory_usage(index=True, deep=True).sum() / 1024 / 1024:.2f} MB")

        with st.expander(_tr("Source data preview"), expanded=False):
            if metadata:
                st.caption(
                    _tr(
                        "Data source: {source} · type: {kind}",
                        source=metadata.get("display_name") or studio.datasets.display_name(metadata),
                        kind=metadata.get("display_kind") or studio.datasets.display_kind(metadata),
                    )
                )
                with st.expander(_tr("Technical dataset details"), expanded=False):
                    st.code(dataset_id)
                    if metadata.get("source_id"):
                        st.caption(_tr("Internal source ID: {source_id}", source_id=metadata["source_id"]))
            st.dataframe(frame.head(500), width="stretch", hide_index=True)

        # Lazy import keeps the original two-package minimal bootstrap intact.
        from survey_studio.filter_ui import RichFilterWorkspace

        filter_workspace = RichFilterWorkspace(
            studio=studio,
            dataset_id=dataset_id,
            frame=frame,
            key=lambda suffix: self._k(str(studio.analysis_dir), f"filters.{dataset_id}.{suffix}"),
            set_selection=lambda selected, description, definition: self._set_selection(
                studio, dataset_id, selected, description, definition
            ),
            get_profile=lambda: self._profile(studio, frame, dataset_id),
            column_labels=self._column_labels(metadata, [str(column) for column in frame.columns]),
            column_aliases=(metadata or {}).get("mapping_summary", {}).get("column_aliases", {}),
        )
        filter_workspace.render()

        selected, description, definition = self._get_selection(studio, dataset_id, frame)
        st.divider()
        st.subheader(_tr("Current data selection"))
        s1, s2, s3 = st.columns(3)
        s1.metric(_tr("Selected records"), len(selected))
        s2.metric(_tr("Share"), f"{len(selected) / max(len(frame), 1):.1%}")
        s3.metric(_tr("Columns"), len(selected.columns))
        st.caption(description)
        st.dataframe(selected.head(500), width="stretch", hide_index=True)
        name = st.text_input(
            _tr("New dataset name"),
            value=f"selection_{dataset_id}",
            key=self._k(str(studio.analysis_dir), f"selection.name.{dataset_id}"),
        )
        if st.button(
            _tr("Save selection as a new dataset"),
            key=self._k(str(studio.analysis_dir), f"selection.materialize.{dataset_id}"),
        ):
            output_id = f"selection_{safe_id(name)}_{uuid4().hex[:6]}"
            row = studio.datasets.register_dataframe(
                selected,
                dataset_id=output_id,
                label=name,
                dataset_kind="selection",
                source_id=f"selection::{dataset_id}",
                metadata={
                    "parent_dataset_id": dataset_id,
                    "selection_definition": definition,
                    "selection_description": description,
                },
            )
            _cached_dataset.clear()
            st.success(_tr("Saved {dataset_id}.", dataset_id=row["dataset_id"]))

    def _render_statistics(self, studio: SurveyAnalyticsStudio) -> None:
        dataset_id, original, metadata = self._dataset_picker(studio, key_suffix="statistics")
        if dataset_id is None or original is None:
            return
        if metadata:
            st.caption(
                _tr(
                    "Profiling source: {source}",
                    source=metadata.get("display_name") or studio.datasets.display_name(metadata),
                )
            )
        selected, description, _ = self._get_selection(studio, dataset_id, original)
        use_selection = st.toggle(
            _tr("Analyze current data selection"),
            value=True,
            key=self._k(str(studio.analysis_dir), f"stats.selection.{dataset_id}"),
        )
        frame = selected if use_selection else original
        profile = self._profile(
            studio,
            frame,
            dataset_id,
            force=st.button(
                _tr("Recalculate profile"), key=self._k(str(studio.analysis_dir), f"stats.reprofile.{dataset_id}")
            ),
        )
        overview = profile["overview"]
        columns = st.columns(5)
        columns[0].metric(_tr("Records"), overview["row_count"])
        columns[1].metric(_tr("Variables"), overview["column_count"])
        columns[2].metric(_tr("Missing"), f"{overview['missing_share']:.1%}")
        columns[3].metric(_tr("Duplicates"), overview["duplicate_rows"])
        columns[4].metric(_tr("Quality"), f"{overview['quality_score']}/100")
        st.caption(description if use_selection else _tr("Full dataset"))
        for warning in profile.get("warnings", []):
            st.warning(warning["message"])
        rows = []
        for item in profile["columns"]:
            rows.append(
                {
                    _tr("Column"): item["name"],
                    _tr("Type"): item["semantic_type"],
                    "dtype": item["dtype"],
                    _tr("Missing"): item["missing_count"],
                    _tr("Missing %"): item["missing_share"],
                    _tr("Unique"): item["unique_count"],
                    _tr("Top values"): ", ".join(
                        f"{v['value']} ({v['count']})" for v in item.get("top_values", [])[:5]
                    ),
                    **{f"stat_{key}": value for key, value in item.get("statistics", {}).items()},
                }
            )
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
        numeric = list(map(str, frame.select_dtypes(include="number").columns))
        categorical = [str(column) for column in frame.columns if frame[column].nunique(dropna=True) <= 50]
        if len(numeric) >= 2:
            st.subheader(_tr("Correlations"))
            try:
                spec = ChartSpec(title=_tr("Correlation matrix"), chart_type=ChartType.HEATMAP)
                st.plotly_chart(
                    studio.charts.build(
                        frame,
                        spec,
                        column_labels=self._column_labels(metadata, [str(column) for column in frame.columns]),
                    ),
                    width="stretch",
                    theme=None,
                )
            except Exception as exc:
                st.info(str(exc))
        if categorical and numeric:
            st.subheader(_tr("Group comparison"))
            c1, c2, c3 = st.columns(3)
            group_col = c1.selectbox(
                _tr("Group"), categorical, key=self._k(str(studio.analysis_dir), f"stats.group.{dataset_id}")
            )
            value_col = c2.selectbox(
                _tr("Measure"), numeric, key=self._k(str(studio.analysis_dir), f"stats.value.{dataset_id}")
            )
            aggregation = c3.selectbox(
                _tr("Aggregation"),
                ["mean", "median", "sum", "count", "min", "max"],
                format_func=lambda value: _choice_label(value, _AGGREGATION_LABELS),
                key=self._k(str(studio.analysis_dir), f"stats.agg.{dataset_id}"),
            )
            grouped = (
                frame.groupby(group_col, dropna=False)[value_col]
                .agg(aggregation)
                .sort_values(ascending=False)
                .reset_index(name=aggregation)
            )
            st.dataframe(grouped, width="stretch", hide_index=True)

    def _chart_state_key(self, studio: SurveyAnalyticsStudio, dataset_id: str) -> str:
        return self._k(str(studio.analysis_dir), f"charts.specs.{dataset_id}")

    def _get_chart_specs(self, studio: SurveyAnalyticsStudio, dataset_id: str) -> list[ChartSpec]:
        key = self._chart_state_key(studio, dataset_id)
        values = st.session_state.get(key)
        if values is None:
            values = [spec.model_dump(mode="json") for spec in studio.charts.list_specs(dataset_id)]

        mapping_key = self._k(str(studio.analysis_dir), f"dataset.mapping_summary.{dataset_id}")
        mapping_summary = st.session_state.get(mapping_key, {})
        if not isinstance(mapping_summary, dict) or not mapping_summary:
            mapping_summary = studio.datasets.mapping_summary(dataset_id)
        aliases = {
            str(source): str(target)
            for source, target in dict(mapping_summary.get("column_aliases") or {}).items()
            if source and target
        }

        specs: list[ChartSpec] = []
        changed = False
        for value in values:
            try:
                payload = dict(value) if isinstance(value, dict) else value.model_dump(mode="json")
                for field in ("x", "y", "color"):
                    current = payload.get(field)
                    replacement = aliases.get(str(current)) if current not in {None, ""} else None
                    if replacement and replacement != current:
                        payload[field] = replacement
                        changed = True
                specs.append(ChartSpec.model_validate(payload))
            except Exception:
                continue
        if changed or key not in st.session_state:
            st.session_state[key] = [spec.model_dump(mode="json") for spec in specs]
        return specs

    def _set_chart_specs(self, studio: SurveyAnalyticsStudio, dataset_id: str, specs: list[ChartSpec]) -> None:
        st.session_state[self._chart_state_key(studio, dataset_id)] = [spec.model_dump(mode="json") for spec in specs]

    def _render_charts(self, studio: SurveyAnalyticsStudio) -> None:
        dataset_id, original, metadata = self._dataset_picker(studio, key_suffix="charts")
        if dataset_id is None or original is None:
            return
        selected, _, _ = self._get_selection(studio, dataset_id, original)
        use_selection = st.toggle(
            _tr("Use current data selection"),
            value=True,
            key=self._k(str(studio.analysis_dir), f"charts.selection.{dataset_id}"),
        )
        frame = selected if use_selection else original
        columns = list(map(str, frame.columns))
        column_labels = self._column_labels(metadata, columns)

        def format_column(value: str | None) -> str:
            if value in {None, ""}:
                return _tr("None")
            return str(column_labels.get(str(value)) or value)

        specs = self._get_chart_specs(studio, dataset_id)
        controls = st.columns([1, 1, 2])
        if controls[0].button(
            _tr("Automatic suggestions"),
            width="stretch",
            key=self._k(str(studio.analysis_dir), f"charts.recommend.{dataset_id}"),
        ):
            specs = studio.charts.recommend(frame, column_labels=column_labels)
            self._set_chart_specs(studio, dataset_id, specs)
            st.rerun()
        if controls[1].button(
            _tr("Clear"), width="stretch", key=self._k(str(studio.analysis_dir), f"charts.clear.{dataset_id}")
        ):
            self._set_chart_specs(studio, dataset_id, [])
            st.rerun()
        goal = controls[2].text_input(
            _tr("AI goal"),
            placeholder=_tr("For example, show satisfaction differences between industries"),
            key=self._k(str(studio.analysis_dir), f"charts.ai.goal.{dataset_id}"),
        )
        if st.button(
            _tr("Suggest charts with AI"),
            disabled=not goal.strip(),
            key=self._k(str(studio.analysis_dir), f"charts.ai.{dataset_id}"),
        ):
            profile = self._profile(studio, frame, dataset_id)
            try:
                plan = studio.ai.plan_charts(goal, ProfilingService.compact_context(profile))
                specs = plan.charts or studio.charts.recommend(frame, column_labels=column_labels)
                self._set_chart_specs(studio, dataset_id, specs)
                st.success(plan.explanation)
                st.rerun()
            except Exception as exc:
                st.error(str(exc))
        with st.expander(_tr("Add a custom chart"), expanded=not specs):
            chart_type = st.selectbox(
                _tr("Type"),
                [item.value for item in ChartType],
                format_func=lambda value: _choice_label(value, _CHART_TYPE_LABELS),
                key=self._k(str(studio.analysis_dir), f"chart.new.type.{dataset_id}"),
            )
            x = st.selectbox(
                _tr("X axis"),
                [None] + columns,
                format_func=format_column,
                key=self._k(str(studio.analysis_dir), f"chart.new.x.{dataset_id}"),
            )
            y = st.selectbox(
                _tr("Y axis"),
                [None] + columns,
                format_func=format_column,
                key=self._k(str(studio.analysis_dir), f"chart.new.y.{dataset_id}"),
            )
            color = st.selectbox(
                _tr("Series / color"),
                [None] + columns,
                format_func=format_column,
                key=self._k(str(studio.analysis_dir), f"chart.new.color.{dataset_id}"),
            )
            aggregation = st.selectbox(
                _tr("Aggregation"),
                ["count", "sum", "mean", "median", "min", "max", "none"],
                format_func=lambda value: _choice_label(value, _AGGREGATION_LABELS),
                key=self._k(str(studio.analysis_dir), f"chart.new.agg.{dataset_id}"),
            )
            title = st.text_input(
                _tr("Title"),
                value=_tr("New chart"),
                key=self._k(str(studio.analysis_dir), f"chart.new.title.{dataset_id}"),
            )
            axis_col1, axis_col2 = st.columns(2)
            x_axis_title = axis_col1.text_input(
                _tr("X-axis description"),
                value="",
                placeholder=_tr("Automatic from the selected column and aggregation"),
                key=self._k(str(studio.analysis_dir), f"chart.new.x_title.{dataset_id}"),
            )
            y_axis_title = axis_col2.text_input(
                _tr("Y-axis description"),
                value="",
                placeholder=_tr("Automatic from the selected column and aggregation"),
                key=self._k(str(studio.analysis_dir), f"chart.new.y_title.{dataset_id}"),
            )
            if st.button(_tr("Add chart"), key=self._k(str(studio.analysis_dir), f"chart.new.add.{dataset_id}")):
                specs.append(
                    ChartSpec(
                        title=title,
                        chart_type=chart_type,
                        x=x,
                        y=y,
                        color=color,
                        x_axis_title=x_axis_title,
                        y_axis_title=y_axis_title,
                        aggregation=aggregation,
                    )
                )
                self._set_chart_specs(studio, dataset_id, specs)
                st.rerun()
        if not specs:
            st.info(_tr("No charts are available. Use automatic suggestions or the chart builder."))
            return
        remove_id = None
        for spec in specs:
            with st.container(border=True):
                h1, h2, h3 = st.columns([5, 1, 1])
                h1.subheader(spec.title)
                if h2.button(
                    _tr("Save"), key=self._k(str(studio.analysis_dir), f"chart.save.{dataset_id}.{spec.chart_id}")
                ):
                    studio.charts.save_spec(spec, dataset_id=dataset_id)
                    st.success(_tr("The chart specification was saved."))
                if h3.button(
                    _tr("Delete"), key=self._k(str(studio.analysis_dir), f"chart.remove.{dataset_id}.{spec.chart_id}")
                ):
                    remove_id = spec.chart_id
                try:
                    figure = studio.charts.build(frame, spec, column_labels=column_labels)
                    st.plotly_chart(
                        figure,
                        width="stretch",
                        key=self._k(str(studio.analysis_dir), f"chart.figure.{dataset_id}.{spec.chart_id}"),
                        theme=None,
                    )
                except Exception as exc:
                    st.error(str(exc))
                if spec.explanation:
                    st.caption(spec.explanation)
                with st.expander(_tr("Edit chart titles and descriptions"), expanded=False):
                    with st.form(
                        key=self._k(
                            str(studio.analysis_dir),
                            f"chart.edit.form.{dataset_id}.{spec.chart_id}",
                        )
                    ):
                        edited_title = st.text_input(
                            _tr("Chart title"),
                            value=spec.title,
                            key=self._k(
                                str(studio.analysis_dir),
                                f"chart.edit.title.{dataset_id}.{spec.chart_id}",
                            ),
                        )
                        ec1, ec2 = st.columns(2)
                        edited_x_title = ec1.text_input(
                            _tr("X-axis description"),
                            value=spec.x_axis_title,
                            placeholder=_tr("Leave empty to derive it automatically"),
                            key=self._k(
                                str(studio.analysis_dir),
                                f"chart.edit.x_title.{dataset_id}.{spec.chart_id}",
                            ),
                        )
                        edited_y_title = ec2.text_input(
                            _tr("Y-axis description"),
                            value=spec.y_axis_title,
                            placeholder=_tr("Leave empty to derive it automatically"),
                            key=self._k(
                                str(studio.analysis_dir),
                                f"chart.edit.y_title.{dataset_id}.{spec.chart_id}",
                            ),
                        )
                        edited_legend_title = st.text_input(
                            _tr("Legend description"),
                            value=spec.legend_title,
                            placeholder=_tr("Leave empty to use the grouping column name"),
                            key=self._k(
                                str(studio.analysis_dir),
                                f"chart.edit.legend_title.{dataset_id}.{spec.chart_id}",
                            ),
                        )
                        edited_explanation = st.text_area(
                            _tr("Chart explanation"),
                            value=spec.explanation,
                            height=90,
                            key=self._k(
                                str(studio.analysis_dir),
                                f"chart.edit.explanation.{dataset_id}.{spec.chart_id}",
                            ),
                        )
                        apply_chart_edit = st.form_submit_button(
                            _tr("Apply chart descriptions"),
                            width="stretch",
                        )
                    if apply_chart_edit:
                        updated_payload = spec.model_dump(mode="json") | {
                            "title": str(edited_title or "").strip() or spec.title,
                            "x_axis_title": str(edited_x_title or "").strip(),
                            "y_axis_title": str(edited_y_title or "").strip(),
                            "legend_title": str(edited_legend_title or "").strip(),
                            "explanation": str(edited_explanation or "").strip(),
                        }
                        updated_spec = ChartSpec.model_validate(updated_payload)
                        self._set_chart_specs(
                            studio,
                            dataset_id,
                            [updated_spec if item.chart_id == spec.chart_id else item for item in specs],
                        )
                        st.rerun()
        if remove_id:
            self._set_chart_specs(studio, dataset_id, [spec for spec in specs if spec.chart_id != remove_id])
            st.rerun()

    @staticmethod
    def _editor_text(value: Any) -> str:
        if value is None:
            return ""
        try:
            if pd.isna(value):
                return ""
        except (TypeError, ValueError):
            pass
        return str(value).strip()

    @staticmethod
    def _tree_from_selection(definition: dict[str, Any] | None) -> dict[str, Any] | None:
        if not isinstance(definition, dict):
            return None
        for key in ("tree", "condition_tree"):
            value = definition.get(key)
            if isinstance(value, dict):
                return value
        nested = definition.get("definition")
        return SurveyStudioWorkspace._tree_from_selection(nested if isinstance(nested, dict) else None)

    @staticmethod
    def _chart_editor_rows(specs: list[ChartSpec]) -> list[dict[str, Any]]:
        return [
            {
                "enabled": True,
                "order": index * 10,
                "chart_id": spec.chart_id,
                "title": spec.title,
                "chart_type": _choice_label(
                    getattr(spec.chart_type, "value", str(spec.chart_type)),
                    _CHART_TYPE_LABELS,
                ),
                "x": spec.x or "",
                "y": spec.y or "",
                "color": spec.color or "",
                "x_axis_title": spec.x_axis_title,
                "y_axis_title": spec.y_axis_title,
                "legend_title": spec.legend_title,
                "aggregation": _choice_label(spec.aggregation, _AGGREGATION_LABELS),
                "orientation": _choice_label(spec.orientation, _ORIENTATION_LABELS),
                "top_n": spec.top_n,
                "explanation": spec.explanation,
            }
            for index, spec in enumerate(specs, start=1)
        ]

    def _parse_chart_editor(
        self,
        rows: pd.DataFrame,
        *,
        columns: list[str],
    ) -> tuple[list[ChartSpec], list[str]]:
        output: list[tuple[int, ChartSpec]] = []
        errors: list[str] = []
        known = set(columns)
        for row_number, row in enumerate(rows.to_dict(orient="records"), start=1):
            if row.get("enabled", True) is False:
                continue
            title = self._editor_text(row.get("title"))
            if not title and not self._editor_text(row.get("x")) and not self._editor_text(row.get("y")):
                continue
            payload = {
                "chart_id": self._editor_text(row.get("chart_id")) or f"chart_{uuid4().hex[:12]}",
                "title": title or _tr("Chart {number}", number=row_number),
                "chart_type": _choice_value(
                    self._editor_text(row.get("chart_type")), _CHART_TYPE_LABELS
                ) or ChartType.BAR.value,
                "x": self._editor_text(row.get("x")) or None,
                "y": self._editor_text(row.get("y")) or None,
                "color": self._editor_text(row.get("color")) or None,
                "x_axis_title": self._editor_text(row.get("x_axis_title")),
                "y_axis_title": self._editor_text(row.get("y_axis_title")),
                "legend_title": self._editor_text(row.get("legend_title")),
                "aggregation": _choice_value(
                    self._editor_text(row.get("aggregation")), _AGGREGATION_LABELS
                ) or "count",
                "orientation": _choice_value(
                    self._editor_text(row.get("orientation")), _ORIENTATION_LABELS
                ) or "v",
                "top_n": int(float(row.get("top_n") or 20)),
                "explanation": self._editor_text(row.get("explanation")),
            }
            unknown = [str(payload[key]) for key in ("x", "y", "color") if payload[key] and payload[key] not in known]
            if known and unknown:
                errors.append(
                    _tr(
                        "Chart '{title}' uses columns that are not present in the selected source: {columns}.",
                        title=payload["title"],
                        columns=", ".join(unknown),
                    )
                )
                continue
            try:
                output.append((int(float(row.get("order") or row_number * 10)), ChartSpec.model_validate(payload)))
            except Exception as exc:
                errors.append(_tr("Chart row {number} is invalid: {error}", number=row_number, error=exc))
        output.sort(key=lambda item: (item[0], item[1].title.casefold()))
        return [spec for _, spec in output], errors

    @staticmethod
    def _merged_template_sections(template: ReportTemplate) -> list[ReportSection]:
        current = {section.key: section.model_copy(deep=True) for section in template.sections}
        for section in ReportTemplate(owner_id=template.owner_id).sections:
            current.setdefault(section.key, section.model_copy(deep=True))
        return sorted(current.values(), key=lambda item: (item.order, item.title.casefold()))

    def _parse_section_editor(self, rows: pd.DataFrame) -> tuple[list[ReportSection], list[str]]:
        output: list[ReportSection] = []
        errors: list[str] = []
        used_keys: set[str] = set()
        for row_number, row in enumerate(rows.to_dict(orient="records"), start=1):
            key = safe_id(self._editor_text(row.get("key")), fallback="")
            title = self._editor_text(row.get("title"))
            if not key and not title:
                continue
            if not key:
                key = safe_id(title, fallback=f"section_{row_number}")
            if key in used_keys:
                errors.append(_tr("The section key '{key}' is duplicated.", key=key))
                continue
            used_keys.add(key)
            try:
                output.append(
                    ReportSection(
                        key=key,
                        title=title or key,
                        enabled=bool(row.get("enabled", True)),
                        instructions=self._editor_text(row.get("instructions")),
                        order=int(float(row.get("order") or row_number * 10)),
                    )
                )
            except Exception as exc:
                errors.append(_tr("Section row {number} is invalid: {error}", number=row_number, error=exc))
        output.sort(key=lambda item: (item.order, item.title.casefold()))
        return output, errors

    def _apply_report_scope(
        self,
        studio: SurveyAnalyticsStudio,
        *,
        frame: pd.DataFrame,
        current_selection: pd.DataFrame,
        current_description: str,
        current_definition: dict[str, Any],
        template_definition: dict[str, Any],
        template_description: str,
        mode: str,
    ) -> tuple[pd.DataFrame, str, dict[str, Any], str | None]:
        if mode == "full":
            return frame.copy(), _tr("Full dataset"), {}, None
        if mode == "current":
            common = current_selection.index.intersection(frame.index)
            return frame.loc[common].copy(), current_description, deepcopy(current_definition), None
        try:
            tree = self._tree_from_selection(template_definition)
            if tree:
                from survey_studio.condition_tree import tree_to_mask, tree_to_natural

                mask = tree_to_mask(frame, tree)
                description = str(
                    template_definition.get("natural_language") or template_description or tree_to_natural(tree)
                )
                return frame.loc[mask].copy(), description, deepcopy(template_definition), None
            legacy = template_definition.get("filter") if isinstance(template_definition, dict) else None
            if isinstance(legacy, dict):
                return (
                    studio.filters.apply(frame, legacy),
                    str(template_description or _tr("Filter saved in the template")),
                    deepcopy(template_definition),
                    None,
                )
            return (
                frame.copy(),
                _tr("Full dataset"),
                {},
                _tr("The selected template does not contain a reusable filter."),
            )
        except Exception as exc:
            return frame.iloc[0:0].copy(), str(template_description), deepcopy(template_definition), str(exc)

    def _render_reports(self, studio: SurveyAnalyticsStudio) -> None:
        user = self._current_user(studio)
        dataset_id, original, metadata = self._dataset_picker(studio, key_suffix="reports")
        if dataset_id is None or original is None:
            return
        dataset_label = (
            str(metadata.get("display_name") or studio.datasets.display_name(metadata)) if metadata else dataset_id
        )

        templates = studio.repository.list_templates(user.user_id)
        if not templates:
            templates = [studio.reports.default_template(user.user_id)]
        template_options = [template.template_id for template in templates]
        legacy_template_key = self._k(str(studio.analysis_dir), f"report.template.{dataset_id}")
        template_selection_key = self._k(
            str(studio.analysis_dir),
            f"report.template.selection.{dataset_id}",
        )
        if template_selection_key not in st.session_state:
            legacy_selection = str(st.session_state.get(legacy_template_key) or "")
            st.session_state[template_selection_key] = (
                legacy_selection if legacy_selection in template_options else template_options[0]
            )
        canonical_template_id = str(st.session_state.get(template_selection_key) or "")
        if canonical_template_id not in template_options:
            canonical_template_id = template_options[0]
            st.session_state[template_selection_key] = canonical_template_id
        option_revision = self._hash("|".join(template_options))
        template_selector_key = self._k(
            str(studio.analysis_dir),
            f"report.template.selector.{dataset_id}.{option_revision}",
        )
        template_id = st.selectbox(
            _tr("Report template"),
            options=template_options,
            index=template_options.index(canonical_template_id),
            format_func=lambda value: next(t.name for t in templates if t.template_id == value),
            key=template_selector_key,
            help=_tr(
                "A template stores sections, charts, filter, editable text, source contract and evaluator profile."
            ),
        )
        if template_id != canonical_template_id:
            st.session_state[template_selection_key] = template_id
        template = next(item for item in templates if item.template_id == template_id).model_copy(deep=True)
        # A template can be updated in place.  Include its complete revision in
        # widget keys so Streamlit does not keep stale titles, mappings, charts
        # or draft text from an older version with the same template_id.
        template_revision = self._hash(template.model_dump_json())
        context_seed = f"{template.template_id}.{dataset_id}.{template_revision}"

        st.subheader(_tr("1. Source and template compatibility"))
        st.caption(
            _tr(
                "Selected source: {source}. The application compares it with the source contract saved in the template.",
                source=dataset_label,
            )
        )
        automatic = analyze_template_compatibility(
            studio.analysis_dir,
            template=template,
            target_dataset_id=dataset_id,
            target_frame=original,
            target_metadata=metadata,
        )
        manual_bindings: dict[str, str] = {}
        if automatic.suggestions:
            binding_frame = pd.DataFrame([item.as_dict() for item in automatic.suggestions])
            binding_signature = self._hash(
                json.dumps(
                    {
                        "template": template.template_id,
                        "contract": (
                            template.source_contract.model_dump(mode="json") if template.source_contract else {}
                        ),
                        "fingerprint": template.source_contract.schema_fingerprint if template.source_contract else "",
                        "target": [
                            {"name": str(column), "dtype": str(original[column].dtype)} for column in original.columns
                        ],
                        "schema_mapping": {
                            "id": str((automatic.target_schema_mapping or {}).get("mapping_id") or ""),
                            "name": str((automatic.target_schema_mapping or {}).get("mapping_name") or ""),
                            "updated_at": str((automatic.target_schema_mapping or {}).get("updated_at") or ""),
                        },
                        "value_mapping": {
                            "id": str((automatic.target_value_mapping or {}).get("mapping_id") or ""),
                            "name": str((automatic.target_value_mapping or {}).get("mapping_name") or ""),
                            "updated_at": str((automatic.target_value_mapping or {}).get("updated_at") or ""),
                        },
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
            )
            with st.expander(_tr("Column mapping: template → selected source"), expanded=not automatic.ready):
                st.caption(
                    _tr(
                        "Required fields are matched first. Change any target column manually when the suggestion is not correct."
                    )
                )
                edited_bindings = st.data_editor(
                    binding_frame,
                    hide_index=True,
                    width="stretch",
                    disabled=[
                        "source_column",
                        "score",
                        "method",
                        "required",
                        "expected_type",
                        "actual_type",
                        "used_by",
                        "alternatives",
                    ],
                    column_config={
                        "source_column": st.column_config.TextColumn(_tr("Template field")),
                        "target_column": st.column_config.SelectboxColumn(
                            _tr("Target field"), options=[""] + [str(column) for column in original.columns]
                        ),
                        "required": st.column_config.CheckboxColumn(_tr("Required")),
                        "score": st.column_config.NumberColumn(_tr("Automatic match"), format="%.3f"),
                        "method": st.column_config.TextColumn(_tr("Automatic method")),
                        "actual_type": st.column_config.TextColumn(_tr("Suggested target type")),
                        "used_by": st.column_config.TextColumn(_tr("Used by")),
                    },
                    key=self._k(
                        str(studio.analysis_dir),
                        f"report.bindings.{context_seed}.{binding_signature}",
                    ),
                )
            automatic_targets = {item.source_column: item.target_column for item in automatic.suggestions}
            edited_target_rows: dict[str, str] = {}
            for row in edited_bindings.to_dict(orient="records"):
                source_column = self._editor_text(row.get("source_column"))
                target_column = self._editor_text(row.get("target_column"))
                if source_column:
                    edited_target_rows[source_column] = target_column
            if any(target != automatic_targets.get(source, "") for source, target in edited_target_rows.items()):
                # Once any row is edited, freeze the complete table exactly as
                # shown.  Re-running the automatic matcher for untouched rows
                # could otherwise move another field after the edited row has
                # consumed its previous target.  Empty values are intentional
                # and expose dependent elements as unresolved.
                manual_bindings = edited_target_rows
        compatibility = analyze_template_compatibility(
            studio.analysis_dir,
            template=template,
            target_dataset_id=dataset_id,
            target_frame=original,
            target_metadata=metadata,
            manual_bindings=manual_bindings,
        )
        bindings = compatibility.bindings
        issue_rows = [issue.as_dict() for issue in compatibility.issues]
        if issue_rows:
            blocking_count = sum(bool(row.get("blocking")) for row in issue_rows)
            warning_count = sum(row.get("severity") == "warning" for row in issue_rows)
            m1, m2, m3 = st.columns(3)
            m1.metric(_tr("Mapped fields"), len(bindings))
            m2.metric(_tr("Blocking incompatibilities"), blocking_count)
            m3.metric(_tr("Warnings"), warning_count)
            with st.expander(_tr("Compatibility report"), expanded=bool(blocking_count or warning_count)):
                if manual_bindings:
                    st.caption(_tr("Final mapping after manual changes"))
                    st.dataframe(
                        pd.DataFrame([item.as_dict() for item in compatibility.suggestions]),
                        hide_index=True,
                        width="stretch",
                    )
                st.dataframe(pd.DataFrame(issue_rows), hide_index=True, width="stretch")
        else:
            st.success(_tr("The template is compatible with the selected source."))

        blocking_issues = [issue for issue in compatibility.issues if issue.blocking]
        acknowledge_blocking = False
        if blocking_issues:
            st.error(
                _tr(
                    "The template contains elements that cannot be mapped automatically. Correct the mapping, change dependent elements below, or explicitly accept generation with omissions."
                )
            )
            acknowledge_blocking = st.checkbox(
                _tr("I accept unresolved incompatibilities and understand that some elements may be omitted"),
                key=self._k(str(studio.analysis_dir), f"report.compatibility_override.{context_seed}"),
            )

        adapted_selection = adapt_selection_definition(template.selection_definition, bindings)
        adapted_text_defaults = adapt_text_content(template.text_defaults, bindings)
        chart_source = (
            template.chart_specs
            if template.source_contract is not None
            else template.chart_specs or self._get_chart_specs(studio, dataset_id)
        )
        adapted_chart_defaults = adapt_chart_specs(chart_source, bindings)
        binding_signature = self._hash(json.dumps(bindings, ensure_ascii=False, sort_keys=True))
        editor_context = f"{context_seed}.{binding_signature}"

        has_saved_value_rules = bool(
            template.source_contract and any(column.value_mapping_rules for column in template.source_contract.columns)
        )
        apply_saved_values = st.toggle(
            _tr("Apply value mappings stored in the template"),
            value=bool(
                has_saved_value_rules and template.source_contract and template.source_contract.value_mappings_applied
            ),
            disabled=not has_saved_value_rules,
            key=self._k(str(studio.analysis_dir), f"report.value_mapping.{editor_context}"),
            help=_tr("The original dataset is not changed. Mapping is applied only to the report working copy."),
        )
        working_original = original.copy()
        value_mapping_messages: list[str] = []
        if apply_saved_values:
            working_original, value_mapping_messages = apply_template_value_mappings(
                original, template.source_contract, bindings
            )
            if value_mapping_messages:
                with st.expander(_tr("Applied value mappings"), expanded=False):
                    for message in value_mapping_messages:
                        st.write(message)

        current_selection, current_description, current_definition = self._get_selection(studio, dataset_id, original)
        has_template_filter = bool(
            self._tree_from_selection(adapted_selection)
            or (isinstance(adapted_selection, dict) and isinstance(adapted_selection.get("filter"), dict))
        )
        scope_options = ["template", "current", "full"] if has_template_filter else ["current", "full"]
        scope_mode = st.radio(
            _tr("Rows included in the report"),
            options=scope_options,
            horizontal=True,
            format_func=lambda value: {
                "template": _tr("Filter saved in template"),
                "current": _tr("Current selection from Filters"),
                "full": _tr("Full selected source"),
            }[value],
            key=self._k(str(studio.analysis_dir), f"report.scope.{editor_context}"),
        )
        frame, filter_description, selection_definition, selection_error = self._apply_report_scope(
            studio,
            frame=working_original,
            current_selection=current_selection,
            current_description=current_description,
            current_definition=current_definition,
            template_definition=adapted_selection,
            template_description=template.filter_description,
            mode=scope_mode,
        )
        if selection_error:
            st.error(_tr("Could not apply the selected report filter: {error}", error=selection_error))
        r1, r2, r3 = st.columns(3)
        r1.metric(_tr("Source rows"), len(original))
        r2.metric(_tr("Report rows"), len(frame))
        r3.metric(_tr("Columns"), len(frame.columns))
        st.caption(_tr("Report selection: {description}", description=filter_description))

        st.subheader(_tr("2. Report structure and visual elements"))
        title = st.text_input(
            _tr("Report title"),
            value=template.default_title or _tr("Report — {dataset}", dataset=dataset_label),
            key=self._k(str(studio.analysis_dir), f"report.title.{editor_context}"),
        )
        description = st.text_area(
            _tr("Goal and description"),
            value=template.default_description or template.description or _tr("Survey results analysis."),
            key=self._k(str(studio.analysis_dir), f"report.description.{editor_context}"),
            height=100,
        )
        with st.expander(_tr("Format, sections and section instructions"), expanded=False):
            f1, f2, f3 = st.columns(3)
            language = f1.selectbox(
                _tr("Language"),
                ["pl", "en", "de"],
                index=["pl", "en", "de"].index(template.language) if template.language in {"pl", "en", "de"} else 0,
                key=self._k(str(studio.analysis_dir), f"report.language.{editor_context}"),
            )
            theme_values = list(REPORT_THEME_KEYS)
            theme = f2.selectbox(
                _tr("Theme"),
                theme_values,
                index=theme_values.index(template.theme) if template.theme in theme_values else 0,
                format_func=lambda value: _tr(get_report_theme(value).label),
                key=self._k(str(studio.analysis_dir), f"report.theme.{editor_context}"),
                help=_tr("The theme changes typography, density, colours and visual emphasis without changing report data or section content."),
            )
            f2.caption(_tr(get_report_theme(theme).description))
            include_raw_table = f3.toggle(
                _tr("Include a data sample"),
                value=template.include_raw_table,
                key=self._k(str(studio.analysis_dir), f"report.raw_table.{editor_context}"),
            )
            section_rows = pd.DataFrame(
                [section.model_dump(mode="json") for section in self._merged_template_sections(template)]
            )
            section_editor = st.data_editor(
                section_rows,
                num_rows="fixed",
                hide_index=True,
                width="stretch",
                disabled=["key"],
                column_config={
                    "enabled": st.column_config.CheckboxColumn(_tr("Enabled")),
                    "order": st.column_config.NumberColumn(_tr("Order"), step=10),
                    "key": st.column_config.TextColumn(_tr("Key")),
                    "title": st.column_config.TextColumn(_tr("Visible section title")),
                    "instructions": st.column_config.TextColumn(_tr("Instructions for this section")),
                },
                key=self._k(str(studio.analysis_dir), f"report.sections.{editor_context}"),
            )
        sections, section_errors = self._parse_section_editor(section_editor)
        for error in section_errors:
            st.warning(error)

        with st.expander(_tr("Charts included in this report"), expanded=bool(adapted_chart_defaults)):
            st.caption(
                _tr(
                    "Every chart can be changed independently from the Charts tab. Disable it, change columns, aggregation, title or explanation."
                )
            )
            chart_rows = pd.DataFrame(self._chart_editor_rows(adapted_chart_defaults))
            if chart_rows.empty:
                chart_rows = pd.DataFrame(
                    columns=[
                        "enabled",
                        "order",
                        "chart_id",
                        "title",
                        "chart_type",
                        "x",
                        "y",
                        "color",
                        "x_axis_title",
                        "y_axis_title",
                        "legend_title",
                        "aggregation",
                        "orientation",
                        "top_n",
                        "explanation",
                    ]
                )
            chart_editor = st.data_editor(
                chart_rows,
                num_rows="dynamic",
                hide_index=True,
                width="stretch",
                column_config={
                    "enabled": st.column_config.CheckboxColumn(_tr("Enabled"), default=True),
                    "order": st.column_config.NumberColumn(_tr("Order"), step=10),
                    "chart_id": st.column_config.TextColumn("ID"),
                    "chart_type": st.column_config.SelectboxColumn(
                        _tr("Chart type"),
                        options=[_choice_label(item.value, _CHART_TYPE_LABELS) for item in ChartType]
                    ),
                    "x": st.column_config.SelectboxColumn(_tr("X"), options=[""] + list(map(str, frame.columns))),
                    "y": st.column_config.SelectboxColumn(_tr("Y"), options=[""] + list(map(str, frame.columns))),
                    "color": st.column_config.SelectboxColumn(
                        _tr("Color / group"), options=[""] + list(map(str, frame.columns))
                    ),
                    "x_axis_title": st.column_config.TextColumn(_tr("X-axis description")),
                    "y_axis_title": st.column_config.TextColumn(_tr("Y-axis description")),
                    "legend_title": st.column_config.TextColumn(_tr("Legend description")),
                    "aggregation": st.column_config.SelectboxColumn(
                        _tr("Aggregation"),
                        options=[_choice_label(value, _AGGREGATION_LABELS) for value in _AGGREGATION_LABELS]
                    ),
                    "orientation": st.column_config.SelectboxColumn(
                        _tr("Orientation"),
                        options=[_choice_label(value, _ORIENTATION_LABELS) for value in _ORIENTATION_LABELS],
                    ),
                    "top_n": st.column_config.NumberColumn(_tr("Top N"), min_value=1, max_value=1000),
                },
                key=self._k(str(studio.analysis_dir), f"report.charts.{editor_context}"),
            )
        chart_specs, chart_errors = self._parse_chart_editor(chart_editor, columns=list(map(str, frame.columns)))
        for error in chart_errors:
            st.warning(error)
        st.caption(_tr("Charts ready for the report: {count}", count=len(chart_specs)))

        st.subheader(_tr("3. Evaluator profile and analytical perspective"))
        evaluator_profiles = studio.repository.list_evaluator_profiles(user.user_id)
        if not evaluator_profiles:
            evaluator_profiles = [studio.reports.default_evaluator_profile(user.user_id)]
        profile_by_id = {profile.evaluator_id: profile for profile in evaluator_profiles}
        snapshot_profile: EvaluatorProfile | None = None
        if template.evaluator_profile_snapshot:
            try:
                snapshot_profile = EvaluatorProfile.model_validate(template.evaluator_profile_snapshot)
                profile_by_id.setdefault(snapshot_profile.evaluator_id, snapshot_profile)
            except Exception:
                snapshot_profile = None
        evaluator_ids = list(profile_by_id)
        preferred_evaluator = (
            template.evaluator_profile_id if template.evaluator_profile_id in evaluator_ids else evaluator_ids[0]
        )
        evaluator_id = st.selectbox(
            _tr("Evaluator profile"),
            options=evaluator_ids,
            index=evaluator_ids.index(preferred_evaluator),
            format_func=lambda value: profile_by_id[value].name,
            key=self._k(str(studio.analysis_dir), f"report.evaluator.{editor_context}"),
        )
        base_evaluator = profile_by_id[evaluator_id]
        with st.expander(_tr("Customize the evaluator for this report"), expanded=False):
            e1, e2 = st.columns(2)
            evaluator_name = e1.text_input(
                _tr("Profile name"),
                value=base_evaluator.name,
                key=self._k(str(studio.analysis_dir), f"report.eval.name.{editor_context}.{evaluator_id}"),
            )
            evaluator_role = e2.text_input(
                _tr("Role"),
                value=base_evaluator.role,
                key=self._k(str(studio.analysis_dir), f"report.eval.role.{editor_context}.{evaluator_id}"),
            )
            evaluator_perspective = st.text_area(
                _tr("Perspective and evaluation criteria"),
                value=base_evaluator.perspective,
                key=self._k(str(studio.analysis_dir), f"report.eval.perspective.{editor_context}.{evaluator_id}"),
            )
            e3, e4 = st.columns(2)
            target_audience = e3.text_input(
                _tr("Target audience"),
                value=base_evaluator.target_audience,
                key=self._k(str(studio.analysis_dir), f"report.eval.audience.{editor_context}.{evaluator_id}"),
            )
            decision_context = e4.text_input(
                _tr("Decision context"),
                value=base_evaluator.decision_context,
                key=self._k(str(studio.analysis_dir), f"report.eval.decision.{editor_context}.{evaluator_id}"),
            )
            priorities_text = st.text_area(
                _tr("Priorities — one per line"),
                value="\n".join(base_evaluator.priorities),
                key=self._k(str(studio.analysis_dir), f"report.eval.priorities.{editor_context}.{evaluator_id}"),
            )
            e5, e6, e7 = st.columns(3)
            tone_options = ["neutral", "executive", "critical", "supportive", "technical"]
            tone = e5.selectbox(
                _tr("Tone"),
                tone_options,
                index=tone_options.index(base_evaluator.tone),
                key=self._k(str(studio.analysis_dir), f"report.eval.tone.{editor_context}.{evaluator_id}"),
            )
            evidence_options = ["exploratory", "balanced", "strict"]
            evidence_standard = e6.selectbox(
                _tr("Evidence standard"),
                evidence_options,
                index=evidence_options.index(base_evaluator.evidence_standard),
                key=self._k(str(studio.analysis_dir), f"report.eval.evidence.{editor_context}.{evaluator_id}"),
            )
            risk_options = ["conservative", "balanced", "opportunity"]
            risk_attitude = e7.selectbox(
                _tr("Risk attitude"),
                risk_options,
                index=risk_options.index(base_evaluator.risk_attitude),
                key=self._k(str(studio.analysis_dir), f"report.eval.risk.{editor_context}.{evaluator_id}"),
            )
            e8, e9, e10 = st.columns(3)
            require_counterarguments = e8.toggle(
                _tr("Require counterarguments"),
                value=base_evaluator.require_counterarguments,
                key=self._k(str(studio.analysis_dir), f"report.eval.counter.{editor_context}.{evaluator_id}"),
            )
            require_confidence = e9.toggle(
                _tr("Require confidence assessment"),
                value=base_evaluator.require_confidence,
                key=self._k(str(studio.analysis_dir), f"report.eval.confidence.{editor_context}.{evaluator_id}"),
            )
            minimum_evidence_points = e10.number_input(
                _tr("Minimum evidence points"),
                min_value=0,
                max_value=20,
                value=int(base_evaluator.minimum_evidence_points),
                key=self._k(str(studio.analysis_dir), f"report.eval.minimum.{editor_context}.{evaluator_id}"),
            )
            custom_instructions = st.text_area(
                _tr("Additional instructions for AI / local interpretation"),
                value=base_evaluator.custom_instructions,
                key=self._k(str(studio.analysis_dir), f"report.eval.instructions.{editor_context}.{evaluator_id}"),
            )
        evaluator = base_evaluator.model_copy(
            update={
                "name": evaluator_name,
                "role": evaluator_role,
                "perspective": evaluator_perspective,
                "target_audience": target_audience,
                "decision_context": decision_context,
                "priorities": split_lines(priorities_text),
                "tone": tone,
                "evidence_standard": evidence_standard,
                "risk_attitude": risk_attitude,
                "require_counterarguments": require_counterarguments,
                "require_confidence": require_confidence,
                "minimum_evidence_points": int(minimum_evidence_points),
                "custom_instructions": custom_instructions,
            }
        )
        st.caption(
            _tr(
                "Interpretation perspective: {role}; audience: {audience}; evidence standard: {standard}.",
                role=evaluator.role,
                audience=evaluator.target_audience,
                standard=evaluator.evidence_standard,
            )
        )

        st.subheader(_tr("4. Editable report text and conclusions"))
        generation_context_signature = self._hash(
            json.dumps(
                {
                    "dataset_id": dataset_id,
                    "rows": len(frame),
                    "columns": [{"name": str(column), "dtype": str(frame[column].dtype)} for column in frame.columns],
                    "selection": selection_definition,
                    "filter_description": filter_description,
                    "report_goal": description,
                    "charts": [spec.model_dump(mode="json") for spec in chart_specs],
                    "evaluator": evaluator.model_dump(mode="json"),
                },
                ensure_ascii=False,
                sort_keys=True,
                default=str,
            )
        )
        draft_key = self._k(
            str(studio.analysis_dir),
            f"report.draft.{editor_context}.{evaluator_id}",
        )
        if draft_key not in st.session_state:
            st.session_state[draft_key] = {
                "content": adapted_text_defaults.model_dump(mode="json"),
                "revision": 0,
                "source": "manual" if any(adapted_text_defaults.model_dump(mode="json").values()) else "local",
                "provider": "",
                "model": "",
                "error": "",
                "generated_content": None,
                "context_signature": "",
            }
        draft = dict(st.session_state[draft_key])
        draft_content = ReportTextContent.model_validate(draft.get("content") or {})
        revision = int(draft.get("revision") or 0)
        text_key = f"{editor_context}.{evaluator_id}.r{revision}"
        if draft.get("generated_content") and draft.get("context_signature") != generation_context_signature:
            st.warning(
                _tr(
                    "The source, scope, charts, report goal or evaluator profile changed after the current conclusions were generated. Review them or generate a fresh draft."
                )
            )

        text_tabs = st.tabs([_tr("Narrative"), _tr("Findings and actions"), _tr("Custom blocks")])
        with text_tabs[0]:
            executive_summary = st.text_area(
                _tr("Executive summary"),
                value=draft_content.executive_summary,
                height=150,
                key=self._k(str(studio.analysis_dir), f"report.text.executive.{text_key}"),
            )
            methodology = st.text_area(
                _tr("Methodology and scope text"),
                value=draft_content.methodology,
                height=100,
                key=self._k(str(studio.analysis_dir), f"report.text.methodology.{text_key}"),
            )
            data_quality_text = st.text_area(
                _tr("Data quality introduction"),
                value=draft_content.data_quality,
                height=90,
                key=self._k(str(studio.analysis_dir), f"report.text.quality.{text_key}"),
            )
            key_metrics_text = st.text_area(
                _tr("Key metrics introduction"),
                value=draft_content.key_metrics,
                height=90,
                key=self._k(str(studio.analysis_dir), f"report.text.metrics.{text_key}"),
            )
            visualizations_text = st.text_area(
                _tr("Visualizations introduction"),
                value=draft_content.visualizations,
                height=90,
                key=self._k(str(studio.analysis_dir), f"report.text.visualizations.{text_key}"),
            )
            interpretation = st.text_area(
                _tr("Analytical interpretation"),
                value=draft_content.interpretation,
                height=180,
                key=self._k(str(studio.analysis_dir), f"report.text.interpretation.{text_key}"),
            )
            evaluator_assessment = st.text_area(
                _tr("Assessment from the evaluator profile"),
                value=draft_content.evaluator_assessment,
                height=160,
                key=self._k(str(studio.analysis_dir), f"report.text.evaluator.{text_key}"),
            )
            footer = st.text_area(
                _tr("Report footer"),
                value=draft_content.footer,
                height=80,
                key=self._k(str(studio.analysis_dir), f"report.text.footer.{text_key}"),
            )
        with text_tabs[1]:
            findings_text = st.text_area(
                _tr("Findings — one per line"),
                value="\n".join(draft_content.findings),
                height=150,
                key=self._k(str(studio.analysis_dir), f"report.text.findings.{text_key}"),
            )
            evidence_text = st.text_area(
                _tr("Evidence supporting the conclusions — one per line"),
                value="\n".join(draft_content.evidence),
                height=130,
                key=self._k(str(studio.analysis_dir), f"report.text.evidence.{text_key}"),
            )
            risks_text = st.text_area(
                _tr("Risks and counterarguments — one per line"),
                value="\n".join(draft_content.risks),
                height=130,
                key=self._k(str(studio.analysis_dir), f"report.text.risks.{text_key}"),
            )
            recommendations_text = st.text_area(
                _tr("Recommendations — one per line"),
                value="\n".join(draft_content.recommendations),
                height=150,
                key=self._k(str(studio.analysis_dir), f"report.text.recommendations.{text_key}"),
            )
            caveats_text = st.text_area(
                _tr("Limitations — one per line"),
                value="\n".join(draft_content.caveats),
                height=110,
                key=self._k(str(studio.analysis_dir), f"report.text.caveats.{text_key}"),
            )
            follow_up_text = st.text_area(
                _tr("Follow-up questions — one per line"),
                value="\n".join(draft_content.follow_up_questions),
                height=130,
                key=self._k(str(studio.analysis_dir), f"report.text.follow_up.{text_key}"),
            )
        with text_tabs[2]:
            custom_rows = pd.DataFrame([block.model_dump(mode="json") for block in draft_content.custom_blocks])
            if custom_rows.empty:
                custom_rows = pd.DataFrame(columns=["enabled", "order", "block_id", "title", "content", "style"])
            elif "style" in custom_rows.columns:
                custom_rows["style"] = custom_rows["style"].map(
                    lambda value: _choice_label(value, _BLOCK_STYLE_LABELS)
                )
            custom_editor = st.data_editor(
                custom_rows,
                num_rows="dynamic",
                hide_index=True,
                width="stretch",
                column_config={
                    "enabled": st.column_config.CheckboxColumn(_tr("Enabled"), default=True),
                    "order": st.column_config.NumberColumn(_tr("Order"), step=10),
                    "style": st.column_config.SelectboxColumn(
                        _tr("Style"),
                        options=[_choice_label(value, _BLOCK_STYLE_LABELS) for value in _BLOCK_STYLE_LABELS]
                    ),
                    "content": st.column_config.TextColumn(_tr("Content"), width="large"),
                },
                key=self._k(str(studio.analysis_dir), f"report.text.custom.{text_key}"),
            )
        custom_blocks: list[ReportTextBlock] = []
        for row_number, row in enumerate(custom_editor.to_dict(orient="records"), start=1):
            if row.get("enabled", True) is False and not self._editor_text(row.get("title")):
                continue
            title_value = self._editor_text(row.get("title"))
            content_value = self._editor_text(row.get("content"))
            if not title_value and not content_value:
                continue
            try:
                custom_blocks.append(
                    ReportTextBlock(
                        block_id=self._editor_text(row.get("block_id")) or f"block_{uuid4().hex[:10]}",
                        title=title_value or _tr("Custom section {number}", number=row_number),
                        content=content_value,
                        enabled=bool(row.get("enabled", True)),
                        order=int(float(row.get("order") or 200 + row_number * 10)),
                        style=_choice_value(
                            self._editor_text(row.get("style")), _BLOCK_STYLE_LABELS
                        ) or "plain",
                    )
                )
            except Exception as exc:
                st.warning(_tr("Custom text block {number} is invalid: {error}", number=row_number, error=exc))
        edited_content = ReportTextContent(
            executive_summary=executive_summary,
            methodology=methodology,
            data_quality=data_quality_text,
            key_metrics=key_metrics_text,
            visualizations=visualizations_text,
            interpretation=interpretation,
            evaluator_assessment=evaluator_assessment,
            findings=split_lines(findings_text),
            evidence=split_lines(evidence_text),
            risks=split_lines(risks_text),
            recommendations=split_lines(recommendations_text),
            caveats=split_lines(caveats_text),
            follow_up_questions=split_lines(follow_up_text),
            footer=footer,
            custom_blocks=sorted(custom_blocks, key=lambda block: (block.order, block.title.casefold())),
        )

        ai_available = bool(studio.ai.available)
        ai1, ai2 = st.columns([1, 2])
        prefer_ai = ai1.toggle(
            _tr("Use AI when available"),
            value=ai_available,
            disabled=not ai_available,
            key=self._k(str(studio.analysis_dir), f"report.ai.{editor_context}"),
        )
        if ai_available:
            ai2.caption(
                _tr(
                    "Provider: {provider} / {model}. Only aggregates, profile summaries and chart metadata are sent.",
                    provider=studio.ai.config.provider,
                    model=studio.ai.config.model,
                )
            )
        else:
            ai2.caption(_tr("No AI model is configured; a deterministic local interpretation remains available."))
        if st.button(
            _tr("Generate or refine conclusions for this evaluator profile"),
            type="secondary",
            key=self._k(str(studio.analysis_dir), f"report.ai.generate.{editor_context}"),
        ):
            try:
                with st.spinner(_tr("Analysing aggregates and preparing editable conclusions…")):
                    # Report drafts use an isolated profile.  They must not
                    # overwrite the cached/saved profile shown in the dedicated
                    # Profiling step for the full dataset.
                    profile = studio.profiling.profile(frame, dataset_id=dataset_id)
                    compact = ProfilingService.compact_context(profile)
                    compact["report_context"] = {
                        "goal": description,
                        "dataset_name": dataset_label,
                        "selection": filter_description,
                        "row_count": len(frame),
                        "charts": [spec.model_dump(mode="json") for spec in chart_specs],
                        "section_instructions": {
                            section.key: section.instructions for section in sections if section.instructions
                        },
                    }
                    generation = studio.ai.narrative_with_fallback(
                        report_goal=description,
                        context=compact,
                        prefer_ai=prefer_ai and ai_available,
                        evaluator_profile=evaluator,
                    )
                    refreshed = content_from_narrative(generation.narrative, defaults=edited_content)
                    st.session_state[draft_key] = {
                        "content": refreshed.model_dump(mode="json"),
                        "revision": revision + 1,
                        "source": generation.source,
                        "provider": generation.provider if generation.used_ai else "",
                        "model": generation.model if generation.used_ai else "",
                        "error": generation.error or "",
                        "generated_content": refreshed.model_dump(mode="json"),
                        "context_signature": generation_context_signature,
                    }
                st.rerun()
            except Exception as exc:
                st.error(_tr("Could not prepare conclusions: {error}", error=exc))
        if draft.get("error"):
            st.warning(
                _tr(
                    "AI failed during the last attempt; the local interpretation was used: {error}",
                    error=draft["error"],
                )
            )
        draft_source = str(draft.get("source") or "manual")
        generated_snapshot = draft.get("generated_content")
        current_payload = edited_content.model_dump(mode="json")
        content_was_edited = bool(generated_snapshot) and current_payload != generated_snapshot
        effective_source = "manual" if content_was_edited else draft_source
        source_labels = {"ai": _tr("AI draft"), "local": _tr("local analytical draft"), "manual": _tr("manual text")}
        st.caption(
            _tr("Current narrative provenance: {source}", source=source_labels.get(effective_source, effective_source))
        )

        st.subheader(_tr("5. Generation and reusable template"))
        save_mode = st.selectbox(
            _tr("Save the final design for future reports"),
            options=["none", "copy", "update"],
            format_func=lambda value: {
                "none": _tr("Do not save a template"),
                "copy": _tr("Save as a new template"),
                "update": _tr("Update the selected template"),
            }[value],
            key=self._k(str(studio.analysis_dir), f"report.save_mode.{editor_context}"),
        )
        template_name = st.text_input(
            _tr("Template name"),
            value=template.name if save_mode == "update" else _tr("{name} — adapted", name=template.name),
            disabled=save_mode == "none",
            key=self._k(str(studio.analysis_dir), f"report.save_name.{editor_context}.{save_mode}"),
        )
        working_template = template.model_copy(deep=True)
        working_template.language = language
        working_template.theme = theme
        working_template.include_raw_table = include_raw_table
        working_template.sections = sections
        working_template.default_title = title
        working_template.default_description = description

        can_generate = (
            bool(title.strip())
            and not section_errors
            and not chart_errors
            and not selection_error
            and (not blocking_issues or acknowledge_blocking)
        )
        if not can_generate:
            st.warning(_tr("Resolve the highlighted problems before generating the final report."))
        if st.button(
            _tr("Generate rich editable report"),
            type="primary",
            disabled=not can_generate,
            key=self._k(str(studio.analysis_dir), f"report.generate.{editor_context}"),
        ):
            try:
                with st.spinner(_tr("Creating the report and artifact bundle…")):
                    profile = studio.profiling.profile(frame, dataset_id=dataset_id)
                    final_content = edited_content
                    final_source = effective_source
                    provider = str(draft.get("provider") or "")
                    model = str(draft.get("model") or "")
                    if not any(
                        [
                            final_content.executive_summary,
                            final_content.interpretation,
                            final_content.findings,
                            final_content.recommendations,
                        ]
                    ):
                        compact = ProfilingService.compact_context(profile)
                        compact["report_context"] = {
                            "goal": description,
                            "dataset_name": dataset_label,
                            "selection": filter_description,
                            "charts": [spec.model_dump(mode="json") for spec in chart_specs],
                        }
                        generation = studio.ai.narrative_with_fallback(
                            report_goal=description,
                            context=compact,
                            prefer_ai=prefer_ai and ai_available,
                            evaluator_profile=evaluator,
                        )
                        final_content = content_from_narrative(generation.narrative, defaults=final_content)
                        final_source = generation.source
                        provider = generation.provider if generation.used_ai else ""
                        model = generation.model if generation.used_ai else ""
                    report_spec = ReportSpec(
                        title=title,
                        owner_id=user.user_id,
                        dataset_id=dataset_id,
                        dataset_label=dataset_label,
                        template_id=template.template_id,
                        description=description,
                        filter_description=filter_description,
                        selection_definition=selection_definition,
                        source_bindings=bindings,
                        compatibility_issues=[issue.as_dict() for issue in compatibility.issues],
                        chart_specs=chart_specs,
                        text_content=final_content,
                        evaluator_profile_id=evaluator.evaluator_id,
                        evaluator_profile_name=evaluator.name,
                        include_ai_narrative=final_source == "ai",
                        narrative_source=final_source,
                        narrative_provider=provider,
                        narrative_model=model,
                    )
                    artifacts = studio.reports.build(
                        frame,
                        spec=report_spec,
                        profile=profile,
                        template=working_template,
                        narrative=narrative_from_content(final_content),
                        content=final_content,
                        evaluator_profile=evaluator,
                        author=user,
                    )
                    saved_template: ReportTemplate | None = None
                    if save_mode != "none" and template_name.strip():
                        template_base = working_template.model_copy(deep=True)
                        if save_mode == "copy":
                            template_base.template_id = f"tpl_{uuid4().hex[:12]}"
                            now = utc_now()
                            template_base.created_at = now
                            template_base.updated_at = now
                        template_base.owner_id = user.user_id
                        template_base.name = template_name.strip()
                        template_base.description = description
                        saved_template = capture_report_template(
                            studio.analysis_dir,
                            template=template_base,
                            dataset_id=dataset_id,
                            dataset_label=dataset_label,
                            frame=original,
                            metadata=metadata,
                            chart_specs=chart_specs,
                            selection_definition=selection_definition,
                            filter_description=filter_description,
                            text_content=final_content,
                            evaluator_profile=evaluator,
                            title=title,
                            description=description,
                            inherited_source_contract=template.source_contract,
                            source_bindings=bindings,
                            preserve_inherited_value_mappings=apply_saved_values,
                            value_mappings_applied=apply_saved_values,
                        )
                        studio.repository.save_template(saved_template)
                st.session_state[self._k(str(studio.analysis_dir), "report.last")] = artifacts.as_dict()
                message = _tr("The report was created successfully.")
                if saved_template:
                    message += " " + _tr("Template '{name}' was saved.", name=saved_template.name)
                st.success(message)
            except Exception as exc:
                st.error(_tr("Could not create report: {error}", error=exc))

        last = st.session_state.get(self._k(str(studio.analysis_dir), "report.last"))
        if last:
            st.subheader(_tr("Latest report"))
            d1, d2, d3, d4, d5 = st.columns(5)
            paths = {key: Path(value) for key, value in last.items() if key not in {"report_id", "directory"} and value}
            if "bundle" in paths and paths["bundle"].exists():
                d1.download_button(
                    _tr("ZIP bundle"),
                    paths["bundle"].read_bytes(),
                    file_name=paths["bundle"].name,
                    mime="application/zip",
                    width="stretch",
                )
            if "html" in paths and paths["html"].exists():
                d2.download_button(
                    _tr("HTML"), paths["html"].read_bytes(), file_name="report.html", mime="text/html", width="stretch"
                )
            if "docx" in paths and paths["docx"].exists():
                d3.download_button(
                    _tr("DOCX"),
                    paths["docx"].read_bytes(),
                    file_name="report.docx",
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    width="stretch",
                )
            if "xlsx" in paths and paths["xlsx"].exists():
                d4.download_button(
                    _tr("XLSX"),
                    paths["xlsx"].read_bytes(),
                    file_name="data_and_profile.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    width="stretch",
                )
            if "pdf" in paths and paths["pdf"].exists():
                d5.download_button(
                    _tr("PDF"),
                    paths["pdf"].read_bytes(),
                    file_name="report.pdf",
                    mime="application/pdf",
                    width="stretch",
                )
            if "html" in paths and paths["html"].exists():
                with st.expander(_tr("HTML preview"), expanded=False):
                    components.html(paths["html"].read_text(encoding="utf-8"), height=800, scrolling=True)
        history = studio.repository.list_reports(user.user_id)
        if history:
            st.subheader(_tr("Report history"))
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            _tr("Title"): item["title"],
                            _tr("Dataset"): item.get("spec", {}).get("dataset_label") or item["dataset_id"],
                            _tr("Evaluator"): item.get("spec", {}).get("evaluator_profile_name") or "—",
                            _tr("Date"): item["created_at"],
                            "ID": item["report_id"],
                        }
                        for item in history
                    ]
                ),
                width="stretch",
                hide_index=True,
            )

    def _render_templates(self, studio: SurveyAnalyticsStudio) -> None:
        user = self._current_user(studio)
        st.subheader(_tr("User profile"))
        c1, c2, c3 = st.columns(3)
        user_id = c1.text_input(
            _tr("User ID"), value=user.user_id, key=self._k(str(studio.analysis_dir), "profile.user_id")
        )
        display_name = c2.text_input(
            _tr("Name"), value=user.display_name, key=self._k(str(studio.analysis_dir), "profile.display_name")
        )
        locale = c3.selectbox(
            _tr("Language"),
            ["pl", "en", "de"],
            index=["pl", "en", "de"].index(user.locale) if user.locale in {"pl", "en", "de"} else 0,
            key=self._k(str(studio.analysis_dir), "profile.locale"),
        )
        theme_options = list(REPORT_THEME_KEYS)
        current_theme = str(user.preferences.get("report_theme") or "professional")
        default_theme = st.selectbox(
            _tr("Default report style"),
            theme_options,
            index=theme_options.index(current_theme) if current_theme in theme_options else 0,
            format_func=lambda value: _tr(get_report_theme(value).label),
            key=self._k(str(studio.analysis_dir), "profile.theme"),
            help=_tr("Choose the default visual style for new personal report templates."),
        )
        st.caption(_tr(get_report_theme(default_theme).description))
        if st.button(_tr("Save profile"), key=self._k(str(studio.analysis_dir), "profile.save")):
            updated = UserProfile(
                user_id=user_id,
                display_name=display_name,
                locale=locale,
                preferences=dict(user.preferences) | {"report_theme": default_theme},
                created_at=user.created_at,
            )
            studio.repository.save_user(updated)
            st.session_state[self._k(str(studio.analysis_dir), "user_id")] = updated.user_id
            st.success(_tr("Profile saved."))
            st.rerun()

        st.divider()
        st.subheader(_tr("Evaluator profiles"))
        st.caption(
            _tr(
                "An evaluator profile defines who evaluates the report, what evidence is expected, the decision context, tone and risk attitude. It can be selected and further adjusted in each report."
            )
        )
        evaluator_profiles = studio.repository.list_evaluator_profiles(user.user_id)
        new_evaluator_key = self._k(str(studio.analysis_dir), "evaluators.new_id")
        if new_evaluator_key not in st.session_state:
            st.session_state[new_evaluator_key] = f"eval_{uuid4().hex[:12]}"
        evaluator_selected = st.selectbox(
            _tr("Evaluator profile"),
            options=[""] + [profile.evaluator_id for profile in evaluator_profiles],
            format_func=lambda value: (
                _tr("— new evaluator profile —")
                if not value
                else next(profile.name for profile in evaluator_profiles if profile.evaluator_id == value)
            ),
            key=self._k(str(studio.analysis_dir), "evaluators.selected"),
        )
        evaluator_profile = (
            studio.repository.get_evaluator_profile(evaluator_selected)
            if evaluator_selected
            else EvaluatorProfile(
                evaluator_id=st.session_state[new_evaluator_key],
                owner_id=user.user_id,
                name=_tr("New evaluator profile"),
            )
        )
        if evaluator_profile is None:
            evaluator_profile = EvaluatorProfile(owner_id=user.user_id)
        evaluator_context = evaluator_profile.evaluator_id
        ep1, ep2 = st.columns(2)
        ep_name = ep1.text_input(
            _tr("Profile name"),
            value=evaluator_profile.name,
            key=self._k(str(studio.analysis_dir), f"evaluator.name.{evaluator_context}"),
        )
        ep_role = ep2.text_input(
            _tr("Role"),
            value=evaluator_profile.role,
            key=self._k(str(studio.analysis_dir), f"evaluator.role.{evaluator_context}"),
        )
        ep_perspective = st.text_area(
            _tr("Perspective and evaluation criteria"),
            value=evaluator_profile.perspective,
            key=self._k(str(studio.analysis_dir), f"evaluator.perspective.{evaluator_context}"),
        )
        ep3, ep4 = st.columns(2)
        ep_audience = ep3.text_input(
            _tr("Target audience"),
            value=evaluator_profile.target_audience,
            key=self._k(str(studio.analysis_dir), f"evaluator.audience.{evaluator_context}"),
        )
        ep_decision = ep4.text_input(
            _tr("Decision context"),
            value=evaluator_profile.decision_context,
            key=self._k(str(studio.analysis_dir), f"evaluator.decision.{evaluator_context}"),
        )
        ep_priorities = st.text_area(
            _tr("Priorities — one per line"),
            value="\n".join(evaluator_profile.priorities),
            key=self._k(str(studio.analysis_dir), f"evaluator.priorities.{evaluator_context}"),
        )
        ep5, ep6, ep7 = st.columns(3)
        tone_options = ["neutral", "executive", "critical", "supportive", "technical"]
        ep_tone = ep5.selectbox(
            _tr("Tone"),
            tone_options,
            index=tone_options.index(evaluator_profile.tone),
            key=self._k(str(studio.analysis_dir), f"evaluator.tone.{evaluator_context}"),
        )
        evidence_options = ["exploratory", "balanced", "strict"]
        ep_evidence = ep6.selectbox(
            _tr("Evidence standard"),
            evidence_options,
            index=evidence_options.index(evaluator_profile.evidence_standard),
            key=self._k(str(studio.analysis_dir), f"evaluator.evidence.{evaluator_context}"),
        )
        risk_options = ["conservative", "balanced", "opportunity"]
        ep_risk = ep7.selectbox(
            _tr("Risk attitude"),
            risk_options,
            index=risk_options.index(evaluator_profile.risk_attitude),
            key=self._k(str(studio.analysis_dir), f"evaluator.risk.{evaluator_context}"),
        )
        ep8, ep9, ep10 = st.columns(3)
        ep_counter = ep8.toggle(
            _tr("Require counterarguments"),
            value=evaluator_profile.require_counterarguments,
            key=self._k(str(studio.analysis_dir), f"evaluator.counter.{evaluator_context}"),
        )
        ep_confidence = ep9.toggle(
            _tr("Require confidence assessment"),
            value=evaluator_profile.require_confidence,
            key=self._k(str(studio.analysis_dir), f"evaluator.confidence.{evaluator_context}"),
        )
        ep_minimum = ep10.number_input(
            _tr("Minimum evidence points"),
            min_value=0,
            max_value=20,
            value=int(evaluator_profile.minimum_evidence_points),
            key=self._k(str(studio.analysis_dir), f"evaluator.minimum.{evaluator_context}"),
        )
        ep_instructions = st.text_area(
            _tr("Additional instructions"),
            value=evaluator_profile.custom_instructions,
            key=self._k(str(studio.analysis_dir), f"evaluator.instructions.{evaluator_context}"),
        )
        evaluator_draft = evaluator_profile.model_copy(
            update={
                "owner_id": user.user_id,
                "name": ep_name,
                "role": ep_role,
                "perspective": ep_perspective,
                "target_audience": ep_audience,
                "decision_context": ep_decision,
                "priorities": split_lines(ep_priorities),
                "tone": ep_tone,
                "evidence_standard": ep_evidence,
                "risk_attitude": ep_risk,
                "require_counterarguments": ep_counter,
                "require_confidence": ep_confidence,
                "minimum_evidence_points": int(ep_minimum),
                "custom_instructions": ep_instructions,
            }
        )
        ev1, ev2, ev3 = st.columns(3)
        if ev1.button(
            _tr("Save evaluator profile"),
            type="primary",
            width="stretch",
            key=self._k(str(studio.analysis_dir), f"evaluator.save.{evaluator_context}"),
        ):
            studio.repository.save_evaluator_profile(evaluator_draft)
            if not evaluator_selected:
                st.session_state[new_evaluator_key] = f"eval_{uuid4().hex[:12]}"
            st.success(_tr("Evaluator profile saved."))
            st.rerun()
        if ev2.button(
            _tr("Save as a copy"),
            width="stretch",
            key=self._k(str(studio.analysis_dir), f"evaluator.copy.{evaluator_context}"),
        ):
            copied = evaluator_draft.model_copy(
                update={
                    "evaluator_id": f"eval_{uuid4().hex[:12]}",
                    "name": _tr("{name} — copy", name=evaluator_draft.name),
                    "created_at": utc_now(),
                    "updated_at": utc_now(),
                }
            )
            studio.repository.save_evaluator_profile(copied)
            st.success(_tr("Evaluator profile copy saved."))
            st.rerun()
        evaluator_delete_confirm = ev3.checkbox(
            _tr("Confirm deletion"),
            disabled=not evaluator_selected,
            key=self._k(str(studio.analysis_dir), f"evaluator.delete.confirm.{evaluator_context}"),
        )
        if st.button(
            _tr("Delete evaluator profile"),
            disabled=not evaluator_selected or not evaluator_delete_confirm,
            key=self._k(str(studio.analysis_dir), f"evaluator.delete.{evaluator_context}"),
        ):
            studio.repository.delete_evaluator_profile(evaluator_profile.evaluator_id)
            st.rerun()

        st.divider()
        st.subheader(_tr("Reusable report templates"))
        st.caption(
            _tr(
                "A version 2 template may contain a source contract, reusable filter, chart definitions, editable text defaults, section instructions and an evaluator profile snapshot."
            )
        )

        with st.expander(_tr("Report style catalogue"), expanded=False):
            st.caption(
                _tr(
                    "A style changes the presentation of the same analytical content. It does not change filters, calculations, source bindings or editable report text."
                )
            )
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            _tr("Style"): _tr(item.label),
                            _tr("Best for"): _tr(item.best_for),
                            _tr("Description"): _tr(item.description),
                            _tr("Technical key"): item.key,
                        }
                        for item in report_theme_catalog()
                    ]
                ),
                hide_index=True,
                width="stretch",
            )

        # Built-in examples are installed only on explicit request.  They use
        # deterministic synthetic data, stable demo identifiers and the same
        # repository/contracts as user-created templates, so they exercise the
        # real report designer instead of a separate showcase implementation.
        from survey_studio.report_examples import (
            generate_sample_reports,
            install_sample_report_pack,
            installed_sample_state,
            sample_dataset_catalog,
            sample_report_catalog,
        )

        sample_catalog = sample_report_catalog()
        sample_dataset_labels = {item.key: item.label for item in sample_dataset_catalog()}
        sample_state = installed_sample_state(studio, user.user_id)
        with st.expander(
            _tr("Example report gallery"),
            expanded=sample_state["templates"] == 0,
        ):
            st.caption(
                _tr(
                    "The examples use synthetic data and normal editable templates. They test source contracts, filters, charts, evaluator profiles, AI/local conclusions and export without using real respondent answers."
                )
            )
            sm1, sm2, sm3, sm4 = st.columns(4)
            sm1.metric(_tr("Example datasets"), sample_state["datasets"])
            sm2.metric(_tr("Example evaluator profiles"), sample_state["profiles"])
            sm3.metric(_tr("Example templates"), sample_state["templates"])
            sm4.metric(_tr("Generated example reports"), sample_state["reports"])

            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            _tr("Example report"): item.name,
                            _tr("Category"): item.category,
                            _tr("Style"): _tr(get_report_theme(item.theme).label),
                            _tr("Source"): (
                                sample_dataset_labels.get(item.dataset_key, _tr("Any dataset"))
                                if item.dataset_key
                                else _tr("Any dataset")
                            ),
                            _tr("What it tests"): " · ".join(item.test_focus),
                            _tr("Description"): item.description,
                        }
                        for item in sample_catalog
                    ]
                ),
                hide_index=True,
                width="stretch",
            )
            sample_keys = st.multiselect(
                _tr("Examples to install or generate"),
                options=[item.key for item in sample_catalog],
                default=[item.key for item in sample_catalog],
                format_func=lambda value: next(item.name for item in sample_catalog if item.key == value),
                key=self._k(str(studio.analysis_dir), "samples.selected"),
            )
            so1, so2 = st.columns(2)
            refresh_samples = so1.toggle(
                _tr("Refresh installed examples"),
                value=False,
                key=self._k(str(studio.analysis_dir), "samples.refresh"),
                help=_tr(
                    "When disabled, edits made to an installed example remain untouched. Refresh replaces only stable demo objects; copies created by the user are never overwritten."
                ),
            )
            sample_use_ai = so2.toggle(
                _tr("Use AI for ready example reports"),
                value=False,
                disabled=not studio.ai.available,
                key=self._k(str(studio.analysis_dir), "samples.use_ai"),
                help=_tr(
                    "AI is optional and never enabled automatically. Without AI, the deterministic local analytical interpretation is used."
                ),
            )
            sb1, sb2 = st.columns(2)
            if sb1.button(
                _tr("Install selected examples"),
                type="primary",
                width="stretch",
                disabled=not sample_keys,
                key=self._k(str(studio.analysis_dir), "samples.install"),
            ):
                try:
                    with st.spinner(_tr("Creating synthetic datasets, evaluator profiles and editable templates…")):
                        result = install_sample_report_pack(
                            studio,
                            owner_id=user.user_id,
                            selected_keys=sample_keys,
                            refresh_existing=refresh_samples,
                        )
                    st.success(
                        _tr(
                            "Examples are ready: {datasets} datasets, {profiles} evaluator profiles and {templates} templates were created or refreshed.",
                            datasets=len(result.datasets_created),
                            profiles=len(result.profiles_saved),
                            templates=len(result.templates_saved),
                        )
                    )
                    if result.templates_reused:
                        st.info(
                            _tr(
                                "Existing examples were preserved: {count}. Enable refresh only when you intentionally want to restore their original definitions.",
                                count=len(result.templates_reused),
                            )
                        )
                except Exception as exc:
                    st.error(_tr("Could not install the example report pack: {error}", error=exc))

            if sb2.button(
                _tr("Generate ready reports for selected examples"),
                width="stretch",
                disabled=not sample_keys,
                key=self._k(str(studio.analysis_dir), "samples.generate"),
                help=_tr(
                    "Missing example objects are installed first. Report artifacts are then generated by the same engine as normal reports and appear in report history."
                ),
            ):
                try:
                    with st.spinner(_tr("Installing missing examples and generating report artifacts…")):
                        install_sample_report_pack(
                            studio,
                            owner_id=user.user_id,
                            selected_keys=sample_keys,
                            refresh_existing=False,
                        )
                        generated = generate_sample_reports(
                            studio,
                            owner_id=user.user_id,
                            selected_keys=sample_keys,
                            prefer_ai=sample_use_ai,
                        )
                    if generated.reports_generated:
                        last_report = dict(generated.reports_generated[-1])
                        last_report.pop("key", None)
                        last_report.pop("name", None)
                        st.session_state[self._k(str(studio.analysis_dir), "report.last")] = last_report
                        st.success(
                            _tr(
                                "Generated {count} ready example reports. They are available in Reports and in report history.",
                                count=len(generated.reports_generated),
                            )
                        )
                        st.dataframe(
                            pd.DataFrame(
                                [
                                    {
                                        _tr("Example report"): item.get("name"),
                                        "ID": item.get("report_id"),
                                        _tr("Directory"): item.get("directory"),
                                    }
                                    for item in generated.reports_generated
                                ]
                            ),
                            hide_index=True,
                            width="stretch",
                        )
                    if generated.errors:
                        st.warning(
                            _tr(
                                "Some examples could not be generated: {errors}",
                                errors=" | ".join(generated.errors),
                            )
                        )
                except Exception as exc:
                    st.error(_tr("Could not generate the example reports: {error}", error=exc))

        import_col, export_info = st.columns([1, 2])
        uploaded_template = import_col.file_uploader(
            _tr("Import template JSON"),
            type=["json"],
            key=self._k(str(studio.analysis_dir), "templates.import.file"),
        )
        if uploaded_template is not None and import_col.button(
            _tr("Import as a copy"),
            key=self._k(str(studio.analysis_dir), "templates.import.button"),
        ):
            try:
                imported = ReportTemplate.model_validate(json.loads(uploaded_template.getvalue().decode("utf-8")))
                imported.template_id = f"tpl_{uuid4().hex[:12]}"
                imported.owner_id = user.user_id
                imported.name = _tr("{name} — imported", name=imported.name)
                imported.created_at = utc_now()
                imported.updated_at = imported.created_at
                studio.repository.save_template(imported)
                st.success(_tr("Template imported."))
                st.rerun()
            except Exception as exc:
                st.error(_tr("Could not import template: {error}", error=exc))
        export_info.info(
            _tr(
                "Import and export preserve the complete template contract. Dataset rows and respondent answers are never embedded in the template."
            )
        )

        templates = studio.repository.list_templates(user.user_id)
        new_template_key = self._k(str(studio.analysis_dir), "templates.new_id")
        if new_template_key not in st.session_state:
            st.session_state[new_template_key] = f"tpl_{uuid4().hex[:12]}"
        selected_id = st.selectbox(
            _tr("Template"),
            options=[""] + [item.template_id for item in templates],
            format_func=lambda value: (
                _tr("— new template —")
                if not value
                else next(item.name for item in templates if item.template_id == value)
            ),
            key=self._k(str(studio.analysis_dir), "templates.selected"),
        )
        template = (
            studio.repository.get_template(selected_id)
            if selected_id
            else ReportTemplate(
                template_id=st.session_state[new_template_key],
                owner_id=user.user_id,
                theme=default_theme,
            )
        )
        if not template:
            template = ReportTemplate(owner_id=user.user_id)
        template_context = template.template_id

        if selected_id:
            st.download_button(
                _tr("Export complete template JSON"),
                data=json.dumps(template.model_dump(mode="json"), ensure_ascii=False, indent=2).encode("utf-8"),
                file_name=f"{safe_id(template.name, fallback='report_template')}.json",
                mime="application/json",
                key=self._k(str(studio.analysis_dir), f"template.export.{template_context}"),
            )

        name = st.text_input(
            _tr("Template name"),
            value=template.name,
            key=self._k(str(studio.analysis_dir), f"template.name.{template_context}"),
        )
        description = st.text_area(
            _tr("Use-case description"),
            value=template.description,
            key=self._k(str(studio.analysis_dir), f"template.description.{template_context}"),
        )
        default_title = st.text_input(
            _tr("Default report title"),
            value=template.default_title,
            key=self._k(str(studio.analysis_dir), f"template.default_title.{template_context}"),
        )
        default_description = st.text_area(
            _tr("Default report goal and description"),
            value=template.default_description,
            key=self._k(str(studio.analysis_dir), f"template.default_description.{template_context}"),
        )
        t1, t2, t3 = st.columns(3)
        language = t1.selectbox(
            _tr("Language"),
            ["pl", "en", "de"],
            index=["pl", "en", "de"].index(template.language) if template.language in {"pl", "en", "de"} else 0,
            key=self._k(str(studio.analysis_dir), f"template.language.{template_context}"),
        )
        theme = t2.selectbox(
            _tr("Theme"),
            theme_options,
            index=theme_options.index(template.theme) if template.theme in theme_options else 0,
            format_func=lambda value: _tr(get_report_theme(value).label),
            key=self._k(str(studio.analysis_dir), f"template.theme.{template_context}"),
            help=_tr("Theme is reusable: it is saved with the template and applied again after changing the data source."),
        )
        t2.caption(_tr(get_report_theme(theme).description))
        raw_table = t3.toggle(
            _tr("Include a data sample"),
            value=template.include_raw_table,
            key=self._k(str(studio.analysis_dir), f"template.raw.{template_context}"),
        )

        template_tabs = st.tabs(
            [
                _tr("Sections"),
                _tr("Default text"),
                _tr("Charts"),
                _tr("Filter and source contract"),
            ]
        )
        with template_tabs[0]:
            section_editor = st.data_editor(
                pd.DataFrame([section.model_dump(mode="json") for section in self._merged_template_sections(template)]),
                num_rows="fixed",
                hide_index=True,
                width="stretch",
                disabled=["key"],
                column_config={
                    "enabled": st.column_config.CheckboxColumn(_tr("Enabled")),
                    "order": st.column_config.NumberColumn(_tr("Order"), step=10),
                    "key": st.column_config.TextColumn(_tr("Key")),
                    "title": st.column_config.TextColumn(_tr("Visible title")),
                    "instructions": st.column_config.TextColumn(_tr("Instructions")),
                },
                key=self._k(str(studio.analysis_dir), f"template.sections.{template_context}"),
            )
        template_sections, template_section_errors = self._parse_section_editor(section_editor)
        for error in template_section_errors:
            st.warning(error)

        defaults = template.text_defaults
        with template_tabs[1]:
            td1, td2 = st.columns(2)
            td_exec = td1.text_area(
                _tr("Executive summary default"),
                value=defaults.executive_summary,
                height=130,
                key=self._k(str(studio.analysis_dir), f"template.text.executive.{template_context}"),
            )
            td_method = td2.text_area(
                _tr("Methodology default"),
                value=defaults.methodology,
                height=130,
                key=self._k(str(studio.analysis_dir), f"template.text.methodology.{template_context}"),
            )
            td_quality = td1.text_area(
                _tr("Data quality default"),
                value=defaults.data_quality,
                height=110,
                key=self._k(str(studio.analysis_dir), f"template.text.quality.{template_context}"),
            )
            td_metrics = td2.text_area(
                _tr("Key metrics default"),
                value=defaults.key_metrics,
                height=110,
                key=self._k(str(studio.analysis_dir), f"template.text.metrics.{template_context}"),
            )
            td_visual = td1.text_area(
                _tr("Visualizations default"),
                value=defaults.visualizations,
                height=100,
                key=self._k(str(studio.analysis_dir), f"template.text.visual.{template_context}"),
            )
            td_interpretation = td2.text_area(
                _tr("Interpretation default"),
                value=defaults.interpretation,
                height=130,
                key=self._k(str(studio.analysis_dir), f"template.text.interpretation.{template_context}"),
            )
            td_evaluator = st.text_area(
                _tr("Evaluator assessment default"),
                value=defaults.evaluator_assessment,
                height=120,
                key=self._k(str(studio.analysis_dir), f"template.text.evaluator.{template_context}"),
            )
            tl1, tl2 = st.columns(2)
            td_findings = tl1.text_area(
                _tr("Findings defaults — one per line"),
                value="\n".join(defaults.findings),
                key=self._k(str(studio.analysis_dir), f"template.text.findings.{template_context}"),
            )
            td_evidence = tl2.text_area(
                _tr("Evidence defaults — one per line"),
                value="\n".join(defaults.evidence),
                key=self._k(str(studio.analysis_dir), f"template.text.evidence.{template_context}"),
            )
            td_risks = tl1.text_area(
                _tr("Risk defaults — one per line"),
                value="\n".join(defaults.risks),
                key=self._k(str(studio.analysis_dir), f"template.text.risks.{template_context}"),
            )
            td_recommendations = tl2.text_area(
                _tr("Recommendation defaults — one per line"),
                value="\n".join(defaults.recommendations),
                key=self._k(str(studio.analysis_dir), f"template.text.recommendations.{template_context}"),
            )
            td_caveats = tl1.text_area(
                _tr("Limitation defaults — one per line"),
                value="\n".join(defaults.caveats),
                key=self._k(str(studio.analysis_dir), f"template.text.caveats.{template_context}"),
            )
            td_follow_up = tl2.text_area(
                _tr("Follow-up question defaults — one per line"),
                value="\n".join(defaults.follow_up_questions),
                key=self._k(str(studio.analysis_dir), f"template.text.follow_up.{template_context}"),
            )
            td_footer = st.text_area(
                _tr("Footer default"),
                value=defaults.footer,
                key=self._k(str(studio.analysis_dir), f"template.text.footer.{template_context}"),
            )
            custom_defaults = pd.DataFrame([block.model_dump(mode="json") for block in defaults.custom_blocks])
            if custom_defaults.empty:
                custom_defaults = pd.DataFrame(columns=["enabled", "order", "block_id", "title", "content", "style"])
            elif "style" in custom_defaults.columns:
                custom_defaults["style"] = custom_defaults["style"].map(
                    lambda value: _choice_label(value, _BLOCK_STYLE_LABELS)
                )
            template_custom_editor = st.data_editor(
                custom_defaults,
                num_rows="dynamic",
                hide_index=True,
                width="stretch",
                column_config={
                    "enabled": st.column_config.CheckboxColumn(_tr("Enabled"), default=True),
                    "style": st.column_config.SelectboxColumn(
                        _tr("Style"),
                        options=[_choice_label(value, _BLOCK_STYLE_LABELS) for value in _BLOCK_STYLE_LABELS]
                    ),
                    "content": st.column_config.TextColumn(_tr("Content"), width="large"),
                },
                key=self._k(str(studio.analysis_dir), f"template.text.custom.{template_context}"),
            )
        template_custom_blocks: list[ReportTextBlock] = []
        for row_number, row in enumerate(template_custom_editor.to_dict(orient="records"), start=1):
            title_value = self._editor_text(row.get("title"))
            content_value = self._editor_text(row.get("content"))
            if not title_value and not content_value:
                continue
            template_custom_blocks.append(
                ReportTextBlock(
                    block_id=self._editor_text(row.get("block_id")) or f"block_{uuid4().hex[:10]}",
                    title=title_value or _tr("Custom section {number}", number=row_number),
                    content=content_value,
                    enabled=bool(row.get("enabled", True)),
                    order=int(float(row.get("order") or 200 + row_number * 10)),
                    style=_choice_value(
                        self._editor_text(row.get("style")), _BLOCK_STYLE_LABELS
                    ) or "plain",
                )
            )
        template_text = ReportTextContent(
            executive_summary=td_exec,
            methodology=td_method,
            data_quality=td_quality,
            key_metrics=td_metrics,
            visualizations=td_visual,
            interpretation=td_interpretation,
            evaluator_assessment=td_evaluator,
            findings=split_lines(td_findings),
            evidence=split_lines(td_evidence),
            risks=split_lines(td_risks),
            recommendations=split_lines(td_recommendations),
            caveats=split_lines(td_caveats),
            follow_up_questions=split_lines(td_follow_up),
            footer=td_footer,
            custom_blocks=sorted(template_custom_blocks, key=lambda block: (block.order, block.title.casefold())),
        )

        with template_tabs[2]:
            template_chart_rows = pd.DataFrame(self._chart_editor_rows(template.chart_specs))
            if template_chart_rows.empty:
                template_chart_rows = pd.DataFrame(
                    columns=[
                        "enabled",
                        "order",
                        "chart_id",
                        "title",
                        "chart_type",
                        "x",
                        "y",
                        "color",
                        "x_axis_title",
                        "y_axis_title",
                        "legend_title",
                        "aggregation",
                        "orientation",
                        "top_n",
                        "explanation",
                    ]
                )
            template_chart_editor = st.data_editor(
                template_chart_rows,
                num_rows="dynamic",
                hide_index=True,
                width="stretch",
                column_config={
                    "enabled": st.column_config.CheckboxColumn(_tr("Enabled"), default=True),
                    "chart_type": st.column_config.SelectboxColumn(
                        _tr("Chart type"),
                        options=[_choice_label(item.value, _CHART_TYPE_LABELS) for item in ChartType]
                    ),
                    "aggregation": st.column_config.SelectboxColumn(
                        _tr("Aggregation"),
                        options=[_choice_label(value, _AGGREGATION_LABELS) for value in _AGGREGATION_LABELS]
                    ),
                    "orientation": st.column_config.SelectboxColumn(
                        _tr("Orientation"),
                        options=[_choice_label(value, _ORIENTATION_LABELS) for value in _ORIENTATION_LABELS],
                    ),
                    "x_axis_title": st.column_config.TextColumn(_tr("X-axis description")),
                    "y_axis_title": st.column_config.TextColumn(_tr("Y-axis description")),
                    "legend_title": st.column_config.TextColumn(_tr("Legend description")),
                },
                key=self._k(str(studio.analysis_dir), f"template.charts.{template_context}"),
            )
        template_charts, template_chart_errors = self._parse_chart_editor(template_chart_editor, columns=[])
        for error in template_chart_errors:
            st.warning(error)

        with template_tabs[3]:
            if template.source_contract:
                contract = template.source_contract
                sc1, sc2, sc3 = st.columns(3)
                sc1.metric(_tr("Source saved in template"), contract.dataset_label or contract.dataset_id or "—")
                sc2.metric(_tr("Contract columns"), len(contract.columns))
                sc3.metric(_tr("Required fields"), sum(column.required for column in contract.columns))
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                _tr("Source column"): column.source_column,
                                _tr("Display label"): column.display_label,
                                _tr("Semantic name"): column.semantic_name,
                                _tr("Type"): column.type_family,
                                _tr("Required"): column.required,
                                _tr("Used by"): ", ".join(column.used_by),
                                _tr("Value mapping"): column.value_mapping_name,
                            }
                            for column in contract.columns
                        ]
                    ),
                    hide_index=True,
                    width="stretch",
                )
            else:
                st.info(
                    _tr(
                        "This template has no source contract yet. It will be created when saved from the report designer."
                    )
                )
            filter_description = st.text_input(
                _tr("Saved filter description"),
                value=template.filter_description,
                key=self._k(str(studio.analysis_dir), f"template.filter_description.{template_context}"),
            )
            selection_json = st.text_area(
                _tr("Advanced: reusable filter definition (JSON)"),
                value=json.dumps(template.selection_definition, ensure_ascii=False, indent=2),
                height=280,
                key=self._k(str(studio.analysis_dir), f"template.selection_json.{template_context}"),
                help=_tr(
                    "The report designer normally updates this automatically. Edit it manually only when you know the RAQB/filter structure."
                ),
            )
            try:
                selection_definition = json.loads(selection_json) if selection_json.strip() else {}
                if not isinstance(selection_definition, dict):
                    raise ValueError(_tr("The filter definition must be a JSON object."))
                selection_json_error = ""
            except Exception as exc:
                selection_definition = template.selection_definition
                selection_json_error = str(exc)
                st.error(_tr("Invalid filter JSON: {error}", error=exc))

        evaluator_options = studio.repository.list_evaluator_profiles(user.user_id)
        evaluator_by_id = {profile.evaluator_id: profile for profile in evaluator_options}
        evaluator_ids = [""] + list(evaluator_by_id)
        default_evaluator_id = template.evaluator_profile_id if template.evaluator_profile_id in evaluator_by_id else ""
        selected_evaluator_id = st.selectbox(
            _tr("Default evaluator profile for this template"),
            options=evaluator_ids,
            index=evaluator_ids.index(default_evaluator_id),
            format_func=lambda value: _tr("— none —") if not value else evaluator_by_id[value].name,
            key=self._k(str(studio.analysis_dir), f"template.evaluator.{template_context}"),
        )

        edited_template = template.model_copy(deep=True)
        edited_template.owner_id = user.user_id
        edited_template.name = name
        edited_template.description = description
        edited_template.default_title = default_title
        edited_template.default_description = default_description
        edited_template.language = language
        edited_template.theme = theme
        edited_template.include_raw_table = raw_table
        edited_template.sections = template_sections
        edited_template.chart_specs = template_charts
        edited_template.text_defaults = template_text
        edited_template.selection_definition = selection_definition
        edited_template.filter_description = filter_description
        edited_template.evaluator_profile_id = selected_evaluator_id or None
        edited_template.evaluator_profile_snapshot = (
            evaluator_by_id[selected_evaluator_id].model_dump(mode="json") if selected_evaluator_id else {}
        )

        a1, a2, a3 = st.columns(3)
        template_valid = (
            not template_section_errors
            and not template_chart_errors
            and not selection_json_error
            and bool(name.strip())
        )
        if a1.button(
            _tr("Save template"),
            type="primary",
            width="stretch",
            disabled=not template_valid,
            key=self._k(str(studio.analysis_dir), f"template.save.{template_context}"),
        ):
            studio.repository.save_template(edited_template)
            if not selected_id:
                st.session_state[new_template_key] = f"tpl_{uuid4().hex[:12]}"
            st.success(_tr("Template saved."))
            st.rerun()
        if a2.button(
            _tr("Save as a copy"),
            width="stretch",
            disabled=not template_valid,
            key=self._k(str(studio.analysis_dir), f"template.copy.{template_context}"),
        ):
            copied = edited_template.model_copy(
                update={
                    "template_id": f"tpl_{uuid4().hex[:12]}",
                    "name": _tr("{name} — copy", name=name),
                    "created_at": utc_now(),
                    "updated_at": utc_now(),
                }
            )
            studio.repository.save_template(copied)
            st.success(_tr("Template copy saved."))
            st.rerun()
        confirm = a3.checkbox(
            _tr("Confirm deletion"),
            disabled=not selected_id,
            key=self._k(str(studio.analysis_dir), f"template.delete.confirm.{template_context}"),
        )
        if st.button(
            _tr("Delete template"),
            disabled=not selected_id or not confirm,
            key=self._k(str(studio.analysis_dir), f"template.delete.{template_context}"),
        ):
            studio.repository.delete_template(template.template_id)
            st.rerun()

    def render_section(self, analysis_dir: str, section: str) -> None:
        studio = self._studio(analysis_dir)
        renderers = {
            "analysis_home": self._render_analysis_home,
            "dashboard": self._render_dashboard,
            "surveys": self._render_surveys,
            "data": self._render_data,
            "filters": self._render_data,
            "statistics": self._render_statistics,
            "profiling": self._render_statistics,
            "charts": self._render_charts,
            "reports": self._render_reports,
            "templates": self._render_templates,
        }
        renderer = renderers.get(section)
        if renderer:
            renderer(studio)
        else:
            self.render()

    def render(self, area: str = "body") -> None:
        active = self._resolve_analysis()
        st.caption(
            _tr("Surveys · data selection · statistics · SQL · natural language · charts · reports and templates")
        )
        analysis_dir = self._analysis_picker(active)
        if not analysis_dir:
            return
        studio = self._studio(analysis_dir)
        tabs = st.tabs(
            [
                _tr("Dashboard"),
                _tr("Surveys"),
                _tr("Data and selection"),
                _tr("Statistics"),
                _tr("Charts"),
                _tr("Reports"),
                _tr("Templates"),
            ]
        )
        with tabs[0]:
            self._render_dashboard(studio)
        with tabs[1]:
            self._render_surveys(studio)
        with tabs[2]:
            self._render_data(studio)
        with tabs[3]:
            self._render_statistics(studio)
        with tabs[4]:
            self._render_charts(studio)
        with tabs[5]:
            self._render_reports(studio)
        with tabs[6]:
            self._render_templates(studio)
