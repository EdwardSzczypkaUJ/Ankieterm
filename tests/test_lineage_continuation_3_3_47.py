from __future__ import annotations

import shutil
from pathlib import Path

from ankieterm_blocks.models import ExecutionMode, RuntimeStatus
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
    return paths, library, projects, artifacts, executions, runtime


def test_lineage_finalisation_does_not_rewrite_input_artifacts(tmp_path: Path, monkeypatch) -> None:
    _paths, _library, _projects, artifacts, _executions, runtime = _platform(tmp_path)
    original_save = artifacts.save
    rewritten_inputs: list[str] = []

    def guarded_save(artifact):
        # Output artifacts are immutable and have no reverse-usage mutations.
        # The pre-3.3.47 runtime appended to ``usage`` on every consumed input
        # and rewrote its metadata file during the visible lineage stage.
        if artifact.usage:
            rewritten_inputs.append(artifact.artifact_id)
            raise AssertionError("input artifact metadata was rewritten")
        return original_save(artifact)

    monkeypatch.setattr(artifacts, "save", guarded_save)
    execution = runtime.run(SAMPLE_PROJECT_IDS["clustering"], mode=ExecutionMode.ALL)

    assert execution.status == RuntimeStatus.READY, execution.error
    assert rewritten_inputs == []
    assert all(step.stage == "complete" for step in execution.steps.values())


def test_progress_callback_failure_never_aborts_remaining_dag(tmp_path: Path) -> None:
    _paths, _library, projects, _artifacts, _executions, runtime = _platform(tmp_path)
    calls = 0

    def disconnected_callback(_execution, _project) -> None:
        nonlocal calls
        calls += 1
        raise RuntimeError("simulated disconnected Streamlit ScriptRunContext")

    execution = runtime.run(
        SAMPLE_PROJECT_IDS["clustering"],
        mode=ExecutionMode.ALL,
        on_update=disconnected_callback,
    )

    assert calls == 1
    assert execution.progress_callback_disabled is True
    assert "disconnected Streamlit" in execution.progress_callback_error
    assert execution.status == RuntimeStatus.READY, execution.error
    project = projects.get(SAMPLE_PROJECT_IDS["clustering"])
    assert project is not None
    assert project.status == RuntimeStatus.READY
    assert all(
        instance.disabled or instance.status in {RuntimeStatus.READY, RuntimeStatus.DISABLED}
        for instance in project.instances.values()
    )


def test_reverse_lineage_is_derived_from_output_input_ids(tmp_path: Path) -> None:
    _paths, _library, _projects, artifacts, _executions, runtime = _platform(tmp_path)
    execution = runtime.run(SAMPLE_PROJECT_IDS["clustering"], mode=ExecutionMode.ALL)
    assert execution.status == RuntimeStatus.READY

    all_artifacts = artifacts.list(SAMPLE_PROJECT_IDS["clustering"])
    source = next(item for item in all_artifacts if item.output_port == "dataset")
    consumers = artifacts.consumers_of(source.project_id, source.artifact_id)
    assert consumers
    assert all(item["source_artifact_id"] == source.artifact_id for item in consumers)
    assert any(item["project_id"] == SAMPLE_PROJECT_IDS["clustering"] for item in consumers)


def test_interrupted_legacy_lineage_stage_is_recovered_and_downstream_continues(tmp_path: Path) -> None:
    _paths, _library, projects, artifacts, executions, runtime = _platform(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["clustering"]
    completed = runtime.run(project_id, mode=ExecutionMode.ALL)
    assert completed.status == RuntimeStatus.READY

    project = projects.get(project_id)
    assert project is not None
    group_step = completed.steps["cl_group"]
    assert group_step.output_artifact_ids

    # Recreate the exact durable state left by an old Streamlit interruption:
    # output files exist, but the grouping instance/execution still says
    # RUNNING at updating_lineage and downstream nodes never started.
    group_index = completed.plan.index("cl_group")
    project.instances["cl_group"].status = RuntimeStatus.RUNNING
    for instance_id in completed.plan[group_index + 1 :]:
        project.instances[instance_id].status = RuntimeStatus.PENDING
        completed.steps[instance_id].status = RuntimeStatus.PENDING
        completed.steps[instance_id].progress = 0.0
        completed.steps[instance_id].output_artifact_ids = []
    group_step.status = RuntimeStatus.RUNNING
    group_step.progress = 0.93
    group_step.stage = "updating_lineage"
    group_step.message = "Output files are saved; updating lineage and usage metadata."
    group_step.output_artifact_ids = []
    completed.status = RuntimeStatus.RUNNING
    completed.finished_at = None
    completed.error = ""
    project.status = RuntimeStatus.RUNNING
    projects.save(project, expected_revision=project.graph_revision, increment_revision=False)
    executions.save(completed)

    recovered = runtime.recover_interrupted_after_persistence(project_id)
    assert recovered is not None
    assert recovered.status == RuntimeStatus.READY, recovered.error

    repaired_old = executions.get(project_id, completed.execution_id)
    assert repaired_old is not None
    assert repaired_old.status == RuntimeStatus.BLOCKED
    assert repaired_old.steps["cl_group"].status == RuntimeStatus.READY
    assert repaired_old.steps["cl_group"].output_artifact_ids

    final_project = projects.get(project_id)
    assert final_project is not None
    assert final_project.status == RuntimeStatus.READY
    assert all(
        instance.disabled or instance.status in {RuntimeStatus.READY, RuntimeStatus.DISABLED}
        for instance in final_project.instances.values()
    )
