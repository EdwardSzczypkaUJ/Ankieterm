from __future__ import annotations

import datetime as dt
import hashlib
from pathlib import Path
from typing import Any

from core.telemetry import emit_domain_event, set_object_status
from survey_studio.storage import AtomicJsonStore, safe_id, utc_now

_MANAGED_SOURCE_TYPES = {"survey", "modeled", "selection", "materialized", "studio"}


class SourceRegistry:
    """Per-analysis registry of data sources with atomic, compatible persistence."""

    def __init__(self, analysis_dir: str | Path) -> None:
        self.analysis_dir = Path(analysis_dir).expanduser().resolve()
        self.workflow_dir = self.analysis_dir / ".workflow"
        self.sources_dir = self.workflow_dir / "sources"
        self.registry_path = self.workflow_dir / "registry.json"
        self.store = AtomicJsonStore()
        self._ensure_dirs()

    def _ensure_dirs(self) -> None:
        self.sources_dir.mkdir(parents=True, exist_ok=True)
        if not self.registry_path.exists():
            self.store.write(
                self.registry_path,
                {"active_source_id": None, "selected_source_id": None, "created_at": utc_now()},
            )

    def _source_path(self, source_id: str) -> Path:
        return self.sources_dir / f"{safe_id(source_id, fallback='source')}.json"

    def metadata_path(self, source_id: str) -> Path:
        """Return the actual metadata file used for a source.

        Older projects can contain a file whose name differs from ``source_id``.
        Exposing the real path avoids showing a guessed location in the UI and
        keeps diagnostics consistent with what is actually persisted.
        """

        direct = self._source_path(source_id)
        if direct.exists():
            return direct
        for path in self.sources_dir.glob("*.json"):
            row = self._read_json(path, {})
            if isinstance(row, dict) and str(row.get("source_id") or path.stem) == str(source_id):
                return path
        return direct

    def _read_json(self, path: Path, default: Any) -> Any:
        return self.store.read(path, default)

    def _write_json(self, path: Path, data: Any) -> None:
        self.store.write(path, data)

    def registry(self) -> dict[str, Any]:
        value = self._read_json(self.registry_path, {"active_source_id": None, "selected_source_id": None})
        return value if isinstance(value, dict) else {"active_source_id": None, "selected_source_id": None}

    def active_source_id(self) -> str | None:
        value = self.registry().get("active_source_id")
        return str(value) if value else None

    def selected_source_id(self) -> str | None:
        value = self.registry().get("selected_source_id")
        return str(value) if value else None

    @staticmethod
    def source_origin(source: dict[str, Any] | None) -> str:
        row = source or {}
        explicit = str(row.get("origin") or row.get("source_origin") or "").strip().casefold()
        if explicit:
            return explicit
        config = row.get("config") if isinstance(row.get("config"), dict) else {}
        if bool(row.get("managed")) or config.get("managed_by") or str(row.get("source_type") or "").casefold() in _MANAGED_SOURCE_TYPES:
            return "managed"
        return "external"

    @classmethod
    def is_managed_source(cls, source: dict[str, Any] | None) -> bool:
        return cls.source_origin(source) == "managed"

    @staticmethod
    def linked_dataset_id(source: dict[str, Any] | None) -> str | None:
        row = source or {}
        config = row.get("config") if isinstance(row.get("config"), dict) else {}
        for value in (row.get("dataset_id"), config.get("dataset_id"), row.get("linked_dataset_id")):
            if value:
                return str(value)
        source_type = str(row.get("source_type") or "").casefold()
        survey_id = str(config.get("survey_id") or row.get("survey_id") or "").strip()
        if source_type == "survey" and survey_id:
            return f"responses_{safe_id(survey_id)}"
        return None

    def set_active(self, source_id: str | None, *, sync_dataset: bool = True) -> None:
        reg = self.registry()
        reg["active_source_id"] = source_id
        # A source selected as active must also be the source currently opened
        # in the editor.  Keeping two independent pointers forced users to
        # select the same source once in the project tree and again in the
        # details panel.
        reg["selected_source_id"] = source_id
        reg["updated_at"] = utc_now()
        self._write_json(self.registry_path, reg)
        if source_id:
            row = self.get_source(source_id) or {}
            dataset_id = self.linked_dataset_id(row)
            if sync_dataset:
                try:
                    from core.dataset_registry import DatasetRegistry

                    datasets = DatasetRegistry(self.analysis_dir)
                    if not dataset_id:
                        linked = datasets.find_by_source(source_id)
                        dataset_id = str(linked[0].get("dataset_id")) if linked else None
                    if dataset_id and datasets.get_dataset(dataset_id):
                        datasets.set_active(dataset_id)
                except Exception:
                    # Source activation remains valid even if a legacy dataset
                    # registry cannot be synchronized.
                    pass
            set_object_status(
                object_type="source",
                object_id=source_id,
                level="SUCCESS",
                message="Data source is active.",
                source="source_registry",
                tag="source-active",
                extra={
                    "label": row.get("label"),
                    "source_type": row.get("source_type"),
                    "dataset_id": dataset_id,
                },
            )

    def set_selected(self, source_id: str | None) -> None:
        reg = self.registry()
        reg["selected_source_id"] = source_id
        reg["updated_at"] = utc_now()
        self._write_json(self.registry_path, reg)

    def list_sources(self) -> list[dict[str, Any]]:
        output: list[dict[str, Any]] = []
        for path in sorted(self.sources_dir.glob("*.json"), key=lambda item: item.name.lower()):
            row = self._read_json(path, {})
            if isinstance(row, dict):
                row = dict(row)
                row.setdefault("source_id", path.stem)
                row.setdefault("config", {})
                row.setdefault("preview", {})
                output.append(row)
        return output

    def get_source(self, source_id: str) -> dict[str, Any] | None:
        row = self._read_json(self._source_path(source_id), None)
        if isinstance(row, dict):
            row = dict(row)
            row.setdefault("source_id", source_id)
            row.setdefault("config", {})
            row.setdefault("preview", {})
            return row
        # Compatibility with legacy files whose filename may differ from source_id.
        return next((row for row in self.list_sources() if row.get("source_id") == source_id), None)

    @staticmethod
    def _configured_paths(
        source: dict[str, Any],
        override: str | Path | None = None,
        *,
        config_only: bool = False,
    ) -> list[str]:
        """Return path candidates without assuming the current working directory.

        Older project files may contain an absolute path from another computer,
        while portable projects store paths relative to the analysis directory.
        Both forms are kept as candidates and later recovered by source id or
        basename when necessary.
        """

        values: list[str] = []
        if override not in {None, ""}:
            values.append(str(override))
        config = source.get("config") if isinstance(source, dict) else None
        if isinstance(config, dict):
            for key in ("path", "storage_path", "data_path", "source_path", "analytical_dataset_path"):
                if config.get(key):
                    values.append(str(config[key]))
        if not config_only:
            for key in ("path", "materialized_path", "data_path", "source_path", "storage_path", "analytical_dataset_path"):
                value = source.get(key) if isinstance(source, dict) else None
                if value:
                    values.append(str(value))
            preview = source.get("preview") if isinstance(source, dict) else None
            if isinstance(preview, dict) and preview.get("path"):
                values.append(str(preview["path"]))

        result: list[str] = []
        for value in values:
            value = value.strip()
            if value and value not in result:
                result.append(value)
        return result

    def portable_path(self, path: str | Path) -> str:
        """Represent files inside an analysis with a portable relative path."""

        candidate = Path(path).expanduser()
        try:
            resolved = candidate.resolve()
        except OSError:
            resolved = candidate
        try:
            return resolved.relative_to(self.analysis_dir).as_posix()
        except ValueError:
            return str(resolved)

    def resolve_source_path(
        self,
        source: dict[str, Any] | str,
        *,
        configured_path: str | Path | None = None,
        config_only: bool = False,
    ) -> Path | None:
        """Resolve a source file independently of the process working directory.

        The source editor previously evaluated ``Path('.workflow/...')`` from
        the application root.  Such a path actually belongs to the selected
        analysis, so a valid uploaded file was reported as missing.  This
        resolver tries the analysis-relative path first and then performs a
        portable recovery by source id and filename.

        ``config_only=True`` is used while previewing a reconfigured external
        source.  In that mode a stale top-level ``data_path`` or old preview
        path is never allowed to override the new connection/import settings.
        """

        if isinstance(source, str):
            source_id = source
            row = self.get_source(source_id) or {"source_id": source_id, "config": {}}
        else:
            row = dict(source or {})
            source_id = str(row.get("source_id") or "")

        raw_candidates = self._configured_paths(row, configured_path, config_only=config_only)
        for raw in raw_candidates:
            # Accept metadata written on either Windows or POSIX.  Replacing
            # separators is harmless on POSIX and makes portable paths usable
            # after moving a project between systems.
            normalized_values = [raw]
            normalized = raw.replace("\\", "/")
            if normalized != raw:
                normalized_values.append(normalized)
            for value in normalized_values:
                candidate = Path(value).expanduser()
                variants = [candidate]
                if not candidate.is_absolute():
                    variants.insert(0, self.analysis_dir / candidate)
                for variant in variants:
                    try:
                        resolved = variant.resolve()
                    except OSError:
                        continue
                    if resolved.exists() and resolved.is_file():
                        return resolved

        basenames = {
            Path(raw.replace("\\", "/")).name
            for raw in raw_candidates
            if Path(raw.replace("\\", "/")).name
        }
        roots: list[Path] = []
        if source_id:
            roots.append(self.workflow_dir / "uploads" / source_id)
        roots.extend(
            [
                self.workflow_dir / "uploads",
                self.analysis_dir / "data",
                self.workflow_dir / "studio" / "data",
            ]
        )
        for root in roots:
            if not root.exists():
                continue
            for basename in basenames:
                match = next((item for item in root.rglob(basename) if item.is_file()), None)
                if match is not None:
                    return match.resolve()

        # Old registries occasionally retained only the source id.  A source
        # upload folder containing one file is unambiguous and safe to recover.
        if source_id and (not config_only or not raw_candidates):
            upload_dir = self.workflow_dir / "uploads" / source_id
            if upload_dir.exists():
                files = sorted(item for item in upload_dir.rglob("*") if item.is_file())
                if len(files) == 1:
                    return files[0].resolve()
        return None

    def repair_source_path(self, source_id: str) -> Path | None:
        """Resolve and persist a portable source path when recovery succeeds."""

        row = self.get_source(source_id)
        if not row:
            return None
        resolved = self.resolve_source_path(row)
        if resolved is None:
            return None
        portable = self.portable_path(resolved)
        config = row.get("config") if isinstance(row.get("config"), dict) else {}
        if str(config.get("path") or "") != portable:
            self.update_source(source_id, {"config": {"path": portable}})
        return resolved

    def create_source(
        self,
        *,
        label: str,
        source_type: str,
        config: dict[str, Any] | None = None,
        status: str = "draft",
        source_id: str | None = None,
        origin: str | None = None,
        managed_by: str | None = None,
        dataset_id: str | None = None,
        set_active: bool = True,
    ) -> dict[str, Any]:
        label = (label or "").strip()
        source_type = (source_type or "").strip() or "csv"
        if source_id:
            source_id = safe_id(source_id, fallback="source")
        else:
            raw = f"{label}|{source_type}|{dt.datetime.now(dt.UTC).isoformat(timespec='microseconds')}"
            source_id = "source_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]
        source_config = dict(config or {})
        resolved_origin = str(origin or "").strip().casefold() or (
            "managed" if source_type.casefold() in _MANAGED_SOURCE_TYPES or managed_by else "external"
        )
        if managed_by:
            source_config.setdefault("managed_by", managed_by)
        if dataset_id:
            source_config.setdefault("dataset_id", dataset_id)
        record: dict[str, Any] = {
            "source_id": source_id,
            "label": label or source_id,
            "source_type": source_type,
            "origin": resolved_origin,
            "managed": resolved_origin == "managed",
            "status": status,
            "config": source_config,
            "preview": {},
            "created_at": utc_now(),
            "updated_at": utc_now(),
        }
        if managed_by:
            record["managed_by"] = managed_by
        if dataset_id:
            record["dataset_id"] = dataset_id
        return self.save_source(record, set_active=set_active)

    def save_source(self, source: dict[str, Any], *, set_active: bool = True) -> dict[str, Any]:
        record = dict(source or {})
        source_id = safe_id(str(record.get("source_id") or ""), fallback="source")
        existing = self.get_source(source_id) or {}
        merged = dict(existing)
        merged.update(record)
        merged["source_id"] = source_id
        merged.setdefault("label", source_id)
        merged.setdefault("source_type", "csv")
        merged.setdefault("status", "draft")
        merged.setdefault("config", {})
        merged.setdefault("preview", {})
        origin = self.source_origin(merged)
        merged.setdefault("origin", origin)
        merged.setdefault("managed", origin == "managed")
        linked_dataset = self.linked_dataset_id(merged)
        if linked_dataset:
            merged.setdefault("dataset_id", linked_dataset)
            if isinstance(merged.get("config"), dict):
                merged["config"].setdefault("dataset_id", linked_dataset)
        merged.setdefault("created_at", utc_now())
        merged["updated_at"] = utc_now()
        self._write_json(self._source_path(source_id), merged)

        reg = self.registry()
        if set_active:
            reg["active_source_id"] = source_id
            reg["selected_source_id"] = source_id
        reg["updated_at"] = utc_now()
        self._write_json(self.registry_path, reg)
        emit_domain_event(
            action="update" if existing else "create",
            entity_type="source",
            entity_id=source_id,
            payload={
                "label": merged.get("label"),
                "source_type": merged.get("source_type"),
                "status": merged.get("status"),
                "analysis": self.analysis_dir.name,
            },
            source="source_registry",
        )
        return merged

    def update_source(self, source_id: str, patch: dict[str, Any]) -> None:
        row = self.get_source(source_id)
        if not row:
            return
        for key, value in dict(patch or {}).items():
            if key in {"config", "preview"} and isinstance(value, dict):
                current = row.get(key) if isinstance(row.get(key), dict) else {}
                row[key] = dict(current) | value
            else:
                row[key] = value
        self.save_source(row, set_active=False)

    def update_status(self, source_id: str, status: str) -> None:
        self.update_source(source_id, {"status": str(status or "draft")})

    def delete_source(self, source_id: str) -> None:
        path = self._source_path(source_id)
        if path.exists():
            path.unlink()
        lock = Path(str(path) + ".lock")
        if lock.exists():
            lock.unlink()

        reg = self.registry()
        remaining = self.list_sources()
        fallback = remaining[0]["source_id"] if remaining else None
        if reg.get("active_source_id") == source_id:
            reg["active_source_id"] = fallback
        if reg.get("selected_source_id") == source_id:
            reg["selected_source_id"] = fallback
        reg["updated_at"] = utc_now()
        self._write_json(self.registry_path, reg)
        emit_domain_event(
            action="delete",
            entity_type="source",
            entity_id=source_id,
            payload={"analysis": self.analysis_dir.name, "fallback_source_id": fallback},
            source="source_registry",
        )
