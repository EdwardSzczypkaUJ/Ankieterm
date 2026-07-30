from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd
import streamlit as st

from core.data_model_registry import DataModelRegistry
from core.dataset_registry import DatasetRegistry
from core.i18n import _tr
from core.schema_mapping_registry import SchemaMappingRegistry
from core.shared_var import SharedVar
from core.source_registry import SourceRegistry
from survey_studio.datasets import DatasetLoader
from survey_studio.source_management import SourceManager
from survey_studio.streamlit_workspace import SurveyStudioWorkspace
from ui.panels.base_panel import BasePanel
from ui.panels.data_modeler_step import render_data_modeler_step
from ui.panels.value_mapping_step import render_value_mapping_step
from ui.widgets import Widgets as W

_WORKFLOW_LABELS = {
    "sources": "Sources",
    "data_modeler": "Data Modeler",
    "schema": "Schema mapping",
    "value_mapping": "Value mapping",
    "profiling": "Profiling",
    "filters": "Filters",
    "reports": "Reports",
}


def _title_from_raw(raw: str) -> str:
    s = str(raw or "")
    s = re.sub(r"[_\-.]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s.title() if s else ""


class AnalysisStepPanel(BasePanel):
    key = "projects"

    def __init__(self, state) -> None:
        super().__init__(state=state)

    def _workflow_dir(self, analysis_abs: str) -> Path:
        return Path(analysis_abs) / ".workflow"

    def _dir_has_json(self, path: Path) -> bool:
        return path.exists() and path.is_dir() and any(path.glob("*.json"))

    def _has_validated_dataset(self, analysis_abs: str) -> bool:
        ds_dir = self._workflow_dir(analysis_abs) / "datasets"
        if not ds_dir.exists():
            return False
        for p in ds_dir.glob("*.json"):
            try:
                row = json.loads(p.read_text(encoding="utf-8"))
                if not isinstance(row, dict):
                    continue
                status = str(row.get("status", "")).lower()
                kind = str(row.get("dataset_kind", "")).lower()
                if status in {"validated", "ready", "modeled"} and kind not in {"draft", "definition"}:
                    return True
            except Exception:
                continue
        return False

    def _has_modeled_dataset(self, analysis_abs: str) -> bool:
        ds_dir = self._workflow_dir(analysis_abs) / "datasets"
        if not ds_dir.exists():
            return False
        for p in ds_dir.glob("*.json"):
            try:
                row = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(row, dict) and str(row.get("dataset_kind", "")).lower() == "modeled":
                    return True
            except Exception:
                continue
        return False

    def _workflow_unlocks(self, analysis_abs: str) -> Dict[str, bool]:
        wf = self._workflow_dir(analysis_abs)
        has_validated_dataset = self._has_validated_dataset(analysis_abs)
        has_modeled_dataset = self._has_modeled_dataset(analysis_abs)
        has_schema_mapping = self._dir_has_json(wf / "schema_mapping") and any(p.name != "registry.json" for p in (wf / "schema_mapping").glob("*.json"))
        has_profile = self._dir_has_json(wf / "profiling")
        has_filters = self._dir_has_json(wf / "filters")
        has_data_modeler = has_validated_dataset
        return {
            "sources": True,
            "data_modeler": has_data_modeler,
            "schema": has_modeled_dataset or has_validated_dataset,
            "value_mapping": has_schema_mapping,
            "profiling": has_modeled_dataset or has_validated_dataset,
            "filters": has_schema_mapping,
            "reports": has_filters or has_profile,
        }

    def _analysis_ns(self, sel_abs: str, suffix: str) -> str:
        h = hashlib.sha1(str(Path(sel_abs).resolve()).encode("utf-8")).hexdigest()[:10]
        return f"projects.analysis.{h}.{suffix}"

    def _src_ns(self, analysis_abs: str, source_id: str, suffix: str) -> str:
        h = hashlib.sha1(str(Path(analysis_abs).resolve()).encode("utf-8")).hexdigest()[:10]
        return f"projects.analysis.{h}.source.{source_id}.{suffix}"

    def _selected_source(self, reg: SourceRegistry) -> Optional[Dict[str, Any]]:
        sid = reg.selected_source_id() or reg.active_source_id()
        if not sid:
            return None
        return reg.get_source(sid)

    def _seed_source_vars(self, analysis_abs: str, source: Dict[str, Any]) -> Dict[str, SharedVar]:
        sid = str(source.get("source_id", ""))
        cfg = source.get("config") if isinstance(source.get("config"), dict) else {}
        configured_path = str(cfg.get("path") or cfg.get("storage_path") or "")
        return {
            "label": SharedVar(self._src_ns(analysis_abs, sid, "label"), default=str(source.get("label", ""))),
            "path": SharedVar(self._src_ns(analysis_abs, sid, "path"), default=configured_path),
            "delimiter": SharedVar(self._src_ns(analysis_abs, sid, "delimiter"), default=str(cfg.get("delimiter", ","))),
            "encoding": SharedVar(self._src_ns(analysis_abs, sid, "encoding"), default=str(cfg.get("encoding", "utf-8"))),
            "header": SharedVar(self._src_ns(analysis_abs, sid, "header"), default=bool(cfg.get("header", True))),
            "decimal": SharedVar(self._src_ns(analysis_abs, sid, "decimal"), default=str(cfg.get("decimal", "."))),
            "quotechar": SharedVar(self._src_ns(analysis_abs, sid, "quotechar"), default=str(cfg.get("quotechar", '"'))),
            "preview_rows": SharedVar(self._src_ns(analysis_abs, sid, "preview_rows"), default=int(cfg.get("preview_rows", 50))),
            "sheet_name": SharedVar(self._src_ns(analysis_abs, sid, "sheet_name"), default=str(cfg.get("sheet_name", ""))),
            "columns": SharedVar(self._src_ns(analysis_abs, sid, "columns"), default=str(cfg.get("columns", ""))),
            "rename": SharedVar(self._src_ns(analysis_abs, sid, "rename"), default=str(source.get("label", ""))),
        }

    def _new_source_vars(self, analysis_abs: str) -> Dict[str, SharedVar]:
        prefix = self._analysis_ns(analysis_abs, "new_source")
        return {
            "label": SharedVar(f"{prefix}.label", default=""),
            "type": SharedVar(f"{prefix}.type", default="csv"),
            "input_mode": SharedVar(f"{prefix}.input_mode", default="Upload file"),
            "path": SharedVar(f"{prefix}.path", default=""),
            "delimiter": SharedVar(f"{prefix}.delimiter", default=","),
            "encoding": SharedVar(f"{prefix}.encoding", default="utf-8"),
            "header": SharedVar(f"{prefix}.header", default=True),
            "decimal": SharedVar(f"{prefix}.decimal", default="."),
            "quotechar": SharedVar(f"{prefix}.quotechar", default='"'),
            "preview_rows": SharedVar(f"{prefix}.preview_rows", default=50),
            "sheet_name": SharedVar(f"{prefix}.sheet_name", default=""),
            "sql_url": SharedVar(f"{prefix}.sql_url", default=""),
            "sql_query": SharedVar(f"{prefix}.sql_query", default=""),
            "sql_table": SharedVar(f"{prefix}.sql_table", default=""),
        }

    def _load_preview(
        self,
        analysis_abs: str,
        source: Dict[str, Any],
    ) -> tuple[Optional[pd.DataFrame], Optional[str], Dict[str, Any]]:
        source_id = str(source.get("source_id") or "")
        if not source_id:
            return None, "Source has no source_id.", {}
        try:
            limit = int((source.get("config") or {}).get("preview_rows", 50) or 50)
            result = SourceManager(analysis_abs).preview(source_id, limit=limit, logical_view=True)
            return result.frame, None, result.metadata
        except Exception as exc:
            return None, str(exc), {"source_type": str(source.get("source_type") or "")}

    @staticmethod
    def _source_status_icon(source: Dict[str, Any]) -> str:
        status = str(source.get("status") or "draft").casefold()
        validation = source.get("validation") if isinstance(source.get("validation"), dict) else {}
        if status in {"validated", "ready"} and validation.get("status") not in {"invalid", "stale"}:
            return "✅"
        if status in {"error", "invalid", "broken"} or validation.get("status") == "invalid":
            return "🔴"
        return "🟡"

    def _render_register_source(self, analysis_abs: str, manager: SourceManager) -> None:
        vars = self._new_source_vars(analysis_abs)
        revision_key = f"source_add_revision::{hash(analysis_abs)}"
        revision = int(st.session_state.get(revision_key, 0) or 0)
        source_type = str(vars["type"].get("csv", trace="SVGET_NEW_SOURCE_TYPE") or "csv")
        input_mode = str(vars["input_mode"].get("Upload file", trace="SVGET_NEW_SOURCE_INPUT_MODE") or "Upload file")
        preview_key = f"source_candidate_preview::{hash(analysis_abs)}"

        W.header(self, "Add data source", level=3)
        W.caption(self, "Import, detection and first validation belong to this wizard. Registered sources are managed in the other tab.")
        W.select(
            self,
            label="Source type",
            var=vars["type"],
            options=["csv", "excel", "parquet", "json", "sql"],
            default="csv",
            widget_id=f"analysis.new_source.type.{hash(analysis_abs)}",
        )
        source_type = str(vars["type"].get("csv", trace="SVGET_NEW_SOURCE_TYPE_AFTER") or "csv")
        W.text(
            self,
            label="Source label",
            var=vars["label"],
            default="",
            placeholder="e.g. Customer survey responses",
            widget_id=f"analysis.new_source.label.{hash(analysis_abs)}",
        )

        uploaded = None
        if source_type == "sql":
            W.text(
                self,
                label="Connection string / URL",
                var=vars["sql_url"],
                default="",
                placeholder="sqlite:///data.sqlite",
                widget_id=f"analysis.new_source.sql_url.{hash(analysis_abs)}",
            )
            W.text_area(
                self,
                label="SQL query",
                var=vars["sql_query"],
                default="",
                height=120,
                widget_id=f"analysis.new_source.sql_query.{hash(analysis_abs)}",
            )
            W.text(
                self,
                label="Table name (instead of query)",
                var=vars["sql_table"],
                default="",
                widget_id=f"analysis.new_source.sql_table.{hash(analysis_abs)}",
            )
        else:
            W.radio(
                self,
                label="Input method",
                var=vars["input_mode"],
                options=["Upload file", "Existing file path"],
                default="Upload file",
                horizontal=False,
                translate_options=True,
                widget_id=f"analysis.new_source.input_mode.{hash(analysis_abs)}",
            )
            input_mode = str(vars["input_mode"].get("Upload file", trace="SVGET_NEW_SOURCE_INPUT_MODE_AFTER") or "Upload file")
            if input_mode == "Upload file":
                uploaded = W.file_uploader(
                    self,
                    label="Choose source file",
                    accept_multiple_files=False,
                    type=["csv", "txt", "tsv", "xlsx", "xls", "parquet", "json", "jsonl"],
                    widget_id=f"analysis.new_source.upload.{hash(analysis_abs)}.{revision}",
                )
                if uploaded is not None and not str(vars["label"].get("", trace="SVGET_NEW_SOURCE_LABEL_SUGGEST") or "").strip():
                    vars["label"].set(Path(uploaded.name).stem, trace="SVSET_NEW_SOURCE_LABEL_SUGGEST")
            else:
                W.text(
                    self,
                    label="Existing file path",
                    var=vars["path"],
                    default="",
                    placeholder=r"C:\data\input.csv",
                    widget_id=f"analysis.new_source.path.{hash(analysis_abs)}",
                )

            with W.expander(self, "Import settings", expanded=(source_type == "csv")):
                if source_type == "csv":
                    W.text(self, label="Delimiter", var=vars["delimiter"], default=",", widget_id=f"new.src.delimiter.{hash(analysis_abs)}")
                    W.text(self, label="Encoding", var=vars["encoding"], default="utf-8", widget_id=f"new.src.encoding.{hash(analysis_abs)}")
                    W.toggle(self, label="Header row", var=vars["header"], default=True, widget_id=f"new.src.header.{hash(analysis_abs)}")
                    W.text(self, label="Decimal", var=vars["decimal"], default=".", widget_id=f"new.src.decimal.{hash(analysis_abs)}")
                    W.text(self, label="Quote char", var=vars["quotechar"], default='"', widget_id=f"new.src.quotechar.{hash(analysis_abs)}")
                elif source_type == "excel":
                    W.text(self, label="Sheet name", var=vars["sheet_name"], default="", placeholder="Sheet1", widget_id=f"new.src.sheet.{hash(analysis_abs)}")
                W.number(
                    self,
                    label="Preview rows",
                    var=vars["preview_rows"],
                    default=50,
                    min_value=1,
                    max_value=5000,
                    step=1,
                    widget_id=f"new.src.preview_rows.{hash(analysis_abs)}",
                )

            if source_type == "csv" and W.button(
                self,
                label="Auto detect import settings",
                widget_id=f"analysis.new_source.detect.{hash(analysis_abs)}",
                width='stretch',
            ):
                try:
                    if uploaded is not None:
                        detected = SourceManager.detect_csv_settings(uploaded.getvalue())
                    else:
                        detected = SourceManager.detect_path_settings(
                            str(vars["path"].get("", trace="SVGET_NEW_SOURCE_PATH_DETECT") or ""),
                            "csv",
                        )
                    for key in ("delimiter", "encoding", "header", "quotechar"):
                        if key in detected:
                            vars[key].set(detected[key], trace=f"SVSET_NEW_SOURCE_{key.upper()}_DETECT")
                    st.session_state[f"source_add_message::{hash(analysis_abs)}"] = ("success", "Import settings were detected.")
                    st.rerun()
                except Exception as exc:
                    W.error(self, str(exc))

            if W.button(
                self,
                label="Preview before adding",
                widget_id=f"analysis.new_source.preview.{hash(analysis_abs)}",
                width='stretch',
            ):
                try:
                    config = self._new_source_config(vars, source_type)
                    frame = SourceManager.preview_candidate(
                        source_type=source_type,
                        config=config,
                        limit=int(vars["preview_rows"].get(50, trace="SVGET_NEW_SOURCE_PREVIEW_LIMIT") or 50),
                        uploaded_bytes=uploaded.getvalue() if uploaded is not None else None,
                        filename=uploaded.name if uploaded is not None else Path(str(vars["path"].get("", trace="SVGET_NEW_SOURCE_PATH_PREVIEW") or "source")).name,
                        path=None if uploaded is not None else str(vars["path"].get("", trace="SVGET_NEW_SOURCE_PATH_PREVIEW_2") or ""),
                    )
                    st.session_state[preview_key] = frame
                except Exception as exc:
                    W.error(self, str(exc))

        message = st.session_state.pop(f"source_add_message::{hash(analysis_abs)}", None)
        if message:
            kind, text = message
            getattr(W, kind)(self, text)

        if W.button(
            self,
            label="Add, validate and activate source",
            widget_id=f"analysis.new_source.add.{hash(analysis_abs)}",
            width='stretch',
        ):
            try:
                label = str(vars["label"].get("", trace="SVGET_ANALYSIS_NEW_SRC_LABEL") or "").strip()
                if source_type == "sql":
                    source, dataset = manager.register_sql(
                        label=label,
                        connection_string=str(vars["sql_url"].get("", trace="SVGET_NEW_SOURCE_SQL_URL") or ""),
                        query=str(vars["sql_query"].get("", trace="SVGET_NEW_SOURCE_SQL_QUERY") or ""),
                        table=str(vars["sql_table"].get("", trace="SVGET_NEW_SOURCE_SQL_TABLE") or ""),
                        activate=True,
                    )
                else:
                    config = self._new_source_config(vars, source_type)
                    source, dataset = manager.register_file(
                        label=label,
                        source_type=source_type,
                        config=config,
                        uploaded_bytes=uploaded.getvalue() if uploaded is not None else None,
                        filename=uploaded.name if uploaded is not None else None,
                        existing_path=None if uploaded is not None else str(vars["path"].get("", trace="SVGET_NEW_SOURCE_PATH_ADD") or ""),
                        activate=True,
                    )
                self.state.set("workflow.active_source_id", source["source_id"])
                self.state.set("workflow.active_dataset_id", dataset.get("dataset_id"))
                st.session_state[revision_key] = revision + 1
                st.session_state.pop(preview_key, None)
                for key in ("label", "path", "sql_url", "sql_query", "sql_table"):
                    vars[key].set("", trace="SVSET_NEW_SOURCE_CLEAR")
                st.session_state[f"source_flash::{hash(analysis_abs)}"] = (
                    "success",
                    f"Source added and validated: {source.get('label')} (dataset {dataset.get('dataset_id')}).",
                )
                st.rerun()
            except Exception as exc:
                W.error(self, str(exc))

        candidate = st.session_state.get(preview_key)
        if isinstance(candidate, pd.DataFrame):
            with W.expander(self, "Candidate preview", expanded=True):
                W.caption(self, f"Rows shown: {len(candidate)} · Columns: {len(candidate.columns)}")
                st.dataframe(candidate, width='stretch')

    def _new_source_config(self, vars: Dict[str, SharedVar], source_type: str) -> Dict[str, Any]:
        config: Dict[str, Any] = {
            "preview_rows": int(vars["preview_rows"].get(50, trace="SVGET_NEW_SOURCE_PREVIEW_ROWS") or 50),
        }
        if source_type == "csv":
            config.update(
                {
                    "delimiter": str(vars["delimiter"].get(",", trace="SVGET_NEW_SOURCE_DELIMITER") or ","),
                    "encoding": str(vars["encoding"].get("utf-8", trace="SVGET_NEW_SOURCE_ENCODING") or "utf-8"),
                    "header": bool(vars["header"].get(True, trace="SVGET_NEW_SOURCE_HEADER")),
                    "decimal": str(vars["decimal"].get(".", trace="SVGET_NEW_SOURCE_DECIMAL") or "."),
                    "quotechar": str(vars["quotechar"].get('"', trace="SVGET_NEW_SOURCE_QUOTE") or '"')[:1],
                }
            )
        elif source_type == "excel":
            config["sheet_name"] = str(vars["sheet_name"].get("", trace="SVGET_NEW_SOURCE_SHEET") or "").strip()
        return config

    def _render_source_selector(self, analysis_abs: str, manager: SourceManager, sources: List[Dict[str, Any]]) -> None:
        W.header(self, "Registered sources", level=3)
        if not sources:
            W.info(self, "No sources registered for this analysis yet. Use the Add source tab.")
            return
        active_id = manager.sources.active_source_id()
        selected_id = manager.sources.selected_source_id() or active_id
        active_source = manager.sources.get_source(active_id) if active_id else None
        if active_source:
            active_dataset = manager.linked_dataset_id(active_source)
            W.success(self, f"Active source: {active_source.get('label')} · dataset: {active_dataset or '-'}")
        else:
            W.warning(self, "No active source. Activate one source before Data Modeler or profiling.")

        for row in sources:
            sid = str(row.get("source_id", ""))
            label = str(row.get("label", sid))
            stype = str(row.get("source_type", "custom"))
            status = str(row.get("status", "draft"))
            managed = manager.is_managed(row)
            dataset_id = manager.linked_dataset_id(row)
            icon = self._source_status_icon(row)
            with W.expander(self, f"{icon} {label}", expanded=(sid == selected_id)):
                W.caption(self, f"Type: {stype} · Status: {status} · Origin: {'managed by program' if managed else 'external'}")
                W.caption(self, f"Source ID: `{sid}`")
                W.caption(self, f"Dataset: `{dataset_id or '-'}`")
                if sid == active_id:
                    W.success(self, "This source is active.")
                if W.button(
                    self,
                    label="Open and activate",
                    widget_id=f"src.open.activate.{sid}",
                    width='stretch',
                ):
                    dataset_id = manager.activate(sid)
                    self.state.set("workflow.active_source_id", sid)
                    self.state.set("workflow.active_dataset_id", dataset_id)
                    st.rerun()

    def _render_source_details(self, analysis_abs: str, manager: SourceManager, source: Dict[str, Any]) -> None:
        sid = str(source.get("source_id", ""))
        try:
            source = manager.reconcile(sid)
        except Exception as exc:
            W.warning(self, f"Source reconciliation warning: {exc}")
            source = manager.sources.get_source(sid) or source
        stype = str(source.get("source_type", "csv"))
        status = str(source.get("status", "draft"))
        managed = manager.is_managed(source)
        active_id = manager.sources.active_source_id()
        dataset = manager.linked_dataset(source)
        dataset_id = str((dataset or {}).get("dataset_id") or manager.linked_dataset_id(source) or "") or None
        paths = manager.source_paths(source)
        vars = self._seed_source_vars(analysis_abs, source)
        preview_meta = source.get("preview") if isinstance(source.get("preview"), dict) else {}

        W.header(self, "Source workspace", level=3)
        info = W.columns(self, 4)
        with info[0]:
            W.caption(self, f"**Source:** {source.get('label', sid)}")
        with info[1]:
            W.caption(self, f"**Type:** {stype}")
        with info[2]:
            W.caption(self, f"**Status:** {status}")
        with info[3]:
            if sid == active_id:
                W.success(self, "Active")
            else:
                W.caption(self, "Inactive")

        if managed:
            W.info(self, "This source is managed by the application. Import, file replacement and auto-detection are intentionally unavailable here.")
            if stype == "survey":
                W.caption(self, "Edit questions in Survey Designer and add responses in Response collection. Use Refresh and validate below to rebuild the analytical table.")
        else:
            W.caption(self, "This is an external source. Import, file replacement and auto-detection are performed only in Add source; the existing source exposes validation and parser settings only.")

        flash = st.session_state.pop(f"source_flash::{hash(analysis_abs)}", None)
        if flash:
            kind, text = flash
            getattr(W, kind)(self, text)

        with W.expander(self, "Source actions", expanded=True):
            if W.button(self, label="Set as active source", widget_id=f"src.act.activate.{sid}", width='stretch'):
                try:
                    active_dataset_id = manager.activate(sid)
                    self.state.set("workflow.active_source_id", sid)
                    self.state.set("workflow.active_dataset_id", active_dataset_id)
                    st.rerun()
                except Exception as exc:
                    W.error(self, str(exc))

            if W.button(self, label="Preview logical data", widget_id=f"src.act.preview.{sid}", width='stretch'):
                try:
                    limit = int(vars["preview_rows"].get(50, trace="SVGET_SRC_PREVIEW_ROWS") or 50)
                    result = manager.preview(sid, limit=limit, logical_view=True)
                    st.session_state[f"preview_df::{sid}"] = result.frame
                    st.session_state[f"source_flash::{hash(analysis_abs)}"] = (
                        "success",
                        f"Preview ready: {len(result.frame)} rows, {len(result.frame.columns)} columns.",
                    )
                    st.rerun()
                except Exception as exc:
                    W.error(self, str(exc))

            validate_label = "Refresh and validate managed source" if managed else "Validate source"
            if W.button(self, label=validate_label, widget_id=f"src.act.validate.{sid}", width='stretch'):
                try:
                    validated = manager.validate(sid, activate=(sid == active_id))
                    if sid == active_id:
                        self.state.set("workflow.active_dataset_id", validated.get("dataset_id"))
                    result = manager.preview(
                        sid,
                        limit=int(vars["preview_rows"].get(50, trace="SVGET_SRC_PREVIEW_AFTER_VALIDATE") or 50),
                    )
                    st.session_state[f"preview_df::{sid}"] = result.frame
                    st.session_state[f"source_flash::{hash(analysis_abs)}"] = (
                        "success",
                        f"Source validated. Dataset: {validated.get('dataset_id')}.",
                    )
                    st.rerun()
                except Exception as exc:
                    W.error(self, str(exc))

        validation = source.get("validation") if isinstance(source.get("validation"), dict) else {}
        with W.expander(self, "Validation and activity", expanded=True):
            W.caption(self, f"Source status: `{status}`")
            W.caption(self, f"Validation status: `{validation.get('status') or 'not validated'}`")
            W.caption(self, f"Last validation: `{validation.get('validated_at') or '-'}`")
            W.caption(self, f"Last preview: `{preview_meta.get('previewed_at') or '-'}`")
            W.caption(self, f"Rows in last check: `{validation.get('rows', preview_meta.get('rows_preview', '-'))}`")
            W.caption(self, f"Columns in last check: `{validation.get('columns', preview_meta.get('columns_count', '-'))}`")
            W.caption(self, f"Active source ID: `{active_id or '-'}`")
            W.caption(self, f"Active dataset ID: `{manager.datasets.active_dataset_id() or '-'}`")
            if validation.get("error"):
                W.error(self, str(validation.get("error")))

        with W.expander(self, "Storage and linkage", expanded=True):
            metadata_paths = manager.metadata_paths(source)
            W.caption(self, f"Source metadata: `{metadata_paths.get('source_metadata_path') or '-'}`")
            W.caption(self, f"Linked dataset: `{dataset_id or '-'}`")
            if dataset_id:
                W.caption(self, f"Dataset metadata: `{metadata_paths.get('dataset_metadata_path') or '-'}`")
            W.caption(self, f"Configured source path: `{paths.get('configured_path') or '-'}`")
            W.caption(self, f"Dataset data path: `{paths.get('dataset_path') or '-'}`")
            if paths.get("resolved_path"):
                try:
                    relative_resolved = Path(str(paths["resolved_path"])).resolve().relative_to(Path(analysis_abs).resolve()).as_posix()
                except Exception:
                    relative_resolved = str(paths["resolved_path"])
                W.caption(self, f"Resolved physical file: `{relative_resolved}`")
            if stype == "survey":
                try:
                    from survey_studio.surveys import SurveyService

                    manifest = SurveyService(analysis_abs).storage_manifest(str((source.get("config") or {}).get("survey_id") or ""))
                    W.caption(self, f"Source of truth (SQLite): `{manifest.get('database_path')}`")
                    W.caption(self, f"Analytical copy used by Data Modeler: `{manifest.get('analytical_dataset_path')}`")
                except Exception:
                    pass
            source_resolved = paths.get("source_resolved_path")
            dataset_resolved = paths.get("dataset_resolved_path")
            if source_resolved and dataset_resolved:
                try:
                    paths_match = Path(str(source_resolved)).resolve() == Path(str(dataset_resolved)).resolve()
                except Exception:
                    paths_match = source_resolved == dataset_resolved
                if paths_match:
                    W.success(self, "Source and dataset resolve to the same physical data file.")
                else:
                    W.warning(self, "Source and dataset resolve to different files. Validate the source to synchronize the analytical dataset.")

        with W.expander(self, "Rename source", expanded=False):
            W.text(self, label="Source name", var=vars["rename"], default=str(source.get("label", "")), widget_id=f"src.rename.input.{sid}")
            if W.button(self, label="Save source name", widget_id=f"src.rename.{sid}", width='stretch'):
                try:
                    manager.rename(sid, str(vars["rename"].get("", trace="SVGET_SRC_RENAME") or ""))
                    st.rerun()
                except Exception as exc:
                    W.error(self, str(exc))

        if not managed:
            with W.expander(self, "Parser settings for the existing source", expanded=False):
                W.warning(self, "Changing parser settings marks the source as stale. File import and replacement are available only in Add source.")
                if stype == "csv":
                    W.text(self, label="Delimiter", var=vars["delimiter"], default=",", widget_id=f"src.cfg.delim.{sid}")
                    W.text(self, label="Encoding", var=vars["encoding"], default="utf-8", widget_id=f"src.cfg.enc.{sid}")
                    W.toggle(self, label="Header row", var=vars["header"], default=True, widget_id=f"src.cfg.header.{sid}")
                    W.text(self, label="Decimal", var=vars["decimal"], default=".", widget_id=f"src.cfg.decimal.{sid}")
                    W.text(self, label="Quote char", var=vars["quotechar"], default='"', widget_id=f"src.cfg.quote.{sid}")
                elif stype == "excel":
                    W.text(self, label="Sheet name", var=vars["sheet_name"], default="", widget_id=f"src.cfg.sheet.{sid}")
                W.number(self, label="Preview rows", var=vars["preview_rows"], default=50, min_value=1, max_value=5000, step=1, widget_id=f"src.cfg.preview_rows.{sid}")
                if W.button(self, label="Save configuration", widget_id=f"src.act.save.{sid}", width='stretch'):
                    config: Dict[str, Any] = {
                        "path": str(paths.get("configured_path") or "").strip(),
                        "preview_rows": int(vars["preview_rows"].get(50, trace="SVGET_SRC_PREVIEW_ROWS_SAVE") or 50),
                    }
                    if stype == "csv":
                        config.update(
                            {
                                "delimiter": str(vars["delimiter"].get(",", trace="SVGET_SRC_DELIM") or ","),
                                "encoding": str(vars["encoding"].get("utf-8", trace="SVGET_SRC_ENC") or "utf-8"),
                                "header": bool(vars["header"].get(True, trace="SVGET_SRC_HEADER")),
                                "decimal": str(vars["decimal"].get(".", trace="SVGET_SRC_DECIMAL") or "."),
                                "quotechar": str(vars["quotechar"].get('"', trace="SVGET_SRC_QUOTE") or '"')[:1],
                            }
                        )
                    elif stype == "excel":
                        config["sheet_name"] = str(vars["sheet_name"].get("", trace="SVGET_SRC_SHEET") or "")
                    try:
                        manager.update_external_config(sid, config)
                        st.session_state[f"source_flash::{hash(analysis_abs)}"] = ("warning", "Configuration saved. Validate the source again.")
                        st.rerun()
                    except Exception as exc:
                        W.error(self, str(exc))

        with W.expander(self, "Source schema", expanded=False):
            current = manager.sources.get_source(sid) or source
            pmeta = current.get("preview") if isinstance(current.get("preview"), dict) else {}
            W.caption(self, f"Rows in last preview: {pmeta.get('rows_preview', '-')}")
            W.caption(self, f"Columns: {pmeta.get('columns_count', '-')}")
            for column in list(pmeta.get("columns") or []):
                W.write(f"- {column}")

        frame = st.session_state.get(f"preview_df::{sid}")
        if isinstance(frame, pd.DataFrame):
            with W.expander(self, "Preview data", expanded=True):
                st.dataframe(frame, width='stretch')

        current = manager.sources.get_source(sid) or source
        pmeta = current.get("preview") if isinstance(current.get("preview"), dict) else {}
        if pmeta.get("error"):
            with W.expander(self, "Preview or validation error", expanded=True):
                W.error(self, str(pmeta.get("error")))

        if not managed:
            with W.expander(self, "Danger zone", expanded=False):
                W.warning(self, "Deleting an external source removes its source and dataset metadata and the imported copy under .workflow/uploads.")
                if W.button(self, label="Delete source", widget_id=f"src.act.delete.{sid}", width='stretch'):
                    try:
                        manager.delete(sid)
                        self.state.set("workflow.active_source_id", manager.sources.active_source_id())
                        self.state.set("workflow.active_dataset_id", manager.datasets.active_dataset_id())
                        st.rerun()
                    except Exception as exc:
                        W.error(self, str(exc))
        else:
            W.caption(self, "Managed sources cannot be deleted here. Delete the survey or originating object in its own module.")

    def _render_sources_step(self, analysis_abs: str) -> None:
        manager = SourceManager(analysis_abs)
        for row in manager.sources.list_sources():
            try:
                manager.reconcile(str(row.get("source_id") or ""), refresh_missing_managed=True)
            except Exception:
                continue
        sources = manager.sources.list_sources()
        selected = self._selected_source(manager.sources)
        registered_tab, add_tab = st.tabs([_tr("Registered sources"), _tr("Add source")])
        with registered_tab:
            self._render_source_selector(analysis_abs, manager, sources)
            if selected:
                W.markdown(self, "---")
                self._render_source_details(analysis_abs, manager, selected)
            else:
                W.info(self, "Select a source in the project tree or open one above.")
        with add_tab:
            self._render_register_source(analysis_abs, manager)

    def _dataset_choices(self, analysis_abs: str) -> List[dict]:
        out = []
        ds_dir = self._workflow_dir(analysis_abs) / "datasets"
        if not ds_dir.exists():
            return out
        src_reg = SourceRegistry(analysis_abs)
        src_map = {str(s.get("source_id")): s for s in src_reg.list_sources()}
        model_reg = DataModelRegistry(analysis_abs)
        model_map = {str(m.get("model_id")): m for m in model_reg.list_models()}
        try:
            dataset_loader = DatasetLoader(analysis_abs)
        except Exception:
            dataset_loader = None
        for p in sorted(ds_dir.glob("*.json"), key=lambda x: x.name.lower()):
            try:
                row = json.loads(p.read_text(encoding="utf-8"))
                if not isinstance(row, dict):
                    continue
            except Exception:
                continue
            dataset_id = str(row.get("dataset_id") or p.stem)
            if dataset_loader is not None:
                try:
                    source_view = dataset_loader.load_source_view(dataset_id, limit=5)
                    contract = dataset_loader.source_contract(
                        dataset_id,
                        physical_columns=source_view.columns,
                    )
                    row["columns"] = [str(column) for column in source_view.columns]
                    row["columns_count"] = len(source_view.columns)
                    row["dtypes"] = {
                        str(column): str(dtype) for column, dtype in source_view.dtypes.items()
                    }
                    row["tabular_contract"] = contract.summary()
                except Exception:
                    pass
            source_id = str(row.get("source_id", ""))
            label = str(row.get("source_label") or row.get("dataset_id") or p.stem)
            if source_id in src_map:
                label = str(src_map[source_id].get("label") or label)
            if str(row.get("dataset_kind") or "").lower() == "modeled":
                model_id = str(row.get("model_id") or "")
                model = model_map.get(model_id) or {}
                label = str(model.get("model_name") or row.get("source_label") or label)
            classification = DatasetLoader.classify_metadata(row)
            out.append(
                {
                    "dataset_id": dataset_id,
                    "source_id": source_id,
                    "label": label,
                    "row": row,
                    **classification,
                }
            )
        return out

    def _seed_map_var(self, analysis_abs: str, mapping_id: str, col_idx: Any, field: str, default):
        return SharedVar(self._analysis_ns(analysis_abs, f"schema.{mapping_id}.{col_idx}.{field}"), default=default)

    def _render_schema_step(self, analysis_abs: str) -> None:
        all_choices = self._dataset_choices(analysis_abs)
        choices = [choice for choice in all_choices if bool(choice.get("analytical", True))]
        if not choices:
            choices = all_choices
        if not choices:
            W.warning(self, "No validated dataset found. First validate at least one source in Sources.")
            return

        loader = DatasetLoader(analysis_abs)
        schema_reg = SchemaMappingRegistry(analysis_abs)
        active_mapping_id = self.state.get("workflow.active_schema_mapping_id", None)
        active_dataset_id = str(self.state.get("workflow.active_dataset_id", "") or "")
        if not active_dataset_id:
            try:
                active_dataset_id = str(DatasetRegistry(analysis_abs).active_dataset_id() or "")
            except Exception:
                active_dataset_id = ""

        choice_by_dataset = {str(choice["dataset_id"]): choice for choice in choices}
        dataset_ids = list(choice_by_dataset)
        chosen_dataset_id = active_dataset_id if active_dataset_id in choice_by_dataset else dataset_ids[0]
        chosen = choice_by_dataset[chosen_dataset_id]
        chosen_source_id = str(chosen.get("source_id") or "")
        ds_row = dict(chosen.get("row") or {})

        # Dataset labels, not source IDs, are the selector identity.  This
        # prevents a metadata dataset sharing the same source_id from silently
        # replacing the respondent-answer table.
        display_labels: dict[str, str] = {}
        used_labels: dict[str, int] = {}
        for dataset_id in dataset_ids:
            choice = choice_by_dataset[dataset_id]
            base = str(choice.get("label") or dataset_id)
            used_labels[base] = used_labels.get(base, 0) + 1
            display_labels[dataset_id] = (
                base if used_labels[base] == 1 else f"{base} [{dataset_id[-6:]}]"
            )

        W.header(self, "Schema mapping", level=3)
        top = W.columns(self, 3)
        with top[0]:
            W.caption(self, f"Source: `{str(chosen.get('label') or chosen_source_id or '-')}`")
        with top[1]:
            W.caption(self, f"Dataset: `{chosen_dataset_id}`")
        with top[2]:
            W.caption(self, f"Columns: [{len(ds_row.get('columns', []) or [])}]")

        with W.expander(self, "Mapping context", expanded=True):
            dataset_selector_key = self._analysis_ns(analysis_abs, "schema.dataset_id")
            dataset_default_label = display_labels[chosen_dataset_id]
            dataset_var = SharedVar(dataset_selector_key, default=dataset_default_label)
            options = [display_labels[dataset_id] for dataset_id in dataset_ids]
            W.select(
                self,
                label="Dataset to map",
                var=dataset_var,
                options=options,
                default=dataset_default_label,
                widget_id=f"schema.dataset.select.{hash(analysis_abs)}",
            )
            selected_label = str(
                dataset_var.get(dataset_default_label, trace="SVGET_SCHEMA_DATASET_SEL")
                or dataset_default_label
            )
            reverse = {label: dataset_id for dataset_id, label in display_labels.items()}
            new_dataset_id = reverse.get(selected_label, chosen_dataset_id)
            if new_dataset_id != chosen_dataset_id:
                new_choice = choice_by_dataset[new_dataset_id]
                new_source_id = str(new_choice.get("source_id") or "")
                self.state.set("workflow.active_dataset_id", new_dataset_id)
                self.state.set("workflow.active_source_id", new_source_id)
                self.state.set("workflow.active_schema_mapping_id", None)
                try:
                    DatasetRegistry(analysis_abs).set_active(new_dataset_id)
                except Exception:
                    pass
                if new_source_id:
                    try:
                        SourceRegistry(analysis_abs).set_active(new_source_id, sync_dataset=True)
                    except Exception:
                        pass
                st.rerun()

            mappings = schema_reg.list_mappings(
                dataset_id=chosen_dataset_id,
                source_id=chosen_source_id,
            )
            mapping_names = [str(mapping.get("mapping_name") or mapping.get("mapping_id")) for mapping in mappings]
            mapping_ids = [str(mapping.get("mapping_id")) for mapping in mappings]
            selected_registry_id = schema_reg.selected_mapping_id(
                dataset_id=chosen_dataset_id,
                source_id=chosen_source_id,
            )
            current_map_id = (
                str(active_mapping_id)
                if str(active_mapping_id) in mapping_ids
                else str(selected_registry_id or "")
            )
            if current_map_id not in mapping_ids:
                current_map_id = mapping_ids[0] if mapping_ids else "__new__"
            map_options = mapping_names + ["<Create new mapping>"]
            map_default = (
                mapping_names[mapping_ids.index(current_map_id)]
                if current_map_id in mapping_ids
                else "<Create new mapping>"
            )
            map_var = SharedVar(
                self._analysis_ns(analysis_abs, f"schema.mapping_select.{chosen_dataset_id}"),
                default=map_default,
            )
            W.select(
                self,
                label="Mapping",
                var=map_var,
                options=map_options,
                default=map_default,
                widget_id=f"schema.mapping.select.{hash(analysis_abs)}.{chosen_dataset_id}",
            )
            chosen_map_name = str(map_var.get(map_default, trace="SVGET_SCHEMA_MAPPING_SEL") or map_default)
            if chosen_map_name == "<Create new mapping>":
                current_map = None
            else:
                index = mapping_names.index(chosen_map_name) if chosen_map_name in mapping_names else 0
                current_map = mappings[index]
                self.state.set("workflow.active_schema_mapping_id", current_map["mapping_id"])
                schema_reg.set_selected(
                    str(current_map["mapping_id"]),
                    dataset_id=chosen_dataset_id,
                    source_id=chosen_source_id,
                )

            new_map_name_var = SharedVar(
                self._analysis_ns(analysis_abs, f"schema.new_mapping_name.{chosen_dataset_id}"),
                default=f"{str(chosen.get('label') or chosen_dataset_id)} mapping",
            )
            if current_map is None:
                W.text(
                    self,
                    label="New mapping name",
                    var=new_map_name_var,
                    default=f"{str(chosen.get('label') or chosen_dataset_id)} mapping",
                    widget_id=f"schema.mapping.newname.{hash(analysis_abs)}.{chosen_dataset_id}",
                )

            show_technical_var = SharedVar(
                self._analysis_ns(analysis_abs, f"schema.show_technical.{chosen_dataset_id}"),
                default=False,
            )
            W.toggle(
                self,
                label="Show technical response fields and storage aliases",
                var=show_technical_var,
                default=False,
                widget_id=f"schema.show_technical.{hash(analysis_abs)}.{chosen_dataset_id}",
            )
            show_technical = bool(
                show_technical_var.get(False, trace="SVGET_SCHEMA_SHOW_TECHNICAL")
            )

        contract_rows, contract, source_preview = loader.schema_editor_rows(
            chosen_dataset_id,
            include_technical=True,
            limit=25,
        )
        contract_by_column = {str(row["raw_name"]): dict(row) for row in contract_rows}

        if current_map and isinstance(current_map.get("columns"), list):
            rows: list[dict[str, Any]] = []
            used_columns: set[str] = set()
            for saved in list(current_map.get("columns") or []):
                if not isinstance(saved, dict):
                    continue
                resolved = (
                    contract.resolve_column(saved.get("raw_name"))
                    or contract.resolve_column(saved.get("display_label"))
                    or contract.resolve_column(saved.get("semantic_name"))
                )
                if not resolved or resolved in used_columns:
                    continue
                base = dict(contract_by_column.get(resolved) or {"raw_name": resolved})
                base.update(
                    {
                        "raw_name": resolved,
                        "physical_name": base.get("physical_name") or contract.source_to_physical.get(resolved, resolved),
                        "dtype": base.get("dtype") or str(saved.get("dtype") or ""),
                        "use": bool(saved.get("use", base.get("use", True))),
                        "display_label": str(saved.get("display_label") or resolved),
                        "semantic_name": str(saved.get("semantic_name") or saved.get("display_label") or resolved),
                        "role": base.get("role") or str(saved.get("role") or ""),
                        "technical": bool(base.get("technical", False)),
                    }
                )
                rows.append(base)
                used_columns.add(resolved)
            for source_row in contract_rows:
                raw_name = str(source_row["raw_name"])
                if raw_name not in used_columns:
                    rows.append(dict(source_row))
        else:
            rows = [dict(row) for row in contract_rows]

        mapping_id = str((current_map or {}).get("mapping_id") or f"__new__{chosen_dataset_id}")

        def row_token(row: dict[str, Any]) -> str:
            raw_name = str(row.get("raw_name") or "column")
            return hashlib.sha1(raw_name.encode("utf-8")).hexdigest()[:12]

        def suggested_label(row: dict[str, Any]) -> str:
            raw_name = str(row.get("raw_name") or "")
            if contract.is_survey_responses:
                return raw_name
            return _title_from_raw(raw_name)

        def render_rows(title: str, selected_rows: list[dict[str, Any]], *, expanded: bool) -> None:
            if not selected_rows:
                return
            with W.expander(self, title, expanded=expanded):
                h1, h2, h3, h4 = W.columns(self, [1, 3, 3, 3])
                with h1:
                    W.caption(self, "Use")
                with h2:
                    W.caption(self, "Source column / Type")
                with h3:
                    W.caption(self, "Display label")
                with h4:
                    W.caption(self, "Semantic name")

                for row in selected_rows:
                    token = row_token(row)
                    c1, c2, c3, c4 = W.columns(self, [1, 3, 3, 3])
                    use_var = self._seed_map_var(
                        analysis_abs,
                        mapping_id,
                        token,
                        "use",
                        bool(row.get("use", True)),
                    )
                    display_var = self._seed_map_var(
                        analysis_abs,
                        mapping_id,
                        token,
                        "display",
                        str(row.get("display_label") or row.get("raw_name") or ""),
                    )
                    semantic_var = self._seed_map_var(
                        analysis_abs,
                        mapping_id,
                        token,
                        "semantic",
                        str(row.get("semantic_name") or row.get("display_label") or row.get("raw_name") or ""),
                    )
                    with c1:
                        W.toggle(
                            self,
                            label="",
                            var=use_var,
                            default=bool(row.get("use", True)),
                            widget_id=f"schema.row.use.{mapping_id}.{token}",
                        )
                    with c2:
                        raw_name = str(row.get("raw_name") or "")
                        W.caption(self, f"{raw_name} / {str(row.get('dtype') or '')}")
                        samples = [str(value) for value in list(row.get("sample_values") or [])]
                        if samples:
                            W.caption(self, f"Examples: {', '.join(samples)}")
                        physical_name = str(row.get("physical_name") or "")
                        if show_technical and physical_name and physical_name != raw_name:
                            W.caption(self, f"Storage alias: `{physical_name}`")
                    with c3:
                        W.text(
                            self,
                            label="",
                            var=display_var,
                            default=str(row.get("display_label") or row.get("raw_name") or ""),
                            widget_id=f"schema.row.display.{mapping_id}.{token}",
                        )
                    with c4:
                        W.text(
                            self,
                            label="",
                            var=semantic_var,
                            default=str(row.get("semantic_name") or row.get("display_label") or row.get("raw_name") or ""),
                            widget_id=f"schema.row.semantic.{mapping_id}.{token}",
                        )

        analytical_rows = [row for row in rows if not bool(row.get("technical"))]
        technical_rows = [row for row in rows if bool(row.get("technical"))]
        render_rows("Analytical columns", analytical_rows, expanded=True)
        if technical_rows and show_technical:
            render_rows("Technical response metadata", technical_rows, expanded=False)
            W.caption(
                self,
                "Technical response IDs, timestamps and consent are optional. They are separated from questionnaire answers and are never survey-definition fields.",
            )

        def collect_rows() -> list[dict[str, Any]]:
            output: list[dict[str, Any]] = []
            for row in rows:
                token = row_token(row)
                use_var = self._seed_map_var(
                    analysis_abs,
                    mapping_id,
                    token,
                    "use",
                    bool(row.get("use", True)),
                )
                display_var = self._seed_map_var(
                    analysis_abs,
                    mapping_id,
                    token,
                    "display",
                    str(row.get("display_label") or row.get("raw_name") or ""),
                )
                semantic_var = self._seed_map_var(
                    analysis_abs,
                    mapping_id,
                    token,
                    "semantic",
                    str(row.get("semantic_name") or row.get("display_label") or row.get("raw_name") or ""),
                )
                output.append(
                    {
                        "raw_name": str(row.get("raw_name") or ""),
                        "physical_name": str(row.get("physical_name") or ""),
                        "dtype": str(row.get("dtype") or ""),
                        "use": bool(use_var.get(bool(row.get("use", True)), trace=f"SVGET_SCHEMA_USE_{token}")),
                        "display_label": str(display_var.get("", trace=f"SVGET_SCHEMA_DISPLAY_{token}") or ""),
                        "semantic_name": str(semantic_var.get("", trace=f"SVGET_SCHEMA_SEM_{token}") or ""),
                        "role": str(row.get("role") or ""),
                    }
                )
            return output

        actions = W.columns(self, 3)
        with actions[0]:
            if W.button(
                self,
                label="Apply heuristic",
                widget_id=f"schema.heuristic.{hash(analysis_abs)}.{chosen_dataset_id}",
            ):
                for row in rows:
                    token = row_token(row)
                    suggestion = suggested_label(row)
                    self._seed_map_var(analysis_abs, mapping_id, token, "display", suggestion).set(
                        suggestion,
                        trace=f"SVSET_SCHEMA_HEUR_DISPLAY_{token}",
                    )
                    self._seed_map_var(analysis_abs, mapping_id, token, "semantic", suggestion).set(
                        suggestion,
                        trace=f"SVSET_SCHEMA_HEUR_SEM_{token}",
                    )
                st.rerun()
        with actions[1]:
            if W.button(
                self,
                label="Reset from source table",
                widget_id=f"schema.reset.{hash(analysis_abs)}.{chosen_dataset_id}",
            ):
                for row in rows:
                    token = row_token(row)
                    default_use = not bool(row.get("technical")) if contract.is_survey_responses else True
                    suggestion = suggested_label(row)
                    self._seed_map_var(analysis_abs, mapping_id, token, "use", default_use).set(
                        default_use,
                        trace=f"SVSET_SCHEMA_RESET_USE_{token}",
                    )
                    self._seed_map_var(analysis_abs, mapping_id, token, "display", suggestion).set(
                        suggestion,
                        trace=f"SVSET_SCHEMA_RESET_DISPLAY_{token}",
                    )
                    self._seed_map_var(analysis_abs, mapping_id, token, "semantic", suggestion).set(
                        suggestion,
                        trace=f"SVSET_SCHEMA_RESET_SEM_{token}",
                    )
                st.rerun()
        with actions[2]:
            if W.button(
                self,
                label="Save schema mapping",
                widget_id=f"schema.save.{hash(analysis_abs)}.{chosen_dataset_id}",
            ):
                columns = collect_rows()
                if current_map is None:
                    new_name = str(new_map_name_var.get("", trace="SVGET_SCHEMA_NEW_NAME") or "").strip()
                    created = schema_reg.create_mapping(
                        mapping_name=new_name or f"{str(chosen.get('label') or chosen_dataset_id)} mapping",
                        dataset_id=chosen_dataset_id,
                        source_id=chosen_source_id,
                        columns=columns,
                        status="ready",
                    )
                    self.state.set("workflow.active_schema_mapping_id", created["mapping_id"])
                else:
                    schema_reg.update_mapping(
                        str(current_map["mapping_id"]),
                        {
                            "mapping_name": current_map.get("mapping_name", ""),
                            "columns": columns,
                            "status": "ready",
                            "tabular_contract_version": contract.version,
                        },
                    )
                st.rerun()

        with W.expander(self, "Source table preview", expanded=False):
            W.caption(
                self,
                "This is the CSV-compatible table presented to Schema mapping before user renaming. Survey questions are ordinary columns; survey-definition metadata is not part of this table.",
            )
            preview_columns = list(source_preview.columns)
            if contract.is_survey_responses and not show_technical:
                preview_columns = [
                    column for column in contract.answer_columns if column in source_preview.columns
                ] or preview_columns
            st.dataframe(
                source_preview.loc[:, preview_columns],
                width="stretch",
                hide_index=True,
            )

        try:
            mapped_preview = loader.load(chosen_dataset_id, limit=25)
            mapping_report = loader.last_mapping_report(chosen_dataset_id)
            with W.expander(self, "Applied schema preview", expanded=False):
                W.caption(
                    self,
                    "This is the logical table used by Profiling, Filters, Charts, Reports and Data Modeler.",
                )
                st.dataframe(mapped_preview, width="stretch", hide_index=True)
                for warning in list(mapping_report.get("warnings") or []):
                    W.warning(
                        self,
                        str(warning.get("message") if isinstance(warning, dict) else warning),
                    )
        except Exception as exc:
            with W.expander(self, "Applied schema preview", expanded=False):
                W.warning(self, str(exc))

    def _render_value_mapping_step(self, analysis_abs: str) -> None:
        return render_value_mapping_step(self, analysis_abs)
    def _render_unimplemented_step(self, analysis_abs: str, step: str) -> None:
        W.header(self, _WORKFLOW_LABELS.get(step, step), level=3)
        W.caption(self, f"Analysis: `{analysis_abs}`")
        W.info(self,"This step is unlocked, but it is not implemented yet in this stage.")

    def _render_locked_step(self, analysis_abs: str, step: str) -> None:
        W.header(self, _WORKFLOW_LABELS.get(step, step), level=3)
        W.caption(self, f"Analysis: `{analysis_abs}`")
        if step == "data_modeler":
            W.warning(self,"This step is locked. First validate at least one data source in Sources.")
            return
        if step == "schema":
            W.warning(self,"This step is locked. First validate at least one data source or materialize a modeled dataset.")
            return
        if step == "value_mapping":
            W.warning(self,"This step is locked. First complete and save Schema mapping.")
            return
        if step == "profiling":
            W.warning(self,"This step is locked. First validate at least one data source or materialize a modeled dataset.")
            return
        if step == "filters":
            W.warning(self,"This step is locked. First complete and save Schema mapping.")
            return
        if step == "reports":
            W.warning(self,"This step is locked. First create Filters or Profiling outputs.")
            return
        W.warning(self,"This step is locked.")

    def render(self, area: str = "body") -> None:
        analysis_abs = self.state.get("workflow.active_analysis", None)
        step = self.state.get("workflow.active_step", None)
        selection_kind = self.state.get("workflow.selection_kind", None)

        if not analysis_abs:
            W.header(self, "Analysis workflow", level=3)
            W.info(self,"Select an analysis or one of its workflow steps in the Projects tree.")
            return

        if selection_kind == "analysis" or not step:
            # The analysis root is a real workspace, not a placeholder.
            # It exposes Overview, Survey designer, Collect responses
            # and Responses through the current shared implementation.
            SurveyStudioWorkspace(
                self.state,
                instance_id=f"{self._instance_id}.analysis_home",
            ).render_section(str(analysis_abs), "analysis_home")
            return

        if step == "sources":                                                                     
            self._render_sources_step(str(analysis_abs))
            return
        if step == "data_modeler":
            unlocks = self._workflow_unlocks(str(analysis_abs))
            if unlocks.get("data_modeler", False):
                render_data_modeler_step(self.state, str(analysis_abs))
            else:
                self._render_locked_step(str(analysis_abs), str(step))
            return

        unlocks = self._workflow_unlocks(str(analysis_abs))
        if unlocks.get(str(step), False):
            if step == "schema":
                self._render_schema_step(str(analysis_abs))
            elif step == "value_mapping":
                self._render_value_mapping_step(str(analysis_abs))
            else:
                self._render_unimplemented_step(str(analysis_abs), str(step))
        else:
            self._render_locked_step(str(analysis_abs), str(step))
