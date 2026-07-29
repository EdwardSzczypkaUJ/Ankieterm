from __future__ import annotations

from pathlib import Path

from ankieterm_blocks.graph import GraphExporter
from ankieterm_blocks.models import (
    BlockInstance,
    Connection,
    GraphViewState,
    NodeViewState,
    ProjectGraph,
)
from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository


def _instance(instance_id: str, name: str) -> BlockInstance:
    return BlockInstance(
        instance_id=instance_id,
        definition_id=f"def_{instance_id}",
        definition_version=1,
        name=name,
    )


def _overlap(exporter: GraphExporter, left: NodeViewState, right: NodeViewState) -> bool:
    return exporter._positions_overlap(left, right)


def test_auto_layout_keeps_disconnected_nodes_in_project_insertion_order(tmp_path: Path) -> None:
    library = LibraryRepository(PlatformPaths(tmp_path))
    # The second identifier deliberately sorts before the first.  Older layout
    # code sorted ids and assigned the new block the first block's old position.
    source = _instance("z-source", "Source")
    model = _instance("a-model", "Model")
    project = ProjectGraph(
        project_id="layout-order",
        name="Layout order",
        instances={source.instance_id: source, model.instance_id: model},
    )

    exporter = GraphExporter(library)
    view = exporter.auto_layout(project)

    assert view.nodes[source.instance_id].x < view.nodes[model.instance_id].x
    assert not _overlap(exporter, view.nodes[source.instance_id], view.nodes[model.instance_id])


def test_reconcile_repairs_two_nodes_saved_on_top_of_each_other(tmp_path: Path) -> None:
    library = LibraryRepository(PlatformPaths(tmp_path))
    source = _instance("source", "Source")
    model = _instance("model", "Model")
    project = ProjectGraph(
        project_id="overlap-repair",
        name="Overlap repair",
        instances={source.instance_id: source, model.instance_id: model},
    )
    stale = GraphViewState(
        project_id=project.project_id,
        graph_revision=project.graph_revision,
        layout_version=2,
        nodes={
            source.instance_id: NodeViewState(x=80, y=80),
            model.instance_id: NodeViewState(x=80, y=80),
        },
    )

    exporter = GraphExporter(library)
    repaired, changed = exporter.reconcile_view(project, stale)

    assert changed is True
    assert repaired.layout_version == exporter.LAYOUT_VERSION
    assert repaired.nodes[source.instance_id].x == 80
    assert repaired.nodes[source.instance_id].y == 80
    assert not _overlap(exporter, repaired.nodes[source.instance_id], repaired.nodes[model.instance_id])


def test_reconcile_places_missing_node_without_covering_manual_node(tmp_path: Path) -> None:
    library = LibraryRepository(PlatformPaths(tmp_path))
    source = _instance("source", "Source")
    model = _instance("model", "Model")
    project = ProjectGraph(
        project_id="missing-position",
        name="Missing position",
        instances={source.instance_id: source, model.instance_id: model},
    )
    # Only the source has a saved position.  The model's automatic slot must be
    # selected from the remaining free row rather than hidden under the source.
    stale = GraphViewState(
        project_id=project.project_id,
        graph_revision=project.graph_revision - 1,
        nodes={source.instance_id: NodeViewState(x=80, y=80)},
    )

    exporter = GraphExporter(library)
    repaired, changed = exporter.reconcile_view(project, stale)

    assert changed is True
    assert set(repaired.nodes) == {source.instance_id, model.instance_id}
    assert not _overlap(exporter, repaired.nodes[source.instance_id], repaired.nodes[model.instance_id])


def test_connected_source_and_model_remain_vertical_and_distinct(tmp_path: Path) -> None:
    library = LibraryRepository(PlatformPaths(tmp_path))
    source = _instance("source", "Source")
    model = _instance("model", "Model")
    project = ProjectGraph(
        project_id="vertical-layout",
        name="Vertical layout",
        instances={source.instance_id: source, model.instance_id: model},
        connections=[
            Connection(
                source_instance_id=source.instance_id,
                source_port="dataset",
                target_instance_id=model.instance_id,
                target_port="dataset",
            )
        ],
    )

    exporter = GraphExporter(library)
    view = exporter.auto_layout(project)

    assert view.nodes[model.instance_id].y > view.nodes[source.instance_id].y
    assert not _overlap(exporter, view.nodes[source.instance_id], view.nodes[model.instance_id])


