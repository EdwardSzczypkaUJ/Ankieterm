from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
from pypdf import PdfReader

from ankieterm_blocks.graph import GraphExporter
from ankieterm_blocks.models import ProjectExecution, ProjectGraph
from ankieterm_blocks.reporting import generate_rich_report
from ankieterm_blocks.storage import LibraryRepository, PlatformPaths


def _pdf_text(path: Path) -> str:
    return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)


def _quality_contract() -> dict:
    return {
        "metric_contract_version": "ankieterm.grouping.metrics.v1",
        "evaluation_status": "READY",
        "metrics_complete": True,
        "cluster_count": 2,
        "noise_count": 0,
        "evaluated_records": 6,
        "engine": "kmeans",
        "algorithm": "kmeans",
        "source_instance_id": "grouping",
        "source_name": "Grupowanie KMeans",
        "metrics": {
            "silhouette": {
                "status": "READY",
                "value": 0.812345,
                "direction": "higher_is_better",
                "reason": "",
            },
            "calinski_harabasz": {
                "status": "READY",
                "value": 321.5,
                "direction": "higher_is_better",
                "reason": "",
            },
            "davies_bouldin": {
                "status": "READY",
                "value": 0.184,
                "direction": "lower_is_better",
                "reason": "",
            },
        },
    }


def test_grouping_quality_is_preserved_in_html_pdf_configuration_and_lineage(tmp_path: Path) -> None:
    project = ProjectGraph(
        project_id="grouping-quality-report",
        name="Grouping quality report",
        description="One canonical quality contract in all report formats.",
    )
    execution = ProjectExecution(
        project_id=project.project_id,
        project_revision=project.graph_revision,
        plan=[],
    )
    html_path, bundle = generate_rich_report(
        project_dir=tmp_path / "project",
        project=project,
        execution=execution,
        frame=pd.DataFrame(
            {
                "x": [0.0, 0.1, 0.2, 5.0, 5.1, 5.2],
                "_group_id": [0, 0, 0, 1, 1, 1],
            }
        ),
        config={
            "title": "Raport jakości grupowania",
            "language": "pl",
            "generate_pdf": True,
            "auto_visualizations": False,
            "generate_narrative_on_run": False,
            "executive_summary": "FAKT: utworzono dwie grupy.",
            "findings": ["FAKT: wszystkie trzy miary są dostępne."],
            "evidence": ["Wynik klocka grupowania."],
            "risks": ["Miary geometryczne nie zastępują walidacji domenowej."],
            "recommendations": ["Porównać wynik z alternatywną liczbą grup."],
            "grouping_quality": [_quality_contract()],
        },
        exporter=GraphExporter(LibraryRepository(PlatformPaths(tmp_path))),
        input_summary={"datasets": 1, "grouping_quality_contracts": 1},
    )

    html = html_path.read_text(encoding="utf-8")
    assert 'id="ankieterm-grouping-quality"' in html
    assert "Jakość grupowania" in html
    assert "Silhouette" in html
    assert "Calinski-Harabasz" in html
    assert "Davies-Bouldin" in html
    assert "0.812345" in html
    assert "321.5" in html
    assert "0.184" in html

    config = json.loads(Path(str(bundle["configuration"])).read_text(encoding="utf-8"))
    assert config["grouping_quality"][0]["metric_contract_version"] == "ankieterm.grouping.metrics.v1"
    assert config["grouping_quality"][0]["metrics_complete"] is True

    pdf_path = Path(str(bundle["formats"]["pdf"]))
    assert pdf_path.is_file()
    pdf_text = " ".join(_pdf_text(pdf_path).split())
    # PDF layout may wrap a compound metric name after the hyphen.  Normalise
    # that presentational line break before checking semantic parity.
    pdf_text = pdf_text.replace("- ", "-")
    assert "Jakość grupowania" in pdf_text
    assert "Silhouette" in pdf_text
    assert "Calinski-Harabasz" in pdf_text
    assert "Davies-Bouldin" in pdf_text
