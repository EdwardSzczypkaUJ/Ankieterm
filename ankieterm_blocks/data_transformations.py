"""Canonical Data Transformation Studio engine.

This module is UI-independent and is used by both the friendly editor preview
and the project runtime.  It provides an ordered, reusable transformation
pipeline for missing-value treatment, text cleaning, type/date conversion,
numeric preparation, calculated columns and row/column operations.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from typing import Any, Literal

import numpy as np
import pandas as pd
from pandas.api import types as ptypes

from .transform_aliases import (
    canonical_fill_strategy,
    canonical_operation_type,
    canonicalize_transform_operations,
)

SUPPORTED_TRANSFORM_OPERATIONS: tuple[str, ...] = (
    "fillna",
    "drop_missing_rows",
    "drop_missing_columns",
    "astype",
    "strip",
    "lower",
    "upper",
    "title",
    "normalize_whitespace",
    "replace_text",
    "round",
    "clip",
    "absolute",
    "arithmetic",
    "scale",
    "concat",
    "coalesce",
    "derive",
    "parse_datetime",
    "date_part",
    "sort",
    "deduplicate",
    "select",
    "drop",
)

FILL_STRATEGIES: tuple[str, ...] = (
    "constant",
    "zero",
    "empty_string",
    "mean",
    "median",
    "mode",
    "min",
    "max",
    "forward",
    "backward",
    "interpolate",
)

DATE_PARTS: tuple[str, ...] = (
    "year",
    "quarter",
    "month",
    "month_name",
    "week",
    "day",
    "day_of_week",
    "day_name",
    "hour",
    "minute",
    "date",
)

TRANSFORM_OPERATION_LABELS: dict[str, str] = {
    "fillna": "Fill missing values",
    "drop_missing_rows": "Remove rows with missing values",
    "drop_missing_columns": "Remove columns with too many missing values",
    "astype": "Convert data type",
    "strip": "Trim leading and trailing spaces",
    "lower": "Convert text to lowercase",
    "upper": "Convert text to uppercase",
    "title": "Convert text to title case",
    "normalize_whitespace": "Normalize whitespace",
    "replace_text": "Replace text or a regular expression",
    "round": "Round numeric values",
    "clip": "Limit numeric values to a range",
    "absolute": "Use absolute numeric values",
    "arithmetic": "Apply arithmetic to numeric columns",
    "scale": "Scale numeric columns",
    "concat": "Join text columns",
    "coalesce": "Use the first non-missing value",
    "derive": "Calculate a new column from an expression",
    "parse_datetime": "Parse a date or date-time",
    "date_part": "Extract a date component",
    "sort": "Sort rows",
    "deduplicate": "Remove duplicate rows",
    "select": "Keep selected columns",
    "drop": "Remove selected columns",
}

TRANSFORM_OPERATION_CATEGORIES: dict[str, str] = {
    "fillna": "Missing values",
    "drop_missing_rows": "Missing values",
    "drop_missing_columns": "Missing values",
    "strip": "Text cleaning",
    "lower": "Text cleaning",
    "upper": "Text cleaning",
    "title": "Text cleaning",
    "normalize_whitespace": "Text cleaning",
    "replace_text": "Text cleaning",
    "astype": "Types and dates",
    "parse_datetime": "Types and dates",
    "date_part": "Types and dates",
    "round": "Numeric transformations",
    "clip": "Numeric transformations",
    "absolute": "Numeric transformations",
    "arithmetic": "Numeric transformations",
    "scale": "Numeric transformations",
    "concat": "Calculated columns",
    "coalesce": "Calculated columns",
    "derive": "Calculated columns",
    "sort": "Rows and columns",
    "deduplicate": "Rows and columns",
    "select": "Rows and columns",
    "drop": "Rows and columns",
}


def transform_operation_label(kind: Any) -> str:
    key = str(kind or "").strip().casefold()
    key = {"drop_missing": "drop_missing_rows", "replace": "replace_text", "abs": "absolute"}.get(key, key)
    return TRANSFORM_OPERATION_LABELS.get(key, key or "Transformation")


def default_transform_operation(kind: str, *, operation_id: str = "") -> dict[str, Any]:
    key = str(kind or "fillna").strip().casefold()
    key = {"drop_missing": "drop_missing_rows", "replace": "replace_text", "abs": "absolute"}.get(key, key)
    defaults: dict[str, dict[str, Any]] = {
        "fillna": {"columns": [], "strategy": "constant", "value": "Missing", "add_indicator": False},
        "drop_missing_rows": {"columns": [], "how": "any"},
        "drop_missing_columns": {"columns": [], "threshold": 0.8, "protected_columns": []},
        "astype": {"columns": [], "dtype": "string", "errors": "coerce"},
        "strip": {"columns": []},
        "lower": {"columns": []},
        "upper": {"columns": []},
        "title": {"columns": []},
        "normalize_whitespace": {"columns": []},
        "replace_text": {"columns": [], "pattern": "", "replacement": "", "regex": False, "case_sensitive": True, "whole_cell": False},
        "round": {"columns": [], "decimals": 2, "errors": "coerce"},
        "clip": {"columns": [], "lower": None, "upper": None, "errors": "coerce"},
        "absolute": {"columns": [], "errors": "coerce"},
        "arithmetic": {"columns": [], "operator": "multiply", "value": 1.0, "replace_infinite": True},
        "scale": {"columns": [], "method": "standard", "target_suffix": "_scaled", "errors": "coerce"},
        "concat": {"columns": [], "target": "combined", "separator": " ", "skip_missing": True},
        "coalesce": {"columns": [], "target": "coalesced"},
        "derive": {"target": "calculated", "expression": ""},
        "parse_datetime": {"columns": [], "target": "", "date_format": "", "dayfirst": True, "utc": False, "errors": "coerce"},
        "date_part": {"columns": [], "part": "year", "target": ""},
        "sort": {"columns": [], "ascending": True, "na_position": "last"},
        "deduplicate": {"columns": [], "keep": "first"},
        "select": {"columns": []},
        "drop": {"columns": []},
    }
    item = deepcopy(defaults.get(key, {"columns": []}))
    item.update({"type": key, "enabled": True})
    if operation_id:
        item["operation_id"] = str(operation_id)
    return item


class TransformationError(ValueError):
    """Raised when an ordered transformation cannot be applied safely."""


def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def _list_of_text(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [part.strip() for part in value.replace("\n", ",").split(",") if part.strip()]
    if isinstance(value, Iterable) and not isinstance(value, (bytes, bytearray, Mapping)):
        return [str(part).strip() for part in value if str(part).strip()]
    text = _clean_text(value)
    return [text] if text else []


def _operation_type(operation: Mapping[str, Any]) -> str:
    return canonical_operation_type(operation.get("type") or operation.get("operation"))


def normalise_transform_operations(raw_operations: Any) -> list[dict[str, Any]]:
    """Return canonical serialisable operations while retaining their order.

    The same normaliser is used for saved configurations, AI proposals, the
    WYSIWYG editor preview and runtime.  Well-known external vocabulary such as
    ``impute_categorical``/``most_frequent`` is converted to the strict native
    ``fillna``/``mode`` contract before validation.
    """

    canonical, _repairs = canonicalize_transform_operations(raw_operations)
    output: list[dict[str, Any]] = []
    for index, raw in enumerate(canonical, start=1):
        item = deepcopy(dict(raw))
        kind = _operation_type(item)
        if not kind:
            continue
        item.pop("operation", None)
        item["type"] = kind
        item["enabled"] = bool(item.get("enabled", True))
        item["operation_id"] = _clean_text(item.get("operation_id")) or f"operation_{index}"
        columns = _list_of_text(item.get("columns"))
        single = _clean_text(item.pop("column", ""))
        if single and single not in columns:
            columns.insert(0, single)
        item["columns"] = columns
        if "group_by" in item:
            item["group_by"] = _list_of_text(item.get("group_by"))
        if "protected_columns" in item:
            item["protected_columns"] = _list_of_text(item.get("protected_columns"))
        if kind == "fillna":
            item["strategy"] = canonical_fill_strategy(item.get("strategy") or "constant")
        if kind == "replace_text" and not _clean_text(item.get("pattern")):
            item["pattern"] = str(item.get("search") if item.get("search") is not None else item.get("find") or "")
        item.pop("search", None)
        item.pop("find", None)
        if kind == "parse_datetime" and not _clean_text(item.get("date_format")):
            item["date_format"] = str(item.get("format") or "")
        item.pop("format", None)
        if kind == "fillna" and item.get("strategy") == "interpolate":
            item["interpolation_method"] = _clean_text(
                item.get("interpolation_method") or item.get("method") or "linear"
            )
            item.pop("method", None)
        output.append(item)
    return output


def operation_columns(operation: Mapping[str, Any]) -> list[str]:
    columns = _list_of_text(operation.get("columns"))
    single = _clean_text(operation.get("column"))
    if single and single not in columns:
        columns.insert(0, single)
    return columns


def _existing_columns(
    frame: pd.DataFrame,
    requested: Sequence[str],
    *,
    strict: bool,
    operation_label: str,
) -> tuple[list[str], list[str]]:
    requested_clean = [str(column) for column in requested if str(column).strip()]
    existing = [column for column in requested_clean if column in frame.columns]
    missing = [column for column in requested_clean if column not in frame.columns]
    if strict and missing:
        raise TransformationError(f"{operation_label}: columns do not exist: {', '.join(missing)}")
    return existing, missing


def _frame_summary(frame: pd.DataFrame) -> dict[str, Any]:
    return {
        "records": int(len(frame)),
        "columns": int(len(frame.columns)),
        "missing_cells": int(frame.isna().sum().sum()),
        "duplicate_rows": int(frame.duplicated().sum()),
        "column_names": [str(column) for column in frame.columns],
        "dtypes": {str(column): str(dtype) for column, dtype in frame.dtypes.items()},
        "missing_by_column": {
            str(column): int(value)
            for column, value in frame.isna().sum().items()
            if int(value)
        },
    }


def _json_scalar(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return None
        return value
    if isinstance(value, np.generic):
        return _json_scalar(value.item())
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    try:
        if bool(pd.isna(value)):
            return None
    except (TypeError, ValueError):
        pass
    return str(value)


def _series_equal_mask(left: pd.Series, right: pd.Series) -> pd.Series:
    left_values = left.reset_index(drop=True)
    right_values = right.reset_index(drop=True)
    if len(left_values) != len(right_values):
        return pd.Series(False, index=range(max(len(left_values), len(right_values))), dtype=bool)
    try:
        return left_values.eq(right_values).fillna(False) | (left_values.isna() & right_values.isna())
    except Exception:
        return pd.Series(False, index=range(len(left_values)), dtype=bool)


def _changed_count(before: pd.Series, after: pd.Series) -> int:
    if len(before) != len(after):
        return abs(len(before) - len(after))
    return int((~_series_equal_mask(before, after)).sum())


def _add_categories(series: pd.Series, values: Sequence[Any]) -> pd.Series:
    if not isinstance(series.dtype, pd.CategoricalDtype):
        return series
    additions: list[Any] = []
    categories = list(series.cat.categories)
    for value in values:
        try:
            if bool(pd.isna(value)):
                continue
        except (TypeError, ValueError):
            pass
        if value not in categories and value not in additions:
            additions.append(value)
    return series.cat.add_categories(additions) if additions else series


def _fill_constant(series: pd.Series, value: Any, *, limit: int | None = None) -> pd.Series:
    working = _add_categories(series.copy(), [value])
    try:
        return working.fillna(value, limit=limit)
    except (TypeError, ValueError):
        if ptypes.is_integer_dtype(working.dtype):
            try:
                numeric_value = float(value)
                widened = pd.to_numeric(working, errors="coerce").astype("Float64")
                return widened.fillna(numeric_value, limit=limit)
            except (TypeError, ValueError):
                pass
        widened = working.astype("object")
        mask = widened.isna()
        if limit is not None:
            selected = widened.index[mask][: max(0, int(limit))]
            widened.loc[selected] = value
        else:
            widened.loc[mask] = value
        return widened


def _mode_value(series: pd.Series) -> Any:
    mode = series.dropna().mode()
    return mode.iloc[0] if not mode.empty else pd.NA


def _group_statistic(frame: pd.DataFrame, column: str, group_by: list[str], strategy: str) -> pd.Series:
    keys = [frame[name] for name in group_by]
    source = frame[column]
    if strategy in {"mean", "median", "min", "max"}:
        numeric = pd.to_numeric(source, errors="coerce")
        return numeric.groupby(keys, dropna=False).transform(strategy)
    if strategy == "mode":
        return source.groupby(keys, dropna=False).transform(_mode_value)
    raise TransformationError(f"Unsupported grouped missing-value strategy: {strategy}")


def _numeric_fill_compatible(series: pd.Series) -> bool:
    """Return whether numeric missing-value strategies can safely use a column."""

    non_missing = series.dropna()
    if non_missing.empty or ptypes.is_numeric_dtype(series.dtype):
        return True
    converted = pd.to_numeric(non_missing, errors="coerce")
    return bool(converted.notna().all())


def _fill_missing_column(
    frame: pd.DataFrame,
    column: str,
    operation: Mapping[str, Any],
) -> tuple[pd.Series, dict[str, Any]]:
    source = frame[column].copy()
    strategy = _clean_text(operation.get("strategy") or "constant").casefold()
    strategy = {"forward_fill": "forward", "backward_fill": "backward"}.get(strategy, strategy)
    if strategy not in FILL_STRATEGIES:
        raise TransformationError(f"Unsupported missing-value strategy: {strategy}")
    limit_raw = operation.get("limit")
    limit = int(limit_raw) if limit_raw not in {None, "", 0, "0"} else None
    group_by = [
        name
        for name in _list_of_text(operation.get("group_by"))
        if name in frame.columns and name != column
    ]
    before = int(source.isna().sum())

    if strategy == "constant":
        result = _fill_constant(source, operation.get("value"), limit=limit)
    elif strategy == "zero":
        result = _fill_constant(source, 0, limit=limit)
    elif strategy == "empty_string":
        result = _fill_constant(source, "", limit=limit)
    elif strategy in {"forward", "backward"}:
        method = "ffill" if strategy == "forward" else "bfill"
        if group_by:
            grouped = source.groupby([frame[name] for name in group_by], dropna=False)
            result = grouped.ffill(limit=limit) if method == "ffill" else grouped.bfill(limit=limit)
        else:
            result = source.ffill(limit=limit) if method == "ffill" else source.bfill(limit=limit)
    elif strategy == "interpolate":
        numeric = pd.to_numeric(source, errors="coerce")
        interpolation_method = _clean_text(operation.get("interpolation_method") or "linear")
        direction = _clean_text(operation.get("direction") or "both")
        if group_by:
            result = numeric.groupby([frame[name] for name in group_by], dropna=False).transform(
                lambda item: item.interpolate(
                    method=interpolation_method,
                    limit=limit,
                    limit_direction=direction,
                )
            )
        else:
            result = numeric.interpolate(
                method=interpolation_method,
                limit=limit,
                limit_direction=direction,
            )
    else:
        if group_by:
            fill_values = _group_statistic(frame, column, group_by, strategy)
            result = source.copy()
            mask = result.isna() & fill_values.notna()
            if limit is not None:
                selected = result.index[mask][: max(0, int(limit))]
                mask = result.index.isin(selected)
            result = _add_categories(result, fill_values.loc[mask].dropna().unique().tolist())
            try:
                result.loc[mask] = fill_values.loc[mask]
            except (TypeError, ValueError):
                result = result.astype("object")
                result.loc[mask] = fill_values.loc[mask].astype("object")
        else:
            if strategy in {"mean", "median", "min", "max"}:
                numeric = pd.to_numeric(source, errors="coerce")
                value = getattr(numeric, strategy)()
            else:
                value = _mode_value(source)
            result = _fill_constant(source, value, limit=limit)

    after = int(result.isna().sum())
    return result, {
        "column": column,
        "strategy": strategy,
        "group_by": group_by,
        "missing_before": before,
        "missing_after": after,
        "filled": max(0, before - after),
        "dtype_before": str(source.dtype),
        "dtype_after": str(result.dtype),
    }


def _convert_boolean(series: pd.Series, *, errors: str) -> pd.Series:
    true_values = {"true", "yes", "tak", "1", "y", "t"}
    false_values = {"false", "no", "nie", "0", "n", "f"}

    def convert(value: Any) -> Any:
        if pd.isna(value):
            return pd.NA
        if isinstance(value, (bool, np.bool_)):
            return bool(value)
        folded = str(value).strip().casefold()
        if folded in true_values:
            return True
        if folded in false_values:
            return False
        if errors == "raise":
            raise TransformationError(f"Cannot convert {value!r} to boolean")
        return value if errors == "ignore" else pd.NA

    converted = series.map(convert)
    if errors == "ignore" and not converted.dropna().map(lambda value: isinstance(value, (bool, np.bool_))).all():
        return converted.astype("object")
    return converted.astype("boolean")


def _convert_series(series: pd.Series, operation: Mapping[str, Any]) -> pd.Series:
    dtype = _clean_text(operation.get("dtype") or "string").casefold()
    errors = _clean_text(operation.get("errors") or "coerce").casefold()
    if errors not in {"raise", "coerce", "ignore"}:
        errors = "coerce"
    if dtype in {"string", "text", "str"}:
        return series.astype("string")
    if dtype in {"integer", "int", "int64"}:
        numeric = pd.to_numeric(series, errors=errors)
        return numeric if errors == "ignore" and not ptypes.is_numeric_dtype(numeric) else numeric.astype("Int64")
    if dtype in {"number", "numeric", "float", "float64"}:
        numeric = pd.to_numeric(series, errors=errors)
        return numeric if errors == "ignore" and not ptypes.is_numeric_dtype(numeric) else numeric.astype("Float64")
    if dtype in {"boolean", "bool"}:
        return _convert_boolean(series, errors=errors)
    if dtype in {"date", "datetime", "timestamp"}:
        converted = pd.to_datetime(
            series,
            errors=errors,
            format=_clean_text(operation.get("date_format") or operation.get("format")) or None,
            dayfirst=bool(operation.get("dayfirst", False)),
            utc=bool(operation.get("utc", False)),
        )
        if errors == "ignore" and not ptypes.is_datetime64_any_dtype(converted):
            return converted
        return converted.dt.normalize() if dtype == "date" else converted
    if dtype in {"category", "categorical"}:
        return series.astype("category")
    raise TransformationError(f"Unsupported target type: {dtype}")


def _text_result(series: pd.Series, action: str, operation: Mapping[str, Any]) -> pd.Series:
    text = series.astype("string")
    if action == "strip":
        return text.str.strip()
    if action == "lower":
        return text.str.lower()
    if action == "upper":
        return text.str.upper()
    if action == "title":
        return text.str.title()
    if action == "normalize_whitespace":
        return text.str.replace(r"\s+", " ", regex=True).str.strip()
    if action == "replace_text":
        pattern = str(operation.get("pattern") or "")
        replacement = str(operation.get("replacement") or "")
        if not pattern:
            raise TransformationError("replace_text requires a non-empty pattern")
        regex = bool(operation.get("regex", False))
        case_sensitive = bool(operation.get("case_sensitive", True))
        whole_cell = bool(operation.get("whole_cell", False))
        if whole_cell:
            if regex:
                flags = 0 if case_sensitive else re.IGNORECASE
                mask = text.str.fullmatch(pattern, case=case_sensitive, flags=flags, na=False)
            elif case_sensitive:
                mask = text.eq(pattern).fillna(False)
            else:
                mask = text.str.casefold().eq(pattern.casefold()).fillna(False)
            result = text.copy()
            result.loc[mask] = replacement
            return result
        if regex:
            flags = 0 if case_sensitive else re.IGNORECASE
            return text.str.replace(pattern, replacement, regex=True, flags=flags)
        if case_sensitive:
            return text.str.replace(pattern, replacement, regex=False)
        return text.str.replace(re.escape(pattern), replacement, regex=True, flags=re.IGNORECASE)
    raise TransformationError(f"Unsupported text operation: {action}")


def _date_part(series: pd.Series, part: str) -> pd.Series:
    converted = series if ptypes.is_datetime64_any_dtype(series) else pd.to_datetime(series, errors="coerce")
    key = _clean_text(part).casefold()
    if key == "year":
        return converted.dt.year.astype("Int64")
    if key == "quarter":
        return converted.dt.quarter.astype("Int64")
    if key == "month":
        return converted.dt.month.astype("Int64")
    if key == "month_name":
        return converted.dt.month_name().astype("string")
    if key == "week":
        return converted.dt.isocalendar().week.astype("Int64")
    if key == "day":
        return converted.dt.day.astype("Int64")
    if key == "day_of_week":
        return converted.dt.dayofweek.astype("Int64")
    if key == "day_name":
        return converted.dt.day_name().astype("string")
    if key == "hour":
        return converted.dt.hour.astype("Int64")
    if key == "minute":
        return converted.dt.minute.astype("Int64")
    if key == "date":
        return converted.dt.normalize()
    raise TransformationError(f"Unsupported date part: {part}")


def _numeric_series(series: pd.Series, errors: str) -> pd.Series:
    return pd.to_numeric(series, errors="coerce" if errors == "coerce" else "raise").astype("Float64")


def _operation_targets(columns: Sequence[str], operation: Mapping[str, Any]) -> dict[str, str]:
    target = _clean_text(operation.get("target"))
    suffix = str(operation.get("target_suffix") or "")
    if target:
        if len(columns) != 1:
            raise TransformationError("A single target column can be used only with one source column")
        return {str(columns[0]): target}
    if suffix:
        return {str(column): f"{column}{suffix}" for column in columns}
    return {str(column): str(column) for column in columns}


def _apply_one(
    frame: pd.DataFrame,
    operation: Mapping[str, Any],
    *,
    strict: bool,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    kind = _operation_type(operation)
    if kind not in SUPPORTED_TRANSFORM_OPERATIONS:
        raise TransformationError(f"Unsupported transform operation: {kind or '<blank>'}")

    result = frame.copy()
    requested = operation_columns(operation)
    existing, missing = _existing_columns(result, requested, strict=strict, operation_label=kind)
    report: dict[str, Any] = {
        "type": kind,
        "columns": existing,
        "missing_columns": missing,
        "records_before": int(len(frame)),
        "columns_before": int(len(frame.columns)),
        "missing_before": int(frame.isna().sum().sum()),
        "affected": 0,
        "warnings": [],
    }
    if missing:
        report["warnings"].append(f"Missing column(s) skipped: {', '.join(missing)}")

    if kind == "fillna":
        explicit_columns = bool(requested)
        columns = existing or [str(column) for column in result.columns]
        if not columns:
            raise TransformationError("fillna requires at least one column")
        strategy = _clean_text(operation.get("strategy") or "constant").casefold()
        strategy = {"forward_fill": "forward", "backward_fill": "backward"}.get(strategy, strategy)
        if strategy in {"mean", "median", "min", "max", "interpolate"}:
            incompatible = [column for column in columns if not _numeric_fill_compatible(result[column])]
            if incompatible and explicit_columns and strict:
                raise TransformationError(
                    f"fillna strategy '{strategy}' requires numeric-compatible columns: {', '.join(incompatible)}"
                )
            if incompatible:
                columns = [column for column in columns if column not in incompatible]
                report["warnings"].append(
                    f"Non-numeric column(s) skipped for {strategy}: {', '.join(incompatible)}"
                )
        if not columns:
            report["details"] = []
            report["warnings"].append("No compatible columns required filling.")
        details: list[dict[str, Any]] = []
        add_indicator = bool(operation.get("add_indicator", False))
        indicator_suffix = str(operation.get("indicator_suffix") or "_was_missing")
        for column in columns:
            before = result[column].copy()
            if add_indicator:
                indicator = f"{column}{indicator_suffix}"
                counter = 2
                while indicator in result.columns:
                    indicator = f"{column}{indicator_suffix}_{counter}"
                    counter += 1
                result[indicator] = before.isna().astype("boolean")
            transformed, detail = _fill_missing_column(result, column, operation)
            result[column] = transformed
            report["affected"] += int(detail.get("filled") or 0)
            details.append(detail)
        report["details"] = details

    elif kind == "drop_missing_rows":
        subset = existing or None
        before_rows = len(result)
        minimum_non_null = operation.get("minimum_non_null")
        if minimum_non_null not in {None, ""}:
            result = result.dropna(subset=subset, thresh=int(minimum_non_null))
        else:
            how = _clean_text(operation.get("how") or "any").casefold()
            result = result.dropna(subset=subset, how="all" if how == "all" else "any")
        report["affected"] = int(before_rows - len(result))

    elif kind == "drop_missing_columns":
        candidates = existing or [str(column) for column in result.columns]
        protected = set(_list_of_text(operation.get("protected_columns")))
        threshold = float(operation.get("threshold") if operation.get("threshold") is not None else 1.0)
        threshold = min(1.0, max(0.0, threshold))
        dropped = [
            column
            for column in candidates
            if column not in protected and float(result[column].isna().mean()) >= threshold
        ]
        result = result.drop(columns=dropped)
        report["affected"] = len(dropped)
        report["details"] = {"dropped_columns": dropped, "threshold": threshold, "protected_columns": sorted(protected)}

    elif kind == "astype":
        if not existing:
            raise TransformationError("astype requires at least one existing column")
        changes: dict[str, dict[str, str]] = {}
        for column in existing:
            before = result[column].copy()
            transformed = _convert_series(before, operation)
            result[column] = transformed
            report["affected"] += _changed_count(before, transformed)
            changes[column] = {"before": str(before.dtype), "after": str(transformed.dtype)}
        report["details"] = {"dtype_changes": changes, "errors": operation.get("errors")}

    elif kind in {"strip", "lower", "upper", "title", "normalize_whitespace", "replace_text"}:
        if not existing:
            raise TransformationError(f"{kind} requires at least one existing column")
        for column in existing:
            before = result[column].copy()
            transformed = _text_result(before, kind, operation)
            result[column] = transformed
            report["affected"] += _changed_count(before, transformed)

    elif kind == "round":
        if not existing:
            raise TransformationError("round requires at least one existing column")
        errors = _clean_text(operation.get("errors") or "coerce")
        for column in existing:
            before = result[column].copy()
            transformed = _numeric_series(before, errors).round(int(operation.get("decimals") or 0))
            result[column] = transformed
            report["affected"] += _changed_count(before, transformed)

    elif kind == "clip":
        if not existing:
            raise TransformationError("clip requires at least one existing column")
        lower = operation.get("lower")
        upper = operation.get("upper")
        lower_value = None if lower in {None, ""} else float(lower)
        upper_value = None if upper in {None, ""} else float(upper)
        if lower_value is None and upper_value is None:
            raise TransformationError("clip requires lower and/or upper")
        errors = _clean_text(operation.get("errors") or "coerce")
        for column in existing:
            before = result[column].copy()
            transformed = _numeric_series(before, errors).clip(lower=lower_value, upper=upper_value)
            result[column] = transformed
            report["affected"] += _changed_count(before, transformed)

    elif kind == "absolute":
        if not existing:
            raise TransformationError("absolute requires at least one existing column")
        errors = _clean_text(operation.get("errors") or "coerce")
        targets = _operation_targets(existing, operation)
        for column in existing:
            numeric = _numeric_series(result[column], errors)
            transformed = numeric.abs()
            target = targets[column]
            before = result[target].copy() if target in result.columns else None
            result[target] = transformed
            report["affected"] += int(len(result)) if before is None else _changed_count(before, transformed)
        report["details"] = {"targets": targets}

    elif kind == "arithmetic":
        if not existing:
            raise TransformationError("arithmetic requires at least one existing column")
        operator = _clean_text(operation.get("operator") or "multiply")
        value = float(operation.get("value") if operation.get("value") not in {None, ""} else 1.0)
        errors = _clean_text(operation.get("errors") or "coerce")
        targets = _operation_targets(existing, operation)
        for column in existing:
            numeric = _numeric_series(result[column], errors)
            if operator == "add":
                transformed = numeric + value
            elif operator == "subtract":
                transformed = numeric - value
            elif operator == "multiply":
                transformed = numeric * value
            elif operator == "divide":
                if value == 0:
                    raise TransformationError("arithmetic divide cannot use zero")
                transformed = numeric / value
            elif operator == "power":
                transformed = numeric.pow(value)
            else:
                raise TransformationError(f"Unsupported arithmetic operator: {operator}")
            if bool(operation.get("replace_infinite", True)):
                transformed = transformed.replace([np.inf, -np.inf], pd.NA)
            target = targets[column]
            before = result[target].copy() if target in result.columns else None
            result[target] = transformed
            report["affected"] += int(len(result)) if before is None else _changed_count(before, transformed)
        report["details"] = {"operator": operator, "value": value, "targets": targets}

    elif kind == "scale":
        if not existing:
            raise TransformationError("scale requires at least one existing column")
        method = _clean_text(operation.get("method") or "standard")
        errors = _clean_text(operation.get("errors") or "coerce")
        targets = _operation_targets(existing, operation)
        for column in existing:
            numeric = _numeric_series(result[column], errors)
            if method == "standard":
                center = numeric.mean()
                spread = numeric.std(ddof=int(operation.get("ddof") or 0))
            elif method == "robust":
                center = numeric.median()
                spread = numeric.quantile(0.75) - numeric.quantile(0.25)
            elif method == "minmax":
                minimum = numeric.min()
                maximum = numeric.max()
                spread = maximum - minimum
                center = minimum
            else:
                raise TransformationError(f"Unsupported scale method: {method}")
            if pd.isna(spread) or float(spread) == 0.0:
                transformed = pd.Series(0.0, index=numeric.index, dtype="Float64").mask(numeric.isna())
            else:
                transformed = ((numeric - center) / spread).astype("Float64")
            target = targets[column]
            before = result[target].copy() if target in result.columns else None
            result[target] = transformed
            report["affected"] += int(len(result)) if before is None else _changed_count(before, transformed)
        report["details"] = {"method": method, "targets": targets}

    elif kind == "concat":
        if not existing:
            raise TransformationError("concat requires at least one existing column")
        target = _clean_text(operation.get("target"))
        if not target:
            raise TransformationError("concat requires target")
        separator = str(operation.get("separator") if operation.get("separator") is not None else " ")
        skip_missing = bool(operation.get("skip_missing", True))
        values = result[existing].astype("string")
        if skip_missing:
            transformed = values.apply(
                lambda row: separator.join(str(value) for value in row.dropna().tolist()),
                axis=1,
            ).astype("string")
        else:
            transformed = values.fillna("").agg(separator.join, axis=1).astype("string")
        before = result[target].copy() if target in result.columns else None
        result[target] = transformed
        report["affected"] = int(len(result)) if before is None else _changed_count(before, transformed)
        report["details"] = {"target": target, "separator": separator, "skip_missing": skip_missing}

    elif kind == "coalesce":
        if not existing:
            raise TransformationError("coalesce requires at least one existing column")
        target = _clean_text(operation.get("target"))
        if not target:
            raise TransformationError("coalesce requires target")
        transformed = result[existing].bfill(axis=1).iloc[:, 0]
        before = result[target].copy() if target in result.columns else None
        result[target] = transformed
        report["affected"] = int(len(result)) if before is None else _changed_count(before, transformed)
        report["details"] = {"target": target}

    elif kind == "derive":
        target = _clean_text(operation.get("target"))
        expression = _clean_text(operation.get("expression"))
        if not target or not expression:
            raise TransformationError("derive requires target and expression")
        before = result[target].copy() if target in result.columns else None
        result[target] = result.eval(expression, engine="python", parser="pandas")
        report["affected"] = int(len(result)) if before is None else _changed_count(before, result[target])
        report["details"] = {"target": target, "expression": expression}

    elif kind == "parse_datetime":
        if len(existing) != 1:
            raise TransformationError("parse_datetime requires exactly one existing source column")
        source = existing[0]
        target = _clean_text(operation.get("target")) or source
        errors = _clean_text(operation.get("errors") or "coerce")
        transformed = pd.to_datetime(
            result[source],
            errors=errors,
            format=_clean_text(operation.get("date_format") or operation.get("format")) or None,
            dayfirst=bool(operation.get("dayfirst", True)),
            utc=bool(operation.get("utc", False)),
        )
        before = result[target].copy() if target in result.columns else None
        result[target] = transformed
        report["affected"] = int(len(result)) if before is None else _changed_count(before, transformed)
        report["details"] = {
            "source": source,
            "target": target,
            "format": operation.get("date_format") or operation.get("format"),
            "dayfirst": bool(operation.get("dayfirst", True)),
            "utc": bool(operation.get("utc", False)),
        }

    elif kind == "date_part":
        if len(existing) != 1:
            raise TransformationError("date_part requires exactly one existing source column")
        source = existing[0]
        part = _clean_text(operation.get("part") or "year")
        target = _clean_text(operation.get("target")) or f"{source}_{part}"
        transformed = _date_part(result[source], part)
        before = result[target].copy() if target in result.columns else None
        result[target] = transformed
        report["affected"] = int(len(result)) if before is None else _changed_count(before, transformed)
        report["details"] = {"source": source, "part": part, "target": target}

    elif kind == "sort":
        if not existing:
            raise TransformationError("sort requires at least one existing column")
        ascending_raw = operation.get("ascending", True)
        if isinstance(ascending_raw, Sequence) and not isinstance(ascending_raw, (str, bytes, bytearray)):
            ascending: bool | list[bool] = [bool(value) for value in ascending_raw]
            if len(ascending) != len(existing):
                ascending = bool(ascending[0]) if ascending else True
        else:
            ascending = bool(ascending_raw)
        result = result.sort_values(
            existing,
            ascending=ascending,
            na_position=_clean_text(operation.get("na_position") or "last"),
            kind="mergesort",
        )
        report["affected"] = int(len(result))

    elif kind == "deduplicate":
        before_rows = len(result)
        keep_raw = operation.get("keep", "first")
        keep: Literal["first", "last"] | bool
        if keep_raw in {False, "false", "False", "none", "None"}:
            keep = False
        else:
            keep = "last" if str(keep_raw).casefold() == "last" else "first"
        result = result.drop_duplicates(subset=existing or None, keep=keep)
        report["affected"] = int(before_rows - len(result))
        report["details"] = {"keep": keep}

    elif kind == "select":
        if not existing:
            raise TransformationError("select requires at least one existing column")
        result = result.loc[:, existing].copy()
        report["affected"] = int(len(frame.columns) - len(result.columns))

    elif kind == "drop":
        result = result.drop(columns=existing)
        report["affected"] = len(existing)

    report["records_after"] = int(len(result))
    report["columns_after"] = int(len(result.columns))
    report["missing_after"] = int(result.isna().sum().sum())
    return result, report


def apply_transform_operations(
    frame: pd.DataFrame,
    operations: Any,
    *,
    strict: bool = True,
    on_error: Literal["stop", "skip"] = "stop",
    reset_index: bool = True,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Apply an ordered transformation chain and return rich diagnostics."""

    if not isinstance(frame, pd.DataFrame):
        raise TypeError("Data Transformation requires a pandas DataFrame input.")
    result = frame.copy()
    normalised = normalise_transform_operations(operations)
    before = _frame_summary(result)
    operation_metadata: list[dict[str, Any]] = []

    for index, operation in enumerate(normalised, start=1):
        kind = _operation_type(operation)
        if not bool(operation.get("enabled", True)):
            operation_metadata.append(
                {
                    "index": index,
                    "operation_id": operation.get("operation_id"),
                    "type": kind,
                    "enabled": False,
                    "status": "DISABLED",
                    "records_before": int(len(result)),
                    "records_after": int(len(result)),
                    "columns_before": int(len(result.columns)),
                    "columns_after": int(len(result.columns)),
                }
            )
            continue
        snapshot = result
        try:
            result, info = _apply_one(result, operation, strict=strict)
            info.update(
                {
                    "index": index,
                    "operation_id": operation.get("operation_id"),
                    "enabled": True,
                    "status": "APPLIED",
                }
            )
            operation_metadata.append(info)
        except Exception as exc:
            if on_error == "skip":
                result = snapshot
                operation_metadata.append(
                    {
                        "index": index,
                        "operation_id": operation.get("operation_id"),
                        "type": kind,
                        "enabled": True,
                        "status": "SKIPPED_ERROR",
                        "error": str(exc),
                        "records_before": int(len(snapshot)),
                        "records_after": int(len(snapshot)),
                        "columns_before": int(len(snapshot.columns)),
                        "columns_after": int(len(snapshot.columns)),
                    }
                )
                continue
            raise TransformationError(f"Operation {index} ({kind}) failed: {exc}") from exc

    if reset_index:
        result = result.reset_index(drop=True)
    after = _frame_summary(result)
    return result, {
        "input": before,
        "output": after,
        "operation_count": len(normalised),
        "enabled_operation_count": sum(1 for item in normalised if bool(item.get("enabled", True))),
        "operations": operation_metadata,
        "record_delta": int(after["records"] - before["records"]),
        "column_delta": int(after["columns"] - before["columns"]),
        "missing_delta": int(after["missing_cells"] - before["missing_cells"]),
        "strict": bool(strict),
        "on_error": str(on_error),
        "reset_index": bool(reset_index),
    }


__all__ = [
    "DATE_PARTS",
    "FILL_STRATEGIES",
    "SUPPORTED_TRANSFORM_OPERATIONS",
    "TRANSFORM_OPERATION_CATEGORIES",
    "TRANSFORM_OPERATION_LABELS",
    "TransformationError",
    "apply_transform_operations",
    "default_transform_operation",
    "normalise_transform_operations",
    "operation_columns",
    "transform_operation_label",
]
