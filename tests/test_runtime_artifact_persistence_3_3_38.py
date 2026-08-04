from __future__ import annotations

import shutil
import time
from pathlib import Path

from ankieterm_blocks.models import ExecutionMode, RuntimeStatus, StepExecution
from ankieterm_blocks.runtime import ProjectRuntime
from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS, install_samples
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)

ROOT = Path(__file__).resolve().parents[1]


def _platform(tmp_path: Path):
    shutil.copytree(
        ROOT / "examples" / "block_platform" / "data",
        tmp_path / "examples" / "block_platform" / "data",
        dirs_exist_ok=True,
    )
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    install_samples(library, projects)
    artifacts = ArtifactRepository(projects)
    executions = ExecutionRepository(projects)
    runtime = ProjectRuntime(library, projects, artifacts, executions)
    runtime.artifact_heartbeat_seconds = 0.05
    return paths, library, projects, artifacts, executions, runtime



def _disable_report_pdf_for_timing_test(library, projects, project_id: str) -> None:
    """Keep timing/locking tests focused on runtime semantics, not browser PDF latency."""

    project = projects.get(project_id)
    assert project is not None
    changed = False
    for instance in project.instances.values():
        definition = (
            library.get(instance.definition_id, version=instance.definition_version)
            or library.get(instance.definition_id)
        )
        if definition is None or definition.implementation != "report":
            continue
        instance.local_overrides = {
            **dict(instance.local_overrides or {}),
            "generate_pdf": False,
            "generate_narrative_on_run": False,
            "auto_visualizations": False,
        }
        changed = True
    assert changed, "The sample project must contain a Report block."
    projects.save(
        project,
        expected_revision=project.graph_revision,
        increment_revision=False,
    )

def test_step_execution_accepts_legacy_payload_without_persistence_fields() -> None:
    step = StepExecution.model_validate({"instance_id": "legacy", "progress": 0.68})
    assert step.stage == ""
    assert step.total_outputs == 0
    assert step.persistence_elapsed_seconds == 0.0


def test_slow_grouping_artifact_save_emits_heartbeat_and_completes(tmp_path: Path, monkeypatch) -> None:
    _paths, _library, _projects, artifacts, _executions, runtime = _platform(tmp_path)
    original = runtime._persist_output

    def slow_persist(*args, **kwargs):
        instance = args[2]
        port_name = args[4]
        if instance.instance_id == "cl_group" and port_name == "grouped_dataset":
            time.sleep(0.35)
        return original(*args, **kwargs)

    monkeypatch.setattr(runtime, "_persist_output", slow_persist)
    observed: list[tuple[float, str, str]] = []

    def update(execution, _project) -> None:
        step = execution.steps.get("cl_group")
        if step and step.message:
            observed.append((float(step.progress), str(step.stage), str(step.message)))

    execution = runtime.run(
        SAMPLE_PROJECT_IDS["clustering"],
        mode=ExecutionMode.ALL,
        on_update=update,
    )

    assert execution.status == RuntimeStatus.READY, execution.error
    assert any(stage == "saving_output" and "still working" in message for _progress, stage, message in observed)
    assert any(progress > 0.70 and "elapsed" in message for progress, _stage, message in observed)
    assert execution.steps["cl_group"].stage == "complete"
    assert execution.steps["cl_group"].persistence_elapsed_seconds >= 0.0
    grouped = [
        artifact
        for artifact in artifacts.list(SAMPLE_PROJECT_IDS["clustering"])
        if artifact.instance_id == "cl_group"
    ]
    assert len(grouped) == 3
    assert all(artifact.metadata.get("payload_bytes") for artifact in grouped)
    assert all("persistence_seconds" in artifact.metadata for artifact in grouped)


def test_artifact_payloads_are_atomically_finalised_without_temp_files(tmp_path: Path) -> None:
    paths, _library, projects, _artifacts, _executions, runtime = _platform(tmp_path)
    execution = runtime.run(SAMPLE_PROJECT_IDS["clustering"], mode=ExecutionMode.ALL)
    assert execution.status == RuntimeStatus.READY
    payload_dir = projects.project_dir(SAMPLE_PROJECT_IDS["clustering"]) / "artifacts" / "payloads"
    assert payload_dir.is_dir()
    assert not list(payload_dir.glob("*.tmp"))
    assert not list(payload_dir.glob(".*.tmp"))
    assert any(payload_dir.glob("*.csv"))
    assert any(payload_dir.glob("*.json"))


def test_concurrent_duplicate_project_run_is_rejected_without_waiting(tmp_path: Path, monkeypatch) -> None:
    import threading

    _paths, library, projects, artifacts, executions, runtime = _platform(tmp_path)
    _disable_report_pdf_for_timing_test(library, projects, SAMPLE_PROJECT_IDS["clustering"])
    second_runtime = ProjectRuntime(library, projects, artifacts, executions)
    original = runtime.registry.execute
    entered = threading.Event()
    release = threading.Event()

    def slow_execute(ctx):
        if ctx.instance.instance_id == "cl_group":
            entered.set()
            assert release.wait(timeout=5)
        return original(ctx)

    monkeypatch.setattr(runtime.registry, "execute", slow_execute)
    holder: dict[str, object] = {}

    def first_run() -> None:
        holder["execution"] = runtime.run(
            SAMPLE_PROJECT_IDS["clustering"], mode=ExecutionMode.ALL
        )

    thread = threading.Thread(target=first_run)
    thread.start()
    assert entered.wait(timeout=5)
    started = time.perf_counter()
    duplicate = second_runtime.run(
        SAMPLE_PROJECT_IDS["clustering"], mode=ExecutionMode.ALL
    )
    elapsed = time.perf_counter() - started
    assert duplicate.status == RuntimeStatus.BLOCKED
    assert "already active" in duplicate.error
    assert elapsed < 1.0
    release.set()
    thread.join(timeout=60)
    assert not thread.is_alive()
    assert holder["execution"].status == RuntimeStatus.READY
