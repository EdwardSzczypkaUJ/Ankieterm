from __future__ import annotations

import json
import shutil
from pathlib import Path

from ankieterm_blocks.models import (
    ExecutionMode,
    ProjectExecution,
    RuntimeStatus,
    StepExecution,
)
from ankieterm_blocks.project_management import ProjectManager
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


def test_ankieter_stops_at_live_form_before_downstream_blocks(tmp_path: Path) -> None:
    _library, projects, artifacts, _executions, runtime = _platform(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["ankieter"]

    execution = runtime.run(project_id, mode=ExecutionMode.ALL)

    assert execution.status == RuntimeStatus.WAITING
    assert execution.waiting_instance_id == "ank_collect"
    assert execution.waiting_details["code"] == "FORM_RESPONSE_REQUIRED"
    assert execution.final_artifact_ids == []
    assert artifacts.latest_for_port(project_id, "ank_publish", "publication") is not None
    assert artifacts.latest_for_port(project_id, "ank_collect", "responses") is None
    assert artifacts.latest_for_port(project_id, "ank_adapter", "dataset") is None
    assert artifacts.latest_for_port(project_id, "ank_assessment", "assessment") is None
    assert artifacts.latest_for_port(project_id, "ank_report", "report") is None

    project = projects.get(project_id)
    assert project is not None
    assert project.status == RuntimeStatus.WAITING
    assert project.final_artifact_ids == []
    assert project.instances["ank_collect"].status == RuntimeStatus.WAITING
    for instance_id in ("ank_adapter", "ank_assessment", "ank_columns", "ank_values", "ank_filter", "ank_chart", "ank_report"):
        assert project.instances[instance_id].status == RuntimeStatus.PENDING


def test_client_matching_project_stops_for_live_client_profile(tmp_path: Path) -> None:
    _library, projects, artifacts, _executions, runtime = _platform(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["client_matching_form"]

    initial = runtime.run(project_id, mode=ExecutionMode.ALL)

    assert initial.status == RuntimeStatus.WAITING
    assert initial.waiting_instance_id == "cm_collect"
    assert initial.waiting_details["code"] == "FORM_RESPONSE_REQUIRED"
    assert artifacts.latest_for_port(project_id, "cm_publish", "publication") is not None
    assert artifacts.latest_for_port(project_id, "cm_collect", "responses") is None
    assert artifacts.latest_for_port(project_id, "cm_match", "matching") is None
    assert artifacts.latest_for_port(project_id, "cm_report", "report") is None

    response, _publication, collectors = submit_sample_form_response(
        projects,
        artifacts,
        project_id,
        respondent_id="CLIENT-001",
    )
    assert response.response_id
    assert collectors == ["cm_collect"]
    resumed = runtime.resume_waiting(project_id, execution_id=initial.execution_id)

    assert resumed.status == RuntimeStatus.READY, resumed.error
    assert resumed.resumed_from_execution_id == initial.execution_id
    assert artifacts.latest_for_port(project_id, "cm_match", "matching") is not None
    assert artifacts.latest_for_port(project_id, "cm_report", "report") is not None


def test_form_submission_resumes_flow_and_creates_preliminary_assessment(tmp_path: Path) -> None:
    _library, projects, artifacts, _executions, runtime = _platform(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["ankieter"]
    initial = runtime.run(project_id, mode=ExecutionMode.ALL)
    assert initial.status == RuntimeStatus.WAITING

    response, _publication, collectors = submit_sample_form_response(
        projects,
        artifacts,
        project_id,
        respondent_id="R-001",
    )
    assert collectors == ["ank_collect"]
    resumed = runtime.resume_waiting(project_id, execution_id=initial.execution_id)

    assert resumed.status == RuntimeStatus.READY, resumed.error
    assert resumed.resumed_from_execution_id == initial.execution_id
    project = projects.get(project_id)
    assert project is not None
    assert project.status == RuntimeStatus.READY
    assert project.final_artifact_ids

    assessment_artifact = artifacts.latest_for_port(project_id, "ank_assessment", "assessment")
    assert assessment_artifact is not None
    payload = ArtifactCodec(artifacts).load(assessment_artifact).data
    assert payload["assessment_type"] == "PRELIMINARY"
    assert payload["human_review_required"] is True
    assert payload["assessment_count"] == 1
    latest = payload["latest"]
    assert latest["subject_id"] == response.response_id
    assert latest["review_required"] is True
    assert latest["preliminary_feedback"]
    assert payload["disclaimer"] in latest["preliminary_feedback"]
    assert artifacts.latest_for_port(project_id, "ank_report", "report") is not None


def test_attention_badge_is_instance_specific_and_explains_the_problem(tmp_path: Path) -> None:
    library, projects, artifacts, executions, _runtime = _platform(tmp_path)
    manager = ProjectManager(library, projects, artifacts, executions)
    project_id = SAMPLE_PROJECT_IDS["crm_join"]
    project = projects.get(project_id)
    assert project is not None

    # Simulate a concrete failure in the CRM filter while leaving the CRM
    # source itself healthy.  The project-wide FAILED state must not leak to
    # every reusable definition used by the project.
    project.instances["crm_filter"].status = RuntimeStatus.FAILED
    project.status = RuntimeStatus.FAILED
    projects.save(project, expected_revision=project.graph_revision, increment_revision=False)
    executions.save(
        ProjectExecution(
            project_id=project_id,
            project_revision=project.graph_revision,
            mode=ExecutionMode.SINGLE_NODE,
            status=RuntimeStatus.FAILED,
            plan=["crm_filter"],
            steps={
                "crm_filter": StepExecution(
                    instance_id="crm_filter",
                    status=RuntimeStatus.FAILED,
                    error="ValueError: required column 'active' is missing",
                    message="Step execution failed.",
                )
            },
            error="Failed steps: crm_filter",
        )
    )

    source_usage = manager.definition_usage_diagnostics("def_data_source_crm")
    assert source_usage
    assert all(not item.attention_required for item in source_usage)
    assert all(item.reason for item in source_usage)

    filter_usage = manager.definition_usage_diagnostics("def_filter_active_customers")
    failed = next(item for item in filter_usage if item.instance_id == "crm_filter")
    assert failed.attention_required is True
    assert "active" in failed.reason
    assert failed.action
    health = manager.health(projects.get(project_id))
    assert any("active" in reason and "Recommended action" in reason for reason in health.reasons)


def test_run_route_places_published_form_before_execution_controls() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    run_start = source.index('if self.mode == "run":')
    run_end = source.index("# In the project workspace", run_start)
    run_route = source[run_start:run_end]
    assert run_route.index("self._render_published_forms(current_project)") < run_route.index(
        "self._render_run_controls"
    )
    assert "Execution graph (read-only)" in run_route
    assert "_render_palette" not in run_route
    assert "_render_inspector" not in run_route


def test_preliminary_assessment_category_is_available_in_every_layout() -> None:
    for filename in ("admin.json", "customer.json", "customer_restricted.json"):
        payload = json.loads((ROOT / "config" / "layouts" / filename).read_text(encoding="utf-8"))
        library = next(item for item in payload["menu"] if item["key"] == "block-library")
        keys = [child["key"] for child in library["children"]]
        assert "blocks.assessments" in keys
