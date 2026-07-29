from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from survey_studio.ai import StructuredBlockConfigPlan, StructuredConfigChange
from survey_studio.domain import ChartSpec
from survey_studio.profiling import ProfilingService

from ankieterm_blocks import ai_assistance
from ankieterm_blocks.ai_assistance import apply_assistance_changes, execute_assistance
from ankieterm_blocks.assistance_application import canonical_chart_spec
from ankieterm_blocks.chart_design import (
    chart_quick_editor_rows,
    chart_specs_from_quick_editor,
    normalize_chart_orientation,
    repair_chart_spec,
)
from ankieterm_blocks.grouping_engine import fit_grouping_model
from ankieterm_blocks.matching import fit_encoder, transform_with_encoder


def _grouping_base() -> dict[str, object]:
    return {
        "algorithm": "kmeans",
        "n_clusters": 3,
        "auto_select_clusters": False,
        "min_clusters": 2,
        "max_clusters": 10,
        "selection_metric": "silhouette",
        "feature_columns": ["age", "fav_place"],
        "exclude_columns": [],
        "numeric_missing_strategy": "median",
        "categorical_missing_strategy": "constant",
        "categorical_missing_value": "<missing>",
        "categorical_encoding": "one_hot",
        "scale": True,
        "scaling_method": "standard",
        "distance_metric": "euclidean",
        "evaluation_distance_metric": "euclidean",
        "evaluation_metrics": ["silhouette"],
        "seed": 42,
        "max_iter": 200,
        "initialization": "k-means++",
        "n_init": 10,
        "tolerance": 0.0001,
        "batch_size": 256,
        "linkage": "ward",
        "eps": 0.5,
        "min_samples": 5,
        "minkowski_p": 2.0,
        "birch_threshold": 0.5,
        "birch_branching_factor": 50,
        "pycaret_estimator": "kmeans",
        "fallback_to_kmeans": True,
        "group_column": "_group_id",
    }


def test_categorical_profile_and_matching_are_safe() -> None:
    frame = pd.DataFrame(
        {"fav_place": pd.Series(["W górach", None, "Nad wodą"], dtype="category")}
    )
    profile = ProfilingService().profile(frame)
    assert any(item["value"] == "<BRAK>" for item in profile["columns"][0]["top_values"])
    assert "<BRAK>" not in frame["fav_place"].cat.categories
    encoded = fit_encoder(frame, ["fav_place"])
    transformed = transform_with_encoder(frame, encoded.model)
    assert transformed.matrix.shape == encoded.matrix.shape


def test_ai_context_with_categorical_missing_reaches_provider(monkeypatch, tmp_path: Path) -> None:
    called = {"value": False}

    class FakeService:
        def __init__(self, workspace_dir: object) -> None:
            self.config = SimpleNamespace(provider="openai", model="test", api_key="set", enabled=True, transport_issues=())
            self.available = True

        def plan_block_configuration(self, **kwargs: object) -> StructuredBlockConfigPlan:
            called["value"] = True
            return StructuredBlockConfigPlan(summary="ok", changes=[])

    monkeypatch.setattr(ai_assistance, "AIService", FakeService)
    frame = pd.DataFrame({"fav_place": pd.Series(["A", None, "B"], dtype="category")})
    result = execute_assistance(
        implementation="transform",
        config={"operations": [], "strict": True, "on_error": "stop", "reset_index": True},
        frame=frame,
        frames=None,
        workspace_dir=tmp_path,
        mode="ai_preferred",
        goal="Uzupełnij braki.",
        context_scope="profile",
    )
    assert called["value"] is True
    assert result.source == "ai"
    assert result.error == ""


