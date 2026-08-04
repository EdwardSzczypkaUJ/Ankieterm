from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import pandas as pd

from ankieterm_blocks.form_publication import FormResponseStore
from ankieterm_blocks.matching import rank_queries_against_candidates, rank_record_pairs
from ankieterm_blocks.models import ExecutionMode, RuntimeStatus
from ankieterm_blocks.project_management import ProjectManager
from ankieterm_blocks.runtime import ProjectRuntime
from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS, install_samples
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)
from survey_studio.charts import REPORT_PALETTE, ChartService
from survey_studio.domain import ChartSpec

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


def _not_black(value: object) -> bool:
    if not isinstance(value, str):
        return True
    normalized = value.strip().casefold().replace(" ", "")
    return normalized not in {
        "black",
        "#000",
        "#000000",
        "rgb(0,0,0)",
        "rgba(0,0,0,1)",
        "rgba(0,0,0,1.0)",
    }


def test_single_trace_bar_and_other_plotly_charts_have_explicit_colour() -> None:
    frame = pd.DataFrame(
        {
            "department": ["A", "B", "C", "A", "B"],
            "score": [1, 2, 4, 5, 3],
            "other": [5, 3, 4, 2, 1],
        }
    )
    service = ChartService()
    bar = service.build(
        frame,
        ChartSpec(title="Departments", chart_type="bar", x="department", aggregation="count"),
    )
    histogram = service.build(
        frame,
        ChartSpec(title="Scores", chart_type="histogram", x="score", aggregation="none"),
    )
    scatter = service.build(
        frame,
        ChartSpec(title="Relationship", chart_type="scatter", x="score", y="other", aggregation="none"),
    )

    bar_colours = [str(trace.marker.color) for trace in bar.data]
    assert len(bar_colours) == 3
    assert len(set(bar_colours)) == 3
    assert set(bar_colours).issubset(set(REPORT_PALETTE))
    assert _not_black(histogram.data[0].marker.color)
    assert _not_black(scatter.data[0].marker.color)
    assert "#2563EB" in bar.to_html(include_plotlyjs=False)


def test_matching_480_rows_is_vectorized_and_finishes_quickly() -> None:
    source = pd.read_csv(ROOT / "examples" / "block_platform" / "data" / "DANE_PRZYKLADOWE_V2.csv", sep=";")
    repeats = (480 + len(source) - 1) // len(source)
    frame = pd.concat([source] * repeats, ignore_index=True).iloc[:480].copy()
    frame.insert(0, "record_id", [f"R{index:04d}" for index in range(len(frame))])
    features = ["age", "edu_level", "fav_animals", "fav_place", "gender"]

    started = time.perf_counter()
    output = rank_record_pairs(
        frame,
        feature_columns=features,
        id_column="record_id",
        strategy="mixed",
        anchor_features=["age", "edu_level"],
        complementary_features=["fav_animals", "fav_place"],
        top_n_per_record=5,
    )
    elapsed = time.perf_counter() - started

    assert len(output) == 480 * 5
    assert output.groupby("source_record")["ranking"].max().eq(5).all()
    # The scalar implementation took seconds for this small dataset and looked
    # frozen at 75% on Windows.  The vectorized path is normally below 0.3 s;
    # two seconds leaves generous headroom for slower CI machines.
    assert elapsed < 2.0, elapsed


def test_vectorized_external_query_matching_keeps_output_contract() -> None:
    candidates = pd.DataFrame(
        {
            "id": ["A", "B", "C", "D"],
            "name": ["Anna", "Bartek", "Celina", "Damian"],
            "age": [20, 22, 50, 52],
            "goal": ["project", "network", "project", "mentoring"],
            "style": ["1:1", "group", "1:1", "async"],
        }
    )
    queries = pd.DataFrame(
        {
            "client_id": ["Q1"],
            "client_name": ["Client"],
            "age": [21],
            "goal": ["project"],
            "style": ["async"],
        }
    )
    result = rank_queries_against_candidates(
        candidates,
        queries,
        feature_columns=["age", "goal", "style"],
        candidate_id_column="id",
        candidate_name_column="name",
        query_id_column="client_id",
        query_name_column="client_name",
        strategy="mixed",
        anchor_features=["goal"],
        complementary_features=["style"],
        top_n_per_query=3,
        include_candidate_columns=["goal"],
        include_query_columns=["style"],
    )

    assert list(result["ranking"]) == [1, 2, 3]
    assert set(
        [
            "source_record",
            "candidate_record",
            "similarity",
            "complementarity",
            "final_score",
            "common_features",
            "complementary_features",
            "source_style",
            "candidate_goal",
        ]
    ).issubset(result.columns)


