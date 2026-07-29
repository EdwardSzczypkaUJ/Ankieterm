from __future__ import annotations

import shutil
from pathlib import Path

from ankieterm_blocks.form_publication import FormResponseStore, mark_response_pipeline_stale
from ankieterm_blocks.models import Artifact, ExecutionMode, RuntimeStatus
from ankieterm_blocks.runtime import ProjectRuntime
from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS, install_samples
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)
from ankieterm_blocks.testing import sample_form_answers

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


def test_response_bound_to_waiting_execution_is_consumed_after_submit_race(tmp_path: Path) -> None:
    """The exact answer that unblocked a form gate must not be rejected as old.

    A duplicated Streamlit callback or a fast repository refresh can make the
    latest collector artifact mention the just-saved response before the
    continuation starts.  The response's waiting_execution_id is the explicit
    acknowledgement that it belongs to this paused run.
    """

    library, projects, artifacts, _executions, runtime = _platform(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["client_matching"]
    waiting = runtime.run(project_id, mode=ExecutionMode.ALL)
    assert waiting.status == RuntimeStatus.WAITING
    assert waiting.waiting_instance_id == "cm_collect"

    publication = dict(waiting.waiting_details["publication_snapshot"])
    store = FormResponseStore(projects.project_dir(project_id))
    response = store.save(
        publication,
        sample_form_answers(publication),
        respondent_id="CLIENT-001",
        consent=bool((publication.get("schema") or {}).get("consent_text")),
        metadata={
            "source": "published_form",
            "waiting_execution_id": waiting.execution_id,
        },
    )

    project = projects.get(project_id)
    assert project is not None
    collector = project.instances["cm_collect"]
    definition = library.get(
        collector.definition_id,
        version=collector.definition_version,
    )
    assert definition is not None

    # Simulate a racing/duplicated callback: the latest previous artifact
    # already records the response as selected.  Pure new-id detection would
    # now return zero eligible responses and incorrectly WAIT again.
    artifacts.save(
        Artifact(
            artifact_type="responses",
            project_id=project_id,
            instance_id=collector.instance_id,
            definition_id=definition.definition_id,
            definition_version=definition.version,
            execution_id="run_racing_callback",
            output_port="responses",
            artifact_version=99,
            name="Racing collector metadata",
            metadata={"selected_response_ids": [response.response_id]},
        )
    )
    mark_response_pipeline_stale(
        projects,
        library,
        project_id,
        str(publication["publisher_instance_id"]),
    )

    resumed = runtime.resume_waiting(project_id, execution_id=waiting.execution_id)
    assert resumed.status == RuntimeStatus.READY, resumed.error
    assert resumed.waiting_instance_id is None

    collected = artifacts.latest_for_port(project_id, "cm_collect", "responses")
    assert collected is not None
    assert collected.metadata["resume_bound_response_count"] == 1
    assert collected.metadata["resumed_from_execution_id"] == waiting.execution_id
    assert response.response_id in collected.metadata["selected_response_ids"]


def test_resume_waiting_is_idempotent_for_duplicate_submit_callback(tmp_path: Path) -> None:
    _library, projects, artifacts, _executions, runtime = _platform(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["ankieter"]
    waiting = runtime.run(project_id, mode=ExecutionMode.ALL)
    publication = dict(waiting.waiting_details["publication_snapshot"])
    response = FormResponseStore(projects.project_dir(project_id)).save(
        publication,
        sample_form_answers(publication),
        respondent_id="R-001",
        consent=bool((publication.get("schema") or {}).get("consent_text")),
        metadata={
            "source": "published_form",
            "waiting_execution_id": waiting.execution_id,
        },
    )
    assert response.response_id
    mark_response_pipeline_stale(
        projects,
        runtime.library,
        project_id,
        str(publication["publisher_instance_id"]),
    )

    first = runtime.resume_waiting(project_id, execution_id=waiting.execution_id)
    second = runtime.resume_waiting(project_id, execution_id=waiting.execution_id)

    assert first.status == RuntimeStatus.READY
    assert second.execution_id == first.execution_id
    assert second.status == RuntimeStatus.READY
    assert artifacts.latest_for_port(project_id, "ank_collect", "responses") is not None


def test_live_form_submit_forces_fresh_route_render_after_continuation() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    method_start = source.index("    def _render_published_form(")
    method_end = source.index("    def _render_published_forms(", method_start)
    method = source[method_start:method_end]

    assert '"waiting_execution_id": waiting_execution_id' in method
    assert "waiting_execution_id=waiting_execution_id" in method
    assert "rerun_after_submit = True" in method
    assert "self._rerun()" in method
    assert "pre-submit ProjectGraph" in method

    route_start = source.index('        if self.mode == "run":')
    route_end = source.index("        # In the project workspace", route_start)
    route = source[route_start:route_end]
    assert route.count("current_project = self.projects.get(project.project_id) or current_project") >= 1
    assert "self.projection.build(current_project, view, execution)" in route
    assert "self._render_read_only_graph(\n                current_project," in route


def test_duplicate_run_click_reuses_one_open_form_gate(tmp_path: Path) -> None:
    _library, _projects, _artifacts, executions, runtime = _platform(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["ankieter"]

    first = runtime.run(project_id, mode=ExecutionMode.ALL)
    second = runtime.run(project_id, mode=ExecutionMode.ALL)

    assert first.status == RuntimeStatus.WAITING
    assert second.execution_id == first.execution_id
    persisted = executions.get(project_id, first.execution_id)
    assert persisted is not None
    assert persisted.waiting_details["duplicate_request_count"] == 1
    open_waits = [
        item
        for item in executions.list(project_id)
        if runtime._waiting_gate_is_open(item)  # noqa: SLF001 - regression probes runtime invariant
    ]
    assert [item.execution_id for item in open_waits] == [first.execution_id]


def test_resume_closes_legacy_duplicate_waits_for_same_collector(tmp_path: Path) -> None:
    library, projects, _artifacts, executions, runtime = _platform(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["ankieter"]
    older = runtime.run(project_id, mode=ExecutionMode.ALL)
    assert older.status == RuntimeStatus.WAITING

    # Reproduce histories created by pre-3.3.15 repeated Run clicks.  The old
    # UI could persist two unresolved waits for the same collector and scope.
    newer = older.model_copy(deep=True)
    newer.execution_id = "run_legacy_duplicate_newer"
    newer.created_at = "9999-12-31T23:59:59.999999+00:00"
    newer.waiting_details = {
        key: value
        for key, value in dict(newer.waiting_details).items()
        if key not in {
            "resumed_by_execution_id",
            "superseded_by_execution_id",
            "closed_by_execution_id",
        }
    }
    executions.save(newer)

    publication = dict(newer.waiting_details["publication_snapshot"])
    response = FormResponseStore(projects.project_dir(project_id)).save(
        publication,
        sample_form_answers(publication),
        respondent_id="R-LEGACY",
        consent=bool((publication.get("schema") or {}).get("consent_text")),
        metadata={
            "source": "published_form",
            "waiting_execution_id": newer.execution_id,
        },
    )
    mark_response_pipeline_stale(
        projects,
        library,
        project_id,
        str(publication["publisher_instance_id"]),
    )

    continuation = runtime.resume_waiting(
        project_id,
        execution_id=newer.execution_id,
        submitted_response_id=response.response_id,
    )
    assert continuation.status == RuntimeStatus.READY, continuation.error

    persisted_newer = executions.get(project_id, newer.execution_id)
    persisted_older = executions.get(project_id, older.execution_id)
    assert persisted_newer is not None
    assert persisted_older is not None
    assert persisted_newer.waiting_details["resumed_by_execution_id"] == continuation.execution_id
    assert persisted_newer.waiting_details["submitted_response_id"] == response.response_id
    assert persisted_older.waiting_details["superseded_by_execution_id"] == continuation.execution_id
    assert runtime.latest_waiting_execution(project_id) is None
    project = projects.get(project_id)
    assert project is not None
    assert project.status == RuntimeStatus.READY


def test_submitted_response_id_is_an_explicit_resume_acknowledgement(tmp_path: Path) -> None:
    """Resume succeeds even when a browser callback omitted the wait metadata."""

    library, projects, artifacts, _executions, runtime = _platform(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["client_matching"]
    waiting = runtime.run(project_id, mode=ExecutionMode.ALL)
    publication = dict(waiting.waiting_details["publication_snapshot"])
    response = FormResponseStore(projects.project_dir(project_id)).save(
        publication,
        sample_form_answers(publication),
        respondent_id="CLIENT-ACK",
        consent=bool((publication.get("schema") or {}).get("consent_text")),
        metadata={"source": "published_form"},
    )

    # Make ordinary "new response" detection fail deliberately.  The explicit
    # submitted_response_id passed by the UI must still acknowledge this answer.
    project = projects.get(project_id)
    assert project is not None
    collector = project.instances["cm_collect"]
    definition = library.get(collector.definition_id, version=collector.definition_version)
    assert definition is not None
    artifacts.save(
        Artifact(
            artifact_type="responses",
            project_id=project_id,
            instance_id=collector.instance_id,
            definition_id=definition.definition_id,
            definition_version=definition.version,
            execution_id="run_preselected_response",
            output_port="responses",
            artifact_version=99,
            name="Preselected response metadata",
            metadata={"selected_response_ids": [response.response_id]},
        )
    )
    mark_response_pipeline_stale(
        projects,
        library,
        project_id,
        str(publication["publisher_instance_id"]),
    )

    resumed = runtime.resume_waiting(
        project_id,
        execution_id=waiting.execution_id,
        submitted_response_id=response.response_id,
    )
    assert resumed.status == RuntimeStatus.READY, resumed.error
    assert resumed.submitted_response_id == response.response_id
    collected = artifacts.latest_for_port(project_id, "cm_collect", "responses")
    assert collected is not None
    assert collected.metadata["acknowledged_response_id"] == response.response_id
    assert response.response_id in collected.metadata["selected_response_ids"]


def test_live_form_passes_saved_response_id_to_exact_resume() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    method_start = source.index("    def _resume_or_process_collector(")
    method_end = source.index("    def _form_processing_flash_key(", method_start)
    method = source[method_start:method_end]
    assert "response_id: str | None = None" in method
    assert "submitted_response_id=response_id" in method

    form_start = source.index("    def _render_published_form(")
    form_end = source.index("    def _render_published_forms(", form_start)
    form = source[form_start:form_end]
    assert "response_id=response.response_id" in form
