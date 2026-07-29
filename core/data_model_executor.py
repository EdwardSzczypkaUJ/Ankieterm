from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from core.dataset_registry import DatasetRegistry
from core.telemetry import emit, operation
from survey_studio.datasets import DatasetLoader
from survey_studio.storage import safe_id


class DataModelPlanner:
    """Validate and normalize legacy and modern data-model definitions."""

    def __init__(self, analysis_abs: str | Path | None = None) -> None:
        self.analysis_abs = Path(analysis_abs).resolve() if analysis_abs else None
        self.registry = DatasetRegistry(self.analysis_abs) if self.analysis_abs else None

    @staticmethod
    def normalize_conditions(join: dict[str, Any]) -> list[dict[str, str]]:
        raw = list(join.get("conditions") or [])
        if not raw:
            raw = [
                {
                    "left_field": pair.get("left_column"),
                    "right_field": pair.get("right_column"),
                    "op": pair.get("op", "="),
                }
                for pair in list(join.get("column_pairs") or [])
                if isinstance(pair, dict)
            ]
        return [
            {
                "left_field": str(item.get("left_field") or item.get("left_column") or ""),
                "right_field": str(item.get("right_field") or item.get("right_column") or ""),
                "op": str(item.get("op") or "="),
            }
            for item in raw
            if isinstance(item, dict)
        ]

    def validate_model(self, model: dict[str, Any]) -> dict[str, Any]:
        errors: list[str] = []
        warnings: list[str] = []
        datasets = [str(value) for value in list(model.get("input_dataset_ids") or []) if value]
        base = str(model.get("base_dataset_id") or (datasets[0] if datasets else ""))
        if not datasets:
            errors.append("No input datasets selected.")
        if base and base not in datasets:
            errors.append("Base dataset must be one of input_dataset_ids.")
        if len(datasets) == 1 and model.get("joins"):
            errors.append("Joins should be empty when only one dataset is selected.")

        if self.registry:
            missing = [dataset_id for dataset_id in datasets if self.registry.get_dataset(dataset_id) is None]
            if missing:
                errors.append(f"Unknown datasets: {', '.join(missing)}")

        joined = {base} if base else set()
        for index, join in enumerate(list(model.get("joins") or []), start=1):
            if not isinstance(join, dict):
                errors.append(f"Join #{index} is not an object.")
                continue
            left = str(join.get("left_dataset_id") or "")
            right = str(join.get("right_dataset_id") or "")
            join_type = str(join.get("join_type") or "left").lower()
            if left not in datasets or right not in datasets:
                errors.append(f"Join #{index} references a dataset outside the model inputs.")
            if left == right:
                errors.append(f"Join #{index} cannot join a dataset to itself.")
            if join_type not in {"left", "right", "inner", "outer", "full"}:
                errors.append(f"Join #{index} has unsupported type: {join_type}.")
            conditions = self.normalize_conditions(join)
            if not conditions:
                errors.append(f"Join #{index} has no column condition.")
            for condition in conditions:
                if not condition["left_field"] or not condition["right_field"]:
                    errors.append(f"Join #{index} contains an incomplete condition.")
                if condition["op"] not in {"=", "=="}:
                    errors.append(f"Join #{index}: only equality joins are supported for materialization.")
            if joined and left not in joined and right not in joined:
                warnings.append(f"Join #{index} is disconnected from the current join graph and may need reordering.")
            joined.update({left, right})

        seen_outputs: set[str] = set()
        for index, item in enumerate(list(model.get("projection") or []), start=1):
            if not isinstance(item, dict) or item.get("include", True) is False:
                continue
            source = str(item.get("source") or "")
            if "." not in source:
                errors.append(f"Projection #{index} must use dataset_id.column notation.")
            output = str(item.get("output_name") or source.split(".", 1)[-1]).strip()
            if not output:
                errors.append(f"Projection #{index} has an empty output name.")
            elif output in seen_outputs:
                errors.append(f"Projection output name is duplicated: {output}.")
            seen_outputs.add(output)
        return {"ok": not errors, "errors": errors, "warnings": warnings}