def test_repaired_view_persists_and_survives_reload(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    source = _instance("source", "Source")
    model = _instance("model", "Model")
    project = ProjectGraph(
        project_id="persisted-repair",
        name="Persisted repair",
        instances={source.instance_id: source, model.instance_id: model},
    )
    projects.create(project)
    projects.save_view(
        GraphViewState(
            project_id=project.project_id,
            graph_revision=project.graph_revision,
            layout_version=2,
            nodes={
                source.instance_id: NodeViewState(x=80, y=80),
                model.instance_id: NodeViewState(x=80, y=80),
            },
        )
    )

    exporter = GraphExporter(library)
    loaded = projects.get_view(project.project_id)
    assert loaded is not None
    repaired, changed = exporter.reconcile_view(project, loaded)
    assert changed is True
    saved = projects.save_view(repaired)
    reloaded = projects.get_view(project.project_id)

    assert reloaded is not None
    assert reloaded.view_revision == saved.view_revision
    assert not _overlap(exporter, reloaded.nodes[source.instance_id], reloaded.nodes[model.instance_id])


def test_manual_non_overlapping_positions_are_preserved_exactly(tmp_path: Path) -> None:
    library = LibraryRepository(PlatformPaths(tmp_path))
    source = _instance("source", "Source")
    model = _instance("model", "Model")
    project = ProjectGraph(
        project_id="manual-layout",
        name="Manual layout",
        instances={source.instance_id: source, model.instance_id: model},
    )
    manual = GraphViewState(
        project_id=project.project_id,
        graph_revision=project.graph_revision,
        layout_version=GraphExporter.LAYOUT_VERSION,
        nodes={
            source.instance_id: NodeViewState(x=137.0, y=211.0),
            model.instance_id: NodeViewState(x=731.0, y=456.0),
        },
    )

    repaired, changed = GraphExporter(library).reconcile_view(project, manual)

    assert changed is False
    assert repaired.nodes[source.instance_id].x == 137.0
    assert repaired.nodes[source.instance_id].y == 211.0
    assert repaired.nodes[model.instance_id].x == 731.0
    assert repaired.nodes[model.instance_id].y == 456.0


def test_viewport_only_save_cannot_overwrite_newer_manual_node_positions(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)
    projects = ProjectRepository(paths)
    source = _instance("source", "Source")
    project = ProjectGraph(
        project_id="viewport-merge",
        name="Viewport merge",
        instances={source.instance_id: source},
    )
    projects.create(project)

    moved = projects.save_view(
        GraphViewState(
            project_id=project.project_id,
            graph_revision=project.graph_revision,
            nodes={source.instance_id: NodeViewState(x=640.0, y=380.0)},
        )
    )
    stale_viewport_callback = GraphViewState(
        project_id=project.project_id,
        graph_revision=project.graph_revision,
        view_revision=moved.view_revision - 1,
        nodes={source.instance_id: NodeViewState(x=80.0, y=80.0)},
    )
    stale_viewport_callback.viewport.x = 125.0
    stale_viewport_callback.viewport.y = -35.0
    stale_viewport_callback.viewport.zoom = 1.2

    projects.save_view(stale_viewport_callback, increment_revision=False)
    reloaded = projects.get_view(project.project_id)

    assert reloaded is not None
    assert reloaded.nodes[source.instance_id].x == 640.0
    assert reloaded.nodes[source.instance_id].y == 380.0
    assert reloaded.viewport.x == 125.0
    assert reloaded.viewport.y == -35.0
    assert reloaded.viewport.zoom == 1.2
    assert reloaded.view_revision == moved.view_revision


def test_graph_frontend_does_not_replace_move_event_with_click_event() -> None:
    frontend = (
        Path(__file__).parents[1]
        / "ankieterm_blocks"
        / "graph_component"
        / "frontend"
        / "build"
        / "index.html"
    ).read_text(encoding="utf-8")

    assert "suppressClickNode" in frontend
    assert "completed.moved" in frontend
    assert "value('move'" in frontend
    assert "performance.now()<suppressClickUntil" in frontend
