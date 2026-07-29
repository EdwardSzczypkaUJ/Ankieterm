from __future__ import annotations

from pathlib import Path
from typing import Any

from core.telemetry import emit_domain_event, set_object_status
from survey_studio.storage import AtomicJsonStore, safe_id, utc_now


class DatasetRegistry:
    """Per-analysis dataset metadata registry with backward-compatible APIs."""

    def __init__(self, analysis_dir: str | Path) -> None:
        self.analysis_dir = Path(analysis_dir).expanduser().resolve()
        self.workflow_dir = self.analysis_dir / ".workflow"
        self.datasets_dir = self.workflow_dir / "datasets"
        self.registry_path = self.workflow_dir / "datasets_registry.json"
        self.store = AtomicJsonStore()
        self._ensure_dirs()

    def _ensure_dirs(self) -> None:
        self.datasets_dir.mkdir(parents=True, exist_ok=True)
        if not self.registry_path.exists():
            self.store.write(self.registry_path, {"active_dataset_id": None, "created_at": utc_now()})

    def _dataset_path(self, dataset_id: str) -> Path:
        return self.datasets_dir / f"{safe_id(dataset_id, fallback='dataset')}.json"

    def _existing_dataset_path(self, dataset_id: str) -> Path | None:
        direct = self._dataset_path(dataset_id)
        if direct.exists():
            return direct
        for path in self.datasets_dir.glob("*.json"):
            row = self._read_json(path, {})
            if isinstance(row, dict) and str(row.get("dataset_id") or path.stem) == dataset_id:
                return path
        return None

    def metadata_path(self, dataset_id: str) -> Path:
        """Return the metadata file that currently stores ``dataset_id``."""

        return self._existing_dataset_path(dataset_id) or self._dataset_path(dataset_id)

    def _read_json(self, path: Path, default: Any) -> Any:
        return self.store.read(path, default)

    def _write_json(self, path: Path, data: Any) -> None:
        self.store.write(path, data)

    def list_datasets(self) -> list[dict[str, Any]]:
        output: list[dict[str, Any]] = []
        seen: set[str] = set()
        for path in sorted(self.datasets_dir.glob("*.json"), key=lambda item: item.name.lower()):
            row = self._read_json(path, {})
            if not isinstance(row, dict):
                continue
            row = dict(row)
            dataset_id = str(row.get("dataset_id") or path.stem)
            if dataset_id in seen:
                continue
            row["dataset_id"] = dataset_id
            output.append(row)
            seen.add(dataset_id)
        return output

    def get_dataset(self, dataset_id: str) -> dict[str, Any] | None:
        row = self._read_json(self._dataset_path(dataset_id), None)
        if isinstance(row, dict):
            row = dict(row)
            row.setdefault("dataset_id", dataset_id)
            return row
        return next((item for item in self.list_datasets() if item.get("dataset_id") == dataset_id), None)

    def find_by_source(self, source_id: str) -> list[dict[str, Any]]:
        requested = str(source_id or "")
        rows = [row for row in self.list_datasets() if str(row.get("source_id") or "") == requested]
        rows.sort(
            key=lambda row: (
                str(row.get("status") or "") not in {"validated", "ready", "modeled"},
                str(row.get("updated_at") or row.get("created_at") or ""),
            )
        )
        return rows

    @staticmethod
    def dataset_id_for_source(source_id: str) -> str:
        return f"dataset_{safe_id(source_id, fallback='source')}"

    def save_dataset(self, payload: dict[str, Any], *, set_active: bool = True) -> dict[str, Any]:
        row = dict(payload or {})
        dataset_id = safe_id(str(row.get("dataset_id") or ""), fallback="dataset")
        existing = self.get_dataset(dataset_id) or {}
        merged = dict(existing)
        merged.update(row)
        merged["dataset_id"] = dataset_id
        merged.setdefault("status", "ready")
        merged.setdefault("created_at", utc_now())
        merged["updated_at"] = utc_now()
        target = self._existing_dataset_path(dataset_id) or self._dataset_path(dataset_id)
        self._write_json(target, merged)
        if set_active:
            self.set_active(dataset_id)
        emit_domain_event(
            action="update" if existing else "create",
            entity_type="dataset",
            entity_id=dataset_id,
            payload={
                "label": merged.get("display_name") or merged.get("source_label") or merged.get("label"),
                "kind": merged.get("dataset_kind"),
                "status": merged.get("status"),
                "row_count": merged.get("row_count"),
                "column_count": merged.get("columns_count") or len(merged.get("columns") or []),
                "analysis": self.analysis_dir.name,
            },
            source="dataset_registry",
        )
        return merged

    def active_dataset_id(self) -> str | None:
        reg = self._read_json(self.registry_path, {"active_dataset_id": None})
        value = reg.get("active_dataset_id") if isinstance(reg, dict) else None
        return str(value) if value else None

    def set_active(self, dataset_id: str | None) -> None:
        reg = self._read_json(self.registry_path, {"active_dataset_id": None})
        if not isinstance(reg, dict):
            reg = {"active_dataset_id": None}
        reg["active_dataset_id"] = dataset_id
        reg["updated_at"] = utc_now()
        self._write_json(self.registry_path, reg)
        if dataset_id:
            row = self.get_dataset(dataset_id) or {}
            set_object_status(
                object_type="dataset",
                object_id=dataset_id,
                level="SUCCESS",
                message="Dataset is active.",
                source="dataset_registry",
                tag="dataset-active",
                extra={
                    "label": row.get("display_name") or row.get("source_label") or row.get("label"),
                    "kind": row.get("dataset_kind"),
                },
            )

    def create_or_replace_validated_dataset(
        self,
        *,
        source_id: str,
        source_label: str,
        source_type: str,
        source_path: str,
        preview_meta: dict[str, Any],
        config_snapshot: dict[str, Any],
        dataset_id: str | None = None,
        set_active: bool = True,
    ) -> dict[str, Any]:
        existing = self.find_by_source(source_id)
        resolved_dataset_id = str(
            dataset_id
            or (existing[0].get("dataset_id") if existing else "")
            or self.dataset_id_for_source(source_id)
        )
        columns = list((preview_meta or {}).get("columns") or [])
        row: dict[str, Any] = {
            "dataset_id": resolved_dataset_id,
            "source_id": source_id,
            "source_label": source_label,
            "display_name": source_label,
            "source_type": source_type,
            "source_path": source_path,
            "path": source_path,
            # Historical loaders inspected these aliases before ``path``.
            # Keeping every path field synchronized prevents a stale legacy
            # value from silently winning after a source is reconfigured.
            "materialized_path": source_path,
            "data_path": source_path,
            "dataset_kind": "validated",
            "status": "validated",
            "preview_meta": dict(preview_meta or {}),
            "config_snapshot": dict(config_snapshot or {}),
            "columns": columns,
            "columns_count": int((preview_meta or {}).get("columns_count") or len(columns)),
            "dtypes": dict((preview_meta or {}).get("dtypes") or {}),
            "rows_preview": int((preview_meta or {}).get("rows_preview") or 0),
            "validated_at": utc_now(),
        }
        return self.save_dataset(row, set_active=set_active)

    def create_modeled_dataset(
        self,
        *,
        model_id: str,
        model_name: str,
        columns: list[str],
        dtypes: dict[str, Any] | None = None,
        row_count: int | None = None,
        preview_rows: list[dict[str, Any]] | None = None,
        input_dataset_ids: list[str] | None = None,
        materialized_path: str | None = None,
    ) -> dict[str, Any]:
        row: dict[str, Any] = {
            "dataset_id": f"modeled_{safe_id(model_id)}",
            "source_id": f"data_model::{model_id}",
            "source_label": model_name,
            "source_type": "modeled",
            "dataset_kind": "modeled",
            "status": "modeled",
            "model_id": model_id,
            "input_dataset_ids": list(input_dataset_ids or []),
            "columns": list(columns or []),
            "columns_count": len(list(columns or [])),
            "dtypes": dict(dtypes or {}),
            "row_count": int(row_count or 0),
            "preview_rows": list(preview_rows or []),
            "materialized_at": utc_now(),
        }
        if materialized_path:
            row["materialized_path"] = materialized_path
        return self.save_dataset(row)

    def delete_dataset(self, dataset_id: str) -> None:
        direct = self._dataset_path(dataset_id)
        paths = [direct]
        for path in self.datasets_dir.glob("*.json"):
            row = self._read_json(path, {})
            if isinstance(row, dict) and row.get("dataset_id") == dataset_id:
                paths.append(path)
        for path in set(paths):
            if path.exists():
                path.unlink()
        reg = self._read_json(self.registry_path, {"active_dataset_id": None})
        if isinstance(reg, dict) and reg.get("active_dataset_id") == dataset_id:
            remaining = self.list_datasets()
            reg["active_dataset_id"] = remaining[0]["dataset_id"] if remaining else None
            reg["updated_at"] = utc_now()
            self._write_json(self.registry_path, reg)
        emit_domain_event(
            action="delete",
            entity_type="dataset",
            entity_id=dataset_id,
            payload={"analysis": self.analysis_dir.name},
            source="dataset_registry",
        )
