"""Generic feature encoding, clustering and explainable record matching.

The implementation deliberately avoids respondent-specific field names. A semantic
feature schema supplied by the reusable definition decides which columns are
identifiers, anchors, complementary dimensions and ordinary similarity features.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd


@dataclass(slots=True)
class EncodedFrame:
    matrix: np.ndarray
    encoded_columns: list[str]
    feature_slices: dict[str, list[int]]
    model: dict[str, Any]


def _finite(value: float, fallback: float = 0.0) -> float:
    return float(value) if math.isfinite(float(value)) else float(fallback)



def _categorical_text_values(series: pd.Series, label: str = "<missing>") -> pd.Series:
    """Convert a series to text without assigning a new Pandas category."""

    if isinstance(series.dtype, pd.CategoricalDtype):
        working = series.astype("object")
        return working.where(working.notna(), label).astype(str)
    try:
        return series.fillna(label).astype(str)
    except (TypeError, ValueError):
        working = series.astype("object")
        return working.where(working.notna(), label).astype(str)


def fit_encoder(frame: pd.DataFrame, features: Iterable[str]) -> EncodedFrame:
    selected = [str(column) for column in features if str(column) in frame.columns]
    if not selected:
        raise ValueError("Feature schema does not reference any available column.")

    matrices: list[np.ndarray] = []
    encoded_columns: list[str] = []
    feature_slices: dict[str, list[int]] = {}
    numeric: dict[str, dict[str, float]] = {}
    categorical: dict[str, list[str]] = {}
    offset = 0

    for column in selected:
        series = frame[column]
        if pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series):
            values = pd.to_numeric(series, errors="coerce")
            median = _finite(float(values.median())) if values.notna().any() else 0.0
            filled = values.fillna(median).to_numpy(dtype=float)
            mean = _finite(float(np.mean(filled))) if len(filled) else 0.0
            std = _finite(float(np.std(filled))) if len(filled) else 1.0
            if std <= 1e-12:
                std = 1.0
            matrix = ((filled - mean) / std).reshape(-1, 1)
            matrices.append(matrix)
            encoded_columns.append(column)
            feature_slices[column] = [offset]
            offset += 1
            numeric[column] = {"median": median, "mean": mean, "std": std}
        else:
            values = _categorical_text_values(series)
            categories = sorted(values.drop_duplicates().tolist(), key=str.casefold)
            if not categories:
                categories = ["<missing>"]
            matrix = np.zeros((len(frame), len(categories)), dtype=float)
            index = {value: idx for idx, value in enumerate(categories)}
            for row_index, value in enumerate(values):
                matrix[row_index, index.get(value, 0)] = 1.0
            matrices.append(matrix)
            indexes = list(range(offset, offset + len(categories)))
            feature_slices[column] = indexes
            encoded_columns.extend([f"{column}={category}" for category in categories])
            offset += len(categories)
            categorical[column] = categories

    joined = np.column_stack(matrices) if matrices else np.empty((len(frame), 0), dtype=float)
    model = {
        "format": "ankieterm.encoder.v1",
        "features": selected,
        "numeric": numeric,
        "categorical": categorical,
        "encoded_columns": encoded_columns,
        "feature_slices": feature_slices,
    }
    return EncodedFrame(joined, encoded_columns, feature_slices, model)


def transform_with_encoder(frame: pd.DataFrame, model: Mapping[str, Any]) -> EncodedFrame:
    features = [str(value) for value in model.get("features", [])]
    numeric = dict(model.get("numeric", {}))
    categorical = {str(key): [str(value) for value in values] for key, values in dict(model.get("categorical", {})).items()}
    matrices: list[np.ndarray] = []
    encoded_columns = [str(value) for value in model.get("encoded_columns", [])]
    feature_slices = {
        str(key): [int(value) for value in values]
        for key, values in dict(model.get("feature_slices", {})).items()
    }
    for column in features:
        series = frame[column] if column in frame.columns else pd.Series([None] * len(frame), index=frame.index)
        if column in numeric:
            spec = numeric[column]
            median = float(spec.get("median", 0.0))
            mean = float(spec.get("mean", 0.0))
            std = float(spec.get("std", 1.0)) or 1.0
            values = pd.to_numeric(series, errors="coerce").fillna(median).to_numpy(dtype=float)
            matrices.append(((values - mean) / std).reshape(-1, 1))
        else:
            categories = categorical.get(column, ["<missing>"])
            values = _categorical_text_values(series)
            matrix = np.zeros((len(frame), len(categories)), dtype=float)
            index = {value: idx for idx, value in enumerate(categories)}
            for row_index, value in enumerate(values):
                if value in index:
                    matrix[row_index, index[value]] = 1.0
            matrices.append(matrix)
    joined = np.column_stack(matrices) if matrices else np.empty((len(frame), 0), dtype=float)
    return EncodedFrame(joined, encoded_columns, feature_slices, dict(model))


def fit_kmeans(matrix: np.ndarray, *, clusters: int, seed: int = 42, max_iter: int = 200) -> tuple[np.ndarray, np.ndarray, float]:
    if matrix.ndim != 2 or len(matrix) == 0:
        raise ValueError("KMeans requires a non-empty two-dimensional matrix.")
    k = max(1, min(int(clusters), len(matrix)))
    rng = np.random.default_rng(int(seed))
    # k-means++ initialization.
    centers = [matrix[int(rng.integers(0, len(matrix)))].copy()]
    while len(centers) < k:
        distances = np.min(
            np.stack([np.sum((matrix - center) ** 2, axis=1) for center in centers], axis=1),
            axis=1,
        )
        total = float(distances.sum())
        if total <= 1e-15:
            candidates = [idx for idx in range(len(matrix)) if not any(np.allclose(matrix[idx], c) for c in centers)]
            centers.append(matrix[candidates[0] if candidates else len(centers) % len(matrix)].copy())
        else:
            centers.append(matrix[int(rng.choice(len(matrix), p=distances / total))].copy())
    center_matrix = np.vstack(centers)
    labels = np.zeros(len(matrix), dtype=int)
    for _ in range(max(1, int(max_iter))):
        distance_matrix = np.stack([np.sum((matrix - center) ** 2, axis=1) for center in center_matrix], axis=1)
        new_labels = np.argmin(distance_matrix, axis=1)
        new_centers = center_matrix.copy()
        for cluster_id in range(k):
            members = matrix[new_labels == cluster_id]
            if len(members):
                new_centers[cluster_id] = members.mean(axis=0)
        if np.array_equal(labels, new_labels) and np.allclose(center_matrix, new_centers, atol=1e-8):
            labels = new_labels
            center_matrix = new_centers
            break
        labels = new_labels
        center_matrix = new_centers
    inertia = float(np.sum((matrix - center_matrix[labels]) ** 2))
    return labels, center_matrix, inertia


def predict_kmeans(matrix: np.ndarray, centers: np.ndarray) -> np.ndarray:
    if matrix.ndim != 2 or centers.ndim != 2 or matrix.shape[1] != centers.shape[1]:
        raise ValueError("Dataset and clustering model have incompatible feature dimensions.")
    distances = np.stack([np.sum((matrix - center) ** 2, axis=1) for center in centers], axis=1)
    return np.argmin(distances, axis=1)


def grouping_statistics(frame: pd.DataFrame, labels: np.ndarray, features: list[str]) -> dict[str, Any]:
    working = frame.copy()
    working["_group_id"] = labels.astype(int)
    groups: list[dict[str, Any]] = []
    for group_id, subset in working.groupby("_group_id", observed=True):
        profile: dict[str, Any] = {"group_id": int(group_id), "record_count": int(len(subset)), "features": {}}
        for feature in features:
            if feature not in subset.columns:
                continue
            series = subset[feature]
            if pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series):
                numeric = pd.to_numeric(series, errors="coerce").dropna()
                profile["features"][feature] = {
                    "kind": "numeric",
                    "mean": _finite(float(numeric.mean())) if len(numeric) else None,
                    "median": _finite(float(numeric.median())) if len(numeric) else None,
                    "min": _finite(float(numeric.min())) if len(numeric) else None,
                    "max": _finite(float(numeric.max())) if len(numeric) else None,
                }
            else:
                mode = series.dropna().astype(str).mode()
                profile["features"][feature] = {
                    "kind": "categorical",
                    "dominant": mode.iloc[0] if not mode.empty else None,
                    "unique": int(series.nunique(dropna=True)),
                }
        groups.append(profile)
    return {"group_count": len(groups), "groups": groups}


def _cosine_rows(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms <= 1e-12] = 1.0
    normalized = matrix / norms
    values = normalized @ normalized.T
    return np.clip(values, -1.0, 1.0)


def _cosine_cross(left: np.ndarray, right: np.ndarray) -> np.ndarray:
    """Return cosine similarities between every left and right row.

    The helper is intentionally separate from :func:`_cosine_rows` because a
    client/profile query is not required to be one of the candidate records.
    """

    left_norms = np.linalg.norm(left, axis=1, keepdims=True)
    right_norms = np.linalg.norm(right, axis=1, keepdims=True)
    left_norms[left_norms <= 1e-12] = 1.0
    right_norms[right_norms <= 1e-12] = 1.0
    values = (left / left_norms) @ (right / right_norms).T
    return np.clip(values, -1.0, 1.0)


def _feature_similarity(encoded: EncodedFrame, left: int, right: int, feature: str) -> float:
    indexes = encoded.feature_slices.get(feature, [])
    if not indexes:
        return 0.0
    a = encoded.matrix[left, indexes]
    b = encoded.matrix[right, indexes]
    distance = float(np.linalg.norm(a - b))
    # Numeric standardized values and one-hot categorical values both map to a
    # smooth, bounded score with this exponential kernel.
    return float(math.exp(-distance))


def _feature_similarity_cross(
    encoded: EncodedFrame,
    query_row: int,
    candidate_row: int,
    feature: str,
    *,
    candidate_offset: int,
) -> float:
    indexes = encoded.feature_slices.get(feature, [])
    if not indexes:
        return 0.0
    query_values = encoded.matrix[query_row, indexes]
    candidate_values = encoded.matrix[candidate_offset + candidate_row, indexes]
    distance = float(np.linalg.norm(query_values - candidate_values))
    return float(math.exp(-distance))




def _pairwise_feature_similarity(left: np.ndarray, right: np.ndarray) -> np.ndarray:
    """Return the exact ``exp(-euclidean_distance)`` score for all row pairs.

    The previous implementation calculated every pair in Python.  A 480-row
    project therefore performed hundreds of thousands of tiny NumPy calls and
    appeared frozen at 75% while the matching block was still working.  The
    squared-distance identity keeps the same scoring formula but delegates the
    heavy work to vectorized BLAS operations.  Only one feature matrix is kept
    at a time, so the configured 2,000-record safety limit remains practical.
    """

    if left.ndim != 2 or right.ndim != 2 or left.shape[1] != right.shape[1]:
        raise ValueError("Feature matrices have incompatible dimensions.")
    left_sq = np.sum(left * left, axis=1, keepdims=True)
    right_sq = np.sum(right * right, axis=1, keepdims=True).T
    squared = left_sq + right_sq - 2.0 * (left @ right.T)
    # Floating-point matrix multiplication can produce tiny negative values.
    np.maximum(squared, 0.0, out=squared)
    np.sqrt(squared, out=squared)
    np.negative(squared, out=squared)
    np.exp(squared, out=squared)
    return squared


def _feature_similarity_matrix(
    encoded: EncodedFrame,
    feature: str,
    *,
    left_rows: slice | np.ndarray | list[int] | None = None,
    right_rows: slice | np.ndarray | list[int] | None = None,
) -> np.ndarray:
    indexes = encoded.feature_slices.get(feature, [])
    left_index = slice(None) if left_rows is None else left_rows
    right_index = slice(None) if right_rows is None else right_rows
    left = encoded.matrix[left_index][:, indexes] if indexes else np.empty((len(encoded.matrix[left_index]), 0))
    right = encoded.matrix[right_index][:, indexes] if indexes else np.empty((len(encoded.matrix[right_index]), 0))
    if not indexes:
        return np.zeros((len(left), len(right)), dtype=float)
    return _pairwise_feature_similarity(left, right)


def _score_matrices(
    overall: np.ndarray,
    encoded: EncodedFrame,
    *,
    anchors: list[str],
    complements: list[str],
    strategy: str,
    mixed_similarity_weight: float,
    left_rows: slice | np.ndarray | list[int] | None = None,
    right_rows: slice | np.ndarray | list[int] | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Build anchor, diversity, complementarity and final score matrices."""

    if anchors:
        anchor_score = np.zeros_like(overall, dtype=float)
        for feature in anchors:
            anchor_score += _feature_similarity_matrix(
                encoded, feature, left_rows=left_rows, right_rows=right_rows
            )
        anchor_score /= float(len(anchors))
    else:
        anchor_score = overall.copy()

    if complements:
        complement_similarity = np.zeros_like(overall, dtype=float)
        for feature in complements:
            complement_similarity += _feature_similarity_matrix(
                encoded, feature, left_rows=left_rows, right_rows=right_rows
            )
        complement_similarity /= float(len(complements))
        diversity_score = 1.0 - complement_similarity
    else:
        diversity_score = 1.0 - overall

    complementary = 0.65 * anchor_score + 0.35 * diversity_score
    if strategy == "similar":
        final = overall.copy()
    elif strategy == "complementary":
        final = complementary.copy()
    else:
        weight = min(1.0, max(0.0, float(mixed_similarity_weight)))
        final = weight * overall + (1.0 - weight) * complementary
    return anchor_score, diversity_score, complementary, final

