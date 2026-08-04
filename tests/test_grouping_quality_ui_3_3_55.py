from __future__ import annotations

from pathlib import Path


def test_shared_grouping_quality_renderer_is_connected_to_all_required_views() -> None:
    root = Path(__file__).resolve().parents[1]
    helper = (root / "ui" / "grouping_quality.py").read_text(encoding="utf-8")
    gallery = (root / "ui" / "panels" / "artifact_gallery.py").read_text(encoding="utf-8")
    graph = (root / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    editor = (root / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    reporting = (root / "ankieterm_blocks" / "reporting.py").read_text(encoding="utf-8")

    assert "def render_grouping_quality(" in helper
    assert "grouping_metric_rows" in helper
    assert "Interpretation direction" in helper
    assert "Unavailability reason" in helper

    assert "from ui.grouping_quality import render_grouping_quality" in gallery
    assert "render_grouping_quality(" in gallery
    assert "from ui.grouping_quality import render_grouping_quality" in graph
    assert "render_grouping_quality(" in graph

    assert "from .grouping_quality import grouping_metric_rows" in editor
    assert "for metric in grouping_metric_rows(fitted.quality)" in editor
    assert 'id="ankieterm-grouping-quality"' in reporting
    assert '"grouping_quality": grouping_quality_contracts' in reporting


def test_v15_does_not_remove_existing_pdf_controls_or_final_export_order() -> None:
    root = Path(__file__).resolve().parents[1]
    gallery = (root / "ui" / "panels" / "artifact_gallery.py").read_text(encoding="utf-8")
    graph = (root / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    helper = (root / "ui" / "report_pdf_controls.py").read_text(encoding="utf-8")
    reporting = (root / "ankieterm_blocks" / "reporting.py").read_text(encoding="utf-8")

    assert "render_report_pdf_controls" in gallery
    assert "Download PDF" in graph or "render_report_pdf_controls" in graph
    assert "def render_report_pdf_controls(" in helper
    assert reporting.index("artifacts.html.write_text(rendered") < reporting.index(
        "finalize_rich_report_exports("
    )
    assert 'bundle["formats"]' in reporting
