from __future__ import annotations

import shutil
from pathlib import Path

from ankieterm_blocks.models import ExecutionMode, RuntimeStatus
from ankieterm_blocks.runtime import ArtifactCodec, ProjectRuntime
from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS, install_samples
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)
from ankieterm_blocks.testing import submit_sample_form_response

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
    return library, projects, artifacts, executions, runtime


def test_configured_fixture_cannot_bypass_live_client_form(tmp_path: Path) -> None:
    _library, projects, artifacts, _executions, runtime = _platform(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["client_matching_form"]
    project = projects.get(project_id)
    assert project is not None
    collector = project.instances["cm_collect"]
    collector.local_overrides.update(
        {
            "collection_mode": "submitted_preferred",
            "responses": [
                {
                    "response_id": "configured-fixture",
                    "answers": {
                        "age": "35-44",
                        "edu_level": "Wyższe",
                        "fav_animals": "Psy",
                        "fav_place": "W górach",
                    },
                }
            ],
            "wait_for_submitted_responses": True,
            "minimum_submitted_responses": 1,
            "require_new_submission": True,
            "use_latest_submitted_response_only": True,
        }
    )
    projects.save(project, expected_revision=project.graph_revision)

    execution = runtime.run(
        project_id,
        mode=ExecutionMode.SINGLE_NODE,
        from_instance_id="cm_match",
    )

    assert execution.status == RuntimeStatus.WAITING
    assert execution.waiting_instance_id == "cm_collect"
    assert execution.waiting_details["submitted_response_count"] == 0
    assert execution.waiting_details["eligible_submitted_response_count"] == 0
    assert artifacts.latest_for_port(project_id, "cm_collect", "responses") is None
    assert artifacts.latest_for_port(project_id, "cm_match", "matching") is None


def test_selected_matching_block_publishes_form_then_resumes_exact_scope(tmp_path: Path) -> None:
    _library, projects, artifacts, executions, runtime = _platform(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["client_matching_form"]

    initial = runtime.run(
        project_id,
        mode=ExecutionMode.SINGLE_NODE,
        from_instance_id="cm_match",
    )

    assert initial.status == RuntimeStatus.WAITING
    assert initial.mode == ExecutionMode.SINGLE_NODE
    assert initial.requested_from_instance_id == "cm_match"
    assert initial.waiting_instance_id == "cm_collect"
    assert initial.waiting_details["remaining_plan"] == ["cm_collect", "cm_adapter", "cm_match"]
    publication_before = artifacts.latest_for_port(project_id, "cm_publish", "publication")
    assert publication_before is not None
    assert artifacts.latest_for_port(project_id, "cm_match", "matching") is None

    response, publication, collectors = submit_sample_form_response(
        projects,
        artifacts,
        project_id,
        respondent_id="CLIENT-001",
    )
    assert collectors == ["cm_collect"]
    assert publication["publication_id"] == initial.waiting_details["publication_id"]

    resumed = runtime.resume_waiting(project_id, execution_id=initial.execution_id)

    assert resumed.status == RuntimeStatus.READY, resumed.error
    assert resumed.resumed_from_execution_id == initial.execution_id
    assert resumed.mode == ExecutionMode.SINGLE_NODE
    assert resumed.requested_from_instance_id == "cm_match"
    assert resumed.plan == ["cm_collect", "cm_adapter", "cm_match"]
    publication_after = artifacts.latest_for_port(project_id, "cm_publish", "publication")
    assert publication_after is not None
    assert publication_after.artifact_id == publication_before.artifact_id
    assert artifacts.latest_for_port(project_id, "cm_match", "matching") is not None
    assert artifacts.latest_for_port(project_id, "cm_chart", "chart") is None
    assert artifacts.latest_for_port(project_id, "cm_report", "report") is None

    responses_artifact = artifacts.latest_for_port(project_id, "cm_collect", "responses")
    assert responses_artifact is not None
    responses = ArtifactCodec(artifacts).load(responses_artifact)
    assert responses.metadata["selected_response_ids"] == [response.response_id]
    assert len(responses.data) == 1
    assert responses.data[0]["response_id"] == response.response_id

    stored_initial = executions.get(project_id, initial.execution_id)
    assert stored_initial is not None
    assert stored_initial.waiting_details["resumed_by_execution_id"] == resumed.execution_id
    assert runtime.latest_waiting_execution(project_id) is None


def test_next_client_matching_request_requires_a_fresh_form_response(tmp_path: Path) -> None:
    _library, projects, artifacts, _executions, runtime = _platform(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["client_matching_form"]

    first_wait = runtime.run(
        project_id,
        mode=ExecutionMode.SINGLE_NODE,
        from_instance_id="cm_match",
    )
    first_response, publication, _collectors = submit_sample_form_response(
        projects,
        artifacts,
        project_id,
        respondent_id="CLIENT-001",
    )
    first_ready = runtime.resume_waiting(project_id, execution_id=first_wait.execution_id)
    assert first_ready.status == RuntimeStatus.READY
    first_matching = artifacts.latest_for_port(project_id, "cm_match", "matching")
    assert first_matching is not None
    publication_artifact = artifacts.latest_for_port(project_id, "cm_publish", "publication")
    assert publication_artifact is not None

    # Even though every upstream block is READY and one historical response is
    # present, a new request for a person's matching must include the collector
    # and stop for a response not processed before.
    second_wait = runtime.run(
        project_id,
        mode=ExecutionMode.SINGLE_NODE,
        from_instance_id="cm_match",
    )
    assert second_wait.status == RuntimeStatus.WAITING
    assert second_wait.plan == ["cm_collect", "cm_adapter", "cm_match"]
    assert second_wait.waiting_details["require_new_submission"] is True
    assert second_wait.waiting_details["submitted_response_count"] == 1
    assert second_wait.waiting_details["new_submitted_response_count"] == 0
    assert second_wait.waiting_details["publication_id"] == publication["publication_id"]
    assert artifacts.latest_for_port(project_id, "cm_publish", "publication").artifact_id == publication_artifact.artifact_id
    assert artifacts.latest_for_port(project_id, "cm_match", "matching").artifact_id == first_matching.artifact_id

    second_response, _publication, _collectors = submit_sample_form_response(
        projects,
        artifacts,
        project_id,
        respondent_id="CLIENT-002",
    )
    assert second_response.response_id != first_response.response_id
    second_ready = runtime.resume_waiting(project_id, execution_id=second_wait.execution_id)
    assert second_ready.status == RuntimeStatus.READY, second_ready.error

    responses_artifact = artifacts.latest_for_port(project_id, "cm_collect", "responses")
    assert responses_artifact is not None
    responses = ArtifactCodec(artifacts).load(responses_artifact)
    assert responses.metadata["selected_response_ids"] == [second_response.response_id]
    assert len(responses.data) == 1
    assert responses.data[0]["response_id"] == second_response.response_id
    second_matching = artifacts.latest_for_port(project_id, "cm_match", "matching")
    assert second_matching is not None
    assert second_matching.artifact_id != first_matching.artifact_id


def test_project_ui_resumes_saved_form_continuation_and_uses_new_gate_fields() -> None:
    panel = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")

    assert "def _resume_or_process_collector" in panel
    assert "self.runtime.latest_waiting_execution" in panel
    assert "self.runtime.resume_waiting" in panel
    assert 'get("minimum_submitted_responses")' in panel
    assert 'get("eligible_submitted_response_count")' in panel
    assert "remaining blocks can resume automatically" in panel
