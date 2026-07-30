from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
from pydantic import ValidationError

from ankieterm_blocks.config_contracts import validate_block_config
from ankieterm_blocks.data_transformations import (
    SUPPORTED_TRANSFORM_OPERATIONS,
    apply_transform_operations,
    normalise_transform_operations,
)
from ankieterm_blocks.executors import ArtifactValue, ExecutionContext, transform_dataset
from ankieterm_blocks.models import BlockDefinition, BlockInstance, PortSpec, ProjectExecution, ProjectGraph


def test_fill_missing_constant_accepts_new_categorical_label_before_execution() -> None:
    frame = pd.DataFrame(
        {
            "place": pd.Series(pd.Categorical(["forest", None, "water"], categories=["forest", "water"])),
        }
    )
    result, metadata = apply_transform_operations(
        frame,
        [
            {
                "type": "fillna",
                "columns": ["place"],
                "strategy": "constant",
                "value": "missing",
                "add_indicator": True,
            }
        ],
    )
    assert result["place"].tolist() == ["forest", "missing", "water"]
    assert "missing" in result["place"].cat.categories
    assert result["place_was_missing"].tolist() == [False, True, False]
    detail = metadata["operations"][0]["details"][0]
    assert detail["filled"] == 1
    assert metadata["missing_delta"] == -1


def test_statistical_grouped_directional_and_interpolated_missing_value_strategies() -> None:
    frame = pd.DataFrame(
        {
            "group": ["A", "A", "B", "B"],
            "score": [10.0, None, 2.0, None],
            "label": ["x", None, "y", None],
            "sequence": [None, "first", None, "last"],
            "trend": [1.0, None, 3.0, 4.0],
        }
    )
    operations = [
        {"type": "fillna", "columns": ["score"], "strategy": "mean", "group_by": ["group"]},
        {"type": "fillna", "columns": ["label"], "strategy": "mode", "group_by": ["group"]},
        {"type": "fillna", "columns": ["sequence"], "strategy": "backward_fill"},
        {
            "type": "fillna",
            "columns": ["trend"],
            "strategy": "interpolate",
            "method": "linear",  # old UI alias is normalised
            "direction": "both",
        },
    ]
    result, _ = apply_transform_operations(frame, operations)
    assert result["score"].tolist() == [10.0, 10.0, 2.0, 2.0]
    assert result["label"].tolist() == ["x", "x", "y", "y"]
    assert result["sequence"].tolist() == ["first", "first", "last", "last"]
    assert result["trend"].tolist() == [1.0, 2.0, 3.0, 4.0]



def test_numeric_fill_strategy_applied_to_all_columns_skips_incompatible_text() -> None:
    frame = pd.DataFrame(
        {
            "score": [1.0, None, 3.0],
            "label": ["a", None, "c"],
        }
    )
    result, metadata = apply_transform_operations(
        frame,
        [{"type": "fillna", "columns": [], "strategy": "median"}],
        strict=True,
    )
    assert result["score"].tolist() == [1.0, 2.0, 3.0]
    assert pd.isna(result.loc[1, "label"])
    warnings = metadata["operations"][0]["warnings"]
    assert any("label" in warning and "skipped" in warning for warning in warnings)


def test_explicit_incompatible_numeric_fill_is_reported_in_strict_mode() -> None:
    frame = pd.DataFrame({"label": ["a", None, "c"]})
    with pytest.raises(ValueError, match="numeric-compatible"):
        apply_transform_operations(
            frame,
            [{"type": "fillna", "columns": ["label"], "strategy": "mean"}],
            strict=True,
        )


