from __future__ import annotations

import json
import shutil
from pathlib import Path

import pandas as pd
import pytest

from ankieterm_blocks.graph import GraphEditorService, GraphExporter, GraphValidator, SelectionCoordinator
from ankieterm_blocks.matching import rank_record_pairs
from ankieterm_blocks.models import (
    BlockDefinition,
    BlockInstance,
    Connection,
    DefinitionStatus,
    ExecutionMode,
    GraphViewState,
    NodeViewState,
    PortSpec,
    ProjectExecution,
    ProjectGraph,
    RuntimeStatus,
    StepExecution,
    VersionMode,
)
from ankieterm_blocks.runtime import ArtifactCodec, ProjectRuntime
from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS, install_samples
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)
from ankieterm_blocks.testing import run_interactive_sample_to_ready
from ankieterm_blocks.ui_projection import GraphProjectionBuilder

ROOT = Path(__file__).resolve().parents[1]


class DictState:
    def __init__(self) -> None:
        self.values: dict[str, object] = {}

    def get(self, key: str, default=None):
        return self.values.get(key, default)

    def set(self, key: str, value) -> None:
        self.values[key] = value


def _published(
    library: LibraryRepository,
    *,
    definition_id: str,
    name: str,
    inputs: list[PortSpec] | None = None,
    outputs: list[PortSpec] | None = None,
    implementation: str = "passthrough",
) -> BlockDefinition:
    draft = library.create(
        BlockDefinition(
            definition_id=definition_id,
            block_type=definition_id,
            category="tests",
            name=name,
            input_ports=inputs or [],
            output_ports=outputs or [],
            implementation=implementation,
        )
    )
    assert draft.status == DefinitionStatus.DRAFT
    return library.publish(definition_id, change_note="test v1")


def _instance(instance_id: str, definition_id: str, *, latest: bool = False) -> BlockInstance:
    return BlockInstance(
        instance_id=instance_id,
        definition_id=definition_id,
        name=instance_id,
        version_mode=VersionMode.LATEST if latest else VersionMode.PINNED,
        definition_version=None if latest else 1,
        resolved_version=1,
        status=RuntimeStatus.READY,
    )


def test_only_generic_project_model_exists() -> None:
    import ankieterm_blocks.models as models

    assert models.ProjectGraph.__doc__ and "only project model" in models.ProjectGraph.__doc__.lower()
    assert not hasattr(models, "SurveyProject")
    package_sources = "\n".join(path.read_text(encoding="utf-8") for path in (ROOT / "ankieterm_blocks").glob("*.py"))
    assert "class SurveyProject" not in package_sources


