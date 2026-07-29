from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List

from core.telemetry import emit, set_object_status
from core.workflow_registry import clamp_step_key, iter_steps

WORKFLOW_DIRNAME = "workflow"
WORKFLOW_META_NAME = "workflow.meta.json"
WORKFLOW_STEPS_NAME = "workflow.steps.json"
WORKFLOW_SUBDIRS = [
    "sources",
    "datasets",
    "data_models",
    "schema",
    "value_mapping",
    "profiling",
    "filters",
    "reports",
    "llm_traces",
]


class WorkflowRunner:
    def __init__(self) -> None:
        self.steps = iter_steps()

    def workflow_root(self, analysis_dir: str | Path) -> Path:
        return Path(analysis_dir) / WORKFLOW_DIRNAME

    def _meta_path(self, analysis_dir: str | Path) -> Path:
        return self.workflow_root(analysis_dir) / WORKFLOW_META_NAME

    def _steps_path(self, analysis_dir: str | Path) -> Path:
        return self.workflow_root(analysis_dir) / WORKFLOW_STEPS_NAME

    def exists(self, analysis_dir: str | Path) -> bool:
        return self._meta_path(analysis_dir).exists() and self._steps_path(analysis_dir).exists()

    def ensure(self, analysis_dir: str | Path) -> Path:
        analysis_dir = Path(analysis_dir)
        root = self.workflow_root(analysis_dir)
        root.mkdir(parents=True, exist_ok=True)
        for sub in WORKFLOW_SUBDIRS:
            (root / sub).mkdir(parents=True, exist_ok=True)

        meta_path = self._meta_path(analysis_dir)
        steps_path = self._steps_path(analysis_dir)

        if not meta_path.exists():
            meta = {
                "title": analysis_dir.name,
                "analysis_dir": str(analysis_dir),
                "workflow_dir": str(root),
                "kind": "analysis_workflow",
                "current_step": self.steps[0].key,
                "completed_steps": [],
                "source_count": 0,
                "dataset_count": 0,
                "data_model_count": 0,
            }
            meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        if not steps_path.exists():
            data = []
            for idx, step in enumerate(self.steps, start=1):
                entry = asdict(step)
                entry["order"] = idx
                entry["status"] = "todo"
                entry["artifact"] = f"{idx:02d}.{step.key}.json"
                artifact_path = root / entry["artifact"]
                if not artifact_path.exists():
                    artifact_path.write_text(json.dumps({"step": step.key, "status": "todo"}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                data.append(entry)
            steps_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        else:
            for idx, step in enumerate(self.steps, start=1):
                artifact_path = root / f"{idx:02d}.{step.key}.json"
                if not artifact_path.exists():
                    artifact_path.write_text(json.dumps({"step": step.key, "status": "todo"}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        return root

    def load(self, analysis_dir: str | Path) -> Dict[str, Any]:
        self.ensure(analysis_dir)
        meta = json.loads(self._meta_path(analysis_dir).read_text(encoding="utf-8"))
        steps = json.loads(self._steps_path(analysis_dir).read_text(encoding="utf-8"))
        return {"meta": meta, "steps": steps, "root": str(self.workflow_root(analysis_dir))}

    def save(self, analysis_dir: str | Path, meta: Dict[str, Any], steps: List[Dict[str, Any]]) -> None:
        self.ensure(analysis_dir)
        self._meta_path(analysis_dir).write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self._steps_path(analysis_dir).write_text(json.dumps(steps, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def set_current_step(self, analysis_dir: str | Path, step_key: str) -> Dict[str, Any]:
        data = self.load(analysis_dir)
        step_key = clamp_step_key(step_key)
        data["meta"]["current_step"] = step_key
        self.save(analysis_dir, data["meta"], data["steps"])
        analysis_id = Path(analysis_dir).name
        emit(
            "workflow.step.selected",
            message=f"Workflow step selected: {step_key}.",
            level="INFO",
            source="workflow_runner",
            object_type="analysis",
            object_id=analysis_id,
            tag="workflow-step",
            payload={"step": step_key, "analysis_dir": str(analysis_dir)},
        )
        return data

    def set_step_status(self, analysis_dir: str | Path, step_key: str, status: str) -> Dict[str, Any]:
        data = self.load(analysis_dir)
        status = (status or "todo").strip().lower()
        if status not in {"todo", "in_progress", "done"}:
            status = "todo"
        completed = set(data["meta"].get("completed_steps") or [])
        for step in data["steps"]:
            if step.get("key") == step_key:
                step["status"] = status
                artifact = self.workflow_root(analysis_dir) / str(step.get("artifact") or f"{step_key}.json")
                payload = {"step": step_key, "status": status}
                artifact.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                if status == "done":
                    completed.add(step_key)
                else:
                    completed.discard(step_key)
                break
        data["meta"]["completed_steps"] = sorted(completed)
        self.save(analysis_dir, data["meta"], data["steps"])
        level = {"todo": "INFO", "in_progress": "INFO", "done": "SUCCESS"}[status]
        emit(
            "workflow.step.status_changed",
            message=f"Workflow step {step_key} changed to {status}.",
            level=level,
            source="workflow_runner",
            object_type="workflow_step",
            object_id=f"{Path(analysis_dir).name}:{step_key}",
            tag="workflow-status",
            payload={"analysis": Path(analysis_dir).name, "step": step_key, "status": status},
        )
        return data

    def refresh_counts(
        self,
        analysis_dir: str | Path,
        *,
        source_count: int | None = None,
        dataset_count: int | None = None,
        data_model_count: int | None = None,
    ) -> Dict[str, Any]:
        data = self.load(analysis_dir)
        if source_count is not None:
            data["meta"]["source_count"] = int(source_count)
        if dataset_count is not None:
            data["meta"]["dataset_count"] = int(dataset_count)
        if data_model_count is not None:
            data["meta"]["data_model_count"] = int(data_model_count)
        self.save(analysis_dir, data["meta"], data["steps"])
        set_object_status(
            object_type="analysis",
            object_id=Path(analysis_dir).name,
            level="SUCCESS",
            message="Workflow counts refreshed.",
            source="workflow_runner",
            tag="workflow-counts",
            extra={
                "source_count": data["meta"].get("source_count", 0),
                "dataset_count": data["meta"].get("dataset_count", 0),
                "data_model_count": data["meta"].get("data_model_count", 0),
            },
        )
        return data

    def summary(self, analysis_dir: str | Path) -> Dict[str, Any]:
        data = self.load(analysis_dir)
        total = len(data["steps"])
        done = len([s for s in data["steps"] if s.get("status") == "done"])
        in_progress = len([s for s in data["steps"] if s.get("status") == "in_progress"])
        return {
            "total": total,
            "done": done,
            "in_progress": in_progress,
            "todo": total - done - in_progress,
            "current_step": data["meta"].get("current_step") or self.steps[0].key,
            "root": data["root"],
            "source_count": int(data["meta"].get("source_count") or 0),
            "dataset_count": int(data["meta"].get("dataset_count") or 0),
            "data_model_count": int(data["meta"].get("data_model_count") or 0),
        }
