"""Native, UI-independent clustering engine for the Record Grouping block.

The block editor and runtime use this module directly.  The implementation is
purposefully generic: it knows only about typed tabular features and never
assumes survey-, customer- or respondent-specific column names.
"""

from __future__ import annotations

import math
import os
import warnings
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

from .grouping_quality import (
    GROUPING_METRIC_CONTRACT_VERSION,
    normalise_grouping_quality,
)


SUPPORTED_GROUPING_ALGORITHMS = (
    "kmeans",
    "mini_batch_kmeans",
    "agglomerative",
    "dbscan",
    "birch",
    "pycaret",
)
SUPPORTED_DISTANCE_METRICS = ("euclidean", "manhattan", "cosine", "chebyshev", "minkowski")
SUPPORTED_EVALUATION_METRICS = ("silhouette", "calinski_harabasz", "davies_bouldin")
SUPPORTED_SCALERS = ("standard", "minmax", "robust", "none")
SUPPORTED_CATEGORICAL_ENCODERS = ("one_hot", "ordinal")


@dataclass(slots=True)
class PreparedGroupingData:
    matrix: np.ndarray
    feature_columns: list[str]
    encoded_columns: list[str]
    encoder: dict[str, Any]


@dataclass(slots=True)
class GroupingFitResult:
    labels: np.ndarray
    model: dict[str, Any]
    quality: dict[str, Any]
    selected_n_clusters: int | None
    search_results: list[dict[str, Any]]


