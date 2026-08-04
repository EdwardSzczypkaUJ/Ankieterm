from __future__ import annotations

import os
import warnings

import numpy as np

from ankieterm_blocks.grouping_engine import (
    evaluate_grouping,
    fit_grouping_model,
    grouping_native_thread_limit,
)
from ankieterm_blocks.grouping_quality import (
    GROUPING_METRIC_CONTRACT_VERSION,
    GROUPING_METRIC_KEYS,
    extract_grouping_quality,
)


def _matrix() -> np.ndarray:
    return np.asarray(
        [
            [0.0, 0.0],
            [0.1, 0.2],
            [0.2, 0.1],
            [5.0, 5.0],
            [5.2, 5.1],
            [4.9, 5.2],
        ],
        dtype=float,
    )


def test_seed_42_is_deterministic_and_all_three_metrics_are_ready() -> None:
    config = {
        "algorithm": "kmeans",
        "n_clusters": 2,
        "seed": 42,
        "n_init": 10,
        # A legacy configuration may request only silhouette.  The release
        # contract must still publish all three stable measures.
        "evaluation_metrics": ["silhouette"],
    }

    environment_before = {
        key: os.environ.get(key)
        for key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS")
    }
    with warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter("always")
        first = fit_grouping_model(_matrix(), config)
        second = fit_grouping_model(_matrix(), config)

    assert first.labels.tolist() == second.labels.tolist()
    assert first.model["native_thread_scope"] == "fit_predict"
    assert first.model["native_thread_controller"] == "threadpoolctl"
    assert first.model["native_thread_limit"] == 1
    assert grouping_native_thread_limit(600, config) == 2
    assert {
        key: os.environ.get(key)
        for key in environment_before
    } == environment_before
    assert not any(
        "KMeans is known to have a memory leak on Windows with MKL" in str(item.message)
        for item in captured
    )

    quality = first.quality
    assert quality["metric_contract_version"] == GROUPING_METRIC_CONTRACT_VERSION
    assert quality["evaluation_status"] == "READY"
    assert quality["metrics_complete"] is True
    assert tuple(quality["metrics"]) == GROUPING_METRIC_KEYS
    assert quality["configured_metrics"] == ["silhouette"]
    assert quality["requested_metrics"] == list(GROUPING_METRIC_KEYS)
    assert quality["metrics"]["silhouette"]["direction"] == "higher_is_better"
    assert quality["metrics"]["calinski_harabasz"]["direction"] == "higher_is_better"
    assert quality["metrics"]["davies_bouldin"]["direction"] == "lower_is_better"
    for key in GROUPING_METRIC_KEYS:
        assert quality["metrics"][key]["status"] == "READY"
        assert quality["metrics"][key]["value"] is not None
        assert quality[key] == quality["metrics"][key]["value"]


def test_unavailable_metrics_have_reasons_and_never_fake_zero() -> None:
    matrix = np.asarray([[0.0], [0.1], [0.2]], dtype=float)
    labels = np.asarray([0, 0, 0], dtype=int)

    quality = evaluate_grouping(
        matrix,
        labels,
        metrics=["silhouette"],
        engine="connected_model",
        algorithm="kmeans",
    )

    assert quality["evaluation_status"] == "UNAVAILABLE"
    assert quality["metrics_complete"] is False
    assert quality["available_metric_count"] == 0
    for key in GROUPING_METRIC_KEYS:
        metric = quality["metrics"][key]
        assert metric["status"] == "UNAVAILABLE"
        assert metric["value"] is None
        assert metric["reason"]
        assert quality[key] is None
        assert quality[f"{key}_error"] == metric["reason"]


def test_nested_canonical_quality_is_preferred_over_envelope_mirrors() -> None:
    nested = evaluate_grouping(
        _matrix(),
        np.asarray([0, 0, 0, 1, 1, 1]),
        engine="kmeans",
        algorithm="kmeans",
    )
    envelope = {
        "engine": "kmeans",
        "algorithm": "kmeans",
        "metrics": nested["metrics"],
        "quality": nested,
    }
    extracted = extract_grouping_quality(envelope)
    assert extracted is not None
    assert extracted["cluster_count"] == 2
    assert extracted["evaluated_records"] == 6
    assert extracted["metrics_complete"] is True
