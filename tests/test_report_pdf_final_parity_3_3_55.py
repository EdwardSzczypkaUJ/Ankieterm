from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pandas as pd
from pypdf import PdfReader

from ankieterm_blocks.graph import GraphExporter
from ankieterm_blocks.models import ProjectExecution, ProjectGraph
from ankieterm_blocks.report_graph_snapshot import render_graph_component_payload
from ankieterm_blocks.report_pdf import render_final_html_pdf
from ankieterm_blocks.reporting import generate_rich_report
from ankieterm_blocks.storage import LibraryRepository, PlatformPaths
from ui.report_formats import resolve_report_format_path


def _pdf_text(path: Path) -> str:
    return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)



def test_generic_html_pdf_does_not_require_rich_report_sections(
    tmp_path: Path,
) -> None:
    html = tmp_path / "generic.html"
    html.write_text(
        "<html><meta charset='utf-8'><h1>Generic PDF</h1>"
        "<p>Zażółć gęślą jaźń.</p></html>",
        encoding="utf-8",
    )
    result = render_final_html_pdf(html)
    assert result.status == "READY", result.error
    assert result.parity_status == "NOT_REQUIRED"
    assert Path(str(result.path)).read_bytes().startswith(b"%PDF-")


def test_strict_final_report_mode_rejects_incomplete_html(
    tmp_path: Path,
) -> None:
    html = tmp_path / "incomplete-report.html"
    html.write_text(
        "<html><body><h1>Incomplete report</h1></body></html>",
        encoding="utf-8",
    )
    result = render_final_html_pdf(
        html,
        require_final_report=True,
    )
    assert result.status == "FAILED"
    assert result.parity_status == "FAILED"
    assert "ankieterm-report-quality" in result.error
    assert not html.with_suffix(".pdf").exists()

def test_staged_project_graph_frontend_produces_exact_report_snapshot(tmp_path: Path) -> None:
    result = render_graph_component_payload(
        nodes=[
            {
                "id": "source",
                "kind": "instance",
                "x": 100.0,
                "y": 80.0,
                "name": "Źródło CSV",
                "definition_id": "def_source",
                "definition_name": "DANE_PRZYKŁADOWE_V2",
                "type": "data_source",
                "version": "1",
                "version_mode": "PINNED",
                "status": "READY",
                "input_port_count": 0,
                "connected_input_port_count": 0,
                "output_port_count": 1,
                "materialized_output_count": 1,
                "consumer_count": 1,
                "definition_usage_count": 1,
                "local_override": False,
                "public_output": False,
                "ai_mode_label": "AI optional",
                "message": "",
                "progress": 1.0,
                "inputs": [],
                "outputs": [{"name": "dataset", "type": "dataset"}],
            },
            {
                "id": "report",
                "kind": "instance",
                "x": 100.0,
                "y": 350.0,
                "name": "Raport",
                "definition_id": "def_report",
                "definition_name": "Bogaty raport HTML/PDF",
                "type": "report",
                "version": "1",
                "version_mode": "PINNED",
                "status": "READY",
                "input_port_count": 1,
                "connected_input_port_count": 1,
                "output_port_count": 1,
                "materialized_output_count": 1,
                "consumer_count": 0,
                "definition_usage_count": 1,
                "local_override": True,
                "public_output": False,
                "ai_mode_label": "AI preferred",
                "message": "",
                "progress": 1.0,
                "inputs": [{"name": "datasets", "type": "dataset"}],
                "outputs": [{"name": "report", "type": "report"}],
            },
        ],
        edges=[
            {
                "id": "source-report",
                "source": "source",
                "target": "report",
                "source_port": "dataset",
                "target_port": "datasets",
                "label": "dataset · v1 · 229 records · PINNED",
                "status": "READY",
                "stale": False,
                "external": False,
            }
        ],
        output_path=tmp_path / "project_graph_ui.png",
        project_id="snapshot-test",
    )
    assert result.status == "READY", result.error
    path = Path(str(result.path))
    assert path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert path.stat().st_size > 1024
    assert result.node_count == 2
    assert result.edge_count == 1