def _finite(value: Any, fallback: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return float(fallback)
    return number if math.isfinite(number) else float(fallback)


def _normalise_metric(metric: Any) -> str:
    value = str(metric or "euclidean").strip().casefold()
    aliases = {"l1": "manhattan", "cityblock": "manhattan", "l2": "euclidean"}
    value = aliases.get(value, value)
    return value if value in SUPPORTED_DISTANCE_METRICS else "euclidean"


def resolve_grouping_features(frame: pd.DataFrame, config: Mapping[str, Any]) -> list[str]:
    explicit = [str(value) for value in config.get("feature_columns", []) if str(value) in frame.columns]
    if explicit:
        return explicit
    excluded = {str(value) for value in config.get("exclude_columns", [])}
    return [str(column) for column in frame.columns if str(column) not in excluded]


def _numeric_fill(series: pd.Series, strategy: str) -> float:
    numeric = pd.to_numeric(series, errors="coerce")
    if strategy == "mean" and numeric.notna().any():
        return _finite(numeric.mean())
    if strategy == "zero":
        return 0.0
    return _finite(numeric.median()) if numeric.notna().any() else 0.0


def _scale_fit(values: np.ndarray, method: str) -> tuple[np.ndarray, dict[str, float]]:
    method = method if method in SUPPORTED_SCALERS else "standard"
    if method == "none":
        return values.astype(float), {"method": "none", "center": 0.0, "scale": 1.0}
    if method == "minmax":
        minimum = _finite(np.min(values)) if len(values) else 0.0
        maximum = _finite(np.max(values)) if len(values) else minimum
        width = maximum - minimum
        if abs(width) <= 1e-12:
            width = 1.0
        return (values - minimum) / width, {"method": method, "center": minimum, "scale": width}
    if method == "robust":
        median = _finite(np.median(values)) if len(values) else 0.0
        q1 = _finite(np.quantile(values, 0.25)) if len(values) else median
        q3 = _finite(np.quantile(values, 0.75)) if len(values) else median
        iqr = q3 - q1
        if abs(iqr) <= 1e-12:
            iqr = 1.0
        return (values - median) / iqr, {"method": method, "center": median, "scale": iqr}
    mean = _finite(np.mean(values)) if len(values) else 0.0
    std = _finite(np.std(values), 1.0) if len(values) else 1.0
    if abs(std) <= 1e-12:
        std = 1.0
    return (values - mean) / std, {"method": "standard", "center": mean, "scale": std}


def _scale_transform(values: np.ndarray, spec: Mapping[str, Any]) -> np.ndarray:
    method = str(spec.get("method") or "standard")
    if method == "none":
        return values.astype(float)
    center = _finite(spec.get("center"))
    scale = _finite(spec.get("scale"), 1.0)
    if abs(scale) <= 1e-12:
        scale = 1.0
    return (values - center) / scale


def fit_grouping_encoder(
    frame: pd.DataFrame,
    features: Sequence[str],
    config: Mapping[str, Any],
) -> PreparedGroupingData:
    selected = [str(column) for column in features if str(column) in frame.columns]
    if not selected:
        raise ValueError("Grouping requires at least one available feature column.")

    scale_enabled = bool(config.get("scale", True))
    scaling_method = str(config.get("scaling_method") or ("standard" if scale_enabled else "none"))
    if not scale_enabled:
        scaling_method = "none"
    if scaling_method not in SUPPORTED_SCALERS:
        scaling_method = "standard"
    categorical_encoding = str(config.get("categorical_encoding") or "one_hot")
    if categorical_encoding not in SUPPORTED_CATEGORICAL_ENCODERS:
        categorical_encoding = "one_hot"
    numeric_missing = str(config.get("numeric_missing_strategy") or "median")
    categorical_missing = str(config.get("categorical_missing_strategy") or "constant")
    missing_label = str(config.get("categorical_missing_value") or "<missing>")

    matrices: list[np.ndarray] = []
    encoded_columns: list[str] = []
    numeric_specs: dict[str, dict[str, Any]] = {}
    categorical_specs: dict[str, dict[str, Any]] = {}

    for column in selected:
        series = frame[column]
        is_numeric = pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series)
        if is_numeric:
            fill_value = _numeric_fill(series, numeric_missing)
            values = pd.to_numeric(series, errors="coerce").fillna(fill_value).to_numpy(dtype=float)
            transformed, scaling = _scale_fit(values, scaling_method)
            matrices.append(transformed.reshape(-1, 1))
            encoded_columns.append(column)
            numeric_specs[column] = {
                "fill_strategy": numeric_missing,
                "fill_value": fill_value,
                **scaling,
            }
            continue

        raw = series.astype("object")
        non_null = raw.dropna().astype(str)
        if categorical_missing == "most_frequent" and not non_null.empty:
            mode = non_null.mode()
            fill_value = str(mode.iloc[0]) if not mode.empty else missing_label
        else:
            fill_value = missing_label
        values = raw.where(raw.notna(), fill_value).astype(str)
        categories = sorted(values.drop_duplicates().tolist(), key=str.casefold) or [fill_value]
        if categorical_encoding == "ordinal":
            lookup = {value: index for index, value in enumerate(categories)}
            matrix = values.map(lookup).fillna(-1).to_numpy(dtype=float).reshape(-1, 1)
            matrices.append(matrix)
            encoded_columns.append(column)
        else:
            lookup = {value: index for index, value in enumerate(categories)}
            matrix = np.zeros((len(frame), len(categories)), dtype=float)
            for row_index, value in enumerate(values.tolist()):
                matrix[row_index, lookup.get(value, 0)] = 1.0
            matrices.append(matrix)
            encoded_columns.extend([f"{column}={category}" for category in categories])
        categorical_specs[column] = {
            "fill_strategy": categorical_missing,
            "fill_value": fill_value,
            "encoding": categorical_encoding,
            "categories": categories,
        }

    matrix = np.column_stack(matrices) if matrices else np.empty((len(frame), 0), dtype=float)
    encoder = {
        "format": "ankieterm.grouping.encoder.v2",
        "features": selected,
        "encoded_columns": encoded_columns,
        "numeric": numeric_specs,
        "categorical": categorical_specs,
        "scaling_method": scaling_method,
        "categorical_encoding": categorical_encoding,
    }
    return PreparedGroupingData(matrix, selected, encoded_columns, encoder)


