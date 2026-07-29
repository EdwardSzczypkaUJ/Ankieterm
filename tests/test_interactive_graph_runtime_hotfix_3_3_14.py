from __future__ import annotations

import importlib.util
import json
import re
import shutil
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import plotly.express as px

from ankieterm_blocks.form_publication import FormResponseStore
from ankieterm_blocks.models import ExecutionMode, GraphViewState, RuntimeStatus, ViewportState
from ankieterm_blocks.project_management import ProjectManager
from ankieterm_blocks.runtime import ProjectRuntime
from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS, ensure_samples_installed, install_samples
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)
from survey_studio.charts import style_plotly_traces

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
    return paths, library, projects, artifacts, executions, runtime


def test_artifact_versions_for_multiple_outputs_use_one_repository_scan(tmp_path: Path, monkeypatch) -> None:
    _paths, _library, projects, artifacts, _executions, _runtime = _platform(tmp_path)
    calls = 0
    original = artifacts.list

    def counted(project_id: str):
        nonlocal calls
        calls += 1
        return original(project_id)

    monkeypatch.setattr(artifacts, "list", counted)
    versions = artifacts.next_versions(
        SAMPLE_PROJECT_IDS["clustering"],
        "cl_group",
        ["grouped_dataset", "model", "group_statistics"],
    )

    assert calls == 1
    assert versions == {
        "grouped_dataset": 1,
        "model": 1,
        "group_statistics": 1,
    }


def test_clustering_runtime_reports_post_computation_storage_progress(tmp_path: Path) -> None:
    _paths, _library, _projects, _artifacts, _executions, runtime = _platform(tmp_path)
    observed: list[tuple[str, float, str]] = []

    def update(execution, _project) -> None:
        for step in execution.steps.values():
            if step.status in {RuntimeStatus.RUNNING, RuntimeStatus.READY} and step.message:
                observed.append((step.instance_id, float(step.progress), str(step.message)))

    execution = runtime.run(
        SAMPLE_PROJECT_IDS["clustering"],
        mode=ExecutionMode.ALL,
        on_update=update,
    )

    assert execution.status == RuntimeStatus.READY, execution.error
    assert any("saving" in message.casefold() and progress >= 0.68 for _node, progress, message in observed)
    assert any("saved output" in message.casefold() and progress > 0.75 for _node, progress, message in observed)
    assert any("lineage" in message.casefold() and progress >= 0.93 for _node, progress, message in observed)
    assert all(step.progress == 1.0 for step in execution.steps.values() if step.status == RuntimeStatus.READY)


def test_chart_styling_never_leaves_default_black_data_traces() -> None:
    palette = ["#0077B6", "#00B4D8", "#FF6B6B", "#F9C74F"]
    frame = pd.DataFrame(
        {
            "category": ["A", "B", "C", "D"],
            "value": [2, 5, 3, 7],
            "score": [0.1, 0.4, 0.7, 1.0],
        }
    )

    bar = px.bar(frame, x="category", y="value")
    style_plotly_traces(bar, palette, dark=False)
    bar_colors = list(bar.data[0].marker.color)
    assert len(set(bar_colors)) >= 4
    assert not any(str(color).casefold() in {"black", "#000", "#000000"} for color in bar_colors)

    scatter = px.scatter(frame, x="value", y="score", color="score")
    style_plotly_traces(scatter, palette, dark=False)
    marker = scatter.data[0].marker
    assert list(marker.color) == frame["score"].tolist()
    assert marker.colorscale is not None
    assert "#000000" not in json.dumps(scatter.to_plotly_json()).casefold()


def test_ready_chart_catalog_uses_colorful_non_dark_themes() -> None:
    expected = {
        "def_chart.json": "sunset",
        "def_chart_client_matching_welcome_v2.json": "ocean",
        "def_chart_groups.json": "forest",
        "def_chart_pycaret.json": "pastel",
    }
    root = ROOT / "examples" / "block_platform" / "catalog" / "definitions"
    for name, style in expected.items():
        payload = json.loads((root / name).read_text(encoding="utf-8"))["definition"]
        assert payload["default_config"]["visual_style"] == style



