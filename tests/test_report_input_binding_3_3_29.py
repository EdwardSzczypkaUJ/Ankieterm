from __future__ import annotations

import json
from pathlib import Path

from ankieterm_blocks.editor_support import profile_for

ROOT = Path(__file__).resolve().parents[1]


def test_report_editor_exposes_explicit_dataset_and_chart_binding_manager() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")

    assert "def _render_report_input_manager" in source
    assert "def _render_report_port_binding" in source
    assert "def _report_input_source_options" in source
    assert 'if definition.implementation == "report":' in source
    assert "self._render_report_input_manager(project, instance.instance_id)" in source
    assert "Report inputs" in source
    assert "Report.datasets" in source
    assert "Report.charts" in source
    assert "Connect selected output" in source
    assert "Create and connect a new Chart block" in source


def test_report_contract_accepts_multiple_datasets_and_charts() -> None:
    profile = profile_for("report")
    ports = {port.name: port for port in profile["input_ports"]}

    assert ports["datasets"].multiple is True
    assert ports["datasets"].required is True
    assert "dataset" in ports["datasets"].accepted_types()
    assert ports["charts"].multiple is True
    assert ports["charts"].required is False
    assert "chart" in ports["charts"].accepted_types()


def test_clustering_example_demonstrates_real_report_connections() -> None:
    path = ROOT / "examples" / "block_platform" / "catalog" / "projects" / "project_clustering_similarity.json"
    project = json.loads(path.read_text(encoding="utf-8"))["project"]
    connections = {
        (
            item["source_instance_id"],
            item["source_port"],
            item["target_instance_id"],
            item["target_port"],
        )
        for item in project["connections"]
    }

    assert ("cl_group", "grouped_dataset", "cl_report", "datasets") in connections
    assert ("cl_match", "matching", "cl_report", "datasets") in connections
    assert ("cl_chart", "chart", "cl_report", "charts") in connections
    assert ("cl_group", "model", "cl_report", "models") in connections
