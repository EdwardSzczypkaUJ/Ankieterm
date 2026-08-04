from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pandas as pd

from ankieterm_blocks.graph import GraphExporter
from ankieterm_blocks.models import ProjectExecution, ProjectGraph
from ankieterm_blocks.report_pdf import (
    pdf_renderer_diagnostics,
    render_final_html_pdf,
)
from ankieterm_blocks.reporting import generate_rich_report
from ankieterm_blocks.storage import LibraryRepository, PlatformPaths
from ui.report_formats import resolve_report_format_path


def test_pdf_renderer_diagnostics_has_a_rich_backend() -> None:
    diagnostics = pdf_renderer_diagnostics()
    assert diagnostics["ready"], diagnostics


def test_direct_final_html_pdf_smoke(tmp_path: Path) -> None:
    image = tmp_path / "pixel.png"
    image.write_bytes(
        __import__("base64").b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwC"
            "AAAAC0lEQVR42mP8/x8AAusB9Y9Zl1sAAAAASUVORK5CYII="
        )
    )
    html = tmp_path / "smoke.html"
    html.write_text(
        """<!doctype html><html><head><meta charset="utf-8">
        <style>@page{size:A4;margin:15mm}body{font-family:sans-serif}</style>
        </head><body><h1>Ankieterm PDF</h1>
        <p>Zażółć gęślą jaźń.</p><img src="pixel.png">
        </body></html>""",
        encoding="utf-8",
    )
    result = render_final_html_pdf(html)
    assert result.status == "READY", result.error
    pdf = Path(str(result.path))
    assert pdf.read_bytes().startswith(b"%PDF-")
    assert pdf.stat().st_size > 1024


def test_final_rich_report_exports_pdf_and_synchronised_bundle(
    tmp_path: Path,
) -> None:
    project = ProjectGraph(
        project_id="pdf-report",
        name="PDF report",
        description="Final HTML to PDF export",
    )
    execution = ProjectExecution(
        project_id=project.project_id,
        project_revision=project.graph_revision,
        plan=[],
    )
    frame = pd.DataFrame(
        {"department": ["IT", "IT", "Sales"], "score": [5, 4, 3]}
    )
    html_path, bundle = generate_rich_report(
        project_dir=tmp_path / "project",
        project=project,
        execution=execution,
        frame=frame,
        config={
            "title": "Raport PDF",
            "language": "pl",
            "generate_pdf": True,
            "auto_visualizations": False,
            "generate_narrative_on_run": False,
            "executive_summary": "FAKT: trzy rekordy.",
            "findings": ["FAKT: dwa rekordy należą do IT."],
            "evidence": ["Dataset wejściowy."],
            "risks": ["Mała próbka."],
            "recommendations": ["Zweryfikować na większym zbiorze."],
        },
        exporter=GraphExporter(
            LibraryRepository(PlatformPaths(tmp_path))
        ),
        input_summary={"datasets": 1},
    )

    pdf_path = Path(str(bundle["pdf"]))
    assert html_path.is_file()
    assert pdf_path.is_file()
    assert pdf_path.read_bytes().startswith(b"%PDF-")
    assert pdf_path.stat().st_size > 1024
    assert bundle["pdf_export"]["status"] == "READY"

    manifest_path = Path(str(bundle["manifest"]))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["artifacts"]["pdf"] == pdf_path.name
    assert manifest["final_export"]["pdf"]["status"] == "READY"
    assert manifest["final_export"]["html_sha256"]

    archive_path = Path(str(bundle["bundle"]))
    with zipfile.ZipFile(archive_path) as archive:
        names = set(archive.namelist())
        assert "report.html" in names
        assert "report.pdf" in names
        assert "report_configuration.json" in names
        assert archive.read("report.html") == html_path.read_bytes()
        assert archive.read("report.pdf") == pdf_path.read_bytes()

    resolved = resolve_report_format_path(
        {"formats": bundle, "html_path": str(html_path)},
        {},
        project_dir=tmp_path,
        format_name="pdf",
    )
    assert resolved == pdf_path


def test_pdf_generation_can_be_disabled_without_stale_pdf(
    tmp_path: Path,
) -> None:
    project = ProjectGraph(project_id="no-pdf", name="No PDF")
    execution = ProjectExecution(
        project_id=project.project_id,
        project_revision=project.graph_revision,
        plan=[],
    )
    _html_path, bundle = generate_rich_report(
        project_dir=tmp_path / "project",
        project=project,
        execution=execution,
        frame=pd.DataFrame({"value": [1, 2]}),
        config={
            "title": "No PDF",
            "generate_pdf": False,
            "auto_visualizations": False,
            "generate_narrative_on_run": False,
        },
        exporter=GraphExporter(
            LibraryRepository(PlatformPaths(tmp_path))
        ),
    )
    assert bundle["pdf"] is None
    assert bundle["pdf_export"]["status"] == "DISABLED"
    with zipfile.ZipFile(Path(str(bundle["bundle"]))) as archive:
        assert "report.pdf" not in set(archive.namelist())
