"""Shared data-source I/O used by runtime and friendly project editors.

The same persisted Data Source configuration must produce the same table in:

* the Data Source preview;
* a downstream Data Model editor before the first project run;
* the project runtime.

Historically these paths used three slightly different ``pandas.read_*`` calls.
That made manual CSV settings (especially ``header``) appear correct in one
screen while another screen interpreted the first row differently or failed to
show the dataset at all.  This module is intentionally UI-independent and is
now the single implementation of the native 3.3 source contract.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pandas as pd


def normalise_separator(config: Mapping[str, Any]) -> str | None:
    """Return a concrete CSV separator or ``None`` for automatic detection."""

    separator = config.get("separator")
    if separator is None or str(separator).strip().casefold() in {"", "auto", "detect"}:
        return None
    text = str(separator)
    return "\t" if text == "\\t" else text


def csv_read_kwargs(config: Mapping[str, Any], *, limit: int | None = None) -> dict[str, Any]:
    """Build one canonical ``pandas.read_csv`` argument set.

    ``header`` is handled explicitly.  This is important because ``False`` must
    result in ``header=None`` instead of relying on the pandas default.
    """

    separator = normalise_separator(config)
    kwargs: dict[str, Any] = {
        "encoding": str(config.get("encoding") or "utf-8"),
        "header": 0 if bool(config.get("header", True)) else None,
        "decimal": str(config.get("decimal") or ".")[:1],
        "quotechar": str(config.get("quotechar") or '"')[:1],
        "low_memory": False,
    }
    if limit is not None:
        kwargs["nrows"] = max(0, int(limit))
    if separator is None:
        kwargs.update({"sep": None, "engine": "python"})
        # ``low_memory`` is unsupported by the Python parser in a number of
        # pandas releases used by existing Ankieterm installations.
        kwargs.pop("low_memory", None)
    else:
        kwargs["sep"] = separator
    return kwargs


def sheet_name(value: Any) -> Any:
    if value in {None, ""}:
        return 0
    text = str(value).strip()
    try:
        return int(text)
    except ValueError:
        return text


def resolve_source_path(
    base_dir: str | Path,
    raw: str | Path,
    *,
    project_dir: str | Path | None = None,
) -> Path:
    """Resolve portable source paths and supported placeholders safely."""

    base = Path(base_dir).expanduser().resolve()
    project = Path(project_dir).expanduser().resolve() if project_dir is not None else None
    text = str(raw or "").strip()
    text = text.replace("${APP_ROOT}", str(base))
    if project is not None:
        text = text.replace("${PROJECT_DIR}", str(project))
    candidate = Path(text).expanduser()
    if not candidate.is_absolute():
        candidate = base / candidate
    return candidate.resolve()


def read_dataset_path(path: str | Path, config: Mapping[str, Any], *, limit: int | None = None) -> pd.DataFrame:
    """Read one configured file with the native Data Source contract."""

    candidate = Path(path).expanduser().resolve()
    suffix = candidate.suffix.casefold()
    configured_format = str(config.get("format") or "auto").strip().casefold()
    if suffix in {".csv", ".txt", ".tsv"} or configured_format == "csv":
        csv_config = dict(config)
        if suffix == ".tsv" and normalise_separator(csv_config) is None:
            csv_config["separator"] = "\t"
        return pd.read_csv(candidate, **csv_read_kwargs(csv_config, limit=limit))
    if suffix in {".xlsx", ".xls", ".xlsm"} or configured_format in {"excel", "xlsx", "xls"}:
        frame = pd.read_excel(
            candidate,
            sheet_name=sheet_name(config.get("sheet_name", 0)),
            header=0 if bool(config.get("header", True)) else None,
        )
        return frame.head(limit) if limit is not None else frame
    if suffix in {".json", ".jsonl", ".ndjson"} or configured_format in {"json", "jsonl", "ndjson"}:
        lines = (
            suffix in {".jsonl", ".ndjson"}
            or configured_format in {"jsonl", "ndjson"}
            or bool(config.get("lines", False))
        )
        frame = pd.read_json(candidate, lines=lines)
        return frame.head(limit) if limit is not None else frame
    if suffix in {".parquet", ".pq"} or configured_format == "parquet":
        frame = pd.read_parquet(candidate)
        return frame.head(limit) if limit is not None else frame
    raise ValueError(f"Unsupported source format: {suffix or configured_format or '<none>'}")


def apply_column_types(frame: pd.DataFrame, config: Mapping[str, Any]) -> pd.DataFrame:
    """Apply optional logical type overrides declared by a Data Source."""

    declared = dict(config.get("column_types") or {})
    if not declared:
        return frame
    output = frame.copy()
    for column, raw_kind in declared.items():
        if column not in output.columns:
            continue
        kind = str(raw_kind or "auto").strip().casefold()
        if kind in {"", "auto"}:
            continue
        if kind in {"number", "numeric", "float", "float64"}:
            output[column] = pd.to_numeric(output[column], errors="coerce")
        elif kind in {"integer", "int", "int64"}:
            output[column] = pd.to_numeric(output[column], errors="coerce").astype("Int64")
        elif kind in {"boolean", "bool"}:
            bool_values = {
                "true": True,
                "yes": True,
                "tak": True,
                "1": True,
                "false": False,
                "no": False,
                "nie": False,
                "0": False,
            }

            def convert_boolean(value: Any, values: dict[str, bool] = bool_values) -> Any:
                return values.get(str(value).strip().casefold()) if pd.notna(value) else pd.NA

            output[column] = output[column].map(convert_boolean).astype("boolean")
        elif kind in {"date", "datetime", "timestamp"}:
            converted = pd.to_datetime(output[column], errors="coerce", dayfirst=True)
            output[column] = converted.dt.date if kind == "date" else converted
        elif kind in {"category", "categorical"}:
            output[column] = output[column].astype("category")
        elif kind in {"string", "text", "str"}:
            output[column] = output[column].astype("string")
    return output


def read_configured_source(
    config: Mapping[str, Any],
    *,
    base_dir: str | Path,
    project_dir: str | Path | None = None,
    limit: int | None = None,
    connected_file: str | Path | None = None,
) -> tuple[pd.DataFrame, str]:
    """Materialize one Data Source config for preview or execution.

    The function intentionally does not depend on Streamlit or project models,
    which makes it usable by both the runtime and the Data Model editor.
    """

    source_config = dict(config)
    mode = str(source_config.get("source_mode") or "").strip().casefold()
    if mode not in {"upload", "existing_path", "url", "inline"}:
        raise ValueError("Data source requires source_mode: upload, existing_path, url or inline.")

    if mode == "inline":
        records = source_config.get("records")
        if not isinstance(records, list):
            raise ValueError("Inline data source requires a records list.")
        frame = pd.DataFrame(records)
        source = "inline"
    elif mode == "url":
        text = str(source_config.get("url") or "").strip()
        if not re.match(r"^https?://", text, flags=re.I):
            raise ValueError("URL data source requires an http(s) URL.")
        configured_format = str(source_config.get("format") or "csv").strip().casefold()
        if configured_format in {"json", "jsonl"}:
            frame = pd.read_json(text, lines=configured_format == "jsonl")
        elif configured_format == "parquet":
            frame = pd.read_parquet(text)
        else:
            frame = pd.read_csv(text, **csv_read_kwargs(source_config, limit=limit))
        if limit is not None and configured_format not in {"csv"}:
            frame = frame.head(limit)
        source = text
    else:
        raw_path = str(source_config.get("path") or connected_file or "").strip()
        if not raw_path:
            raise ValueError("File data source requires path or a connected file artifact.")
        path = resolve_source_path(base_dir, raw_path, project_dir=project_dir)
        if not path.exists():
            raise FileNotFoundError(path)
        frame = read_dataset_path(path, source_config, limit=limit)
        source = str(path)

    return apply_column_types(frame, source_config), source


__all__ = [
    "apply_column_types",
    "csv_read_kwargs",
    "normalise_separator",
    "read_configured_source",
    "read_dataset_path",
    "resolve_source_path",
    "sheet_name",
]
