from __future__ import annotations

from pathlib import Path

from ankieterm_blocks.models import (
    Artifact,
    BlockDefinition,
    BlockInstance,
    Connection,
    PortSpec,
    ProjectGraph,
    PublicOutput,
    VersionMode,
)
from ankieterm_blocks.storage import ArtifactRepository, LibraryRepository, PlatformPaths, ProjectRepository
from ankieterm_blocks.ui_projection import GraphProjectionBuilder

ROOT = Path(__file__).resolve().parents[1]


def _publish(
    library: LibraryRepository,
    definition_id: str,
    *,
    inputs: list[PortSpec] | None = None,
    outputs: list[PortSpec] | None = None,
) -> BlockDefinition:
    library.create(
        BlockDefinition(
            definition_id=definition_id,
            block_type="test",
            category="test",
            name=definition_id,
            implementation="passthrough",
            input_ports=inputs or [],
            output_ports=outputs or [],
            default_config={},
        )
    )
    return library.publish(definition_id)


def _instance(instance_id: str, definition_id: str) -> BlockInstance:
    return BlockInstance(
        instance_id=instance_id,
        definition_id=definition_id,
        definition_version=1,
        version_mode=VersionMode.PINNED,
        name=instance_id,
    )


def test_graph_projection_reports_ports_artifacts_connections_and_real_definition_usages(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    artifacts = ArtifactRepository(projects)

    _publish(
        library,
        "source",
        outputs=[
            PortSpec(name="dataset", artifact_type="dataset"),
            PortSpec(name="schema", artifact_type="data_schema", required=False),
        ],
    )
    _publish(
        library,
        "filter",
        inputs=[PortSpec(name="dataset", artifact_type="dataset")],
        outputs=[PortSpec(name="dataset", artifact_type="dataset")],
    )

    public = PublicOutput(
        output_id="public-dataset",
        name="Public dataset",
        instance_id="source-a",
        port="dataset",
        artifact_type="dataset",
    )
    source_project = ProjectGraph(
        project_id="source-project",
        name="Source project",
        instances={
            "source-a": _instance("source-a", "source"),
            "filter-a": _instance("filter-a", "filter"),
        },
        connections=[
            Connection(
                source_instance_id="source-a",
                source_port="dataset",
                target_instance_id="filter-a",
                target_port="dataset",
            )
        ],
        public_outputs={public.output_id: public},
    )
    projects.create(source_project)

    # A second local use of the reusable source definition.
    projects.create(
        ProjectGraph(
            project_id="another-project",
            name="Another project",
            instances={"source-b": _instance("source-b", "source")},
        )
    )

    # A real cross-project consumer of the public output.
    projects.create(
        ProjectGraph(
            project_id="consumer-project",
            name="Consumer project",
            instances={"filter-b": _instance("filter-b", "filter")},
            connections=[
                Connection(
                    source_instance_id="external-source",
                    source_port="dataset",
                    source_project_id=source_project.project_id,
                    source_public_output_id=public.output_id,
                    target_instance_id="filter-b",
                    target_port="dataset",
                    version_mode=VersionMode.LATEST,
                )
            ],
        )
    )

    nodes, _edges = GraphProjectionBuilder(library, projects, artifacts).build(source_project)
    source_node = next(node for node in nodes if node["id"] == "source-a")
    filter_node = next(node for node in nodes if node["id"] == "filter-a")

    # Declared output ports must be visible before the first run.  They are not
    # the same thing as currently materialized artifacts.
    assert source_node["output_port_count"] == 2
    assert source_node["output_count"] == 2
    assert source_node["materialized_output_count"] == 0

    # Current graph consumers and reusable-definition usages are different,
    # explicit counters and neither is hard-coded to zero.
    assert source_node["outgoing_connection_count"] == 1
    assert source_node["cross_project_usage_count"] == 1
    assert source_node["cross_project_consumer_project_count"] == 1
    assert source_node["consumer_count"] == 2
    assert source_node["definition_usage_count"] == 2
    assert source_node["used_by_count"] == 2

    assert filter_node["input_port_count"] == 1
    assert filter_node["connected_input_port_count"] == 1
    assert filter_node["input_connection_count"] == 1
    assert filter_node["output_port_count"] == 1
    assert filter_node["definition_usage_count"] == 2

    artifacts.save(
        Artifact(
            artifact_id="artifact-dataset",
            artifact_type="dataset",
            project_id=source_project.project_id,
            instance_id="source-a",
            definition_id="source",
            definition_version=1,
            execution_id="run-1",
            output_port="dataset",
            artifact_version=1,
        )
    )
    nodes_after_run, _edges = GraphProjectionBuilder(library, projects, artifacts).build(source_project)
    source_after_run = next(node for node in nodes_after_run if node["id"] == "source-a")
    assert source_after_run["output_port_count"] == 2
    assert source_after_run["materialized_output_count"] == 1


def test_graph_frontend_distinguishes_output_ports_from_materialized_artifacts() -> None:
    frontend = (
        ROOT / "ankieterm_blocks" / "graph_component" / "frontend" / "build" / "index.html"
    ).read_text(encoding="utf-8")
    projection = (ROOT / "ankieterm_blocks" / "ui_projection.py").read_text(encoding="utf-8")
    panel = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")

    assert "output_port_count" in projection
    assert "materialized_output_count" in projection
    assert "definition_usage_count" in projection
    assert "consumer_count" in projection
    assert "cross_project_consumer_project_count" in projection

    assert "materialized_output_count" in frontend
    assert "definition_usage_count" in frontend
    assert "consumer_count" in frontend
    assert "${label('outputs','outputs')} ${outputPorts}" in frontend
    assert "outputs ${n.output_count||0}" not in frontend
    assert "labels=self._graph_labels()" in panel
    assert '"definition_usages": _tr("Definition usages")' in panel
