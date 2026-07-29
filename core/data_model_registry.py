from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

from survey_studio.storage import AtomicJsonStore, safe_id, utc_now


class DataModelRegistry:
    """Atomic registry for reusable data-model definitions."""

    def __init__(self, analysis_abs: str | Path) -> None:
        self.analysis_abs = Path(analysis_abs).expanduser().resolve()
        self.models_dir = self.analysis_abs / ".workflow" / "data_models"
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.datasets_dir = self.analysis_abs / ".workflow" / "datasets"
        self.datasets_dir.mkdir(parents=True, exist_ok=True)
        self.store = AtomicJsonStore()

    def _path(self, model_id: str) -> Path:
        normalized = safe_id(model_id, fallback="dm")
        return self.models_dir / f"model_{normalized}.json"

    def list_models(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for path in sorted(self.models_dir.glob("model_*.json"), key=lambda p: p.name.lower()):
            value = self.store.read(path, None)
            if isinstance(value, dict):
                value = dict(value)
                value.setdefault("model_id", path.stem.removeprefix("model_"))
                rows.append(value)
        return rows

    def get_model(self, model_id: str) -> dict[str, Any] | None:
        value = self.store.read(self._path(model_id), None)
        if isinstance(value, dict):
            value = dict(value)
            value.setdefault("model_id", model_id)
            return value
        return next((row for row in self.list_models() if row.get("model_id") == model_id), None)

    def create_model(
        self,
        *,
        model_name: str,
        description: str = "",
        base_dataset_id: str | None = None,
        input_dataset_ids: list[str] | None = None,
        joins: list[dict[str, Any]] | None = None,
        projection: list[dict[str, Any]] | None = None,
        filters: list[dict[str, Any]] | None = None,
        model_id: str | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        model_id = safe_id(model_id or f"dm_{uuid4().hex[:10]}", fallback="dm")
        inputs = list(dict.fromkeys(input_dataset_ids or ([base_dataset_id] if base_dataset_id else [])))
        payload: dict[str, Any] = {
            "model_id": model_id,
            "model_name": str(model_name or model_id),
            "description": str(description or ""),
            "base_dataset_id": base_dataset_id or (inputs[0] if inputs else None),
            "input_dataset_ids": inputs,
            "joins": list(joins or []),
            "projection": list(projection or []),
            "filters": list(filters or []),
            "created_at": utc_now(),
        }
        payload.update(extra)
        self.save_model(payload)
        return payload

    def save_model(self, payload: dict[str, Any]) -> str:
        row = dict(payload or {})
        model_id = safe_id(str(row.get("model_id") or row.get("id") or f"dm_{uuid4().hex[:10]}"), fallback="dm")
        existing = self.get_model(model_id) or {}
        merged = dict(existing)
        merged.update(row)
        merged["model_id"] = model_id
        merged.setdefault("model_name", model_id)
        merged.setdefault("description", "")
        merged.setdefault("input_dataset_ids", [])
        merged.setdefault("joins", [])
        merged.setdefault("projection", [])
        merged.setdefault("filters", [])
        merged.setdefault("created_at", utc_now())
        merged["updated_at"] = utc_now()
        self.store.write(self._path(model_id), merged)
        return model_id

    def delete_model(self, model_id: str) -> None:
        path = self._path(model_id)
        if path.exists():
            path.unlink()
        modeled = self.datasets_dir / f"modeled_{safe_id(model_id)}.json"
        if modeled.exists():
            modeled.unlink()

    def clear_description(self, model_id: str) -> None:
        row = self.get_model(model_id)
        if not row:
            return
        row["description"] = ""
        self.save_model(row)
