from __future__ import annotations

import re
import shutil
from pathlib import Path

from ankieterm_blocks.ai_disclosure import configuration_diagnostic, usage_record
from ankieterm_blocks.models import ExecutionMode, GraphViewState, NodeViewState, RuntimeStatus
from ankieterm_blocks.runtime import ArtifactCodec, ProjectRuntime
from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS, install_samples
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)
from survey_studio.ai import AIConfiguration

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
    return library, projects, artifacts, runtime


def test_missing_api_key_is_disclosed_as_local_fallback() -> None:
    config = AIConfiguration(provider="openai", model="gpt-test", api_key="")
    diagnostic = configuration_diagnostic(config)
    assert diagnostic["available"] is False
    assert diagnostic["reason_code"] == "missing_api_key"
    record = usage_record(
        operation="Report narrative",
        requested=True,
        source="local",
        availability=diagnostic,
    )
    assert record.outcome == "local_fallback_not_configured"
    assert "API key" in record.detail


def test_report_uses_saved_project_view_and_discloses_ai_fallback(tmp_path: Path, monkeypatch) -> None:
    library, projects, artifacts, runtime = _platform(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["clustering"]
    project = projects.get(project_id)
    assert project is not None

    # Force a visibly non-automatic, horizontal arrangement and persist it as
    # the exact view used by the graphical editor.
    ordered_ids = list(project.instances)
    nodes = {
        instance_id: NodeViewState(x=100 + index * 280, y=175 + (index % 2) * 30)
        for index, instance_id in enumerate(ordered_ids)
    }
    saved_view = projects.save_view(
        GraphViewState(
            project_id=project_id,
            graph_revision=project.graph_revision,
            nodes=nodes,
        )
    )

    report_instance = next(
        instance
        for instance in project.instances.values()
        if (library.get(instance.definition_id, version=instance.definition_version) or library.get(instance.definition_id)).implementation
        == "report"
    )
    report_instance.local_overrides = {
        **dict(report_instance.local_overrides or {}),
        "use_ai": True,
        "generate_narrative_on_run": True,
    }
    projects.save(project, expected_revision=project.graph_revision, increment_revision=False)

    monkeypatch.setenv("MML_PROVIDER", "openai")
    monkeypatch.setenv("MML_MODEL", "gpt-test")
    monkeypatch.delenv("MML_OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("AI_API_KEY", raising=False)

    execution = runtime.run(project_id, mode=ExecutionMode.ALL)
    assert execution.status == RuntimeStatus.READY, execution.error
    report_artifact = next(item for item in artifacts.list(project_id) if item.artifact_type == "report")
    payload = ArtifactCodec(artifacts).load(report_artifact).data
    html = str(payload["html"])

    assert "AI and automation disclosure" in html or "Użycie AI i automatyzacji" in html
    assert "missing API key" in html or "brak klucza API" in html or "no API key" in html
    assert "saved_project_view" in html
    assert f"view revision {saved_view.view_revision}" in html

    # The report graph must preserve the saved relative layout.  The first two
    # nodes were placed at different X positions but almost the same Y level;
    # an automatic topological layout would place them by dependency rank.
    first, second = ordered_ids[:2]
    first_match = re.search(
        rf'<g id="{re.escape(first)}"[^>]*>\s*<rect x="([^"]+)" y="([^"]+)"',
        html,
    )
    second_match = re.search(
        rf'<g id="{re.escape(second)}"[^>]*>\s*<rect x="([^"]+)" y="([^"]+)"',
        html,
    )
    assert first_match and second_match
    assert float(second_match.group(1)) > float(first_match.group(1))
    assert abs(float(second_match.group(2)) - float(first_match.group(2))) <= 35
