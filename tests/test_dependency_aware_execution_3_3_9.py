from __future__ import annotations

import shutil
from pathlib import Path

from ankieterm_blocks.models import ExecutionMode, RuntimeStatus
from ankieterm_blocks.runtime import ProjectRuntime
from ankieterm_blocks.samples import install_samples
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)
from ankieterm_blocks.testing import submit_sample_form_response

ROOT = Path(__file__).resolve().parents[1]


def _platform(tmp_path: Path):
    base = tmp_path / "app"
    base.mkdir(parents=True)
    shutil.copytree(ROOT / "examples" / "block_platform", base / "examples" / "block_platform")
    paths = PlatformPaths(base)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    install_samples(library, projects)
    artifacts = ArtifactRepository(projects)
    executions = ExecutionRepository(projects)
    runtime = ProjectRuntime(library, projects, artifacts, executions)
    return projects, artifacts, runtime


def test_single_block_execution_runs_missing_upstream_dependencies_first(tmp_path: Path) -> None:
    projects, artifacts, runtime = _platform(tmp_path)

    preview = runtime.preview_plan(
        "project_ankieter_full",
        mode=ExecutionMode.SINGLE_NODE,
        from_instance_id="ank_filter",
    )

    assert preview.blockers == ()
    assert preview.target_nodes == ("ank_filter",)
    assert preview.plan[-1] == "ank_filter"
    assert "ank_chart" not in preview.plan
    assert "ank_report" not in preview.plan
    assert set(preview.prerequisite_nodes) == {
        "ank_form",
        "ank_recipients",
        "ank_rules",
        "ank_publish",
        "ank_collect",
        "ank_adapter",
        "ank_columns",
        "ank_values",
    }

    waiting = runtime.run(
        "project_ankieter_full",
        mode=ExecutionMode.SINGLE_NODE,
        from_instance_id="ank_filter",
    )

    assert waiting.status == RuntimeStatus.WAITING, waiting.error
    assert waiting.waiting_instance_id == "ank_collect"
    assert waiting.waiting_details["code"] == "FORM_RESPONSE_REQUIRED"
    assert waiting.plan == list(preview.plan)
    assert artifacts.latest_for_port("project_ankieter_full", "ank_publish", "publication") is not None
    assert artifacts.latest_for_port("project_ankieter_full", "ank_collect", "responses") is None

    _response, _publication, collectors = submit_sample_form_response(
        projects, artifacts, "project_ankieter_full"
    )
    assert collectors == ["ank_collect"]
    resumed_preview = runtime.preview_plan(
        "project_ankieter_full",
        mode=ExecutionMode.SINGLE_NODE,
        from_instance_id="ank_filter",
    )
    assert resumed_preview.plan == (
        "ank_collect",
        "ank_adapter",
        "ank_columns",
        "ank_values",
        "ank_filter",
    )
    execution = runtime.run(
        "project_ankieter_full",
        mode=ExecutionMode.SINGLE_NODE,
        from_instance_id="ank_filter",
    )

    assert execution.status == RuntimeStatus.READY, execution.error
    assert execution.plan == list(resumed_preview.plan)
    assert execution.final_artifact_ids
    final = artifacts.get("project_ankieter_full", execution.final_artifact_ids[0])
    assert final is not None
    assert final.instance_id == "ank_filter"
    assert final.output_port == "dataset"

    project = projects.get("project_ankieter_full")
    assert project is not None
    assert all(project.instances[node].status == RuntimeStatus.READY for node in execution.plan)


def test_ready_prerequisites_are_reused_and_stale_ones_are_recalculated(tmp_path: Path) -> None:
    projects, _artifacts, runtime = _platform(tmp_path)
    first = runtime.run("project_ankieter_full", mode=ExecutionMode.ALL)
    assert first.status == RuntimeStatus.WAITING, first.error
    _response, _publication, collectors = submit_sample_form_response(
        projects, _artifacts, "project_ankieter_full"
    )
    completed = runtime.run(
        "project_ankieter_full",
        mode=ExecutionMode.FROM_NODE,
        from_instance_id=collectors[0],
    )
    assert completed.status == RuntimeStatus.READY, completed.error

    ready_preview = runtime.preview_plan(
        "project_ankieter_full",
        mode=ExecutionMode.SINGLE_NODE,
        from_instance_id="ank_chart",
    )
    assert ready_preview.plan == ("ank_chart",)
    assert ready_preview.prerequisite_nodes == ()
    assert "ank_filter" in ready_preview.reused_prerequisite_nodes
    assert "ank_values" in ready_preview.reused_prerequisite_nodes

    project = projects.get("project_ankieter_full")
    assert project is not None
    project.instances["ank_filter"].status = RuntimeStatus.STALE
    projects.save(project, expected_revision=project.graph_revision, increment_revision=False)

    stale_preview = runtime.preview_plan(
        "project_ankieter_full",
        mode=ExecutionMode.SINGLE_NODE,
        from_instance_id="ank_chart",
    )
    assert stale_preview.plan == ("ank_filter", "ank_chart")
    assert stale_preview.prerequisite_nodes == ("ank_filter",)
    assert "ank_values" in stale_preview.reused_prerequisite_nodes


