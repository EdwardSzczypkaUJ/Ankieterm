from __future__ import annotations

import builtins
from types import SimpleNamespace

import pandas as pd

from ankieterm_blocks.executors import ArtifactValue, ExecutionContext, grouping
from ankieterm_blocks.grouping_quality import (
    GROUPING_METRIC_CONTRACT_VERSION,
    GROUPING_METRIC_KEYS,
)


def _frame(offset: float = 0.0) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "x": [0.0 + offset, 0.1 + offset, 0.2 + offset, 5.0 + offset, 5.1 + offset, 5.2 + offset],
            "y": [0.0, 0.2, 0.1, 5.0, 5.2, 5.1],
        }
    )


def _context(
    tmp_path,
    *,
    frame: pd.DataFrame,
    config: dict,
    model: ArtifactValue | None = None,
) -> ExecutionContext:
    inputs = {"dataset": [ArtifactValue("dataset", frame, "Input dataset")]}
    if model is not None:
        inputs["model"] = [model]
    return ExecutionContext(
        project=SimpleNamespace(instances={}),
        instance=SimpleNamespace(instance_id="grouping", name="Grouping"),
        definition=SimpleNamespace(
            definition_id="def_grouping",
            output_ports=[
                SimpleNamespace(name="grouped_dataset", artifact_type="grouped_dataset"),
                SimpleNamespace(name="model", artifact_type="model"),
                SimpleNamespace(name="statistics", artifact_type="statistics"),
            ],
        ),
        config=config,
        inputs=inputs,
        input_artifacts={},
        execution=SimpleNamespace(),
        project_dir=tmp_path,
        base_dir=tmp_path,
        exporter=SimpleNamespace(),
        artifact_repository=None,
    )


def _assert_contract(output: ArtifactValue) -> dict:
    quality = output.metadata["grouping_quality"]
    assert quality["metric_contract_version"] == GROUPING_METRIC_CONTRACT_VERSION
    assert set(quality["metrics"]) == set(GROUPING_METRIC_KEYS)
    assert quality["evaluation_status"] == "READY"
    for key in GROUPING_METRIC_KEYS:
        assert quality["metrics"][key]["status"] == "READY"
        assert quality["metrics"][key]["value"] is not None
    return quality


def test_grouping_persists_one_contract_in_dataset_model_and_statistics(tmp_path) -> None:
    outputs = grouping(
        _context(
            tmp_path,
            frame=_frame(),
            config={
                "algorithm": "kmeans",
                "n_clusters": 2,
                "seed": 42,
                "feature_columns": ["x", "y"],
                "evaluation_metrics": ["silhouette"],
                "group_column": "_group_id",
            },
        )
    )

    dataset = outputs["grouped_dataset"]
    model = outputs["model"]
    statistics = outputs["statistics"]
    assert "_group_id" in dataset.data.columns
    dataset_quality = _assert_contract(dataset)
    model_quality = _assert_contract(model)
    statistics_quality = _assert_contract(statistics)
    assert dataset_quality["metrics"] == model_quality["metrics"] == statistics_quality["metrics"]
    assert model.data["quality"]["metrics"] == dataset_quality["metrics"]
    assert statistics.data["quality"]["metrics"] == dataset_quality["metrics"]
    assert dataset.metadata["statistics"]["quality"]["metrics"] == dataset_quality["metrics"]


def test_connected_model_recomputes_metrics_for_the_current_dataset(tmp_path) -> None:
    base = grouping(
        _context(
            tmp_path,
            frame=_frame(),
            config={
                "algorithm": "kmeans",
                "n_clusters": 2,
                "seed": 42,
                "feature_columns": ["x", "y"],
            },
        )
    )
    connected_model = base["model"]

    assigned = grouping(
        _context(
            tmp_path,
            frame=_frame(offset=0.4),
            config={
                "algorithm": "kmeans",
                "feature_columns": ["x", "y"],
            },
            model=connected_model,
        )
    )
    quality = _assert_contract(assigned["statistics"])
    assert quality["evaluation_context"] == "connected_model_assignment_on_current_dataset"
    assert quality["evaluated_records"] == len(_frame())


def test_pycaret_fallback_publishes_the_same_metric_contract(tmp_path, monkeypatch) -> None:
    original_import = builtins.__import__

    def import_without_pycaret(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "pycaret" or name.startswith("pycaret."):
            raise ImportError("PyCaret intentionally unavailable in contract test")
        return original_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", import_without_pycaret)
    outputs = grouping(
        _context(
            tmp_path,
            frame=_frame(),
            config={
                "algorithm": "pycaret",
                "pycaret_estimator": "kmeans",
                "fallback_to_kmeans": True,
                "n_clusters": 2,
                "seed": 42,
                "feature_columns": ["x", "y"],
            },
        )
    )

    quality = _assert_contract(outputs["model"])
    assert outputs["model"].data["engine"] == "kmeans_fallback"
    assert outputs["model"].data["requested_algorithm"] == "pycaret"
    assert quality["engine"] == "kmeans_fallback"
