import json
from pathlib import Path

from core.data_model_executor import DataModelPlanner
from core.data_model_registry import DataModelRegistry


def test_registry_create_and_get(tmp_path: Path):
    reg = DataModelRegistry(tmp_path)
    row = reg.create_model(
        model_name="x",
        base_dataset_id="ds_a",
        input_dataset_ids=["ds_a", "ds_b"],
        joins=[],
        projection=[],
        filters=[],
    )
    loaded = reg.get_model(row["model_id"])
    assert loaded is not None
    assert loaded["model_name"] == "x"


def test_planner_accepts_simple_column_match(tmp_path: Path):
    wf = tmp_path / ".workflow" / "datasets"
    wf.mkdir(parents=True, exist_ok=True)
    (wf / "ds_a.json").write_text(json.dumps({"dataset_id": "ds_a", "status": "validated"}), encoding="utf-8")
    (wf / "ds_b.json").write_text(json.dumps({"dataset_id": "ds_b", "status": "validated"}), encoding="utf-8")

    planner = DataModelPlanner(tmp_path)
    result = planner.validate_model(
        {
            "base_dataset_id": "ds_a",
            "input_dataset_ids": ["ds_a", "ds_b"],
            "joins": [
                {
                    "left_dataset_id": "ds_a",
                    "right_dataset_id": "ds_b",
                    "join_type": "left",
                    "condition_mode": "column_match",
                    "column_pairs": [{"left_column": "id", "right_column": "id"}],
                }
            ],
        }
    )
    assert result["ok"] is True
