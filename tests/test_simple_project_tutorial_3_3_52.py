from __future__ import annotations

import json
import shutil
from pathlib import Path

from ankieterm_blocks.models import ExecutionMode, RuntimeStatus
from ankieterm_blocks.project_management import ProjectManager
from ankieterm_blocks.runtime import ArtifactCodec, ProjectRuntime
from ankieterm_blocks.samples import install_samples
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)

ROOT = Path(__file__).resolve().parents[1]


def test_importable_simple_project_runs_csv_to_report(tmp_path: Path) -> None:
    app = tmp_path / "app"
    app.mkdir()
    shutil.copytree(
        ROOT / "examples" / "block_platform",
        app / "examples" / "block_platform",
    )
    paths = PlatformPaths(app)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    install_samples(library, projects)
    artifacts = ArtifactRepository(projects)
    executions = ExecutionRepository(projects)
    manager = ProjectManager(library, projects, artifacts, executions)
    runtime = ProjectRuntime(library, projects, artifacts, executions)

    bundle_path = ROOT / "examples" / "tutorials" / "PROSTY_PROJEKT_ANALIZA_CSV_3.3.52.json"
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    imported = manager.import_bundle(bundle, name="Tutorial CSV")

    assert imported.status == RuntimeStatus.DRAFT
    assert len(imported.instances) == 5
    assert len(imported.connections) == 5

    execution = runtime.run(imported.project_id, mode=ExecutionMode.ALL)
    assert execution.status == RuntimeStatus.READY, execution.error

    codec = ArtifactCodec(artifacts)
    source = artifacts.latest_for_port(imported.project_id, "src", "dataset")
    filtered = artifacts.latest_for_port(imported.project_id, "filter", "dataset")
    dashboard = artifacts.latest_for_port(imported.project_id, "chart", "chart")
    report = artifacts.latest_for_port(imported.project_id, "report", "report")
    assert source and codec.load(source).record_count == 229
    assert filtered and codec.load(filtered).record_count == 108
    assert dashboard is not None
    assert report is not None
    report_value = codec.load(report)
    report_payload = report_value.data
    html = report_payload.get("html", "") if isinstance(report_payload, dict) else str(report_payload)
    assert "<html" in html.casefold()
    assert len(html.encode("utf-8")) > 100_000
