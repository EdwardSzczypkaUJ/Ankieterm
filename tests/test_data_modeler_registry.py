from pathlib import Path

from core.data_model_registry import DataModelRegistry


def test_registry_smoke(tmp_path: Path):
    analysis_dir = tmp_path / "analysis"
    analysis_dir.mkdir(parents=True, exist_ok=True)

    reg = DataModelRegistry(analysis_dir)
    created = reg.create_model(
        model_name="demo",
        description="demo model",
        base_dataset_id="dataset_a",
        input_dataset_ids=["dataset_a"],
    )
    assert created["model_id"].startswith("dm_")

    loaded = reg.get_model(created["model_id"])
    assert loaded is not None
    assert loaded["description"] == "demo model"

    reg.clear_description(created["model_id"])
    loaded = reg.get_model(created["model_id"])
    assert loaded["description"] == ""