def transform_grouping_encoder(frame: pd.DataFrame, model: Mapping[str, Any]) -> PreparedGroupingData:
    features = [str(value) for value in model.get("features", [])]
    numeric_specs = {str(key): dict(value) for key, value in dict(model.get("numeric", {})).items()}
    categorical_specs = {str(key): dict(value) for key, value in dict(model.get("categorical", {})).items()}
    matrices: list[np.ndarray] = []
    encoded_columns = [str(value) for value in model.get("encoded_columns", [])]

    for column in features:
        series = frame[column] if column in frame.columns else pd.Series([None] * len(frame), index=frame.index)
        if column in numeric_specs:
            spec = numeric_specs[column]
            fill_value = _finite(spec.get("fill_value"))
            values = pd.to_numeric(series, errors="coerce").fillna(fill_value).to_numpy(dtype=float)
            matrices.append(_scale_transform(values, spec).reshape(-1, 1))
            continue
        spec = categorical_specs.get(column, {})
        categories = [str(value) for value in spec.get("categories", [])] or [str(spec.get("fill_value") or "<missing>")]
        fill_value = str(spec.get("fill_value") or "<missing>")
        values = series.astype("object").where(series.notna(), fill_value).astype(str)
        encoding = str(spec.get("encoding") or "one_hot")
        lookup = {value: index for index, value in enumerate(categories)}
        if encoding == "ordinal":
            matrices.append(values.map(lookup).fillna(-1).to_numpy(dtype=float).reshape(-1, 1))
        else:
            matrix = np.zeros((len(frame), len(categories)), dtype=float)
            for row_index, value in enumerate(values.tolist()):
                if value in lookup:
                    matrix[row_index, lookup[value]] = 1.0
            matrices.append(matrix)

    joined = np.column_stack(matrices) if matrices else np.empty((len(frame), 0), dtype=float)
    return PreparedGroupingData(joined, features, encoded_columns, dict(model))



def grouping_native_thread_limit(
    record_count: int,
    config: Mapping[str, Any],
) -> int:
    """Resolve a small fit-only native thread limit for Windows/MKL safety.

    The limit is intentionally local to estimator fitting.  No persistent
    OMP/MKL environment variable is changed, so unrelated runtime operations
    keep their normal thread settings.
    """

    raw = config.get("native_thread_limit", 2)
    try:
        requested = max(1, int(raw))
    except (TypeError, ValueError):
        requested = 2
    try:
        chunk_size = max(
            1,
            int(config.get("native_thread_chunk_size", 256) or 256),
        )
    except (TypeError, ValueError):
        chunk_size = 256
    try:
        records = max(1, int(record_count))
    except (TypeError, ValueError):
        records = 1
    active_chunks = max(1, math.ceil(records / chunk_size))
    return max(1, min(requested, active_chunks))


@contextmanager
def grouping_native_thread_scope(
    record_count: int,
    config: Mapping[str, Any],
):
    """Limit BLAS/OpenMP threads only while a grouping estimator is fitting."""

    limit = grouping_native_thread_limit(record_count, config)
    try:
        from threadpoolctl import threadpool_limits
    except Exception:  # pragma: no cover - threadpoolctl is a runtime dependency
        yield limit
        return

    # Scikit-learn may still emit the well-known Windows/MKL warning while it
    # checks the pre-context runtime.  The exact warning is suppressed only in
    # this already-mitigated fit scope; all unrelated warnings remain visible.
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            message=r"KMeans is known to have a memory leak on Windows with MKL.*",
            category=UserWarning,
        )
        with threadpool_limits(limits=limit):
            yield limit


def _fit_predict_limited(
    estimator: Any,
    matrix: np.ndarray,
    config: Mapping[str, Any],
) -> tuple[np.ndarray, dict[str, Any]]:
    with grouping_native_thread_scope(len(matrix), config) as limit:
        labels = estimator.fit_predict(matrix)
    return np.asarray(labels), {
        "native_thread_limit": int(limit),
        "native_thread_scope": "fit_predict",
        "native_thread_controller": "threadpoolctl",
        "windows_mkl_mitigation": bool(os.name == "nt"),
    }

