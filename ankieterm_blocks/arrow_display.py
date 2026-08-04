"""Arrow-safe presentation copies for Streamlit tables.

The helpers in this module never mutate source business data.  They only
normalise a copy when a dataframe contains labels or object values that cannot
be represented reliably by PyArrow, such as a column mixing text, integers,
bytes, lists and dictionaries.
"""

from __future__ import annotations

import json
import math
import os
import uuid
from collections.abc import Mapping, Sequence
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import Enum
from numbers import Integral, Real
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

_SIMPLE_FAMILIES = {"text", "number", "boolean", "datetime", "timedelta"}


def _is_missing_scalar(value: Any) -> bool:
    if value is None or value is pd.NA or value is pd.NaT:
        return True
    if isinstance(value, (float, np.floating)):
        try:
            return math.isnan(float(value))
        except (TypeError, ValueError):
            return False
    try:
        result = pd.isna(value)
    except Exception:
        return False
    return isinstance(result, (bool, np.bool_)) and bool(result)


def _python_scalar(value: Any) -> Any:
    if isinstance(value, np.generic):
        try:
            return value.item()
        except Exception:
            return value
    return value


def _value_family(value: Any) -> str:
    value = _python_scalar(value)
    if _is_missing_scalar(value):
        return "missing"
    if isinstance(value, Enum):
        return "enum"
    if isinstance(value, str):
        return "text"
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "bytes"
    if isinstance(value, (bool, np.bool_)):
        return "boolean"
    if isinstance(value, Decimal):
        return "decimal"
    if isinstance(value, Integral):
        return "number"
    if isinstance(value, Real):
        return "number"
    if isinstance(value, (pd.Timestamp, datetime, date, time)):
        return "datetime"
    if isinstance(value, (pd.Timedelta, timedelta)):
        return "timedelta"
    if isinstance(value, Mapping):
        return "mapping"
    if isinstance(value, (set, frozenset)):
        return "sequence"
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return "sequence"
    if isinstance(value, (os.PathLike, Path, uuid.UUID)):
        return "path"
    return f"object:{type(value).__module__}.{type(value).__qualname__}"


def _json_safe(value: Any) -> Any:
    value = _python_scalar(value)
    if _is_missing_scalar(value):
        return None
    if isinstance(value, Enum):
        return _json_safe(value.value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8", errors="replace")
    if isinstance(value, (pd.Timestamp, datetime, date, time, pd.Timedelta, timedelta)):
        try:
            return value.isoformat()
        except AttributeError:
            return str(value)
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (set, frozenset)):
        return [_json_safe(item) for item in sorted(value, key=lambda item: str(item))]
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (os.PathLike, Path, uuid.UUID)):
        return str(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (str, bool, int, float)):
        return value
    return str(value)


def _display_scalar(value: Any) -> Any:
    value = _python_scalar(value)
    if _is_missing_scalar(value):
        return pd.NA
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8", errors="replace")
    if isinstance(value, Mapping):
        return json.dumps(
            _json_safe(value),
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        )
    if isinstance(value, (set, frozenset, list, tuple)):
        return json.dumps(_json_safe(value), ensure_ascii=False, default=str)
    if isinstance(value, Enum):
        return str(_json_safe(value.value))
    if isinstance(value, (pd.Timestamp, datetime, date, time, pd.Timedelta, timedelta)):
        try:
            return value.isoformat()
        except AttributeError:
            return str(value)
    if isinstance(value, (os.PathLike, Path, uuid.UUID, Decimal)):
        return str(value)
    return str(value)


def _sample_families(series: pd.Series, *, sample_size: int = 256) -> set[str]:
    families: set[str] = set()
    seen = 0
    for value in series.array:
        family = _value_family(value)
        if family == "missing":
            continue
        families.add(family)
        seen += 1
        if seen >= sample_size:
            break
    return families


def _series_requires_normalisation(series: pd.Series) -> tuple[bool, set[str]]:
    dtype = series.dtype
    if isinstance(dtype, (pd.PeriodDtype, pd.IntervalDtype)):
        return True, {str(dtype)}

    if isinstance(dtype, pd.CategoricalDtype):
        families = {
            _value_family(value)
            for value in dtype.categories
            if _value_family(value) != "missing"
        }
        return not (len(families) <= 1 and families <= _SIMPLE_FAMILIES), families

    if not pd.api.types.is_object_dtype(dtype):
        return False, {str(dtype)}

    families = _sample_families(series)
    if not families:
        return False, families
    safe = len(families) == 1 and next(iter(families)) in _SIMPLE_FAMILIES
    return not safe, families


def unique_display_column_names(columns: Sequence[Any], *, separator: str = "__") -> list[str]:
    """Return deterministic unique string labels for presentation only."""

    used: set[str] = set()
    counters: dict[str, int] = {}
    output: list[str] = []
    for raw in columns:
        if isinstance(raw, tuple):
            base = " / ".join(str(part) for part in raw)
        else:
            base = str(raw)
        count = counters.get(base, 0) + 1
        counters[base] = count
        candidate = base if count == 1 else f"{base}{separator}{count}"
        while candidate in used:
            count += 1
            counters[base] = count
            candidate = f"{base}{separator}{count}"
        used.add(candidate)
        output.append(candidate)
    return output


