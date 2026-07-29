from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from core.dataset_registry import DatasetRegistry
from core.schema_mapping_registry import SchemaMappingRegistry
from core.shared_var import SharedVar
from core.source_registry import SourceRegistry
from core.value_mapping_registry import ValueMappingRegistry
from survey_studio.datasets import DatasetLoader
from ui.widgets import Widgets as W


def _title_from_raw(raw: str) -> str:
    s = str(raw or "")
    s = re.sub(r"[_\-.]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s.title() if s else ""


def load_unique_values(
    source: dict[str, Any],
    column: str,
    limit: int = 20,
    *,
    analysis_dir: str | Path | None = None,
    dataset_id: str | None = None,
) -> tuple[list[str], str | None, int]:
    if analysis_dir is not None and dataset_id:
        try:
            loader = DatasetLoader(analysis_dir)
            frame = loader.load_source_view(dataset_id, copy=False)
            resolved = loader.source_contract(
                dataset_id,
                physical_columns=frame.columns,
            ).resolve_column(column)
            selected = resolved or column
            if selected not in frame.columns:
                return [], f"Column not available in the source table: {column}", 0
            series = frame[selected].dropna().astype(str)
            unique_values = list(dict.fromkeys(series.tolist()))
            return unique_values[:limit], None, len(unique_values)
        except Exception:
            # Fall back to the legacy direct-source reader below.
            pass

    stype = str(source.get("source_type", "csv"))
    cfg = source.get("config") or {}
    path = str(cfg.get("path", "")).strip()
    if not path:
        return [], "No file path configured.", 0
    p = Path(path).expanduser()
    if not p.is_absolute() and analysis_dir is not None:
        p = Path(analysis_dir).expanduser().resolve() / p
    if not p.exists() or not p.is_file():
        return [], f"Path not available: {p}", 0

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
            df = pd.read_excel(
                p,
                sheet_name=sheet_name,
                usecols=[column],
                header=0 if bool(cfg.get("header", True)) else None,
            )
        else:
            return [], f"Unique value scan for '{stype}' is not implemented yet.", 0

        ser = df[column].dropna().astype(str)
        unique_vals = list(dict.fromkeys(ser.tolist()))
        total = len(unique_vals)
        return unique_vals[:limit], None, total
    except Exception as e:
        return [], str(e), 0


def suggest_value_mapping_name(panel, analysis_abs: str, source_id: str, source_label: str, dataset_id: str, column_name: str) -> str:
    schema_reg = SchemaMappingRegistry(analysis_abs)
    semantic = _title_from_raw(column_name)
    try:
        loader = DatasetLoader(analysis_abs)
        contract = loader.source_contract(dataset_id)
    except Exception:
        contract = None
    mappings = schema_reg.list_mappings(dataset_id=dataset_id, source_id=source_id)
    active_schema_id = panel.state.get("workflow.active_schema_mapping_id", None)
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
            declared = str(row.get("raw_name", ""))
            resolved = contract.resolve_column(declared) if contract is not None else declared
            if str(resolved or declared) == str(column_name):
                semantic = str(row.get("semantic_name") or row.get("display_label") or semantic)
                break
    return f"{source_label} – {semantic} labels"


def render_value_mapping_step(panel, analysis_abs: str) -> None:
    all_choices = panel._dataset_choices(analysis_abs)
    choices = [choice for choice in all_choices if bool(choice.get("analytical", True))]
    if not choices:
        choices = all_choices
    if not choices:
        W.warning(panel, "No validated dataset found. First validate at least one source in Sources.")
        return

    value_reg = ValueMappingRegistry(analysis_abs)
    active_mapping_id = panel.state.get("workflow.active_value_mapping_id", None)
    loader = DatasetLoader(analysis_abs)
    active_dataset_id = str(panel.state.get("workflow.active_dataset_id", "") or "")
    if not active_dataset_id:
        try:
            active_dataset_id = str(DatasetRegistry(analysis_abs).active_dataset_id() or "")
        except Exception:
            active_dataset_id = ""

    choice_by_dataset = {str(choice["dataset_id"]): choice for choice in choices}
    dataset_ids = list(choice_by_dataset)
    dataset_id = active_dataset_id if active_dataset_id in choice_by_dataset else dataset_ids[0]
    chosen = choice_by_dataset[dataset_id]
    chosen_source_id = str(chosen.get("source_id") or "")
    dataset_labels: dict[str, str] = {}
    label_counts: dict[str, int] = {}
    for candidate_id in dataset_ids:
        base = str(choice_by_dataset[candidate_id].get("label") or candidate_id)
        label_counts[base] = label_counts.get(base, 0) + 1
        dataset_labels[candidate_id] = (
            base if label_counts[base] == 1 else f"{base} [{candidate_id[-6:]}]"
        )
    raw_columns = [str(column) for column in list(chosen["row"].get("columns", []) or [])]
    contract = loader.source_contract(dataset_id, physical_columns=raw_columns)
    raw_columns = contract.normalize_column_list(raw_columns)
    source_obj = SourceRegistry(analysis_abs).get_source(chosen_source_id) or {}

    W.header(panel, "Value mapping", level=3)
    top = W.columns(panel, 3)
    with top[0]:
        W.caption(panel, f"Source: `{str(chosen.get('label') or chosen_source_id or '-')}`")
    with top[1]:
        W.caption(panel, f"Dataset: `{dataset_id}`")
    with top[2]:
        W.caption(panel, f"Columns: [{len(raw_columns)}]")

    current_map = None
    new_map_name_var = None
    with W.expander(panel, "Mapping context", expanded=True):
        dataset_default_label = dataset_labels[dataset_id]
        src_sel = SharedVar(
            panel._analysis_ns(analysis_abs, "value.dataset_id"),
            default=dataset_default_label,
        )
        src_items = [dataset_labels[candidate_id] for candidate_id in dataset_ids]
        W.select(
            panel,
            label="Dataset to map",
            var=src_sel,
            options=src_items,
            default=dataset_default_label,
            widget_id=f"value.source.select.{hash(analysis_abs)}",
        )
        selected_label = str(
            src_sel.get(dataset_default_label, trace="SVGET_VALUE_SOURCE_SEL")
            or dataset_default_label
        )
        reverse_labels = {label: candidate_id for candidate_id, label in dataset_labels.items()}
        new_dataset_id = reverse_labels.get(selected_label, dataset_id)
        if new_dataset_id != dataset_id:
            new_choice = choice_by_dataset[new_dataset_id]
            new_source_id = str(new_choice.get("source_id") or "")
            panel.state.set("workflow.active_source_id", new_source_id)
            panel.state.set("workflow.active_dataset_id", new_dataset_id)
            panel.state.set("workflow.active_value_mapping_id", None)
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

        mappings = value_reg.list_mappings(dataset_id=dataset_id, source_id=chosen_source_id)
        mapping_names = [str(mapping.get("mapping_name") or mapping.get("mapping_id")) for mapping in mappings]
        mapping_ids = [str(mapping.get("mapping_id")) for mapping in mappings]
        current_map_id = (
            str(active_mapping_id)
            if str(active_mapping_id) in mapping_ids
            else (value_reg.selected_mapping_id(dataset_id=dataset_id, source_id=chosen_source_id) or "")
        )
        if current_map_id not in mapping_ids:
            current_map_id = mapping_ids[0] if mapping_ids else "__new__"
        map_options = mapping_names + ["<Create new mapping>"]
        map_default = (
            mapping_names[mapping_ids.index(current_map_id)]
            if current_map_id in mapping_ids
            else "<Create new mapping>"
        )
        map_sel = SharedVar(
            panel._analysis_ns(analysis_abs, f"value.mapping_select.{dataset_id}"),
            default=map_default,
        )
        W.select(
            panel,
            label="Mapping",
            var=map_sel,
            options=map_options,
            default=map_default,
            widget_id=f"value.mapping.select.{hash(analysis_abs)}",
        )
        chosen_map_name = str(map_sel.get(map_default, trace="SVGET_VALUE_MAPPING_SEL") or map_default)
        if chosen_map_name != "<Create new mapping>":
            index = mapping_names.index(chosen_map_name) if chosen_map_name in mapping_names else 0
            current_map = mappings[index]
            mapping_id = str(current_map["mapping_id"])
            panel.state.set("workflow.active_value_mapping_id", mapping_id)
            value_reg.set_selected(mapping_id, dataset_id=dataset_id, source_id=chosen_source_id)

    current_column_mappings_raw = dict((current_map or {}).get("column_mappings") or {})
    current_column_mappings: dict[str, Any] = {}
    for declared_column, rules in current_column_mappings_raw.items():
        canonical = contract.resolve_column(declared_column) or str(declared_column)
        current_column_mappings.setdefault(canonical, []).extend(list(rules or []))

    analytical_columns = [
        column for column in raw_columns if column not in set(contract.technical_columns)
    ]
    column_options = analytical_columns or raw_columns or [""]
    selected_column_default = next(iter(current_column_mappings), column_options[0])
    if selected_column_default not in column_options:
        selected_column_default = column_options[0]

    auto_mode = False
    auto_rows: list[tuple[str, SharedVar]] = []
    manual_rows: list[tuple[SharedVar, SharedVar]] = []
    selected_column = selected_column_default
    with W.expander(panel, "Column mapping", expanded=True):
        col_var = SharedVar(
            panel._analysis_ns(analysis_abs, "value.selected_column"),
            default=selected_column_default,
        )
        W.select(
            panel,
            label="Column",
            var=col_var,
            options=column_options,
            default=selected_column_default,
            widget_id=f"value.column.select.{hash(analysis_abs)}",
        )
        selected_column = str(col_var.get(selected_column_default, trace="SVGET_VALUE_COL") or selected_column_default)

        if current_map is None:
            suggested_name = suggest_value_mapping_name(
                panel=panel,
                analysis_abs=analysis_abs,
                source_id=chosen_source_id,
                source_label=str(chosen.get("label") or chosen_source_id),
                dataset_id=dataset_id,
                column_name=selected_column,
            )
            new_map_name_var = SharedVar(
                panel._analysis_ns(analysis_abs, "value.new_mapping_name"),
                default=suggested_name,
            )
            W.text(
                panel,
                label="New mapping name",
                var=new_map_name_var,
                default=suggested_name,
                widget_id=f"value.mapping.newname.{hash(analysis_abs)}",
            )

        threshold_var = SharedVar(panel._analysis_ns(analysis_abs, "value.categorical_threshold"), default=20)
        W.number(
            panel,
            label="Categorical threshold",
            var=threshold_var,
            default=20,
            min_value=2,
            max_value=200,
            step=1,
            widget_id=f"value.threshold.{hash(analysis_abs)}",
        )
        threshold = int(threshold_var.get(20, trace="SVGET_VALUE_THRESHOLD") or 20)

        current_rules = list(current_column_mappings.get(selected_column, []) or [])
        unique_values, unique_error, unique_total = load_unique_values(
            source_obj,
            selected_column,
            limit=threshold,
            analysis_dir=analysis_abs,
            dataset_id=dataset_id,
        )
        existing_map = {
            str(rule.get("from", "")): str(rule.get("to", ""))
            for rule in current_rules
            if isinstance(rule, dict)
        }
        auto_mode = unique_error is None and 0 < unique_total <= threshold

        if auto_mode:
            W.caption(panel, f"Detected categorical values: [{unique_total}]")
            header_left, header_right = W.columns(panel, 2)
            with header_left:
                W.caption(panel, "Raw value")
            with header_right:
                W.caption(panel, "Mapped value")
            for index, raw_value in enumerate(unique_values):
                mapped_default = existing_map.get(str(raw_value), "")
                to_var = SharedVar(
                    panel._analysis_ns(analysis_abs, f"value.auto.{selected_column}.{index}.to"),
                    default=mapped_default,
                )
                left, right = W.columns(panel, 2)
                with left:
                    W.caption(panel, str(raw_value))
                with right:
                    W.text(
                        panel,
                        label="",
                        var=to_var,
                        default=mapped_default,
                        widget_id=f"value.auto.to.{selected_column}.{index}",
                    )
                auto_rows.append((str(raw_value), to_var))
        else:
            if unique_error:
                W.info(panel, f"Automatic unique-value listing is unavailable for this column: {unique_error}")
            elif unique_total > threshold:
                W.info(panel, f"Column has [{unique_total}] unique values, which is above threshold [{threshold}]. Manual mode is shown.")
            else:
                W.info(panel, "Manual mode.")

            if not current_rules:
                current_rules = [{"from": "", "to": ""}]
            header_left, header_right = W.columns(panel, 2)
            with header_left:
                W.caption(panel, "Raw value")
            with header_right:
                W.caption(panel, "Mapped value")

            count_var = SharedVar(
                panel._analysis_ns(analysis_abs, f"value.rules.count.{selected_column}"),
                default=len(current_rules),
            )
            count = int(count_var.get(len(current_rules), trace="SVGET_VALUE_RULE_COUNT") or len(current_rules))
            for index in range(max(1, count)):
                row = current_rules[index] if index < len(current_rules) else {"from": "", "to": ""}
                from_var = SharedVar(
                    panel._analysis_ns(analysis_abs, f"value.{selected_column}.{index}.from"),
                    default=str(row.get("from", "")),
                )
                to_var = SharedVar(
                    panel._analysis_ns(analysis_abs, f"value.{selected_column}.{index}.to"),
                    default=str(row.get("to", "")),
                )
                left, right = W.columns(panel, 2)
                with left:
                    W.text(panel, label="", var=from_var, default=str(row.get("from", "")), widget_id=f"value.row.from.{selected_column}.{index}")
                with right:
                    W.text(panel, label="", var=to_var, default=str(row.get("to", "")), widget_id=f"value.row.to.{selected_column}.{index}")
                manual_rows.append((from_var, to_var))

            add_col, remove_col, hint_col = W.columns(panel, 3)
            with add_col:
                if W.button(panel, label="Add row", widget_id=f"value.row.add.{selected_column}.{hash(analysis_abs)}"):
                    count_var.set(count + 1, trace="SVSET_VALUE_RULE_COUNT_ADD")
                    st.rerun()
            with remove_col:
                if W.button(panel, label="Remove row", widget_id=f"value.row.remove.{selected_column}.{hash(analysis_abs)}"):
                    count_var.set(max(1, count - 1), trace="SVSET_VALUE_RULE_COUNT_REM")
                    st.rerun()
            with hint_col:
                W.caption(panel, "Empty target means: keep the original value")

    def collect_column_mappings() -> dict[str, Any]:
        all_mappings = dict(current_column_mappings)
        rules: list[dict[str, str]] = []
        if auto_mode:
            for raw_value, to_var in auto_rows:
                target = str(to_var.get("", trace="SVGET_VALUE_AUTO_TO") or "").strip()
                if raw_value and target:
                    rules.append({"from": raw_value, "to": target})
        else:
            for from_var, to_var in manual_rows:
                source_value = str(from_var.get("", trace="SVGET_VALUE_FROM") or "").strip()
                target = str(to_var.get("", trace="SVGET_VALUE_TO") or "").strip()
                if source_value and target:
                    rules.append({"from": source_value, "to": target})
        all_mappings[selected_column] = rules
        return all_mappings

    save_col, delete_col = W.columns(panel, 2)
    with save_col:
        if W.button(panel, label="Save value mapping", widget_id=f"value.save.{hash(analysis_abs)}"):
            column_mappings = collect_column_mappings()
            if current_map is None:
                new_name = (
                    str(new_map_name_var.get("", trace="SVGET_VALUE_NEW_NAME") or "").strip()
                    if new_map_name_var is not None
                    else ""
                )
                if not new_name:
                    new_name = suggest_value_mapping_name(
                        panel,
                        analysis_abs,
                        chosen_source_id,
                        str(chosen.get("label") or chosen_source_id),
                        dataset_id,
                        selected_column,
                    )
                created = value_reg.create_mapping(
                    mapping_name=new_name,
                    dataset_id=dataset_id,
                    source_id=chosen_source_id,
                    column_mappings=column_mappings,
                    status="ready",
                )
                panel.state.set("workflow.active_value_mapping_id", created["mapping_id"])
            else:
                value_reg.update_mapping(
                    str(current_map["mapping_id"]),
                    {
                        "mapping_name": current_map.get("mapping_name", ""),
                        "column_mappings": column_mappings,
                        "status": "ready",
                    },
                )
            st.rerun()
    with delete_col:
        if current_map is not None and W.button(
            panel,
            label="Delete value mapping",
            widget_id=f"value.delete.{current_map['mapping_id']}",
        ):
            value_reg.delete_mapping(str(current_map["mapping_id"]))
            panel.state.set("workflow.active_value_mapping_id", None)
            st.rerun()

    try:
        loader = DatasetLoader(analysis_abs)
        mapped_preview = loader.load(dataset_id, limit=25)
        mapping_report = loader.last_mapping_report(dataset_id)
        with W.expander(panel, "Applied value preview", expanded=False):
            W.caption(
                panel,
                "These names and values are used by Profiling, Filters, Charts, Reports and Data Modeler.",
            )
            st.dataframe(mapped_preview, width="stretch", hide_index=True)
            replacements = dict(mapping_report.get("value_replacements") or {})
            if replacements:
                st.dataframe(
                    pd.DataFrame(
                        [
                            {"Column": column, "Changed values": count}
                            for column, count in replacements.items()
                        ]
                    ),
                    width="stretch",
                    hide_index=True,
                )
            for warning in list(mapping_report.get("warnings") or []):
                W.warning(panel, str(warning.get("message") if isinstance(warning, dict) else warning))
    except Exception as exc:
        with W.expander(panel, "Applied value preview", expanded=False):
            W.warning(panel, str(exc))
