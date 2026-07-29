from __future__ import annotations

import csv
import gzip
import hashlib
import json
import os
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pandas as pd

from core.dataset_registry import DatasetRegistry
from core.source_registry import SourceRegistry

from .data_mapping import DatasetMappingContext, DatasetMappingService
from .storage import WorkspacePaths, safe_id, utc_now
from .tabular_contract import TabularDatasetContract


class DatasetError(RuntimeError):
    """Base error raised by the dataset layer."""


class DatasetNotFoundError(DatasetError):
    pass


class UnsupportedSourceError(DatasetError):
    pass


def _json_safe(value: Any) -> Any:
    if value is None:
        return None
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            pass
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()
        except Exception:
            pass
    return value


class DatasetLoader:
    """Portable loader and materializer for legacy and Studio datasets.

    Existing projects often contain absolute Windows paths.  The loader keeps
    those metadata files valid by recovering matching files from the analysis
    workspace (especially ``.workflow/uploads``) instead of requiring manual
    edits after moving a project to another computer.
    """

    NON_ANALYTICAL_DATASET_KINDS = {
        "survey_definition",
        "source_metadata",
        "dataset_metadata",
        "configuration",
        "registry",
        "metadata",
    }
    SURVEY_DEFINITION_FIELDS = {
        "survey_id",
        "owner_id",
        "title",
        "status",
        "questions",
        "created_at",
        "updated_at",
    }

    def __init__(self, analysis_dir: str | Path) -> None:
        self.analysis_dir = Path(analysis_dir).expanduser().resolve()
        self.paths = WorkspacePaths(self.analysis_dir).ensure()
        self.registry = DatasetRegistry(self.analysis_dir)
        self.sources = SourceRegistry(self.analysis_dir)
        self.mappings = DatasetMappingService(self.analysis_dir)
        self._last_mapping_reports: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------
    # dataset classification
    @classmethod
    def classify_metadata(cls, metadata: dict[str, Any] | None) -> dict[str, Any]:
        """Classify a dataset before it is offered to analytical modules.

        Survey definitions are configuration documents, not respondent data.
        A legacy definition export can share ``source_id`` with the managed
        response table, so the classification is based on both explicit kind
        and observed columns.
        """

        row = dict(metadata or {})
        kind = str(row.get("dataset_kind") or "").strip().casefold()
        source_type = str(row.get("source_type") or "").strip().casefold()
        survey_id = str(row.get("survey_id") or "").strip()
        columns = [str(column) for column in list(row.get("columns") or [])]
        normalized_columns = {column.casefold() for column in columns}
        definition_hits = len(cls.SURVEY_DEFINITION_FIELDS & normalized_columns)
        looks_like_definition = (
            kind == "survey_definition"
            or ("questions" in normalized_columns and definition_hits >= 4)
        )
        is_survey_responses = kind == "survey_responses" or (
            bool(survey_id) and source_type == "survey" and not looks_like_definition
        )
        non_analytical_kind = kind in cls.NON_ANALYTICAL_DATASET_KINDS
        analytical = not non_analytical_kind and not looks_like_definition
        if is_survey_responses:
            analytical = True

        if is_survey_responses:
            role = "survey_responses"
        elif looks_like_definition:
            role = "survey_definition"
        elif not analytical:
            role = "metadata"
        else:
            role = "analytical"
        return {
            "analytical": analytical,
            "dataset_role": role,
            "is_survey_responses": is_survey_responses,
            "looks_like_survey_definition": looks_like_definition,
        }

    @classmethod
    def is_analytical_metadata(cls, metadata: dict[str, Any] | None) -> bool:
        return bool(cls.classify_metadata(metadata).get("analytical"))

    @classmethod
    def is_survey_response_metadata(cls, metadata: dict[str, Any] | None) -> bool:
        return bool(cls.classify_metadata(metadata).get("is_survey_responses"))

    @classmethod
    def needs_survey_contract_refresh(cls, metadata: dict[str, Any] | None) -> bool:
        """Return whether a managed survey table predates the flat CSV contract."""

        row = dict(metadata or {})
        classification = cls.classify_metadata(row)
        if classification["looks_like_survey_definition"]:
            return True
        if not classification["is_survey_responses"]:
            return True
        try:
            version = int(row.get("tabular_contract_version") or 0)
        except (TypeError, ValueError):
            version = 0
        if version < 2 or str(row.get("source_table_contract") or "") != "csv_compatible":
            return True
        columns = {str(column) for column in list(row.get("columns") or [])}
        source_answers = {
            str(column) for column in list(row.get("source_answer_columns") or [])
        }
        physical_answers = {str(column) for column in list(row.get("answer_columns") or [])}
        if source_answers and not source_answers.issubset(columns):
            return True
        if source_answers and source_answers != physical_answers and physical_answers & columns:
            return True
        return False

    # ------------------------------------------------------------------
    # metadata
    @staticmethod
    def _usable_label(value: Any, *, technical_values: set[str]) -> str | None:
        label = str(value or "").strip()
        if not label or label in technical_values:
            return None
        return label

    def display_name(self, metadata: dict[str, Any]) -> str:
        """Resolve the human name assigned in Sources/Modeler/Survey UI.

        Dataset identifiers remain stable internal keys, but they must never be
        the primary label shown to an analyst.  Older dataset metadata often
        omitted ``source_label`` even though the corresponding source registry
        still contains the user-provided name; this resolver repairs that at
        read time without rewriting project files.
        """

        dataset_id = str(metadata.get("dataset_id") or "").strip()
        source_id = str(metadata.get("source_id") or "").strip()
        technical = {value for value in {dataset_id, source_id, Path(dataset_id).stem} if value}

        # Dataset-level names are the most explicit.  ``source_label`` is
        # intentionally resolved later because legacy dataset files often
        # contain a stale filename or technical identifier there, while the
        # source registry still carries the name chosen by the user.
        for key in ("display_name", "dataset_label", "label", "name", "title"):
            label = self._usable_label(metadata.get(key), technical_values=technical)
            if label:
                return label

        # Survey-response datasets should never be confused with an exported
        # survey definition.  Older source records used only the survey title,
        # so resolve the repository title before the generic source label.
        survey_id = str(metadata.get("survey_id") or "").strip()
        dataset_kind = str(metadata.get("dataset_kind") or "").strip()
        source_type = str(metadata.get("source_type") or "").strip()
        physical_columns = {str(column).casefold() for column in list(metadata.get("columns") or [])}
        looks_like_definition = "questions" in physical_columns and {"owner_id", "status"}.issubset(physical_columns)
        is_survey_response = dataset_kind == "survey_responses" or (
            bool(survey_id) and source_type == "survey" and not looks_like_definition
        )
        if is_survey_response:
            try:
                from survey_studio.repository import StudioRepository

                survey = StudioRepository(self.analysis_dir).get_survey(survey_id) if survey_id else None
                title = str((survey.title if survey else metadata.get("survey_title")) or "").strip()
                if title:
                    return title if title.casefold().startswith("odpowiedzi:") else f"Odpowiedzi: {title}"
            except Exception:
                pass

        # A data model has its own user-assigned name.  Resolve it before any
        # stale ``source_label`` left by an older materialization.  ``safe_id``
        # converted legacy ``data_model::...`` identifiers to ``data_model_...``
        # in some releases, therefore ``model_id`` is the strongest signal.
        if metadata.get("model_id") or source_id.startswith(("data_model::", "data_model_")):
            try:
                from core.data_model_registry import DataModelRegistry

                model_id = str(
                    metadata.get("model_id")
                    or source_id.removeprefix("data_model::").removeprefix("data_model_")
                )
                model = DataModelRegistry(self.analysis_dir).get_model(model_id)
                if model:
                    label = self._usable_label(model.get("model_name"), technical_values=technical | {model_id})
                    if label:
                        return label
            except Exception:
                pass

        if source_id and not source_id.startswith(("data_model::", "data_model_", "selection::")):
            source = self.sources.get_source(source_id)
            if source:
                label = self._usable_label(source.get("label"), technical_values=technical)
                if label:
                    return label

        label = self._usable_label(metadata.get("source_label"), technical_values=technical)
        if label:
            return label

        # For survey datasets the source registry normally carries the title,
        # but a direct repository lookup also supports older materializations.
        survey_id = str(metadata.get("survey_id") or "").strip()
        if survey_id:
            try:
                from survey_studio.repository import StudioRepository

                survey = StudioRepository(self.analysis_dir).get_survey(survey_id)
                if survey:
                    return f"Odpowiedzi: {survey.title}"
            except Exception:
                pass

        for raw in self._candidate_path_strings(metadata, None):
            stem = Path(str(raw).replace("\\", "/")).stem.strip()
            label = self._usable_label(stem, technical_values=technical)
            if label:
                return label
        return dataset_id or source_id or "Dataset"

    @staticmethod
    def display_kind(metadata: dict[str, Any]) -> str:
        kind = str(metadata.get("dataset_kind") or metadata.get("source_type") or "dataset").strip()
        labels = {
            "validated": "źródło danych",
            "studio": "zbiór danych",
            "csv": "plik CSV",
            "excel": "arkusz Excel",
            "survey_responses": "odpowiedzi ankietowe",
            "modeled": "model danych",
            "selection": "zapisany wybór",
            "materialized": "zbiór materializowany",
            "sample_report": "dane demonstracyjne do raportów",
        }
        return labels.get(kind, kind.replace("_", " "))

    def list_metadata(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for path in sorted(self.registry.datasets_dir.glob("*.json"), key=lambda p: p.name.lower()):
            try:
                row = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(row, dict):
                continue
            dataset_id = str(row.get("dataset_id") or path.stem)
            if dataset_id in seen:
                continue
            row = dict(row)
            row["dataset_id"] = dataset_id
            row.setdefault("_metadata_file", str(path))
            row["display_name"] = self.display_name(row)
            row["display_kind"] = self.display_kind(row)
            row.update(self.classify_metadata(row))
            rows.append(row)
            seen.add(dataset_id)
        return rows

    def get_metadata(self, dataset_id: str) -> dict[str, Any]:
        requested = str(dataset_id)
        direct = self.registry.get_dataset(requested)
        if direct:
            direct = dict(direct)
            direct["dataset_id"] = str(direct.get("dataset_id") or requested)
            direct["display_name"] = self.display_name(direct)
            direct["display_kind"] = self.display_kind(direct)
            direct.update(self.classify_metadata(direct))
            return direct
        for row in self.list_metadata():
            if row.get("dataset_id") == requested or Path(str(row.get("_metadata_file", ""))).stem == requested:
                return row
        raise DatasetNotFoundError(f"Nie znaleziono zbioru danych: {requested}")

    def active_dataset_id(self) -> str | None:
        active = self.registry.active_dataset_id()
        if active:
            try:
                return str(self.get_metadata(active)["dataset_id"])
            except DatasetNotFoundError:
                pass
        rows = self.list_metadata()
        analytical = [row for row in rows if self.is_analytical_metadata(row)]
        candidates = analytical or rows
        return str(candidates[0]["dataset_id"]) if candidates else None

    def metadata_for_source(self, source_id: str) -> list[dict[str, Any]]:
        requested = str(source_id or "")
        rows = [row for row in self.list_metadata() if str(row.get("source_id") or "") == requested]
        active = self.registry.active_dataset_id()
        rows.sort(
            key=lambda row: (
                not self.is_analytical_metadata(row),
                not self.is_survey_response_metadata(row),
                str(row.get("dataset_id") or "") != str(active or ""),
                str(row.get("status") or "") not in {"validated", "ready", "modeled"},
                str(row.get("updated_at") or row.get("created_at") or ""),
            )
        )
        return rows

    def linked_dataset(self, source_id: str, *, preferred_dataset_id: str | None = None) -> dict[str, Any] | None:
        requested_source = str(source_id or "")
        rows = self.metadata_for_source(requested_source)
        source = self.sources.get_source(requested_source) or {}
        config = source.get("config") if isinstance(source.get("config"), dict) else {}
        survey_id = str(config.get("survey_id") or source.get("survey_id") or "").strip()
        is_survey_source = str(source.get("source_type") or "").casefold() == "survey"

        # A survey-definition export may share the source ID with responses in
        # old projects.  The managed source always links to the flat response
        # table, never to its definition document.
        if is_survey_source:
            expected_id = f"responses_{safe_id(survey_id)}" if survey_id else ""
            for row in rows:
                if expected_id and str(row.get("dataset_id") or "") == expected_id:
                    return row
            response_rows = [row for row in rows if self.is_survey_response_metadata(row)]
            if response_rows:
                return response_rows[0]

        if preferred_dataset_id:
            try:
                preferred = self.get_metadata(str(preferred_dataset_id))
                if str(preferred.get("source_id") or "") == requested_source:
                    if self.is_analytical_metadata(preferred) or not any(
                        self.is_analytical_metadata(row) for row in rows
                    ):
                        return preferred
            except DatasetNotFoundError:
                pass
        analytical = [row for row in rows if self.is_analytical_metadata(row)]
        candidates = analytical or rows
        return candidates[0] if candidates else None

    # ------------------------------------------------------------------
    # paths and readers
    @staticmethod
    def _candidate_path_strings(metadata: dict[str, Any], source: dict[str, Any] | None) -> Iterable[str]:
        for key in (
            "materialized_path",
            "data_path",
            "source_path",
            "path",
            "storage_path",
            "analytical_dataset_path",
        ):
            value = metadata.get(key)
            if value:
                yield str(value)
        config_snapshot = metadata.get("config_snapshot")
        if isinstance(config_snapshot, dict):
            for key in ("path", "storage_path", "data_path", "source_path", "analytical_dataset_path"):
                if config_snapshot.get(key):
                    yield str(config_snapshot[key])
        if source:
            config = source.get("config")
            if isinstance(config, dict):
                for key in ("path", "storage_path", "data_path", "source_path", "analytical_dataset_path"):
                    if config.get(key):
                        yield str(config[key])
            for key in ("path", "storage_path", "data_path", "source_path", "analytical_dataset_path"):
                if source.get(key):
                    yield str(source[key])

    def resolve_data_path(self, metadata: dict[str, Any]) -> Path | None:
        source_id = str(metadata.get("source_id") or "")
        source = self.sources.get_source(source_id) if source_id and not source_id.startswith("data_model::") else None
        raw_candidates = list(self._candidate_path_strings(metadata, source))

        # First try the path exactly as stored, then relative to the analysis.
        for raw in raw_candidates:
            path = Path(raw).expanduser()
            candidates = [path]
            if not path.is_absolute():
                candidates.insert(0, self.analysis_dir / path)
            for candidate in candidates:
                try:
                    resolved = candidate.resolve()
                except OSError:
                    continue
                if resolved.exists() and resolved.is_file():
                    return resolved

        # Portable recovery: locate an uploaded/materialized file by source id or basename.
        basenames = {Path(raw.replace("\\", "/")).name for raw in raw_candidates if raw}
        search_roots: list[Path] = []
        if source_id:
            search_roots.append(self.paths.workflow / "uploads" / source_id)
        search_roots.extend((self.paths.data, self.paths.workflow / "uploads", self.analysis_dir / "data"))
        for root in search_roots:
            if not root.exists():
                continue
            for name in basenames:
                match = next((p for p in root.rglob(name) if p.is_file()), None)
                if match:
                    return match.resolve()

        # Last resort for old metadata without a path: find a likely file under source upload folder.
        if source_id:
            folder = self.paths.workflow / "uploads" / source_id
            if folder.exists():
                files = sorted(p for p in folder.rglob("*") if p.is_file())
                if len(files) == 1:
                    return files[0].resolve()
        return None

    @staticmethod
    def _sniff_csv(path: Path, encoding: str) -> tuple[str, str]:
        try:
            if path.name.casefold().endswith(".gz"):
                with gzip.open(path, "rt", encoding=encoding, errors="replace", newline="") as handle:
                    sample = handle.read(16384)
            else:
                sample = path.read_bytes()[:16384].decode(encoding, errors="replace")
            dialect = csv.Sniffer().sniff(sample, delimiters=",;|\t")
            return dialect.delimiter or ",", dialect.quotechar or '"'
        except Exception:
            return ",", '"'

    def _read_file(self, path: Path, source_type: str, config: dict[str, Any], limit: int | None) -> pd.DataFrame:
        source_type = source_type.lower().strip()
        if source_type in {"csv", "txt", "studio", "survey", "modeled", "materialized"} or path.suffix.lower() in {
            ".csv",
            ".gz",
            ".txt",
            ".tsv",
        }:
            encoding = str(config.get("encoding") or "utf-8")
            delimiter = config.get("delimiter") or config.get("sep")
            quotechar = str(config.get("quotechar") or '"')[:1]
            if not delimiter:
                delimiter, quotechar = self._sniff_csv(path, encoding)
            if path.name.lower().endswith(".tsv"):
                delimiter = "\t"
            return pd.read_csv(
                path,
                sep=str(delimiter),
                encoding=encoding,
                quotechar=quotechar,
                decimal=str(config.get("decimal") or "."),
                header=0 if bool(config.get("header", True)) else None,
                nrows=limit,
                low_memory=False,
                compression="infer",
            )
        if source_type in {"parquet", "pq"} or path.suffix.lower() in {".parquet", ".pq"}:
            frame = pd.read_parquet(path)
            return frame.head(limit) if limit else frame
        if source_type in {"excel", "xlsx", "xls"} or path.suffix.lower() in {".xlsx", ".xls", ".xlsm"}:
            sheet = config.get("sheet_name")
            frame = pd.read_excel(path, sheet_name=sheet if sheet not in {None, ""} else 0)
            return frame.head(limit) if limit else frame
        if source_type in {"json", "jsonl", "ndjson"} or path.suffix.lower() in {".json", ".jsonl", ".ndjson"}:
            lines = path.suffix.lower() in {".jsonl", ".ndjson"} or bool(config.get("lines"))
            frame = pd.read_json(path, lines=lines)
            return frame.head(limit) if limit else frame
        raise UnsupportedSourceError(f"Nieobsługiwany typ źródła: {source_type or path.suffix}")

    def _read_sql(self, source: dict[str, Any], limit: int | None) -> pd.DataFrame:
        config = source.get("config") or {}
        url = str(config.get("url") or config.get("connection_string") or "").strip()
        query = str(config.get("query") or "").strip()
        table = str(config.get("table") or "").strip()
        if not url or not (query or table):
            raise DatasetError("Źródło SQL wymaga connection_string/url oraz query lub table.")
        try:
            from sqlalchemy import create_engine, text
        except ImportError as exc:  # pragma: no cover - dependency guard
            raise UnsupportedSourceError("Obsługa SQL wymaga pakietu SQLAlchemy.") from exc
        engine = create_engine(url, pool_pre_ping=True)
        try:
            if query:
                sql = query
                if limit and " limit " not in query.lower():
                    sql = f"SELECT * FROM ({query.rstrip(';')}) AS studio_query LIMIT {int(limit)}"
                with engine.connect() as connection:
                    return pd.read_sql(text(sql), connection)
            return pd.read_sql_table(table, engine).head(limit) if limit else pd.read_sql_table(table, engine)
        finally:
            engine.dispose()

    def _load_raw(self, dataset_id: str, *, limit: int | None = None) -> pd.DataFrame:
        metadata = self.get_metadata(dataset_id)
        source_id = str(metadata.get("source_id") or "")
        source = self.sources.get_source(source_id) if source_id and not source_id.startswith("data_model::") else None
        source_type = str(
            metadata.get("storage_format") or metadata.get("source_type") or (source or {}).get("source_type") or "csv"
        )
        config: dict[str, Any] = {}
        for candidate in (metadata.get("config_snapshot"), (source or {}).get("config"), metadata.get("read_options")):
            if isinstance(candidate, dict):
                config.update(candidate)

        if source_type.lower() in {"sql", "database"} and source:
            return self._read_sql(source, limit)
        path = self.resolve_data_path(metadata)
        if not path:
            raise DatasetNotFoundError(
                f"Nie można odnaleźć pliku dla zbioru {dataset_id}. "
                "Przenieś plik do .workflow/uploads lub ponownie skonfiguruj źródło."
            )
        return self._read_file(path, source_type, config, limit)

    def load_raw(self, dataset_id: str, *, limit: int | None = None, copy: bool = True) -> pd.DataFrame:
        """Load storage-level columns without project mappings.

        Survey analytical copies are intentionally persisted with CSV-friendly
        source names.  For backwards-compatible diagnostics this method
        reconstructs the stable question-ID view.  Analytical code must use
        :meth:`load_source_view` or :meth:`load`.
        """

        frame = self._load_raw(dataset_id, limit=limit)
        metadata = self.get_metadata(dataset_id)
        contract = TabularDatasetContract.from_metadata(metadata, list(map(str, frame.columns)))
        if contract.is_survey_responses:
            rename = {
                column: contract.source_to_physical.get(str(column), str(column))
                for column in frame.columns
            }
            frame = frame.rename(columns=rename)
            frame.attrs["survey_studio_storage_view"] = True
        return frame.copy(deep=True) if copy else frame

    def source_contract(
        self,
        dataset_id: str,
        *,
        physical_columns: Iterable[Any] | None = None,
    ) -> TabularDatasetContract:
        """Return the canonical source-table contract for a dataset.

        For external files this is an identity contract.  For managed survey
        responses it translates storage question IDs to the analytical column
        names used by every downstream module while retaining the IDs as
        compatibility aliases.
        """

        metadata = self.get_metadata(dataset_id)
        columns = (
            [str(column) for column in physical_columns]
            if physical_columns is not None
            else [str(column) for column in list(metadata.get("columns") or [])]
        )
        return TabularDatasetContract.from_metadata(metadata, columns)

    def load_source_view(
        self,
        dataset_id: str,
        *,
        limit: int | None = None,
        copy: bool = True,
        include_technical: bool = True,
    ) -> pd.DataFrame:
        """Load the source-native rectangular table before user mappings.

        This is the exact table Schema mapping and Value mapping operate on.
        It is also the compatibility boundary that makes generated surveys
        behave like imported CSV files.
        """

        physical = self._load_raw(dataset_id, limit=limit)
        contract = self.source_contract(dataset_id, physical_columns=physical.columns)
        frame = contract.normalize_frame(physical, include_technical=include_technical)
        frame.attrs["survey_studio_dataset_id"] = str(dataset_id)
        return frame.copy(deep=True) if copy else frame

    def load_source(
        self,
        source_id: str,
        *,
        limit: int | None = None,
        copy: bool = True,
        apply_mappings: bool = True,
    ) -> tuple[pd.DataFrame, dict[str, Any] | None]:
        """Load a source through its linked dataset or directly from its config.

        Managed sources (survey responses, materialized selections) should be
        read through dataset metadata because that metadata identifies the actual
        analytical copy.  External sources without a dataset can still be
        previewed directly before validation.
        """

        source = self.sources.get_source(source_id)
        if not source:
            raise DatasetNotFoundError(f"Nie znaleziono źródła danych: {source_id}")
        preferred = self.sources.linked_dataset_id(source)
        metadata = self.linked_dataset(source_id, preferred_dataset_id=preferred)
        if metadata:
            frame = self.load(
                str(metadata["dataset_id"]),
                limit=limit,
                copy=copy,
                apply_mappings=apply_mappings,
            )
            return frame, metadata

        return self.load_source_config(source_id, limit=limit, copy=copy), None

    def load_source_config(
        self,
        source_id: str,
        *,
        limit: int | None = None,
        copy: bool = True,
    ) -> pd.DataFrame:
        """Load the source's current connection/import configuration directly.

        This intentionally bypasses linked dataset metadata.  It is used while
        previewing or validating a reconfigured external source so a stale
        dataset path cannot silently load the previous file.
        """

        source = self.sources.get_source(source_id)
        if not source:
            raise DatasetNotFoundError(f"Nie znaleziono źródła danych: {source_id}")

        source_type = str(source.get("source_type") or "csv")
        if source_type.casefold() in {"sql", "database"}:
            frame = self._read_sql(source, limit)
        else:
            path = self.sources.resolve_source_path(source, config_only=True)
            if not path:
                configured = list(self._candidate_path_strings({}, source))
                displayed = configured[0] if configured else "-"
                raise DatasetNotFoundError(f"Nie można odnaleźć pliku źródła: {displayed}")
            config = source.get("config") if isinstance(source.get("config"), dict) else {}
            frame = self._read_file(path, source_type, config, limit)
        return frame.copy(deep=True) if copy else frame

    @staticmethod
    def _survey_default_schema(
        metadata: dict[str, Any],
        columns: list[str],
        contract: TabularDatasetContract,
    ) -> dict[str, Any] | None:
        """Build the automatic logical schema for a survey-response dataset.

        The materialized survey copy now uses the same flat, CSV-compatible
        source columns as an imported file. Stable question IDs remain aliases
        for backward compatibility, while answer fields are ordered before
        response bookkeeping columns. An explicit user Schema mapping still
        takes precedence over this generated mapping.
        """

        if str(metadata.get("dataset_kind") or "") != "survey_responses":
            return None

        ordered = [column for column in contract.source_columns if column in columns]
        for column in columns:
            if column not in ordered:
                ordered.append(column)
        rows = []
        for column in ordered:
            rows.append(
                {
                    "raw_name": column,
                    "physical_name": contract.source_to_physical.get(column, column),
                    "display_label": column,
                    "semantic_name": column,
                    # Keep response bookkeeping available for compatibility;
                    # Schema mapping presents it in a separate collapsed
                    # section and defaults new user mappings to answers only.
                    "use": True,
                    "role": contract.column_roles.get(column, ""),
                }
            )
        return {
            "mapping_id": f"survey_auto_{safe_id(str(metadata.get('dataset_id') or 'responses'))}",
            "mapping_name": "Survey question labels (automatic)",
            "dataset_id": str(metadata.get("dataset_id") or ""),
            "source_id": str(metadata.get("source_id") or ""),
            "kind": "survey_auto",
            "status": "ready",
            "automatic": True,
            "columns": rows,
        }

    def mapping_context(
        self, dataset_id: str, *, raw_columns: Iterable[Any] | None = None
    ) -> DatasetMappingContext:
        metadata = self.get_metadata(dataset_id)
        supplied_columns = (
            [str(column) for column in raw_columns]
            if raw_columns is not None
            else [str(column) for column in list(metadata.get("columns") or [])]
        )
        contract = TabularDatasetContract.from_metadata(metadata, supplied_columns)
        columns = contract.normalize_column_list(supplied_columns)
        return self.mappings.context(
            dataset_id=str(metadata.get("dataset_id") or dataset_id),
            source_id=str(metadata.get("source_id") or ""),
            raw_columns=columns,
            default_schema=self._survey_default_schema(metadata, columns, contract),
            source_aliases=contract.alias_to_source,
        )

    def schema_editor_rows(
        self,
        dataset_id: str,
        *,
        include_technical: bool = True,
        limit: int = 5,
    ) -> tuple[list[dict[str, Any]], TabularDatasetContract, pd.DataFrame]:
        """Return Schema-mapping rows based on the canonical source table."""

        source_frame = self.load_source_view(
            dataset_id,
            limit=limit,
            include_technical=True,
        )
        contract = self.source_contract(dataset_id, physical_columns=source_frame.columns)
        rows = contract.editor_rows(
            dtypes={str(column): str(dtype) for column, dtype in source_frame.dtypes.items()},
            include_technical=include_technical,
        )
        for row in rows:
            column = str(row.get("raw_name") or "")
            if column not in source_frame.columns:
                row["sample_values"] = []
                continue
            values = (
                source_frame[column]
                .dropna()
                .astype(str)
                .drop_duplicates()
                .head(3)
                .tolist()
            )
            row["sample_values"] = values
        return rows, contract, source_frame

    def mapping_summary(self, dataset_id: str) -> dict[str, Any]:
        return self.mapping_context(dataset_id).summary()

    def column_aliases(self, dataset_id: str, *, raw_columns: Iterable[Any] | None = None) -> dict[str, str]:
        context = self.mapping_context(dataset_id, raw_columns=raw_columns)
        aliases = dict(context.alias_to_effective)
        for effective in context.effective_columns:
            aliases.setdefault(effective, effective)
        return aliases

    def resolve_column(
        self, dataset_id: str, column: Any, *, raw_columns: Iterable[Any] | None = None
    ) -> str | None:
        return self.mapping_context(dataset_id, raw_columns=raw_columns).resolve_column(column)

    def view_fingerprint(self, dataset_id: str) -> str:
        """Fingerprint physical data plus active schema/value mappings.

        Streamlit used to key its cache only by dataset metadata.  Editing a
        mapping or replacing the source file therefore kept an obsolete frame,
        profile and value list.  File stats and mapping definitions are now
        part of the cache identity.
        """

        metadata = self.get_metadata(dataset_id)
        context = self.mapping_context(dataset_id)
        source_id = str(metadata.get("source_id") or "")
        source = self.sources.get_source(source_id) if source_id else None
        path = self.resolve_data_path(metadata)
        file_state: dict[str, Any] = {}
        if path and path.exists():
            try:
                stat = path.stat()
                file_state = {"path": str(path), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
            except OSError:
                file_state = {"path": str(path)}
        payload = {
            "dataset": metadata,
            "source": source,
            "file": file_state,
            "mapping_fingerprint": context.fingerprint(),
        }
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def last_mapping_report(self, dataset_id: str) -> dict[str, Any]:
        return dict(self._last_mapping_reports.get(str(dataset_id), {}))

    def load(
        self,
        dataset_id: str,
        *,
        limit: int | None = None,
        copy: bool = True,
        apply_mappings: bool = True,
    ) -> pd.DataFrame:
        """Load the logical project view by default.

        Value mappings are applied first, then schema selection/renaming.  Use
        :meth:`load_raw` only for low-level source diagnostics.
        """

        raw = self.load_source_view(dataset_id, limit=limit, copy=False, include_technical=True)
        if apply_mappings:
            context = self.mapping_context(dataset_id, raw_columns=raw.columns)
            frame, report = self.mappings.apply(raw, context)
            self._last_mapping_reports[str(dataset_id)] = report
        else:
            frame = raw
            report = {
                "dataset_id": str(dataset_id),
                "mapping_bypassed": True,
                "raw_columns": [str(column) for column in raw.columns],
                "effective_columns": [str(column) for column in raw.columns],
                "column_aliases": {str(column): str(column) for column in raw.columns},
                "warnings": [],
            }
            self._last_mapping_reports[str(dataset_id)] = report

        # Keep the effective mapping report with the DataFrame.  Streamlit's
        # data cache can return a frame created by another DatasetLoader
        # instance, so an instance-local ``last_mapping_report`` is not enough
        # to render the correct aliases and compatibility warnings afterwards.
        frame.attrs["survey_studio_mapping_report"] = dict(report)
        frame.attrs["survey_studio_view_fingerprint"] = self.view_fingerprint(dataset_id)
        return frame.copy(deep=True) if copy else frame

    # ------------------------------------------------------------------
    # materialization
    def register_dataframe(
        self,
        frame: pd.DataFrame,
        *,
        dataset_id: str,
        label: str,
        dataset_kind: str = "studio",
        source_id: str | None = None,
        source_type: str = "studio",
        metadata: dict[str, Any] | None = None,
        set_active: bool = True,
    ) -> dict[str, Any]:
        dataset_id = safe_id(dataset_id, fallback="dataset")
        source_id = safe_id(source_id or f"source_{dataset_id}")
        target = self.paths.data / f"{dataset_id}.csv.gz"
        target.parent.mkdir(parents=True, exist_ok=True)

        fd, tmp_name = tempfile.mkstemp(prefix=f".{dataset_id}.", suffix=".csv.gz", dir=target.parent)
        os.close(fd)
        try:
            frame.to_csv(tmp_name, index=False, compression="gzip", encoding="utf-8")
            os.replace(tmp_name, target)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)

        relative_path = target.relative_to(self.analysis_dir).as_posix()
        fingerprint_input = "|".join(
            [str(len(frame)), str(len(frame.columns)), *map(str, frame.columns), *map(str, frame.dtypes)]
        )
        row: dict[str, Any] = {
            "dataset_id": dataset_id,
            "source_id": source_id,
            "source_label": label,
            "display_name": label,
            "source_type": source_type,
            "dataset_kind": dataset_kind,
            "status": "ready",
            "storage_format": "csv",
            "materialized_path": relative_path,
            "data_path": relative_path,
            "read_options": {"delimiter": ",", "encoding": "utf-8", "header": True, "decimal": "."},
            "row_count": int(len(frame)),
            "columns_count": int(len(frame.columns)),
            "columns": [str(column) for column in frame.columns],
            "dtypes": {str(column): str(dtype) for column, dtype in frame.dtypes.items()},
            "preview_rows": [
                {str(key): _json_safe(value) for key, value in record.items()}
                for record in frame.head(25).where(pd.notna(frame.head(25)), None).to_dict(orient="records")
            ],
            "fingerprint": hashlib.sha256(fingerprint_input.encode("utf-8")).hexdigest(),
            "materialized_at": utc_now(),
        }
        row.update(dict(metadata or {}))
        self.registry.save_dataset(row, set_active=set_active)
        return row

    def repair_portable_paths(self) -> list[dict[str, str]]:
        """Normalize every recoverable file reference to an analysis-relative path.

        Legacy projects can carry the same absolute path in several metadata
        fields (for example ``path``, ``source_path`` and ``preview.path``).
        Updating only ``materialized_path`` leaves private workstation paths in
        the project and makes subsequent repair runs skip the remaining fields.
        This method is therefore intentionally idempotent and sanitizes every
        path field that is already present while keeping the legacy schema
        readable by older panels.
        """

        repaired: list[dict[str, str]] = []
        for metadata in self.list_metadata():
            resolved_path = self.resolve_data_path(metadata)
            if not resolved_path:
                continue
            try:
                relative = resolved_path.relative_to(self.analysis_dir).as_posix()
            except ValueError:
                # Never rewrite metadata to a path outside the analysis root.
                continue

            dataset_id = str(metadata["dataset_id"])
            source_id = str(metadata.get("source_id") or "")
            old_candidates = list(
                self._candidate_path_strings(metadata, self.sources.get_source(source_id) if source_id else None)
            )
            existing = next((value for value in old_candidates if value and value != relative), relative)
            changed = False

            # ``materialized_path`` is the canonical portable field.  Preserve
            # legacy aliases when present so older UI code remains compatible.
            if metadata.get("materialized_path") != relative:
                metadata["materialized_path"] = relative
                changed = True
            for key in ("path", "source_path", "data_path"):
                if key in metadata and metadata.get(key) != relative:
                    metadata[key] = relative
                    changed = True
            for key in ("config_snapshot", "read_options", "preview_meta"):
                nested = metadata.get(key)
                if isinstance(nested, dict) and "path" in nested and nested.get("path") != relative:
                    nested = dict(nested)
                    nested["path"] = relative
                    metadata[key] = nested
                    changed = True

            source = self.sources.get_source(source_id) if source_id else None
            source_patch: dict[str, Any] = {}
            if source:
                config = source.get("config") if isinstance(source.get("config"), dict) else {}
                if config.get("path") != relative:
                    source_patch["config"] = {"path": relative}
                preview = source.get("preview") if isinstance(source.get("preview"), dict) else {}
                if "path" in preview and preview.get("path") != relative:
                    source_patch["preview"] = {"path": relative}
                if "path" in source and source.get("path") != relative:
                    source_patch["path"] = relative
                changed = changed or bool(source_patch)

            if not changed:
                continue

            metadata["portable_path_repaired_at"] = utc_now()
            metadata.pop("_metadata_file", None)
            self.registry.save_dataset(metadata, set_active=False)
            if source_patch:
                self.sources.update_source(source_id, source_patch)
            repaired.append({"dataset_id": dataset_id, "old_path": existing, "new_path": relative})
        return repaired