def _index_requires_normalisation(index: pd.Index) -> bool:
    if isinstance(index, pd.MultiIndex):
        for level in index.levels:
            probe = pd.Series(level, dtype=object)
            required, _families = _series_requires_normalisation(probe)
            if required:
                return True
        return False
    if index.dtype != object:
        return False
    required, _families = _series_requires_normalisation(pd.Series(index, dtype=object))
    return required


def prepare_arrow_safe_frame(
    frame: pd.DataFrame,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Return a display-only dataframe and diagnostics.

    Safe columns preserve their original dtype.  Only risky columns are
    converted to pandas' nullable string dtype.  The source dataframe, its
    values, dtypes, labels and index are never modified.
    """

    if not isinstance(frame, pd.DataFrame):
        raise TypeError("prepare_arrow_safe_frame expects a pandas DataFrame")

    original_labels = list(frame.columns)
    display_labels = unique_display_column_names(original_labels)
    aliases = [
        {"position": position, "original": str(old), "display": new}
        for position, (old, new) in enumerate(zip(original_labels, display_labels, strict=True))
        if str(old) != new or old != new
    ]

    normalised: list[dict[str, Any]] = []
    prepared_columns: list[pd.Series] = []
    for position, display_name in enumerate(display_labels):
        source = frame.iloc[:, position]
        required, families = _series_requires_normalisation(source)
        if required:
            rendered = pd.Series(
                (_display_scalar(value) for value in source.array),
                index=frame.index,
                dtype="string",
                name=display_name,
            )
            normalised.append(
                {
                    "position": position,
                    "column": str(original_labels[position]),
                    "display": display_name,
                    "families": sorted(families),
                }
            )
        else:
            rendered = source.copy(deep=False)
            rendered.name = display_name
        prepared_columns.append(rendered)

    index_normalised = _index_requires_normalisation(frame.index)
    changed = bool(aliases or normalised or index_normalised)
    if not changed:
        return frame, {
            "changed": False,
            "column_aliases": [],
            "normalised_columns": [],
            "index_normalised": False,
        }

    if prepared_columns:
        rendered_frame = pd.concat(prepared_columns, axis=1, copy=False)
    else:
        rendered_frame = frame.copy(deep=False)
        rendered_frame.columns = display_labels

    if index_normalised:
        rendered_frame.index = pd.Index(
            [_display_scalar(value) for value in frame.index],
            name=frame.index.name,
            dtype="string",
        )
    else:
        rendered_frame.index = frame.index.copy(deep=False)

    rendered_frame.attrs = dict(frame.attrs)
    return rendered_frame, {
        "changed": True,
        "column_aliases": aliases,
        "normalised_columns": normalised,
        "index_normalised": index_normalised,
    }


def arrow_safe_display_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """Return ``frame`` unchanged when safe, otherwise a presentation copy."""

    return prepare_arrow_safe_frame(frame)[0]


def _frame_from_table_like(value: Any) -> pd.DataFrame | None:
    if isinstance(value, Mapping):
        try:
            return pd.DataFrame(value)
        except ValueError:
            try:
                return pd.DataFrame([value])
            except Exception:
                return None
        except Exception:
            return None
    if isinstance(value, (list, tuple, np.ndarray)):
        try:
            return pd.DataFrame(value)
        except Exception:
            return None
    return None


def arrow_safe_display_value(value: Any) -> Any:
    """Normalise only risky table-like values before Streamlit sees them."""

    if isinstance(value, pd.DataFrame):
        return arrow_safe_display_frame(value)

    if isinstance(value, pd.Series):
        name = value.name if value.name is not None else "value"
        prepared, diagnostics = prepare_arrow_safe_frame(value.to_frame(name=name))
        if not diagnostics["changed"]:
            return value
        result = prepared.iloc[:, 0]
        result.name = value.name
        return result

    try:
        from pandas.io.formats.style import Styler
    except Exception:  # pragma: no cover - pandas always provides Styler
        Styler = ()  # type: ignore[assignment]
    if Styler and isinstance(value, Styler):
        prepared, diagnostics = prepare_arrow_safe_frame(value.data)
        if not diagnostics["changed"]:
            return value
        styled = prepared.style
        if getattr(value, "caption", None):
            styled = styled.set_caption(value.caption)
        if getattr(value, "table_styles", None):
            styled = styled.set_table_styles(value.table_styles)
        return styled

    frame = _frame_from_table_like(value)
    if frame is None:
        return value
    prepared, diagnostics = prepare_arrow_safe_frame(frame)
    return prepared if diagnostics["changed"] else value


__all__ = [
    "arrow_safe_display_frame",
    "arrow_safe_display_value",
    "prepare_arrow_safe_frame",
    "unique_display_column_names",
]
