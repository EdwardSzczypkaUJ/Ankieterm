"""Synchronous, state-safe execution engine for project DAGs."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from collections.abc import Callable, Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from .config_contracts import validate_block_config
from .executors import ArtifactValue, ExecutionContext, ExecutorRegistry, InteractiveInputRequired
from .form_publication import FormResponseStore
from .graph import GraphExporter, GraphValidator, artifact_type_compatible
from .models import (
    Artifact,
    ArtifactVisibility,
    BlockDefinition,
    BlockInstance,
    ExecutionMode,
    ProjectExecution,
    ProjectGraph,
    RuntimeStatus,
    StepExecution,
    VersionMode,
    new_id,
    safe_slug,
    utc_now,
)
from .storage import ArtifactRepository, ExecutionRepository, LibraryRepository, ProjectRepository

try:
    from core.safe_mask import mask_value
except Exception:  # pragma: no cover
    def mask_value(value: Any, **_: Any) -> Any:
        return value

try:
    from core.telemetry import emit, set_object_status
except Exception:  # pragma: no cover
    def emit(*_: Any, **__: Any) -> None:
        return None

    def set_object_status(*_: Any, **__: Any) -> None:
        return None


ProgressCallback = Callable[[ProjectExecution, ProjectGraph], None]


_RUNTIME_RUN_LOCKS: dict[str, threading.RLock] = {}
_RUNTIME_RUN_LOCKS_GUARD = threading.RLock()


def _runtime_run_lock(project_id: str) -> threading.RLock:
    with _RUNTIME_RUN_LOCKS_GUARD:
        return _RUNTIME_RUN_LOCKS.setdefault(str(project_id), threading.RLock())


@dataclass(frozen=True)
class ExecutionPlanPreview:
    """Exact dependency-aware plan for a project execution request.

    ``target_nodes`` are the blocks requested by the selected execution mode.
    ``prerequisite_nodes`` must be recalculated first. READY prerequisites with
    usable artifacts are listed separately in ``reused_prerequisite_nodes``.
    ``blockers`` describe dependencies that cannot be produced by the current
    project, such as a missing pinned artifact or an unpublished output of a
    different project.
    """

    mode: ExecutionMode
    selected_instance_id: str | None
    plan: tuple[str, ...]
    target_nodes: tuple[str, ...]
    prerequisite_nodes: tuple[str, ...]
    reused_prerequisite_nodes: tuple[str, ...]
    blockers: tuple[str, ...] = ()


def _seconds(start: float) -> float:
    return round(max(0.0, time.perf_counter() - start), 6)


def _sha256_file(path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    output = deepcopy(dict(base))
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(output.get(key), Mapping):
            output[key] = _deep_merge(output[key], value)
        else:
            output[key] = deepcopy(value)
    return output


def _json_safe(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


class ArtifactCodec:
    """Portable payload serialization with explicit metadata and fingerprints."""

    def __init__(self, artifacts: ArtifactRepository) -> None:
        self.artifacts = artifacts

    @staticmethod
    def _payload_name(artifact_id: str, extension: str) -> str:
        extension = extension if str(extension).startswith(".") else f".{extension}"
        extension = extension if len(extension) <= 12 else ".bin"
        return f"{safe_slug(artifact_id)}{extension}"

    @staticmethod
    def _atomic_bytes(target: Path, raw: bytes) -> None:
        """Write one payload through a sibling temporary file.

        Artifact payloads used to be written directly to their final name.  A
        browser reconnect, antivirus scan or interrupted run could therefore
        leave a partial file that looked like a completed output.  Atomic
        replacement also shortens the period for which Windows tools can hold
        the final file open.
        """

        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=target.parent
        )
        temp = Path(temp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
                handle.flush()
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)

    @staticmethod
    def _atomic_copy(source: Path, target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=target.parent
        )
        os.close(fd)
        temp = Path(temp_name)
        try:
            shutil.copy2(source, temp)
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)

    @staticmethod
    def _atomic_dataframe_csv(target: Path, frame: pd.DataFrame) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=target.parent
        )
        os.close(fd)
        temp = Path(temp_name)
        try:
            # Chunking avoids a second large in-memory text representation and
            # gives pandas a predictable write path for larger datasets.
            frame.to_csv(temp, index=False, chunksize=100_000)
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)

    def save_payload(self, project_id: str, artifact_id: str, value: ArtifactValue) -> tuple[str, str, str, dict[str, Any]]:
        root = self.artifacts.payload_dir(project_id)
        metadata = dict(value.metadata)
        data = value.data
        fingerprint: str | None = None
        raw: bytes | None = None
        if isinstance(data, pd.DataFrame):
            target = root / self._payload_name(artifact_id, ".csv")
            self._atomic_dataframe_csv(target, data)
            fingerprint = _sha256_file(target)
            raw = None
            metadata.update(
                {
                    "serialization": "dataframe_csv",
                    "dtypes": {str(column): str(dtype) for column, dtype in data.dtypes.items()},
                }
            )
            mime_type = "text/csv"
        elif isinstance(data, Path):
            source = data.resolve()
            if not source.exists() or not source.is_file():
                raise FileNotFoundError(source)
            extension = source.suffix or value.extension or ".bin"
            target = root / self._payload_name(artifact_id, extension)
            self._atomic_copy(source, target)
            fingerprint = _sha256_file(target)
            raw = None
            metadata.update({"serialization": "file_copy", "source_name": source.name})
            mime_type = value.mime_type or "application/octet-stream"
        elif isinstance(data, bytes):
            target = root / self._payload_name(artifact_id, value.extension or ".bin")
            self._atomic_bytes(target, data)
            raw = data
            metadata["serialization"] = "bytes"
            mime_type = value.mime_type or "application/octet-stream"
        elif isinstance(data, Mapping) and value.mime_type == "text/html" and isinstance(data.get("html"), str):
            target = root / self._payload_name(artifact_id, ".html")
            raw = str(data["html"]).encode("utf-8")
            self._atomic_bytes(target, raw)
            metadata["serialization"] = "text"
            metadata["html_payload"] = _json_safe(
                {str(key): item for key, item in data.items() if str(key) != "html"}
            )
            if value.artifact_type == "chart":
                raw_specs = data.get("specs")
                if not isinstance(raw_specs, list):
                    raw_specs = [data.get("spec")] if isinstance(data.get("spec"), Mapping) else []
                metadata.update(
                    {
                        "chart_spec": _json_safe(data.get("spec")),
                        "chart_specs": _json_safe(raw_specs),
                        "chart_count": len(raw_specs),
                        "has_figure_json": bool(data.get("figure_json")),
                        "has_figures_json": bool(data.get("figures_json")),
                    }
                )
            mime_type = "text/html"
        elif isinstance(data, str):
            extension = value.extension or (".html" if value.mime_type == "text/html" else ".txt")
            target = root / self._payload_name(artifact_id, extension)
            raw = data.encode("utf-8")
            self._atomic_bytes(target, raw)
            metadata["serialization"] = "text"
            mime_type = value.mime_type or "text/plain"
        else:
            target = root / self._payload_name(artifact_id, ".json")
            serializable = _json_safe(data)
            raw = json.dumps(serializable, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")
            self._atomic_bytes(target, raw)
            metadata["serialization"] = "json"
            mime_type = "application/json"
        relative = str(target.relative_to(self.artifacts.projects.project_dir(project_id)))
        if fingerprint is None:
            fingerprint = hashlib.sha256(raw or b"").hexdigest()
        return relative, mime_type, fingerprint, metadata

    def load(self, artifact: Artifact) -> ArtifactValue:
        project_dir = self.artifacts.projects.project_dir(artifact.project_id)
        path = Path(artifact.path)
        if not path.is_absolute():
            path = project_dir / path
        serialization = str(artifact.metadata.get("serialization") or "")
        if serialization == "dataframe_csv":
            data: Any = pd.read_csv(path)
        elif serialization == "json":
            data = json.loads(path.read_text(encoding="utf-8"))
        elif serialization == "bytes":
            data = path.read_bytes()
        elif serialization in {"text", "file_copy"}:
            if artifact.mime_type.startswith("text/") or path.suffix.casefold() in {".html", ".txt", ".csv", ".md", ".svg", ".dot", ".mmd"}:
                text_payload = path.read_text(encoding="utf-8")
                # A chart is persisted as self-contained HTML for download, while
                # its reusable ChartSpec remains in metadata. Rehydrate both so a
                # downstream report block can render the chart again instead of
                # treating it as an opaque text file.
                if artifact.artifact_type == "chart" and (
                    isinstance(artifact.metadata.get("chart_spec"), Mapping)
                    or isinstance(artifact.metadata.get("chart_specs"), list)
                ):
                    specs = [
                        dict(item)
                        for item in list(artifact.metadata.get("chart_specs") or [])
                        if isinstance(item, Mapping)
                    ]
                    first = artifact.metadata.get("chart_spec")
                    if isinstance(first, Mapping) and not specs:
                        specs = [dict(first)]
                    extras = artifact.metadata.get("html_payload")
                    data = dict(extras) if isinstance(extras, Mapping) else {}
                    data.update(
                        {
                            "html": text_payload,
                            "spec": dict(first) if isinstance(first, Mapping) else (specs[0] if specs else {}),
                            "specs": specs,
                        }
                    )
                elif artifact.mime_type == "text/html" and artifact.artifact_type == "report":
                    extras = artifact.metadata.get("html_payload")
                    data = dict(extras) if isinstance(extras, Mapping) else {}
                    data["html"] = text_payload
                else:
                    data = text_payload
            else:
                data = path
        elif artifact.artifact_type in {"dataset", "grouped_dataset", "grouping_result", "matching_result"}:
            data = pd.read_csv(path)
        else:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                data = path.read_text(encoding="utf-8")
        metadata = dict(artifact.metadata)
        if isinstance(data, pd.DataFrame):
            # Pandas/CSV serialization does not preserve ``DataFrame.attrs``.
            # Rehydrate the transformation lineage needed by downstream
            # friendly editors, especially Column Mapping -> Value Mapping.
            # This keeps artifact-backed previews consistent with live
            # configuration previews and with the executor output.
            applied_mapping = metadata.get("applied_mapping")
            if not isinstance(applied_mapping, Mapping):
                applied_mapping = metadata.get("mapping")
            if isinstance(applied_mapping, Mapping):
                data.attrs["ankieterm_column_mapping"] = deepcopy(dict(applied_mapping))
            value_mappings = metadata.get("mappings")
            if isinstance(value_mappings, Mapping):
                data.attrs["ankieterm_value_mappings"] = deepcopy(dict(value_mappings))
            data.attrs.update(
                ankieterm_artifact_id=artifact.artifact_id,
                ankieterm_artifact_version=artifact.artifact_version,
                ankieterm_instance_id=artifact.instance_id,
                ankieterm_definition_version=artifact.definition_version,
            )
        return ArtifactValue(
            artifact_type=artifact.artifact_type,
            data=data,
            name=artifact.name,
            mime_type=artifact.mime_type,
            extension=path.suffix,
            metadata=metadata,
        )


class ProjectRuntime:
    """Execute one immutable project revision in topological order.

    Graph structure uses optimistic revisions. Runtime updates merge only
    statuses, resolved versions and artifact pointers and never increment the
    business graph revision. If the graph changes while a run is active, the run
    fails instead of overwriting the newer user choice.
    """

    def __init__(
        self,
        library: LibraryRepository,
        projects: ProjectRepository,
        artifacts: ArtifactRepository | None = None,
        executions: ExecutionRepository | None = None,
        registry: ExecutorRegistry | None = None,
    ) -> None:
        self.library = library
        self.projects = projects
        self.artifacts = artifacts or ArtifactRepository(projects)
        self.executions = executions or ExecutionRepository(projects)
        self.registry = registry or ExecutorRegistry()
        self.validator = GraphValidator(library, projects)
        self.exporter = GraphExporter(library)
        self.codec = ArtifactCodec(self.artifacts)
        try:
            heartbeat = float(os.environ.get("ANKIETERM_ARTIFACT_HEARTBEAT_SECONDS", "0.75"))
        except (TypeError, ValueError):
            heartbeat = 0.75
        self.artifact_heartbeat_seconds = max(0.20, min(5.0, heartbeat))

    def preflight(self, project_id: str) -> tuple[ProjectGraph, Any]:
        project = self._require_project(project_id)
        return project, self.validator.validate(project, require_inputs=True)

    def preview_plan(
        self,
        project_id: str,
        *,
        mode: ExecutionMode = ExecutionMode.ALL,
        from_instance_id: str | None = None,
    ) -> ExecutionPlanPreview:
        """Build the same dependency-aware plan used by :meth:`run`.

        This method is side-effect free and is used by the execution screen to
        explain which upstream blocks will run first and which READY artifacts
        will be reused.
        """

        project = self._require_project(project_id)
        validation = self.validator.validate(project, require_inputs=True)
        if not validation.valid:
            messages = "; ".join(issue.message for issue in validation.errors)
            return ExecutionPlanPreview(
                mode=mode,
                selected_instance_id=from_instance_id,
                plan=tuple(validation.topological_order),
                target_nodes=(),
                prerequisite_nodes=(),
                reused_prerequisite_nodes=(),
                blockers=(messages or "Project preflight failed.",),
            )
        return self._plan_preview(project, validation.topological_order, mode, from_instance_id)

    @staticmethod
    def _waiting_gate_is_open(execution: ProjectExecution) -> bool:
        """Return ``True`` only for a wait gate that still needs user action.

        Historical WAITING executions remain immutable audit records.  Their
        ``status`` therefore stays WAITING after a continuation is created, but
        closure markers in ``waiting_details`` ensure they are never mistaken
        for the currently active form gate.
        """

        if execution.status != RuntimeStatus.WAITING:
            return False
        details = dict(execution.waiting_details or {})
        return not any(
            str(details.get(key) or "").strip()
            for key in (
                "resumed_by_execution_id",
                "superseded_by_execution_id",
                "closed_by_execution_id",
            )
        )

    def _waiting_gate_has_available_input(
        self,
        project: ProjectGraph,
        execution: ProjectExecution,
    ) -> bool:
        """Check whether a persisted form gate can continue right now.

        Duplicate Run clicks are coalesced only while the requested input is
        still absent.  Once a response has been saved, returning the historical
        WAITING execution would leave the UI stuck even though the collector can
        proceed.  This small form-specific probe lets an ordinary repeated run
        transparently resume the exact paused request.
        """

        details = dict(execution.waiting_details or {})
        if str(details.get("code") or "") != "FORM_RESPONSE_REQUIRED":
            return False
        publication_id = str(details.get("publication_id") or "").strip()
        if not publication_id:
            return False
        owner_project_id = (
            str(details.get("publication_project_id") or project.project_id).strip()
            or project.project_id
        )
        try:
            submitted = FormResponseStore(
                self.projects.project_dir(owner_project_id)
            ).collector_payloads(publication_id)
        except Exception:
            return False

        minimum = max(1, int(details.get("minimum_submitted_responses") or 1))
        if not bool(details.get("require_new_submission", False)):
            return len(submitted) >= minimum

        previous_ids = {
            str(item)
            for item in list(details.get("previously_selected_response_ids") or [])
            if str(item).strip()
        }
        acknowledged_id = str(details.get("submitted_response_id") or "").strip()
        eligible_ids: set[str] = set()
        for index, item in enumerate(submitted):
            if not isinstance(item, Mapping):
                continue
            response_id = str(item.get("response_id") or item.get("id") or f"response_{index + 1}")
            bound_wait = str((item.get("metadata") or {}).get("waiting_execution_id") or "").strip()
            if (
                response_id not in previous_ids
                or response_id == acknowledged_id
                or bound_wait == execution.execution_id
            ):
                eligible_ids.add(response_id)
        return len(eligible_ids) >= minimum

    def latest_waiting_execution(
        self,
        project_id: str,
        *,
        publication_id: str | None = None,
        collector_instance_id: str | None = None,
    ) -> ProjectExecution | None:
        """Return the newest *open* human-input gate for one project.

        The optional publication/collector filters prevent a response entered
        into an older form publication from resuming a different waiting run.
        Closed and superseded historical gates are deliberately ignored.
        """

        wanted_publication = str(publication_id or "").strip()
        wanted_collector = str(collector_instance_id or "").strip()
        for execution in self.executions.list(project_id):
            if not self._waiting_gate_is_open(execution):
                continue
            if wanted_collector and execution.waiting_instance_id != wanted_collector:
                continue
            if wanted_publication and str(execution.waiting_details.get("publication_id") or "") != wanted_publication:
                continue
            return execution
        return None

    def _supersede_duplicate_waiting_gates(
        self,
        reference: ProjectExecution,
        *,
        closed_by_execution_id: str,
        reason: str,
    ) -> None:
        """Close unresolved duplicate gates for the same collector and scope.

        Repeated clicks on ``Run`` used to create several independent WAITING
        executions.  After the newest form was submitted, an older unresolved
        gate could become visible again and make the application appear stuck.
        Gates are superseded only when they target the same collector and the
        same execution scope (mode/from-node/revision).  This repairs legacy
        duplicate waits regardless of file timestamp while preserving unrelated
        interactive branches.
        """

        collector_id = str(reference.waiting_instance_id or "").strip()
        if not collector_id:
            return
        closed_at = utc_now()
        for candidate in self.executions.list(reference.project_id):
            if candidate.execution_id == reference.execution_id:
                continue
            if not self._waiting_gate_is_open(candidate):
                continue
            if candidate.waiting_instance_id != collector_id:
                continue
            if candidate.project_revision != reference.project_revision:
                continue
            if candidate.mode != reference.mode:
                continue
            if candidate.requested_from_instance_id != reference.requested_from_instance_id:
                continue
            details = dict(candidate.waiting_details or {})
            details.update(
                {
                    "superseded_by_execution_id": closed_by_execution_id,
                    "superseded_at": closed_at,
                    "supersede_reason": reason,
                }
            )
            candidate.waiting_details = details
            self.executions.save(candidate)

    def _mark_waiting_resumed(
        self,
        waiting: ProjectExecution | None,
        continuation: ProjectExecution,
    ) -> None:
        """Close one persisted wait gate after a continuation was created."""

        if waiting is None:
            return
        details = dict(waiting.waiting_details)
        details.update(
            {
                "resumed_by_execution_id": continuation.execution_id,
                "resume_status": continuation.status.value,
                "resumed_at": utc_now(),
            }
        )
        waiting.waiting_details = details
        self.executions.save(waiting)
        # Repair legacy project histories that contain more than one unresolved
        # wait for the same collector.  The response belongs to the newest gate;
        # older requests are obsolete and must not reappear on the next rerun.
        self._supersede_duplicate_waiting_gates(
            waiting,
            closed_by_execution_id=continuation.execution_id,
            reason="an equal or newer collector wait was resumed",
        )

    def resume_waiting(
        self,
        project_id: str,
        *,
        execution_id: str | None = None,
        publication_id: str | None = None,
        collector_instance_id: str | None = None,
        submitted_response_id: str | None = None,
        on_update: ProgressCallback | None = None,
        stop_on_error: bool = False,
    ) -> ProjectExecution:
        """Resume the exact request that paused at a human-input gate.

        The continuation starts at the waiting block and follows the saved
        remaining plan.  Upstream form schema/rules/publisher blocks are not
        rerun, so the response remains attached to the publication the user
        actually filled in.
        """

        waiting = (
            self.executions.get(project_id, execution_id)
            if execution_id
            else self.latest_waiting_execution(
                project_id,
                publication_id=publication_id,
                collector_instance_id=collector_instance_id,
            )
        )
        if waiting is None:
            raise ValueError("No matching project execution is waiting for human input.")
        resumed_by = str(waiting.waiting_details.get("resumed_by_execution_id") or "").strip()
        superseded_by = str(waiting.waiting_details.get("superseded_by_execution_id") or "").strip()
        closed_by = resumed_by or superseded_by
        if closed_by:
            # Streamlit can deliver a duplicated submit callback when a browser
            # reconnects or the same form is rendered in two successive passes.
            # Returning the already-created continuation makes the resume
            # operation idempotent and prevents the UI from falling back to a
            # fresh FROM_NODE execution that could wait for the same input again.
            continuation = self.executions.get(project_id, closed_by)
            if continuation is not None:
                return continuation
            raise ValueError(
                f"Waiting execution {waiting.execution_id} was already closed by {closed_by}, "
                "but the continuation record is unavailable."
            )
        response_id = str(submitted_response_id or "").strip()
        if response_id:
            details = dict(waiting.waiting_details or {})
            details.update(
                {
                    "submitted_response_id": response_id,
                    "submission_acknowledged_at": utc_now(),
                }
            )
            waiting.waiting_details = details
            self.executions.save(waiting)
        return self.run(
            project_id,
            on_update=on_update,
            stop_on_error=stop_on_error,
            resume_execution_id=waiting.execution_id,
        )

    def run(
        self,
        project_id: str,
        *,
        mode: ExecutionMode = ExecutionMode.ALL,
        from_instance_id: str | None = None,
        on_update: ProgressCallback | None = None,
        stop_on_error: bool = False,
        resume_execution_id: str | None = None,
    ) -> ProjectExecution:
        """Execute one project request while rejecting a concurrent duplicate.

        Streamlit sessions can coexist in one Python process.  Two tabs or a
        queued double click must not calculate the same artifact versions and
        write the same project status concurrently.  ``RLock`` keeps legitimate
        same-thread resume paths re-entrant while a second session receives a
        clear BLOCKED execution instead of waiting behind an invisible lock.
        """

        lock = _runtime_run_lock(project_id)
        if not lock.acquire(blocking=False):
            project = self._require_project(project_id)
            execution = ProjectExecution(
                project_id=project.project_id,
                project_revision=project.graph_revision,
                mode=mode,
                requested_from_instance_id=from_instance_id,
                status=RuntimeStatus.BLOCKED,
                plan=[],
                error=(
                    "Another execution of this project is already active. "
                    "Wait for it to finish or open its current run details."
                ),
            )
            self.executions.save(execution)
            self._notify(execution, project, on_update)
            return execution
        try:
            return self._run_locked(
                project_id,
                mode=mode,
                from_instance_id=from_instance_id,
                on_update=on_update,
                stop_on_error=stop_on_error,
                resume_execution_id=resume_execution_id,
            )
        finally:
            lock.release()

    def recover_interrupted_after_persistence(self, project_id: str) -> ProjectExecution | None:
        """Repair and continue a legacy run interrupted after outputs were saved.

        Versions before 3.3.47 rewrote every input-artifact metadata file while
        displaying ``Updating lineage``.  A Streamlit rerun or a locked Windows
        file could abort the script after the output payloads were already on
        disk, leaving the execution and instance in RUNNING and all downstream
        nodes untouched.  Recovery is safe only when the required outputs for
        that exact execution/instance are present.  The abandoned audit record
        is closed as BLOCKED and a fresh dependency-aware run continues the
        remaining PENDING/STALE nodes.
        """

        lock = _runtime_run_lock(project_id)
        if not lock.acquire(blocking=False):
            return None
        try:
            project = self._require_project(project_id)
            executions = self.executions.list(project_id)
            interrupted = executions[0] if executions else None
            if interrupted is None or interrupted.status != RuntimeStatus.RUNNING:
                return None
            running_steps = [
                step for step in interrupted.steps.values()
                if step.status == RuntimeStatus.RUNNING
                and str(step.stage or "") in {
                    "updating_lineage",
                    "publishing_metadata",
                    "finalizing_lineage",
                    "finalizing_step",
                }
            ]
            if len(running_steps) != 1:
                return None
            step = running_steps[0]
            instance = project.instances.get(step.instance_id)
            if instance is None:
                return None
            definition = self._resolve_definition(instance)
            produced = [
                artifact
                for artifact in self.artifacts.list(project_id)
                if artifact.execution_id == interrupted.execution_id
                and artifact.instance_id == instance.instance_id
            ]
            produced_ports = {artifact.output_port for artifact in produced}
            required_ports = {port.name for port in definition.output_ports if port.required}
            if not required_ports.issubset(produced_ports):
                return None

            step.output_artifact_ids = [artifact.artifact_id for artifact in produced]
            counts = [artifact.record_count for artifact in produced if artifact.record_count is not None]
            step.output_record_count = sum(counts) if counts else None
            step.status = RuntimeStatus.READY
            step.progress = 1.0
            step.stage = "recovered_complete"
            step.finished_at = step.finished_at or utc_now()
            step.message = "Outputs were already saved; interrupted lineage finalisation was recovered."
            instance.status = RuntimeStatus.READY
            interrupted.status = RuntimeStatus.BLOCKED
            interrupted.finished_at = utc_now()
            interrupted.error = (
                "The UI/script was interrupted after output persistence. "
                "The completed block was recovered and remaining steps were continued in a new execution."
            )
            project.status = self._aggregate_project_status(project)
            self._save_runtime_project(project, interrupted.project_revision)
            self.executions.save(interrupted)
        finally:
            lock.release()

        # Start a normal run outside the recovery lock.  The planner reuses the
        # recovered outputs and executes only the remaining PENDING/STALE DAG.
        return self.run(project_id, mode=ExecutionMode.PENDING_AND_STALE)

    def _run_locked(
        self,
        project_id: str,
        *,
        mode: ExecutionMode = ExecutionMode.ALL,
        from_instance_id: str | None = None,
        on_update: ProgressCallback | None = None,
        stop_on_error: bool = False,
        resume_execution_id: str | None = None,
    ) -> ProjectExecution:
        project = self._require_project(project_id)
        resume_execution = (
            self.executions.get(project.project_id, resume_execution_id)
            if resume_execution_id
            else None
        )
        if resume_execution_id and resume_execution is None:
            raise ValueError(f"Waiting execution does not exist: {resume_execution_id}")
        resume_submitted_response_id = (
            str(resume_execution.waiting_details.get("submitted_response_id") or "").strip()
            if resume_execution is not None
            else ""
        )
        if resume_execution is not None:
            if resume_execution.status != RuntimeStatus.WAITING:
                raise ValueError(
                    f"Execution {resume_execution.execution_id} is not waiting for input; "
                    f"current status is {resume_execution.status}."
                )
            if resume_execution.project_revision != project.graph_revision:
                execution = ProjectExecution(
                    project_id=project.project_id,
                    project_revision=project.graph_revision,
                    mode=resume_execution.mode,
                    requested_from_instance_id=resume_execution.requested_from_instance_id,
                    status=RuntimeStatus.BLOCKED,
                    plan=[],
                    resumed_from_execution_id=resume_execution.execution_id,
                    submitted_response_id=resume_submitted_response_id,
                    error=(
                        "The project graph changed after the form was published. "
                        "Review the changes and start a new execution instead of resuming the old one."
                    ),
                )
                self.executions.save(execution)
                self._mark_waiting_resumed(resume_execution, execution)
                return execution
            # Preserve the exact intent that reached the form gate.  In
            # particular, resuming a selected Matching block must not suddenly
            # execute an unrelated branch, while resuming a whole-project run
            # must continue the remaining whole-project plan without
            # republishing the already-filled form.
            mode = resume_execution.mode
            from_instance_id = resume_execution.requested_from_instance_id

        resumes_waiting_full_execution = bool(
            resume_execution is not None and resume_execution.mode == ExecutionMode.ALL
        )
        public_before = {output_id: output.artifact_id for output_id, output in project.public_outputs.items()}
        validation = self.validator.validate(project, require_inputs=True)
        if not validation.valid:
            messages = "; ".join(issue.message for issue in validation.errors)
            execution = ProjectExecution(
                project_id=project.project_id,
                project_revision=project.graph_revision,
                mode=mode,
                requested_from_instance_id=from_instance_id,
                status=RuntimeStatus.BLOCKED,
                plan=validation.topological_order,
                resumed_from_execution_id=(resume_execution.execution_id if resume_execution is not None else None),
                submitted_response_id=(resume_submitted_response_id or None),
                error=messages,
            )
            self.executions.save(execution)
            self._mark_waiting_resumed(resume_execution, execution)
            self._telemetry_project(execution, "ERROR", "Project preflight failed.", {"error_count": len(validation.errors)})
            return execution

        if resume_execution is not None:
            stored_remaining = resume_execution.waiting_details.get("remaining_plan")
            if isinstance(stored_remaining, list) and stored_remaining:
                plan = [
                    str(instance_id)
                    for instance_id in stored_remaining
                    if str(instance_id) in project.instances
                ]
            else:
                # Runs created before the explicit continuation plan was added
                # can still be resumed safely by rebuilding the original
                # request and trimming everything completed before the waiting
                # collector.
                rebuilt = self._plan_preview(
                    project,
                    validation.topological_order,
                    mode,
                    from_instance_id,
                )
                plan = list(rebuilt.plan)
                waiting_id = resume_execution.waiting_instance_id
                if waiting_id in plan:
                    plan = plan[plan.index(waiting_id) :]
            if not plan:
                raise ValueError(
                    f"Waiting execution {resume_execution.execution_id} has no remaining continuation plan."
                )
            if resume_execution.waiting_instance_id and plan[0] != resume_execution.waiting_instance_id:
                raise ValueError(
                    "The saved continuation plan does not start at the waiting block. "
                    "Start a new execution after reviewing the project graph."
                )
            resume_blockers: list[str] = []
            plan_set = set(plan)
            for connection in project.connections:
                if connection.target_instance_id not in plan_set or not connection.source_project_id:
                    continue
                blocker = self._external_dependency_blocker(connection)
                if blocker:
                    resume_blockers.append(blocker)
            preview = ExecutionPlanPreview(
                mode=mode,
                selected_instance_id=from_instance_id,
                plan=tuple(plan),
                target_nodes=tuple(
                    str(item)
                    for item in list(resume_execution.waiting_details.get("target_nodes") or [])
                    if str(item) in project.instances
                ),
                prerequisite_nodes=tuple(
                    str(item)
                    for item in list(resume_execution.waiting_details.get("prerequisite_nodes") or [])
                    if str(item) in project.instances and str(item) in plan_set
                ),
                reused_prerequisite_nodes=(),
                blockers=tuple(dict.fromkeys(resume_blockers)),
            )
        else:
            preview = self._plan_preview(project, validation.topological_order, mode, from_instance_id)
            plan = list(preview.plan)
            # Coalesce an exact duplicate request while its collector is already
            # waiting.  Slow browser feedback previously encouraged repeated
            # clicks, producing several active WAITING executions and multiple
            # publications.  Reusing the existing gate keeps one clear form and
            # one continuation without blocking unrelated execution scopes.
            active_wait = self.latest_waiting_execution(project.project_id)
            if (
                active_wait is not None
                and active_wait.project_revision == project.graph_revision
                and active_wait.mode == mode
                and active_wait.requested_from_instance_id == from_instance_id
                and active_wait.waiting_instance_id in plan
            ):
                if self._waiting_gate_has_available_input(project, active_wait):
                    return self.resume_waiting(
                        project.project_id,
                        execution_id=active_wait.execution_id,
                        on_update=on_update,
                        stop_on_error=stop_on_error,
                    )
                details = dict(active_wait.waiting_details or {})
                details.update(
                    {
                        "duplicate_request_count": int(details.get("duplicate_request_count") or 0) + 1,
                        "last_duplicate_request_at": utc_now(),
                    }
                )
                active_wait.waiting_details = details
                self.executions.save(active_wait)
                self._notify(active_wait, project, on_update)
                return active_wait
        if preview.blockers:
            messages = "; ".join(preview.blockers)
            execution = ProjectExecution(
                project_id=project.project_id,
                project_revision=project.graph_revision,
                mode=mode,
                requested_from_instance_id=from_instance_id,
                status=RuntimeStatus.BLOCKED,
                plan=plan,
                resumed_from_execution_id=(resume_execution.execution_id if resume_execution is not None else None),
                submitted_response_id=(resume_submitted_response_id or None),
                error=messages,
            )
            self.executions.save(execution)
            self._mark_waiting_resumed(resume_execution, execution)
            self._telemetry_project(
                execution,
                "ERROR",
                "Project dependencies are unavailable.",
                {"blocker_count": len(preview.blockers)},
            )
            return execution
        if not plan:
            # A dependency-aware request can legitimately be a no-op, for
            # example "Run PENDING and STALE" when every block is READY.  Do
            # not clear the project's final artifacts or briefly mark the
            # graph RUNNING in that case.  Record the request as a successful
            # execution so the UI can explain that everything was reused.
            now = utc_now()
            execution = ProjectExecution(
                project_id=project.project_id,
                project_revision=project.graph_revision,
                mode=mode,
                requested_from_instance_id=from_instance_id,
                status=RuntimeStatus.READY,
                plan=[],
                steps={},
                started_at=now,
                finished_at=now,
                duration_seconds=0.0,
                final_artifact_ids=list(project.final_artifact_ids),
                resumed_from_execution_id=(resume_execution.execution_id if resume_execution is not None else None),
                submitted_response_id=(resume_submitted_response_id or None),
            )
            project.execution_history.append(execution.execution_id)
            project.status = self._aggregate_project_status(project)
            self._save_runtime_project(project, execution.project_revision)
            self.executions.save(execution)
            self._mark_waiting_resumed(resume_execution, execution)
            self._notify(execution, project, on_update)
            self._telemetry_project(
                execution,
                "SUCCESS",
                "No project blocks required execution; existing artifacts were reused.",
                {"steps": 0, "mode": str(mode)},
            )
            return execution

        execution = ProjectExecution(
            project_id=project.project_id,
            project_revision=project.graph_revision,
            mode=mode,
            requested_from_instance_id=from_instance_id,
            plan=plan,
            steps={instance_id: StepExecution(instance_id=instance_id) for instance_id in plan},
            status=RuntimeStatus.RUNNING,
            started_at=utc_now(),
            resumed_from_execution_id=(resume_execution.execution_id if resume_execution is not None else None),
            submitted_response_id=(resume_submitted_response_id or None),
        )
        execution_start = time.perf_counter()
        project.status = RuntimeStatus.RUNNING
        project.execution_history.append(execution.execution_id)
        self._save_runtime_project(project, execution.project_revision)
        self.executions.save(execution)
        self._notify(execution, project, on_update)
        self._telemetry_project(execution, "INFO", "Project execution started.", {"steps": len(plan), "mode": str(mode)})

        failed_nodes: set[str] = set()
        blocked_nodes: set[str] = set()
        waiting_node: str | None = None
        for index, instance_id in enumerate(plan):
            self._assert_revision(project.project_id, execution.project_revision)
            instance = project.instances[instance_id]
            step = execution.steps[instance_id]
            if instance.disabled:
                step.status = RuntimeStatus.DISABLED
                step.progress = 1.0
                step.message = "Step is disabled."
                instance.status = RuntimeStatus.DISABLED
                self._save_progress(project, execution, on_update)
                continue
            upstream = self._local_predecessors(project, instance_id)
            if any(node in failed_nodes or node in blocked_nodes for node in upstream):
                step.status = RuntimeStatus.BLOCKED
                step.progress = 1.0
                step.message = "Blocked by a failed upstream step."
                instance.status = RuntimeStatus.BLOCKED
                blocked_nodes.add(instance_id)
                self._save_progress(project, execution, on_update)
                continue
            started = time.perf_counter()
            step.status = RuntimeStatus.RUNNING
            step.attempt += 1
            step.progress = 0.05
            step.stage = "preparing_inputs"
            step.current_output_port = ""
            step.current_output_index = 0
            step.total_outputs = 0
            step.persistence_elapsed_seconds = 0.0
            step.message = "Preparing block inputs and configuration."
            step.started_at = utc_now()
            instance.status = RuntimeStatus.RUNNING
            self._set_step_status(project, instance, step, "INFO", "Step execution started.")
            self._save_progress(project, execution, on_update)
            try:
                definition = self._resolve_definition(instance)
                instance.resolved_version = definition.version
                config = validate_block_config(
                    definition.implementation,
                    _deep_merge(definition.default_config, instance.local_overrides),
                )
                inputs, input_artifacts = self._inputs(project, instance_id)
                all_input_artifacts = [artifact for items in input_artifacts.values() for artifact in items]
                step.input_artifact_ids = [artifact.artifact_id for artifact in all_input_artifacts]
                counts = [artifact.record_count for artifact in all_input_artifacts if artifact.record_count is not None]
                step.input_record_count = sum(counts) if counts else None
                step.progress = 0.2
                step.stage = "running_logic"
                step.message = "Inputs are ready; running block logic."
                self._save_progress(project, execution, on_update)
                ctx = ExecutionContext(
                    project=project,
                    instance=instance,
                    definition=definition,
                    config=config,
                    inputs=inputs,
                    input_artifacts=input_artifacts,
                    execution=execution,
                    project_dir=self.projects.project_dir(project.project_id),
                    base_dir=self.projects.paths.base,
                    exporter=self.exporter,
                    artifact_repository=self.artifacts,
                )
                output_values = self.registry.execute(ctx)
                self._validate_outputs(definition, output_values)
                output_items = list(output_values.items())
                output_versions = self.artifacts.next_versions(
                    project.project_id,
                    instance.instance_id,
                    [port for port, _value in output_items],
                )
                step.progress = 0.68
                step.stage = "preparing_outputs"
                step.total_outputs = len(output_items)
                step.message = (
                    f"Block logic completed. Preparing to save {len(output_items)} output artifact(s)."
                )
                # Percentage ticks are presentation checkpoints, not business
                # mutations.  Notify the browser first and persist only a cheap
                # execution snapshot; forcing a durable project fsync at every
                # tick made Windows runs appear frozen at 68%.
                self._save_progress(
                    project, execution, on_update,
                    persist_project=False, durable=False, notify_first=True,
                )
                saved_artifacts: list[Artifact] = []
                total_outputs = max(1, len(output_items))
                for output_index, (port, value) in enumerate(output_items, start=1):
                    saved_artifacts.append(
                        self._persist_output_with_heartbeat(
                            project,
                            execution,
                            step,
                            instance,
                            definition,
                            port,
                            value,
                            all_input_artifacts,
                            config,
                            output_index=output_index,
                            total_outputs=total_outputs,
                            callback=on_update,
                            artifact_version=output_versions.get(port),
                        )
                    )
                # Forward lineage is already immutable in every newly saved
                # output artifact through ``input_artifact_ids`` and the
                # ``metadata.lineage`` snapshot.  Older builds additionally
                # rewrote every *input* artifact to append reverse usage data.
                # That mutation was not needed by runtime/reporting and could
                # wait up to the cross-process file-lock timeout on Windows.
                # The visible run then remained at "Updating lineage" and the
                # next DAG nodes did not start until the Streamlit script was
                # refreshed.  Finalise the step from the already persisted
                # outputs instead; reverse consumers are derived on demand by
                # ``ArtifactRepository.consumers_of``.
                step.output_artifact_ids = [artifact.artifact_id for artifact in saved_artifacts]
                counts = [artifact.record_count for artifact in saved_artifacts if artifact.record_count is not None]
                step.output_record_count = sum(counts) if counts else None
                step.progress = 0.95
                step.stage = "finalizing_lineage"
                step.current_output_port = ""
                step.message = "Output lineage is recorded; finalizing the step."
                # Persist a cheap recovery snapshot and announce the stage.
                # There is no reverse-artifact rewrite behind this callback,
                # and ``_notify`` disables a broken Streamlit callback instead
                # of aborting the business execution.
                self._save_progress(
                    project, execution, on_update,
                    persist_project=False, durable=False, notify_first=True,
                )
                step.status = RuntimeStatus.READY
                step.progress = 1.0
                step.stage = "complete"
                step.finished_at = utc_now()
                step.duration_seconds = _seconds(started)
                step.message = f"Created {len(saved_artifacts)} artifact(s)."
                instance.status = RuntimeStatus.READY
                self._update_public_outputs(project, saved_artifacts)
                self._set_step_status(project, instance, step, "SUCCESS", "Step is ready.")
            except InteractiveInputRequired as exc:
                step.status = RuntimeStatus.WAITING
                step.progress = 1.0
                step.stage = "waiting_for_input"
                step.finished_at = utc_now()
                step.duration_seconds = _seconds(started)
                step.message = str(exc)
                instance.status = RuntimeStatus.WAITING
                waiting_node = instance_id
                execution.waiting_instance_id = instance_id
                execution.waiting_reason = str(exc)
                continuation_root = (
                    str(resume_execution.waiting_details.get("continuation_root_execution_id") or resume_execution.execution_id)
                    if resume_execution is not None
                    else execution.execution_id
                )
                execution.waiting_details = {
                    "code": exc.code,
                    **_json_safe(exc.details),
                    "requested_mode": mode.value,
                    "requested_from_instance_id": from_instance_id,
                    "target_nodes": list(preview.target_nodes),
                    "prerequisite_nodes": list(preview.prerequisite_nodes),
                    # Include the waiting block itself.  It must re-run after a
                    # submission, while every valid publisher/schema artifact
                    # created before it is reused unchanged.
                    "remaining_plan": list(plan[index:]),
                    "completed_plan": list(plan[:index]),
                    "continuation_root_execution_id": continuation_root,
                    "paused_execution_id": execution.execution_id,
                }
                execution.waiting_artifact_ids = list(step.input_artifact_ids)
                project.status = RuntimeStatus.WAITING
                self._set_step_status(
                    project,
                    instance,
                    step,
                    "INFO",
                    "Step is waiting for interactive input.",
                    waiting_code=exc.code,
                )
                for pending_id in plan[index + 1 :]:
                    pending = execution.steps[pending_id]
                    if pending.status == RuntimeStatus.PENDING:
                        pending.message = f"Waiting for input required by {instance.name}."
                    if project.instances[pending_id].status not in {
                        RuntimeStatus.DISABLED,
                        RuntimeStatus.ARCHIVED,
                    }:
                        project.instances[pending_id].status = RuntimeStatus.PENDING
                self._save_progress(project, execution, on_update)
                break
            except Exception as exc:
                step.status = RuntimeStatus.FAILED
                step.progress = 1.0
                step.stage = "failed"
                step.finished_at = utc_now()
                step.duration_seconds = _seconds(started)
                step.error = f"{exc.__class__.__name__}: {exc}"
                step.message = "Step execution failed."
                instance.status = RuntimeStatus.FAILED
                failed_nodes.add(instance_id)
                self._write_step_log(project, execution, step, traceback.format_exc())
                self._set_step_status(project, instance, step, "ERROR", "Step execution failed.", error=step.error)
                if stop_on_error:
                    for pending_id in plan[index + 1 :]:
                        pending = execution.steps[pending_id]
                        pending.status = RuntimeStatus.BLOCKED
                        pending.progress = 1.0
                        pending.message = "Execution stopped after an error."
                        project.instances[pending_id].status = RuntimeStatus.BLOCKED
                        blocked_nodes.add(pending_id)
                    self._save_progress(project, execution, on_update)
                    break
            self._save_progress(project, execution, on_update)

        execution.finished_at = utc_now()
        execution.duration_seconds = _seconds(execution_start)
        execution.final_artifact_ids = [] if waiting_node else self._final_artifacts(project, execution)
        # Only a complete run defines the canonical final artifacts of the
        # whole project.  A partial run still exposes its own results through
        # ProjectExecution.final_artifact_ids without overwriting the last
        # complete project result.
        project_fully_current = all(
            instance.disabled
            or instance.status in {RuntimeStatus.READY, RuntimeStatus.DISABLED, RuntimeStatus.ARCHIVED}
            for instance in project.instances.values()
        )
        if (mode == ExecutionMode.ALL or resumes_waiting_full_execution or project_fully_current) and not waiting_node:
            # Resuming the collector after an ALL run paused for a live form is
            # completion of that same whole-project intent.  An ordinary
            # partial run also becomes canonical only when it has genuinely
            # brought every enabled block to READY; incomplete branches never
            # overwrite the last complete project result.
            project.final_artifact_ids = list(execution.final_artifact_ids)
        if waiting_node:
            execution.status = RuntimeStatus.WAITING
            level = "INFO"
            message = "Project execution is waiting for interactive input."
        elif failed_nodes:
            execution.status = RuntimeStatus.FAILED
            execution.error = f"Failed steps: {', '.join(sorted(failed_nodes))}"
            level = "ERROR"
            message = "Project execution failed."
        elif blocked_nodes:
            execution.status = RuntimeStatus.BLOCKED
            execution.error = f"Blocked steps: {', '.join(sorted(blocked_nodes))}"
            level = "WARNING"
            message = "Project execution is blocked."
        else:
            execution.status = RuntimeStatus.READY
            level = "SUCCESS"
            message = "Requested project execution completed."
        project.status = self._aggregate_project_status(project)
        self._save_runtime_project(project, execution.project_revision)
        if any(project.public_outputs[output_id].artifact_id != old_id for output_id, old_id in public_before.items()):
            self._mark_latest_consumers_stale(project.project_id)
        self.executions.save(execution)
        if execution.status == RuntimeStatus.WAITING:
            self._supersede_duplicate_waiting_gates(
                execution,
                closed_by_execution_id=execution.execution_id,
                reason="a newer waiting gate for the same collector replaced this request",
            )
        self._mark_waiting_resumed(resume_execution, execution)
        self._notify(execution, project, on_update)
        self._telemetry_project(
            execution,
            level,
            message,
            {"duration_seconds": execution.duration_seconds, "final_artifacts": len(execution.final_artifact_ids)},
        )
        return execution

    def _plan(
        self,
        project: ProjectGraph,
        topological: list[str],
        mode: ExecutionMode,
        selected: str | None,
    ) -> list[str]:
        return list(self._plan_preview(project, topological, mode, selected).plan)

    def _plan_preview(
        self,
        project: ProjectGraph,
        topological: list[str],
        mode: ExecutionMode,
        selected: str | None,
    ) -> ExecutionPlanPreview:
        ordered = [node for node in topological if node in project.instances]
        ordered_set = set(ordered)
        if mode in {ExecutionMode.SINGLE_NODE, ExecutionMode.FROM_NODE} and selected not in project.instances:
            raise KeyError(f"Unknown project instance: {selected}")

        if mode == ExecutionMode.ALL:
            target_set = set(ordered)
        elif mode == ExecutionMode.PENDING_AND_STALE:
            target_set = {
                node
                for node in ordered
                if project.instances[node].status
                in {
                    RuntimeStatus.PENDING,
                    RuntimeStatus.STALE,
                    RuntimeStatus.DRAFT,
                    RuntimeStatus.BLOCKED,
                    RuntimeStatus.WAITING,
                }
            }
        elif mode == ExecutionMode.RETRY_FAILED:
            failed = {node for node in ordered if project.instances[node].status == RuntimeStatus.FAILED}
            target_set = set(failed)
            for node in failed:
                target_set.update(self._descendants(project, node))
        elif mode == ExecutionMode.SINGLE_NODE:
            target_set = {str(selected)}
        elif mode == ExecutionMode.FROM_NODE:
            target_set = {str(selected), *self._descendants(project, str(selected))}
        else:
            target_set = set(ordered)

        target_set &= ordered_set
        relevant = set(target_set)
        pinned_reused: set[str] = set()
        reused: set[str] = set()
        blockers: list[str] = []
        pending = list(target_set)

        incoming: dict[str, list[Any]] = {}
        for connection in project.connections:
            incoming.setdefault(connection.target_instance_id, []).append(connection)

        while pending:
            target_id = pending.pop()
            for connection in incoming.get(target_id, []):
                if connection.source_project_id:
                    blocker = self._external_dependency_blocker(connection)
                    if blocker:
                        blockers.append(blocker)
                    continue

                source_id = connection.source_instance_id
                if source_id not in ordered_set:
                    continue

                if connection.version_mode == VersionMode.PINNED and connection.pinned_artifact_id:
                    artifact = self.artifacts.get(project.project_id, str(connection.pinned_artifact_id))
                    if self._artifact_payload_exists(artifact):
                        pinned_reused.add(source_id)
                    else:
                        source = project.instances.get(source_id)
                        blockers.append(
                            f"Pinned artifact is unavailable for "
                            f"{source.name if source else source_id}.{connection.source_port}: "
                            f"{connection.pinned_artifact_id}. Restore it or reconnect the input."
                        )
                    continue

                if source_id not in relevant:
                    relevant.add(source_id)
                    pending.append(source_id)

        execution_set = set(target_set)
        for node in ordered:
            if node not in relevant or node in target_set:
                continue
            own_output_requires_run = self._node_requires_execution(project, node, relevant)
            upstream_will_change = self._latest_upstream_will_run(project, node, execution_set)
            if own_output_requires_run or upstream_will_change:
                execution_set.add(node)

        # A READY prerequisite can be reused only if no selected upstream block
        # will change the value consumed by it. Propagate recalculation through
        # intermediate blocks in a second topological pass. This covers cases
        # where status propagation was interrupted or an old project was loaded
        # with an inconsistent READY flag on a downstream node.
        changed = True
        while changed:
            changed = False
            for node in ordered:
                if node not in relevant or node in execution_set:
                    continue
                if self._latest_upstream_will_run(project, node, execution_set):
                    execution_set.add(node)
                    changed = True

        reused.update(relevant - execution_set)
        reused.update(pinned_reused - execution_set)

        ordered_targets = tuple(node for node in ordered if node in target_set)
        ordered_plan = tuple(node for node in ordered if node in execution_set)
        ordered_prerequisites = tuple(node for node in ordered if node in execution_set and node not in target_set)
        ordered_reused = tuple(node for node in ordered if node in reused and node not in execution_set)
        return ExecutionPlanPreview(
            mode=mode,
            selected_instance_id=selected,
            plan=ordered_plan,
            target_nodes=ordered_targets,
            prerequisite_nodes=ordered_prerequisites,
            reused_prerequisite_nodes=ordered_reused,
            blockers=tuple(dict.fromkeys(blockers)),
        )

    def _artifact_payload_exists(self, artifact: Artifact | None) -> bool:
        if artifact is None:
            return False
        path = Path(artifact.path)
        if not path.is_absolute():
            path = self.projects.project_dir(artifact.project_id) / path
        return path.exists() and path.is_file()

    @staticmethod
    def _json_comparable(value: Any) -> Any:
        """Return a stable JSON value for artifact freshness comparisons."""

        try:
            return json.loads(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str))
        except Exception:
            return value

    def _current_input_artifact_ids(
        self,
        project: ProjectGraph,
        instance_id: str,
    ) -> list[str] | None:
        """Resolve the input artifact identities exactly as :meth:`_inputs`.

        ``None`` means at least one required connection has no materialised
        artifact yet.  The order mirrors the runtime's port-grouped flattening
        so an old downstream artifact can be detected even when project status
        propagation was interrupted.
        """

        grouped: dict[str, list[str]] = {}
        for connection in project.connections:
            if connection.target_instance_id != instance_id:
                continue
            artifact: Artifact | None
            if connection.source_project_id:
                source_project_id = str(connection.source_project_id)
                if connection.version_mode == VersionMode.PINNED:
                    artifact = (
                        self.artifacts.get(source_project_id, str(connection.pinned_artifact_id))
                        if connection.pinned_artifact_id
                        else None
                    )
                else:
                    source_project = self.projects.get(source_project_id)
                    public = (
                        source_project.public_outputs.get(str(connection.source_public_output_id or ""))
                        if source_project is not None
                        else None
                    )
                    artifact = (
                        self.artifacts.get(source_project_id, public.artifact_id)
                        if public is not None and public.artifact_id
                        else None
                    )
            elif connection.version_mode == VersionMode.PINNED and connection.pinned_artifact_id:
                artifact = self.artifacts.get(project.project_id, str(connection.pinned_artifact_id))
            else:
                artifact = self.artifacts.latest_for_port(
                    project.project_id,
                    connection.source_instance_id,
                    connection.source_port,
                )
            if not self._artifact_payload_exists(artifact):
                return None
            grouped.setdefault(connection.target_port, []).append(str(artifact.artifact_id))
        return [artifact_id for items in grouped.values() for artifact_id in items]

    def _artifact_matches_current_instance(
        self,
        project: ProjectGraph,
        instance: BlockInstance,
        artifact: Artifact | None,
    ) -> bool:
        """Return whether an artifact represents current config *and* inputs."""

        if not self._artifact_payload_exists(artifact):
            return False
        assert artifact is not None
        try:
            definition = self._resolve_definition(instance)
            config = validate_block_config(
                definition.implementation,
                _deep_merge(definition.default_config, instance.local_overrides),
            )
        except Exception:
            return False
        if artifact.definition_id != definition.definition_id:
            return False
        if int(artifact.definition_version or 0) != int(definition.version or 0):
            return False
        expected_config = self._json_comparable(mask_value(config, str_detect=True))
        actual_config = self._json_comparable(artifact.configuration or {})
        if expected_config != actual_config:
            return False
        expected_inputs = self._current_input_artifact_ids(project, instance.instance_id)
        if expected_inputs is None:
            return False
        return list(artifact.input_artifact_ids or []) == list(expected_inputs)

    def _node_requires_execution(
        self,
        project: ProjectGraph,
        instance_id: str,
        relevant_nodes: set[str],
    ) -> bool:
        """Return ``True`` when a reusable local output cannot be trusted.

        A valid PINNED edge is intentionally ignored: the consumer asked for a
        concrete historical artifact, so a later change in the source block
        must not force recalculation across that edge.  LATEST artifacts are
        reusable only when their definition version, effective configuration
        and exact input artifact identities still match the current graph.
        """

        instance = project.instances[instance_id]
        if self._requires_fresh_interactive_submission(instance):
            # A READY response collector cannot be reused for a workflow that
            # explicitly asks for a new person's input on every requested run.
            # Keeping it in the prerequisite plan makes the runtime reach the
            # human-input gate before Matching/Report is evaluated.
            return True
        dirty = instance.status in {
            RuntimeStatus.PENDING,
            RuntimeStatus.STALE,
            RuntimeStatus.DRAFT,
            RuntimeStatus.BLOCKED,
            RuntimeStatus.FAILED,
            RuntimeStatus.RUNNING,
            RuntimeStatus.WAITING,
        }
        if dirty:
            return True
        outgoing = [
            connection
            for connection in project.connections
            if not connection.source_project_id
            and connection.source_instance_id == instance_id
            and connection.target_instance_id in relevant_nodes
        ]
        if not outgoing:
            return False
        for connection in outgoing:
            if connection.version_mode == VersionMode.PINNED and connection.pinned_artifact_id:
                artifact = self.artifacts.get(project.project_id, str(connection.pinned_artifact_id))
                if self._artifact_payload_exists(artifact):
                    continue
                # The missing pinned artifact is reported as a blocker by the
                # ancestor walk; a new execution cannot replace its identity.
                continue
            artifact = self.artifacts.latest_for_port(
                project.project_id,
                connection.source_instance_id,
                connection.source_port,
            )
            if not self._artifact_matches_current_instance(project, instance, artifact):
                return True
        return False

    def _requires_fresh_interactive_submission(self, instance: Any) -> bool:
        """Return whether an instance must ask for an unprocessed response.

        This is intentionally a planning concern, not a special project type.
        It is derived from the reusable response-collector definition and the
        instance override, so any generic ProjectGraph can opt into the same
        human-in-the-loop behaviour.
        """

        try:
            definition = self._resolve_definition(instance)
        except Exception:
            return False
        if definition.implementation != "response_collector":
            return False
        config = _deep_merge(definition.default_config, instance.local_overrides)
        return bool(config.get("wait_for_submitted_responses", True)) and bool(
            config.get("require_new_submission", False)
        )

    def _latest_upstream_will_run(
        self,
        project: ProjectGraph,
        instance_id: str,
        execution_set: set[str],
    ) -> bool:
        """Check whether a scheduled predecessor changes this node's input."""

        for connection in project.connections:
            if connection.source_project_id or connection.target_instance_id != instance_id:
                continue
            if connection.source_instance_id not in execution_set:
                continue
            if connection.version_mode == VersionMode.PINNED and connection.pinned_artifact_id:
                artifact = self.artifacts.get(project.project_id, str(connection.pinned_artifact_id))
                if self._artifact_payload_exists(artifact):
                    continue
            return True
        return False

    def _external_dependency_blocker(self, connection: Any) -> str | None:
        source_project_id = str(connection.source_project_id or "")
        source_project = self.projects.get(source_project_id)
        if source_project is None:
            return f"Source project is unavailable: {source_project_id}."

        if connection.version_mode == VersionMode.PINNED:
            artifact = (
                self.artifacts.get(source_project_id, str(connection.pinned_artifact_id))
                if connection.pinned_artifact_id
                else None
            )
            if self._artifact_payload_exists(artifact):
                return None
            return (
                f"Pinned cross-project artifact is unavailable: {source_project.name} / "
                f"{connection.pinned_artifact_id or connection.source_public_output_id}."
            )

        public = source_project.public_outputs.get(str(connection.source_public_output_id or ""))
        artifact = self.artifacts.get(source_project_id, public.artifact_id) if public and public.artifact_id else None
        if self._artifact_payload_exists(artifact):
            return None
        return (
            f"Public output is unavailable in source project '{source_project.name}'. "
            "Run the source project first."
        )

    def _inputs(self, project: ProjectGraph, instance_id: str) -> tuple[dict[str, list[ArtifactValue]], dict[str, list[Artifact]]]:
        values: dict[str, list[ArtifactValue]] = {}
        metadata: dict[str, list[Artifact]] = {}
        for connection in project.connections:
            if connection.target_instance_id != instance_id:
                continue
            if connection.source_project_id:
                source_project_id = connection.source_project_id
                if connection.version_mode == VersionMode.PINNED:
                    artifact = self.artifacts.get(source_project_id, str(connection.pinned_artifact_id))
                else:
                    source_project = self._require_project(source_project_id)
                    public = source_project.public_outputs.get(str(connection.source_public_output_id))
                    artifact = self.artifacts.get(source_project_id, public.artifact_id) if public and public.artifact_id else None
                if artifact is None:
                    raise ValueError(f"Cross-project output is unavailable: {source_project_id}/{connection.source_public_output_id}")
            else:
                if connection.version_mode == VersionMode.PINNED and connection.pinned_artifact_id:
                    artifact = self.artifacts.get(project.project_id, connection.pinned_artifact_id)
                else:
                    artifact = self.artifacts.latest_for_port(project.project_id, connection.source_instance_id, connection.source_port)
                if artifact is None:
                    raise ValueError(
                        f"No artifact for {connection.source_instance_id}.{connection.source_port}; execute the upstream step first."
                    )
            loaded = self.codec.load(artifact)
            if connection.source_project_id:
                source_project = self._require_project(str(connection.source_project_id))
                source_name = source_project.name
                source_id = f"{connection.source_project_id}:{connection.source_public_output_id}"
            else:
                source_instance = project.instances.get(connection.source_instance_id)
                source_name = source_instance.name if source_instance else connection.source_instance_id
                source_id = connection.source_instance_id
            loaded.metadata.update(
                {
                    "connection_source_id": str(source_id),
                    "connection_source_name": str(source_name),
                    "connection_source_instance_id": str(connection.source_instance_id),
                    "connection_source_project_id": str(connection.source_project_id or ""),
                    "connection_source_public_output_id": str(connection.source_public_output_id or ""),
                    "connection_source_port": str(connection.source_port),
                    "connection_target_port": str(connection.target_port),
                    "connection_label": f"{connection.target_port} ← {source_name}.{connection.source_port}",
                }
            )
            values.setdefault(connection.target_port, []).append(loaded)
            metadata.setdefault(connection.target_port, []).append(artifact)
        return values, metadata

    def _persist_output_with_heartbeat(
        self,
        project: ProjectGraph,
        execution: ProjectExecution,
        step: StepExecution,
        instance: BlockInstance,
        definition: BlockDefinition,
        port_name: str,
        value: ArtifactValue,
        input_artifacts: list[Artifact],
        config: dict[str, Any],
        *,
        output_index: int,
        total_outputs: int,
        callback: ProgressCallback | None,
        artifact_version: int | None = None,
    ) -> Artifact:
        """Persist one output while keeping the UI observably alive.

        Grouping creates three outputs (dataset, model and statistics).  On some
        Windows installations a slow filesystem flush or antivirus scan happened
        after the block logic had completed, leaving the last visible progress at
        68% even though the process was still writing.  The payload write now runs
        in a dedicated worker while the main execution thread emits bounded
        heartbeats and cheap execution checkpoints.  No Streamlit call is made
        from the worker thread.
        """

        total_outputs = max(1, int(total_outputs))
        output_index = max(1, min(int(output_index), total_outputs))
        slot_start = 0.70 + 0.20 * ((output_index - 1) / total_outputs)
        slot_end = 0.70 + 0.20 * (output_index / total_outputs)
        step.stage = "saving_output"
        step.current_output_port = str(port_name)
        step.current_output_index = output_index
        step.total_outputs = total_outputs
        step.persistence_elapsed_seconds = 0.0
        step.last_heartbeat_at = utc_now()
        step.progress = slot_start
        step.message = (
            f"Saving output {output_index}/{total_outputs}: {port_name} "
            f"({value.artifact_type})."
        )
        self._save_progress(
            project, execution, callback,
            persist_project=False, durable=False, notify_first=True,
        )

        started = time.perf_counter()
        # Without a callback there is no browser to keep alive, so avoid the
        # thread handoff in CLI/tests and execute directly.
        if callback is None:
            artifact = self._persist_output(
                project, execution, instance, definition, port_name, value,
                input_artifacts, config, artifact_version=artifact_version,
            )
        else:
            worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ankieterm-artifact")
            future = worker.submit(
                self._persist_output,
                project,
                execution,
                instance,
                definition,
                port_name,
                value,
                input_artifacts,
                config,
                artifact_version=artifact_version,
            )
            last_checkpoint = 0.0
            try:
                while True:
                    try:
                        artifact = future.result(timeout=self.artifact_heartbeat_seconds)
                        break
                    except FutureTimeoutError:
                        elapsed = max(0.0, time.perf_counter() - started)
                        # Move only inside the current output's slice and never
                        # claim completion before the worker has returned.
                        approach = min(0.88, 0.18 + elapsed / 45.0)
                        step.progress = slot_start + (slot_end - slot_start) * approach
                        step.persistence_elapsed_seconds = round(elapsed, 3)
                        step.last_heartbeat_at = utc_now()
                        step.message = (
                            f"Saving output {output_index}/{total_outputs}: {port_name} "
                            f"({value.artifact_type}) — {elapsed:.1f}s elapsed; "
                            "the application is still working."
                        )
                        self._notify(execution, project, callback)
                        # Keep a recoverable progress snapshot, but do not fsync
                        # on every heartbeat.
                        if elapsed - last_checkpoint >= 2.0:
                            self.executions.save(execution, durable=False)
                            last_checkpoint = elapsed
            finally:
                worker.shutdown(wait=True, cancel_futures=False)

        elapsed = max(0.0, time.perf_counter() - started)
        step.progress = slot_end
        step.persistence_elapsed_seconds = round(elapsed, 3)
        step.last_heartbeat_at = utc_now()
        step.message = (
            f"Saved output {output_index}/{total_outputs}: {port_name} "
            f"in {elapsed:.2f}s."
        )
        self._save_progress(
            project, execution, callback,
            persist_project=False, durable=False, notify_first=True,
        )
        return artifact

    def _persist_output(
        self,
        project: ProjectGraph,
        execution: ProjectExecution,
        instance: BlockInstance,
        definition: BlockDefinition,
        port_name: str,
        value: ArtifactValue,
        input_artifacts: list[Artifact],
        config: dict[str, Any],
        *,
        artifact_version: int | None = None,
    ) -> Artifact:
        port = definition.output_port(port_name)
        if port is None:
            raise ValueError(f"Executor returned undeclared output port: {port_name}")
        if not artifact_type_compatible(value.artifact_type, port.accepted_types()):
            raise ValueError(f"Executor returned {value.artifact_type} for output {port_name}:{port.artifact_type}")
        artifact_id = new_id("artifact")
        persistence_started = time.perf_counter()
        path, mime_type, fingerprint, metadata = self.codec.save_payload(project.project_id, artifact_id, value)
        payload_path = self.projects.project_dir(project.project_id) / path
        metadata.update(
            {
                "persistence_seconds": _seconds(persistence_started),
                "payload_bytes": payload_path.stat().st_size if payload_path.is_file() else None,
            }
        )
        public = port_name in instance.public_output_ports or any(
            output.instance_id == instance.instance_id and output.port == port_name
            for output in project.public_outputs.values()
        )
        record_count = value.record_count
        columns = value.columns
        schema: dict[str, Any] = {}
        if isinstance(value.data, pd.DataFrame):
            schema = {str(column): str(dtype) for column, dtype in value.data.dtypes.items()}
        artifact = Artifact(
            artifact_id=artifact_id,
            artifact_type=port.artifact_type,
            project_id=project.project_id,
            instance_id=instance.instance_id,
            definition_id=definition.definition_id,
            definition_version=definition.version,
            execution_id=execution.execution_id,
            output_port=port_name,
            artifact_version=(
                int(artifact_version)
                if artifact_version is not None
                else self.artifacts.next_version(project.project_id, instance.instance_id, port_name)
            ),
            visibility=ArtifactVisibility.PUBLIC if public else ArtifactVisibility.PROJECT,
            name=value.name or f"{instance.name} — {port_name}",
            path=path,
            mime_type=mime_type,
            fingerprint=fingerprint,
            input_artifact_ids=[artifact.artifact_id for artifact in input_artifacts],
            configuration=_json_safe(mask_value(config, str_detect=True)),
            record_count=record_count,
            columns=columns,
            data_schema=schema,
            metadata={
                **_json_safe(metadata),
                "lineage": {
                    "project_id": project.project_id,
                    "instance_id": instance.instance_id,
                    "definition_id": definition.definition_id,
                    "definition_version": definition.version,
                    "execution_id": execution.execution_id,
                    "input_artifact_ids": [artifact.artifact_id for artifact in input_artifacts],
                },
            },
        )
        return self.artifacts.save(artifact)

    @staticmethod
    def _validate_outputs(definition: BlockDefinition, outputs: Mapping[str, ArtifactValue]) -> None:
        declared = {port.name: port for port in definition.output_ports}
        unknown = set(outputs) - set(declared)
        if unknown:
            raise ValueError(f"Executor produced undeclared output ports: {', '.join(sorted(unknown))}")
        missing = [port.name for port in definition.output_ports if port.required and port.name not in outputs]
        if missing:
            raise ValueError(f"Executor did not produce required outputs: {', '.join(missing)}")

    def _update_public_outputs(self, project: ProjectGraph, artifacts: Iterable[Artifact]) -> None:
        """Advance only LATEST public outputs to newly materialized artifacts.

        A PINNED public output is a release contract: it must continue to point
        at the exact artifact chosen by the publisher even after the source
        block is executed again.  Earlier builds updated every public output
        here, silently breaking PINNED publication semantics.
        """

        by_port = {(artifact.instance_id, artifact.output_port): artifact for artifact in artifacts}
        for output in project.public_outputs.values():
            if output.version_mode != VersionMode.LATEST:
                continue
            artifact = by_port.get((output.instance_id, output.port))
            if artifact:
                output.artifact_id = artifact.artifact_id
                output.artifact_version = artifact.artifact_version
                output.modified_at = utc_now()

    def _mark_latest_consumers_stale(self, source_project_id: str) -> None:
        """Propagate a changed public artifact only to LATEST consumers.

        Runtime status is not business graph structure, so the consumer graph
        revision remains unchanged. PINNED consumers continue to point at their
        concrete artifact and are intentionally left READY.
        """

        for consumer in self.projects.list_projects(include_archived=False):
            targets = {
                connection.target_instance_id
                for connection in consumer.connections
                if connection.source_project_id == source_project_id
                and connection.version_mode == VersionMode.LATEST
            }
            if not targets:
                continue
            expected_revision = consumer.graph_revision
            stale_nodes = set(targets)
            for target in list(targets):
                stale_nodes.update(self._descendants(consumer, target))
            for instance_id in stale_nodes:
                instance = consumer.instances.get(instance_id)
                if instance and not instance.disabled:
                    instance.status = RuntimeStatus.STALE
            for connection in consumer.connections:
                if connection.source_project_id == source_project_id and connection.version_mode == VersionMode.LATEST:
                    connection.status = RuntimeStatus.STALE
            consumer.status = RuntimeStatus.STALE
            self.projects.save(consumer, expected_revision=expected_revision, increment_revision=False)

    @staticmethod
    def _aggregate_project_status(project: ProjectGraph) -> RuntimeStatus:
        """Derive project health from every active instance after a partial run.

        A successful selected-step execution must not make the whole project
        READY while an unrelated branch is still PENDING, STALE, BLOCKED or
        FAILED.  Execution status describes the request; project status
        describes the complete graph.
        """

        statuses = {
            instance.status
            for instance in project.instances.values()
            if instance.status not in {RuntimeStatus.DISABLED, RuntimeStatus.ARCHIVED}
        }
        if not statuses:
            return RuntimeStatus.READY
        for status in (
            RuntimeStatus.FAILED,
            RuntimeStatus.BLOCKED,
            RuntimeStatus.WAITING,
            RuntimeStatus.RUNNING,
            RuntimeStatus.STALE,
            RuntimeStatus.PENDING,
            RuntimeStatus.DRAFT,
        ):
            if status in statuses:
                return status
        return RuntimeStatus.READY

    def _final_artifacts(self, project: ProjectGraph, execution: ProjectExecution) -> list[str]:
        plan = set(execution.plan)
        outgoing = {
            connection.source_instance_id
            for connection in project.connections
            if not connection.source_project_id
            and connection.source_instance_id in plan
            and connection.target_instance_id in plan
        }
        sinks = [node for node in execution.plan if node not in outgoing]
        result: list[str] = []
        for node in sinks:
            result.extend(execution.steps[node].output_artifact_ids)
        return result

    def _write_step_log(self, project: ProjectGraph, execution: ProjectExecution, step: StepExecution, text: str) -> None:
        path = self.projects.project_dir(project.project_id) / "runs" / f"{safe_slug(execution.execution_id)}_{safe_slug(step.instance_id)}.log"
        path.write_text(text, encoding="utf-8")
        step.log_path = str(path.relative_to(self.projects.project_dir(project.project_id)))

    def _resolve_definition(self, instance: BlockInstance) -> BlockDefinition:
        if instance.version_mode == VersionMode.PINNED:
            definition = self.library.get(instance.definition_id, version=instance.definition_version)
        else:
            definition = self.library.get(instance.definition_id)
        if definition is None:
            raise KeyError(f"Definition is unavailable: {instance.definition_id}")
        return definition

    def _save_progress(
        self,
        project: ProjectGraph,
        execution: ProjectExecution,
        callback: ProgressCallback | None,
        *,
        persist_project: bool = True,
        durable: bool = True,
        notify_first: bool = False,
    ) -> None:
        """Checkpoint execution progress without overloading the project store.

        Runtime percentages are high-frequency UI state.  The project document
        changes only at meaningful status transitions, whereas the execution
        document may be written cheaply between them.  ``notify_first`` ensures
        the user sees the next persistence stage before a slow Windows file or
        antivirus operation begins.
        """

        if notify_first:
            self._notify(execution, project, callback)
        if persist_project:
            self._save_runtime_project(project, execution.project_revision)
        self.executions.save(execution, durable=durable)
        if not notify_first:
            self._notify(execution, project, callback)

    def _save_runtime_project(self, project: ProjectGraph, expected_revision: int) -> None:
        current = self._require_project(project.project_id)
        if current.graph_revision != expected_revision:
            raise RuntimeError(
                f"Project graph changed during execution: run revision {expected_revision}, current {current.graph_revision}."
            )
        # Merge runtime-only fields onto the latest object. This preserves any
        # non-structural metadata written by another status/event callback.
        current.status = project.status
        current.final_artifact_ids = list(project.final_artifact_ids)
        current.execution_history = list(dict.fromkeys(project.execution_history))
        for instance_id, instance in project.instances.items():
            if instance_id in current.instances:
                current.instances[instance_id].status = instance.status
                current.instances[instance_id].resolved_version = instance.resolved_version
        for output_id, output in project.public_outputs.items():
            if output_id in current.public_outputs:
                current.public_outputs[output_id].artifact_id = output.artifact_id
                current.public_outputs[output_id].artifact_version = output.artifact_version
                current.public_outputs[output_id].modified_at = output.modified_at
        saved = self.projects.save(current, expected_revision=expected_revision, increment_revision=False)
        project.status = saved.status

    def _assert_revision(self, project_id: str, expected: int) -> None:
        current = self._require_project(project_id)
        if current.graph_revision != expected:
            raise RuntimeError(f"The project was edited during execution (expected r{expected}, got r{current.graph_revision}).")

    @staticmethod
    def _local_predecessors(project: ProjectGraph, node: str) -> set[str]:
        return {
            connection.source_instance_id
            for connection in project.connections
            if not connection.source_project_id and connection.target_instance_id == node
        }

    @staticmethod
    def _descendants(project: ProjectGraph, node: str) -> set[str]:
        adjacency: dict[str, set[str]] = {}
        for connection in project.connections:
            if not connection.source_project_id:
                adjacency.setdefault(connection.source_instance_id, set()).add(connection.target_instance_id)
        result: set[str] = set()
        stack = list(adjacency.get(node, set()))
        while stack:
            current = stack.pop()
            if current in result:
                continue
            result.add(current)
            stack.extend(adjacency.get(current, set()))
        return result

    def _require_project(self, project_id: str) -> ProjectGraph:
        project = self.projects.get(project_id)
        if project is None:
            raise KeyError(f"Unknown project: {project_id}")
        return project

    @staticmethod
    def _notify(execution: ProjectExecution, project: ProjectGraph, callback: ProgressCallback | None) -> None:
        """Deliver a best-effort UI progress update.

        Project execution is business logic; a Streamlit placeholder is only a
        presentation channel.  Browser reloads, expired ScriptRun contexts and
        custom-component reruns can raise while the run is otherwise healthy.
        Such a UI failure must not abort the remaining topological plan.  After
        the first callback failure we persist a concise diagnostic and disable
        further callbacks for this execution.
        """

        if callback is None or execution.progress_callback_disabled:
            return
        try:
            callback(execution.model_copy(deep=True), project.model_copy(deep=True))
        except (KeyboardInterrupt, SystemExit, GeneratorExit):
            raise
        except BaseException as exc:  # Streamlit control/context exceptions are not always Exception subclasses.
            execution.progress_callback_disabled = True
            execution.progress_callback_error = f"{exc.__class__.__name__}: {exc}"[:2000]

    @staticmethod
    def _set_step_status(
        project: ProjectGraph,
        instance: BlockInstance,
        step: StepExecution,
        level: str,
        message: str,
        **extra: Any,
    ) -> None:
        set_object_status(
            object_type="block_instance",
            object_id=instance.instance_id,
            level=level,
            message=message,
            source="ankieterm_blocks.runtime",
            tag="project-execution",
            extra={"project_id": project.project_id, "status": str(step.status), "progress": step.progress, **extra},
        )
        emit(
            "block.execution.status",
            message=message,
            level=level,
            source="ankieterm_blocks.runtime",
            object_type="block_instance",
            object_id=instance.instance_id,
            tag="project-execution",
            payload={"project_id": project.project_id, "status": str(step.status), "progress": step.progress, **extra},
        )

    @staticmethod
    def _telemetry_project(execution: ProjectExecution, level: str, message: str, payload: Mapping[str, Any]) -> None:
        set_object_status(
            object_type="project_execution",
            object_id=execution.execution_id,
            level=level,
            message=message,
            source="ankieterm_blocks.runtime",
            tag="project-execution",
            extra={"project_id": execution.project_id, "status": str(execution.status), **dict(payload)},
        )
        emit(
            "project.execution.status",
            message=message,
            level=level,
            source="ankieterm_blocks.runtime",
            object_type="project_execution",
            object_id=execution.execution_id,
            tag="project-execution",
            payload={"project_id": execution.project_id, "status": str(execution.status), **dict(payload)},
        )


__all__ = ["ArtifactCodec", "ExecutionPlanPreview", "ProgressCallback", "ProjectRuntime"]
