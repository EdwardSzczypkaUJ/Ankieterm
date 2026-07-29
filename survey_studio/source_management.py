from __future__ import annotations

import csv
import io
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from core.dataset_registry import DatasetRegistry
from core.source_registry import SourceRegistry
from core.telemetry import emit, operation

from .datasets import DatasetLoader
from .storage import utc_now


class SourceManagementError(RuntimeError):
    """Raised when a source cannot be registered, previewed or validated."""


@dataclass(slots=True)
class SourcePreview:
    source_id: str
    dataset_id: str | None
    frame: pd.DataFrame
    metadata: dict[str, Any]
    logical_view: bool = True


class SourceManager:
    """Single source lifecycle service used by Sources and downstream tools.

    The project stores two related objects:

    * a *source* describes where data comes from and how it is managed;
    * a *dataset* describes the analytical table consumed by Data Modeler,
      Profiling, Filters, Charts and Reports.

    Older UI code edited source JSON directly and created dataset JSON through a
    separate path.  This service keeps both sides synchronized and treats managed
    sources (especially survey responses) differently from external files.
    """

    FILE_SOURCE_TYPES = {"csv", "excel", "xlsx", "xls", "parquet", "json", "jsonl", "ndjson"}
    SQL_SOURCE_TYPES = {"sql", "database"}

    def __init__(self, analysis_dir: str | Path) -> None:
        self.analysis_dir = Path(analysis_dir).expanduser().resolve()
        self.sources = SourceRegistry(self.analysis_dir)
        self.datasets = DatasetRegistry(self.analysis_dir)
        self.loader = DatasetLoader(self.analysis_dir)

    # ------------------------------------------------------------------
    # classification and links
    def get(self, source_id: str) -> dict[str, Any]:
        source = self.sources.get_source(source_id)
        if not source:
            raise SourceManagementError(f"Nie znaleziono źródła danych: {source_id}")
        return source

    def is_managed(self, source: dict[str, Any] | str) -> bool:
        row = self.get(source) if isinstance(source, str) else source
        return self.sources.is_managed_source(row)

    def linked_dataset(self, source: dict[str, Any] | str) -> dict[str, Any] | None:
        row = self.get(source) if isinstance(source, str) else source
        source_id = str(row.get("source_id") or "")
        preferred = self.sources.linked_dataset_id(row)
        return self.loader.linked_dataset(source_id, preferred_dataset_id=preferred)

    def linked_dataset_id(self, source: dict[str, Any] | str) -> str | None:
        row = self.get(source) if isinstance(source, str) else source
        linked = self.linked_dataset(row)
        if linked:
            return str(linked.get("dataset_id") or "") or None
        return self.sources.linked_dataset_id(row)

    def source_paths(self, source: dict[str, Any] | str) -> dict[str, str | None]:
        row = self.get(source) if isinstance(source, str) else source
        linked = self.linked_dataset(row)
        source_id = str(row.get("source_id") or "")
        config = row.get("config") if isinstance(row.get("config"), dict) else {}
        configured = str(
            config.get("path")
            or config.get("storage_path")
            or row.get("data_path")
            or row.get("path")
            or ""
        ).strip() or None
        dataset_path = None
        source_resolved = self.sources.resolve_source_path(
            row,
            config_only=not self.is_managed(row),
        )
        dataset_resolved = None
        if linked:
            for key in ("materialized_path", "data_path", "source_path", "path"):
                if linked.get(key):
                    dataset_path = str(linked[key])
                    break
            dataset_resolved = self.loader.resolve_data_path(linked)
        preferred_resolved = dataset_resolved if self.is_managed(row) else source_resolved
        return {
            "source_id": source_id,
            "configured_path": configured,
            "dataset_path": dataset_path,
            "source_resolved_path": str(source_resolved) if source_resolved else None,
            "dataset_resolved_path": str(dataset_resolved) if dataset_resolved else None,
            "resolved_path": str(preferred_resolved) if preferred_resolved else None,
        }

    def metadata_paths(self, source: dict[str, Any] | str) -> dict[str, str | None]:
        """Return exact portable metadata locations for diagnostics."""

        row = self.get(source) if isinstance(source, str) else source
        source_id = str(row.get("source_id") or "")
        dataset_id = self.linked_dataset_id(row)

        def portable(path: Path | None) -> str | None:
            if path is None:
                return None
            try:
                return path.resolve().relative_to(self.analysis_dir).as_posix()
            except ValueError:
                return str(path.resolve())

        return {
            "source_metadata_path": portable(self.sources.metadata_path(source_id)),
            "dataset_metadata_path": portable(self.datasets.metadata_path(dataset_id)) if dataset_id else None,
        }

    # ------------------------------------------------------------------
    # file inspection helpers
    @staticmethod
    def _header_heuristic(sample: str, delimiter: str, quotechar: str, sniffer_value: bool) -> bool:
        """Conservatively improve ``csv.Sniffer.has_header`` for survey-like CSV.

        ``csv.Sniffer`` frequently returns ``False`` when every data column is
        categorical (for example ``age;edu_level;fav_place``).  Those files are
        common in Ankieterm.  A machine-like, unique first row is treated as a
        header even when the standard-library heuristic misses it.  The user can
        still override the result explicitly in the editor.
        """

        try:
            rows = list(csv.reader(io.StringIO(sample), delimiter=delimiter, quotechar=quotechar))[:12]
        except Exception:
            return bool(sniffer_value)
        rows = [row for row in rows if any(str(cell).strip() for cell in row)]
        if len(rows) < 2:
            return bool(sniffer_value)
        width = len(rows[0])
        if width < 2 or any(len(row) != width for row in rows[:4]):
            return bool(sniffer_value)

        first = [str(cell).strip().lstrip("\ufeff") for cell in rows[0]]
        if any(not cell for cell in first) or len({cell.casefold() for cell in first}) != len(first):
            return bool(sniffer_value)

        identifier = re.compile(r"^[^\W\d][\w .-]*$", flags=re.UNICODE)
        identifier_ratio = sum(bool(identifier.fullmatch(cell)) for cell in first) / max(1, width)
        machine_ratio = sum("_" in cell or "-" in cell for cell in first) / max(1, width)
        common_headers = {
            "id", "name", "email", "age", "gender", "score", "category",
            "date", "time", "city", "region", "department", "customer_id",
            "respondent_id", "record_id", "edu_level", "education_level",
            "fav_animals", "fav_place", "comment", "active", "recommend",
        }
        common_ratio = sum(cell.casefold() in common_headers for cell in first) / max(1, width)

        # A header often differs in lexical type from at least one later value
        # in the same column.  This is supportive, not mandatory, because fully
        # categorical datasets may contain strings in every row.
        type_changes = 0
        for column, header_value in enumerate(first):
            later = [str(row[column]).strip() for row in rows[1:6] if column < len(row)]
            if not later:
                continue
            header_numeric = bool(re.fullmatch(r"[-+]?\d+(?:[.,]\d+)?", header_value))
            later_numeric = any(re.fullmatch(r"[-+]?\d+(?:[.,]\d+)?", value) for value in later)
            if header_numeric != later_numeric:
                type_changes += 1

        strong_machine_header = identifier_ratio >= 0.8 and (machine_ratio >= 0.2 or common_ratio >= 0.4)
        supportive_header = identifier_ratio == 1.0 and type_changes >= max(1, width // 3)
        return bool(sniffer_value or strong_machine_header or supportive_header)

    @staticmethod
    def _csv_preview_kwargs(config: dict[str, Any], *, suffix: str, limit: int) -> dict[str, Any]:
        raw_delimiter = config.get("delimiter", config.get("separator"))
        delimiter = str(raw_delimiter or ("\t" if suffix == ".tsv" else ","))
        if delimiter == "\\t":
            delimiter = "\t"
        kwargs: dict[str, Any] = {
            "encoding": str(config.get("encoding") or "utf-8"),
            "quotechar": str(config.get("quotechar") or '"')[:1],
            "decimal": str(config.get("decimal") or ".")[:1],
            "header": 0 if bool(config.get("header", True)) else None,
            "nrows": int(limit),
            "low_memory": False,
        }
        if delimiter.strip().casefold() in {"", "auto", "detect", "sniff"}:
            kwargs.update({"sep": None, "engine": "python"})
            kwargs.pop("low_memory", None)
        else:
            kwargs["sep"] = delimiter
        return kwargs

    @staticmethod
    def detect_csv_settings(data: bytes) -> dict[str, Any]:
        candidate_encodings = ("utf-8-sig", "utf-8", "cp1250", "latin1") if data.startswith(b"\xef\xbb\xbf") else ("utf-8", "utf-8-sig", "cp1250", "latin1")
        sample = None
        encoding = "utf-8"
        for candidate in candidate_encodings:
            try:
                sample = data[:32768].decode(candidate)
                encoding = candidate
                break
            except UnicodeDecodeError:
                continue
        if sample is None:
            sample = data[:32768].decode("utf-8", errors="replace")
        result: dict[str, Any] = {"encoding": encoding, "delimiter": ",", "quotechar": '"', "header": True}
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;|\t")
            result["delimiter"] = dialect.delimiter or ","
            result["quotechar"] = dialect.quotechar or '"'
        except Exception:
            counts = {delimiter: sample.count(delimiter) for delimiter in (",", ";", "\t", "|")}
            result["delimiter"] = max(counts, key=counts.get) if counts else ","
        sniffer_header = True
        try:
            sniffer_header = bool(csv.Sniffer().has_header(sample))
        except Exception:
            pass
        result["header"] = SourceManager._header_heuristic(
            sample,
            str(result["delimiter"]),
            str(result["quotechar"]),
            sniffer_header,
        )
        return result

    @classmethod
    def detect_path_settings(cls, path: str | Path, source_type: str) -> dict[str, Any]:
        candidate = Path(path).expanduser()
        if not candidate.exists() or not candidate.is_file():
            raise SourceManagementError(f"Plik nie istnieje: {path}")
        if str(source_type).casefold() == "csv":
            return cls.detect_csv_settings(candidate.read_bytes())
        return {}

    @staticmethod
    def _read_candidate_bytes(
        data: bytes,
        *,
        filename: str,
        source_type: str,
        config: dict[str, Any],
        limit: int,
    ) -> pd.DataFrame:
        stream = io.BytesIO(data)
        source_type = str(source_type or "").casefold()
        suffix = Path(filename).suffix.casefold()
        if source_type == "csv" or suffix in {".csv", ".txt", ".tsv"}:
            return pd.read_csv(
                stream,
                **SourceManager._csv_preview_kwargs(config, suffix=suffix, limit=limit),
            )
        if source_type in {"excel", "xlsx", "xls"} or suffix in {".xlsx", ".xls", ".xlsm"}:
            frame = pd.read_excel(
                stream,
                sheet_name=config.get("sheet_name") or 0,
                header=0 if bool(config.get("header", True)) else None,
            )
            return frame.head(limit)
        if source_type == "parquet" or suffix in {".parquet", ".pq"}:
            frame = pd.read_parquet(stream)
            return frame.head(limit)
        if source_type in {"json", "jsonl", "ndjson"} or suffix in {".json", ".jsonl", ".ndjson"}:
            frame = pd.read_json(stream, lines=source_type in {"jsonl", "ndjson"} or suffix in {".jsonl", ".ndjson"})
            return frame.head(limit)
        raise SourceManagementError(f"Nieobsługiwany typ źródła: {source_type or suffix}")

    @classmethod
    def preview_candidate(
        cls,
        *,
        source_type: str,
        config: dict[str, Any],
        limit: int = 50,
        uploaded_bytes: bytes | None = None,
        filename: str = "source.csv",
        path: str | Path | None = None,
    ) -> pd.DataFrame:
        if uploaded_bytes is not None:
            return cls._read_candidate_bytes(
                uploaded_bytes,
                filename=filename,
                source_type=source_type,
                config=config,
                limit=limit,
            )
        if path in {None, ""}:
            raise SourceManagementError("Wskaż plik lub ścieżkę źródła.")
        candidate = Path(str(path)).expanduser()
        if not candidate.exists() or not candidate.is_file():
            raise SourceManagementError(f"Plik nie istnieje: {path}")
        source_type = str(source_type or "").casefold()
        suffix = candidate.suffix.casefold()
        if source_type == "csv" or suffix in {".csv", ".txt", ".tsv"}:
            return pd.read_csv(
                candidate,
                **SourceManager._csv_preview_kwargs(config, suffix=suffix, limit=limit),
            )
        if source_type in {"excel", "xlsx", "xls"} or suffix in {".xlsx", ".xls", ".xlsm"}:
            return pd.read_excel(
                candidate,
                sheet_name=config.get("sheet_name") or 0,
                header=0 if bool(config.get("header", True)) else None,
            ).head(limit)
        if source_type == "parquet" or suffix in {".parquet", ".pq"}:
            return pd.read_parquet(candidate).head(limit)
        if source_type in {"json", "jsonl", "ndjson"} or suffix in {".json", ".jsonl", ".ndjson"}:
            return pd.read_json(
                candidate,
                lines=source_type in {"jsonl", "ndjson"} or suffix in {".jsonl", ".ndjson"},
            ).head(limit)
        raise SourceManagementError(f"Nieobsługiwany typ źródła: {source_type or suffix}")

    # ------------------------------------------------------------------
    # managed source refresh/reconciliation
    def refresh_managed(self, source_id: str) -> dict[str, Any]:
        source = self.get(source_id)
        source_type = str(source.get("source_type") or "").casefold()
        config = source.get("config") if isinstance(source.get("config"), dict) else {}
        if source_type == "survey":
            survey_id = str(config.get("survey_id") or source.get("survey_id") or "").strip()
            if not survey_id:
                raise SourceManagementError("Źródło ankietowe nie zawiera survey_id.")
            from .surveys import SurveyService

            SurveyService(self.analysis_dir).materialize_responses(survey_id, set_active=False)
            return self.get(source_id)
        return source

    def reconcile(self, source_id: str, *, refresh_missing_managed: bool = True) -> dict[str, Any]:
        """Repair source/dataset links without validating a new external path.

        Managed sources are owned by another module and their materialized
        dataset is authoritative, so both metadata records can be synchronized
        immediately.  For external sources, however, ``config.path`` may be a
        newly edited candidate.  Reconciliation must not copy that candidate to
        the validated dataset (or restore the old dataset path into config)
        before a successful validation.
        """

        source = self.get(source_id)
        managed = self.is_managed(source)
        if managed and refresh_missing_managed:
            managed_dataset = self.linked_dataset(source)
            managed_path = self.loader.resolve_data_path(managed_dataset) if managed_dataset else None
            source_type = str(source.get("source_type") or "").casefold()
            survey_contract_stale = (
                source_type == "survey"
                and self.loader.needs_survey_contract_refresh(managed_dataset)
            )
            if managed_dataset is None or managed_path is None or survey_contract_stale:
                # This is also the automatic migration path for older projects
                # whose survey source pointed at a definition/metadata export or
                # at a physical q_* response table.
                source = self.refresh_managed(source_id)

        linked = self.linked_dataset(source)
        source_patch: dict[str, Any] = {}
        if not linked:
            return source

        dataset_id = str(linked.get("dataset_id") or "")
        if not dataset_id:
            return source
        config = dict(source.get("config") or {})
        if str(source.get("dataset_id") or "") != dataset_id:
            source_patch["dataset_id"] = dataset_id
        if str(config.get("dataset_id") or "") != dataset_id:
            source_patch["config"] = {"dataset_id": dataset_id}

        dataset_patch = dict(linked)
        dataset_changed = False
        if str(dataset_patch.get("source_id") or "") != source_id:
            dataset_patch["source_id"] = source_id
            dataset_changed = True

        if managed:
            resolved = self.loader.resolve_data_path(dataset_patch)
            portable = None
            if resolved:
                try:
                    portable = resolved.relative_to(self.analysis_dir).as_posix()
                except ValueError:
                    portable = str(resolved)
            if not portable:
                portable = str(
                    dataset_patch.get("materialized_path")
                    or dataset_patch.get("data_path")
                    or dataset_patch.get("source_path")
                    or dataset_patch.get("path")
                    or ""
                ).strip() or None
            if portable:
                source_patch["config"] = dict(source_patch.get("config") or {}) | {
                    "path": portable,
                    "storage_path": portable,
                    "dataset_id": dataset_id,
                }
                if str(source.get("data_path") or "") != portable:
                    source_patch["data_path"] = portable
                for key in ("materialized_path", "data_path", "source_path", "path"):
                    if dataset_patch.get(key) != portable:
                        dataset_patch[key] = portable
                        dataset_changed = True
                preview_meta = dataset_patch.get("preview_meta")
                if isinstance(preview_meta, dict) and preview_meta.get("path") != portable:
                    dataset_patch["preview_meta"] = dict(preview_meta) | {"path": portable}
                    dataset_changed = True
                config_snapshot = dataset_patch.get("config_snapshot")
                if isinstance(config_snapshot, dict) and config_snapshot.get("path") != portable:
                    dataset_patch["config_snapshot"] = dict(config_snapshot) | {"path": portable}
                    dataset_changed = True
            if dataset_patch.get("status") == "ready" and str(source.get("status") or "") == "validated":
                dataset_patch["status"] = "validated"
                dataset_changed = True

        if dataset_changed:
            self.datasets.save_dataset(dataset_patch, set_active=False)
        if source_patch:
            self.sources.update_source(source_id, source_patch)
            source = self.get(source_id)
        return source

    # ------------------------------------------------------------------
    # preview / validation / activation
    @staticmethod
    def _preview_metadata(
        frame: pd.DataFrame,
        *,
        path: str | None,
        source_type: str,
        dataset_id: str | None,
    ) -> dict[str, Any]:
        return {
            "path": path,
            "source_type": source_type,
            "dataset_id": dataset_id,
            "rows_preview": int(len(frame.index)),
            "columns_count": int(len(frame.columns)),
            "columns": [str(column) for column in frame.columns],
            "dtypes": {str(column): str(dtype) for column, dtype in frame.dtypes.items()},
            "error": None,
            "previewed_at": utc_now(),
        }

    def preview(self, source_id: str, *, limit: int = 100, logical_view: bool = True) -> SourcePreview:
        source = self.reconcile(source_id)
        try:
            with operation(
                "studio.source.preview",
                object_type="source",
                object_id=source_id,
                source="source_manager",
                started_message="Rozpoczęto podgląd źródła danych.",
                success_message="Podgląd źródła danych jest gotowy.",
                failure_message="Podgląd źródła danych nie powiódł się",
                tag="source-preview",
                metadata={"limit": int(limit), "logical_view": bool(logical_view)},
            ) as span:
                validation = source.get("validation") if isinstance(source.get("validation"), dict) else {}
                use_linked_dataset = self.is_managed(source) or (
                    str(source.get("status") or "").casefold() in {"validated", "ready", "active", "ok"}
                    and str(validation.get("status") or "valid").casefold() == "valid"
                    and self.linked_dataset(source) is not None
                )
                if use_linked_dataset:
                    frame, linked = self.loader.load_source(
                        source_id,
                        limit=limit,
                        apply_mappings=logical_view,
                    )
                else:
                    frame = self.loader.load_source_config(source_id, limit=limit)
                    linked = self.linked_dataset(source)
                dataset_id = str((linked or {}).get("dataset_id") or self.linked_dataset_id(source) or "") or None
                paths = self.source_paths(source)
                resolved_path = paths.get("resolved_path")
                portable_path = None
                if resolved_path:
                    portable_path = self.sources.portable_path(str(resolved_path))
                meta = self._preview_metadata(
                    frame,
                    path=(
                        paths.get("dataset_path") or portable_path or paths.get("configured_path")
                        if self.is_managed(source)
                        else portable_path or paths.get("configured_path")
                    ),
                    source_type=str(source.get("source_type") or ""),
                    dataset_id=dataset_id,
                )
                self.sources.update_source(source_id, {"preview": meta})
                span.complete(rows=len(frame), columns=len(frame.columns), dataset_id=dataset_id)
                return SourcePreview(source_id, dataset_id, frame, meta, logical_view)
        except Exception as exc:
            self.sources.update_source(
                source_id,
                {
                    "preview": {
                        "error": str(exc),
                        "failed_at": utc_now(),
                        "logical_view": bool(logical_view),
                    }
                },
            )
            raise

    def validate(self, source_id: str, *, activate: bool = False, preview_limit: int = 1000) -> dict[str, Any]:
        source = self.reconcile(source_id)
        self.sources.update_source(source_id, {"status": "validating"})
        try:
            with operation(
                "studio.source.validate",
                object_type="source",
                object_id=source_id,
                source="source_manager",
                started_message="Rozpoczęto walidację źródła danych.",
                success_message="Źródło danych zostało zwalidowane.",
                failure_message="Walidacja źródła danych nie powiodła się",
                tag="source-validation",
                metadata={"source_type": source.get("source_type"), "managed": self.is_managed(source)},
            ) as span:
                if self.is_managed(source):
                    source = self.refresh_managed(source_id)
                if self.is_managed(source):
                    frame, linked = self.loader.load_source(
                        source_id,
                        limit=preview_limit,
                        apply_mappings=False,
                    )
                else:
                    frame = self.loader.load_source_config(source_id, limit=preview_limit)
                    linked = self.linked_dataset(source)
                paths = self.source_paths(source)
                resolved_path = paths.get("resolved_path")
                if self.is_managed(source):
                    path = paths.get("dataset_path") or (
                        self.sources.portable_path(str(resolved_path)) if resolved_path else None
                    )
                else:
                    # A successful validation commits the *current* source
                    # configuration.  Never fall back to the previously
                    # validated dataset path here.
                    path = self.sources.portable_path(str(resolved_path)) if resolved_path else None
                source_type = str(source.get("source_type") or "csv")
                meta = self._preview_metadata(
                    frame,
                    path=path,
                    source_type=source_type,
                    dataset_id=str((linked or {}).get("dataset_id") or "") or None,
                )
                config = source.get("config") if isinstance(source.get("config"), dict) else {}

                if linked:
                    dataset = dict(linked)
                    dataset_id = str(dataset.get("dataset_id") or "")
                    dataset.update(
                        {
                            "source_id": source_id,
                            "source_label": source.get("label"),
                            "display_name": source.get("label"),
                            "status": "validated",
                            "columns": meta["columns"],
                            "columns_count": meta["columns_count"],
                            "dtypes": meta["dtypes"],
                            "rows_preview": meta["rows_preview"],
                            "preview_meta": meta,
                            "validated_at": utc_now(),
                        }
                    )
                    if path:
                        for key in ("materialized_path", "data_path", "source_path", "path"):
                            dataset[key] = path
                        dataset["config_snapshot"] = dict(config) | {"path": path}
                    self.datasets.save_dataset(dataset, set_active=activate)
                else:
                    dataset_id = self.datasets.dataset_id_for_source(source_id)
                    dataset = self.datasets.create_or_replace_validated_dataset(
                        source_id=source_id,
                        source_label=str(source.get("label") or source_id),
                        source_type=source_type,
                        source_path=str(path or ""),
                        preview_meta=meta,
                        config_snapshot=config,
                        dataset_id=dataset_id,
                        set_active=activate,
                    )
                config_patch: dict[str, Any] = {"dataset_id": dataset_id}
                if path:
                    config_patch["path"] = path
                    config_patch["storage_path"] = path
                self.sources.update_source(
                    source_id,
                    {
                        "dataset_id": dataset_id,
                        "data_path": path,
                        "config": config_patch,
                        "preview": meta,
                        "validation": {
                            "status": "valid",
                            "validated_at": utc_now(),
                            "dataset_id": dataset_id,
                            "path": path,
                            "rows": meta["rows_preview"],
                            "columns": meta["columns_count"],
                            "error": None,
                        },
                        "status": "validated",
                    },
                )
                if activate:
                    self.sources.set_active(source_id, sync_dataset=True)
                span.complete(dataset_id=dataset_id, rows=meta["rows_preview"], columns=meta["columns_count"])
                return self.datasets.get_dataset(dataset_id) or dataset
        except Exception as exc:
            self.sources.update_source(
                source_id,
                {
                    "status": "invalid",
                    "validation": {
                        "status": "invalid",
                        "validated_at": utc_now(),
                        "error": str(exc),
                    },
                    "preview": {"error": str(exc)},
                },
            )
            raise

    def activate(self, source_id: str, *, validate_if_needed: bool = True) -> str | None:
        source = self.reconcile(source_id)
        dataset_id = self.linked_dataset_id(source)
        source_status = str(source.get("status") or "").casefold()
        dataset = self.linked_dataset(source)
        dataset_status = str((dataset or {}).get("status") or "").casefold()
        if validate_if_needed and (
            not dataset_id
            or source_status not in {"validated", "ready", "active", "ok", "materialized", "modeled"}
            or dataset_status not in {"validated", "ready", "active", "ok", "materialized", "modeled"}
        ):
            validated = self.validate(source_id, activate=False)
            dataset_id = str(validated.get("dataset_id") or "") or None
        self.sources.set_active(source_id, sync_dataset=True)
        emit(
            "studio.source.activated",
            message="Źródło danych i powiązany dataset są aktywne.",
            level="SUCCESS",
            source="source_manager",
            object_type="source",
            object_id=source_id,
            tag="source-active",
            payload={"dataset_id": dataset_id, "label": source.get("label")},
        )
        return dataset_id

    def rename(self, source_id: str, label: str) -> dict[str, Any]:
        normalized = str(label or "").strip()
        if not normalized:
            raise SourceManagementError("Nazwa źródła nie może być pusta.")
        self.sources.update_source(source_id, {"label": normalized, "label_is_default": False})
        for dataset in self.datasets.find_by_source(source_id):
            dataset.update({"source_label": normalized, "display_name": normalized})
            self.datasets.save_dataset(dataset, set_active=False)
        return self.get(source_id)

    def update_external_config(self, source_id: str, config: dict[str, Any], *, label: str | None = None) -> dict[str, Any]:
        source = self.get(source_id)
        if self.is_managed(source):
            raise SourceManagementError("Konfiguracja tego źródła jest zarządzana przez program.")
        replacement = dict(config or {})
        dataset_id = self.linked_dataset_id(source)
        if dataset_id:
            replacement["dataset_id"] = dataset_id
        source["config"] = replacement
        source["status"] = "draft"
        source["validation"] = {
            "status": "stale",
            "updated_at": utc_now(),
            "dataset_id": dataset_id,
            "error": None,
        }
        if label is not None:
            source["label"] = str(label).strip() or str(source.get("label") or source_id)
        # Keep the old top-level data_path as the last successfully validated
        # dataset path.  The UI can therefore show a deliberate mismatch until
        # the new configuration passes validation.
        self.sources.save_source(source, set_active=False)
        return self.get(source_id)

    # ------------------------------------------------------------------
    # registration / deletion
    def register_file(
        self,
        *,
        label: str,
        source_type: str,
        config: dict[str, Any],
        uploaded_bytes: bytes | None = None,
        filename: str | None = None,
        existing_path: str | Path | None = None,
        activate: bool = True,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        normalized_label = str(label or "").strip()
        if not normalized_label:
            raise SourceManagementError("Podaj nazwę źródła.")
        source_type = str(source_type or "csv").casefold()
        source = self.sources.create_source(
            label=normalized_label,
            source_type=source_type,
            config={},
            status="draft",
            origin="external",
            set_active=False,
        )
        source_id = str(source["source_id"])
        try:
            source_config = dict(config or {})
            if uploaded_bytes is not None:
                safe_name = Path(filename or f"source.{source_type}").name
                upload_dir = self.analysis_dir / ".workflow" / "uploads" / source_id
                upload_dir.mkdir(parents=True, exist_ok=True)
                target = upload_dir / safe_name
                target.write_bytes(uploaded_bytes)
                source_config["path"] = self.sources.portable_path(target)
            elif existing_path not in {None, ""}:
                candidate = Path(str(existing_path)).expanduser()
                if not candidate.exists() or not candidate.is_file():
                    raise SourceManagementError(f"Plik nie istnieje: {existing_path}")
                # "Existing file path" is an import operation.  Copy the file
                # into the analysis so moving the project does not break it.
                upload_dir = self.analysis_dir / ".workflow" / "uploads" / source_id
                upload_dir.mkdir(parents=True, exist_ok=True)
                target = upload_dir / candidate.name
                shutil.copy2(candidate, target)
                source_config["path"] = self.sources.portable_path(target)
            else:
                raise SourceManagementError("Wskaż plik do dodania.")
            self.sources.update_source(source_id, {"config": source_config})
            dataset = self.validate(source_id, activate=activate)
            return self.get(source_id), dataset
        except Exception:
            self.sources.delete_source(source_id)
            shutil.rmtree(self.analysis_dir / ".workflow" / "uploads" / source_id, ignore_errors=True)
            raise

    def register_sql(
        self,
        *,
        label: str,
        connection_string: str,
        query: str = "",
        table: str = "",
        activate: bool = True,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if not str(connection_string or "").strip():
            raise SourceManagementError("Podaj connection string / URL bazy danych.")
        if not str(query or "").strip() and not str(table or "").strip():
            raise SourceManagementError("Podaj zapytanie SQL albo nazwę tabeli.")
        source = self.sources.create_source(
            label=str(label or "").strip() or "SQL source",
            source_type="sql",
            config={
                "connection_string": str(connection_string).strip(),
                "query": str(query or "").strip(),
                "table": str(table or "").strip(),
            },
            status="draft",
            origin="external",
            set_active=False,
        )
        source_id = str(source["source_id"])
        try:
            dataset = self.validate(source_id, activate=activate)
            return self.get(source_id), dataset
        except Exception:
            self.sources.delete_source(source_id)
            raise

    def delete(self, source_id: str) -> None:
        source = self.get(source_id)
        if self.is_managed(source):
            raise SourceManagementError(
                "Źródło jest zarządzane przez inny moduł. Usuń ankietę lub obiekt, który je utworzył."
            )
        for dataset in self.datasets.find_by_source(source_id):
            self.datasets.delete_dataset(str(dataset.get("dataset_id") or ""))
        self.sources.delete_source(source_id)
        upload_dir = self.analysis_dir / ".workflow" / "uploads" / source_id
        if upload_dir.exists():
            shutil.rmtree(upload_dir, ignore_errors=True)
        emit(
            "studio.source.deleted",
            message="Źródło danych zostało usunięte.",
            level="WARNING",
            source="source_manager",
            object_type="source",
            object_id=source_id,
            tag="delete",
            payload={"label": source.get("label")},
        )
