from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path
from typing import Any

from core.telemetry import emit_domain_event, set_object_status


def _utc_now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


class SchemaMappingRegistry:
    """Per-analysis registry of schema mappings.

    The legacy registry stored one global ``selected_mapping_id``.  That caused
    a mapping selected for dataset A to be reused accidentally for dataset B.
    The registry now also persists selections per dataset/source while keeping
    the original field and API fully compatible.
    """

    def __init__(self, analysis_dir: str | Path) -> None:
        self.analysis_dir = Path(analysis_dir).expanduser().resolve()
        self.base_dir = self.analysis_dir / ".workflow" / "schema_mapping"
        self.registry_path = self.base_dir / "registry.json"
        self._ensure()

    @staticmethod
    def _default_registry() -> dict[str, Any]:
        return {
            "selected_mapping_id": None,
            "selected_by_dataset": {},
            "selected_by_source": {},
            "created_at": _utc_now(),
        }

    def _ensure(self) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        if not self.registry_path.exists():
            self._write_json(self.registry_path, self._default_registry())

    @staticmethod
    def _read_json(path: Path, default: Any) -> Any:
        try:
            if not path.exists():
                return default
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return default

    @staticmethod
    def _write_json(path: Path, data: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)

    def registry(self) -> dict[str, Any]:
        value = self._read_json(self.registry_path, self._default_registry())
        if not isinstance(value, dict):
            value = self._default_registry()
        value.setdefault("selected_mapping_id", None)
        value.setdefault("selected_by_dataset", {})
        value.setdefault("selected_by_source", {})
        if not isinstance(value["selected_by_dataset"], dict):
            value["selected_by_dataset"] = {}
        if not isinstance(value["selected_by_source"], dict):
            value["selected_by_source"] = {}
        return value

    def _mapping_path(self, mapping_id: str) -> Path:
        return self.base_dir / f"{mapping_id}.json"

    def get_mapping(self, mapping_id: str) -> dict[str, Any] | None:
        row = self._read_json(self._mapping_path(mapping_id), None)
        if isinstance(row, dict):
            row = dict(row)
            row.setdefault("mapping_id", mapping_id)
            row.setdefault("columns", [])
            return row
        # Compatibility with a legacy filename that differs from mapping_id.
        return next((item for item in self.list_mappings() if str(item.get("mapping_id")) == str(mapping_id)), None)

    @staticmethod
    def _matches(row: dict[str, Any] | None, dataset_id: str | None, source_id: str | None) -> bool:
        if not row:
            return False
        if dataset_id and str(row.get("dataset_id") or "") != str(dataset_id):
            return False
        if source_id and str(row.get("source_id") or "") != str(source_id):
            return False
        return True

    def set_selected(
        self,
        mapping_id: str | None,
        *,
        dataset_id: str | None = None,
        source_id: str | None = None,
    ) -> None:
        reg = self.registry()
        row = self.get_mapping(mapping_id) if mapping_id else None
        dataset_id = str(dataset_id or (row or {}).get("dataset_id") or "").strip() or None
        source_id = str(source_id or (row or {}).get("source_id") or "").strip() or None

        reg["selected_mapping_id"] = mapping_id
        selected_by_dataset = dict(reg.get("selected_by_dataset") or {})
        selected_by_source = dict(reg.get("selected_by_source") or {})
        if dataset_id:
            if mapping_id:
                selected_by_dataset[dataset_id] = mapping_id
            else:
                selected_by_dataset.pop(dataset_id, None)
        if source_id:
            if mapping_id:
                selected_by_source[source_id] = mapping_id
            else:
                selected_by_source.pop(source_id, None)
        reg["selected_by_dataset"] = selected_by_dataset
        reg["selected_by_source"] = selected_by_source
        reg["updated_at"] = _utc_now()
        self._write_json(self.registry_path, reg)

        if mapping_id:
            set_object_status(
                object_type="schema_mapping",
                object_id=mapping_id,
                level="SUCCESS",
                message="Mapping is selected and ready.",
                source="schema_mapping_registry",
                tag="mapping-selected",
                extra={"analysis": self.analysis_dir.name, "dataset_id": dataset_id, "source_id": source_id},
            )

    def selected_mapping_id(
        self,
        dataset_id: str | None = None,
        source_id: str | None = None,
    ) -> str | None:
        reg = self.registry()
        candidates: list[Any] = []
        if dataset_id:
            candidates.append((reg.get("selected_by_dataset") or {}).get(str(dataset_id)))
        if source_id:
            candidates.append((reg.get("selected_by_source") or {}).get(str(source_id)))
        candidates.append(reg.get("selected_mapping_id"))
        for value in candidates:
            if not value:
                continue
            row = self.get_mapping(str(value))
            if self._matches(row, dataset_id, source_id):
                return str(value)
        return None

    def list_mappings(
        self,
        *,
        dataset_id: str | None = None,
        source_id: str | None = None,
    ) -> list[dict[str, Any]]:
        output: list[dict[str, Any]] = []
        for path in sorted(self.base_dir.glob("*.json"), key=lambda item: item.name.lower()):
            if path.name == "registry.json":
                continue
            row = self._read_json(path, {})
            if not isinstance(row, dict):
                continue
            row = dict(row)
            row.setdefault("mapping_id", path.stem)
            row.setdefault("columns", [])
            if dataset_id and str(row.get("dataset_id") or "") != str(dataset_id):
                continue
            if source_id and str(row.get("source_id") or "") != str(source_id):
                continue
            output.append(row)
        return output

    def resolve_mapping(self, dataset_id: str, source_id: str | None = None) -> dict[str, Any] | None:
        """Return the mapping that actually governs a dataset view.

        An explicitly selected per-dataset mapping wins.  For old projects that
        do not yet have per-dataset selection metadata, the newest ready mapping
        for the exact dataset/source is used deterministically.
        """

        selected = self.selected_mapping_id(dataset_id=dataset_id, source_id=source_id)
        if selected:
            row = self.get_mapping(selected)
            if row:
                return row
        rows = self.list_mappings(dataset_id=dataset_id, source_id=source_id)
        if not rows and source_id:
            rows = self.list_mappings(dataset_id=dataset_id)
        if not rows:
            return None
        rows.sort(
            key=lambda row: (
                str(row.get("status") or "").casefold() in {"ready", "active", "validated"},
                str(row.get("updated_at") or row.get("created_at") or ""),
                str(row.get("mapping_id") or ""),
            ),
            reverse=True,
        )
        return rows[0]

    def create_mapping(
        self,
        *,
        mapping_name: str,
        dataset_id: str,
        source_id: str,
        columns: list[dict[str, Any]] | None = None,
        status: str = "draft",
    ) -> dict[str, Any]:
        raw = f"{mapping_name}|{dataset_id}|{source_id}|{_utc_now()}|{dt.datetime.now(dt.UTC).timestamp()}"
        mapping_id = "schema_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]
        record = {
            "mapping_id": mapping_id,
            "mapping_name": (mapping_name or "").strip() or mapping_id,
            "dataset_id": dataset_id,
            "source_id": source_id,
            "kind": "schema",
            "status": status,
            "columns": list(columns or []),
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
        }
        self._write_json(self._mapping_path(mapping_id), record)
        self.set_selected(mapping_id)
        emit_domain_event(
            action="create",
            entity_type="schema_mapping",
            entity_id=mapping_id,
            payload={
                "name": record.get("mapping_name"),
                "dataset_id": dataset_id,
                "source_id": source_id,
                "status": status,
                "item_count": len(record.get("columns") or []),
                "analysis": self.analysis_dir.name,
            },
            source="schema_mapping_registry",
        )
        return record

    def update_mapping(self, mapping_id: str, patch: dict[str, Any]) -> None:
        row = self.get_mapping(mapping_id)
        if not row:
            return
        row.update(dict(patch or {}))
        row["updated_at"] = _utc_now()
        self._write_json(self._mapping_path(mapping_id), row)
        # Make an edited mapping the effective mapping for its own dataset.
        self.set_selected(mapping_id)
        emit_domain_event(
            action="update",
            entity_type="schema_mapping",
            entity_id=mapping_id,
            payload={
                "name": row.get("mapping_name"),
                "dataset_id": row.get("dataset_id"),
                "source_id": row.get("source_id"),
                "status": row.get("status"),
                "changed_fields": sorted(str(key) for key in patch),
                "analysis": self.analysis_dir.name,
            },
            source="schema_mapping_registry",
        )

    def delete_mapping(self, mapping_id: str) -> None:
        path = self._mapping_path(mapping_id)
        if path.exists():
            path.unlink()
        reg = self.registry()
        if reg.get("selected_mapping_id") == mapping_id:
            reg["selected_mapping_id"] = None
        for key in ("selected_by_dataset", "selected_by_source"):
            reg[key] = {k: v for k, v in dict(reg.get(key) or {}).items() if str(v) != str(mapping_id)}
        reg["updated_at"] = _utc_now()
        self._write_json(self.registry_path, reg)
        emit_domain_event(
            action="delete",
            entity_type="schema_mapping",
            entity_id=mapping_id,
            payload={"analysis": self.analysis_dir.name},
            source="schema_mapping_registry",
        )