def test_run_from_node_adds_missing_sibling_branch_needed_by_downstream_report(tmp_path: Path) -> None:
    _projects, _artifacts, runtime = _platform(tmp_path)

    preview = runtime.preview_plan(
        "project_clustering_similarity",
        mode=ExecutionMode.FROM_NODE,
        from_instance_id="cl_match",
    )

    # cl_report consumes both cl_match and cl_chart. Starting from cl_match must
    # therefore schedule the sibling chart branch before the report as well.
    assert preview.target_nodes == ("cl_match", "cl_report")
    assert "cl_chart" in preview.prerequisite_nodes
    assert preview.plan.index("cl_chart") < preview.plan.index("cl_report")
    assert preview.plan.index("cl_group") < preview.plan.index("cl_chart")
    assert preview.blockers == ()


def test_run_screen_is_execution_only_and_editing_is_a_sibling_menu_action() -> None:
    panel = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    workspace = (ROOT / "ui" / "panels" / "project_workspace_panel.py").read_text(encoding="utf-8")
    menu = (ROOT / "core" / "sac_menu.py").read_text(encoding="utf-8")

    run_branch = panel.index('if self.mode == "run":')
    read_only_graph = panel.index("execution_view=True", run_branch)
    branch_return = panel.index("            return", read_only_graph)
    editor_interface = panel.index("if self.interface_mode is not None:", branch_return)
    assert run_branch < read_only_graph < branch_return < editor_interface
    assert "Execution graph (read-only)" in panel
    assert "Run a selected block or flow" in panel
    assert "Run step with prerequisites" in panel
    assert panel.count("self.runtime.preview_plan(") >= 2

    run_workspace_branch = workspace.index('elif view_mode == "run":')
    run_workspace_end = workspace.index('elif view_mode == "results":', run_workspace_branch)
    assert 'mode="run"' in workspace[run_workspace_branch:run_workspace_end]
    assert 'interface_mode="canvas"' not in workspace[run_workspace_branch:run_workspace_end]
    assert '"graph": _tr("Edit graph and blocks")' in workspace
    assert '"forms": _tr("Edit table, tree and friendly forms")' in workspace
    assert 'if self.embedded:' in panel
    assert 'graph_mode = GraphMode.LINEAGE if self.mode == "lineage" else GraphMode.DESIGN' in panel
    assert 'if not self.embedded and graph_mode == GraphMode.EXECUTION' in panel

    graph_action = menu.index('action("graph", "Edit graph and blocks", "diagram-3")')
    forms_action = menu.index('action("forms", "Edit table, tree and friendly forms", "list-task")')
    run_action = menu.index('action("run", "Run project", "play-circle")')
    published_action = menu.index('action("published_forms", "Published forms and responses", "ui-checks")')
    assert graph_action < forms_action < run_action < published_action


def test_partial_execution_keeps_whole_project_status_and_noop_preserves_final_artifacts(tmp_path: Path) -> None:
    projects, _artifacts, runtime = _platform(tmp_path)

    waiting = runtime.run(
        "project_ankieter_full",
        mode=ExecutionMode.SINGLE_NODE,
        from_instance_id="ank_filter",
    )
    assert waiting.status == RuntimeStatus.WAITING, waiting.error
    _response, _publication, collectors = submit_sample_form_response(
        projects, _artifacts, "project_ankieter_full"
    )
    partial = runtime.run(
        "project_ankieter_full",
        mode=ExecutionMode.SINGLE_NODE,
        from_instance_id="ank_filter",
    )
    assert partial.status == RuntimeStatus.READY, partial.error
    project = projects.get("project_ankieter_full")
    assert project is not None
    assert project.status != RuntimeStatus.READY
    assert project.final_artifact_ids == []

    complete = runtime.run(
        "project_ankieter_full",
        mode=ExecutionMode.FROM_NODE,
        from_instance_id=collectors[0],
    )
    assert complete.status == RuntimeStatus.READY, complete.error
    project = projects.get("project_ankieter_full")
    assert project is not None
    final_before = list(project.final_artifact_ids)
    assert final_before

    noop_preview = runtime.preview_plan(
        "project_ankieter_full",
        mode=ExecutionMode.PENDING_AND_STALE,
    )
    assert noop_preview.plan == ()

    noop = runtime.run(
        "project_ankieter_full",
        mode=ExecutionMode.PENDING_AND_STALE,
    )
    assert noop.status == RuntimeStatus.READY
    assert noop.plan == []
    assert noop.final_artifact_ids == final_before
    project = projects.get("project_ankieter_full")
    assert project is not None
    assert project.status == RuntimeStatus.READY
    assert project.final_artifact_ids == final_before
