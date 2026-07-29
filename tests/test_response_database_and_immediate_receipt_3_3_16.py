from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path

from ankieterm_blocks.form_publication import FormResponseStore
from ankieterm_blocks.graph import GraphEditorService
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
    shutil.copytree(
        ROOT / "examples" / "block_platform" / "test_responses",
        tmp_path / "examples" / "block_platform" / "test_responses",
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


def _waiting_publication(tmp_path: Path):
    library, projects, artifacts, executions, runtime = _platform(tmp_path)
    execution = runtime.run(SAMPLE_PROJECT_IDS["ankieter"], mode=ExecutionMode.ALL)
    assert execution.status == RuntimeStatus.WAITING
    publication = dict(execution.waiting_details["publication_snapshot"])
    store = FormResponseStore(projects.project_dir(SAMPLE_PROJECT_IDS["ankieter"]))
    return library, projects, artifacts, executions, runtime, execution, publication, store


def test_response_is_counted_immediately_and_index_is_self_healing(tmp_path: Path) -> None:
    _library, _projects, _artifacts, _executions, _runtime, _waiting, publication, store = _waiting_publication(tmp_path)
    response = store.save(
        publication,
        {
            "respondent_id": "REAL-001",
            "satisfaction": 5,
            "department": "IT",
            "recommend": "Tak",
            "comment": "Odpowiedź zapisana od razu.",
            "work_summary": "Przygotowałem kompletny przepływ i sprawdziłem działanie wszystkich wymaganych kroków projektu.",
            "work_evidence": "Dowodem jest zapisany projekt READY oraz wygenerowany raport HTML z wykresami.",
            "next_step": "Dodam kolejny wariant danych i powtórzę test regresyjny całego przepływu.",
        },
        respondent_id="REAL-001",
        consent=False,
    )

    counts = store.counts(publication["publication_id"])
    assert counts["total"] == 1
    assert counts["real"] == 1
    assert counts["test"] == 0
    assert counts["latest_response_id"] == response.response_id
    assert store.response_index_path(publication["publication_id"]).is_file()

    # Simulate an old/stale counter. A cheap file-count check must rebuild it.
    store.store.write(
        store.response_index_path(publication["publication_id"]),
        {"publication_id": publication["publication_id"], "total": 0, "real": 0, "test": 0},
    )
    healed = store.counts(publication["publication_id"])
    assert healed["total"] == 1
    assert healed["real"] == 1


def test_packaged_test_response_database_imports_and_remains_separate(tmp_path: Path) -> None:
    _library, _projects, _artifacts, _executions, _runtime, _waiting, publication, store = _waiting_publication(tmp_path)
    source = ROOT / "examples" / "block_platform" / "test_responses" / "ankieter_training_test_responses_40.csv"
    with source.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))

    result = store.import_rows(publication, rows, source_name=source.name, is_test=True)
    assert result.imported_count == 40
    assert result.error_count == 0
    assert not result.errors

    counts = store.counts(publication["publication_id"])
    assert counts == {
        "total": 40,
        "real": 0,
        "test": 40,
        "latest_response_id": counts["latest_response_id"],
        "latest_submitted_at": counts["latest_submitted_at"],
    }
    saved = store.list(publication["publication_id"])
    assert all(item.is_test for item in saved)
    assert {item.metadata["source"] for item in saved} == {"test_response_import"}
    assert {item.metadata["source_name"] for item in saved} == {source.name}

    assert store.delete_test_responses(publication["publication_id"]) == 40
    assert store.counts(publication["publication_id"])["total"] == 0


def test_test_responses_do_not_unlock_collector_without_explicit_test_mode(tmp_path: Path) -> None:
    library, projects, artifacts, executions, runtime, waiting, publication, store = _waiting_publication(tmp_path)
    source = ROOT / "examples" / "block_platform" / "test_responses" / "ankieter_training_test_responses_10.jsonl"
    rows = [json.loads(line) for line in source.read_text(encoding="utf-8").splitlines() if line.strip()]
    imported = store.import_rows(publication, rows, source_name=source.name, is_test=True)
    assert imported.imported_count == 10

    still_waiting = runtime.resume_waiting(
        SAMPLE_PROJECT_IDS["ankieter"],
        execution_id=waiting.execution_id,
        submitted_response_id=imported.response_ids[-1],
    )
    assert still_waiting.status == RuntimeStatus.WAITING
    assert still_waiting.waiting_details["test_response_count"] == 10
    assert still_waiting.waiting_details["include_test_responses"] is False

    project = projects.get(SAMPLE_PROJECT_IDS["ankieter"])
    assert project is not None
    collector = project.instances["ank_collect"]
    overrides = dict(collector.local_overrides)
    overrides["include_test_responses"] = True
    GraphEditorService(library, projects).update_instance(
        project.project_id,
        collector.instance_id,
        local_overrides=overrides,
    )
    processed = runtime.run(
        project.project_id,
        mode=ExecutionMode.FROM_NODE,
        from_instance_id=collector.instance_id,
    )
    assert processed.status == RuntimeStatus.READY, processed.error
    collector_artifact = artifacts.latest_for_port(project.project_id, collector.instance_id, "responses")
    assert collector_artifact is not None
    assert collector_artifact.metadata["include_test_responses"] is True
    assert collector_artifact.metadata["test_response_count"] == 10


def test_invalid_import_rows_report_row_level_errors(tmp_path: Path) -> None:
    _library, _projects, _artifacts, _executions, _runtime, _waiting, publication, store = _waiting_publication(tmp_path)
    result = store.import_rows(
        publication,
        [
            {
                "__respondent_id": "BAD-1",
                "respondent_id": "BAD-1",
                "satisfaction": 99,
                "department": "Nieistniejący dział",
                "recommend": "Może",
                "work_summary": "za krótko",
                "work_evidence": "za krótko",
                "next_step": "za krótko",
            }
        ],
        source_name="invalid.csv",
    )
    assert result.imported_count == 0
    assert result.error_count == 1
    assert result.errors[0]["row"] == 1
    assert "satisfaction" in result.errors[0]["errors"]
    assert store.counts(publication["publication_id"])["total"] == 0


def test_ui_updates_saved_counter_before_running_downstream() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    method = source[source.index("    def _render_published_form(") : source.index("    def _render_published_forms(")]
    saved = method.index("response = store.save(")
    refreshed = method.index("refresh_response_metrics(confirmed_counts)", saved)
    queued = method.index("self._queue_response_processing(", refreshed)
    rerun = method.index("self._rerun()", queued)
    assert saved < refreshed < queued < rerun
    assert "Response saved immediately" in method
    assert "Saving and processing are two explicit transactions" in method
    assert "if self._process_queued_response(project, publication_id=publication_id)" in method
    queue_method = source[source.index("    def _process_queued_response(") : source.index("    def _published_form_widget(")]
    assert "self._resume_or_process_collector(" in queue_method
    assert "Test response database and import" in source
    assert "include_test_responses" in (ROOT / "ankieterm_blocks" / "config_contracts.py").read_text(encoding="utf-8")
