from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from ankieterm_blocks.config_contracts import validate_block_config
from ankieterm_blocks.grouping_engine import (
    fit_grouping_encoder,
    fit_grouping_model,
    predict_grouping_labels,
    transform_grouping_encoder,
)
from survey_studio.ai import AIConfiguration, AIService, AIServiceError
from survey_studio.domain import SqlPlan


def _mixed_frame() -> pd.DataFrame:
    rng = np.random.default_rng(1234)
    parts: list[pd.DataFrame] = []
    for group, (x0, y0, label) in enumerate(((0.0, 0.0, "A"), (5.0, 5.0, "B"), (10.0, 0.0, "C"))):
        count = 16
        parts.append(
            pd.DataFrame(
                {
                    "x": rng.normal(x0, 0.25, count),
                    "y": rng.normal(y0, 0.25, count),
                    "segment": [label] * count,
                    "true_group": [group] * count,
                }
            )
        )
    frame = pd.concat(parts, ignore_index=True)
    frame.loc[3, "x"] = np.nan
    frame.loc[20, "segment"] = None
    return frame


def _base_config(**overrides):
    config = {
        "algorithm": "kmeans",
        "n_clusters": 3,
        "feature_columns": ["x", "y", "segment"],
        "exclude_columns": ["true_group"],
        "numeric_missing_strategy": "median",
        "categorical_missing_strategy": "constant",
        "categorical_missing_value": "<missing>",
        "categorical_encoding": "one_hot",
        "scale": True,
        "scaling_method": "standard",
        "distance_metric": "euclidean",
        "evaluation_distance_metric": "euclidean",
        "evaluation_metrics": ["silhouette", "calinski_harabasz", "davies_bouldin"],
        "seed": 42,
        "max_iter": 200,
        "initialization": "k-means++",
        "n_init": 10,
        "tolerance": 0.0001,
        "batch_size": 16,
        "linkage": "ward",
        "eps": 0.9,
        "min_samples": 3,
        "minkowski_p": 2.0,
        "birch_threshold": 0.5,
        "birch_branching_factor": 20,
        "auto_select_clusters": False,
        "min_clusters": 2,
        "max_clusters": 5,
        "selection_metric": "silhouette",
        "fallback_to_kmeans": True,
        "pycaret_estimator": "kmeans",
        "group_column": "_group_id",
    }
    config.update(overrides)
    return validate_block_config("grouping", config)


def test_grouping_contract_exposes_algorithm_distance_preprocessing_and_quality() -> None:
    config = _base_config(
        algorithm="agglomerative",
        linkage="average",
        distance_metric="cosine",
        scaling_method="robust",
        auto_select_clusters=True,
        min_clusters=2,
        max_clusters=4,
        selection_metric="davies_bouldin",
    )
    assert config["algorithm"] == "agglomerative"
    assert config["distance_metric"] == "cosine"
    assert config["linkage"] == "average"
    assert config["scaling_method"] == "robust"
    assert config["evaluation_metrics"] == ["silhouette", "calinski_harabasz", "davies_bouldin"]
    assert config["auto_select_clusters"] is True


def test_grouping_contract_normalises_scale_without_recursive_validation() -> None:
    disabled = validate_block_config("grouping", {"scale": False})
    assert disabled["scale"] is False
    assert disabled["scaling_method"] == "none"

    explicit_none = validate_block_config("grouping", {"scale": True, "scaling_method": "none"})
    assert explicit_none["scale"] is False
    assert explicit_none["scaling_method"] == "none"


@pytest.mark.parametrize(
    ("algorithm", "extra"),
    [
        ("kmeans", {}),
        ("mini_batch_kmeans", {"batch_size": 12}),
        ("agglomerative", {"linkage": "average", "distance_metric": "manhattan"}),
        ("dbscan", {"eps": 1.2, "min_samples": 2, "distance_metric": "euclidean"}),
        ("birch", {"birch_threshold": 0.45, "birch_branching_factor": 20}),
    ],
)
def test_native_grouping_algorithms_work_on_mixed_data(algorithm: str, extra: dict[str, object]) -> None:
    frame = _mixed_frame()
    config = _base_config(algorithm=algorithm, **extra)
    prepared = fit_grouping_encoder(frame, config["feature_columns"], config)
    fitted = fit_grouping_model(prepared.matrix, config)

    assert len(fitted.labels) == len(frame)
    assert fitted.model["estimator"] == algorithm
    assert fitted.quality["evaluated_records"] <= len(frame)
    assert fitted.quality["cluster_count"] >= 1
    assert prepared.encoder["format"] == "ankieterm.grouping.encoder.v2"
    assert prepared.encoded_columns


