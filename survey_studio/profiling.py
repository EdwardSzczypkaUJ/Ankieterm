from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .storage import AtomicJsonStore, WorkspacePaths, safe_id, utc_now


def _json_number(value: Any) -> int | float | None:
    if value is None or pd.isna(value):
        return None
    if isinstance(value, (np.integer, int)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    return value


class ProfilingService:
    """Deterministic dataset profiling suitable for UI, reports and LLM context."""

    def __init__(self, analysis_dir: str | Path | None = None) -> None:
        self.paths = WorkspacePaths(analysis_dir).ensure() if analysis_dir else None
        self.store = AtomicJsonStore()

    @staticmethod
    def _semantic_type(series: pd.Series) -> str:
        non_null = series.dropna()
        if pd.api.types.is_bool_dtype(series):
            return "boolean"
        if pd.api.types.is_numeric_dtype(series):
            unique = int(non_null.nunique())
            if unique <= 2:
                return "binary"
            return "numeric"
        if pd.api.types.is_datetime64_any_dtype(series):
            return "datetime"
        if non_null.empty:
            return "empty"
        unique = int(non_null.astype(str).nunique())
        ratio = unique / max(len(non_null), 1)
        if unique <= 30 or ratio <= 0.05:
            return "categorical"
        sample = non_null.astype(str).head(200)
        avg_len = float(sample.str.len().mean()) if len(sample) else 0
        return "free_text" if avg_len > 40 or ratio > 0.8 else "categorical"

    @staticmethod
    def _with_missing_label(series: pd.Series, label: str = "<BRAK>") -> pd.Series:
        """Return a display-only copy with missing values labelled safely.

        Pandas ``Categorical`` columns reject labels outside their current
        category domain.  Profiling runs before AI calls, so the old direct
        ``fillna`` could fail before the provider was contacted.
        """

        working = series.copy()
        if isinstance(working.dtype, pd.CategoricalDtype):
            if label not in working.cat.categories:
                working = working.cat.add_categories([label])
            return working.fillna(label)
        try:
            return working.fillna(label)
        except (TypeError, ValueError):
            widened = working.astype("object")
            return widened.where(widened.notna(), label)

    @staticmethod
    def _top_values(series: pd.Series, limit: int = 12) -> list[dict[str, Any]]:
        counts = ProfilingService._with_missing_label(series).astype(str).value_counts(dropna=False).head(limit)
        total = max(int(len(series)), 1)
        return [
            {"value": str(value), "count": int(count), "share": round(float(count) / total, 6)}
            for value, count in counts.items()
        ]

    def profile(
        self, frame: pd.DataFrame, *, dataset_id: str = "dataset", sample_limit: int = 100_000
    ) -> dict[str, Any]:
        sampled = frame if len(frame) <= sample_limit else frame.sample(sample_limit, random_state=42)
        row_count = int(len(frame))
        column_count = int(len(frame.columns))
        duplicate_rows = int(frame.duplicated().sum()) if row_count else 0
        total_cells = max(row_count * max(column_count, 1), 1)
        missing_cells = int(frame.isna().sum().sum()) if row_count else 0

        columns: list[dict[str, Any]] = []
        numeric_names: list[str] = []
        for name in frame.columns:
            series = sampled[name]
            non_null = series.dropna()
            missing = int(frame[name].isna().sum())
            unique = int(frame[name].nunique(dropna=True))
            semantic_type = self._semantic_type(series)
            item: dict[str, Any] = {
                "name": str(name),
                "dtype": str(frame[name].dtype),
                "semantic_type": semantic_type,
                "non_null_count": int(row_count - missing),
                "missing_count": missing,
                "missing_share": round(missing / max(row_count, 1), 6),
                "unique_count": unique,
                "unique_share": round(unique / max(row_count - missing, 1), 6),
                "top_values": self._top_values(series),
            }

            if pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series):
                numeric = pd.to_numeric(non_null, errors="coerce").dropna()
                numeric_names.append(str(name))
                if not numeric.empty:
                    quantiles = numeric.quantile([0.05, 0.25, 0.5, 0.75, 0.95]).to_dict()
                    item["statistics"] = {
                        "min": _json_number(numeric.min()),
                        "max": _json_number(numeric.max()),
                        "mean": _json_number(numeric.mean()),
                        "median": _json_number(numeric.median()),
                        "std": _json_number(numeric.std()),
                        "sum": _json_number(numeric.sum()),
                        "q05": _json_number(quantiles.get(0.05)),
                        "q25": _json_number(quantiles.get(0.25)),
                        "q50": _json_number(quantiles.get(0.5)),
                        "q75": _json_number(quantiles.get(0.75)),
                        "q95": _json_number(quantiles.get(0.95)),
                    }
            elif pd.api.types.is_datetime64_any_dtype(series):
                if not non_null.empty:
                    item["statistics"] = {
                        "min": non_null.min().isoformat(),
                        "max": non_null.max().isoformat(),
                    }
            else:
                text = non_null.astype(str)
                if not text.empty:
                    lengths = text.str.len()
                    item["statistics"] = {
                        "min_length": int(lengths.min()),
                        "max_length": int(lengths.max()),
                        "mean_length": round(float(lengths.mean()), 3),
                    }
            columns.append(item)

        correlation: dict[str, dict[str, float | None]] = {}
        if len(numeric_names) >= 2:
            numeric_frame = sampled[numeric_names].apply(pd.to_numeric, errors="coerce")
            corr = numeric_frame.corr(numeric_only=True).round(6)
            correlation = {
                str(row_name): {str(col_name): _json_number(value) for col_name, value in row.items()}
                for row_name, row in corr.to_dict(orient="index").items()
            }

        missing_share = missing_cells / total_cells
        duplicate_share = duplicate_rows / max(row_count, 1)
        unnamed_columns = sum(str(column).lower().startswith("unnamed") for column in frame.columns)
        quality_score = max(
            0.0,
            100.0 - missing_share * 55.0 - duplicate_share * 25.0 - (unnamed_columns / max(column_count, 1)) * 10.0,
        )
        profile = {
            "dataset_id": dataset_id,
            "generated_at": utc_now(),
            "sampled_rows": int(len(sampled)),
            "overview": {
                "row_count": row_count,
                "column_count": column_count,
                "missing_cells": missing_cells,
                "missing_share": round(missing_share, 6),
                "duplicate_rows": duplicate_rows,
                "duplicate_share": round(duplicate_share, 6),
                "memory_bytes": int(frame.memory_usage(index=True, deep=True).sum()),
                "quality_score": round(quality_score, 2),
            },
            "columns": columns,
            "correlation": correlation,
            "warnings": self._warnings(columns, duplicate_share),
        }
        return profile

    @staticmethod
    def _warnings(columns: list[dict[str, Any]], duplicate_share: float) -> list[dict[str, str]]:
        warnings: list[dict[str, str]] = []
        if duplicate_share > 0.05:
            warnings.append({"level": "warning", "message": f"Duplikaty stanowią {duplicate_share:.1%} wierszy."})
        for column in columns:
            if column["missing_share"] > 0.5:
                warnings.append({"level": "warning", "message": f"Kolumna „{column['name']}” ma ponad 50% braków."})
            if column["unique_count"] == 1 and column["non_null_count"] > 0:
                warnings.append({"level": "info", "message": f"Kolumna „{column['name']}” jest stała."})
        return warnings

    def save(self, profile: dict[str, Any]) -> Path:
        if not self.paths:
            raise RuntimeError("Aby zapisać profil, podaj analysis_dir przy tworzeniu ProfilingService.")
        dataset_id = safe_id(str(profile.get("dataset_id") or "dataset"))
        path = self.paths.profiling / f"profile_{dataset_id}.json"
        self.store.write(path, profile)
        return path

    def load(self, dataset_id: str) -> dict[str, Any] | None:
        if not self.paths:
            return None
        path = self.paths.profiling / f"profile_{safe_id(dataset_id)}.json"
        value = self.store.read(path, None)
        return value if isinstance(value, dict) else None

    @staticmethod
    def compact_context(profile: dict[str, Any], *, max_top_values: int = 8) -> dict[str, Any]:
        """Return a privacy-conscious schema/profile summary for an LLM."""

        return {
            "overview": profile.get("overview", {}),
            "columns": [
                {
                    "name": item.get("name"),
                    "dtype": item.get("dtype"),
                    "semantic_type": item.get("semantic_type"),
                    "missing_share": item.get("missing_share"),
                    "unique_count": item.get("unique_count"),
                    "statistics": item.get("statistics", {}),
                    "top_values": (item.get("top_values") or [])[:max_top_values],
                }
                for item in profile.get("columns", [])
            ],
        }
