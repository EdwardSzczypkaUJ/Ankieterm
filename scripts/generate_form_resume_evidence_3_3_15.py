#!/usr/bin/env python3
"""Generate machine-readable evidence for the 3.3.15 form-resume fix."""
from __future__ import annotations

# ruff: noqa: E402  # executable script intentionally bootstraps repository root
import argparse
import json
import shutil
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ankieterm_blocks.form_publication import FormResponseStore, mark_response_pipeline_stale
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
from ankieterm_blocks.testing import sample_form_answers


def generate(output: Path) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="ankieterm-3.3.15-form-resume-") as tmp:
        home = Path(tmp)
        shutil.copytree(
            ROOT / "examples" / "block_platform" / "data",
            home / "examples" / "block_platform" / "data",
            dirs_exist_ok=True,
        )
        paths = PlatformPaths(home)
        library = LibraryRepository(paths)
        projects = ProjectRepository(paths)
        install_samples(library, projects)
        artifacts = ArtifactRepository(projects)
        executions = ExecutionRepository(projects)
        runtime = ProjectRuntime(library, projects, artifacts, executions)
        project_id = SAMPLE_PROJECT_IDS["ankieter"]

        waiting = runtime.run(project_id, mode=ExecutionMode.ALL)
        duplicate = runtime.run(project_id, mode=ExecutionMode.ALL)
        publication = dict(waiting.waiting_details["publication_snapshot"])
        response = FormResponseStore(projects.project_dir(project_id)).save(
            publication,
            sample_form_answers(publication),
            respondent_id="EVIDENCE-001",
            consent=bool((publication.get("schema") or {}).get("consent_text")),
            metadata={
                "source": "published_form",
                "waiting_execution_id": waiting.execution_id,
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
            execution_id=waiting.execution_id,
            submitted_response_id=response.response_id,
        )
        closed_wait = executions.get(project_id, waiting.execution_id)
        project = projects.get(project_id)
        collector_artifact = artifacts.latest_for_port(project_id, "ank_collect", "responses")
        active_wait = runtime.latest_waiting_execution(project_id)

        checks = {
            "initial_waiting": waiting.status == RuntimeStatus.WAITING,
            "duplicate_click_reused_same_gate": duplicate.execution_id == waiting.execution_id,
            "response_saved": bool(response.response_id),
            "continuation_ready": continuation.status == RuntimeStatus.READY,
            "continuation_acknowledged_response": continuation.submitted_response_id == response.response_id,
            "waiting_gate_closed": bool(
                closed_wait
                and closed_wait.waiting_details.get("resumed_by_execution_id") == continuation.execution_id
            ),
            "no_open_wait_after_resume": active_wait is None,
            "project_ready": bool(project and project.status == RuntimeStatus.READY),
            "collector_used_submitted_response": bool(
                collector_artifact
                and response.response_id in collector_artifact.metadata.get("selected_response_ids", [])
            ),
        }
        payload: dict[str, object] = {
            "generated_at_utc": datetime.now(UTC).isoformat(),
            "release": "3.3.15",
            "project_id": project_id,
            "waiting_execution_id": waiting.execution_id,
            "duplicate_execution_id": duplicate.execution_id,
            "response_id": response.response_id,
            "continuation_execution_id": continuation.execution_id,
            "continuation_status": continuation.status.value,
            "active_wait_after_resume": active_wait.execution_id if active_wait else None,
            "project_status": project.status.value if project else None,
            "collector_metadata": dict(collector_artifact.metadata) if collector_artifact else None,
            "checks": checks,
            "status": "PASS" if all(checks.values()) else "FAIL",
        }
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return payload


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        default=str(ROOT / "validation" / "FORM_SUBMIT_RESUME_EVIDENCE_3.3.15.json"),
    )
    args = parser.parse_args()
    payload = generate(Path(args.output).expanduser().resolve())
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