def _quality_score_for_selection(quality: Mapping[str, Any], metric: str) -> float | None:
    raw = quality.get(metric)
    if raw is None:
        return None
    score = _finite(raw, float("nan"))
    if not math.isfinite(score):
        return None
    return -score if metric == "davies_bouldin" else score


def evaluate_grouping(
    matrix: np.ndarray,
    labels: np.ndarray,
    *,
    metrics: Sequence[str] | None = None,
    distance_metric: str = "euclidean",
    engine: str = "",
    algorithm: str = "",
) -> dict[str, Any]:
    configured = [str(value) for value in (metrics or SUPPORTED_EVALUATION_METRICS)]
    configured = list(
        dict.fromkeys(value for value in configured if value in SUPPORTED_EVALUATION_METRICS)
    )
    # The stable core is always evaluated.  Older persisted configs often
    # listed only silhouette; V15 keeps those projects compatible while
    # publishing all three measures through one explicit contract.
    requested = list(SUPPORTED_EVALUATION_METRICS)
    labels = np.asarray(labels)
    noise_count = int(np.sum(labels == -1))
    mask = labels != -1
    clean_matrix = matrix[mask]
    clean_labels = labels[mask]
    unique = sorted(set(int(value) for value in clean_labels.tolist()))
    quality: dict[str, Any] = {
        "metric_contract_version": GROUPING_METRIC_CONTRACT_VERSION,
        "cluster_count": len(unique),
        "noise_count": noise_count,
        "evaluated_records": int(len(clean_matrix)),
        "distance_metric": _normalise_metric(distance_metric),
        "configured_metrics": list(configured),
        "requested_metrics": list(requested),
        "engine": str(engine or ""),
        "algorithm": str(algorithm or ""),
    }
    for metric in SUPPORTED_EVALUATION_METRICS:
        quality[metric] = None

    if len(unique) < 2 or len(clean_matrix) <= len(unique):
        quality["evaluation_note"] = (
            "At least two non-noise clusters and more records than clusters are required."
        )
        return normalise_grouping_quality(quality, engine=engine, algorithm=algorithm)

    try:
        from sklearn.metrics import (
            calinski_harabasz_score,
            davies_bouldin_score,
            silhouette_score,
        )
    except Exception as exc:  # pragma: no cover - dependency error is reported at runtime
        quality["evaluation_note"] = f"scikit-learn metrics unavailable: {exc}"
        return normalise_grouping_quality(quality, engine=engine, algorithm=algorithm)

    try:
        quality["silhouette"] = float(
            silhouette_score(
                clean_matrix,
                clean_labels,
                metric=_normalise_metric(distance_metric),
            )
        )
    except Exception as exc:
        quality["silhouette_error"] = str(exc)

    try:
        quality["calinski_harabasz"] = float(
            calinski_harabasz_score(clean_matrix, clean_labels)
        )
    except Exception as exc:
        quality["calinski_harabasz_error"] = str(exc)

    try:
        quality["davies_bouldin"] = float(
            davies_bouldin_score(clean_matrix, clean_labels)
        )
    except Exception as exc:
        quality["davies_bouldin_error"] = str(exc)

    return normalise_grouping_quality(quality, engine=engine, algorithm=algorithm)

