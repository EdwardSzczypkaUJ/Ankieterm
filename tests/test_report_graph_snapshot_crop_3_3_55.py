from __future__ import annotations

from pathlib import Path

from PIL import Image

from ankieterm_blocks.report_graph_snapshot import render_graph_component_payload


def _node(node_id: str, y: float) -> dict[str, object]:
    return {
        "id": node_id,
        "kind": "instance",
        "x": 100.0,
        "y": y,
        "name": f"Node {node_id}",
        "definition_id": f"def_{node_id}",
        "definition_name": f"Definition {node_id}",
        "type": "block",
        "category": "block",
        "version": "1",
        "version_mode": "PINNED",
        "status": "READY",
        "input_count": 1,
        "output_count": 1,
        "input_port_count": 1,
        "connected_input_port_count": 1,
        "output_port_count": 1,
        "materialized_output_count": 1,
        "outgoing_connection_count": 1,
        "consumer_count": 1,
        "definition_usage_count": 1,
        "cross_project_consumer_project_count": 0,
        "local_override": False,
        "public_output": False,
        "ai_mode_label": "",
        "message": "",
        "progress": 1.0,
        "inputs": [],
        "outputs": [],
    }


def test_report_graph_snapshot_is_cropped_to_world_content(tmp_path: Path) -> None:
    nodes = [_node("a", 80.0), _node("b", 350.0), _node("c", 620.0)]
    edges = [
        {
            "id": "ab",
            "source": "a",
            "target": "b",
            "source_port": "dataset",
            "target_port": "dataset",
            "type": "artifact",
            "label": "dataset → dataset · PINNED",
            "version_mode": "PINNED",
            "status": "READY",
            "stale": False,
            "external": False,
        },
        {
            "id": "bc",
            "source": "b",
            "target": "c",
            "source_port": "dataset",
            "target_port": "dataset",
            "type": "artifact",
            "label": "dataset → dataset · PINNED",
            "version_mode": "PINNED",
            "status": "READY",
            "stale": False,
            "external": False,
        },
    ]
    result = render_graph_component_payload(
        nodes=nodes,
        edges=edges,
        output_path=tmp_path / "project_graph_ui.png",
        project_id="crop-test",
        width=1600,
        height=980,
    )

    assert result.status == "READY", result.error
    assert result.cropped is True
    assert result.source_width >= 1500
    assert 200 <= result.width < result.source_width * 0.65
    assert 300 <= result.height <= result.source_height
    assert "content-crop" in result.renderer

    path = Path(str(result.path))
    with Image.open(path) as image:
        assert image.width == result.width
        assert image.height == result.height
        assert image.width < 1100
