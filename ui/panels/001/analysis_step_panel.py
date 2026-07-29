from __future__ import annotations
from pathlib import Path
import hashlib
import csv
from typing import Any, Dict, List, Optional
import re
import json

import pandas as pd
import streamlit as st

from ui.panels.base_panel import BasePanel
from ui.widgets import Widgets as W
from core.shared_var import SharedVar
from core.source_registry import SourceRegistry
from core.schema_mapping_registry import SchemaMappingRegistry
from core.value_mapping_registry import ValueMappingRegistry


_WORKFLOW_LABELS = {
    "sources": "Sources",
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
                if isinstance(row, dict) and str(row.get("status", "")).lower() == "validated":
                    return True
            except Exception:
                continue
        return False

    def _workflow_unlocks(self, analysis_abs: str) -> Dict[str, bool]:
        wf = self._workflow_dir(analysis_abs)
        has_validated_dataset = self._has_validated_dataset(analysis_abs)
        has_schema_mapping = self._dir_has_json(wf / "schema_mapping") and any(p.name != "registry.json" for p in (wf / "schema_mapping").glob("*.json"))
        has_profile = self._dir_has_json(wf / "profiling")
        has_filters = self._dir_has_json(wf / "filters")
        return {
            "sources": True,
            "schema": has_validated_dataset,
            "value_mapping": has_schema_mapping,
            "profiling": has_validated_dataset,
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
        cfg = source.get("config") or {}
        return {
            "label": SharedVar(self._src_ns(analysis_abs, sid, "label"), default=str(source.get("label", ""))),
            "path": SharedVar(self._src_ns(analysis_abs, sid, "path"), default=str(cfg.get("path", ""))),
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

    def _csv_auto_detect(self, path: str) -> Dict[str, Any]:
        p = Path(path)
        out: Dict[str, Any] = {}
        if not p.exists() or not p.is_file():
            return out
        raw = b""
        try:
            with p.open("rb") as fh:
                raw = fh.read(8192)
        except Exception:
            return out
        candidate_enc = ["utf-8", "utf-8-sig", "cp1250", "latin1"]
        sample = None
        used_enc = None
        for enc in candidate_enc:
            try:
                sample = raw.decode(enc)
                used_enc = enc
                break
            except Exception:
                continue
        if sample is None:
            return out
        out["encoding"] = used_enc or "utf-8"
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;|\t")
            out["delimiter"] = getattr(dialect, "delimiter", ",") or ","
            out["quotechar"] = getattr(dialect, "quotechar", '"') or '"'
        except Exception:
            counts = {d: sample.count(d) for d in [",", ";", "\t", "|"]}
            out["delimiter"] = max(counts, key=counts.get) if counts else ","
            out["quotechar"] = '"'
        try:
            out["header"] = bool(csv.Sniffer().has_header(sample))
        except Exception:
            out["header"] = True
        return out

    def _load_preview(self, source: Dict[str, Any]) -> tuple[Optional[pd.DataFrame], Optional[str], Dict[str, Any]]:
        stype = str(source.get("source_type", "csv"))
        cfg = source.get("config") or {}
        path = str(cfg.get("path", "")).strip()
        if not path:
            return None, "No file path configured.", {}
        p = Path(path)
        if not p.exists():
            return None, f"Path does not exist: {path}", {}
        if not p.is_file():
            return None, f"Path is not a file: {path}", {}
        preview_rows = int(cfg.get("preview_rows", 50) or 50)
        meta: Dict[str, Any] = {"path": path, "source_type": stype}
        try:
            if stype == "csv":
                df = pd.read_csv(
                    p,
                    sep=str(cfg.get("delimiter", ",") or ","),
                    encoding=str(cfg.get("encoding", "utf-8") or "utf-8"),
                    header=0 if bool(cfg.get("header", True)) else None,
                    decimal=str(cfg.get("decimal", ".") or "."),
                    quotechar=str(cfg.get("quotechar", '"') or '"')[:1],
                    nrows=preview_rows,
                    low_memory=False,
                )
            elif stype == "parquet":
                cols_raw = str(cfg.get("columns", "") or "").strip()
                cols = [c.strip() for c in cols_raw.split(",") if c.strip()] if cols_raw else None
                df = pd.read_parquet(p, columns=cols)
                if preview_rows > 0:
                    df = df.head(preview_rows)
            elif stype == "excel":
                sheet_name = str(cfg.get("sheet_name", "") or "").strip() or 0
                df = pd.read_excel(p, sheet_name=sheet_name, header=0 if bool(cfg.get("header", True)) else None)
                if preview_rows > 0:
                    df = df.head(preview_rows)
            else:
                return None, f"Preview for source type '{stype}' is not implemented yet.", meta
            meta.update(
                {
                    "rows_preview": int(len(df.index)),
                    "columns_count": int(len(df.columns)),
                    "columns": [str(c) for c in list(df.columns)],
                    "dtypes": {str(k): str(v) for k, v in df.dtypes.astype(str).to_dict().items()},
                }
            )
            return df, None, meta
        except Exception as e:
            return None, str(e), meta

    def _load_unique_values(self, source: Dict[str, Any], column: str, limit: int = 20) -> tuple[list[str], Optional[str], int]:
        stype = str(source.get("source_type", "csv"))
        cfg = source.get("config") or {}
        path = str(cfg.get("path", "")).strip()
        if not path:
            return [], "No file path configured.", 0
        p = Path(path)
        if not p.exists() or not p.is_file():
            return [], f"Path not available: {path}", 0
        try:
            if stype == "csv":
                df = pd.read_csv(
                    p,
                    sep=str(cfg.get("delimiter", ",") or ","),
                    encoding=str(cfg.get("encoding", "utf-8") or "utf-8"),
                    header=0 if bool(cfg.get("header", True)) else None,
                    decimal=str(cfg.get("decimal", ".") or "."),
                    quotechar=str(cfg.get("quotechar", '"') or '"')[:1],
                    usecols=[column],
                    low_memory=False,
                )
            elif stype == "parquet":
                df = pd.read_parquet(p, columns=[column])
            elif stype == "excel":
                sheet_name = str(cfg.get("sheet_name", "") or "").strip() or 0
                df = pd.read_excel(p, sheet_name=sheet_name, usecols=[column], header=0 if bool(cfg.get("header", True)) else None)
            else:
                return [], f"Unique value scan for '{stype}' is not implemented yet.", 0
            ser = df[column].dropna().astype(str)
            unique_vals = list(dict.fromkeys(ser.tolist()))
            total = len(unique_vals)
            return unique_vals[:limit], None, total
        except Exception as e:
            return [], str(e), 0

    def _save_uploaded_for_source(self, analysis_abs: str, source_id: str, uploaded_file) -> str:
        upload_root = Path(analysis_abs) / ".workflow" / "uploads" / source_id
        upload_root.mkdir(parents=True, exist_ok=True)
        target = upload_root / Path(uploaded_file.name).name
        target.write_bytes(uploaded_file.getvalue())
        return str(target.resolve())

    def _render_register_source(self, analysis_abs: str, reg: SourceRegistry) -> None:
        W.info(self,"Unchanged Sources implementation omitted here for brevity in this patch file.")

    def _render_source_selector(self, analysis_abs: str, reg: SourceRegistry, sources: List[Dict[str, Any]]) -> None:
        W.info(self,"Unchanged Sources implementation omitted here for brevity in this patch file.")

    def _render_source_details(self, analysis_abs: str, reg: SourceRegistry, source: Dict[str, Any]) -> None:
        W.info(self,"Unchanged Sources implementation omitted here for brevity in this patch file.")

    def _render_sources_step(self, analysis_abs: str) -> None:
        W.info(self,"Keep your existing working Sources implementation when applying this patch manually.")

    def _dataset_choices(self, analysis_abs: str) -> List[dict]:
        out = []
        ds_dir = self._workflow_dir(analysis_abs) / "datasets"
        if not ds_dir.exists():
            return out
        src_reg = SourceRegistry(analysis_abs)
        src_map = {str(s.get("source_id")): s for s in src_reg.list_sources()}
        for p in sorted(ds_dir.glob("*.json"), key=lambda x: x.name.lower()):
            try:
                row = json.loads(p.read_text(encoding="utf-8"))
                if not isinstance(row, dict):
                    continue
            except Exception:
                continue
            src = src_map.get(str(row.get("source_id", "")), {})
            label = str(src.get("label") or row.get("source_id") or row.get("dataset_id") or p.stem)
            out.append({"dataset_id": str(row.get("dataset_id") or p.stem), "source_id": str(row.get("source_id") or ""), "label": label, "row": row})
        return out

    def _suggest_value_mapping_name(self, analysis_abs: str, source_id: str, source_label: str, dataset_id: str, column_name: str) -> str:
        schema_reg = SchemaMappingRegistry(analysis_abs)
        semantic = _title_from_raw(column_name)
        mappings = schema_reg.list_mappings(dataset_id=dataset_id, source_id=source_id)
        active_schema_id = self.state.get("workflow.active_schema_mapping_id", None)
        chosen = None
        if active_schema_id:
            for m in mappings:
                if str(m.get("mapping_id")) == str(active_schema_id):
                    chosen = m
                    break
        if chosen is None and mappings:
            chosen = mappings[0]
        if chosen:
            for row in chosen.get("columns", []) or []:
                if str(row.get("raw_name", "")) == str(column_name):
                    semantic = str(row.get("semantic_name") or row.get("display_label") or semantic)
                    break
        return f"{source_label} – {semantic} labels"

    def _render_value_mapping_step(self, analysis_abs: str) -> None:
        choices = self._dataset_choices(analysis_abs)
        if not choices:
            W.warning(self,"No validated dataset found. First validate at least one source in Sources.")
            return

        value_reg = ValueMappingRegistry(analysis_abs)
        active_source_id = self.state.get("workflow.active_source_id", None)
        active_mapping_id = self.state.get("workflow.active_value_mapping_id", None)

        source_options = [c["source_id"] for c in choices]
        source_labels = {c["source_id"]: c["label"] for c in choices}
        chosen_source_id = active_source_id if active_source_id in source_options else source_options[0]
        chosen = next(c for c in choices if c["source_id"] == chosen_source_id)
        dataset_id = chosen["dataset_id"]
        raw_columns = list(chosen["row"].get("columns", []) or [])
        source_obj = SourceRegistry(analysis_abs).get_source(chosen_source_id) or {}

        W.header(self, "Value mapping", level=3)
        top = W.columns(self,3)
        with top[0]:
            W.caption(self,f"Source: `{source_labels.get(chosen_source_id, chosen_source_id)}`")
        with top[1]:
            W.caption(self,f"Dataset: `{dataset_id}`")
        with top[2]:
            W.caption(self,f"Columns: [{len(raw_columns)}]")

        with W.expander(self, "Mapping context", expanded=True):
            src_sel = SharedVar(self._analysis_ns(analysis_abs, "value.source_id"), default=chosen_source_id)
            src_items = [source_labels[sid] for sid in source_options]
            current_idx = source_options.index(chosen_source_id)
            W.select(self, label="Source to map", var=src_sel, options=src_items, default=src_items[current_idx], widget_id=f"value.source.select.{hash(analysis_abs)}")
            new_label = str(src_sel.get(src_items[current_idx], trace="SVGET_VALUE_SOURCE_SEL") or src_items[current_idx])
            rev = {source_labels[s]: s for s in source_options}
            new_source_id = rev.get(new_label, chosen_source_id)
            if new_source_id != chosen_source_id:
                self.state.set("workflow.active_source_id", new_source_id)
                self.state.set("workflow.active_value_mapping_id", None)
                st.rerun()

            mappings = value_reg.list_mappings(dataset_id=dataset_id, source_id=chosen_source_id)
            mapping_names = [str(m.get("mapping_name") or m.get("mapping_id")) for m in mappings]
            mapping_ids = [str(m.get("mapping_id")) for m in mappings]
            current_map_id = active_mapping_id if active_mapping_id in mapping_ids else (mapping_ids[0] if mapping_ids else "__new__")
            map_options = mapping_names + ["<Create new mapping>"]
            map_default = mapping_names[mapping_ids.index(current_map_id)] if current_map_id in mapping_ids else "<Create new mapping>"
            map_sel = SharedVar(self._analysis_ns(analysis_abs, "value.mapping_select"), default=map_default)
            W.select(self, label="Mapping", var=map_sel, options=map_options, default=map_default, widget_id=f"value.mapping.select.{hash(analysis_abs)}")
            chosen_map_name = str(map_sel.get(map_default, trace="SVGET_VALUE_MAPPING_SEL") or map_default)
            if chosen_map_name == "<Create new mapping>":
                current_map = None
            else:
                idx = mapping_names.index(chosen_map_name) if chosen_map_name in mapping_names else 0
                current_map = mappings[idx]
                self.state.set("workflow.active_value_mapping_id", current_map["mapping_id"])

        current_column_mappings = (current_map.get("column_mappings") if current_map else {}) or {}
        column_options = raw_columns if raw_columns else [""]
        selected_column_default = column_options[0] if column_options else ""
        if current_column_mappings:
            selected_column_default = next(iter(current_column_mappings.keys()))

        with W.expander(self, "Column mapping", expanded=True):
            col_var = SharedVar(self._analysis_ns(analysis_abs, "value.selected_column"), default=selected_column_default)
            W.select(self, label="Column", var=col_var, options=column_options, default=selected_column_default, widget_id=f"value.column.select.{hash(analysis_abs)}")
            selected_column = str(col_var.get(selected_column_default, trace="SVGET_VALUE_COL") or selected_column_default)

            if current_map is None:
                suggested_name = self._suggest_value_mapping_name(
                    analysis_abs=analysis_abs,
                    source_id=chosen_source_id,
                    source_label=source_labels.get(chosen_source_id, chosen_source_id),
                    dataset_id=dataset_id,
                    column_name=selected_column,
                )
                new_map_name_var = SharedVar(self._analysis_ns(analysis_abs, "value.new_mapping_name"), default=suggested_name)
                W.text(self, label="New mapping name", var=new_map_name_var, default=suggested_name, widget_id=f"value.mapping.newname.{hash(analysis_abs)}")

            threshold_var = SharedVar(self._analysis_ns(analysis_abs, "value.categorical_threshold"), default=20)
            W.number(self, label="Categorical threshold", var=threshold_var, default=20, min_value=2, max_value=200, step=1, widget_id=f"value.threshold.{hash(analysis_abs)}")
            threshold = int(threshold_var.get(20, trace="SVGET_VALUE_THRESHOLD") or 20)

            current_rules = current_column_mappings.get(selected_column, []) or []
            unique_vals, unique_err, unique_total = self._load_unique_values(source_obj, selected_column, limit=threshold)
            existing_map = {str(r.get("from", "")): str(r.get("to", "")) for r in current_rules}

            auto_mode = unique_err is None and 0 < unique_total <= threshold
            auto_rows = []
            manual_rows = []

            if auto_mode:
                W.caption(self, f"Detected categorical values: [{unique_total}]")
                h1, h2 = W.columns(self,2)
                with h1:
                    W.caption(self,"Raw value")
                with h2:
                    W.caption(self,"Mapped value")

                for i, raw_val in enumerate(unique_vals):
                    mapped_default = existing_map.get(str(raw_val), "")
                    to_var = SharedVar(self._analysis_ns(analysis_abs, f"value.auto.{selected_column}.{i}.to"), default=mapped_default)
                    c1, c2 = W.columns(self,2)
                    with c1:
                        W.caption(self,str(raw_val))
                    with c2:
                        W.text(self, label="", var=to_var, default=mapped_default, widget_id=f"value.auto.to.{selected_column}.{i}")
                    auto_rows.append((str(raw_val), to_var))
            else:
                if unique_err:
                    W.info(self,f"Automatic unique-value listing is unavailable for this column: {unique_err}")
                elif unique_total > threshold:
                    W.info(self,f"Column has [{unique_total}] unique values, which is above threshold [{threshold}]. Manual mode is shown.")
                else:
                    W.info(self,"Manual mode.")

                if not current_rules:
                    current_rules = [{"from": "", "to": ""}]

                h1, h2 = W.columns(self,2)
                with h1:
                    W.caption(self,"Raw value")
                with h2:
                    W.caption(self,"Mapped value")

                rule_count_var = SharedVar(self._analysis_ns(analysis_abs, f"value.rules.count.{selected_column}"), default=len(current_rules))
                count = int(rule_count_var.get(len(current_rules), trace="SVGET_VALUE_RULE_COUNT") or len(current_rules))

                for i in range(max(1, count)):
                    row = current_rules[i] if i < len(current_rules) else {"from": "", "to": ""}
                    f_var = SharedVar(self._analysis_ns(analysis_abs, f"value.{selected_column}.{i}.from"), default=str(row.get("from", "")))
                    t_var = SharedVar(self._analysis_ns(analysis_abs, f"value.{selected_column}.{i}.to"), default=str(row.get("to", "")))
                    c1, c2 = W.columns(self,2)
                    with c1:
                        W.text(self, label="", var=f_var, default=str(row.get("from", "")), widget_id=f"value.row.from.{selected_column}.{i}")
                    with c2:
                        W.text(self, label="", var=t_var, default=str(row.get("to", "")), widget_id=f"value.row.to.{selected_column}.{i}")
                    manual_rows.append((f_var, t_var))

                a1, a2, a3 = W.columns(self,3)
                with a1:
                    if W.button(self, label="Add row", widget_id=f"value.row.add.{selected_column}.{hash(analysis_abs)}"):
                        rule_count_var.set(count + 1, trace="SVSET_VALUE_RULE_COUNT_ADD")
                        st.rerun()
                with a2:
                    if W.button(self, label="Remove row", widget_id=f"value.row.remove.{selected_column}.{hash(analysis_abs)}"):
                        rule_count_var.set(max(1, count - 1), trace="SVSET_VALUE_RULE_COUNT_REM")
                        st.rerun()
                with a3:
                    W.caption(self,"Heuristics/AI in later stage")

        def collect_column_mappings():
            all_maps = dict(current_column_mappings)
            rules = []
            if auto_mode:
                for raw_val, to_var in auto_rows:
                    dst = str(to_var.get("", trace="SVGET_VALUE_AUTO_TO") or "").strip()
                    if raw_val or dst:
                        rules.append({"from": raw_val, "to": dst})
            else:
                for f_var, t_var in manual_rows:
                    src = str(f_var.get("", trace="SVGET_VALUE_FROM") or "").strip()
                    dst = str(t_var.get("", trace="SVGET_VALUE_TO") or "").strip()
                    if src or dst:
                        rules.append({"from": src, "to": dst})
            all_maps[selected_column] = rules
            return all_maps

        s1, s2 = W.columns(self,2)
        with s1:
            if W.button(self, label="Save value mapping", widget_id=f"value.save.{hash(analysis_abs)}"):
                col_maps = collect_column_mappings()
                if current_map is None:
                    new_name_val = str(new_map_name_var.get("", trace="SVGET_VALUE_NEW_NAME") or "").strip() if 'new_map_name_var' in locals() else ""
                    if not new_name_val:
                        new_name_val = self._suggest_value_mapping_name(
                            analysis_abs=analysis_abs,
                            source_id=chosen_source_id,
                            source_label=source_labels.get(chosen_source_id, chosen_source_id),
                            dataset_id=dataset_id,
                            column_name=selected_column,
                        )
                    created = value_reg.create_mapping(mapping_name=new_name_val, dataset_id=dataset_id, source_id=chosen_source_id, column_mappings=col_maps, status="ready")
                    self.state.set("workflow.active_value_mapping_id", created["mapping_id"])
                else:
                    value_reg.update_mapping(current_map["mapping_id"], {"mapping_name": current_map.get("mapping_name", ""), "column_mappings": col_maps, "status": "ready"})
                st.rerun()
        with s2:
            if current_map is not None and W.button(self, label="Delete value mapping", widget_id=f"value.delete.{current_map['mapping_id']}"):
                value_reg.delete_mapping(current_map["mapping_id"])
                self.state.set("workflow.active_value_mapping_id", None)
                st.rerun()

    def _render_unimplemented_step(self, analysis_abs: str, step: str) -> None:
        W.header(self,_WORKFLOW_LABELS.get(step, step), level=3)
        W.caption(self,f"Analysis: `{analysis_abs}`")
        W.info(self,"This step is unlocked, but it is not implemented yet in this stage.")

    def _render_locked_step(self, analysis_abs: str, step: str) -> None:
        W.header(self,_WORKFLOW_LABELS.get(step, step), level=3)
        W.caption(self,f"Analysis: `{analysis_abs}`")
        if step == "schema":
            W.warning(self,"This step is locked. First validate at least one data source in Sources.")
            return
        if step == "value_mapping":
            W.warning(self,"This step is locked. First complete and save Schema mapping.")
            return
        if step == "profiling":
            W.warning(self,"This step is locked. First validate at least one data source in Sources.")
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
            W.header(self,"Analysis workflow", level=3)
            W.info(self,"Select an analysis or one of its workflow steps in the Projects tree.")
            return

        if selection_kind == "analysis" or not step:
            W.header(self, "Analysis workflow", level=3)
            W.caption(self, f"Analysis: `{analysis_abs}`")
            W.info(self,"Select a workflow step directly under the analysis in the Projects tree.")
            return

        if step == "sources":
            self._render_sources_step(str(analysis_abs))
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