def test_rich_pipeline_text_numeric_dates_derive_and_coalesce() -> None:
    frame = pd.DataFrame(
        {
            "name": ["  ALICE   SMITH ", " BOB  "],
            "score": [1.234, -9.876],
            "raw_date": ["25.07.2026", "26.07.2026"],
            "primary": [None, "B"],
            "secondary": ["A", "C"],
        }
    )
    operations = [
        {"type": "normalize_whitespace", "columns": ["name"]},
        {"type": "title", "columns": ["name"]},
        {"type": "abs", "columns": ["score"]},
        {"type": "round", "columns": ["score"], "decimals": 1},
        {"type": "clip", "columns": ["score"], "lower": 0, "upper": 5},
        {"type": "parse_datetime", "column": "raw_date", "target": "event_at", "dayfirst": True},
        {"type": "date_part", "column": "event_at", "target": "event_year", "part": "year"},
        {"type": "derive", "target": "score_percent", "expression": "score * 20"},
        {"type": "coalesce", "columns": ["primary", "secondary"], "target": "chosen"},
    ]
    result, metadata = apply_transform_operations(frame, operations)
    assert result["name"].tolist() == ["Alice Smith", "Bob"]
    assert result["score"].tolist() == [1.2, 5.0]
    assert result["event_year"].tolist() == [2026, 2026]
    assert result["score_percent"].tolist() == [24.0, 100.0]
    assert result["chosen"].tolist() == ["A", "B"]
    assert metadata["column_delta"] == 4


def test_row_and_column_operations_are_ordered_and_reported_canonically() -> None:
    frame = pd.DataFrame(
        {
            "id": [2, 1, 1, 3],
            "value": [None, "b", "b", "c"],
            "unused": [1, 2, 2, 3],
        }
    )
    operations = [
        {"type": "drop_missing", "columns": ["value"], "how": "any"},
        {"type": "deduplicate", "columns": ["id", "value"], "keep": "first"},
        {"type": "sort", "columns": ["id"], "ascending": True},
        {"type": "drop", "columns": ["unused"]},
        {"type": "select", "columns": ["id", "value"]},
    ]
    result, metadata = apply_transform_operations(frame, operations)
    assert result.to_dict(orient="records") == [
        {"id": 1, "value": "b"},
        {"id": 3, "value": "c"},
    ]
    assert [item["type"] for item in metadata["operations"]] == [
        "drop_missing_rows",
        "deduplicate",
        "sort",
        "drop",
        "select",
    ]
    assert metadata["record_delta"] == -2
    assert metadata["column_delta"] == -1


def test_type_conversion_replace_whole_cell_and_strict_missing_columns() -> None:
    frame = pd.DataFrame(
        {
            "amount": ["1", "bad", None],
            "code": [" Ab-1 ", "ab-2", None],
            "status": ["new", "renew", "new"],
        }
    )
    result, _ = apply_transform_operations(
        frame,
        [
            {"type": "astype", "columns": ["amount"], "dtype": "integer", "errors": "coerce"},
            {"type": "strip", "columns": ["code"]},
            {"type": "replace", "columns": ["code"], "search": "ab", "replacement": "XY", "case_sensitive": False},
            {
                "type": "replace_text",
                "columns": ["status"],
                "pattern": "new",
                "replacement": "fresh",
                "whole_cell": True,
            },
        ],
    )
    assert str(result["amount"].dtype) == "Int64"
    assert result["amount"].tolist()[0] == 1
    assert pd.isna(result["amount"].tolist()[1])
    assert result["code"].tolist()[:2] == ["XY-1", "XY-2"]
    assert result["status"].tolist() == ["fresh", "renew", "fresh"]

    with pytest.raises(ValueError, match="columns do not exist"):
        apply_transform_operations(frame, [{"type": "drop", "columns": ["unknown"]}], strict=True)
    relaxed, metadata = apply_transform_operations(frame, [{"type": "drop", "columns": ["unknown"]}], strict=False)
    assert list(relaxed.columns) == list(frame.columns)
    assert metadata["operations"][0]["missing_columns"] == ["unknown"]


def test_smart_quality_operations_cover_drop_columns_scale_and_outputs() -> None:
    frame = pd.DataFrame(
        {
            "a": [1.0, 2.0, 3.0],
            "b": [10.0, 20.0, 30.0],
            "empty": [None, None, None],
            "keep": ["x", "y", "z"],
        }
    )
    result, metadata = apply_transform_operations(
        frame,
        [
            {
                "type": "drop_missing_columns",
                "threshold": 1.0,
                "protected_columns": ["keep"],
            },
            {
                "type": "scale",
                "columns": ["a", "b"],
                "method": "minmax",
                "target_suffix": "_scaled",
            },
            {
                "type": "concat",
                "columns": ["keep", "a"],
                "target": "label",
                "separator": "-",
            },
        ],
    )
    assert "empty" not in result.columns
    assert result["a_scaled"].tolist() == [0.0, 0.5, 1.0]
    assert result["b_scaled"].tolist() == [0.0, 0.5, 1.0]
    assert result["label"].tolist() == ["x-1.0", "y-2.0", "z-3.0"]
    assert metadata["column_delta"] == 2


