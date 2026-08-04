from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

from ankieterm_blocks.form_publication import FormResponseStore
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
SCRIPT = ROOT / "scripts" / "regenerate_demo_reports_with_ai.py"


def _batch_module():
    spec = importlib.util.spec_from_file_location("ankieterm_demo_batch_v14", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _platform(tmp_path: Path):
    shutil.copytree(
        ROOT / "examples" / "block_platform",
        tmp_path / "examples" / "block_platform",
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


def test_form_preflight_detects_waiting_collector_without_require_new_submission(
    tmp_path: Path,
) -> None:
    module = _batch_module()
    library, projects, _artifacts, _executions, _runtime = _platform(tmp_path)
    project = projects.get(SAMPLE_PROJECT_IDS["ankieter"])
    assert project is not None

    gates = module._collector_configs(project, library)
    assert gates
    assert any(item["wait_for_submitted_responses"] for item in gates)
    assert module._potential_interactive_reason(project, library)


def test_seeded_test_response_uses_real_wait_save_resume_path_and_is_removable(
    tmp_path: Path,
) -> None:
    module = _batch_module()
    library, projects, _artifacts, _executions, runtime = _platform(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["ankieter"]
    project = projects.get(project_id)
    assert project is not None

    originals = module._enable_test_collectors(project, library)
    assert originals
    projects.save(
        project,
        expected_revision=project.graph_revision,
        increment_revision=False,
    )

    waiting = runtime.run(project_id, mode=ExecutionMode.ALL)
    assert waiting.status == RuntimeStatus.WAITING
    assert waiting.waiting_details["code"] == "FORM_RESPONSE_REQUIRED"

    batch_id = "ai_demo_test_batch"
    response_ids, cleanup = module._seed_waiting_response(
        waiting=waiting,
        projects=projects,
        library=library,
        batch_id=batch_id,
    )
    assert response_ids
    owner_project_id, publication_id, cleanup_batch = cleanup
    assert cleanup_batch == batch_id

    store = FormResponseStore(projects.project_dir(owner_project_id))
    saved = store.list(publication_id)
    assert any(
        item.response_id in response_ids
        and item.is_test
        and item.metadata.get("waiting_execution_id") == waiting.execution_id
        for item in saved
    )

    resumed = runtime.resume_waiting(
        project_id,
        execution_id=waiting.execution_id,
        submitted_response_id=response_ids[-1],
        stop_on_error=True,
    )
    assert resumed.status == RuntimeStatus.READY, resumed.error

    removed = module._remove_test_responses(projects, [cleanup])
    assert removed == len(response_ids)
    assert not any(
        item.metadata.get("import_batch_id") == batch_id
        for item in store.list(publication_id)
    )
    module._restore_overrides(projects, project_id, originals)


def test_cross_project_consumer_is_skipped_when_source_public_output_is_missing(
    tmp_path: Path,
) -> None:
    module = _batch_module()
    _library, projects, artifacts, _executions, _runtime = _platform(tmp_path)
    consumer_id = SAMPLE_PROJECT_IDS["crm_join"]
    source_id = SAMPLE_PROJECT_IDS["ankieter"]
    consumer = projects.get(consumer_id)
    assert consumer is not None

    blockers = module._dependency_blockers(
        consumer,
        projects,
        artifacts,
        {source_id: "SKIPPED_INTERACTIVE"},
    )
    assert blockers
    assert source_id in blockers[0]
    assert "SKIPPED_INTERACTIVE" in blockers[0]


def test_seeded_source_public_output_unlocks_cross_project_consumer(
    tmp_path: Path,
) -> None:
    module = _batch_module()
    library, projects, _artifacts, _executions, runtime = _platform(tmp_path)
    source_id = SAMPLE_PROJECT_IDS["ankieter"]
    consumer_id = SAMPLE_PROJECT_IDS["crm_join"]

    source = projects.get(source_id)
    assert source is not None
    originals = module._enable_test_collectors(source, library)
    projects.save(
        source,
        expected_revision=source.graph_revision,
        increment_revision=False,
    )

    waiting = runtime.run(source_id, mode=ExecutionMode.ALL)
    assert waiting.status == RuntimeStatus.WAITING
    response_ids, cleanup = module._seed_waiting_response(
        waiting=waiting,
        projects=projects,
        library=library,
        batch_id="ai_demo_dependency_chain",
    )
    resumed = runtime.resume_waiting(
        source_id,
        execution_id=waiting.execution_id,
        submitted_response_id=response_ids[-1],
        stop_on_error=True,
    )
    assert resumed.status == RuntimeStatus.READY, resumed.error

    persisted_source = projects.get(source_id)
    assert persisted_source is not None
    public_output = persisted_source.public_outputs["public_ankieter_responses"]
    assert public_output.artifact_id

    consumer = runtime.run(
        consumer_id,
        mode=ExecutionMode.ALL,
        stop_on_error=True,
    )
    assert consumer.status == RuntimeStatus.READY, consumer.error

    module._remove_test_responses(projects, [cleanup])
    module._restore_overrides(projects, source_id, originals)
