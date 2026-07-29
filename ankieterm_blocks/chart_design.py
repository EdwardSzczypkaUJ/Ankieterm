"""Chart-plan repair and WYSIWYG editor helpers.

The LLM is allowed to *suggest* chart specifications, but the project editor
must never expose an opaque or non-executable plan.  This module converts AI or
local proposals into concrete, reviewable ChartSpec drafts using the actual
DataFrame schema.  It deliberately contains no Streamlit code so the same
rules can be tested and reused by the editor, report studio and runtime.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from numbers import Real
from typing import Any

import pandas as pd

from survey_studio.domain import ChartSpec, ChartType


_CHART_TYPES = {item.value for item in ChartType}
_QUICK_FIELDS = (
    "enabled",
    "title",
    "chart_type",
    "x",
    "y",
    "color",
    "aggregation",
    "orientation",
    "top_n",
)


@dataclass(frozen=True)
class ChartPlanCompletion:
    """Executable chart plan plus transparent repair diagnostics."""

    specs: list[dict[str, Any]]
    warnings: list[str]
    repaired_count: int = 0
    supplemented_count: int = 0


@dataclass(frozen=True)
class FrameChartProfile:
    columns: list[str]
    numeric: list[str]
    datetime: list[str]
    categorical: list[str]
    text: list[str]


def normalize_chart_orientation(value: Any, *, chart_type: Any = None) -> str:
    """Normalize AI, JSON and human orientation values to ``v``/``h``."""

    chart_token = str(getattr(chart_type, "value", chart_type) or "").strip().casefold()
    default = "h" if chart_token == ChartType.HORIZONTAL_BAR.value else "v"
    if value is None:
        return default
    token = str(value).strip().casefold().replace("-", "_").replace(" ", "_")
    if token in {"", "null", "none", "auto", "default"}:
        return default
    if token in {"v", "vertical", "portrait"}:
        return "v"
    if token in {"h", "horizontal", "landscape", "horizontal_bar"}:
        return "h"
    return default


def frame_chart_profile(frame: pd.DataFrame) -> FrameChartProfile:
    """Classify columns for semantic chart completion.

    Low-cardinality numeric identifiers (cluster/group/segment IDs) are treated
    as categorical candidates while remaining valid numeric columns for plots
    that truly need a numeric axis.
    """

    columns = [str(column) for column in frame.columns]
    numeric = [str(column) for column in frame.select_dtypes(include="number").columns]
    datetime = [str(column) for column in frame.select_dtypes(include=["datetime", "datetimetz"]).columns]
    boolean = [str(column) for column in frame.select_dtypes(include="bool").columns]
    categorical: list[str] = []
    text: list[str] = []

    for column in columns:
        if column in datetime:
            continue
        series = frame[column]
        normalized = column.casefold().replace("-", "_").replace(" ", "_")
        semantic_category = any(
            token in normalized
            for token in ("group", "cluster", "segment", "class", "category", "status", "band", "bucket")
        ) or normalized.endswith("_id")
        unique = int(series.nunique(dropna=True))
        non_null = max(int(series.notna().sum()), 1)
        if column in boolean:
            categorical.append(column)
        elif column in numeric:
            if semantic_category or unique <= max(12, min(30, int(non_null**0.5) + 2)):
                categorical.append(column)
        elif (
            isinstance(series.dtype, pd.CategoricalDtype)
            or pd.api.types.is_object_dtype(series)
            or pd.api.types.is_string_dtype(series)
        ):
            looks_like_id = normalized in {"id", "uuid", "guid"} or normalized.endswith(("_uuid", "_guid"))
            if not looks_like_id and (unique <= 60 or unique / non_null <= 0.55):
                categorical.append(column)
            else:
                text.append(column)
        else:
            text.append(column)

    # Preserve original column order and avoid duplicates.
    categorical = list(dict.fromkeys(categorical))
    numeric = list(dict.fromkeys(numeric))
    datetime = list(dict.fromkeys(datetime))
    text = list(dict.fromkeys(text))
    return FrameChartProfile(columns, numeric, datetime, categorical, text)


def _valid_column(value: Any, profile: FrameChartProfile) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text in profile.columns or text in {"__studio_one_hot_value__", "__studio_one_hot_label__"}:
        return text
    return None


def _first_distinct(values: Iterable[str], *excluded: str | None) -> str | None:
    blocked = {item for item in excluded if item}
    for value in values:
        if value not in blocked:
            return value
    return None


def _generated_title(chart_type: str, x: str | None, y: str | None, aggregation: str) -> str:
    if chart_type == ChartType.HISTOGRAM.value:
        return f"Distribution: {x or 'value'}"
    if chart_type == ChartType.SCATTER.value:
        return f"Relationship: {x or 'X'} vs {y or 'Y'}"
    if chart_type == ChartType.HEATMAP.value:
        return "Correlation matrix"
    if chart_type == ChartType.BOX.value:
        return f"Distribution of {y or 'value'} by {x or 'category'}"
    if chart_type in {ChartType.LINE.value, ChartType.AREA.value}:
        return f"Trend: {y or 'records'} by {x or 'category'}"
    if chart_type == ChartType.PIE.value:
        return f"Share by {x or 'category'}"
    if aggregation == "count" or not y:
        return f"Record count by {x or 'category'}"
    return f"{aggregation.title()} of {y} by {x or 'category'}"


def _generated_explanation(chart_type: str, x: str | None, y: str | None, aggregation: str) -> str:
    if chart_type == ChartType.SCATTER.value:
        return f"Shows the relationship between {x or 'the X variable'} and {y or 'the Y variable'}."
    if chart_type == ChartType.HISTOGRAM.value:
        return f"Shows the distribution and possible outliers of {x or 'the selected value'}."
    if chart_type == ChartType.HEATMAP.value:
        return "Shows correlations between numeric variables."
    if chart_type == ChartType.BOX.value:
        return f"Compares the distribution of {y or 'the numeric value'} across {x or 'categories'}."
    if chart_type in {ChartType.LINE.value, ChartType.AREA.value}:
        return f"Shows how {y or 'record count'} changes across {x or 'the selected dimension'}."
    return f"Compares {aggregation if aggregation != 'none' else 'values'} across {x or 'the selected categories'}."


def repair_chart_spec(
    spec: Mapping[str, Any] | ChartSpec,
    frame: pd.DataFrame,
    *,
    fallback_index: int = 0,
) -> tuple[dict[str, Any], list[str]]:
    """Return an executable ChartSpec for ``frame`` and explicit repair notes."""

    raw = spec.model_dump(mode="python") if isinstance(spec, ChartSpec) else deepcopy(dict(spec or {}))
    profile = frame_chart_profile(frame)
    warnings: list[str] = []

    chart_type = str(getattr(raw.get("chart_type"), "value", raw.get("chart_type") or "bar")).casefold()
    if chart_type not in _CHART_TYPES:
        warnings.append(f"Unsupported chart type {chart_type!r} was replaced with 'bar'.")
        chart_type = ChartType.BAR.value

    x = _valid_column(raw.get("x"), profile)
    y = _valid_column(raw.get("y"), profile)
    color = _valid_column(raw.get("color"), profile)
    for field_name, original, repaired in (("X", raw.get("x"), x), ("Y", raw.get("y"), y), ("color", raw.get("color"), color)):
        if original not in (None, "") and repaired is None:
            warnings.append(f"Unknown {field_name} column {original!r} was removed from the proposal.")

    aggregation = str(raw.get("aggregation") or "count").casefold()
    if aggregation not in {"count", "sum", "mean", "median", "min", "max", "none"}:
        warnings.append(f"Unsupported aggregation {aggregation!r} was replaced with 'count'.")
        aggregation = "count"

    category_candidates = profile.categorical or [column for column in profile.columns if column not in profile.datetime]
    numeric_candidates = profile.numeric
    datetime_candidates = profile.datetime
    fallback_offset = max(0, int(fallback_index))

    if chart_type in {ChartType.BAR.value, ChartType.HORIZONTAL_BAR.value, ChartType.PIE.value}:
        if x is None:
            candidates = category_candidates or profile.columns
            if candidates:
                x = candidates[fallback_offset % len(candidates)]
                warnings.append(f"Missing X was completed with {x!r}.")
        if not y:
            aggregation = "count"
        elif y not in numeric_candidates and aggregation not in {"count", "none"}:
            warnings.append(f"Non-numeric Y {y!r} cannot use {aggregation!r}; aggregation was changed to 'count'.")
            y = None
            aggregation = "count"

    elif chart_type == ChartType.HISTOGRAM.value:
        if x not in numeric_candidates:
            if numeric_candidates:
                x = numeric_candidates[fallback_offset % len(numeric_candidates)]
                warnings.append(f"Histogram X was completed with numeric column {x!r}.")
            else:
                chart_type = ChartType.BAR.value
                x = (category_candidates or profile.columns or [None])[fallback_offset % max(1, len(category_candidates or profile.columns or [None]))]
                aggregation = "count"
                y = None
                warnings.append("The dataset has no numeric column; histogram was converted to a category-count bar chart.")
        aggregation = "none"
        y = None

    elif chart_type == ChartType.SCATTER.value:
        numeric_x = x if x in numeric_candidates else None
        numeric_y = y if y in numeric_candidates else None
        if numeric_x is None:
            numeric_x = _first_distinct(numeric_candidates, numeric_y)
        if numeric_y is None:
            numeric_y = _first_distinct(numeric_candidates, numeric_x)
        if numeric_x and numeric_y:
            x, y, aggregation = numeric_x, numeric_y, "none"
            if raw.get("x") in (None, "") or raw.get("y") in (None, ""):
                warnings.append(f"Scatter axes were completed with {x!r} and {y!r}.")
        elif numeric_candidates:
            chart_type = ChartType.HISTOGRAM.value
            x, y, aggregation = numeric_candidates[0], None, "none"
            warnings.append("Scatter requires two numeric columns; it was converted to a histogram.")
        else:
            chart_type = ChartType.BAR.value
            x, y, aggregation = (category_candidates or profile.columns or [None])[0], None, "count"
            warnings.append("Scatter requires numeric columns; it was converted to a category-count bar chart.")

    elif chart_type == ChartType.BOX.value:
        if y not in numeric_candidates:
            y = numeric_candidates[fallback_offset % len(numeric_candidates)] if numeric_candidates else None
        if y is None:
            chart_type = ChartType.BAR.value
            x, aggregation = (category_candidates or profile.columns or [None])[0], "count"
            warnings.append("Box plot requires a numeric Y column; it was converted to a category-count bar chart.")
        else:
            x = x or _first_distinct(category_candidates, y)
            aggregation = "none"

    elif chart_type in {ChartType.LINE.value, ChartType.AREA.value}:
        if x is None:
            candidates = datetime_candidates or category_candidates or profile.columns
            x = candidates[fallback_offset % len(candidates)] if candidates else None
            if x:
                warnings.append(f"Missing X was completed with {x!r}.")
        if y not in numeric_candidates:
            y = numeric_candidates[fallback_offset % len(numeric_candidates)] if numeric_candidates else None
        aggregation = "mean" if y else "count"

    elif chart_type == ChartType.HEATMAP.value:
        if len(numeric_candidates) < 2:
            if numeric_candidates:
                chart_type, x, y, aggregation = ChartType.HISTOGRAM.value, numeric_candidates[0], None, "none"
                warnings.append("Correlation heatmap requires at least two numeric columns; it was converted to a histogram.")
            else:
                chart_type, x, y, aggregation = (
                    ChartType.BAR.value,
                    (category_candidates or profile.columns or [None])[0],
                    None,
                    "count",
                )
                warnings.append("Correlation heatmap requires numeric columns; it was converted to a category-count bar chart.")

    if color == x and chart_type in {ChartType.SCATTER.value, ChartType.LINE.value, ChartType.AREA.value}:
        # A colour dimension identical to X usually creates a useless legend.
        color = None
        warnings.append("Color duplicated the X axis and was cleared.")

    title = str(raw.get("title") or "").strip()
    if not title or title.casefold() in {"wykres", "chart", "new chart"}:
        title = _generated_title(chart_type, x, y, aggregation)
    explanation = str(raw.get("explanation") or "").strip() or _generated_explanation(chart_type, x, y, aggregation)

    payload = {
        "title": title,
        "chart_type": chart_type,
        "x": x,
        "y": y,
        "color": color,
        "aggregation": aggregation,
        "orientation": normalize_chart_orientation(raw.get("orientation"), chart_type=chart_type),
        "top_n": max(1, min(1000, int(raw.get("top_n") or 20))),
        "x_axis_title": str(raw.get("x_axis_title") or ""),
        "y_axis_title": str(raw.get("y_axis_title") or ""),
        "legend_title": str(raw.get("legend_title") or (color or "")),
        "legend_mode": str(raw.get("legend_mode") or "auto"),
        "legend_position": str(raw.get("legend_position") or "bottom"),
        "color_mode": str(raw.get("color_mode") or "auto"),
        "explanation": explanation,
    }
    normalized = ChartSpec.model_validate(payload).model_dump(mode="json")
    return normalized, warnings


def _signature(spec: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        str(spec.get("chart_type") or ""),
        spec.get("x"),
        spec.get("y"),
        spec.get("color"),
        str(spec.get("aggregation") or ""),
    )


def complete_chart_plan(
    suggestions: Sequence[Mapping[str, Any] | ChartSpec],
    frame: pd.DataFrame,
    *,
    local_suggestions: Sequence[Mapping[str, Any] | ChartSpec] = (),
    minimum: int = 3,
    maximum: int = 6,
) -> ChartPlanCompletion:
    """Repair an AI plan and supplement sparse plans with valid local views."""

    maximum = max(1, int(maximum))
    minimum = max(1, min(maximum, int(minimum)))
    specs: list[dict[str, Any]] = []
    warnings: list[str] = []
    seen: set[tuple[Any, ...]] = set()
    repaired_count = 0

    def add(raw: Mapping[str, Any] | ChartSpec, index: int, source: str) -> bool:
        nonlocal repaired_count
        try:
            repaired, notes = repair_chart_spec(raw, frame, fallback_index=index)
        except Exception as exc:
            warnings.append(f"{source} chart {index + 1} was rejected: {exc}")
            return False
        signature = _signature(repaired)
        if signature in seen:
            warnings.append(f"Duplicate {source} chart {index + 1} was omitted.")
            return False
        seen.add(signature)
        specs.append(repaired)
        if notes:
            repaired_count += 1
            warnings.extend(f"{source} chart {index + 1}: {note}" for note in notes)
        return True

    for index, suggestion in enumerate(suggestions):
        if len(specs) >= maximum:
            break
        add(suggestion, index, "AI")

    original_count = len(specs)
    for index, suggestion in enumerate(local_suggestions):
        if len(specs) >= minimum or len(specs) >= maximum:
            break
        add(suggestion, index + original_count, "Local")

    # Last-resort semantic charts when both the model and recommender returned
    # too little.  This is deterministic and uses only actual columns.
    profile = frame_chart_profile(frame)
    candidates = profile.categorical or profile.numeric or profile.columns
    candidate_index = 0
    while len(specs) < minimum and candidates and len(specs) < maximum:
        column = candidates[candidate_index % len(candidates)]
        fallback_type = "histogram" if column in profile.numeric and column not in profile.categorical else "bar"
        fallback = {
            "title": _generated_title(fallback_type, column, None, "none" if fallback_type == "histogram" else "count"),
            "chart_type": fallback_type,
            "x": column,
            "aggregation": "none" if fallback_type == "histogram" else "count",
            "explanation": _generated_explanation(
                fallback_type,
                column,
                None,
                "none" if fallback_type == "histogram" else "count",
            ),
        }
        before = len(specs)
        add(fallback, candidate_index + len(specs), "Fallback")
        candidate_index += 1
        if len(specs) == before and candidate_index > len(candidates) * 2:
            break

    return ChartPlanCompletion(
        specs=specs[:maximum],
        warnings=warnings,
        repaired_count=repaired_count,
        supplemented_count=max(0, len(specs) - original_count),
    )


def chart_quick_editor_rows(specs: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Build the WYSIWYG quick-edit table used above detailed chart cards."""

    rows: list[dict[str, Any]] = []
    for index, spec in enumerate(specs):
        item = dict(spec or {})
        rows.append(
            {
                "_row": index,
                "enabled": bool(item.get("enabled", True)),
                "title": str(item.get("title") or "Chart"),
                "chart_type": str(getattr(item.get("chart_type"), "value", item.get("chart_type") or "bar")),
                "x": str(item.get("x") or ""),
                "y": str(item.get("y") or ""),
                "color": str(item.get("color") or ""),
                "aggregation": str(item.get("aggregation") or "count"),
                "orientation": normalize_chart_orientation(
                    item.get("orientation"), chart_type=item.get("chart_type")
                ),
                "top_n": int(item.get("top_n") or 20),
            }
        )
    return rows


def chart_specs_from_quick_editor(
    original_specs: Sequence[Mapping[str, Any]],
    rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Merge quick-table values while preserving advanced chart parameters."""

    originals = [deepcopy(dict(item or {})) for item in original_specs]
    result: list[dict[str, Any]] = []
    for position, row in enumerate(rows):
        item = deepcopy(originals[position] if position < len(originals) else {})
        for field in _QUICK_FIELDS:
            if field not in row:
                continue
            value = row[field]
            if field in {"x", "y", "color"}:
                value = str(value or "").strip() or None
            elif field == "top_n":
                value = max(1, min(1000, int(value or 20)))
            elif field == "enabled":
                value = bool(value)
            elif field == "orientation":
                value = normalize_chart_orientation(value, chart_type=item.get("chart_type"))
            elif field in {"title", "chart_type", "aggregation"}:
                value = str(value or "").strip()
            item[field] = value
        result.append(item)
    return result


__all__ = [
    "ChartPlanCompletion",
    "FrameChartProfile",
    "chart_quick_editor_rows",
    "chart_specs_from_quick_editor",
    "complete_chart_plan",
    "frame_chart_profile",
    "normalize_chart_orientation",
    "repair_chart_spec",
]