def test_grouping_bare_scalar_values_are_canonicalised() -> None:
    plan = StructuredBlockConfigPlan(
        summary="grouping",
        changes=[
            StructuredConfigChange(path="/algorithm", value_json="KMeans", reason="", confidence=0.9),
            StructuredConfigChange(path="/distance_metric", value_json="L2", reason="", confidence=0.9),
            StructuredConfigChange(path="/selection_metric", value_json="silhouette_score", reason="", confidence=0.9),
            StructuredConfigChange(path="/categorical_encoding", value_json="one-hot", reason="", confidence=0.9),
            StructuredConfigChange(path="/scaling_method", value_json="standard_scaler", reason="", confidence=0.9),
            StructuredConfigChange(path="/n_clusters", value_json="5", reason="", confidence=0.9),
            StructuredConfigChange(path="/scale", value_json="yes", reason="", confidence=0.9),
        ],
    )
    canonical, repairs = ai_assistance._validate_assistance_plan(
        "grouping", _grouping_base(), plan, goal="Podziel dane na pięć grup KMeans."
    )
    applied = apply_assistance_changes("grouping", _grouping_base(), canonical.changes)
    assert applied["algorithm"] == "kmeans"
    assert applied["distance_metric"] == "euclidean"
    assert applied["selection_metric"] == "silhouette"
    assert applied["categorical_encoding"] == "one_hot"
    assert applied["scaling_method"] == "standard"
    assert applied["n_clusters"] == 5
    assert applied["scale"] is True
    assert repairs


def test_malformed_structural_json_remains_invalid() -> None:
    change = StructuredConfigChange(path="/feature_columns", value_json="[age,", reason="", confidence=0.9)
    with pytest.raises(ValueError, match="Invalid JSON value"):
        ai_assistance.decode_change(change)


def test_grouping_calculates_all_three_metrics_even_for_old_subset_config() -> None:
    matrix = np.asarray(
        [
            [0.0, 0.0], [0.1, 0.0], [0.0, 0.1],
            [5.0, 5.0], [5.1, 5.0], [5.0, 5.1],
            [10.0, 0.0], [10.1, 0.0], [10.0, 0.1],
        ],
        dtype=float,
    )
    fitted = fit_grouping_model(matrix, _grouping_base())
    assert fitted.quality["configured_metrics"] == ["silhouette"]
    assert fitted.quality["requested_metrics"] == ["silhouette", "calinski_harabasz", "davies_bouldin"]
    assert fitted.quality["silhouette"] is not None
    assert fitted.quality["calinski_harabasz"] is not None
    assert fitted.quality["davies_bouldin"] is not None


def test_chart_orientation_aliases_and_dual_editor_contract() -> None:
    assert ChartSpec.model_validate({"orientation": "null"}).orientation == "v"
    assert ChartSpec.model_validate({"orientation": "horizontal"}).orientation == "h"
    assert normalize_chart_orientation("null", chart_type="horizontal_bar") == "h"
    frame = pd.DataFrame({"group": ["A", "B", "A"], "score": [1, 2, 3]})
    repaired, _ = repair_chart_spec(
        {"title": "Groups", "chart_type": "bar", "x": "group", "aggregation": "count", "orientation": "null"},
        frame,
    )
    assert repaired["orientation"] == "v"
    rows = chart_quick_editor_rows([{**repaired, "orientation": "null"}])
    assert rows[0]["orientation"] == "v"
    merged = chart_specs_from_quick_editor([repaired], [{**rows[0], "orientation": None}])
    assert merged[0]["orientation"] == "v"
    assert canonical_chart_spec({**repaired, "orientation": "null"})["orientation"] == "v"

    source = Path("ankieterm_blocks/friendly_editors.py").read_text(encoding="utf-8")
    start = source.index("def _chart_spec_expander_editor(")
    end = source.index("\ndef _chart_editor(", start)
    body = source[start:end]
    for marker in (
        'item["title"] =', 'item["chart_type"] =', 'item["x"] =', 'item["y"] =',
        'item["color"] =', 'item["aggregation"] =', 'item["orientation"] =',
        'item["top_n"] =', 'action = "sync"',
    ):
        assert marker in body
