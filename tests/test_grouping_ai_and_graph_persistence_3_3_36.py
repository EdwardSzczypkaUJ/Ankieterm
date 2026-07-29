from __future__ import annotations

from pathlib import Path

from ankieterm_blocks.graph import GraphExporter
from ankieterm_blocks.models import BlockInstance, GraphViewState, NodeViewState, ProjectGraph, ViewportState
from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository


ROOT = Path(__file__).parents[1]


def _instance(instance_id: str) -> BlockInstance:
    return BlockInstance(
        instance_id=instance_id,
        definition_id=f"def_{instance_id}",
        definition_version=1,
        name=instance_id,
    )


def test_record_grouping_is_a_native_friendly_editor_not_json_only() -> None:
    source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")

    assert '@register_block_editor("grouping")' in source
    assert "class GroupingBlockEditor" in source
    assert "return _grouping_editor(context.config, context.key_prefix, context.frame)" in source
    assert "Record Grouping Studio" in source
    assert "Clustering algorithm" in source
    assert "Distance measure" in source
    assert "Quality and outputs" in source
    assert "quality metrics" in source
    grouping_source = source[source.index("def _grouping_editor"): source.index("def _matching_editor")]
    assert "Normal users do not need to edit JSON." in grouping_source
    assert "Raw JSON remains an optional project-level expert" in grouping_source


def test_atomic_node_position_save_preserves_other_nodes_and_viewport(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)
    projects = ProjectRepository(paths)
    source = _instance("source")
    model = _instance("model")
    project = ProjectGraph(
        project_id="drag-merge",
        name="Drag merge",
        instances={source.instance_id: source, model.instance_id: model},
    )
    projects.create(project)
    initial = projects.save_view(
        GraphViewState(
            project_id=project.project_id,
            graph_revision=project.graph_revision,
            viewport=ViewportState(x=123.0, y=-45.0, zoom=1.25),
            nodes={
                source.instance_id: NodeViewState(x=80.0, y=90.0),
                model.instance_id: NodeViewState(x=500.0, y=330.0),
            },
        )
    )

    saved = projects.save_node_positions(
        project.project_id,
        {model.instance_id: {"x": 777.0, "y": 444.0}},
        graph_revision=project.graph_revision,
    )
    reloaded = projects.get_view(project.project_id)

    assert reloaded is not None
    assert saved.view_revision == initial.view_revision + 1
    assert reloaded.nodes[source.instance_id].x == 80.0
    assert reloaded.nodes[source.instance_id].y == 90.0
    assert reloaded.nodes[model.instance_id].x == 777.0
    assert reloaded.nodes[model.instance_id].y == 444.0
    assert reloaded.nodes[model.instance_id].manual is True
    assert reloaded.viewport == ViewportState(x=123.0, y=-45.0, zoom=1.25)


def test_manual_drag_position_survives_reconcile_and_reload(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    source = _instance("source")
    model = _instance("model")
    project = ProjectGraph(
        project_id="drag-reload",
        name="Drag reload",
        instances={source.instance_id: source, model.instance_id: model},
    )
    projects.create(project)
    projects.save_view(
        GraphViewState(
            project_id=project.project_id,
            graph_revision=project.graph_revision,
            nodes={
                source.instance_id: NodeViewState(x=80.0, y=80.0),
                model.instance_id: NodeViewState(x=80.0, y=310.0),
            },
        )
    )
    projects.save_node_positions(
        project.project_id,
        {model.instance_id: NodeViewState(x=913.0, y=527.0, manual=True)},
        graph_revision=project.graph_revision,
    )

    loaded = projects.get_view(project.project_id)
    assert loaded is not None
    reconciled, changed = GraphExporter(library).reconcile_view(project, loaded)

    assert changed is False
    assert reconciled.nodes[model.instance_id].x == 913.0
    assert reconciled.nodes[model.instance_id].y == 527.0
    assert reconciled.nodes[model.instance_id].manual is True

    projects.save_view(reconciled, increment_revision=False)
    reloaded = projects.get_view(project.project_id)
    assert reloaded is not None
    assert reloaded.nodes[model.instance_id].model_dump() == {
        "x": 913.0,
        "y": 527.0,
        "collapsed": False,
        "manual": True,
    }


def test_manual_positions_are_not_silently_rearranged_even_if_they_overlap(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    source = _instance("source")
    model = _instance("model")
    project = ProjectGraph(
        project_id="manual-overlap",
        name="Manual overlap",
        instances={source.instance_id: source, model.instance_id: model},
    )
    view = GraphViewState(
        project_id=project.project_id,
        graph_revision=project.graph_revision,
        layout_version=GraphExporter.LAYOUT_VERSION,
        nodes={
            source.instance_id: NodeViewState(x=250.0, y=180.0, manual=True),
            model.instance_id: NodeViewState(x=250.0, y=180.0, manual=True),
        },
    )

    reconciled, changed = GraphExporter(library).reconcile_view(project, view)

    assert changed is False
    assert reconciled.nodes[source.instance_id].x == 250.0
    assert reconciled.nodes[model.instance_id].x == 250.0
    assert reconciled.nodes[source.instance_id].manual is True
    assert reconciled.nodes[model.instance_id].manual is True


def test_frontend_drag_keeps_pointer_capture_and_commits_final_move() -> None:
    frontend = (
        ROOT
        / "ankieterm_blocks"
        / "graph_component"
        / "frontend"
        / "build"
        / "index.html"
    ).read_text(encoding="utf-8")

    pointermove = frontend[frontend.index("svg.addEventListener('pointermove'"): frontend.index("svg.addEventListener('pointerup'")]
    assert "refreshDraggedNode(n)" in pointermove
    assert "render()" not in pointermove
    assert "function finishDrag" in frontend
    assert "window.addEventListener('pointerup'" in frontend
    assert "window.addEventListener('pointercancel'" in frontend
    assert "lostpointercapture" in frontend
    assert "value('move'" in frontend
    assert "manual:true" in frontend
    assert "data-edge-id" in frontend
    assert "data-node-id" in frontend
