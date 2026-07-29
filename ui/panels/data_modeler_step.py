from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from core.data_model_executor import DataModelExecutor
from core.data_model_registry import DataModelRegistry
from core.dataset_registry import DatasetRegistry
from core.i18n import _tr
from core.keys import widget_key
from core.shared_var import SharedVar
from core.source_registry import SourceRegistry
from survey_studio.datasets import DatasetLoader
from ui.panels.base_panel import BasePanel
from ui.widgets import Widgets as W


class DataModelerStepPanel(BasePanel):
    key = "data_modeler"
    _SURVEY_DEFINITION_FIELDS = {
        "survey_id",
        "owner_id",
        "title",
        "status",
        "questions",
        "created_at",
        "updated_at",
    }
    _SURVEY_TECHNICAL_LABELS = {
        "response_id": "Response ID",
        "survey_id": "Survey ID",
        "respondent_id": "Respondent ID",
        "submitted_at": "Submitted at",
        "consent": "Consent",
    }

    # ----------------------- generic helpers -----------------------

    def _k(self, name: str) -> str:
        return f"data_modeler.{name}"

    def _new_uid(self, prefix: str) -> str:
        return f"{prefix}_{uuid.uuid4().hex[:10]}"

    def _widget_marker(self, bucket: str, *parts: Any) -> str:
        _, _, slot = W._ctx(self)
        token_parts = ["dm", f"slot={slot}", str(bucket)]
        token_parts.extend(str(p) for p in parts if p not in {None, ""})
        return "|".join(token_parts)

    def _wk(self, bucket: str, *parts: Any) -> str:
        iid, area, _ = W._ctx(self)
        return widget_key(iid, area, self._widget_marker(bucket, *parts))

    def _clear_widget_markers(self, markers: list[str]) -> None:
        if not markers:
            return
        for k in list(st.session_state.keys()):
            sk = str(k)
            if any(m in sk for m in markers):
                st.session_state.pop(k, None)

    def _clear_bucket(self, bucket: str) -> None:
        self._clear_widget_markers([self._widget_marker(bucket)])

    # ----------------------- dataset loading -----------------------

    def _available_datasets(self, analysis_abs: str) -> list[dict[str, Any]]:
        source_label_map: dict[str, str] = {}
        try:
            sreg = SourceRegistry(str(analysis_abs))
            for row in sreg.list_sources() or []:
                sid = str(row.get("source_id") or "")
                if sid:
                    source_label_map[sid] = str(row.get("label") or sid)
        except Exception:
            pass

        found: list[dict[str, Any]] = []
        try:
            reg = DatasetRegistry(str(analysis_abs))
            rows = reg.list_datasets() or []
        except Exception:
            rows = []

        for row in rows:
            if not isinstance(row, dict):
                continue
            dsid = str(row.get("dataset_id") or row.get("id") or row.get("name") or "").strip()
            if not dsid:
                continue
            status = str(row.get("status", "")).lower().strip()
            if status and status not in {"validated", "ready", "active", "ok", "materialized", "modeled"}:
                continue
            source_id = str(row.get("source_id") or "").strip()
            source_label = (
                row.get("source_label")
                or row.get("label")
                or source_label_map.get(source_id)
                or source_id
                or dsid
            )
            found.append(
                {
                    "dataset_id": dsid,
                    "label": str(source_label),
                    "source_id": source_id,
                    "columns": list(row.get("columns") or []),
                    "row": row,
                }
            )

        if not found:
            ds_dir = Path(analysis_abs) / ".workflow" / "datasets"
            if ds_dir.exists():
                for p in sorted(ds_dir.glob("*.json")):
                    try:
                        row = json.loads(p.read_text(encoding="utf-8"))
                    except Exception:
                        row = {}
                    if not isinstance(row, dict):
                        continue
                    dsid = str(row.get("dataset_id") or row.get("id") or row.get("name") or p.stem)
                    source_id = str(row.get("source_id") or "")
                    source_label = (
                        row.get("source_label")
                        or row.get("label")
                        or source_label_map.get(source_id)
                        or source_id
                        or dsid
                    )
                    found.append(
                        {
                            "dataset_id": dsid,
                            "label": str(source_label),
                            "source_id": source_id,
                            "columns": list(row.get("columns") or []),
                            "row": row,
                        }
                    )

        try:
            dataset_loader = DatasetLoader(str(analysis_abs))
        except Exception:
            dataset_loader = None
        for item in found:
            raw_columns = [str(column) for column in list(item.get("columns") or [])]
            if dataset_loader is not None:
                try:
                    item["label"] = dataset_loader.display_name(dict(item.get("row") or {}))
                except Exception:
                    pass
                try:
                    physical_preview = dataset_loader.load_source_view(
                        str(item.get("dataset_id") or ""),
                        limit=5,
                    )
                    raw_columns = [str(column) for column in physical_preview.columns]
                    item["row"] = dict(item.get("row") or {})
                    item["row"]["columns"] = raw_columns
                    item["row"]["dtypes"] = {
                        str(column): str(dtype)
                        for column, dtype in physical_preview.dtypes.items()
                    }
                except Exception:
                    pass
            item["raw_columns"] = raw_columns
            metadata = dict(item.get("row") or {})
            item["dataset_kind"] = str(metadata.get("dataset_kind") or "")
            item["survey_id"] = str(metadata.get("survey_id") or "")
            item["survey_title"] = str(metadata.get("survey_title") or metadata.get("title") or "")
            item["storage"] = dict(metadata.get("storage") or {})
            if item["dataset_kind"] == "survey_responses":
                dataset_id = str(item.get("dataset_id") or "")
                source_id = str(item.get("source_id") or metadata.get("source_id") or "")
                item["storage"].setdefault("database_path", ".workflow/studio/studio.sqlite3")
                item["storage"].setdefault(
                    "analytical_dataset_path",
                    str(metadata.get("materialized_path") or f".workflow/studio/data/{dataset_id}.csv.gz"),
                )
                item["storage"].setdefault(
                    "dataset_metadata_path",
                    f".workflow/datasets/{dataset_id}.json",
                )
                if source_id:
                    item["storage"].setdefault(
                        "source_metadata_path",
                        f".workflow/sources/{source_id}.json",
                    )
            item["question_schema"] = list(metadata.get("question_schema") or [])
            item["column_roles_raw"] = {
                str(key): str(value)
                for key, value in dict(metadata.get("column_roles") or {}).items()
            }
            if dataset_loader is None:
                item["column_aliases"] = {column: column for column in raw_columns}
                item["columns"] = raw_columns
            else:
                try:
                    mapping_context = dataset_loader.mapping_context(
                        str(item.get("dataset_id") or ""),
                        raw_columns=raw_columns,
                    )
                    item["columns"] = list(mapping_context.effective_columns)
                    item["column_aliases"] = dict(mapping_context.alias_to_effective)
                    item["effective_to_raw"] = dict(mapping_context.effective_to_raw)
                    item["mapping_summary"] = mapping_context.summary()

                    def effective_list(
                        name: str,
                        *,
                        source_metadata: dict[str, Any] = metadata,
                        context=mapping_context,
                        available_columns: tuple[str, ...] = tuple(item["columns"]),
                    ) -> list[str]:
                        values: list[str] = []
                        for raw in list(source_metadata.get(name) or []):
                            effective = context.resolve_column(str(raw))
                            if effective and effective in available_columns and effective not in values:
                                values.append(effective)
                        return values

                    item["primary_answer_columns"] = effective_list("primary_answer_columns")
                    item["derived_answer_columns"] = effective_list("derived_answer_columns")
                    item["answer_columns"] = effective_list("answer_columns")
                    item["technical_columns"] = effective_list("technical_columns")
                    effective_roles: dict[str, str] = {}
                    for raw, role in item["column_roles_raw"].items():
                        effective = mapping_context.resolve_column(raw)
                        if effective:
                            effective_roles[effective] = role
                    item["column_roles"] = effective_roles
                except Exception:
                    item["column_aliases"] = {column: column for column in raw_columns}
                    item["columns"] = raw_columns

            classification = DatasetLoader.classify_metadata(
                dict(item.get("row") or {}) | {"columns": raw_columns}
            )
            item.update(classification)
            if str(item.get("dataset_kind") or "") == "survey_responses":
                item["label"] = f"📝 {str(item.get('label') or item.get('dataset_id') or '')}"
            elif item["looks_like_survey_definition"]:
                item["label"] = (
                    f"⚠ {_tr('Survey definition (no respondent answers)')}: "
                    f"{str(item.get('label') or item.get('dataset_id') or '')}"
                )

        # Analytical survey-response datasets are intentionally listed first.
        # Exported questionnaire definitions are diagnostics/configuration, not
        # respondent-answer tables, so they are listed last.
        found.sort(
            key=lambda row: (
                0
                if str(row.get("dataset_kind") or "") == "survey_responses"
                else 2
                if bool(row.get("looks_like_survey_definition"))
                else 1,
                str(row.get("label") or row.get("dataset_id") or "").casefold(),
            )
        )

        uniq: list[dict[str, Any]] = []
        seen_ids = set()
        label_counts: dict[str, int] = {}
        for row in found:
            dsid = row["dataset_id"]
            if dsid in seen_ids:
                continue
            seen_ids.add(dsid)
            label = str(row["label"] or dsid)
            label_counts[label] = label_counts.get(label, 0) + 1
            if label_counts[label] > 1:
                row = dict(row)
                row["label"] = f"{label} [{dsid[-4:]}]"
            uniq.append(row)

        self.state.set(self._k("available_datasets"), uniq)
        return uniq

    def _dataset_maps(self, datasets: list[dict[str, Any]]) -> tuple[list[str], dict[str, str], dict[str, dict[str, Any]]]:
        ids: list[str] = []
        id_to_label: dict[str, str] = {}
        dataset_info: dict[str, dict[str, Any]] = {}
        for row in datasets:
            dsid = str(row["dataset_id"])
            ids.append(dsid)
            id_to_label[dsid] = str(row["label"] or dsid)
            dataset_info[dsid] = row
        return ids, id_to_label, dataset_info

    def _dataset_format(self, id_to_label: dict[str, str]):
        return lambda dsid: id_to_label.get(str(dsid), str(dsid))

    def _source_options(self, selected_ids: list[str], dataset_info: dict[str, dict[str, Any]]) -> list[str]:
        out: list[str] = []
        for dsid in selected_ids:
            for col in list(dataset_info.get(dsid, {}).get("columns") or []):
                out.append(f"{dsid}.{col}")
        return out

    def _column_display(
        self,
        dataset_id: str,
        column: str,
        dataset_info: dict[str, dict[str, Any]] | None = None,
    ) -> str:
        info = (dataset_info or {}).get(dataset_id, {})
        role = str((info.get("column_roles") or {}).get(column) or "")
        prefix = {
            "survey_answer": "📝 ",
            "answer": "📝 ",
            "survey_answer_derived": "🔢 ",
            "answer_indicator": "🔢 ",
            "survey_metadata": "⚙ ",
            "response_metadata": "⚙ ",
        }.get(role, "")
        label = column
        if role in {"survey_metadata", "response_metadata"}:
            raw = str((info.get("effective_to_raw") or {}).get(column) or column)
            technical_key = raw if raw in self._SURVEY_TECHNICAL_LABELS else column
            if technical_key in self._SURVEY_TECHNICAL_LABELS:
                label = _tr(self._SURVEY_TECHNICAL_LABELS[technical_key])
        return f"{prefix}{label}"

    def _column_format(
        self,
        dataset_id: str,
        dataset_info: dict[str, dict[str, Any]] | None = None,
    ):
        return lambda column: self._column_display(dataset_id, str(column), dataset_info)

    def _source_format(
        self,
        id_to_label: dict[str, str],
        dataset_info: dict[str, dict[str, Any]] | None = None,
    ):
        def fmt(value: str) -> str:
            raw = str(value or "")
            if "." not in raw:
                return raw
            dsid, col = raw.split(".", 1)
            return f"{id_to_label.get(dsid, dsid)} · {self._column_display(dsid, col, dataset_info)}"

        return fmt

    @staticmethod
    def _resolve_dataset_column(
        dataset_id: str,
        column: str,
        dataset_info: dict[str, dict[str, Any]],
    ) -> str:
        info = dataset_info.get(dataset_id, {})
        columns = [str(value) for value in list(info.get("columns") or [])]
        if column in columns:
            return column
        aliases = {str(key): str(value) for key, value in dict(info.get("column_aliases") or {}).items()}
        if column in aliases:
            return aliases[column]
        normalized = "".join(character for character in str(column).casefold() if character.isalnum())
        normalized_aliases = {
            "".join(character for character in key.casefold() if character.isalnum()): value
            for key, value in aliases.items()
        }
        return normalized_aliases.get(normalized, column)

    # ----------------------- state normalization -----------------------

    def _ensure_selection_state(
        self,
        dataset_ids: list[str],
        dataset_info: dict[str, dict[str, Any]],
    ) -> list[str]:
        saved = self.state.get(self._k("inputs.selected_ids"), None)
        saved_list = list(saved) if isinstance(saved, list) else []
        cleaned = [str(x) for x in saved_list if str(x) in dataset_ids]

        # Selecting a source in the project tree is an explicit context change.
        # SourceManager synchronizes the active dataset registry entry; consume
        # that change once here so Data Modeler opens the selected source rather
        # than retaining an unrelated input from an earlier session.
        analysis_abs = self.state.get("workflow.active_analysis", None)
        active_dataset_id = str(self.state.get("workflow.active_dataset_id", "") or "")
        if analysis_abs:
            try:
                active_dataset_id = (
                    active_dataset_id
                    or str(DatasetRegistry(str(analysis_abs)).active_dataset_id() or "")
                )
            except Exception:
                pass
        sync_key = self._k("inputs.synced_active_dataset_id")
        pending_key = self._k("inputs.active_dataset_sync_pending")
        last_synced = str(self.state.get(sync_key, "") or "")
        if active_dataset_id in dataset_ids and active_dataset_id != last_synced:
            cleaned = [active_dataset_id]
            self.state.set(self._k("base_dataset.id"), active_dataset_id)
            self.state.set(self._k("joins"), [])
            self.state.set(self._k("projection"), None)
            self.state.set(sync_key, active_dataset_id)
            self.state.set(pending_key, True)

        # One-time migration for projects in which Data Modeler remembered an
        # exported survey-definition JSON as its only input.  Prefer the
        # matching analytical response dataset, while still allowing the user
        # to deliberately select the definition later.
        migration_key = self._k("inputs.survey_definition_migrated.2_6_15")
        if not bool(self.state.get(migration_key, False)) and len(cleaned) == 1:
            current = dataset_info.get(cleaned[0], {})
            if current.get("looks_like_survey_definition"):
                survey_id = str(current.get("survey_id") or "")
                candidates = [
                    dataset_id
                    for dataset_id in dataset_ids
                    if str(dataset_info.get(dataset_id, {}).get("dataset_kind") or "")
                    == "survey_responses"
                    and (
                        not survey_id
                        or str(dataset_info.get(dataset_id, {}).get("survey_id") or "") == survey_id
                    )
                ]
                if len(candidates) == 1:
                    cleaned = candidates
            self.state.set(migration_key, True)

        if not cleaned and dataset_ids:
            cleaned = dataset_ids[:1]
        self.state.set(self._k("inputs.selected_ids"), cleaned)
        return cleaned

    def _ensure_joins(self, selected_ids: list[str]) -> list[dict[str, Any]]:
        raw = self.state.get(self._k("joins"), None)
        joins = list(raw) if isinstance(raw, list) else []
        valid = set(selected_ids)
        cleaned: list[dict[str, Any]] = []

        for join in joins:
            if not isinstance(join, dict):
                continue
            left_id = str(join.get("left_dataset_id") or "")
            right_id = str(join.get("right_dataset_id") or "")
            if left_id not in valid or right_id not in valid:
                continue

            raw_conds = join.get("conditions") or []
            if not isinstance(raw_conds, list):
                raw_conds = []

            conditions: list[dict[str, Any]] = []
            for cond in raw_conds:
                if not isinstance(cond, dict):
                    continue
                conditions.append(
                    {
                        "uid": str(cond.get("uid") or self._new_uid("cond")),
                        "left_field": str(cond.get("left_field") or ""),
                        "right_field": str(cond.get("right_field") or ""),
                        "op": str(cond.get("op") or "="),
                    }
                )
            if not conditions:
                conditions = [{"uid": self._new_uid("cond"), "left_field": "", "right_field": "", "op": "="}]

            cleaned.append(
                {
                    "uid": str(join.get("uid") or self._new_uid("join")),
                    "left_dataset_id": left_id,
                    "right_dataset_id": right_id,
                    "join_type": str(join.get("join_type") or "left"),
                    "conditions": conditions,
                }
            )

        self.state.set(self._k("joins"), cleaned)
        return cleaned

    @staticmethod
    def _recommended_columns(base_dataset_id: str, dataset_info: dict[str, dict[str, Any]]) -> list[str]:
        info = dataset_info.get(base_dataset_id, {})
        columns = [str(value) for value in list(info.get("columns") or [])]
        if str(info.get("dataset_kind") or "") == "survey_responses":
            # The analytical default is the questionnaire itself.  Response
            # IDs, consent and timestamps remain available as optional fields,
            # but they no longer displace the answers in the initial model.
            primary = [
                str(value)
                for value in list(info.get("primary_answer_columns") or [])
                if str(value) in columns
            ]
            if primary:
                return primary
            answers = [str(value) for value in list(info.get("answer_columns") or []) if str(value) in columns]
            if answers:
                return answers
        # A projection is a selection, not an implicit truncation.  Returning
        # only the first five columns caused silent data loss for wide sources.
        return columns

    def _projection_from_columns(self, dataset_id: str, columns: list[str]) -> list[dict[str, Any]]:
        return [
            {
                "uid": self._new_uid("proj"),
                "source": f"{dataset_id}.{column}",
                "output_name": column,
                "include": True,
            }
            for column in columns
        ]

    def _default_projection(self, base_dataset_id: str, dataset_info: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        columns = self._recommended_columns(base_dataset_id, dataset_info)
        if columns:
            return self._projection_from_columns(base_dataset_id, columns)
        return [
            {
                "uid": self._new_uid("proj"),
                "source": f"{base_dataset_id}.id",
                "output_name": "id",
                "include": True,
            }
        ]

    @staticmethod
    def _is_legacy_survey_metadata_projection(
        projection: list[dict[str, Any]],
        base_dataset_id: str,
        dataset_info: dict[str, dict[str, Any]],
    ) -> bool:
        info = dataset_info.get(base_dataset_id, {})
        if str(info.get("dataset_kind") or "") != "survey_responses":
            return False
        technical = [str(value) for value in list(info.get("technical_columns") or [])]
        if not technical:
            technical = ["response_id", "survey_id", "respondent_id", "submitted_at", "consent"]
        answer_columns = {str(value) for value in list(info.get("answer_columns") or [])}
        actual_rows = [row for row in projection if isinstance(row, dict) and str(row.get("source") or "")]
        if not actual_rows:
            return False
        actual_columns: list[str] = []
        for row in actual_rows:
            source = str(row.get("source") or "")
            if "." not in source:
                return False
            dataset_id, column = source.split(".", 1)
            if dataset_id != base_dataset_id:
                return False
            actual_columns.append(column)
        if any(column in answer_columns for column in actual_columns):
            return False
        if not set(actual_columns).issubset(set(technical)):
            return False
        return all(
            str(row.get("output_name") or "") in {"", column, DataModelerStepPanel._SURVEY_TECHNICAL_LABELS.get(column, "")}
            for row, column in zip(actual_rows, actual_columns, strict=True)
        )

    def _ensure_projection(self, base_dataset_id: str, dataset_info: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        raw = self.state.get(self._k("projection"), None)
        projection = list(raw) if isinstance(raw, list) else None
        migration_key = self._k(f"projection.survey_metadata_migrated.2_6_15.{base_dataset_id}")
        if projection is None:
            projection = self._default_projection(base_dataset_id, dataset_info)
            self.state.set(migration_key, True)
        elif not bool(self.state.get(migration_key, False)):
            if self._is_legacy_survey_metadata_projection(projection, base_dataset_id, dataset_info):
                # Earlier releases silently created a projection containing only
                # response bookkeeping.  Replace that one-time legacy default
                # with the questionnaire answer fields.
                projection = self._default_projection(base_dataset_id, dataset_info)
            self.state.set(migration_key, True)

        cleaned: list[dict[str, Any]] = []
        for row in projection:
            if not isinstance(row, dict):
                continue
            source = str(row.get("source") or "").strip()
            if not source:
                continue
            output_name = str(row.get("output_name") or "").strip()
            if not output_name:
                output_name = source.split(".", 1)[1] if "." in source else source
            cleaned.append(
                {
                    "uid": str(row.get("uid") or self._new_uid("proj")),
                    "source": source,
                    "output_name": output_name,
                    "include": bool(row.get("include", True)),
                }
            )

        if not cleaned:
            cleaned = self._default_projection(base_dataset_id, dataset_info)

        self.state.set(self._k("projection"), cleaned)
        return cleaned

    def _sync_after_dataset_change(
        self,
        selected_ids: list[str],
        base_dataset_id: str,
        dataset_info: dict[str, dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        joins = self._ensure_joins(selected_ids)
        for join in joins:
            left_id = str(join.get("left_dataset_id") or "")
            right_id = str(join.get("right_dataset_id") or "")
            for condition in list(join.get("conditions") or []):
                if not isinstance(condition, dict):
                    continue
                condition["left_field"] = self._resolve_dataset_column(
                    left_id, str(condition.get("left_field") or ""), dataset_info
                )
                condition["right_field"] = self._resolve_dataset_column(
                    right_id, str(condition.get("right_field") or ""), dataset_info
                )
        self.state.set(self._k("joins"), joins)

        projection = self._ensure_projection(base_dataset_id, dataset_info)
        for row in projection:
            source = str(row.get("source") or "")
            if "." not in source:
                continue
            dataset_id, old_column = source.split(".", 1)
            new_column = self._resolve_dataset_column(dataset_id, old_column, dataset_info)
            if new_column != old_column:
                row["source"] = f"{dataset_id}.{new_column}"
                if str(row.get("output_name") or "") in {"", old_column}:
                    row["output_name"] = new_column
        self.state.set(self._k("projection"), projection)

        selected_set = set(selected_ids)
        valid_sources = set(self._source_options(selected_ids, dataset_info))
        projection_changed = False
        filtered_projection: list[dict[str, Any]] = []
        for row in projection:
            source = str(row.get("source") or "")
            dsid = source.split(".", 1)[0] if "." in source else ""
            if dsid and dsid in selected_set and source in valid_sources:
                filtered_projection.append(row)
            else:
                projection_changed = True

        if not filtered_projection:
            filtered_projection = self._default_projection(base_dataset_id, dataset_info)
            projection_changed = True

        if projection_changed:
            self.state.set(self._k("projection"), filtered_projection)
            self._clear_bucket("projection")

        return joins, filtered_projection

    # ----------------------- render helpers -----------------------

    def _render_projection_table(
        self,
        projection: list[dict[str, Any]],
        source_options: list[str],
        id_to_label: dict[str, str],
        dataset_info: dict[str, dict[str, Any]],
        base_dataset_id: str,
    ) -> list[dict[str, Any]]:
        W.header(self, "Projection", level=2)
        info = dataset_info.get(base_dataset_id, {})
        if str(info.get("dataset_kind") or "") == "survey_responses":
            W.caption(
                self,
                "Survey answer fields are selected by default. Technical response metadata and derived one-hot fields remain optional.",
            )

        with W.expander(self, "Projection shortcuts", expanded=False):
            if W.button(
                self,
                label="Use recommended fields",
                widget_id="projection.recommended",
                use_container_width=True,
            ):
                projection = self._default_projection(base_dataset_id, dataset_info)
                self.state.set(self._k("projection"), projection)
                self._clear_bucket("projection")
                st.rerun()
            if W.button(
                self,
                label="Add all answer fields",
                widget_id="projection.answers",
                use_container_width=True,
            ):
                fields = list(info.get("answer_columns") or [])
                existing = {str(row.get("source") or "") for row in projection}
                projection.extend(
                    self._projection_from_columns(
                        base_dataset_id,
                        [column for column in fields if f"{base_dataset_id}.{column}" not in existing],
                    )
                )
                self.state.set(self._k("projection"), projection)
                self._clear_bucket("projection")
                st.rerun()
            if W.button(
                self,
                label="Add technical metadata",
                widget_id="projection.metadata",
                use_container_width=True,
            ):
                fields = list(info.get("technical_columns") or [])
                existing = {str(row.get("source") or "") for row in projection}
                projection.extend(
                    self._projection_from_columns(
                        base_dataset_id,
                        [column for column in fields if f"{base_dataset_id}.{column}" not in existing],
                    )
                )
                self.state.set(self._k("projection"), projection)
                self._clear_bucket("projection")
                st.rerun()
            if W.button(
                self,
                label="Clear projection",
                widget_id="projection.clear",
                use_container_width=True,
            ):
                self.state.set(self._k("projection"), [])
                self._clear_bucket("projection")
                st.rerun()

        hdr = W.columns(self, [4, 3, 1, 0.8])
        with hdr[0]:
            W.markdown(self, "**Source field**")
        with hdr[1]:
            W.markdown(self, "**Output name**")
        with hdr[2]:
            W.markdown(self, "**Include**")
        with hdr[3]:
            W.markdown(self, "**-**")

        remove_uid: str | None = None
        updated: list[dict[str, Any]] = []
        fmt_source = self._source_format(id_to_label, dataset_info)

        for row in projection:
            uid = str(row.get("uid") or self._new_uid("proj"))
            source_key = self._wk("projection", uid, "source")
            output_key = self._wk("projection", uid, "output")
            include_key = self._wk("projection", uid, "include")

            source_default = str(row.get("source") or "")
            output_default = str(row.get("output_name") or "")
            include_default = bool(row.get("include", True))

            options = list(source_options or [])
            if source_default and source_default not in options:
                options = [source_default] + options
            if not options:
                options = [""]
            if source_key not in st.session_state:
                st.session_state[source_key] = source_default if source_default in options else options[0]
            if output_key not in st.session_state:
                st.session_state[output_key] = output_default or (source_default.split(".", 1)[1] if "." in source_default else source_default)
            if include_key not in st.session_state:
                st.session_state[include_key] = include_default

            cols = W.columns(self, [4, 3, 1, 0.8])
            with cols[0]:
                source = st.selectbox(
                    W.tr("Source field"),
                    options=options,
                    key=source_key,
                    format_func=fmt_source,
                    label_visibility="collapsed",
                )
            with cols[1]:
                output_name = st.text_input(
                    W.tr("Output name"),
                    key=output_key,
                    label_visibility="collapsed",
                )
            with cols[2]:
                include = st.checkbox(
                    W.tr("Include"),
                    key=include_key,
                    label_visibility="collapsed",
                )
            with cols[3]:
                if W.button(self, label="✕", widget_id=f"projection.remove.{uid}"):
                    remove_uid = uid

            if source and not str(output_name).strip():
                suggested = source.split(".", 1)[1] if "." in source else source
                st.session_state[output_key] = suggested
                output_name = suggested

            updated.append(
                {
                    "uid": uid,
                    "source": str(source or ""),
                    "output_name": str(output_name or "").strip(),
                    "include": bool(include),
                }
            )

        if remove_uid is not None:
            updated = [row for row in updated if str(row.get("uid")) != remove_uid]
            self.state.set(self._k("projection"), updated)
            self._clear_bucket("projection")
            st.rerun()

        add_cols = W.columns(self, [1, 4])
        with add_cols[0]:
            if W.button(self, label="Add field", widget_id="projection.add"):
                updated.append(
                    {
                        "uid": self._new_uid("proj"),
                        "source": source_options[0] if source_options else "",
                        "output_name": "",
                        "include": True,
                    }
                )
                self.state.set(self._k("projection"), updated)
                self._clear_bucket("projection")
                st.rerun()

        self.state.set(self._k("projection"), updated)
        return updated

    def _render_join_builder(
        self,
        selected_ids: list[str],
        id_to_label: dict[str, str],
        dataset_info: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        W.header(self, "Joins", level=2)
        joins = self._ensure_joins(selected_ids)
        fmt_dataset = self._dataset_format(id_to_label)

        top = W.columns(self, [1, 4])
        with top[0]:
            if W.button(self, label="Add join", widget_id="joins.add"):
                left_id = selected_ids[0]
                right_id = selected_ids[1] if len(selected_ids) > 1 else selected_ids[0]
                joins.append(
                    {
                        "uid": self._new_uid("join"),
                        "left_dataset_id": left_id,
                        "right_dataset_id": right_id,
                        "join_type": "left",
                        "conditions": [{"uid": self._new_uid("cond"), "left_field": "", "right_field": "", "op": "="}],
                    }
                )
                self.state.set(self._k("joins"), joins)
                self._clear_bucket("joins")
                st.rerun()

        if not joins:
            W.caption(self, "No joins defined yet")
            return []

        remove_join_uid: str | None = None
        updated_joins: list[dict[str, Any]] = []

        for join in joins:
            join_uid = str(join.get("uid") or self._new_uid("join"))
            W.markdown(self, f"**Join {join_uid[-4:]}**")
            top_cols = W.columns(self, [2, 2, 1.2, 1])

            left_key = self._wk("joins", join_uid, "left")
            right_key = self._wk("joins", join_uid, "right")
            type_key = self._wk("joins", join_uid, "type")

            left_default = str(join.get("left_dataset_id") or selected_ids[0])
            right_default = str(join.get("right_dataset_id") or (selected_ids[1] if len(selected_ids) > 1 else selected_ids[0]))
            join_type_default = str(join.get("join_type") or "left")

            if left_key not in st.session_state or st.session_state[left_key] not in selected_ids:
                st.session_state[left_key] = left_default if left_default in selected_ids else selected_ids[0]
            if right_key not in st.session_state or st.session_state[right_key] not in selected_ids:
                st.session_state[right_key] = right_default if right_default in selected_ids else selected_ids[min(1, len(selected_ids) - 1)]
            if type_key not in st.session_state:
                st.session_state[type_key] = join_type_default if join_type_default in ["left", "inner", "right", "full"] else "left"

            with top_cols[0]:
                left_id = st.selectbox(
                    W.tr("Left dataset"),
                    options=selected_ids,
                    key=left_key,
                    format_func=fmt_dataset,
                )
            with top_cols[1]:
                right_id = st.selectbox(
                    W.tr("Right dataset"),
                    options=selected_ids,
                    key=right_key,
                    format_func=fmt_dataset,
                )
            with top_cols[2]:
                join_type = st.selectbox(
                    W.tr("Type"),
                    options=["left", "inner", "right", "full"],
                    format_func=lambda value: W.tr(
                        {
                            "left": "Left join",
                            "inner": "Inner join",
                            "right": "Right join",
                            "full": "Full outer join",
                        }.get(str(value), str(value))
                    ),
                    key=type_key,
                )
            with top_cols[3]:
                if W.button(self, label="Remove join", widget_id=f"join.remove.{join_uid}"):
                    remove_join_uid = join_uid

            left_fields = list(dataset_info.get(left_id, {}).get("columns") or [])
            right_fields = list(dataset_info.get(right_id, {}).get("columns") or [])

            remove_cond_uid: str | None = None
            conds: list[dict[str, Any]] = []
            raw_conds = join.get("conditions") or []
            if not raw_conds:
                raw_conds = [{"uid": self._new_uid("cond"), "left_field": "", "right_field": "", "op": "="}]

            for cond in raw_conds:
                cond_uid = str(cond.get("uid") or self._new_uid("cond"))
                left_field_key = self._wk("joins", join_uid, cond_uid, "left_field")
                right_field_key = self._wk("joins", join_uid, cond_uid, "right_field")
                op_key = self._wk("joins", join_uid, cond_uid, "op")

                left_default_field = str(cond.get("left_field") or (left_fields[0] if left_fields else ""))
                right_default_field = str(cond.get("right_field") or (right_fields[0] if right_fields else ""))
                op_default = str(cond.get("op") or "=")

                left_options = list(left_fields or [""])
                right_options = list(right_fields or [""])
                if left_default_field and left_default_field not in left_options:
                    left_options = [left_default_field] + left_options
                if right_default_field and right_default_field not in right_options:
                    right_options = [right_default_field] + right_options

                if left_field_key not in st.session_state or st.session_state[left_field_key] not in left_options:
                    st.session_state[left_field_key] = left_default_field if left_default_field in left_options else left_options[0]
                if right_field_key not in st.session_state or st.session_state[right_field_key] not in right_options:
                    st.session_state[right_field_key] = right_default_field if right_default_field in right_options else right_options[0]
                if op_key not in st.session_state:
                    st.session_state[op_key] = op_default if op_default in ["="] else "="

                cond_cols = W.columns(self, [2, 1.1, 2, 1])
                with cond_cols[0]:
                    left_field = st.selectbox(
                        W.tr("Left field"),
                        options=left_options,
                        key=left_field_key,
                        format_func=self._column_format(left_id, dataset_info),
                    )
                with cond_cols[1]:
                    op = st.selectbox(
                        W.tr("Op"),
                        options=["="],
                        key=op_key,
                    )
                with cond_cols[2]:
                    right_field = st.selectbox(
                        W.tr("Right field"),
                        options=right_options,
                        key=right_field_key,
                        format_func=self._column_format(right_id, dataset_info),
                    )
                with cond_cols[3]:
                    if W.button(self, label="Remove condition", widget_id=f"join.{join_uid}.cond.remove.{cond_uid}"):
                        remove_cond_uid = cond_uid

                conds.append({"uid": cond_uid, "left_field": left_field, "right_field": right_field, "op": op or op_default})

            if remove_cond_uid is not None:
                conds = [c for c in conds if str(c.get("uid")) != remove_cond_uid]
                if not conds:
                    conds = [{"uid": self._new_uid("cond"), "left_field": "", "right_field": "", "op": "="}]
                join = {
                    "uid": join_uid,
                    "left_dataset_id": left_id,
                    "right_dataset_id": right_id,
                    "join_type": join_type,
                    "conditions": conds,
                }
                refreshed = [join if str(j.get("uid")) == join_uid else j for j in joins]
                self.state.set(self._k("joins"), refreshed)
                self._clear_bucket("joins")
                st.rerun()

            bottom = W.columns(self, [1, 4])
            with bottom[0]:
                if W.button(self, label="Add condition", widget_id=f"join.{join_uid}.cond.add"):
                    conds.append(
                        {
                            "uid": self._new_uid("cond"),
                            "left_field": left_fields[0] if left_fields else "",
                            "right_field": right_fields[0] if right_fields else "",
                            "op": "=",
                        }
                    )
                    join = {
                        "uid": join_uid,
                        "left_dataset_id": left_id,
                        "right_dataset_id": right_id,
                        "join_type": join_type,
                        "conditions": conds,
                    }
                    refreshed = [join if str(j.get("uid")) == join_uid else j for j in joins]
                    self.state.set(self._k("joins"), refreshed)
                    self._clear_bucket("joins")
                    st.rerun()

            updated_joins.append(
                {
                    "uid": join_uid,
                    "left_dataset_id": left_id,
                    "right_dataset_id": right_id,
                    "join_type": join_type,
                    "conditions": conds,
                }
            )
            W.markdown(self, "---")

        if remove_join_uid is not None:
            updated_joins = [j for j in updated_joins if str(j.get("uid")) != remove_join_uid]
            self.state.set(self._k("joins"), updated_joins)
            self._clear_bucket("joins")
            st.rerun()

        self.state.set(self._k("joins"), updated_joins)
        return updated_joins

    def _render_base_dataset_context(
        self,
        base_dataset_id: str,
        dataset_info: dict[str, dict[str, Any]],
    ) -> None:
        info = dataset_info.get(base_dataset_id, {})
        if info.get("looks_like_survey_definition"):
            W.warning(
                self,
                "This source looks like an exported survey definition, not respondent answers. Use the automatically created dataset named ‘Responses: …’ for analysis.",
            )

        if str(info.get("dataset_kind") or "") != "survey_responses":
            return

        row = dict(info.get("row") or {})
        primary = list(info.get("primary_answer_columns") or [])
        derived = list(info.get("derived_answer_columns") or [])
        technical = list(info.get("technical_columns") or [])
        W.info(
            self,
            "This is a survey-response dataset. Question answers are analytical fields; response IDs, timestamps and consent are technical metadata and are optional in the projection.",
        )
        metrics = W.columns(self, [1, 1, 1, 1])
        with metrics[0]:
            st.metric(_tr("Responses"), int(row.get("row_count") or row.get("response_count") or 0))
        with metrics[1]:
            st.metric(_tr("Question fields"), len(primary))
        with metrics[2]:
            st.metric(_tr("Derived fields"), len(derived))
        with metrics[3]:
            st.metric(_tr("Technical fields"), len(technical))

        question_schema = [item for item in list(info.get("question_schema") or []) if isinstance(item, dict)]
        if question_schema:
            with W.expander(self, "Survey data dictionary", expanded=True):
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                _tr("Question"): item.get("label") or item.get("question_id"),
                                _tr("Type"): item.get("question_type"),
                                _tr("Required"): bool(item.get("required")),
                                _tr("Active"): bool(item.get("active", True)),
                                _tr("Physical key"): item.get("question_id"),
                            }
                            for item in question_schema
                        ]
                    ),
                    width="stretch",
                    hide_index=True,
                )

        storage = dict(info.get("storage") or {})
        if storage:
            W.caption(
                self,
                _tr(
                    "Primary survey storage: {database}. Analytical copy: {dataset}.",
                    database=storage.get("database_path") or ".workflow/studio/studio.sqlite3",
                    dataset=storage.get("analytical_dataset_path") or "—",
                ),
            )
            with W.expander(self, "Where these survey data are stored", expanded=True):
                W.markdown(
                    self,
                    "The SQLite database is the source of truth. The compressed CSV below is a rebuildable analytical copy used by Data Modeler and the remaining analytical modules.",
                )
                W.markdown(self, f"**{_tr('Survey definitions and raw responses')}**")
                st.code(str(storage.get("database_path") or ".workflow/studio/studio.sqlite3"), language=None)
                W.markdown(self, f"**{_tr('Analytical response dataset')}**")
                st.code(str(storage.get("analytical_dataset_path") or "—"), language=None)
                W.markdown(self, f"**{_tr('Dataset metadata')}**")
                st.code(str(storage.get("dataset_metadata_path") or "—"), language=None)
                W.markdown(self, f"**{_tr('Source metadata')}**")
                st.code(str(storage.get("source_metadata_path") or "—"), language=None)
                W.info(
                    self,
                    "For a complete backup, copy the entire analysis directory. At minimum preserve the SQLite database, `.workflow/studio/data`, dataset metadata and source metadata.",
                )

    # ----------------------- render -----------------------

    def render(self, area: str = "body") -> None:
        analysis_abs = self.state.get("workflow.active_analysis")
        if not analysis_abs:
            W.info(self, "No active analysis selected")
            return

        registry = DataModelRegistry(str(analysis_abs))
        executor = DataModelExecutor(str(analysis_abs))

        all_datasets = self._available_datasets(str(analysis_abs))
        if not all_datasets:
            W.info(self, "No datasets available for Data Modeler")
            return

        W.header(self, "Data Modeler", level=2)
        analytical_datasets = [
            row for row in all_datasets if bool(row.get("analytical", True))
        ]
        diagnostic_datasets = [
            row for row in all_datasets if not bool(row.get("analytical", True))
        ]
        show_diagnostics = False
        if diagnostic_datasets:
            diagnostics_var = SharedVar(
                self._k("inputs.show_technical_datasets"),
                default=False,
            )
            W.toggle(
                self,
                label="Show technical and configuration datasets",
                var=diagnostics_var,
                default=False,
                widget_id="inputs.show_technical_datasets",
            )
            show_diagnostics = bool(
                diagnostics_var.get(False, trace="SVGET_DM_SHOW_TECHNICAL_DATASETS")
            )
        datasets = all_datasets if show_diagnostics else analytical_datasets
        if not datasets:
            datasets = all_datasets
            W.warning(
                self,
                "Only technical/configuration datasets are available. Create or validate an analytical source first.",
            )

        dataset_ids, id_to_label, dataset_info = self._dataset_maps(datasets)
        fmt_dataset = self._dataset_format(id_to_label)

        active_mapping_rows = [
            row for row in datasets if row.get("mapping_summary", {}).get("schema_mapping_id")
            or row.get("mapping_summary", {}).get("value_mapping_id")
        ]
        if active_mapping_rows:
            W.caption(
                self,
                "Data Modeler uses the current Schema mapping and Value mapping. Older raw field names remain valid aliases.",
            )

        model_name_key = self._wk("meta", "model_name")
        desc_key = self._wk("meta", "description")
        selected_key = self._wk("inputs", "selected_ids")
        base_key = self._wk("inputs", "base_dataset")

        if model_name_key not in st.session_state:
            st.session_state[model_name_key] = self.state.get(self._k("model_name"), "new_data_model")
        if desc_key not in st.session_state:
            st.session_state[desc_key] = self.state.get(self._k("description"), "")

        model_name = st.text_input(_tr("Model name"), key=model_name_key)
        description = st.text_area(_tr("Description"), key=desc_key)
        self.state.set(self._k("model_name"), model_name)
        self.state.set(self._k("description"), description)

        saved_selected = self._ensure_selection_state(dataset_ids, dataset_info)
        active_sync_pending = bool(self.state.get(self._k("inputs.active_dataset_sync_pending"), False))
        if selected_key not in st.session_state or active_sync_pending:
            st.session_state[selected_key] = saved_selected

        selected_ids = st.multiselect(
            _tr("Inputs"),
            options=dataset_ids,
            key=selected_key,
            format_func=fmt_dataset,
        )
        selected_ids = [str(x) for x in selected_ids if str(x) in dataset_ids]
        self.state.set(self._k("inputs.selected_ids"), selected_ids)

        if not selected_ids:
            self.state.set(self._k("joins"), [])
            W.info(self, "No datasets selected")
            return

        saved_base = str(self.state.get(self._k("base_dataset.id"), selected_ids[0]) or selected_ids[0])
        base_default = saved_base if saved_base in selected_ids else selected_ids[0]
        if active_sync_pending or base_key not in st.session_state or st.session_state[base_key] not in selected_ids:
            st.session_state[base_key] = base_default
        if active_sync_pending:
            self.state.set(self._k("inputs.active_dataset_sync_pending"), False)

        if len(selected_ids) == 1:
            W.caption(self, "Base dataset selected automatically")
            base_dataset_id = selected_ids[0]
            st.session_state[base_key] = base_dataset_id
        else:
            base_dataset_id = st.selectbox(
                _tr("Base dataset"),
                options=selected_ids,
                key=base_key,
                format_func=fmt_dataset,
            )

        self.state.set(self._k("base_dataset.id"), base_dataset_id)

        self._render_base_dataset_context(base_dataset_id, dataset_info)

        joins, projection = self._sync_after_dataset_change(selected_ids, base_dataset_id, dataset_info)

        if len(selected_ids) < 2:
            W.info(self, "Join configuration is hidden for a single source")
            joins = []
            self.state.set(self._k("joins"), joins)
            self._clear_bucket("joins")
        else:
            joins = self._render_join_builder(selected_ids, id_to_label, dataset_info)

        source_options = self._source_options(selected_ids, dataset_info)
        projection = self._render_projection_table(
            projection,
            source_options,
            id_to_label,
            dataset_info,
            base_dataset_id,
        )
        self.state.set(self._k("projection"), projection)

        storage_projection = [
            {
                "source": str(row.get("source") or ""),
                "output_name": str(row.get("output_name") or "").strip() or (str(row.get("source") or "").split(".", 1)[1] if "." in str(row.get("source") or "") else str(row.get("source") or "")),
                "include": bool(row.get("include", True)),
            }
            for row in projection
            if str(row.get("source") or "").strip()
        ]

        storage_joins = [
            {
                "left_dataset_id": str(join.get("left_dataset_id") or ""),
                "right_dataset_id": str(join.get("right_dataset_id") or ""),
                "join_type": str(join.get("join_type") or "left"),
                "conditions": [
                    {
                        "left_field": str(cond.get("left_field") or ""),
                        "right_field": str(cond.get("right_field") or ""),
                        "op": str(cond.get("op") or "="),
                    }
                    for cond in list(join.get("conditions") or [])
                    if isinstance(cond, dict)
                ],
            }
            for join in joins
        ]

        model = {
            "model_id": self.state.get("workflow.active_data_model_id", "dm_001"),
            "model_name": model_name,
            "description": description,
            "base_dataset_id": base_dataset_id,
            "input_dataset_ids": selected_ids,
            "joins": storage_joins,
            "projection": storage_projection,
        }

        preview_rows_key = self._wk("preview", "rows")
        if preview_rows_key not in st.session_state:
            st.session_state[preview_rows_key] = int(self.state.get(self._k("preview.rows"), 50) or 50)
        preview_rows = int(
            st.number_input(
                _tr("Preview rows"),
                min_value=1,
                max_value=1000,
                step=10,
                key=preview_rows_key,
                help=_tr("Maximum number of modeled rows displayed in the preview."),
            )
        )
        self.state.set(self._k("preview.rows"), preview_rows)

        actions = W.columns(self, [1, 1])
        with actions[0]:
            if W.button(self, label="Preview", widget_id="preview"):
                try:
                    errors = executor.validate(model)
                except Exception as e:
                    errors = [str(e)]
                self.state.set(self._k("preview.errors"), errors)
                if not errors:
                    try:
                        preview = executor.preview(model, rows=preview_rows)
                    except Exception as e:
                        preview = {"status": "error", "error": str(e), "rows_preview": []}
                    self.state.set(self._k("preview.data"), preview)
                else:
                    self.state.set(self._k("preview.data"), None)
                st.rerun()
        with actions[1]:
            if W.button(self, label="Save", widget_id="save"):
                try:
                    registry.save_model(model)
                    self.state.set(self._k("preview.errors"), [])
                    W.success(self, "Data model saved")
                except Exception as e:
                    W.error(self, str(e))

        errors = self.state.get(self._k("preview.errors"), None) or []
        preview = self.state.get(self._k("preview.data"), None)

        if errors:
            W.header(self, "Validation", level=3)
            for err in errors:
                W.error(self, str(err))
        elif isinstance(preview, dict):
            W.header(self, "Preview", level=3)
            status = str(preview.get("status") or "").strip().lower()
            rows_preview = list(preview.get("rows_preview") or [])

            if status == "metadata_only":
                W.warning(
                    self,
                    "The preview executor has no active analysis directory, so it cannot load dataset rows.",
                )
            elif status == "error" or preview.get("error"):
                W.error(self, str(preview.get("error") or "; ".join(preview.get("errors") or []) or "Preview failed."))
            elif status == "ok":
                metrics = W.columns(self, [1, 1, 1])
                with metrics[0]:
                    st.metric(_tr("Result rows"), int(preview.get("row_count") or 0))
                with metrics[1]:
                    st.metric(_tr("Columns"), len(preview.get("columns") or []))
                with metrics[2]:
                    st.metric(_tr("Displayed rows"), len(rows_preview))

                if rows_preview:
                    st.dataframe(
                        pd.DataFrame(rows_preview),
                        width="stretch",
                        hide_index=True,
                    )
                else:
                    W.info(self, "The data model returned no rows for the current configuration.")
            else:
                W.warning(self, "The preview returned an unknown status.")

            metadata = {key: value for key, value in preview.items() if key != "rows_preview"}
            with W.expander(self, "Preview metadata", expanded=False):
                W.json(metadata)


def render_data_modeler_step(state, area: str = "body") -> None:
    safe_area = area if area in {"body", "sidebar", "root"} else "body"
    # IMPORTANT:
    # When this helper instantiates the panel directly (outside panel_factory),
    # we still need a STABLE instance id / key slot.
    #
    # Using the BasePanel auto-counter here makes widget keys change on every
    # rerun (DataModelerStepPanel.1, .2, .3 ...), which causes Streamlit to
    # recreate widgets and "restore" old values from other state buckets.
    # The most visible symptom is the Inputs multiselect: removing a dataset
    # makes it immediately come back, and adding other datasets becomes flaky.
    stable_instance_id = f"direct::{DataModelerStepPanel.key}:{safe_area}"
    panel = DataModelerStepPanel(state=state, instance_id=stable_instance_id)
    panel._area = safe_area
    panel._key_slot = stable_instance_id
    panel.render(area=safe_area)