def test_grouping_can_select_group_count_and_reuse_predictable_model() -> None:
    frame = _mixed_frame()
    config = _base_config(
        algorithm="kmeans",
        auto_select_clusters=True,
        min_clusters=2,
        max_clusters=4,
        selection_metric="silhouette",
    )
    prepared = fit_grouping_encoder(frame, config["feature_columns"], config)
    fitted = fit_grouping_model(prepared.matrix, config)

    assert fitted.selected_n_clusters in {2, 3, 4}
    assert len(fitted.search_results) == 3
    model = {
        **fitted.model,
        "encoder": prepared.encoder,
        "distance_metric": "euclidean",
    }
    transformed = transform_grouping_encoder(frame, model["encoder"])
    predicted = predict_grouping_labels(transformed.matrix, model)
    assert predicted.shape == fitted.labels.shape
    assert np.array_equal(predicted, fitted.labels)


class _UnsupportedTemperatureError(RuntimeError):
    def __init__(self) -> None:
        super().__init__(
            "Error code: 400 - {'error': {'message': \"Unsupported parameter: 'temperature' is not supported with this model.\", "
            "'type': 'invalid_request_error', 'param': 'temperature', 'code': None}}"
        )
        self.body = {
            "message": "Unsupported parameter: 'temperature' is not supported with this model.",
            "type": "invalid_request_error",
            "param": "temperature",
            "code": None,
        }


class _FakeResponses:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def parse(self, **kwargs):
        self.calls.append(dict(kwargs))
        if "temperature" in kwargs:
            raise _UnsupportedTemperatureError()
        return SimpleNamespace(output_parsed=SqlPlan(explanation="ok", sql="SELECT * FROM data"))


class _FakeClient:
    def __init__(self) -> None:
        self.responses = _FakeResponses()


def test_openai_structured_call_retries_without_unsupported_temperature(monkeypatch) -> None:
    service = AIService(config=AIConfiguration(provider="openai", model="reasoning-test", api_key="test"))
    client = _FakeClient()
    monkeypatch.setattr(service, "_openai_client", lambda: client)

    first = service._structured_openai(SqlPlan, "system", "user")
    second = service._structured_openai(SqlPlan, "system", "user 2")

    assert first.sql == "SELECT * FROM data"
    assert second.sql == "SELECT * FROM data"
    assert len(client.responses.calls) == 3
    assert "temperature" in client.responses.calls[0]
    assert "temperature" not in client.responses.calls[1]
    # The capability discovery is cached; the next operation starts without
    # the rejected parameter instead of producing another HTTP 400.
    assert "temperature" not in client.responses.calls[2]


def test_openai_structured_call_does_not_retry_unrelated_bad_request(monkeypatch) -> None:
    class OtherError(RuntimeError):
        body = {
            "message": "Invalid schema",
            "type": "invalid_request_error",
            "param": "text_format",
        }

    class FailingResponses:
        def __init__(self) -> None:
            self.calls = 0

        def parse(self, **kwargs):
            self.calls += 1
            raise OtherError("invalid schema")

    client = SimpleNamespace(responses=FailingResponses())
    service = AIService(config=AIConfiguration(provider="openai", model="test", api_key="test"))
    monkeypatch.setattr(service, "_openai_client", lambda: client)

    with pytest.raises(AIServiceError, match="invalid schema"):
        service._structured_openai(SqlPlan, "system", "user")
    assert client.responses.calls == 1


def test_openai_ui_translator_retries_without_unsupported_temperature(monkeypatch) -> None:
    from core.i18n_autofill import OpenAITranslator

    class FakeResponse:
        def __init__(self, status_code: int, body: dict[str, object]) -> None:
            self.status_code = status_code
            self._body = body
            self.text = str(body)

        def json(self):
            return self._body

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(self.text)

    calls: list[dict[str, object]] = []

    def fake_post(url, *, headers, json, timeout):
        calls.append(dict(json))
        if "temperature" in json:
            return FakeResponse(
                400,
                {
                    "error": {
                        "message": "Unsupported parameter: 'temperature' is not supported with this model.",
                        "param": "temperature",
                    }
                },
            )
        return FakeResponse(200, {"choices": [{"message": {"content": "Przetłumaczono"}}]})

    monkeypatch.setattr("core.i18n_autofill.requests.post", fake_post)
    translator = OpenAITranslator(api_key="test", model="reasoning-test")
    assert translator.translate("Translate me", target_language="Polish") == "Przetłumaczono"
    assert len(calls) == 2
    assert "temperature" in calls[0]
    assert "temperature" not in calls[1]