def _fit_single_algorithm(
    matrix: np.ndarray,
    config: Mapping[str, Any],
    *,
    n_clusters: int | None = None,
) -> tuple[np.ndarray, dict[str, Any]]:
    algorithm = str(config.get("algorithm") or "kmeans").casefold()
    clusters = max(2, int(n_clusters if n_clusters is not None else config.get("n_clusters", 3)))
    seed = int(config.get("seed", 42))
    max_iter = max(10, int(config.get("max_iter", 200)))
    metric = _normalise_metric(config.get("distance_metric"))
    try:
        from sklearn.cluster import AgglomerativeClustering, Birch, DBSCAN, KMeans, MiniBatchKMeans
    except Exception as exc:  # pragma: no cover
        raise RuntimeError("Record Grouping algorithms require scikit-learn.") from exc

    if algorithm == "kmeans":
        estimator = KMeans(
            n_clusters=min(clusters, len(matrix)),
            init=str(config.get("initialization") or "k-means++"),
            n_init=max(1, int(config.get("n_init", 10))),
            max_iter=max_iter,
            tol=max(float(config.get("tolerance", 1e-4)), 1e-12),
            random_state=seed,
        )
        labels, thread_metadata = _fit_predict_limited(estimator, matrix, config)
        model = {
            "estimator": "kmeans",
            "centers": estimator.cluster_centers_.tolist(),
            "inertia": float(estimator.inertia_),
            "iterations": int(estimator.n_iter_),
            "predictable": True,
            **thread_metadata,
        }
        return labels.astype(int), model

    if algorithm == "mini_batch_kmeans":
        estimator = MiniBatchKMeans(
            n_clusters=min(clusters, len(matrix)),
            init=str(config.get("initialization") or "k-means++"),
            n_init=max(1, int(config.get("n_init", 10))),
            max_iter=max_iter,
            tol=max(float(config.get("tolerance", 1e-4)), 0.0),
            batch_size=max(10, int(config.get("batch_size", 256))),
            random_state=seed,
        )
        labels, thread_metadata = _fit_predict_limited(estimator, matrix, config)
        return labels.astype(int), {
            "estimator": "mini_batch_kmeans",
            "centers": estimator.cluster_centers_.tolist(),
            "inertia": float(estimator.inertia_),
            "iterations": int(estimator.n_iter_),
            "predictable": True,
            **thread_metadata,
        }

    if algorithm == "agglomerative":
        linkage = str(config.get("linkage") or "ward")
        effective_metric = "euclidean" if linkage == "ward" else metric
        estimator = AgglomerativeClustering(
            n_clusters=min(clusters, len(matrix)),
            metric=effective_metric,
            linkage=linkage,
        )
        labels = estimator.fit_predict(matrix)
        return labels.astype(int), {
            "estimator": "agglomerative",
            "metric": effective_metric,
            "linkage": linkage,
            "predictable": False,
        }

    if algorithm == "dbscan":
        kwargs: dict[str, Any] = {
            "eps": max(float(config.get("eps", 0.5)), 1e-12),
            "min_samples": max(2, int(config.get("min_samples", 5))),
            "metric": metric,
        }
        if metric == "minkowski":
            kwargs["p"] = max(float(config.get("minkowski_p", 2.0)), 1.0)
        estimator = DBSCAN(**kwargs)
        labels = estimator.fit_predict(matrix)
        return labels.astype(int), {
            "estimator": "dbscan",
            "metric": metric,
            "eps": kwargs["eps"],
            "min_samples": kwargs["min_samples"],
            "predictable": False,
        }

    if algorithm == "birch":
        estimator = Birch(
            threshold=max(float(config.get("birch_threshold", 0.5)), 1e-12),
            branching_factor=max(2, int(config.get("birch_branching_factor", 50))),
            n_clusters=min(clusters, len(matrix)),
        )
        labels = estimator.fit_predict(matrix)
        # Cluster centroids provide a deterministic assignment rule for later records.
        centers = np.vstack([matrix[labels == value].mean(axis=0) for value in sorted(set(labels.tolist()))])
        return labels.astype(int), {
            "estimator": "birch",
            "centers": centers.tolist(),
            "threshold": float(config.get("birch_threshold", 0.5)),
            "branching_factor": int(config.get("birch_branching_factor", 50)),
            "predictable": True,
        }

    raise ValueError(f"Unsupported native grouping algorithm: {algorithm}")