class DataModelExecutor:
    """Execute joins/projections and materialize a reusable modeled dataset."""

    def __init__(self, analysis_dir: str | Path | None = None) -> None:
        self.analysis_dir = Path(analysis_dir).resolve() if analysis_dir else None
        self.planner = DataModelPlanner(self.analysis_dir)
        self.loader = DatasetLoader(self.analysis_dir) if self.analysis_dir else None

    def plan(self, model: dict[str, Any]) -> dict[str, Any]:
        datasets = [str(value) for value in list(model.get("input_dataset_ids") or []) if value]
        base_dataset_id = str(model.get("base_dataset_id") or (datasets[0] if datasets else "")) or None
        joins = []
        for join in list(model.get("joins") or []):
            if not isinstance(join, dict):
                continue
            normalized = dict(join)
            normalized["conditions"] = self.planner.normalize_conditions(join)
            joins.append(normalized)
        return {
            "base_dataset_id": base_dataset_id,
            "datasets": datasets,
            "joins": joins,
            "projection": list(model.get("projection") or []),
        }

    def validate(self, model: dict[str, Any]) -> list[str]:
        return list(self.planner.validate_model(model)["errors"])

    @staticmethod
    def _qualified(frame: pd.DataFrame, dataset_id: str) -> pd.DataFrame:
        output = frame.copy()
        output.columns = [f"{dataset_id}.{column}" for column in output.columns]
        return output

    @staticmethod
    def _deduplicated_unqualified_columns(columns: list[str]) -> dict[str, str]:
        base_names = [column.split(".", 1)[-1] for column in columns]
        counts = {name: base_names.count(name) for name in set(base_names)}
        mapping: dict[str, str] = {}
        for qualified, base in zip(columns, base_names, strict=True):
            dataset = qualified.split(".", 1)[0]
            mapping[qualified] = base if counts[base] == 1 else f"{safe_id(dataset)}__{base}"
        return mapping

    def _resolve_dataset_column(
        self,
        dataset_id: str,
        column: str,
        available_columns: list[str],
    ) -> str:
        if column in available_columns:
            return column
        if not self.loader:
            return column
        try:
            resolved = self.loader.resolve_column(dataset_id, column)
        except Exception:
            resolved = None
        if resolved and resolved in available_columns:
            return resolved
        normalized = "".join(character for character in str(column).casefold() if character.isalnum())
        matches = [
            candidate
            for candidate in available_columns
            if "".join(character for character in candidate.casefold() if character.isalnum()) == normalized
        ]
        return matches[0] if len(matches) == 1 else column

    def _resolve_qualified_source(self, source: str, result_columns: list[str]) -> tuple[str, str, str]:
        if "." not in source:
            return source, "", source
        dataset_id, old_column = source.split(".", 1)
        available = [
            column.split(".", 1)[1]
            for column in result_columns
            if column.startswith(f"{dataset_id}.") and "." in column
        ]
        effective = self._resolve_dataset_column(dataset_id, old_column, available)
        return f"{dataset_id}.{effective}", old_column, effective

    def execute(self, model: dict[str, Any], *, limit: int | None = None) -> pd.DataFrame:
        if not self.loader:
            raise RuntimeError("DataModelExecutor requires analysis_dir to load datasets.")
        validation = self.planner.validate_model(model)
        if not validation["ok"]:
            raise ValueError("; ".join(validation["errors"]))
        plan = self.plan(model)
        base_id = str(plan["base_dataset_id"])
        result = self._qualified(self.loader.load(base_id, limit=limit), base_id)
        included = {base_id}

        remaining = list(plan["joins"])
        while remaining:
            progress = False
            for join in list(remaining):
                left_id = str(join.get("left_dataset_id") or "")
                right_id = str(join.get("right_dataset_id") or "")
                # Reorient a join when the right side is already in the accumulated frame.
                if left_id not in included and right_id in included:
                    left_id, right_id = right_id, left_id
                    conditions = [
                        {"left_field": item["right_field"], "right_field": item["left_field"], "op": item["op"]}
                        for item in join["conditions"]
                    ]
                    join_type = str(join.get("join_type") or "left").lower()
                    join_type = {"left": "right", "right": "left"}.get(join_type, join_type)
                else:
                    conditions = join["conditions"]
                    join_type = str(join.get("join_type") or "left").lower()
                if left_id not in included:
                    continue
                right_frame = self._qualified(self.loader.load(right_id, limit=limit), right_id)
                left_available = [
                    column.split(".", 1)[1]
                    for column in map(str, result.columns)
                    if column.startswith(f"{left_id}.") and "." in column
                ]
                right_available = [
                    column.split(".", 1)[1]
                    for column in map(str, right_frame.columns)
                    if column.startswith(f"{right_id}.") and "." in column
                ]
                left_on = [
                    f"{left_id}.{self._resolve_dataset_column(left_id, item['left_field'], left_available)}"
                    for item in conditions
                ]
                right_on = [
                    f"{right_id}.{self._resolve_dataset_column(right_id, item['right_field'], right_available)}"
                    for item in conditions
                ]
                missing = [column for column in left_on if column not in result.columns] + [
                    column for column in right_on if column not in right_frame.columns
                ]
                if missing:
                    raise KeyError(f"Join columns not found: {', '.join(missing)}")
                how = "outer" if join_type in {"full", "outer"} else join_type
                result = result.merge(right_frame, how=how, left_on=left_on, right_on=right_on, sort=False)
                included.add(right_id)
                remaining.remove(join)
                progress = True
            if not progress:
                unresolved = [f"{item.get('left_dataset_id')}->{item.get('right_dataset_id')}" for item in remaining]
                raise ValueError(f"Disconnected or unordered join graph: {', '.join(unresolved)}")

        projection = [item for item in plan["projection"] if isinstance(item, dict) and item.get("include", True)]
        if projection:
            selected: list[str] = []
            rename: dict[str, str] = {}
            for item in projection:
                requested_source = str(item.get("source") or "")
                source, old_column, effective_column = self._resolve_qualified_source(
                    requested_source, list(map(str, result.columns))
                )
                if source not in result.columns:
                    raise KeyError(
                        f"Projection column not found: {requested_source}. "
                        f"Current mapped columns: {', '.join(map(str, result.columns))}"
                    )
                selected.append(source)
                requested_output = str(item.get("output_name") or "").strip()
                # Old models usually copied the raw field name into output_name.
                # When Schema mapping renames that field, follow the mapping. A
                # genuinely custom alias remains untouched.
                output_name = (
                    effective_column
                    if not requested_output or requested_output == old_column
                    else requested_output
                )
                rename[source] = output_name
            result = result.loc[:, selected].rename(columns=rename)
        else:
            result = result.rename(columns=self._deduplicated_unqualified_columns(list(map(str, result.columns))))
        return result

    def preview(self, model: dict[str, Any], *, rows: int = 50) -> dict[str, Any]:
        plan = self.plan(model)
        errors = self.validate(model)
        model_id = safe_id(str(model.get("model_id") or "dm"), fallback="dm")
        if errors:
            emit(
                "data_model.preview.invalid",
                message="The data model preview could not run because the model is invalid.",
                level="ERROR",
                source="data_model_executor",
                object_type="data_model",
                object_id=model_id,
                tag="model-preview",
                payload={
                    "error_count": len(errors),
                    "errors": errors,
                    "base_dataset_id": plan["base_dataset_id"],
                    "join_count": len(plan["joins"]),
                },
            )
            return {
                "status": "error",
                "errors": errors,
                "base_dataset_id": plan["base_dataset_id"],
                "join_count": len(plan["joins"]),
                "projection_count": len([item for item in plan["projection"] if item.get("include", True)]),
                "rows_preview": [],
            }
        if not self.loader:
            emit(
                "data_model.preview.metadata_only",
                message="Only metadata preview is available because no analysis directory was provided.",
                level="WARNING",
                source="data_model_executor",
                object_type="data_model",
                object_id=model_id,
                tag="model-preview",
                payload={"base_dataset_id": plan["base_dataset_id"], "join_count": len(plan["joins"])},
            )
            return {
                "status": "metadata_only",
                "base_dataset_id": plan["base_dataset_id"],
                "join_count": len(plan["joins"]),
                "projection_count": len([item for item in plan["projection"] if item.get("include", True)]),
                "rows_preview": [],
            }
        with operation(
            "data_model.preview",
            object_type="data_model",
            object_id=model_id,
            source="data_model_executor",
            started_message="Building a data model preview.",
            success_message="The data model preview was built.",
            failure_message="Could not build the data model preview",
            tag="model-preview",
            metadata={
                "base_dataset_id": plan["base_dataset_id"],
                "join_count": len(plan["joins"]),
                "requested_preview_rows": max(1, int(rows)),
            },
        ) as span:
            frame = self.execute(model)
            preview_frame = frame.head(max(1, int(rows))).where(pd.notna(frame.head(max(1, int(rows)))), None)
            span.add(row_count=len(frame), column_count=len(frame.columns))
        return {
            "status": "ok",
            "base_dataset_id": plan["base_dataset_id"],
            "join_count": len(plan["joins"]),
            "projection_count": len(frame.columns),
            "row_count": int(len(frame)),
            "columns": [str(column) for column in frame.columns],
            "dtypes": {str(column): str(dtype) for column, dtype in frame.dtypes.items()},
            "input_mappings": {
                dataset_id: self.loader.mapping_summary(dataset_id)
                for dataset_id in plan["datasets"]
            },
            "rows_preview": preview_frame.to_dict(orient="records"),
        }

    def materialize(self, model: dict[str, Any], *, set_active: bool = True) -> dict[str, Any]:
        if not self.loader:
            raise RuntimeError("DataModelExecutor requires analysis_dir to materialize a model.")
        model_id = safe_id(str(model.get("model_id") or "dm"), fallback="dm")
        plan = self.plan(model)
        with operation(
            "data_model.materialize",
            object_type="data_model",
            object_id=model_id,
            source="data_model_executor",
            started_message="Materializing the data model.",
            success_message="The data model was materialized.",
            failure_message="Could not materialize the data model",
            tag="model-materialize",
            metadata={
                "input_dataset_ids": list(model.get("input_dataset_ids") or []),
                "join_count": len(plan["joins"]),
                "set_active": set_active,
            },
        ) as span:
            frame = self.execute(model)
            metadata = self.loader.register_dataframe(
                frame,
                dataset_id=f"modeled_{model_id}",
                label=str(model.get("model_name") or model_id),
                dataset_kind="modeled",
                source_id=f"data_model::{model_id}",
                source_type="modeled",
                metadata={
                    "model_id": model_id,
                    "input_dataset_ids": list(model.get("input_dataset_ids") or []),
                    "status": "modeled",
                },
                set_active=set_active,
            )
            span.add(
                dataset_id=metadata.get("dataset_id"),
                row_count=len(frame),
                column_count=len(frame.columns),
            )
        return metadata

