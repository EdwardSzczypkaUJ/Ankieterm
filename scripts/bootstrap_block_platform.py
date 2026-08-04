#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    from ankieterm_blocks.models import ExecutionMode
    from ankieterm_blocks.runtime import ProjectRuntime
    from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS, install_samples
    from ankieterm_blocks.storage import (
        ArtifactRepository,
        ExecutionRepository,
        LibraryRepository,
        PlatformPaths,
        ProjectRepository,
    )
    from ankieterm_blocks.testing import run_interactive_sample_to_ready

    parser = argparse.ArgumentParser(description="Install and optionally execute Ankieterm 3 generic block examples.")
    parser.add_argument("--base-dir", default=str(ROOT))
    parser.add_argument("--run-samples", action="store_true")
    args = parser.parse_args()
    paths = PlatformPaths(args.base_dir)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    result = install_samples(library, projects)
    output: dict[str, object] = {"installation": result, "runs": {}}
    if args.run_samples:
        runtime = ProjectRuntime(library, projects, ArtifactRepository(projects), ExecutionRepository(projects))
        # Cross-project samples are intentionally executed after the source
        # projects.  The Ankieter example must first prove that it really
        # pauses at the published form; only the explicit test helper submits a
        # controlled response and resumes the remaining blocks.
        for key in (
            "ankieter",
            "clustering",
            "filter_tree",
            "pycaret",
            "crm_join",
            "client_matching",
            "client_matching_manual",
        ):
            project_id = SAMPLE_PROJECT_IDS[key]
            initial, run, response = run_interactive_sample_to_ready(
                runtime, projects, runtime.artifacts, project_id, mode=ExecutionMode.ALL
            )
            output["runs"][project_id] = {
                "initial_execution_id": initial.execution_id,
                "initial_status": str(initial.status),
                "interactive_gate": initial.status.value == "WAITING",
                "controlled_response_id": getattr(response, "response_id", None),
                "execution_id": run.execution_id,
                "status": str(run.status),
                "error": run.error,
                "final_artifact_ids": run.final_artifact_ids,
            }
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0 if all(not item.get("error") for item in output.get("runs", {}).values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
