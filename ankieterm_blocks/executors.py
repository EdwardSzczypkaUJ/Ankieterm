"""Block executors for the generic Ankieterm graph runtime.

Executors are deliberately small and side-effect free. Mature Ankieterm
algorithms are imported as ordinary services; no executor bridges to an old
application project or panel. They receive typed
``ArtifactValue`` objects and return a mapping keyed by the definition's output
ports.  No executor knows whether the surrounding project is an ankieta, CRM
flow, clustering analysis, or another domain.
"""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .assessment import evaluate_preliminary_assessment, feedback_markdown
from .data_mapping import apply_column_mapping_frame, apply_value_mapping_frame
from .dataset_context import detect_group_column, select_primary_artifact_value
from .data_transformations import apply_transform_operations
from .config_contracts import FormSchemaDocument
from .graph import GraphExporter
from .grouping_engine import (
    evaluate_grouping,
    fit_grouping_encoder,
    fit_grouping_model,
    grouping_native_thread_scope,
    predict_grouping_labels,
    resolve_grouping_features,
    transform_grouping_encoder,
)
from .grouping_quality import (
    extract_grouping_quality,
    normalise_grouping_quality,
)
from .matching import (
    grouping_statistics,
    rank_queries_against_candidates,
    rank_record_pairs,
    transform_with_encoder,
)
from .form_publication import FormResponseStore
from .models import Artifact, BlockDefinition, BlockInstance, ProjectExecution, ProjectGraph, safe_slug, utc_now
from .reporting import generate_rich_report
from .storage import ArtifactRepository
from .source_io import (
    apply_column_types as _source_apply_column_types,
    csv_read_kwargs as _source_csv_read_kwargs,
    normalise_separator as _source_normalise_separator,
    read_configured_source as _source_read_configured_source,
    read_dataset_path as _source_read_dataset_path,
    resolve_source_path as _source_resolve_source_path,
    sheet_name as _source_sheet_name,
)


def _json_safe(value: Any) -> Any:
    """Convert executor metadata/configuration to a JSON-serialisable value.

    Chart specifications may contain NumPy/Pandas scalar objects.  They are
    useful for diagnostics when an optional visualization is skipped, but must
    not make the whole chart block fail while persisting its metadata.
    """

    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if isinstance(value, np.generic):
        return value.item()
    try:
        if bool(pd.isna(value)):
            return None
    except (TypeError, ValueError):
        pass
    return str(value)


def _report_format_paths(bundle: Mapping[str, Any] | None) -> dict[str, str]:
    """Return only scalar filesystem paths from a rich report bundle.

    ``generate_rich_report`` returns metadata and paths in one dictionary. UI
    callers historically iterate ``payload["formats"]`` and call ``Path`` on
    every value, so nested dictionaries and ``None`` must not appear there.
    The complete structure remains available as ``report_bundle``.
    """

    source = dict(bundle or {})
    nested = source.get("formats")
    nested_formats = dict(nested) if isinstance(nested, Mapping) else {}
    candidates = {
        "html": nested_formats.get("html") or source.get("html") or source.get("html_path"),
        "pdf": nested_formats.get("pdf") or source.get("pdf") or source.get("pdf_path"),
        "bundle": nested_formats.get("bundle") or source.get("bundle"),
        "markdown": nested_formats.get("markdown") or source.get("markdown"),
        "docx": nested_formats.get("docx") or source.get("docx"),
        "xlsx": nested_formats.get("xlsx") or source.get("xlsx"),
        "manifest": nested_formats.get("manifest") or source.get("manifest"),
        "configuration": nested_formats.get("configuration") or source.get("configuration"),
    }
    return {
        name: str(value)
        for name, value in candidates.items()
        if isinstance(value, (str, Path)) and str(value).strip()
    }