def _identity_values(
    frame: pd.DataFrame,
    *,
    id_column: str | None,
    name_column: str | None,
    fallback_prefix: str,
) -> tuple[list[str], list[str]]:
    if id_column and id_column in frame.columns:
        ids = frame[id_column].fillna("").astype(str).tolist()
    else:
        ids = [f"{fallback_prefix}{index}" for index in frame.index]
    if name_column and name_column in frame.columns:
        names = frame[name_column].fillna("").astype(str).tolist()
    else:
        names = list(ids)
    return ids, names


def rank_queries_against_candidates(
    candidates: pd.DataFrame,
    queries: pd.DataFrame,
    *,
    feature_columns: list[str],
    candidate_id_column: str | None = None,
    candidate_name_column: str | None = None,
    query_id_column: str | None = None,
    query_name_column: str | None = None,
    strategy: str = "similar",
    anchor_features: list[str] | None = None,
    complementary_features: list[str] | None = None,
    mixed_similarity_weight: float = 0.65,
    top_n_per_query: int = 5,
    group_column: str | None = None,
    candidate_group_column: str | None = None,
    query_group_column: str | None = None,
    same_group_only: bool = False,
    exclude_same_id: bool = True,
    minimum_score: float = 0.0,
    carry_candidate_columns: list[str] | None = None,
    include_candidate_columns: list[str] | None = None,
    include_query_columns: list[str] | None = None,
    max_candidates: int = 2000,
    max_queries: int = 1000,
) -> pd.DataFrame:
    """Rank candidate records for one or more external client profiles.

    Scoring is vectorized across each query/candidate matrix.  Detailed feature
    explanations are calculated only for the final Top-N pairs, preserving the
    previous output contract without the apparent 75% runtime freeze.
    """

    if candidates.empty:
        raise ValueError("Candidate dataset is empty.")
    if queries.empty:
        raise ValueError("Query/client dataset is empty.")
    if len(candidates) > int(max_candidates):
        raise ValueError(
            f"Matching is limited to {max_candidates} candidate records per execution; filter the dataset first."
        )
    if len(queries) > int(max_queries):
        raise ValueError(
            f"Matching is limited to {max_queries} client/query records per execution; split the query dataset first."
        )

    strategy = str(strategy or "similar").lower()
    if strategy not in {"similar", "complementary", "mixed"}:
        raise ValueError("Strategy must be similar, complementary or mixed.")

    features = [
        str(column)
        for column in feature_columns
        if str(column) in candidates.columns or str(column) in queries.columns
    ]
    if not features:
        raise ValueError("Matching requires at least one feature available in candidates or client queries.")

    candidate_work = candidates.copy().reset_index(drop=True)
    query_work = queries.copy().reset_index(drop=True)
    for feature in features:
        if feature not in candidate_work.columns:
            candidate_work[feature] = None
        if feature not in query_work.columns:
            query_work[feature] = None

    combined = pd.concat(
        [query_work[features], candidate_work[features]],
        ignore_index=True,
        sort=False,
    )
    encoded = fit_encoder(combined, features)
    query_count = len(query_work)
    candidate_count = len(candidate_work)
    query_rows = slice(0, query_count)
    candidate_rows = slice(query_count, query_count + candidate_count)
    query_matrix = encoded.matrix[query_rows]
    candidate_matrix = encoded.matrix[candidate_rows]
    overall = (_cosine_cross(query_matrix, candidate_matrix) + 1.0) / 2.0

    anchors = [feature for feature in (anchor_features or []) if feature in encoded.feature_slices]
    complements = [feature for feature in (complementary_features or []) if feature in encoded.feature_slices]
    anchor_matrix, diversity_matrix, complementary_matrix, final_matrix = _score_matrices(
        overall,
        encoded,
        anchors=anchors,
        complements=complements,
        strategy=strategy,
        mixed_similarity_weight=mixed_similarity_weight,
        left_rows=query_rows,
        right_rows=candidate_rows,
    )

    candidate_ids, candidate_names = _identity_values(
        candidate_work,
        id_column=candidate_id_column,
        name_column=candidate_name_column,
        fallback_prefix="candidate_",
    )
    query_ids, query_names = _identity_values(
        query_work,
        id_column=query_id_column,
        name_column=query_name_column,
        fallback_prefix="query_",
    )

    valid = np.ones((query_count, candidate_count), dtype=bool)
    if exclude_same_id:
        valid &= np.asarray(query_ids, dtype=object)[:, None] != np.asarray(candidate_ids, dtype=object)[None, :]

    candidate_group_column = candidate_group_column or group_column
    query_group_column = query_group_column or group_column
    if same_group_only:
        if not candidate_group_column or candidate_group_column not in candidate_work.columns:
            raise ValueError("Same-group matching requires a candidate group column.")
        query_group_column = query_group_column or candidate_group_column
        if query_group_column not in query_work.columns:
            raise ValueError("Same-group matching requires the group column in the client/query dataset.")
        query_groups = query_work[query_group_column].to_numpy(dtype=object)
        candidate_groups = candidate_work[candidate_group_column].to_numpy(dtype=object)
        query_non_null = ~pd.isna(query_groups)
        candidate_non_null = ~pd.isna(candidate_groups)
        group_equal = (
            np.asarray([str(value) for value in query_groups], dtype=object)[:, None]
            == np.asarray([str(value) for value in candidate_groups], dtype=object)[None, :]
        )
        valid &= query_non_null[:, None] & candidate_non_null[None, :] & group_equal

    minimum = min(1.0, max(0.0, float(minimum_score)))
    valid &= final_matrix >= minimum
    carry_columns = [
        str(column)
        for column in (include_candidate_columns or carry_candidate_columns or [])
        if str(column) in candidate_work.columns
    ]
    query_carry_columns = [
        str(column)
        for column in (include_query_columns or [])
        if str(column) in query_work.columns
    ]
    candidate_carry = {column: candidate_work[column].tolist() for column in carry_columns}
    query_carry = {column: query_work[column].tolist() for column in query_carry_columns}
    top_n = max(1, int(top_n_per_query))
    records: list[dict[str, Any]] = []

    for query_index in range(query_count):
        candidate_indexes = np.flatnonzero(valid[query_index]).tolist()
        candidate_indexes.sort(
            key=lambda index: (float(final_matrix[query_index, index]), candidate_names[index]),
            reverse=True,
        )
        for rank, candidate_index in enumerate(candidate_indexes[:top_n], start=1):
            per_feature = {
                feature: _feature_similarity_cross(
                    encoded,
                    query_index,
                    candidate_index,
                    feature,
                    candidate_offset=query_count,
                )
                for feature in features
                if feature in encoded.feature_slices
            }
            common = sorted(per_feature, key=lambda feature: per_feature[feature], reverse=True)[:3]
            differing = sorted(per_feature, key=lambda feature: per_feature[feature])[:3]
            row: dict[str, Any] = {
                "source_record": query_ids[query_index],
                "source_name": query_names[query_index],
                "candidate_record": candidate_ids[candidate_index],
                "candidate_name": candidate_names[candidate_index],
                "ranking": rank,
                "similarity": round(float(overall[query_index, candidate_index]), 6),
                "complementarity": round(float(complementary_matrix[query_index, candidate_index]), 6),
                "final_score": round(float(final_matrix[query_index, candidate_index]), 6),
                "common_features": ", ".join(common),
                "complementary_features": ", ".join(differing),
                "explanation": (
                    f"strategy={strategy}; anchors={anchor_matrix[query_index, candidate_index]:.3f}; "
                    f"diversity={diversity_matrix[query_index, candidate_index]:.3f}"
                ),
            }
            for column in carry_columns:
                row[f"candidate_{column}"] = candidate_carry[column][candidate_index]
            for column in query_carry_columns:
                row[f"source_{column}"] = query_carry[column][query_index]
            records.append(row)

    base_columns = [
        "source_record",
        "source_name",
        "candidate_record",
        "candidate_name",
        "ranking",
        "similarity",
        "complementarity",
        "final_score",
        "common_features",
        "complementary_features",
        "explanation",
    ]
    return pd.DataFrame(
        records,
        columns=[
            *base_columns,
            *[f"source_{column}" for column in query_carry_columns],
            *[f"candidate_{column}" for column in carry_columns],
        ],
    )