def test_rich_report_rotates_explicit_colours_between_figures(tmp_path: Path) -> None:
    _paths, _library, _projects, artifacts, _executions, runtime = _platform(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["client_matching_manual"]
    execution = runtime.run(project_id, mode=ExecutionMode.ALL)
    assert execution.status == RuntimeStatus.READY, execution.error

    report_artifact = next(
        item for item in artifacts.list(project_id) if item.artifact_type == "report"
    )
    report_path = artifacts.projects.project_dir(project_id) / report_artifact.path
    html = report_path.read_text(encoding="utf-8")
    palette_hits = {
        color.upper()
        for color in re.findall(r'#[0-9A-Fa-f]{6}', html)
        if color.upper() in {
            "#2563EB",
            "#0D9488",
            "#F59E0B",
            "#E11D48",
            "#7C3AED",
            "#16A34A",
        }
    }
    assert len(palette_hits) >= 4, palette_hits
    assert '"marker":{"color":"#000000"' not in html.casefold()

def test_waiting_execution_persists_exact_fillable_publication(tmp_path: Path) -> None:
    _paths, _library, projects, _artifacts, _executions, runtime = _platform(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["ankieter"]

    waiting = runtime.run(project_id, mode=ExecutionMode.ALL)

    assert waiting.status == RuntimeStatus.WAITING
    details = waiting.waiting_details
    publication_id = str(details["publication_id"])
    snapshot = details["publication_snapshot"]
    assert snapshot["publication_id"] == publication_id
    fields = [
        field
        for section in snapshot["schema"]["sections"]
        for field in section.get("fields", [])
    ]
    assert fields

    stored = FormResponseStore(projects.project_dir(project_id)).load_publication(publication_id)
    assert stored is not None
    assert stored["publication_id"] == publication_id
    assert stored["schema"]["sections"]

    panel_source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    assert "waiting_match" in panel_source
    assert "inline=True" in panel_source
    assert "list_publications()" in panel_source
    run_branch = panel_source.index('if self.mode == "run":')
    assert panel_source.index("self._render_published_forms(current_project)", run_branch) < panel_source.index(
        "self._render_run_controls", run_branch
    )


def test_graph_canvas_has_direct_edit_actions_and_short_viewport_debounce() -> None:
    panel_source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    frontend = (
        ROOT / "ankieterm_blocks" / "graph_component" / "frontend" / "build" / "index.html"
    ).read_text(encoding="utf-8")

    assert "Project structure editor" in panel_source
    assert "Select a project block, then add, edit, connect, duplicate or remove it" in panel_source
    assert "Disconnect and remove block" in panel_source
    assert 'elif action == "edit"' in panel_source
    assert 'elif action == "open_add"' in panel_source
    assert 'elif action == "remove_request"' in panel_source
    assert 'id="addBlock"' in frontend
    assert 'id="editSelected"' in frontend
    assert 'id="duplicateSelected"' in frontend
    assert 'id="removeSelected"' in frontend
    assert "dblclick" in frontend
    assert "value('edit'" in frontend
    assert "value('open_add'" in frontend
    assert "value('remove_request'" in frontend
    assert "}),240)" in frontend


def test_definition_diagnostics_validate_each_project_once(tmp_path: Path, monkeypatch) -> None:
    _paths, library, projects, artifacts, executions, _runtime = _platform(tmp_path)
    manager = ProjectManager(library, projects, artifacts, executions)
    calls = 0
    original = manager.validator.validate

    def counted(project, *args, **kwargs):
        nonlocal calls
        calls += 1
        return original(project, *args, **kwargs)

    monkeypatch.setattr(manager.validator, "validate", counted)
    index = manager.definition_usage_diagnostics_index()

    project_count = len(projects.list_projects(include_archived=True))
    assert calls == project_count
    assert index
    assert "def_data_source_csv" in index


def test_menu_repository_signature_is_shared_within_one_build(tmp_path: Path, monkeypatch) -> None:
    fake_streamlit = types.ModuleType("streamlit")
    fake_streamlit.session_state = {}
    fake_sac = types.ModuleType("streamlit_antd_components")
    fake_sac.MenuItem = lambda *args, **kwargs: (args, kwargs)
    monkeypatch.setitem(sys.modules, "streamlit", fake_streamlit)
    monkeypatch.setitem(sys.modules, "streamlit_antd_components", fake_sac)

    spec = importlib.util.spec_from_file_location(
        "ankieterm_test_sac_menu_3314",
        ROOT / "core" / "sac_menu.py",
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    calls = 0

    def signature(_paths) -> str:
        nonlocal calls
        calls += 1
        return "revision-1"

    monkeypatch.setattr(module, "_repository_signature", signature)
    menu = module.SacMenu()
    menu._building_dynamic_menu = True
    paths = SimpleNamespace(base=tmp_path)

    assert menu._signature_for(paths) == "revision-1"
    assert menu._signature_for(paths) == "revision-1"
    assert calls == 1


def test_viewport_save_avoids_revision_rotation_for_fluid_pan_and_zoom(tmp_path: Path) -> None:
    projects = ProjectRepository(PlatformPaths(tmp_path))
    view = GraphViewState(
        project_id="project-view",
        viewport=ViewportState(x=10.0, y=20.0, zoom=0.85),
    )

    initial = projects.save_view(view)
    assert initial.view_revision == 1
    initial.viewport = ViewportState(x=140.0, y=-35.0, zoom=1.15)
    viewport_only = projects.save_view(initial, increment_revision=False)
    assert viewport_only.view_revision == 1
    persisted = projects.get_view("project-view")
    assert persisted is not None
    assert persisted.viewport.x == 140.0
    assert persisted.viewport.zoom == 1.15

    structural = projects.save_view(viewport_only)
    assert structural.view_revision == 2


def test_fast_sample_bootstrap_is_idempotent_and_repairs_missing_sentinel(tmp_path: Path) -> None:
    shutil.copytree(
        ROOT / "examples" / "block_platform" / "data",
        tmp_path / "examples" / "block_platform" / "data",
        dirs_exist_ok=True,
    )
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)

    first = ensure_samples_installed(library, projects)
    assert first["definitions"]
    assert first["projects"]
    assert ensure_samples_installed(library, projects) == {"definitions": [], "projects": []}

    sentinel = library.definition_dir("def_data_source_csv") / "index.json"
    sentinel.unlink()
    ensure_samples_installed(library, projects)
    assert sentinel.is_file()


def test_waiting_run_renders_the_required_form_immediately_and_on_the_next_route_pass() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    run_method = source[source.index("    def _run(") : source.index("    def _render_run_controls", source.index("    def _run("))]
    assert 'self.state.set("blocks.pending_waiting_execution_id", execution.execution_id)' in run_method
    assert "waiting-after-run::" in run_method
    assert "self._waiting_form_publication(project, execution)" in run_method
    assert "self._render_published_form(" in run_method
    assert "Execution is waiting for input. Complete the form below" in run_method

    route_start = source.index('if self.mode == "run":')
    route_end = source.index("# In the project workspace", route_start)
    route = source[route_start:route_end]
    assert route.index("self._render_published_forms(current_project)") < route.index("self._render_run_controls")


def test_rerun_helpers_do_not_swallow_streamlit_control_flow() -> None:
    for relative in (
        "ui/panels/project_graph_panel.py",
        "ui/panels/project_workspace_panel.py",
        "ui/panels/block_library_panel.py",
        "ankieterm_blocks/friendly_editors.py",
    ):
        source = (ROOT / relative).read_text(encoding="utf-8")
        assert 'rerun = getattr(st, "rerun", None)' in source
        assert "except Exception:\n            st.experimental_rerun()" not in source
