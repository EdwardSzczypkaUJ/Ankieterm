"""Canonical quality contract shared by grouping runtime, UI and reports.

The contract deliberately preserves the legacy flat metric fields used by
existing 3.3.x projects while adding explicit per-metric status, direction and
unavailability reasons.  It is independent from Streamlit and can therefore be
used by executors, reports, tests and future adapters (including PyCaret).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any

GROUPING_METRIC_CONTRACT_VERSION = "ankieterm.grouping.metrics.v1"
GROUPING_METRIC_SPECS: dict[str, dict[str, str]] = {
    "silhouette": {
        "label": "Silhouette",
        "direction": "higher_is_better",
    },
    "calinski_harabasz": {
        "label": "Calinski-Harabasz",
        "direction": "higher_is_better",
    },
    "davies_bouldin": {
        "label": "Davies-Bouldin",
        "direction": "lower_is_better",
    },
}
GROUPING_METRIC_KEYS = tuple(GROUPING_METRIC_SPECS)


def _finite_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _integer(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return int(default)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _looks_like_grouping_quality(value: Mapping[str, Any]) -> bool:
    if str(value.get("metric_contract_version") or "").startswith(
        "ankieterm.grouping.metrics"
    ):
        return True
    if isinstance(value.get("metrics"), Mapping) and any(
        key in value["metrics"] for key in GROUPING_METRIC_KEYS
    ):
        return True
    return any(key in value for key in GROUPING_METRIC_KEYS)


def _quality_candidates(value: Any, *, depth: int = 0) -> Iterable[Mapping[str, Any]]:
    if depth > 4:
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            yield from _quality_candidates(item, depth=depth + 1)
        return
    if not isinstance(value, Mapping):
        return

    # Prefer the canonical nested payload over a model/statistics envelope
    # that merely mirrors the metric values.  This preserves cluster counts,
    # evaluated-record counts, evaluation context and explicit reasons.
    for key in ("grouping_quality", "quality"):
        nested = value.get(key)
        if isinstance(nested, (Mapping, list, tuple)):
            yield from _quality_candidates(nested, depth=depth + 1)

    if _looks_like_grouping_quality(value):
        yield value

    for key in ("statistics", "model", "metadata"):
        nested = value.get(key)
        if isinstance(nested, (Mapping, list, tuple)):
            yield from _quality_candidates(nested, depth=depth + 1)



def _metric_names(value: Any) -> list[str]:
    if isinstance(value, str):
        raw = [value]
    elif isinstance(value, (list, tuple, set)):
        raw = list(value)
    else:
        raw = []
    return list(
        dict.fromkeys(
            str(item)
            for item in raw
            if str(item) in GROUPING_METRIC_KEYS
        )
    )

def normalise_grouping_quality(
    payload: Mapping[str, Any] | None,
    *,
    engine: str = "",
    algorithm: str = "",
) -> dict[str, Any]:
    """Return the canonical v1 contract plus backwards-compatible flat keys."""

    source = dict(payload or {})
    nested_metrics = _mapping(source.get("metrics"))
    evaluation_note = str(source.get("evaluation_note") or "").strip()

    metrics: dict[str, dict[str, Any]] = {}
    calculated: list[str] = []
    unavailable_reasons: list[str] = []

    for key, spec in GROUPING_METRIC_SPECS.items():
        nested = _mapping(nested_metrics.get(key))
        raw_value = nested.get("value") if "value" in nested else source.get(key)
        value = _finite_or_none(raw_value)
        explicit_status = str(nested.get("status") or "").strip().upper()
        reason = str(
            nested.get("reason")
            or source.get(f"{key}_error")
            or (evaluation_note if value is None else "")
            or ("Metric calculation unavailable." if value is None else "")
        ).strip()
        status = "READY" if value is not None else "UNAVAILABLE"
        if explicit_status == "UNAVAILABLE":
            status = "UNAVAILABLE"
            value = None
        elif explicit_status == "READY" and value is not None:
            status = "READY"

        metrics[key] = {
            "key": key,
            "label": str(nested.get("label") or spec["label"]),
            "status": status,
            "value": value,
            "direction": str(nested.get("direction") or spec["direction"]),
            "reason": "" if status == "READY" else reason,
        }
        if status == "READY":
            calculated.append(key)
        else:
            unavailable_reasons.append(f"{spec['label']}: {reason}")

    result = dict(source)
    result.update(
        {
            "metric_contract_version": GROUPING_METRIC_CONTRACT_VERSION,
            "evaluation_status": "READY" if calculated else "UNAVAILABLE",
            "metrics_complete": len(calculated) == len(GROUPING_METRIC_KEYS),
            "available_metric_count": len(calculated),
            "unavailable_metric_count": len(GROUPING_METRIC_KEYS) - len(calculated),
            "cluster_count": _integer(source.get("cluster_count")),
            "noise_count": _integer(source.get("noise_count")),
            "evaluated_records": _integer(source.get("evaluated_records")),
            "distance_metric": str(source.get("distance_metric") or "euclidean"),
            "configured_metrics": (
                _metric_names(source.get("configured_metrics"))
                or list(GROUPING_METRIC_KEYS)
            ),
            "requested_metrics": list(GROUPING_METRIC_KEYS),
            "calculated_metrics": calculated,
            "metrics": metrics,
            "engine": str(engine or source.get("engine") or ""),
            "algorithm": str(algorithm or source.get("algorithm") or ""),
            "evaluation_note": evaluation_note,
            "unavailable_reasons": unavailable_reasons,
        }
    )

    # Legacy 3.3.x readers continue to receive the flat fields and *_error keys.
    for key, item in metrics.items():
        result[key] = item["value"]
        if item["status"] == "UNAVAILABLE":
            result[f"{key}_error"] = item["reason"]
        else:
            result.pop(f"{key}_error", None)
    return result


def extract_grouping_quality(*values: Any) -> dict[str, Any] | None:
    """Find and normalise the first grouping-quality payload in nested values."""

    for value in values:
        for candidate in _quality_candidates(value):
            return normalise_grouping_quality(candidate)
    return None


def grouping_metric_rows(payload: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    contract = normalise_grouping_quality(payload)
    rows: list[dict[str, Any]] = []
    for key in GROUPING_METRIC_KEYS:
        item = dict(contract["metrics"][key])
        rows.append(
            {
                "metric": key,
                "label": item["label"],
                "status": item["status"],
                "value": item["value"],
                "direction": item["direction"],
                "reason": item["reason"],
            }
        )
    return rows


def grouping_quality_summary(payload: Mapping[str, Any] | None) -> str:
    contract = normalise_grouping_quality(payload)
    parts: list[str] = []
    for row in grouping_metric_rows(contract):
        if row["status"] == "READY":
            parts.append(f"{row['label']} {float(row['value']):.4f}")
        else:
            parts.append(f"{row['label']} UNAVAILABLE")
    return "; ".join(parts)


__all__ = [
    "GROUPING_METRIC_CONTRACT_VERSION",
    "GROUPING_METRIC_KEYS",
    "GROUPING_METRIC_SPECS",
    "extract_grouping_quality",
    "grouping_metric_rows",
    "grouping_quality_summary",
    "normalise_grouping_quality",
]