def rank_record_pairs(
    frame: pd.DataFrame,
    *,
    feature_columns: list[str],
    id_column: str | None = None,
    name_column: str | None = None,
    strategy: str = "similar",
    anchor_features: list[str] | None = None,
    complementary_features: list[str] | None = None,
    mixed_similarity_weight: float = 0.65,
    top_n_per_record: int = 5,
    group_column: str | None = None,
    same_group_only: bool = False,
    max_records: int = 2000,
) -> pd.DataFrame:
    if len(frame) > max_records:
        raise ValueError(f"Matching is limited to {max_records} records per execution; filter the dataset first.")
    strategy = str(strategy or "similar").lower()
    if strategy not in {"similar", "complementary", "mixed"}:
        raise ValueError("Strategy must be similar, complementary or mixed.")
    encoded = fit_encoder(frame, feature_columns)
    overall = (_cosine_rows(encoded.matrix) + 1.0) / 2.0
    anchors = [feature for feature in (anchor_features or []) if feature in encoded.feature_slices]
    complements = [feature for feature in (complementary_features or []) if feature in encoded.feature_slices]
    anchor_matrix, diversity_matrix, complementary_matrix, final_matrix = _score_matrices(
        overall,
        encoded,
        anchors=anchors,
        complements=complements,
        strategy=strategy,
        mixed_similarity_weight=mixed_similarity_weight,
    )

    row_count = len(frame)
    ids = (
        frame[id_column].astype(str).tolist()
        if id_column and id_column in frame.columns
        else [str(index) for index in frame.index]
    )
    names = (
        frame[name_column].astype(str).tolist()
        if name_column and name_column in frame.columns
        else ids
    )
    valid = np.ones((row_count, row_count), dtype=bool)
    np.fill_diagonal(valid, False)
    if same_group_only:
        if not group_column or group_column not in frame.columns:
            raise ValueError("Same-group matching requires an available group column.")
        # Preserve the historical all-record behaviour: two missing group values
        # compare as the same string and may therefore be paired.
        groups = np.asarray([str(value) for value in frame[group_column].tolist()], dtype=object)
        valid &= groups[:, None] == groups[None, :]

    features = [feature for feature in feature_columns if feature in encoded.feature_slices]
    top_n = max(1, int(top_n_per_record))
    records: list[dict[str, Any]] = []
    for left in range(row_count):
        candidate_indexes = np.flatnonzero(valid[left]).tolist()
        candidate_indexes.sort(
            key=lambda right: (float(final_matrix[left, right]), names[right]),
            reverse=True,
        )
        for rank, right in enumerate(candidate_indexes[:top_n], start=1):
            per_feature = {
                feature: _feature_similarity(encoded, left, right, feature)
                for feature in features
            }
            common = sorted(per_feature, key=lambda feature: per_feature[feature], reverse=True)[:3]
            differing = sorted(per_feature, key=lambda feature: per_feature[feature])[:3]
            records.append(
                {
                    "source_record": ids[left],
                    "source_name": names[left],
                    "candidate_record": ids[right],
                    "candidate_name": names[right],
                    "ranking": rank,
                    "similarity": round(float(overall[left, right]), 6),
                    "complementarity": round(float(complementary_matrix[left, right]), 6),
                    "final_score": round(float(final_matrix[left, right]), 6),
                    "common_features": ", ".join(common),
                    "complementary_features": ", ".join(differing),
                    "explanation": (
                        f"strategy={strategy}; anchors={anchor_matrix[left, right]:.3f}; "
                        f"diversity={diversity_matrix[left, right]:.3f}"
                    ),
                }
            )
    columns = [
        "source_record",
        "source_name",
        "candidate_record",
        "candidate_name",
        "ranking",
        "similarity",
        "complementarity",
        "final_score",
        "common_features",
        "complementary_features",
        "explanation",
    ]
    return pd.DataFrame(records, columns=columns)


__all__ = [
    "EncodedFrame",
    "fit_encoder",
    "fit_kmeans",
    "grouping_statistics",
    "predict_kmeans",
    "rank_queries_against_candidates",
    "rank_record_pairs",
    "transform_with_encoder",
]