class InteractiveInputRequired(RuntimeError):
    """Signal that a synchronous DAG run reached an intentional user-input gate.

    This is not a failure.  The runtime persists all artifacts created before
    the gate, marks the current step/project as ``WAITING`` and returns control
    to the Streamlit view so the published form can be displayed.  A later run
    starting from the waiting block resumes the same graph after input exists.
    """

    def __init__(
        self,
        message: str,
        *,
        code: str = "INTERACTIVE_INPUT_REQUIRED",
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(str(message))
        self.code = str(code or "INTERACTIVE_INPUT_REQUIRED")
        self.details = dict(details or {})


@dataclass(slots=True)
class ArtifactValue:
    artifact_type: str
    data: Any
    name: str = ""
    mime_type: str = "application/json"
    extension: str = ".json"
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def record_count(self) -> int | None:
        if isinstance(self.data, pd.DataFrame):
            return int(len(self.data))
        if isinstance(self.data, list):
            return int(len(self.data))
        return None

    @property
    def columns(self) -> list[str]:
        if isinstance(self.data, pd.DataFrame):
            return [str(value) for value in self.data.columns]
        if isinstance(self.data, list) and self.data and isinstance(self.data[0], Mapping):
            return sorted({str(key) for row in self.data for key in row})
        return []


@dataclass(slots=True)
class ExecutionContext:
    project: ProjectGraph
    instance: BlockInstance
    definition: BlockDefinition
    config: dict[str, Any]
    inputs: dict[str, list[ArtifactValue]]
    input_artifacts: dict[str, list[Artifact]]
    execution: ProjectExecution
    project_dir: Path
    base_dir: Path
    exporter: GraphExporter
    artifact_repository: ArtifactRepository | None = None

    def first(self, port: str | None = None, *, required: bool = True) -> ArtifactValue | None:
        if port is not None:
            values = self.inputs.get(port, [])
        else:
            values = [value for port_values in self.inputs.values() for value in port_values]
        if values:
            return values[0]
        if required:
            raise ValueError(f"Missing input{f' on port {port}' if port else ''}.")
        return None

    def values_of_type(self, artifact_type: str) -> list[ArtifactValue]:
        return [
            value
            for values in self.inputs.values()
            for value in values
            if value.artifact_type == artifact_type or artifact_type == "*"
        ]


Executor = Callable[[ExecutionContext], dict[str, ArtifactValue]]


def _dataset(value: ArtifactValue | None) -> pd.DataFrame:
    if value is None:
        raise ValueError("Dataset input is required.")
    if isinstance(value.data, pd.DataFrame):
        return value.data.copy()
    if isinstance(value.data, list):
        return pd.DataFrame(value.data)
    if isinstance(value.data, Mapping):
        return pd.DataFrame(value.data)
    raise TypeError(f"Expected dataset, got {type(value.data).__name__}.")


def _json_value(value: ArtifactValue | None) -> Any:
    if value is None:
        return None
    if isinstance(value.data, (dict, list, str, int, float, bool)) or value.data is None:
        return value.data
    if isinstance(value.data, pd.DataFrame):
        return value.data.to_dict(orient="records")
    return str(value.data)


def _safe_resolve(base_dir: Path, raw: str | Path) -> Path:
    return _source_resolve_source_path(base_dir, raw)


def _normalise_separator(config: Mapping[str, Any]) -> str | None:
    return _source_normalise_separator(config)


def _csv_read_kwargs(config: Mapping[str, Any]) -> dict[str, Any]:
    return _source_csv_read_kwargs(config)


def _sheet_name(value: Any) -> Any:
    return _source_sheet_name(value)


def _apply_column_types(frame: pd.DataFrame, config: Mapping[str, Any]) -> pd.DataFrame:
    return _source_apply_column_types(frame, config)


def _read_dataset(path: Path, config: Mapping[str, Any]) -> pd.DataFrame:
    return _source_read_dataset_path(path, config)


def passthrough(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    value = ctx.first(required=False)
    if value is None:
        value = ArtifactValue("configuration", dict(ctx.config), "Configuration")
    outputs: dict[str, ArtifactValue] = {}
    for port in ctx.definition.output_ports:
        outputs[port.name] = ArtifactValue(
            port.artifact_type,
            value.data.copy() if isinstance(value.data, pd.DataFrame) else value.data,
            value.name or ctx.instance.name,
            value.mime_type,
            value.extension,
            dict(value.metadata),
        )
    return outputs


def data_source(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    """Load one source using the explicit 3.3 source contract."""

    config = dict(ctx.config)
    connected_file: str | Path | None = None
    incoming = ctx.first(required=False)
    if incoming and incoming.artifact_type == "file":
        connected_file = str(incoming.data)
    frame, source = _source_read_configured_source(
        config,
        base_dir=ctx.base_dir,
        project_dir=ctx.project_dir,
        connected_file=connected_file,
    )

    output_name = ctx.definition.output_ports[0].name if ctx.definition.output_ports else "dataset"
    return {
        output_name: ArtifactValue(
            "dataset",
            frame,
            str(config.get("name") or ctx.instance.name),
            "text/csv",
            ".csv",
            {
                "source": source,
                "source_mode": config.get("source_mode"),
                "format": config.get("format"),
                "header": bool(config.get("header", True)),
                "separator": config.get("separator"),
                "columns": [str(column) for column in frame.columns],
            },
        )
    }


def data_model(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    frame = _dataset(ctx.first("dataset" if "dataset" in ctx.inputs else None))
    roles = dict(ctx.config.get("roles", {}))
    declared_types = dict(ctx.config.get("types", {}))
    nullable = dict(ctx.config.get("nullable", {}))
    errors: list[str] = []
    for column, dtype in declared_types.items():
        if column not in frame.columns:
            errors.append(f"missing column: {column}")
            continue
        try:
            kind = str(dtype).casefold()
            if kind in {"number", "numeric", "float", "float64"}:
                frame[column] = pd.to_numeric(frame[column], errors="coerce")
            elif kind in {"integer", "int", "int64"}:
                frame[column] = pd.to_numeric(frame[column], errors="coerce").astype("Int64")
            elif kind in {"datetime", "date"}:
                frame[column] = pd.to_datetime(frame[column], errors="coerce")
            elif kind in {"boolean", "bool"}:
                frame[column] = frame[column].astype("boolean")
            elif kind in {"string", "text", "category"}:
                frame[column] = frame[column].astype("string")
        except Exception as exc:
            errors.append(f"{column}: {exc}")
    for column, allowed_null in nullable.items():
        if not allowed_null and column in frame.columns and frame[column].isna().any():
            errors.append(f"non-null column contains nulls: {column}")
    if errors and bool(ctx.config.get("strict", True)):
        raise ValueError("Data model validation failed: " + "; ".join(errors))
    schema = {
        "columns": [
            {
                "name": str(column),
                "dtype": str(frame[column].dtype),
                "nullable": bool(frame[column].isna().any()),
                "role": roles.get(str(column), "feature"),
            }
            for column in frame.columns
        ],
        "validation_errors": errors,
    }
    outputs: dict[str, ArtifactValue] = {}
    for port in ctx.definition.output_ports:
        if port.artifact_type == "data_schema":
            outputs[port.name] = ArtifactValue("data_schema", schema, "Data schema")
        else:
            outputs[port.name] = ArtifactValue("dataset", frame, ctx.instance.name, "text/csv", ".csv", {"schema": schema})
    return outputs


def column_mapping(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    frame = _dataset(ctx.first("dataset" if "dataset" in ctx.inputs else None))
    result, metadata = apply_column_mapping_frame(
        frame,
        ctx.config.get("mapping") or {},
        strict=bool(ctx.config.get("strict", True)),
    )
    return {
        ctx.definition.output_ports[0].name: ArtifactValue(
            "dataset",
            result,
            ctx.instance.name,
            "text/csv",
            ".csv",
            metadata,
        )
    }


def value_mapping(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    frame = _dataset(ctx.first("dataset" if "dataset" in ctx.inputs else None))
    result, metadata = apply_value_mapping_frame(
        frame,
        ctx.config.get("mappings") or {},
        strict=bool(ctx.config.get("strict", False)),
    )
    return {
        ctx.definition.output_ports[0].name: ArtifactValue(
            "dataset",
            result,
            ctx.instance.name,
            "text/csv",
            ".csv",
            metadata,
        )
    }



def filter_dataset(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    """Execute the canonical Condition Tree used by Tree, SQL and NL editors."""

    frame = _dataset(ctx.first("dataset" if "dataset" in ctx.inputs else None))
    raw_tree = ctx.config.get("condition_tree")
    if not isinstance(raw_tree, Mapping):
        raise ValueError("Filter 3.3 requires a canonical condition_tree configuration.")

    from survey_studio.condition_tree import ensure_tree, tree_to_mask, tree_to_natural, tree_to_sql

    tree = ensure_tree(dict(raw_tree))
    mask = tree_to_mask(frame, tree)
    result = frame.loc[mask].copy()
    metadata = {
        "filter": {
            "format": "raqb_condition_tree_v3",
            "condition_tree": tree,
            "where": tree_to_sql(tree),
            "natural_language": tree_to_natural(tree),
        },
        "input_record_count": int(len(frame)),
        "output_record_count": int(len(result)),
    }
    return {
        ctx.definition.output_ports[0].name: ArtifactValue(
            "dataset",
            result,
            ctx.instance.name,
            "text/csv",
            ".csv",
            metadata,
        )
    }

def transform_dataset(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    """Execute the canonical Data Transformation Studio pipeline."""

    frame = _dataset(ctx.first("dataset" if "dataset" in ctx.inputs else None))
    result, metadata = apply_transform_operations(
        frame,
        ctx.config.get("operations", []),
        strict=bool(ctx.config.get("strict", True)),
        on_error=str(ctx.config.get("on_error") or "stop"),
        reset_index=bool(ctx.config.get("reset_index", True)),
    )
    return {
        ctx.definition.output_ports[0].name: ArtifactValue(
            "dataset",
            result,
            ctx.instance.name,
            "text/csv",
            ".csv",
            {"transformation": metadata},
        )
    }


def aggregate_dataset(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    frame = _dataset(ctx.first("dataset" if "dataset" in ctx.inputs else None))
    groups = [str(value) for value in ctx.config.get("group_by", []) if str(value) in frame.columns]
    aggregations = dict(ctx.config.get("aggregations", {}))
    if not aggregations:
        if groups:
            result = frame.groupby(groups, dropna=False).size().reset_index(name=str(ctx.config.get("count_name") or "record_count"))
        else:
            result = pd.DataFrame({str(ctx.config.get("count_name") or "record_count"): [len(frame)]})
    else:
        missing = [column for column in aggregations if column not in frame.columns]
        if missing:
            raise ValueError(f"Aggregate columns do not exist: {', '.join(missing)}")
        result = frame.groupby(groups, dropna=False).agg(aggregations).reset_index() if groups else frame.agg(aggregations).to_frame().T
        if isinstance(result.columns, pd.MultiIndex):
            result.columns = ["__".join(str(part) for part in item if str(part)) for item in result.columns]

    aliases = {str(key): str(value) for key, value in dict(ctx.config.get("output_aliases") or {}).items() if str(value).strip()}
    rename: dict[str, str] = {key: value for key, value in aliases.items() if key in result.columns}
    for column, operation in aggregations.items():
        operations = [operation] if isinstance(operation, str) else list(operation or [])
        if len(operations) == 1:
            alias = aliases.get(f"{column}__{operations[0]}")
            if alias and str(column) in result.columns:
                rename[str(column)] = alias
    if rename:
        result = result.rename(columns=rename)
    return {
        ctx.definition.output_ports[0].name: ArtifactValue(
            "dataset",
            result,
            ctx.instance.name,
            "text/csv",
            ".csv",
            {"group_by": groups, "aggregations": aggregations, "output_aliases": rename},
        )
    }


def _join_label_tokens(value: str) -> set[str]:
    """Return comparable aliases for an editor/runtime dataset label."""

    raw = str(value or "").strip()
    if not raw:
        return set()
    variants = {raw, re.sub(r"\s*\[\d+\]\s*$", "", raw).strip()}
    for item in list(variants):
        if "←" in item:
            variants.add(item.split("←", 1)[1].strip())
        if "->" in item:
            variants.add(item.split("->", 1)[-1].strip())
        if item.startswith("preview:"):
            variants.add(item.split(":", 1)[1].strip())
    for item in list(variants):
        if "." in item:
            variants.add(item.rsplit(".", 1)[0].strip())
            variants.add(item.rsplit(".", 1)[1].strip())
        if ":" in item:
            variants.add(item.split(":", 1)[-1].strip())
    return {item.casefold() for item in variants if item}


def _join_label_matches(requested: str, labels: set[str]) -> bool:
    requested_tokens = _join_label_tokens(requested)
    if not requested_tokens:
        return False
    label_tokens: set[str] = set()
    for label in labels:
        label_tokens.update(_join_label_tokens(label))
    return bool(requested_tokens & label_tokens)


def join_datasets(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    """Join 2..N datasets with an explicit user-friendly step plan."""

    entries: list[tuple[pd.DataFrame, set[str]]] = []
    for port_name, values in ctx.inputs.items():
        artifacts = list(ctx.input_artifacts.get(port_name, []))
        for index, value in enumerate(values):
            if value.artifact_type != "dataset":
                continue
            labels = {str(index), str(port_name), str(value.name or "")}
            labels.update(
                str(value.metadata.get(key) or "")
                for key in (
                    "connection_source_id",
                    "connection_source_name",
                    "connection_source_instance_id",
                    "connection_source_project_id",
                    "connection_source_public_output_id",
                    "connection_source_port",
                    "connection_target_port",
                    "connection_label",
                )
            )
            if index < len(artifacts):
                artifact = artifacts[index]
                source_instance = ctx.project.instances.get(str(artifact.instance_id))
                labels.update(
                    {
                        str(artifact.instance_id),
                        str(source_instance.name if source_instance else ""),
                        str(artifact.name or ""),
                        f"{artifact.instance_id}.{artifact.output_port}",
                        str(artifact.output_port or ""),
                        str(artifact.artifact_id),
                    }
                )
            entries.append((_dataset(value), {label for label in labels if label}))
    if len(entries) < 2:
        raise ValueError("Join requires at least two dataset inputs.")

    requested_left = str(ctx.config.get("left_dataset") or "").strip()
    if not requested_left:
        raise ValueError("JOIN requires an explicit left_dataset selected in the dedicated editor.")
    left_index = next(
        (
            index
            for index, (_frame, labels) in enumerate(entries)
            if _join_label_matches(requested_left, labels)
        ),
        None,
    )
    if left_index is None:
        raise ValueError(f"JOIN left_dataset is not connected: {requested_left}")
    result = entries[left_index][0]
    used = {left_index}
    steps = [item for item in list(ctx.config.get("join_steps") or []) if isinstance(item, Mapping)]
    if not steps:
        raise ValueError("JOIN 3.3 requires an explicit join_steps plan created by the dedicated JOIN editor.")

    lineage: list[dict[str, Any]] = []
    for step_index, step in enumerate(steps, start=1):
        requested = str(step.get("right_dataset") or "").strip()
        right_index = next(
            (
                index
                for index, (_frame, labels) in enumerate(entries)
                if index not in used and requested and _join_label_matches(requested, labels)
            ),
            None,
        )
        if right_index is None:
            raise ValueError(f"JOIN step {step_index} references a dataset that is not connected: {requested}")
        used.add(right_index)
        right = entries[right_index][0]
        how = str(step.get("how") or "left").casefold()
        if how not in {"left", "inner", "right", "outer", "cross"}:
            raise ValueError(f"Unsupported JOIN type at step {step_index}: {how}")
        suffixes_raw = list(step.get("suffixes") or ["_left", "_right"])
        suffixes = tuple(str(value) for value in (suffixes_raw + ["_right"])[:2])
        kwargs: dict[str, Any] = {"how": how, "suffixes": suffixes}
        if how != "cross":
            if step.get("on"):
                kwargs["on"] = step.get("on")
            else:
                kwargs["left_on"] = step.get("left_on")
                kwargs["right_on"] = step.get("right_on")
            if not kwargs.get("on") and not (kwargs.get("left_on") and kwargs.get("right_on")):
                raise ValueError(f"JOIN step {step_index} requires an explicit key configuration.")
        relationship = str(step.get("relationship") or "many_to_many")
        if relationship != "many_to_many" and how != "cross":
            kwargs["validate"] = relationship
        before = len(result)
        result = result.merge(right, **kwargs)
        if bool(step.get("drop_right_keys", False)) and kwargs.get("right_on") and kwargs.get("right_on") != kwargs.get("left_on"):
            right_key = str(kwargs["right_on"])
            candidates = [right_key, f"{right_key}{suffixes[1]}"]
            result = result.drop(columns=[column for column in candidates if column in result.columns], errors="ignore")
        lineage.append(
            {
                "step": step_index,
                "right_dataset": requested or sorted(entries[right_index][1])[0],
                "how": how,
                "keys": kwargs.get("on") or [kwargs.get("left_on"), kwargs.get("right_on")],
                "left_rows": before,
                "right_rows": len(right),
                "result_rows": len(result),
                "drop_right_keys": bool(step.get("drop_right_keys", False)),
            }
        )

    if len(used) < len(entries):
        raise ValueError("Join plan does not consume every connected dataset. Add a step for each remaining input.")
    return {
        ctx.definition.output_ports[0].name: ArtifactValue(
            "dataset",
            result,
            ctx.instance.name,
            "text/csv",
            ".csv",
            {
                "left_dataset": requested_left,
                "join_steps": lineage,
            },
        )
    }


def _canonical_form_schema(raw_schema: Mapping[str, Any], *, instance: BlockInstance | None = None) -> dict[str, Any]:
    """Validate the one native section/field representation used in 3.3."""

    schema = FormSchemaDocument.model_validate(dict(raw_schema or {})).model_dump(mode="python")
    if not schema.get("schema_id") and instance is not None:
        schema["schema_id"] = instance.instance_id
    if not schema.get("name") and instance is not None:
        schema["name"] = instance.name
    return FormSchemaDocument.model_validate(schema).model_dump(mode="python")

def form_schema(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    raw = ctx.config.get("form_schema")
    if not isinstance(raw, Mapping):
        raise ValueError("Form schema 3.3 requires a form_schema object.")
    schema = _canonical_form_schema(raw, instance=ctx.instance)
    if not schema.get("description"):
        schema["description"] = ctx.definition.description
    schema["version"] = int(ctx.instance.resolved_version or ctx.instance.definition_version or schema.get("version") or 1)
    return {ctx.definition.output_ports[0].name: ArtifactValue("form_schema", schema, schema.get("name", ctx.instance.name))}

def form_rules(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    schema = dict(_json_value(ctx.first("form_schema" if "form_schema" in ctx.inputs else None)) or {})
    rules = list(ctx.config.get("rules", []))
    field_ids = {
        str(field.get("field_id"))
        for section in schema.get("sections", [])
        for field in section.get("fields", [])
        if isinstance(field, Mapping)
    }
    errors: list[str] = []
    for index, rule in enumerate(rules):
        if not isinstance(rule, Mapping):
            errors.append(f"rule {index + 1} is not an object")
            continue
        field = str(rule.get("source_field") or "")
        if field and field not in field_ids:
            errors.append(f"rule {index + 1} references unknown field {field}")
    if errors:
        raise ValueError("Form rule validation failed: " + "; ".join(errors))
    definition = {"schema": schema, "rules": rules, "validated": True, "metadata": dict(ctx.config.get("metadata", {}))}
    return {ctx.definition.output_ports[0].name: ArtifactValue("validated_form_definition", definition, ctx.instance.name)}


def _html_form(schema: Mapping[str, Any], publication_id: str, title: str) -> str:
    import html

    fields: list[str] = []
    for section in schema.get("sections", []):
        section_title = html.escape(str(section.get("title") or ""))
        if section_title:
            fields.append(f"<fieldset><legend>{section_title}</legend>")
        for field_spec in section.get("fields", []):
            field_id = html.escape(str(field_spec.get("field_id") or "field"))
            label = html.escape(str(field_spec.get("label") or field_id))
            required = " required" if field_spec.get("required") else ""
            field_type = str(field_spec.get("field_type") or "text").casefold()
            options = field_spec.get("options", [])
            fields.append(f'<label for="{field_id}">{label}</label>')
            if field_type in {"select", "single_choice", "radio"}:
                opts = "".join(f'<option value="{html.escape(str(v))}">{html.escape(str(v))}</option>' for v in options)
                fields.append(f'<select id="{field_id}" name="{field_id}"{required}>{opts}</select>')
            elif field_type in {"multiselect", "multiple_choice", "checkboxes"}:
                for option in options:
                    escaped = html.escape(str(option))
                    fields.append(f'<label><input type="checkbox" name="{field_id}" value="{escaped}"> {escaped}</label>')
            elif field_type in {"textarea", "long_text"}:
                fields.append(f'<textarea id="{field_id}" name="{field_id}"{required}></textarea>')
            else:
                input_type = "number" if field_type in {"number", "integer", "float", "rating"} else "text"
                fields.append(f'<input type="{input_type}" id="{field_id}" name="{field_id}"{required}>')
        if section_title:
            fields.append("</fieldset>")
    return f"""<!doctype html><html lang="pl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title><style>body{{font-family:system-ui;max-width:760px;margin:2rem auto;padding:0 1rem}}label{{display:block;margin:.8rem 0 .25rem}}input,select,textarea{{width:100%;padding:.6rem}}fieldset{{margin:1rem 0;border:1px solid #ccd5df}}button{{margin-top:1rem;padding:.7rem 1rem}}</style></head><body><h1>{html.escape(title)}</h1><form data-publication-id="{html.escape(publication_id)}">{''.join(fields)}<button type="submit">Wyślij</button></form><p><small>Publication {html.escape(publication_id)}. This static preview contains no token or secret.</small></p></body></html>"""


def form_publisher(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    value = ctx.first("form" if "form" in ctx.inputs else None)
    definition = dict(_json_value(value) or {})
    schema = _canonical_form_schema(dict(definition.get("schema") or {}))
    publication_id = "pub_" + secrets.token_hex(8)
    html_text = _html_form(schema, publication_id, str(schema.get("name") or ctx.instance.name))
    published_at = utc_now()
    expires_after_days = max(0, int(ctx.config.get("expires_after_days") or 0))
    expires_at = ""
    if expires_after_days:
        from datetime import UTC, datetime, timedelta

        expires_at = (datetime.now(UTC) + timedelta(days=expires_after_days)).isoformat()
    base_url = str(ctx.config.get("base_url") or "").rstrip("/")
    publication = {
        "publication_id": publication_id,
        "project_id": ctx.project.project_id,
        "publisher_instance_id": ctx.instance.instance_id,
        "publisher_instance_name": ctx.instance.name,
        "schema": schema,
        "rules": definition.get("rules", []),
        "version": int(ctx.instance.resolved_version or ctx.instance.definition_version or 1),
        "status": "PUBLISHED",
        "published_at": published_at,
        "expires_at": expires_at,
        "url": f"{base_url}/forms/{publication_id}" if base_url else f"ankieterm://project/{ctx.project.project_id}/forms/{publication_id}",
        "token_mode": str(ctx.config.get("token_mode") or "optional"),
        "allow_anonymous": bool(ctx.config.get("allow_anonymous", True)),
        "single_response": bool(ctx.config.get("single_response", True)),
        "success_message": str(ctx.config.get("success_message") or "Dziękujemy za odpowiedź."),
        "response_store": f"forms/{publication_id}/responses",
        "interactive_in_app": True,
        "html": html_text,
    }
    recipients_value = ctx.first("recipients", required=False)
    if recipients_value is not None:
        recipients = _dataset(recipients_value)
        publication["recipient_count"] = int(len(recipients))
        publication["recipient_columns"] = [str(column) for column in recipients.columns]

    # Persist the exact publication contract immediately.  The response store
    # is therefore able to render the form while the execution is paused, even
    # before the first answer exists and even if the publisher later creates a
    # newer publication artifact.
    FormResponseStore(ctx.project_dir).save_publication(publication)
    outputs: dict[str, ArtifactValue] = {}
    for port in ctx.definition.output_ports:
        if port.artifact_type in {"form_publication", "configuration"}:
            outputs[port.name] = ArtifactValue(port.artifact_type, publication, ctx.instance.name)
        elif port.artifact_type in {"file", "form_html"}:
            outputs[port.name] = ArtifactValue(port.artifact_type, html_text, ctx.instance.name, "text/html", ".html")
    return outputs


def _configured_or_demo_responses(ctx: ExecutionContext, publication: Mapping[str, Any]) -> list[dict[str, Any]]:
    responses = [dict(item) for item in list(ctx.config.get("responses", [])) if isinstance(item, Mapping)]
    if responses or not bool(ctx.config.get("generate_demo_responses", False)):
        return responses
    schema = publication.get("schema", {}) if isinstance(publication.get("schema"), Mapping) else {}
    count = max(1, int(ctx.config.get("demo_response_count", 12)))
    generated: list[dict[str, Any]] = []
    for index in range(count):
        answers: dict[str, Any] = {}
        for section in schema.get("sections", []):
            if not isinstance(section, Mapping):
                continue
            for field in section.get("fields", []):
                if not isinstance(field, Mapping):
                    continue
                field_id = str(field.get("field_id") or "field")
                options = field.get("options", [])
                if options:
                    answers[field_id] = options[index % len(options)]
                elif str(field.get("field_type") or "").casefold() in {"number", "rating", "integer"}:
                    answers[field_id] = (index % 5) + 1
                else:
                    answers[field_id] = f"Demo {index + 1}"
        generated.append(
            {
                "response_id": f"response_{index + 1:04d}",
                "answers": answers,
                "status": "COMPLETED",
                "is_test": True,
                "metadata": {"source": "generated_demo"},
            }
        )
    return generated


def _deduplicate_responses(responses: list[dict[str, Any]], *, by_token: bool) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for index, item in enumerate(responses):
        response = dict(item)
        response_id = str(response.get("response_id") or response.get("id") or f"response_{index + 1}")
        response["response_id"] = response_id
        identity: tuple[str, str]
        token = str(response.get("token") or "").strip()
        if by_token and token:
            identity = ("token", token)
        else:
            identity = ("response_id", response_id)
        if identity in seen:
            continue
        seen.add(identity)
        output.append(response)
    return output


def response_collector(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    publication = dict(_json_value(ctx.first("form_publication" if "form_publication" in ctx.inputs else None)) or {})
    publication_id = str(publication.get("publication_id") or "").strip()
    if not publication_id:
        raise ValueError("Response Collector requires a valid published form with publication_id.")

    owner_project_id = str(publication.get("project_id") or ctx.project.project_id).strip()
    owner_project_dir = (
        ctx.project_dir
        if owner_project_id == ctx.project.project_id
        else ctx.project_dir.parent / safe_slug(owner_project_id, fallback="project")
    )
    all_submitted = FormResponseStore(owner_project_dir).collector_payloads(publication_id)
    include_test_responses = bool(ctx.config.get("include_test_responses", False))
    test_submitted = [
        item for item in all_submitted if isinstance(item, Mapping) and bool(item.get("is_test", False))
    ]
    submitted = [
        item
        for item in all_submitted
        if isinstance(item, Mapping) and (include_test_responses or not bool(item.get("is_test", False)))
    ]
    mode = str(ctx.config.get("collection_mode") or "submitted_preferred").casefold()
    wait_for_submitted = bool(ctx.config.get("wait_for_submitted_responses", True))
    minimum_submitted = max(1, int(ctx.config.get("minimum_submitted_responses") or 1))
    require_new_submission = bool(ctx.config.get("require_new_submission", False))
    latest_submitted_only = bool(ctx.config.get("use_latest_submitted_response_only", False))

    def response_id(item: Mapping[str, Any], index: int) -> str:
        return str(item.get("response_id") or item.get("id") or f"response_{index + 1}")

    submitted_ids = [response_id(item, index) for index, item in enumerate(submitted) if isinstance(item, Mapping)]
    resumed_waiting_execution_id = str(ctx.execution.resumed_from_execution_id or "").strip()
    acknowledged_response_id = str(ctx.execution.submitted_response_id or "").strip()

    # A response submitted by the live Streamlit form is bound to the exact
    # WAITING execution that displayed it.  This explicit acknowledgement is
    # important when a previous collector artifact already contains the same
    # response id (for example after a duplicated callback, a manual retry or a
    # fast concurrent refresh on Windows).  In that situation the ordinary
    # "new since the last artifact" comparison would incorrectly send the
    # collector back to WAITING even though the user has just supplied the
    # requested input.
    resume_bound_submitted = [
        item
        for index, item in enumerate(submitted)
        if isinstance(item, Mapping)
        and (
            (
                resumed_waiting_execution_id
                and str((item.get("metadata") or {}).get("waiting_execution_id") or "").strip()
                == resumed_waiting_execution_id
            )
            or (
                acknowledged_response_id
                and response_id(item, index) == acknowledged_response_id
            )
        )
    ]
    previously_selected_ids: set[str] = set()
    if ctx.artifact_repository is not None:
        response_port = next(
            (port.name for port in ctx.definition.output_ports if port.artifact_type == "responses"),
            None,
        )
        previous = (
            ctx.artifact_repository.latest_for_port(
                ctx.project.project_id,
                ctx.instance.instance_id,
                response_port,
            )
            if response_port
            else None
        )
        if previous is not None:
            previously_selected_ids = {
                str(item)
                for item in list(previous.metadata.get("selected_response_ids") or [])
                if str(item).strip()
            }
    new_submitted = [
        item
        for index, item in enumerate(submitted)
        if isinstance(item, Mapping) and response_id(item, index) not in previously_selected_ids
    ]
    # Preserve order while combining the exact response bound to this resume
    # with any other genuinely new submissions.
    eligible_new: list[dict[str, Any]] = []
    eligible_ids: set[str] = set()
    for index, item in enumerate([*resume_bound_submitted, *new_submitted]):
        if not isinstance(item, Mapping):
            continue
        item_id = response_id(item, index)
        if item_id in eligible_ids:
            continue
        eligible_ids.add(item_id)
        eligible_new.append(dict(item))

    gate_candidates = eligible_new if require_new_submission else submitted

    # The interactive gate counts real persisted form submissions by default.
    # Imported test responses stay in the same auditable response database but
    # can unlock the gate only after the project author explicitly enables
    # ``include_test_responses`` in the collector instance.  Configured fixtures
    # and generated demo rows still never bypass a live gate.
    if wait_for_submitted and len(gate_candidates) < minimum_submitted:
        schema = publication.get("schema") if isinstance(publication.get("schema"), Mapping) else {}
        title = str(schema.get("name") or publication.get("publisher_instance_name") or ctx.instance.name)
        raise InteractiveInputRequired(
            (
                f"The form '{title}' is published and requires at least {minimum_submitted} "
                f"submitted response(s); {len(gate_candidates)} eligible response(s) are currently available."
            ),
            code="FORM_RESPONSE_REQUIRED",
            details={
                "interaction_type": "form_response",
                "action": "open_published_form",
                "publication_id": publication_id,
                "publication_project_id": owner_project_id,
                "publication_url": str(publication.get("url") or ""),
                "publisher_instance_id": str(publication.get("publisher_instance_id") or ""),
                "collector_instance_id": ctx.instance.instance_id,
                "form_title": title,
                "collection_mode": mode,
                "minimum_submitted_responses": minimum_submitted,
                "submitted_response_count": len(submitted),
                "all_persisted_response_count": len(all_submitted),
                "test_response_count": len(test_submitted),
                "include_test_responses": include_test_responses,
                "eligible_submitted_response_count": len(gate_candidates),
                "new_submitted_response_count": len(new_submitted),
                "require_new_submission": require_new_submission,
                "previously_selected_response_ids": sorted(previously_selected_ids),
                # Persist the fillable publication contract with the WAITING
                # execution.  The UI can therefore render the required form even
                # when artifact discovery is delayed, an artifact belongs to a
                # different project, or a filesystem/index refresh has not yet
                # completed.  The potentially large standalone HTML is omitted;
                # the canonical schema and publication settings are retained.
                "publication_snapshot": _json_safe(
                    {str(key): value for key, value in publication.items() if str(key) != "html"}
                ),
            },
        )

    configured = _configured_or_demo_responses(ctx, publication)
    selected_submitted = eligible_new if require_new_submission else submitted
    if latest_submitted_only and selected_submitted:
        selected_submitted = selected_submitted[-1:]

    if mode == "submitted_only":
        responses = selected_submitted
    elif mode == "configured_only":
        responses = configured
    elif mode == "merge":
        responses = [*selected_submitted, *configured]
    else:
        responses = selected_submitted or configured
    responses = _deduplicate_responses(responses, by_token=bool(ctx.config.get("deduplicate_by_token", True)))
    selected_response_ids = [
        response_id(item, index)
        for index, item in enumerate(responses)
        if isinstance(item, Mapping)
    ]

    statuses = [
        {
            "response_id": str(item.get("response_id") or item.get("id") or f"response_{index + 1}"),
            "status": str(item.get("status") or "COMPLETED"),
            "submitted_at": str(item.get("submitted_at") or ""),
            "source": str((item.get("metadata") or {}).get("source") or ("published_form" if item in submitted else "configured")),
        }
        for index, item in enumerate(responses)
        if isinstance(item, Mapping)
    ]
    outputs: dict[str, ArtifactValue] = {}
    metadata = {
        "publication_id": publication_id,
        "publication_project_id": owner_project_id,
        "collection_mode": mode,
        "interactive_gate": wait_for_submitted,
        "minimum_submitted_responses": minimum_submitted,
        "require_new_submission": require_new_submission,
        "use_latest_submitted_response_only": latest_submitted_only,
        "submitted_response_count": len(submitted),
        "all_persisted_response_count": len(all_submitted),
        "test_response_count": len(test_submitted),
        "include_test_responses": include_test_responses,
        "new_submitted_response_count": len(new_submitted),
        "resume_bound_response_count": len(resume_bound_submitted),
        "resumed_from_execution_id": resumed_waiting_execution_id,
        "acknowledged_response_id": acknowledged_response_id,
        "configured_response_count": len(configured),
        "selected_response_count": len(responses),
        "submitted_response_ids": submitted_ids,
        "selected_response_ids": selected_response_ids,
    }
    for port in ctx.definition.output_ports:
        if port.artifact_type == "responses":
            outputs[port.name] = ArtifactValue("responses", responses, "Responses", metadata=metadata)
        elif port.artifact_type in {"response_statuses", "status"}:
            outputs[port.name] = ArtifactValue(port.artifact_type, statuses, "Response statuses", metadata=metadata)
    return outputs

def response_adapter(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    raw = _json_value(ctx.first("responses" if "responses" in ctx.inputs else None)) or []
    if not isinstance(raw, list):
        raise ValueError("Response adapter requires a responses list.")
    include_metadata = bool(ctx.config.get("include_metadata", False))
    flatten_answers = bool(ctx.config.get("flatten_answers", True))
    prefix = str(ctx.config.get("column_prefix") or "")
    rows: list[dict[str, Any]] = []
    for index, response in enumerate(raw):
        if not isinstance(response, Mapping):
            continue
        row = {str(key): value for key, value in response.items() if key not in {"answers", "metadata"}}
        answers = response.get("answers", {})
        if flatten_answers and isinstance(answers, Mapping):
            row.update({f"{prefix}{key}": value for key, value in answers.items()})
        else:
            row["answers"] = dict(answers) if isinstance(answers, Mapping) else answers
        metadata = response.get("metadata", {})
        if include_metadata and isinstance(metadata, Mapping):
            row.update({f"metadata__{key}": value for key, value in metadata.items()})
        row.setdefault("response_id", f"response_{index + 1:04d}")
        rows.append(row)
    frame = pd.DataFrame(rows)
    return {ctx.definition.output_ports[0].name: ArtifactValue("dataset", frame, "Response dataset", "text/csv", ".csv")}


def preliminary_assessment(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    """Create a transparent first assessment from a dataset and a versioned rubric.

    The score is deterministic and evidence-bound.  The payload explicitly
    requires human review by default and is therefore safe to show immediately
    after a form submission without pretending to be a final grade.
    """

    dataset_value = next(
        (value for value in ctx.values_of_type("dataset") if isinstance(value.data, pd.DataFrame)),
        None,
    )
    frame = _dataset(dataset_value)
    assessment_frame, payload = evaluate_preliminary_assessment(frame, ctx.config)
    feedback = feedback_markdown(payload)
    metadata = {
        "assessment_type": "PRELIMINARY",
        "assessment_count": int(payload.get("assessment_count") or 0),
        "publish_to_respondent": bool(payload.get("publish_to_respondent", True)),
        "human_review_required": bool(payload.get("human_review_required", True)),
        "rubric_version": str(payload.get("rubric_version") or "1"),
        "subject_id_column": str(ctx.config.get("subject_id_column") or "response_id"),
    }
    outputs: dict[str, ArtifactValue] = {}
    for port in ctx.definition.output_ports:
        if port.artifact_type == "preliminary_assessment":
            outputs[port.name] = ArtifactValue(
                "preliminary_assessment",
                payload,
                str(payload.get("title") or ctx.instance.name),
                "application/json",
                ".json",
                metadata,
            )
        elif port.artifact_type == "dataset":
            outputs[port.name] = ArtifactValue(
                "dataset",
                assessment_frame,
                f"{payload.get('title') or ctx.instance.name} — dataset",
                "text/csv",
                ".csv",
                metadata,
            )
        elif port.artifact_type == "text":
            outputs[port.name] = ArtifactValue(
                "text",
                {
                    "title": str(payload.get("title") or ctx.instance.name),
                    "content": feedback,
                    "assessment_type": "PRELIMINARY",
                    "assessment_count": int(payload.get("assessment_count") or 0),
                },
                f"{payload.get('title') or ctx.instance.name} — feedback",
                "application/json",
                ".json",
                metadata,
            )
    return outputs

def grouping(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    """Group arbitrary records using the complete Record Grouping Studio contract."""

    dataset_value = next((value for value in ctx.values_of_type("dataset")), None)
    frame = _dataset(dataset_value)
    model_input = next((value for value in ctx.values_of_type("model")), None)
    features = resolve_grouping_features(frame, ctx.config)
    if not features:
        raise ValueError("Grouping requires at least one feature column.")

    algorithm = str(ctx.config.get("algorithm") or "kmeans").casefold()
    engine = algorithm
    search_results: list[dict[str, Any]] = []
    quality: dict[str, Any] = {}
    evaluation_metrics = [
        str(value)
        for value in ctx.config.get(
            "evaluation_metrics",
            ("silhouette", "calinski_harabasz", "davies_bouldin"),
        )
    ]
    evaluation_distance = str(
        ctx.config.get("evaluation_distance_metric")
        or ctx.config.get("distance_metric")
        or "euclidean"
    )

    if model_input and isinstance(model_input.data, Mapping) and model_input.data.get("encoder"):
        model = dict(model_input.data)
        encoder_payload = dict(model.get("encoder") or {})
        if str(encoder_payload.get("format") or "").startswith("ankieterm.grouping.encoder"):
            prepared = transform_grouping_encoder(frame, encoder_payload)
            labels = predict_grouping_labels(prepared.matrix, model)
        else:
            # Current 3.3.x KMeans artifacts used the matching encoder format.
            # Preserve existing project runs while all newly fitted models use
            # the dedicated grouping encoder.
            prepared = transform_with_encoder(frame, encoder_payload)
            centers = np.asarray(model.get("centers", []), dtype=float)
            if centers.ndim != 2 or prepared.matrix.shape[1] != centers.shape[1]:
                raise ValueError("Dataset and connected grouping model have incompatible feature dimensions.")
            try:
                from sklearn.metrics import pairwise_distances_argmin
            except Exception as exc:
                raise RuntimeError("Using a connected grouping model requires scikit-learn.") from exc
            labels = pairwise_distances_argmin(prepared.matrix, centers, metric="euclidean").astype(int)
        engine = str(model.get("engine") or model.get("algorithm") or "connected_model")
        connected_algorithm = str(
            model.get("algorithm")
            or model.get("estimator")
            or "connected_model"
        )
        quality = evaluate_grouping(
            prepared.matrix,
            np.asarray(labels).astype(int),
            metrics=evaluation_metrics,
            distance_metric=evaluation_distance,
            engine=engine,
            algorithm=connected_algorithm,
        )
        quality["evaluation_context"] = "connected_model_assignment_on_current_dataset"
    elif algorithm == "pycaret":
        try:
            from pycaret.clustering import assign_model, create_model, setup  # type: ignore

            setup_data = frame[features].copy()
            estimator_id = str(ctx.config.get("pycaret_estimator") or "kmeans")
            create_kwargs: dict[str, Any] = {"verbose": False}
            if estimator_id in {"kmeans", "sc", "hclust", "birch", "kmodes"}:
                create_kwargs["num_clusters"] = int(ctx.config.get("n_clusters", 3))
            with grouping_native_thread_scope(len(frame), ctx.config) as native_thread_limit:
                setup(
                    data=setup_data,
                    session_id=int(ctx.config.get("seed", 42)),
                    normalize=bool(ctx.config.get("scale", True)),
                    verbose=False,
                    html=False,
                )
                py_model = create_model(estimator_id, **create_kwargs)
                assigned = assign_model(py_model)
            if "Cluster" not in assigned.columns:
                raise RuntimeError("PyCaret did not return the Cluster column.")
            labels = assigned["Cluster"].astype(str).str.extract(r"(-?\d+)")[0].fillna("0").astype(int).to_numpy()
            prepared = fit_grouping_encoder(frame, features, ctx.config)
            groups = sorted(set(labels.tolist()))
            centers = np.vstack([prepared.matrix[labels == group].mean(axis=0) for group in groups if np.any(labels == group)])
            model = {
                "format": "ankieterm.grouping.model.v2",
                "engine": "pycaret",
                "algorithm": "pycaret",
                "pycaret_estimator": estimator_id,
                "pycaret_model_class": py_model.__class__.__name__,
                "encoder": prepared.encoder,
                "centers": centers.tolist(),
                "features": features,
                "predictable": bool(len(centers)),
                "distance_metric": "euclidean",
                "native_thread_limit": int(native_thread_limit),
                "native_thread_scope": "pycaret_fit_and_assign",
                "native_thread_controller": "threadpoolctl",
            }
            quality = evaluate_grouping(
                prepared.matrix,
                np.asarray(labels).astype(int),
                metrics=evaluation_metrics,
                distance_metric=evaluation_distance,
                engine="pycaret",
                algorithm=estimator_id,
            )
            quality["evaluation_context"] = "pycaret_assignment_on_current_dataset"
            engine = "pycaret"
        except Exception as exc:
            if not bool(ctx.config.get("fallback_to_kmeans", True)):
                raise RuntimeError(f"PyCaret grouping is unavailable: {exc}") from exc
            fallback_config = dict(ctx.config)
            fallback_config["algorithm"] = "kmeans"
            prepared = fit_grouping_encoder(frame, features, fallback_config)
            fitted = fit_grouping_model(prepared.matrix, fallback_config)
            labels = fitted.labels
            quality = fitted.quality
            search_results = fitted.search_results
            model = {
                "format": "ankieterm.grouping.model.v2",
                "engine": "kmeans_fallback",
                "algorithm": "kmeans",
                "requested_algorithm": "pycaret",
                "fallback_reason": str(exc),
                "encoder": prepared.encoder,
                "features": features,
                "distance_metric": "euclidean",
                **fitted.model,
            }
            engine = "kmeans_fallback"
    else:
        prepared = fit_grouping_encoder(frame, features, ctx.config)
        fitted = fit_grouping_model(prepared.matrix, ctx.config)
        labels = fitted.labels
        quality = fitted.quality
        search_results = fitted.search_results
        model = {
            "format": "ankieterm.grouping.model.v2",
            "engine": algorithm,
            "algorithm": algorithm,
            "encoder": prepared.encoder,
            "features": features,
            "distance_metric": str(ctx.config.get("distance_metric") or "euclidean"),
            "configuration": _json_safe(dict(ctx.config)),
            **fitted.model,
        }

    actual_algorithm = str(
        model.get("algorithm")
        or model.get("estimator")
        or algorithm
    )
    quality = normalise_grouping_quality(
        quality,
        engine=engine,
        algorithm=actual_algorithm,
    )
    quality.update(
        {
            "source_instance_id": str(ctx.instance.instance_id),
            "source_definition_id": str(ctx.definition.definition_id),
        }
    )
    model = dict(model)
    model.update(
        {
            "source_instance_id": str(ctx.instance.instance_id),
            "source_definition_id": str(ctx.definition.definition_id),
            "metric_contract_version": quality["metric_contract_version"],
            "evaluation_status": quality["evaluation_status"],
            "metrics": _json_safe(quality["metrics"]),
            "quality": _json_safe(quality),
        }
    )

    group_column = str(ctx.config.get("group_column") or "_group_id")
    result = frame.copy()
    result[group_column] = np.asarray(labels).astype(int)
    stats = grouping_statistics(frame, np.asarray(labels).astype(int), features)
    stats.update(
        {
            "engine": engine,
            "algorithm": actual_algorithm,
            "feature_columns": features,
            "record_count": len(frame),
            "group_column": group_column,
            "metric_contract_version": quality["metric_contract_version"],
            "evaluation_status": quality["evaluation_status"],
            "metrics": _json_safe(quality["metrics"]),
            "quality": _json_safe(quality),
            "cluster_search": _json_safe(search_results),
            "configuration": _json_safe(dict(ctx.config)),
        }
    )
    outputs: dict[str, ArtifactValue] = {}
    for port in ctx.definition.output_ports:
        if port.artifact_type in {"dataset", "grouped_dataset", "grouping_result"}:
            outputs[port.name] = ArtifactValue(
                port.artifact_type,
                result,
                "Grouped dataset",
                "text/csv",
                ".csv",
                {
                    "statistics": stats,
                    "grouping_quality": _json_safe(quality),
                    "quality": _json_safe(quality),
                    "metric_contract_version": quality["metric_contract_version"],
                    "evaluation_status": quality["evaluation_status"],
                    "metrics": _json_safe(quality["metrics"]),
                    "group_column": group_column,
                    "feature_columns": features,
                    "columns": [str(column) for column in result.columns],
                },
            )
        elif port.artifact_type == "model":
            outputs[port.name] = ArtifactValue(
                "model",
                model,
                "Grouping model",
                metadata={
                    "grouping_quality": _json_safe(quality),
                    "metric_contract_version": quality["metric_contract_version"],
                    "evaluation_status": quality["evaluation_status"],
                    "metrics": _json_safe(quality["metrics"]),
                    "source_instance_id": str(ctx.instance.instance_id),
                },
            )
        elif port.artifact_type in {"statistics", "text", "configuration"}:
            outputs[port.name] = ArtifactValue(
                port.artifact_type,
                stats,
                "Group statistics",
                metadata={
                    "grouping_quality": _json_safe(quality),
                    "metric_contract_version": quality["metric_contract_version"],
                    "evaluation_status": quality["evaluation_status"],
                    "metrics": _json_safe(quality["metrics"]),
                    "source_instance_id": str(ctx.instance.instance_id),
                },
            )
    return outputs


def matching(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    """Run all-pairs matching or rank candidates for selected client profiles."""

    candidate_value = ctx.first("candidates", required=False) or ctx.first("dataset", required=False)
    if candidate_value is None:
        candidate_value = next(
            (
                value
                for value in (
                    ctx.values_of_type("dataset")
                    + ctx.values_of_type("grouped_dataset")
                    + ctx.values_of_type("grouping_result")
                )
                if value is not None
            ),
            None,
        )
    frame = _dataset(candidate_value)
    config = dict(ctx.config)
    query_mode = str(config.get("query_mode") or "all_records").strip().casefold()
    features = [str(item) for item in config.get("feature_columns", []) if str(item) in frame.columns]
    if not features:
        excluded = {
            str(config.get("id_column") or ""),
            str(config.get("name_column") or ""),
            str(config.get("group_column") or "_group_id"),
        }
        features = [str(column) for column in frame.columns if str(column) not in excluded]
    if not features:
        raise ValueError("Matching requires at least one configured feature column.")

    common_kwargs = {
        "feature_columns": features,
        "strategy": str(config.get("strategy") or "similar"),
        "anchor_features": [str(value) for value in config.get("anchor_features", [])],
        "complementary_features": [str(value) for value in config.get("complementary_features", [])],
        "mixed_similarity_weight": float(config.get("mixed_similarity_weight", 0.65)),
        "group_column": config.get("group_column"),
        "same_group_only": bool(config.get("same_group_only", False)),
    }

    if query_mode == "all_records":
        result = rank_record_pairs(
            frame,
            id_column=config.get("id_column"),
            name_column=config.get("name_column"),
            top_n_per_record=int(config.get("top_n_per_record", 5)),
            max_records=int(config.get("max_records", 2000)),
            **common_kwargs,
        )
    else:
        query_id_column = str(config.get("query_id_column") or "").strip() or None
        query_name_column = str(config.get("query_name_column") or "").strip() or None
        queries: pd.DataFrame

        if query_mode == "selected_record":
            selected = str(config.get("selected_record_value") or "").strip()
            if not selected:
                raise ValueError("Selected-record matching requires a client record selected in the editor.")
            id_column = str(config.get("id_column") or "").strip()
            if id_column and id_column in frame.columns:
                mask = frame[id_column].fillna("").astype(str) == selected
                queries = frame.loc[mask].head(1).copy()
            else:
                try:
                    row_index = int(selected)
                except ValueError as exc:
                    raise ValueError(
                        "Without a candidate ID column, selected_record_value must be a numeric row index."
                    ) from exc
                queries = frame.iloc[[row_index]].copy() if 0 <= row_index < len(frame) else frame.iloc[0:0].copy()
            if queries.empty:
                raise ValueError(f"The selected client record was not found: {selected}")
            if not query_id_column:
                query_id_column = str(config.get("id_column") or "").strip() or None
            if not query_name_column:
                query_name_column = str(config.get("name_column") or "").strip() or None

        elif query_mode == "manual_profile":
            profile = dict(config.get("manual_profile") or {})
            missing = [feature for feature in features if feature not in profile]
            if missing:
                raise ValueError(
                    "The manual client profile is missing matching feature(s): " + ", ".join(missing)
                )
            profile["__client_id__"] = str(config.get("manual_profile_id") or "CLIENT")
            profile["__client_name__"] = str(config.get("manual_profile_name") or "Klient")
            queries = pd.DataFrame([profile])
            query_id_column = "__client_id__"
            query_name_column = "__client_name__"

        elif query_mode == "query_dataset":
            query_value = ctx.first("queries", required=False)
            if query_value is None:
                # A two-input test context may not carry semantic port names. In
                # that case, use the first dataset that is not the candidate object.
                query_value = next(
                    (
                        value
                        for values in ctx.inputs.values()
                        for value in values
                        if value is not candidate_value
                        and value.artifact_type in {"dataset", "grouped_dataset", "grouping_result"}
                    ),
                    None,
                )
            queries = _dataset(query_value)
            if queries.empty:
                raise ValueError("The client/query dataset contains no records.")
        else:
            raise ValueError(
                "Matching query_mode must be all_records, selected_record, manual_profile or query_dataset."
            )

        result = rank_queries_against_candidates(
            frame,
            queries,
            candidate_id_column=config.get("id_column"),
            candidate_name_column=config.get("name_column"),
            query_id_column=query_id_column,
            query_name_column=query_name_column,
            top_n_per_query=int(config.get("top_n_per_record", 5)),
            minimum_score=float(config.get("minimum_score", 0.0)),
            exclude_same_id=bool(config.get("exclude_self", True)),
            include_candidate_columns=[str(value) for value in config.get("carry_columns", [])],
            include_query_columns=features,
            max_candidates=int(config.get("max_records", 2000)),
            max_queries=int(config.get("max_queries", 1000)),
            **common_kwargs,
        )

    metadata = {
        "query_mode": query_mode,
        "strategy": str(config.get("strategy") or "similar"),
        "feature_columns": features,
        "candidate_count": int(len(frame)),
        "result_count": int(len(result)),
    }
    return {
        ctx.definition.output_ports[0].name: ArtifactValue(
            "matching_result",
            result,
            "Record matching",
            "text/csv",
            ".csv",
            metadata,
        )
    }




def _force_plotly_graph_dimensions(html_text: str, chart_height: int) -> str:
    """Write stable dimensions into every Plotly graph div.

    Plotly 6 may ignore ``default_height`` in the literal HTML tag and emit
    ``height:100%``. Persisting the explicit size in the div makes exported
    dashboards self-contained and avoids nested or zero-height viewers.
    """

    graph_div = re.compile(
        r'(<div\b(?=[^>]*\bclass=(?:"|\')plotly-graph-div(?:"|\'))[^>]*)(>)',
        flags=re.IGNORECASE,
    )
    style_attr = re.compile(
        r'\bstyle=(?P<quote>"|\')(?P<style>.*?)(?P=quote)',
        re.IGNORECASE,
    )
    target_style = f"height:{max(1, int(chart_height))}px; width:100%;"

    def replace(match: re.Match[str]) -> str:
        tag = match.group(1)
        style_match = style_attr.search(tag)
        if style_match:
            remaining: list[str] = []
            for declaration in style_match.group("style").split(";"):
                declaration = declaration.strip()
                if not declaration:
                    continue
                name = declaration.split(":", 1)[0].strip().casefold()
                if name in {"height", "width"}:
                    continue
                remaining.append(declaration)
            rendered = target_style
            if remaining:
                rendered += " " + "; ".join(remaining) + ";"
            quote = style_match.group("quote")
            tag = (
                tag[: style_match.start()]
                + f"style={quote}{rendered}{quote}"
                + tag[style_match.end() :]
            )
        else:
            tag += f' style="{target_style}"'
        return tag + match.group(2)

    return graph_div.sub(replace, html_text)

def chart(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    """Build an attractive multi-chart dashboard from one typed dataset.

    A manually configured primary chart is preserved.  When ``auto_recommend``
    is enabled, Ankieterm completes a sparse configuration with deterministic
    recommendations so a project does not end with a single uninformative
    figure.  The resulting artifact is self-contained HTML and can be opened
    directly from the project Reports and dashboards view.
    """

    import html as html_lib

    from survey_studio.charts import ChartService, style_plotly_traces
    from survey_studio.domain import ChartSpec

    frame = _dataset(ctx.first("dataset" if "dataset" in ctx.inputs else None))
    if frame.empty and len(frame.columns) == 0:
        raise ValueError("Chart requires a dataset with at least one column.")
    service = ChartService(ctx.project_dir)
    raw_specs = ctx.config.get("specs") or ctx.config.get("charts") or []
    if isinstance(raw_specs, Mapping):
        raw_specs = [raw_specs]
    raw_specs = [
        dict(item)
        for item in list(raw_specs or [])
        if isinstance(item, Mapping) and bool(item.get("enabled", True))
    ]
    primary = dict(ctx.config.get("spec") or {})
    if not raw_specs and primary:
        raw_specs = [primary]

    minimum = max(1, int(ctx.config.get("minimum_chart_count") or 4))
    maximum = max(minimum, min(12, int(ctx.config.get("maximum_chart_count") or 6)))
    auto_recommend = bool(ctx.config.get("auto_recommend", True))

    def signature(raw: Mapping[str, Any]) -> tuple[str, ...]:
        return (
            str(raw.get("chart_type") or "bar"),
            str(raw.get("x") or ""),
            str(raw.get("y") or ""),
            str(raw.get("color") or ""),
            str(raw.get("aggregation") or "count"),
        )

    seen = {signature(item) for item in raw_specs}
    recommendation_count = 0
    if auto_recommend and len(raw_specs) < minimum:
        for recommendation in service.recommend(
            frame,
            max_charts=maximum,
            column_labels=ctx.config.get("column_labels"),
        ):
            payload = recommendation.model_dump(mode="json")
            key = signature(payload)
            if key in seen:
                continue
            seen.add(key)
            raw_specs.append(payload)
            recommendation_count += 1
            if len(raw_specs) >= maximum:
                break
    if not raw_specs:
        raw_specs = [
            {
                "title": ctx.instance.name,
                "chart_type": "bar",
                "x": str(frame.columns[0]),
                "aggregation": "count",
            }
        ]
    raw_specs = raw_specs[:maximum]

    style = str(ctx.config.get("visual_style") or "vibrant").casefold()
    palettes = {
        "vibrant": ["#2563EB", "#0D9488", "#F59E0B", "#E11D48", "#7C3AED", "#16A34A", "#EA580C", "#0891B2"],
        "professional": ["#1D4ED8", "#0F766E", "#475569", "#B45309", "#6D28D9", "#BE123C"],
        "minimal": ["#334155", "#64748B", "#94A3B8", "#0F766E", "#1D4ED8"],
        "ocean": ["#0077B6", "#00B4D8", "#48CAE4", "#0096C7", "#5E60CE", "#64DFDF", "#023E8A", "#4EA8DE"],
        "sunset": ["#FF6B6B", "#F9844A", "#F9C74F", "#F3722C", "#B5179E", "#7209B7", "#43AA8B", "#577590"],
        "pastel": ["#6C8AE4", "#53B5A5", "#F0A36A", "#D978A4", "#9B7EDE", "#7DBE72", "#E6C85C", "#5AA9D6"],
        "forest": ["#166534", "#16A34A", "#65A30D", "#0F766E", "#84CC16", "#15803D", "#22C55E", "#14B8A6"],
        "dark": ["#60A5FA", "#2DD4BF", "#FBBF24", "#FB7185", "#A78BFA", "#4ADE80"],
    }
    palette = palettes.get(style, palettes["vibrant"])
    dark = style == "dark"
    chart_height = max(320, min(1000, int(ctx.config.get("chart_height") or 520)))
    paper = "#111827" if dark else "#FFFFFF"
    plot = "#172033" if dark else "#F8FAFC"
    text_color = "#F8FAFC" if dark else "#172033"
    grid_color = "#334155" if dark else "#E2E8F0"

    specs: list[ChartSpec] = []
    figures: list[Any] = []
    fragments: list[str] = []
    skipped_specs: list[dict[str, Any]] = []
    for raw_index, raw in enumerate(raw_specs, start=1):
        raw = dict(raw)
        raw.setdefault("title", ctx.instance.name if len(raw_specs) == 1 else f"{ctx.instance.name} {raw_index}")
        chart_type = str(raw.get("chart_type") or "bar")
        if not raw.get("x") and chart_type not in {"heatmap"}:
            categorical = [str(c) for c in frame.columns if not pd.api.types.is_numeric_dtype(frame[c])]
            raw["x"] = categorical[0] if categorical else str(frame.columns[0])
        raw.setdefault("chart_type", "bar")
        raw.setdefault("aggregation", "count")
        try:
            spec = ChartSpec.model_validate(raw)
            figure = service.build(frame, spec, column_labels=ctx.config.get("column_labels"))
            style_plotly_traces(figure, palette, dark=dark)
        except Exception as exc:
            # Reusable chart dashboards may contain optional views for columns
            # that are absent in a particular execution (for example an age
            # band that the current live form did not ask for).  One optional
            # visualization must not destroy every valid chart and the report.
            skipped_specs.append(
                {
                    "title": str(raw.get("title") or f"Chart {raw_index}"),
                    "reason": f"{exc.__class__.__name__}: {exc}",
                    "spec": _json_safe(raw),
                }
            )
            continue
        figure.update_layout(
            template="plotly_dark" if dark else "plotly_white",
            autosize=True,
            height=chart_height,
            margin={"l": 48, "r": 28, "t": 76, "b": 112},
            colorway=palette,
            paper_bgcolor=paper,
            plot_bgcolor=plot,
            font={"color": text_color},
            legend_bgcolor="rgba(17,24,39,.92)" if dark else "rgba(255,255,255,.92)",
            legend_bordercolor="#475569" if dark else "#D8E1EC",
            legend_font_color=text_color,
            legend_title_font_color=text_color,
            hoverlabel={"bgcolor": text_color, "font": {"color": paper}},
        )
        figure.update_xaxes(gridcolor=grid_color, tickfont={"color": text_color}, title_font={"color": text_color})
        figure.update_yaxes(gridcolor=grid_color, tickfont={"color": text_color}, title_font={"color": text_color})
        display_index = len(specs) + 1
        specs.append(spec)
        figures.append(figure)
        fragment = figure.to_html(
            full_html=False,
            include_plotlyjs="inline" if display_index == 1 else False,
            default_width="100%",
            default_height=f"{chart_height}px",
            config={"responsive": True, "displaylogo": False},
        )
        fragments.append(
            '<section class="ankieterm-chart-card">'
            f'<div class="chart-number">{display_index:02d}</div>'
            f'<h2>{html_lib.escape(spec.title)}</h2>'
            f'{fragment}'
            + (f'<p>{html_lib.escape(spec.explanation)}</p>' if spec.explanation else "")
            + '</section>'
        )

    if not specs:
        # Every configured chart may be incompatible with a new input schema.
        # Always provide one honest fallback based on a column that actually
        # exists, while preserving diagnostics about the skipped definitions.
        fallback_raw = {
            "title": f"{ctx.instance.name} — available data",
            "chart_type": "bar",
            "x": str(frame.columns[0]),
            "aggregation": "count",
            "explanation": "Fallback generated because configured chart columns were unavailable.",
        }
        spec = ChartSpec.model_validate(fallback_raw)
        figure = service.build(frame, spec, column_labels=ctx.config.get("column_labels"))
        style_plotly_traces(figure, palette, dark=dark)
        figure.update_layout(
            template="plotly_dark" if dark else "plotly_white",
            autosize=True,
            height=chart_height,
            margin={"l": 48, "r": 28, "t": 76, "b": 112},
            colorway=palette,
            paper_bgcolor=paper,
            plot_bgcolor=plot,
            font={"color": text_color},
            legend_bgcolor="rgba(17,24,39,.92)" if dark else "rgba(255,255,255,.92)",
            legend_bordercolor="#475569" if dark else "#D8E1EC",
            legend_font_color=text_color,
            legend_title_font_color=text_color,
            hoverlabel={"bgcolor": text_color, "font": {"color": paper}},
        )
        figure.update_xaxes(gridcolor=grid_color, tickfont={"color": text_color}, title_font={"color": text_color})
        figure.update_yaxes(gridcolor=grid_color, tickfont={"color": text_color}, title_font={"color": text_color})
        specs.append(spec)
        figures.append(figure)
        fragments.append(
            '<section class="ankieterm-chart-card">'
            '<div class="chart-number">01</div>'
            f'<h2>{html_lib.escape(spec.title)}</h2>'
            + figure.to_html(
                full_html=False,
                include_plotlyjs="inline",
                default_width="100%",
                default_height=f"{chart_height}px",
                config={"responsive": True, "displaylogo": False},
            )
            + f'<p>{html_lib.escape(spec.explanation)}</p>'
            + '</section>'
        )

    columns = max(1, min(3, int(ctx.config.get("dashboard_columns") or 2)))
    dashboard_title = str(ctx.config.get("dashboard_title") or ctx.instance.name).strip() or ctx.instance.name
    page_background = "#0B1220" if dark else "linear-gradient(135deg,#EEF4FF 0%,#F0FDFA 48%,#FFF7ED 100%)"
    card_background = "#111827" if dark else "rgba(255,255,255,.96)"
    card_border = "#334155" if dark else "#D8E1EC"
    html_text = (
        '<!doctype html><html lang="pl"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{html_lib.escape(dashboard_title)}</title>'
        '<style>'
        ':root{color-scheme:' + ('dark' if dark else 'light') + '}'
        'body{font-family:Inter,Segoe UI,Arial,sans-serif;margin:0;padding:1.4rem;'
        f'background:{page_background};color:{text_color}}}'
        '.dashboard-head{max-width:1500px;margin:0 auto 1rem;padding:1.1rem 1.25rem;border-radius:18px;'
        f'background:{card_background};border:1px solid {card_border};box-shadow:0 16px 50px rgba(15,23,42,.12)}}'
        '.dashboard-head h1{margin:0;font-size:clamp(1.45rem,3vw,2.25rem)}'
        '.dashboard-head p{margin:.5rem 0 0;opacity:.78}'
        f'.ankieterm-chart-gallery{{max-width:1500px;margin:auto;display:grid;grid-template-columns:repeat({columns},minmax(0,1fr));gap:1.25rem}}'
        f'.ankieterm-chart-card{{position:relative;min-width:0;background:{card_background};border:1px solid {card_border};border-radius:18px;padding:1rem;overflow:hidden;box-shadow:0 14px 40px rgba(15,23,42,.10);transition:transform .18s ease,box-shadow .18s ease}}'
        '.ankieterm-chart-card:hover{transform:translateY(-2px);box-shadow:0 18px 50px rgba(15,23,42,.16)}'
        '.ankieterm-chart-card h2{margin:.1rem 2.6rem .75rem 0;font-size:1.12rem}'
        '.ankieterm-chart-card p{margin:.65rem .35rem .2rem;opacity:.78;line-height:1.5}'
        f'.ankieterm-chart-card .plotly-graph-div{{display:block!important;width:100%!important;height:{chart_height}px!important;min-height:{chart_height}px!important}}'
        '.ankieterm-chart-card .js-plotly-plot,.ankieterm-chart-card .plot-container,.ankieterm-chart-card .svg-container{width:100%!important;max-width:100%!important}'
        '.chart-number{position:absolute;right:1rem;top:.8rem;font-weight:800;font-size:1.1rem;opacity:.25}'
        '@media(max-width:1240px){.ankieterm-chart-gallery{grid-template-columns:1fr}}'
        '@media(max-width:680px){body{padding:.55rem}.ankieterm-chart-card{padding:.55rem}.dashboard-head{padding:.85rem}.ankieterm-chart-card h2{font-size:1rem}}'
        '@media(prefers-reduced-motion:reduce){.ankieterm-chart-card{transition:none}}'
        '</style></head><body>'
        f'<header class="dashboard-head"><h1>{html_lib.escape(dashboard_title)}</h1>'
        f'<p>{len(specs)} wizualizacje · styl {html_lib.escape(style)}'
        + (f' · {recommendation_count} dobrane automatycznie' if recommendation_count else '')
        + '</p></header>'
        '<main class="ankieterm-chart-gallery">' + ''.join(fragments) + '</main>'
        '<script>(function(){function resize(){if(!window.Plotly){return;}'
        'document.querySelectorAll(".plotly-graph-div").forEach(function(node){try{Plotly.Plots.resize(node);}catch(_){}});}'
        'window.addEventListener("resize",function(){window.requestAnimationFrame(resize);});'
        'window.addEventListener("load",function(){setTimeout(resize,80);setTimeout(resize,350);});})();</script>'
        '</body></html>'
    )
    html_text = _force_plotly_graph_dimensions(html_text, chart_height)
    serialized_specs = [spec.model_dump(mode="json") for spec in specs]
    payload = {
        "spec": serialized_specs[0],
        "specs": serialized_specs,
        "html": html_text,
        "figure_json": figures[0].to_json(),
        "figures_json": [figure.to_json() for figure in figures],
        "dashboard_title": dashboard_title,
        "dashboard_columns": columns,
        "chart_height": chart_height,
        "visual_style": style,
        "auto_recommendation_count": recommendation_count,
        "skipped_specs": skipped_specs,
    }
    # The gallery already displays the visualization count.  Keep the artifact
    # name business-friendly instead of appending technical ``(N wykresów)``
    # text that made the Results panel look like raw metadata.
    name = specs[0].title if len(specs) == 1 else dashboard_title
    return {
        ctx.definition.output_ports[0].name: ArtifactValue(
            "chart",
            payload,
            name,
            "text/html",
            ".html",
            {
                "chart_spec": serialized_specs[0],
                "chart_specs": serialized_specs,
                "chart_count": len(specs),
                "dashboard_title": dashboard_title,
                "dashboard_columns": columns,
                "chart_height": chart_height,
                "visual_style": style,
                "auto_recommendation_count": recommendation_count,
                "skipped_chart_count": len(skipped_specs),
                "skipped_specs": skipped_specs,
            },
        )
    }


def _append_chart_specs(target: list[dict[str, Any]], raw: Any) -> None:
    if isinstance(raw, Mapping):
        target.append(dict(raw))
    elif isinstance(raw, list):
        target.extend(dict(item) for item in raw if isinstance(item, Mapping))


def _deduplicate_chart_specs(specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    seen: set[str] = set()
    for spec in specs:
        key = json.dumps(
            {
                "chart_id": spec.get("chart_id"),
                "title": spec.get("title"),
                "chart_type": spec.get("chart_type"),
                "x": spec.get("x"),
                "y": spec.get("y"),
                "color": spec.get("color"),
                "aggregation": spec.get("aggregation"),
            },
            sort_keys=True,
            ensure_ascii=False,
            default=str,
        )
        if key in seen:
            continue
        seen.add(key)
        output.append(spec)
    return output


def report(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    dataset_values = (
        ctx.values_of_type("dataset")
        + ctx.values_of_type("grouped_dataset")
        + ctx.values_of_type("grouping_result")
        + ctx.values_of_type("matching_result")
    )
    effective_config = dict(ctx.config)
    primary_value, primary_descriptor = select_primary_artifact_value(ctx.inputs, effective_config)
    frame = _dataset(primary_value) if primary_value is not None else pd.DataFrame()
    if primary_descriptor:
        effective_config["primary_dataset_ref"] = str(
            primary_descriptor.get("ref") or effective_config.get("primary_dataset_ref") or ""
        )
        detected_group = detect_group_column(frame, config=effective_config)
        if detected_group:
            effective_config["group_column"] = detected_group
    chart_specs: list[dict[str, Any]] = []
    _append_chart_specs(chart_specs, effective_config.get("charts"))
    for value in ctx.values_of_type("chart"):
        if isinstance(value.data, Mapping):
            _append_chart_specs(chart_specs, value.data.get("specs"))
            _append_chart_specs(chart_specs, value.data.get("spec"))
        _append_chart_specs(chart_specs, value.metadata.get("chart_specs"))
        _append_chart_specs(chart_specs, value.metadata.get("chart_spec"))
    chart_specs = _deduplicate_chart_specs(chart_specs)
    effective_config["charts"] = chart_specs
    input_text_blocks = list(effective_config.get("input_text_blocks", []) or [])
    for index, value in enumerate(ctx.values_of_type("text"), start=1):
        if isinstance(value.data, Mapping):
            input_text_blocks.append(
                {
                    "title": str(value.data.get("title") or value.name or f"Tekst wejściowy {index}"),
                    "content": str(value.data.get("content") or value.data.get("text") or ""),
                }
            )
        else:
            input_text_blocks.append(
                {
                    "title": str(value.name or f"Tekst wejściowy {index}"),
                    "content": str(value.data or ""),
                }
            )
    effective_config["input_text_blocks"] = input_text_blocks
    try:
        from .report_quality import audit_report_quality

        effective_config["quality_preflight"] = audit_report_quality(effective_config)
    except Exception as exc:
        effective_config["quality_preflight"] = {
            "status": "WARN",
            "score": 0,
            "issue_count": 1,
            "issues": [{"area": "runtime", "severity": "WARN", "message": str(exc)}],
        }
    grouping_quality_inputs: list[dict[str, Any]] = []
    grouping_quality_seen: set[str] = set()
    quality_values = (
        ctx.values_of_type("model")
        + ctx.values_of_type("statistics")
        + ctx.values_of_type("grouped_dataset")
        + ctx.values_of_type("grouping_result")
    )
    for value in quality_values:
        contract = extract_grouping_quality(value.data, value.metadata)
        if contract is None:
            continue
        source_instance_id = str(
            contract.get("source_instance_id")
            or (value.data.get("source_instance_id") if isinstance(value.data, Mapping) else "")
            or value.metadata.get("source_instance_id")
            or ""
        )
        source_instance = ctx.project.instances.get(source_instance_id) if source_instance_id else None
        entry = dict(contract)
        entry.update(
            {
                "source_instance_id": source_instance_id,
                "source_name": str(
                    getattr(source_instance, "name", "")
                    or value.name
                    or source_instance_id
                    or "Grouping"
                ),
                "source_artifact_type": str(value.artifact_type),
            }
        )
        signature = json.dumps(
            {
                "source_instance_id": source_instance_id,
                "engine": entry.get("engine"),
                "algorithm": entry.get("algorithm"),
                "metrics": entry.get("metrics"),
            },
            sort_keys=True,
            ensure_ascii=False,
            default=str,
        )
        if signature in grouping_quality_seen:
            continue
        grouping_quality_seen.add(signature)
        grouping_quality_inputs.append(entry)
    effective_config["grouping_quality"] = grouping_quality_inputs

    input_summary = {
        "datasets": len(dataset_values),
        "chart_artifacts": len(ctx.values_of_type("chart")),
        "charts": len(chart_specs),
        "forms": len(ctx.values_of_type("form_publication")),
        "models": len(ctx.values_of_type("model")),
        "grouping_quality_contracts": len(grouping_quality_inputs),
        "texts": len(ctx.values_of_type("text")),
    }
    html_path, bundle = generate_rich_report(
        project_dir=ctx.project_dir,
        project=ctx.project,
        execution=ctx.execution,
        frame=frame,
        config=effective_config,
        exporter=ctx.exporter,
        input_summary=input_summary,
    )
    format_paths = _report_format_paths(bundle)
    payload = {
        "html": html_path.read_text(encoding="utf-8"),
        "html_path": str(html_path),
        "pdf_path": format_paths.get("pdf"),
        "formats": format_paths,
        "report_bundle": bundle,
        "pdf_export": dict(bundle.get("pdf_export") or {}),
    }
    outputs: dict[str, ArtifactValue] = {}
    for port in ctx.definition.output_ports:
        if port.artifact_type == "report":
            outputs[port.name] = ArtifactValue(
                "report",
                payload,
                str(ctx.config.get("title") or ctx.project.name),
                "text/html",
                ".html",
                {
                    "html_path": str(html_path),
                    "pdf_path": format_paths.get("pdf"),
                    "formats": _json_safe(format_paths),
                    "report_bundle": _json_safe(bundle),
                    "pdf_export": _json_safe(bundle.get("pdf_export") or {}),
                    "ai_disclosure": _json_safe(effective_config.get("ai_disclosure") or []),
                    "primary_dataset_ref": str(primary_descriptor.get("ref") or ""),
                    "primary_dataset_type": str(primary_descriptor.get("artifact_type") or ""),
                    "group_column": detect_group_column(frame, config=effective_config),
                    "columns": [str(column) for column in frame.columns],
                    "quality_preflight": _json_safe(effective_config.get("quality_preflight") or {}),
                    "grouping_quality": _json_safe(grouping_quality_inputs),
                },
            )
        elif port.artifact_type in {"file", "html"}:
            outputs[port.name] = ArtifactValue(port.artifact_type, html_path.read_text(encoding="utf-8"), html_path.name, "text/html", ".html", {"source_path": str(html_path)})
    return outputs


def export_data(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    """Export datasets and rich artifacts through a format-aware friendly block."""

    value = ctx.first()
    fmt = str(ctx.config.get("format") or "csv").casefold()
    include_index = bool(ctx.config.get("include_index", False))
    requested_name = str(ctx.config.get("file_name") or ctx.instance.name).strip() or ctx.instance.name
    mime_types = {
        "csv": "text/csv",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "json": "application/json",
        "jsonl": "application/x-ndjson",
        "parquet": "application/vnd.apache.parquet",
        "html": "text/html",
        "txt": "text/plain",
    }
    extensions = {key: f".{key}" for key in mime_types}
    if fmt not in mime_types:
        raise ValueError(f"Unsupported export format: {fmt}")

    data: Any
    if isinstance(value.data, pd.DataFrame):
        frame = value.data
        if fmt == "csv":
            data = frame.to_csv(index=include_index)
        elif fmt == "xlsx":
            buffer = BytesIO()
            try:
                frame.to_excel(buffer, index=include_index)
            except ImportError as exc:
                raise RuntimeError("XLSX export requires openpyxl.") from exc
            data = buffer.getvalue()
        elif fmt == "json":
            data = frame.to_json(orient="records", force_ascii=False, indent=2)
        elif fmt == "jsonl":
            data = frame.to_json(orient="records", force_ascii=False, lines=True)
        elif fmt == "parquet":
            buffer = BytesIO()
            try:
                frame.to_parquet(buffer, index=include_index)
            except ImportError as exc:
                raise RuntimeError("Parquet export requires pyarrow or fastparquet.") from exc
            data = buffer.getvalue()
        elif fmt == "html":
            data = frame.to_html(index=include_index, border=0, classes=["ankieterm-export-table"])
        else:
            data = frame.to_string(index=include_index)
    else:
        raw = value.data
        if fmt == "html" and isinstance(raw, Mapping):
            if isinstance(raw.get("html"), str):
                data = raw["html"]
            elif raw.get("html_path") and Path(str(raw["html_path"])).is_file():
                data = Path(str(raw["html_path"])).read_text(encoding="utf-8")
            else:
                data = "<pre>" + json.dumps(raw, ensure_ascii=False, indent=2, default=str) + "</pre>"
        elif fmt in {"json", "jsonl"}:
            if fmt == "jsonl" and isinstance(raw, list):
                data = "\n".join(json.dumps(item, ensure_ascii=False, default=str) for item in raw)
            else:
                data = json.dumps(raw, ensure_ascii=False, indent=2, default=str)
        elif fmt in {"csv", "xlsx", "parquet"}:
            try:
                frame = pd.DataFrame(raw)
            except Exception as exc:
                raise ValueError(f"Artifact cannot be converted to a table for {fmt} export.") from exc
            if fmt == "csv":
                data = frame.to_csv(index=include_index)
            elif fmt == "xlsx":
                buffer = BytesIO()
                frame.to_excel(buffer, index=include_index)
                data = buffer.getvalue()
            else:
                buffer = BytesIO()
                frame.to_parquet(buffer, index=include_index)
                data = buffer.getvalue()
        else:
            data = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False, indent=2, default=str)

    return {
        ctx.definition.output_ports[0].name: ArtifactValue(
            "file",
            data,
            requested_name,
            mime_types[fmt],
            extensions[fmt],
            {"export_format": fmt, "source_artifact_type": value.artifact_type},
        )
    }


class ExecutorRegistry:
    """Explicit registry; plugins may register additional implementation keys."""

    def __init__(self) -> None:
        self._items: dict[str, Executor] = {}
        for name, executor in {
            "passthrough": passthrough,
            "data_source": data_source,
            "data_model": data_model,
            "column_mapping": column_mapping,
            "value_mapping": value_mapping,
            "filter": filter_dataset,
            "transform": transform_dataset,
            "aggregation": aggregate_dataset,
            "join": join_datasets,
            "form_schema": form_schema,
            "form_rules": form_rules,
            "form_publisher": form_publisher,
            "response_collector": response_collector,
            "response_adapter": response_adapter,
            "preliminary_assessment": preliminary_assessment,
            "grouping": grouping,
            "matching": matching,
            "chart": chart,
            "report": report,
            "export": export_data,
        }.items():
            self.register(name, executor)

    def register(self, key: str, executor: Executor) -> None:
        normalized = str(key or "").strip().casefold()
        if not normalized:
            raise ValueError("Executor key cannot be empty.")
        if not callable(executor):
            raise TypeError("Executor must be callable.")
        self._items[normalized] = executor

    def get(self, key: str) -> Executor:
        normalized = str(key or "passthrough").strip().casefold()
        if normalized not in self._items:
            raise KeyError(f"Unknown block implementation: {key}")
        return self._items[normalized]

    def execute(self, ctx: ExecutionContext) -> dict[str, ArtifactValue]:
        return self.get(ctx.definition.implementation)(ctx)

    def keys(self) -> list[str]:
        return sorted(self._items)


__all__ = [
    "ArtifactValue",
    "ExecutionContext",
    "Executor",
    "ExecutorRegistry",
    "InteractiveInputRequired",
]