def test_transform_config_is_strict_but_supports_the_complete_editor_contract() -> None:
    validated = validate_block_config(
        "transform",
        {
            "strict": False,
            "on_error": "skip",
            "reset_index": False,
            "operations": [
                {"type": "fillna", "columns": ["score"], "strategy": "median", "group_by": ["team"]},
                {"type": "normalize_whitespace", "columns": ["comment"]},
                {"type": "abs", "columns": ["balance"], "target_suffix": "_abs"},
                {"type": "parse_date", "column": "when", "target": "event_at", "format": "%Y-%m-%d"},
            ],
        },
    )
    assert validated["strict"] is False
    assert validated["on_error"] == "skip"
    assert validated["reset_index"] is False
    assert [item["type"] for item in validated["operations"]] == [
        "fillna",
        "normalize_whitespace",
        "absolute",
        "parse_datetime",
    ]
    with pytest.raises(ValidationError):
        validate_block_config("transform", {"operations": [], "unknown_setting": True})


def test_executor_uses_the_same_canonical_pipeline_and_publishes_metadata(tmp_path: Path) -> None:
    definition = BlockDefinition(
        definition_id="def-transform-test",
        block_type="transform",
        category="transformations",
        name="Transform",
        version=1,
        input_ports=[PortSpec(name="dataset", artifact_type="dataset")],
        output_ports=[PortSpec(name="dataset", artifact_type="dataset")],
        implementation="transform",
    )
    instance = BlockInstance(
        instance_id="transform",
        name="Transform",
        definition_id=definition.definition_id,
        definition_version=1,
        local_overrides={},
    )
    project = ProjectGraph(project_id="project", name="Project", instances={"transform": instance})
    execution = ProjectExecution(execution_id="run", project_id=project.project_id, project_revision=project.graph_revision)
    frame = pd.DataFrame({"value": [1.234, None]})
    context = ExecutionContext(
        project=project,
        instance=instance,
        definition=definition,
        config={
            "strict": True,
            "operations": [
                {"type": "fillna", "columns": ["value"], "strategy": "mean"},
                {"type": "round", "columns": ["value"], "decimals": 1},
            ],
        },
        inputs={"dataset": [ArtifactValue("dataset", frame)]},
        input_artifacts={},
        execution=execution,
        project_dir=tmp_path,
        base_dir=tmp_path,
        exporter=object(),  # executor does not use graph export for this block
    )
    value = transform_dataset(context)["dataset"]
    assert value.data["value"].tolist() == [1.2, 1.2]
    transformation = value.metadata["transformation"]
    assert transformation["operation_count"] == 2
    assert transformation["strict"] is True
    assert transformation["operations"][-1]["type"] == "round"


def test_normalisation_is_stable_and_operations_are_not_silently_lost() -> None:
    raw = [
        {"operation": "fillna", "column": "a", "strategy": "forward_fill"},
        {"type": "replace", "column": "b", "search": "x", "replacement": "y"},
        {"type": "drop_missing", "columns": ["c"]},
    ]
    normalised = normalise_transform_operations(raw)
    assert [item["type"] for item in normalised] == ["fillna", "replace_text", "drop_missing_rows"]
    assert normalised[0]["columns"] == ["a"]
    assert normalised[0]["strategy"] == "forward"
    assert normalised[1]["pattern"] == "x"


def test_editor_is_operation_specific_and_fill_missing_is_prominent() -> None:
    source = Path(__file__).resolve().parents[1] / "ankieterm_blocks" / "friendly_editors.py"
    text = source.read_text(encoding="utf-8")
    start = text.index("def _transform_editor")
    end = text.index("def _seed_filter_state", start)
    editor = text[start:end]
    assert "Data Transformation Studio" in editor
    assert "Fill missing values" in editor
    assert "Build a sensible missing-value plan automatically" in editor
    assert "Transformation pipeline" in editor
    assert "Before / after preview" in editor
    assert "Data quality" in editor
    assert "Add operation" in editor
    assert "_render_transform_operation" in editor
    assert len(SUPPORTED_TRANSFORM_OPERATIONS) >= 20