def test_library_versions_usages_and_pinned_latest_stale(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    editor = GraphEditorService(library, projects)

    _published(
        library,
        definition_id="def_filter_test",
        name="Reusable filter",
        inputs=[PortSpec(name="dataset", artifact_type="dataset")],
        outputs=[PortSpec(name="dataset", artifact_type="dataset")],
    )
    project = ProjectGraph(
        project_id="versioned-project",
        name="Versioned project",
        status=RuntimeStatus.READY,
        instances={
            "pinned": _instance("pinned", "def_filter_test"),
            "latest": _instance("latest", "def_filter_test", latest=True),
        },
    )
    projects.create(project)

    draft = library.get_draft("def_filter_test")
    assert draft and draft.version == 2
    draft.description = "Published v2"
    library.save_draft(draft)
    version_2 = library.publish("def_filter_test", change_note="new behavior")
    assert version_2.version == 2
    assert [item.version for item in library.history("def_filter_test", include_draft=False)] == [1, 2]

    impacted = editor.mark_latest_definitions_stale("def_filter_test")
    saved = projects.get(project.project_id)
    assert saved is not None
    assert saved.instances["pinned"].status == RuntimeStatus.READY
    assert saved.instances["pinned"].definition_version == 1
    assert saved.instances["latest"].status == RuntimeStatus.STALE
    assert saved.instances["latest"].resolved_version == 1
    assert {item["instance_id"] for item in impacted} == {"latest"}
    assert {item["instance_id"] for item in projects.usages_of_definition("def_filter_test")} == {"pinned", "latest"}
    impact = {item["instance_id"]: item for item in editor.impact_of_definition("def_filter_test")}
    assert impact["pinned"]["will_be_stale"] is False
    assert impact["latest"]["will_be_stale"] is True


def test_typed_ports_and_cycles_are_blocked(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    editor = GraphEditorService(library, projects)
    validator = GraphValidator(library, projects)

    _published(library, definition_id="def_source", name="Source", outputs=[PortSpec(name="dataset", artifact_type="dataset")])
    _published(
        library,
        definition_id="def_transform_test",
        name="Transform",
        inputs=[PortSpec(name="dataset", artifact_type="dataset")],
        outputs=[PortSpec(name="dataset", artifact_type="dataset")],
    )
    _published(library, definition_id="def_chart_source", name="Chart source", outputs=[PortSpec(name="chart", artifact_type="chart")])

    project = ProjectGraph(
        project_id="typed-dag",
        name="Typed DAG",
        instances={
            "source": _instance("source", "def_source"),
            "a": _instance("a", "def_transform_test"),
            "b": _instance("b", "def_transform_test"),
            "c": _instance("c", "def_transform_test"),
            "chart": _instance("chart", "def_chart_source"),
        },
    )
    projects.create(project)
    editor.connect("typed-dag", Connection(connection_id="c1", source_instance_id="source", source_port="dataset", target_instance_id="a", target_port="dataset"))
    editor.connect("typed-dag", Connection(connection_id="c2", source_instance_id="a", source_port="dataset", target_instance_id="b", target_port="dataset"))

    current = projects.get("typed-dag")
    assert current is not None
    cycle = Connection(connection_id="cycle", source_instance_id="b", source_port="dataset", target_instance_id="a", target_port="dataset")
    assert "cycle" in {issue.code for issue in validator.validate_connection(current, cycle)}
    with pytest.raises(ValueError, match="cycle"):
        editor.connect("typed-dag", cycle)

    incompatible = Connection(connection_id="bad-type", source_instance_id="chart", source_port="chart", target_instance_id="c", target_port="dataset")
    assert "incompatible_ports" in {issue.code for issue in validator.validate_connection(current, incompatible)}
    with pytest.raises(ValueError, match="Incompatible ports"):
        editor.connect("typed-dag", incompatible)


def test_view_state_is_separate_and_recoverable(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    project = ProjectGraph(project_id="view-project", name="View project", status=RuntimeStatus.READY)
    projects.create(project)
    before = projects.get(project.project_id)
    initial_view = projects.get_view(project.project_id)
    assert before and initial_view

    saved_view = projects.save_view(
        GraphViewState(
            project_id=project.project_id,
            graph_revision=before.graph_revision,
            nodes={"virtual": NodeViewState(x=120, y=40)},
        )
    )
    after = projects.get(project.project_id)
    assert after and after.graph_revision == before.graph_revision
    assert after.status == RuntimeStatus.READY
    assert saved_view.view_revision > initial_view.view_revision

    projects.view_path(project.project_id).unlink()
    assert projects.get(project.project_id) is not None
    assert projects.get_view(project.project_id) is None
    rebuilt = GraphExporter(library).auto_layout(after)
    assert rebuilt.project_id == project.project_id
    assert rebuilt.graph_revision == after.graph_revision


def test_tree_graph_editor_selection_rejects_delayed_callbacks() -> None:
    state = DictState()
    selection = SelectionCoordinator(state)
    tree_token = selection.select(project_id="p1", node_id="node-a", graph_revision=5, view_revision=9, source="tree")
    event = {
        "project_id": "p1",
        "node_id": "node-b",
        "graph_revision": 5,
        "selection_epoch": tree_token.selection_epoch,
        "view_revision": 9,
    }
    graph_token = selection.consume_graph_event(event)
    assert graph_token and graph_token.node_id == "node-b"
    assert state.get(SelectionCoordinator.SOURCE_KEY) == "graph"
    assert selection.consume_graph_event(event) is None  # old epoch after graph selection

    selection.select(project_id="p2", node_id=None, graph_revision=1, view_revision=1, source="project-switch")
    assert selection.consume_graph_event({**event, "selection_epoch": graph_token.selection_epoch}) is None
    assert selection.token().project_id == "p2"


def test_execution_projection_shows_real_progress(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    _published(library, definition_id="def_progress", name="Progress", outputs=[PortSpec(name="dataset", artifact_type="dataset")])
    project = ProjectGraph(
        project_id="progress-project",
        name="Progress project",
        instances={"step": _instance("step", "def_progress")},
    )
    projects.create(project)
    execution = ProjectExecution(
        project_id=project.project_id,
        project_revision=project.graph_revision,
        plan=["step"],
        status=RuntimeStatus.RUNNING,
        steps={
            "step": StepExecution(
                instance_id="step",
                status=RuntimeStatus.RUNNING,
                progress=0.62,
                attempt=2,
                input_record_count=100,
                output_record_count=62,
                message="62/100",
            )
        },
    )
    nodes, edges = GraphProjectionBuilder(library, projects).build(project, execution=execution)
    assert edges == []
    assert nodes[0]["status"] == "RUNNING"
    assert nodes[0]["progress"] == pytest.approx(0.62)
    assert nodes[0]["message"] == "62/100"


def test_safe_graph_exports_redact_configuration(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    _published(library, definition_id="def_export_test", name="Export", outputs=[PortSpec(name="dataset", artifact_type="dataset")])
    instance = _instance("secret-node", "def_export_test")
    instance.local_overrides = {"api_token": "TOP-SECRET", "path": "/private/data.csv"}
    project = ProjectGraph(project_id="export-project", name="Export project", instances={instance.instance_id: instance})
    exporter = GraphExporter(library)

    graph_json = exporter.to_json(project)
    assert "TOP-SECRET" not in graph_json
    assert '"redacted": true' in graph_json
    assert exporter.to_mermaid(project).startswith("flowchart TB")
    assert exporter.to_dot(project).startswith("digraph Project")
    svg = exporter.to_svg(project)
    assert svg.startswith("<svg") and "role=\"img\"" in svg


def test_matching_supports_similar_complementary_and_mixed() -> None:
    frame = pd.DataFrame(
        [
            {"id": "a", "goal": "learn", "availability": "morning", "age": 25},
            {"id": "b", "goal": "learn", "availability": "evening", "age": 26},
            {"id": "c", "goal": "sell", "availability": "morning", "age": 58},
        ]
    )
    results = {}
    for strategy in ("similar", "complementary", "mixed"):
        result = rank_record_pairs(
            frame,
            feature_columns=["goal", "availability", "age"],
            id_column="id",
            strategy=strategy,
            anchor_features=["goal"],
            complementary_features=["availability"],
            top_n_per_record=2,
        )
        assert not result.empty
        assert set(["source_record", "candidate_record", "ranking", "similarity", "complementarity", "final_score", "common_features", "complementary_features", "explanation"]).issubset(result.columns)
        assert result["explanation"].str.contains(f"strategy={strategy}").all()
        results[strategy] = result
    assert not results["similar"]["final_score"].equals(results["complementary"]["final_score"])


@pytest.fixture(scope="module")
def sample_platform(tmp_path_factory):
    base = tmp_path_factory.mktemp("ankieterm-block-platform-samples")
    shutil.copytree(ROOT / "examples" / "block_platform", base / "examples" / "block_platform")
    paths = PlatformPaths(base)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    first_install = install_samples(library, projects)
    second_install = install_samples(library, projects)
    assert first_install["definitions"] and first_install["projects"]
    assert second_install == {"definitions": [], "projects": []}

    artifacts = ArtifactRepository(projects)
    executions = ExecutionRepository(projects)
    runtime = ProjectRuntime(library, projects, artifacts, executions)
    runs = {}
    # Execute every unique declarative sample project. New ready examples added to
    # the catalog must not remain DRAFT merely because an older fixed alias list
    # forgot to run them. Duplicate aliases are intentionally de-duplicated.
    executed_project_ids: set[str] = set()
    for key, project_id in SAMPLE_PROJECT_IDS.items():
        if project_id in executed_project_ids:
            continue
        initial, run, _response = run_interactive_sample_to_ready(
            runtime, projects, artifacts, project_id
        )
        if project_id == SAMPLE_PROJECT_IDS["ankieter"]:
            assert initial.status == RuntimeStatus.WAITING
            assert initial.waiting_instance_id == "ank_collect"
        assert run.status == RuntimeStatus.READY, run.error
        runs[key] = run
        executed_project_ids.add(project_id)
    statuses = {project.project_id: project.status for project in projects.list_projects(include_archived=True)}
    return {
        "base": base,
        "library": library,
        "projects": projects,
        "artifacts": artifacts,
        "executions": executions,
        "runtime": runtime,
        "runs": runs,
        "statuses": statuses,
    }


def test_ready_examples_use_supplied_data_and_rich_reports(sample_platform) -> None:
    projects = sample_platform["projects"]
    artifacts = sample_platform["artifacts"]
    codec = ArtifactCodec(artifacts)

    assert set(sample_platform["statuses"]) == set(SAMPLE_PROJECT_IDS.values())
    assert set(sample_platform["statuses"].values()) == {RuntimeStatus.READY}

    respondents_artifact = artifacts.latest_for_port(SAMPLE_PROJECT_IDS["ankieter"], "ank_recipients", "dataset")
    v2_artifact = artifacts.latest_for_port(SAMPLE_PROJECT_IDS["clustering"], "cl_source", "dataset")
    assert respondents_artifact and codec.load(respondents_artifact).record_count == 480
    assert v2_artifact and codec.load(v2_artifact).record_count == 229
    assert codec.load(respondents_artifact).columns == [
        "respondent_id",
        "display_name",
        "segment_id",
        "consent_match",
        "active",
        "age",
        "edu_level",
        "fav_animals",
        "fav_place",
        "goal",
        "contact_style",
        "availability",
        "gender",
    ]
    assert codec.load(v2_artifact).columns == ["age", "edu_level", "fav_animals", "fav_place", "gender"]

    for key, required_text in (
        ("ankieter", "Liczba odpowiedzi według działu"),
        ("clustering", "Liczebność grup"),
        ("pycaret", "Grupy z lekcji PyCaret"),
    ):
        run = sample_platform["runs"][key]
        report_artifact = artifacts.get(SAMPLE_PROJECT_IDS[key], run.final_artifact_ids[0])
        assert report_artifact and report_artifact.artifact_type == "report"
        payload = codec.load(report_artifact).data
        html_path = Path(payload["html_path"])
        html = html_path.read_text(encoding="utf-8")
        assert required_text in html
        assert "plotly" in html.casefold()
        assert 'id="ankieterm-project-graph"' in html
        assert (
            "project_graph_ui.png" in html
            or "project-graph-ui-snapshot" in html
            or "data:image/png" in html
            or "<svg" in html
        )
        assert "Lineage" in html
        assert "Input artifact classes" in html
        for key_name, path in payload["formats"].items():
            if key_name != "report_id":
                assert Path(path).exists()

    ankieter = projects.get(SAMPLE_PROJECT_IDS["ankieter"])
    assert ankieter and ankieter.template_key == "ankieter_full"
    assert ankieter.__class__ is ProjectGraph
    assert "ank_recipients" in ankieter.instances
    assert "ank_form" in ankieter.instances


def test_latest_public_output_propagates_stale_across_projects(sample_platform) -> None:
    runtime = sample_platform["runtime"]
    projects = sample_platform["projects"]
    rerun = runtime.run(
        SAMPLE_PROJECT_IDS["ankieter"],
        mode=ExecutionMode.FROM_NODE,
        from_instance_id="ank_collect",
    )
    assert rerun.status == RuntimeStatus.READY
    crm = projects.get(SAMPLE_PROJECT_IDS["crm_join"])
    assert crm is not None
    assert crm.instances["crm_source"].status == RuntimeStatus.READY
    assert crm.instances["crm_join"].status == RuntimeStatus.STALE
    assert crm.instances["crm_filter"].status == RuntimeStatus.STALE
    assert crm.instances["crm_group"].status == RuntimeStatus.STALE
    assert crm.instances["crm_report"].status == RuntimeStatus.STALE


def test_graph_component_has_accessible_fallback_and_no_innerhtml() -> None:
    from ankieterm_blocks import graph_component

    assert isinstance(graph_component.available(), bool)
    assert graph_component.diagnostic()
    frontend = (ROOT / "ankieterm_blocks" / "graph_component" / "frontend" / "build" / "index.html").read_text(encoding="utf-8")
    assert "innerHTML" not in frontend
    assert "textContent" in frontend
    assert "minimap" in frontend.casefold()
    assert "keydown" in frontend


def test_layout_exposes_library_and_generic_projects_without_survey_domain() -> None:
    for name in ("admin.json", "customer.json", "customer_restricted.json"):
        layout = json.loads((ROOT / "config" / "layouts" / name).read_text(encoding="utf-8"))
        top = layout["menu"]
        keys = [item["key"] for item in top]
        assert "block-library" in keys
        assert "projects" in keys
        assert not any(key in {"surveys", "survey-projects", "ankiety"} for key in keys)
        library = next(item for item in top if item["key"] == "block-library")
        assert len(library["children"]) >= 17
        assert all("survey" not in child["key"].casefold() for child in library["children"])
        projects = next(item for item in top if item["key"] == "projects")
        project_keys = {child["key"] for child in projects["children"]}
        assert project_keys == {"projects.workspace", "projects.map"}