def test_clustering_and_similarity_project_no_longer_stalls_at_matching(tmp_path: Path) -> None:
    _library, _projects, _artifacts, _executions, runtime = _platform(tmp_path)
    started = time.perf_counter()
    execution = runtime.run(
        SAMPLE_PROJECT_IDS["clustering"],
        mode=ExecutionMode.SINGLE_NODE,
        from_instance_id="cl_match",
    )
    elapsed = time.perf_counter() - started

    assert execution.status == RuntimeStatus.READY, execution.error
    matching_step = execution.steps["cl_match"]
    assert matching_step.status == RuntimeStatus.READY
    assert matching_step.output_record_count and matching_step.output_record_count > 0
    assert (matching_step.duration_seconds or 99.0) < 2.0
    # Includes real upstream loading/model/grouping on Windows, but excludes
    # downstream charts, AI narrative and browser PDF rendering.
    assert elapsed < 60.0
    assert all(step.progress == 1.0 for step in execution.steps.values())


def test_publication_is_persisted_before_first_response_and_waiting_has_snapshot(tmp_path: Path) -> None:
    _library, projects, artifacts, _executions, runtime = _platform(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["ankieter"]
    execution = runtime.run(project_id, mode=ExecutionMode.ALL)

    assert execution.status == RuntimeStatus.WAITING
    publication_id = str(execution.waiting_details["publication_id"])
    snapshot = execution.waiting_details.get("publication_snapshot")
    assert isinstance(snapshot, dict)
    assert snapshot["publication_id"] == publication_id
    assert snapshot["schema"]["sections"]

    store = FormResponseStore(projects.project_dir(project_id))
    assert store.count(publication_id) == 0
    persisted = store.load_publication(publication_id)
    assert persisted is not None
    assert persisted["publication_id"] == publication_id
    assert persisted["publisher_instance_id"] == "ank_publish"
    assert store.publication_path(publication_id).is_file()
    assert artifacts.latest_for_port(project_id, "ank_publish", "publication") is not None


def test_graph_editor_exposes_real_editing_actions_and_waiting_form_immediately() -> None:
    panel = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    frontend = (
        ROOT / "ankieterm_blocks" / "graph_component" / "frontend" / "build" / "index.html"
    ).read_text(encoding="utf-8")

    assert "Project structure editor" in panel
    assert "Select a project block, then add, edit, connect, duplicate or remove it" in panel
    assert "Disconnect and remove block" in panel
    assert "add_instance_connected" in panel
    assert "Drag from an output port" in panel
    assert 'action == "edit"' in panel
    assert 'action == "open_add"' in panel
    assert 'action == "remove_request"' in panel
    assert "waiting_match" in panel
    assert "inline=True" in panel
    assert "list_publications()" in panel
    assert "self._render_published_form(" in panel
    assert "save_publication(publication)" in (
        ROOT / "ankieterm_blocks" / "executors.py"
    ).read_text(encoding="utf-8")

    assert 'id="addBlock"' in frontend
    assert 'id="openConnections"' in frontend
    assert 'id="editSelected"' in frontend
    assert 'id="duplicateSelected"' in frontend
    assert 'id="removeSelected"' in frontend
    assert "dblclick" in frontend
    assert "value('edit'" in frontend
    assert "value('open_add'" in frontend
    assert "value('remove_request'" in frontend
    assert "source_port" in frontend and "target_port" in frontend


def test_menu_uses_one_batch_usage_scan_and_cached_repository_snapshot(tmp_path: Path) -> None:
    library, projects, artifacts, executions, _runtime = _platform(tmp_path)
    manager = ProjectManager(library, projects, artifacts, executions)

    started = time.perf_counter()
    diagnostics = manager.definition_usage_diagnostics_index()
    elapsed = time.perf_counter() - started
    assert diagnostics
    assert elapsed < 1.0

    source = (ROOT / "core" / "sac_menu.py").read_text(encoding="utf-8")
    assert "_MENU_SNAPSHOT_CACHE" in source
    assert "definition_usage_diagnostics_index()" in source
    dynamic_section = source[source.index("def _augment_block_library") : source.index("def _augment_projects")]
    assert "manager.definition_usage_diagnostics(" not in dynamic_section


def test_release_catalog_still_contains_all_project_actions() -> None:
    for filename in ("admin.json", "customer.json", "customer_restricted.json"):
        layout = json.loads((ROOT / "config" / "layouts" / filename).read_text(encoding="utf-8"))
        projects = next(item for item in layout["menu"] if item["key"] == "projects")
        labels = json.dumps(projects, ensure_ascii=False)
        assert "ProjectWorkspacePanel" in labels
        assert "projects.map" in labels
