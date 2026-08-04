from __future__ import annotations

from pathlib import Path

from ankieterm_blocks.report_pdf import render_final_html_pdf


def test_wide_final_report_visuals_fit_a4_without_right_clipping(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("ANKIETERM_PDF_RENDERER", "playwright")
    html = tmp_path / "report.html"
    html.write_text(
        """<!doctype html><html><head><meta charset="utf-8"></head><body>
        <main style="width:1400px">
          <section id="ankieterm-report-quality"><h2>Kontrola jakości raportu</h2><p>PASS</p></section>
          <section id="ankieterm-ai-disclosure"><h2>Użycie AI i automatyzacji</h2>
            <table><tr><th>Operacja</th><th>Wynik</th></tr><tr><td>Raport</td><td>zewnętrzne AI</td></tr></table>
          </section>
          <section id="ankieterm-project-graph"><h2>Graf projektu i pochodzenie danych</h2>
            <div class="project-graph-svg" style="width:1600px">
              <svg width="1600" height="420" viewBox="0 0 1600 420">
                <rect x="0" y="0" width="1600" height="420" fill="#eef"/>
                <text x="40" y="80" font-size="32">ProjectGraph wide visual</text>
              </svg>
            </div>
            <h3>Lineage</h3><table><tr><th>Klocek</th></tr><tr><td>Report</td></tr></table>
          </section>
        </main></body></html>""",
        encoding="utf-8",
    )

    result = render_final_html_pdf(html, require_final_report=True)
    assert result.status == "READY", result.error
    details = result.parity_details or {}
    visual_fit = (details.get("dom_diagnostics") or {}).get("visualFit") or {}
    assert visual_fit.get("visualCount", 0) >= 1
    assert visual_fit.get("overflowCount") == 0, visual_fit
    assert Path(str(result.path)).read_bytes().startswith(b"%PDF-")


def test_broken_optional_image_does_not_block_strict_pdf(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("ANKIETERM_PDF_RENDERER", "playwright")
    html = tmp_path / "report.html"
    html.write_text(
        """<!doctype html><html><head><meta charset="utf-8"></head><body>
        <section id="ankieterm-report-quality"><h2>Kontrola jakości raportu</h2><p>PASS</p></section>
        <section id="ankieterm-ai-disclosure"><h2>Użycie AI i automatyzacji</h2>
          <table><tr><th>Operacja</th></tr><tr><td>external AI</td></tr></table>
        </section>
        <section id="ankieterm-project-graph"><h2>Graf projektu i pochodzenie danych</h2>
          <div class="project-graph-svg"><svg width="800" height="200" viewBox="0 0 800 200">
            <rect width="800" height="200" fill="#eef"/><text x="20" y="60">ProjectGraph</text>
          </svg></div><h3>Lineage</h3>
        </section>
        <img src="missing-optional-image.png" alt="optional stale image">
        </body></html>""",
        encoding="utf-8",
    )

    result = render_final_html_pdf(html, require_final_report=True)
    assert result.status == "READY", result.error
    resources = (result.parity_details or {}).get(
        "resource_diagnostics"
    ) or {}
    images = resources.get("images") or {}
    assert images.get("brokenCount") == 1, images
    assert Path(str(result.path)).stat().st_size > 1024



def test_offscreen_svg_measurement_helper_is_ignored_but_report_graph_is_checked(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """Plotly/browser measurement SVGs parked at -10000px are not report visuals."""

    monkeypatch.setenv("ANKIETERM_PDF_RENDERER", "playwright")
    html = tmp_path / "report.html"
    html.write_text(
        """<!doctype html><html><head><meta charset="utf-8"></head><body>
        <svg data-measurement-helper="true"
             style="position:absolute;left:-10000px;top:0;width:794px;height:16px"
             width="794" height="16"><text x="0" y="12">measure</text></svg>
        <section id="ankieterm-report-quality"><h2>Kontrola jakości raportu</h2><p>PASS</p></section>
        <section id="ankieterm-ai-disclosure"><h2>Użycie AI i automatyzacji</h2>
          <table><tr><th>Operacja</th></tr><tr><td>external AI</td></tr></table>
        </section>
        <section id="ankieterm-project-graph"><h2>Graf projektu i pochodzenie danych</h2>
          <div class="project-graph-svg"><svg width="1200" height="240" viewBox="0 0 1200 240">
            <rect width="1200" height="240" fill="#eef"/>
            <text x="20" y="60">ProjectGraph</text>
          </svg></div><h3>Lineage</h3>
        </section>
        </body></html>""",
        encoding="utf-8",
    )

    result = render_final_html_pdf(html, require_final_report=True)
    assert result.status == "READY", result.error
    visual_fit = (
        (result.parity_details or {}).get("dom_diagnostics") or {}
    ).get("visualFit") or {}
    assert visual_fit.get("overflowCount") == 0, visual_fit
    assert visual_fit.get("ignoredVisualCount", 0) >= 1, visual_fit
    assert any(
        item.get("reason") == "offscreen-measurement-helper"
        for item in visual_fit.get("ignoredVisuals") or []
    ), visual_fit
    assert Path(str(result.path)).read_bytes().startswith(b"%PDF-")