def test_final_pdf_contains_ai_disclosure_exact_graph_and_lineage(tmp_path: Path) -> None:
    project = ProjectGraph(
        project_id="final-parity",
        name="Final parity",
        description="PDF must represent the final HTML.",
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
        frame=pd.DataFrame({"department": ["IT", "Sales"], "score": [5, 3]}),
        config={
            "title": "Końcowy raport PDF",
            "language": "pl",
            "generate_pdf": True,
            "auto_visualizations": False,
            "generate_narrative_on_run": False,
            "executive_summary": "FAKT: dwa rekordy.",
            "findings": ["FAKT: raport zawiera dwa rekordy."],
            "evidence": ["Dataset wejściowy."],
            "risks": ["Mała próbka."],
            "recommendations": ["Zweryfikować na większym zbiorze."],
            "ai_disclosure": [
                {
                    "operation": "Report narrative",
                    "requested": True,
                    "source": "ai",
                    "provider": "test-provider",
                    "model": "test-model",
                    "detail": "AI processing was used for the narrative.",
                }
            ],
        },
        exporter=GraphExporter(LibraryRepository(PlatformPaths(tmp_path))),
        input_summary={"datasets": 1},
    )

    html = html_path.read_text(encoding="utf-8")
    assert 'id="ankieterm-report-quality"' in html
    assert 'id="ankieterm-ai-disclosure"' in html
    assert 'id="ankieterm-project-graph"' in html
    assert (
        'class="project-graph-ui-snapshot"' in html
        or 'class="project-graph-svg"' in html
    )

    pdf_path = Path(str(bundle["formats"]["pdf"]))
    assert pdf_path.is_file()
    pdf_text = " ".join(_pdf_text(pdf_path).split())
    assert "Kontrola jakości raportu" in pdf_text
    assert "Użycie AI i automatyzacji" in pdf_text
    assert "Graf projektu i pochodzenie danych" in pdf_text
    assert "Lineage" in pdf_text

    manifest = json.loads(Path(str(bundle["manifest"])).read_text(encoding="utf-8"))
    assert manifest["final_export"]["html_sha256"] == hashlib.sha256(
        html_path.read_bytes()
    ).hexdigest()
    assert manifest["final_export"]["pdf"]["status"] == "READY"
    assert manifest["final_export"]["parity_status"] == "PASS"


def test_report_format_resolver_finds_sibling_pdf_for_existing_report(tmp_path: Path) -> None:
    html = tmp_path / "report.html"
    pdf = tmp_path / "report.pdf"
    html.write_text("<html><body>Report</body></html>", encoding="utf-8")
    pdf.write_bytes(b"%PDF-" + b"x" * 2048)
    assert resolve_report_format_path(
        {"html_path": str(html)},
        {},
        project_dir=tmp_path,
        format_name="pdf",
    ) == pdf


def test_pdf_download_controls_are_connected_to_all_report_views() -> None:
    root = Path(__file__).resolve().parents[1]
    helper = (root / "ui" / "report_pdf_controls.py").read_text(encoding="utf-8")
    gallery = (root / "ui" / "panels" / "artifact_gallery.py").read_text(
        encoding="utf-8"
    )
    project_graph = (
        root / "ui" / "panels" / "project_graph_panel.py"
    ).read_text(encoding="utf-8")
    library = (
        root / "ui" / "panels" / "block_library_panel.py"
    ).read_text(encoding="utf-8")

    assert "def render_report_pdf_controls(" in helper
    assert "Generate or refresh PDF from current HTML" in helper
    assert "Download PDF" in helper
    assert "refresh_report_pdf_from_html" in helper

    assert (
        "from ui.report_pdf_controls import render_report_pdf_controls"
        in gallery
    )
    assert gallery.count("render_report_pdf_controls(") >= 1

    assert (
        "render_report_pdf_controls(" in project_graph
        or (
            "resolve_report_format_path" in project_graph
            and "Download PDF" in project_graph
        )
    )
    assert (
        "render_report_pdf_controls(" in library
        or (
            "resolve_report_format_path" in library
            and "Download PDF" in library
        )
    )
