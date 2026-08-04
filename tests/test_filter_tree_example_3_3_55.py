from __future__ import annotations

import shutil
from pathlib import Path

from ankieterm_blocks.catalog import load_catalog
from ankieterm_blocks.models import ExecutionMode, RuntimeStatus
from ankieterm_blocks.report_quality import audit_report_quality
from ankieterm_blocks.runtime import ArtifactCodec, ProjectRuntime
from ankieterm_blocks.samples import install_samples
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)
from survey_studio.condition_tree import ensure_tree
from survey_studio.condition_tree.tree import tree_counts

ROOT = Path(__file__).resolve().parents[1]
PROJECT_ID = "project_filter_tree_analysis"


def catalog_project():
    catalog = load_catalog(app_root=ROOT)
    assert catalog.project_aliases["filter_tree"] == PROJECT_ID
    return catalog, next(p for p in catalog.projects if p.project_id == PROJECT_ID)


def test_filter_example_uses_canonical_nested_condition_tree() -> None:
    catalog, project = catalog_project()
    definitions = {item.definition_id: item for item in catalog.definitions}
    assert len(project.instances) == 5
    assert len(project.connections) == 5
    assert project.metadata["uses_form"] is False
    assert project.metadata["condition_tree_contract"] == "canonical_raqb"

    implementations = {
        definitions[instance.definition_id].implementation
        for instance in project.instances.values()
    }
    assert not implementations.intersection(
        {"form_schema", "form_rules", "form_publisher",
         "response_collector", "response_adapter"}
    )

    config = project.instances["filter"].local_overrides
    tree = ensure_tree(config["condition_tree"])
    rules, groups, max_depth = tree_counts(tree)
    assert tree["type"] == "group"
    assert tree["properties"] == {"conjunction": "AND", "not": False}
    assert rules == 3
    assert groups == 2
    assert max_depth >= 2
    assert config["sql"]
    assert config["natural_language"]


def test_filter_example_report_quality_is_100() -> None:
    _catalog, project = catalog_project()
    quality = audit_report_quality(project.instances["report"].local_overrides)
    assert quality["status"] == "PASS", quality
    assert quality["score"] == 100, quality


def test_filter_example_runs_229_to_108_without_form(tmp_path: Path) -> None:
    app = tmp_path / "app"
    app.mkdir()
    shutil.copytree(
        ROOT / "examples" / "block_platform",
        app / "examples" / "block_platform",
    )
    paths = PlatformPaths(app)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    installed = install_samples(library, projects)
    assert PROJECT_ID in installed["projects"]

    artifacts = ArtifactRepository(projects)
    executions = ExecutionRepository(projects)
    runtime = ProjectRuntime(library, projects, artifacts, executions)
    execution = runtime.run(PROJECT_ID, mode=ExecutionMode.ALL)
    assert execution.status == RuntimeStatus.READY, execution.error

    codec = ArtifactCodec(artifacts)
    src_artifact = artifacts.latest_for_port(PROJECT_ID, "src", "dataset")
    filter_artifact = artifacts.latest_for_port(PROJECT_ID, "filter", "dataset")
    chart_artifact = artifacts.latest_for_port(PROJECT_ID, "chart", "chart")
    report_artifact = artifacts.latest_for_port(PROJECT_ID, "report", "report")
    assert src_artifact and filter_artifact and chart_artifact and report_artifact

    source = codec.load(src_artifact)
    filtered = codec.load(filter_artifact)
    assert source.record_count == 229
    assert filtered.record_count == 108
    frame = filtered.data
    assert set(frame["age"].dropna().astype(str)).issubset({"25-34", "35-44"})
    assert frame["fav_place"].notna().all()

    report_value = codec.load(report_artifact)
    payload = report_value.data
    html = payload.get("html", "") if isinstance(payload, dict) else str(payload)
    assert "<html" in html.casefold()