def fit_grouping_model(matrix: np.ndarray, config: Mapping[str, Any]) -> GroupingFitResult:
    if matrix.ndim != 2 or len(matrix) == 0 or matrix.shape[1] == 0:
        raise ValueError("Record Grouping requires a non-empty two-dimensional feature matrix.")
    algorithm = str(config.get("algorithm") or "kmeans").casefold()
    metrics = [str(value) for value in config.get("evaluation_metrics", SUPPORTED_EVALUATION_METRICS)]
    evaluation_metric = _normalise_metric(config.get("evaluation_distance_metric") or config.get("distance_metric"))
    auto_select = bool(config.get("auto_select_clusters", False)) and algorithm not in {"dbscan", "pycaret"}
    search_results: list[dict[str, Any]] = []
    selected_clusters: int | None = None

    if auto_select:
        low = max(2, int(config.get("min_clusters", 2)))
        high = max(low, int(config.get("max_clusters", max(low, int(config.get("n_clusters", 3))))))
        high = min(high, max(2, len(matrix) - 1))
        selection_metric = str(config.get("selection_metric") or "silhouette")
        best_score: float | None = None
        best_labels: np.ndarray | None = None
        best_model: dict[str, Any] | None = None
        for candidate in range(low, high + 1):
            labels, model = _fit_single_algorithm(matrix, config, n_clusters=candidate)
            quality = evaluate_grouping(
                matrix,
                labels,
                metrics=metrics,
                distance_metric=evaluation_metric,
                engine=algorithm,
                algorithm=algorithm,
            )
            score = _quality_score_for_selection(quality, selection_metric)
            search_results.append({"n_clusters": candidate, "score": score, "quality": quality})
            if score is not None and (best_score is None or score > best_score):
                best_score = score
                best_labels = labels
                best_model = model
                selected_clusters = candidate
        if best_labels is not None and best_model is not None:
            quality = evaluate_grouping(
                matrix,
                best_labels,
                metrics=metrics,
                distance_metric=evaluation_metric,
                engine=algorithm,
                algorithm=algorithm,
            )
            best_model["selected_n_clusters"] = selected_clusters
            best_model["selection_metric"] = selection_metric
            return GroupingFitResult(best_labels, best_model, quality, selected_clusters, search_results)

    labels, model = _fit_single_algorithm(matrix, config)
    quality = evaluate_grouping(
        matrix,
        labels,
        metrics=metrics,
        distance_metric=evaluation_metric,
        engine=algorithm,
        algorithm=algorithm,
    )
    if algorithm != "dbscan":
        selected_clusters = int(config.get("n_clusters", 3))
    return GroupingFitResult(labels, model, quality, selected_clusters, search_results)


def predict_grouping_labels(matrix: np.ndarray, model: Mapping[str, Any]) -> np.ndarray:
    centers = np.asarray(model.get("centers", []), dtype=float)
    if centers.ndim != 2 or not len(centers):
        raise ValueError(
            "The connected grouping model does not support prediction for new records. "
            "Use KMeans, MiniBatch KMeans or Birch, or disconnect the model and refit the grouping block."
        )
    if matrix.shape[1] != centers.shape[1]:
        raise ValueError("Dataset and grouping model have incompatible encoded feature dimensions.")
    metric = _normalise_metric(model.get("distance_metric") or "euclidean")
    try:
        from sklearn.metrics import pairwise_distances_argmin
    except Exception as exc:  # pragma: no cover
        raise RuntimeError("Prediction with a grouping model requires scikit-learn.") from exc
    return pairwise_distances_argmin(matrix, centers, metric=metric).astype(int)


__all__ = [
    "GroupingFitResult",
    "PreparedGroupingData",
    "SUPPORTED_CATEGORICAL_ENCODERS",
    "SUPPORTED_DISTANCE_METRICS",
    "SUPPORTED_EVALUATION_METRICS",
    "SUPPORTED_GROUPING_ALGORITHMS",
    "SUPPORTED_SCALERS",
    "evaluate_grouping",
    "fit_grouping_encoder",
    "fit_grouping_model",
    "grouping_native_thread_limit",
    "grouping_native_thread_scope",
    "normalise_grouping_quality",
    "predict_grouping_labels",
    "resolve_grouping_features",
    "transform_grouping_encoder",
]
