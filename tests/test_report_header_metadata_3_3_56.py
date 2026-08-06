from __future__ import annotations

import inspect

from core.version import APP_AUTHOR, APP_AUTHOR_EMAIL, APP_RELEASE_DATE, APP_VERSION
from survey_studio.reports import _HTML_TEMPLATE, ReportBuilder


def test_report_cover_metadata_is_stacked_and_canonical() -> None:
    assert 'data-report-metadata="stacked"' in _HTML_TEMPLATE
    for key in (
        "release-number",
        "release-date",
        "author",
        "contact",
        "generated-at",
        "dataset",
    ):
        assert f'data-report-meta="{key}"' in _HTML_TEMPLATE
    assert "{{ software_author }}" in _HTML_TEMPLATE
    assert "{{ software_author_email }}" in _HTML_TEMPLATE
    assert "<strong>Wygenerowano:</strong> {{ generated_at_display }} ·" not in _HTML_TEMPLATE

    source = inspect.getsource(ReportBuilder._write_docx)
    assert "Numer wydania:" in source
    assert "Data wydania:" in source
    assert "context['software_author']" in source
    assert "context['software_author_email']" in source


def test_canonical_author_and_release_constants() -> None:
    assert APP_VERSION
    assert APP_RELEASE_DATE
    assert APP_AUTHOR == "Edward Szczypka"
    assert APP_AUTHOR_EMAIL == "edward@szczypka.guru"

def test_description_is_full_width_before_metadata_brand_grid() -> None:
    description_marker = 'data-report-cover-section="description"'
    grid_marker = 'data-report-cover-section="metadata-brand"'

    assert 'data-report-cover-layout="full-width-description-metadata-brand"' in _HTML_TEMPLATE
    assert description_marker in _HTML_TEMPLATE
    assert grid_marker in _HTML_TEMPLATE
    assert _HTML_TEMPLATE.index(description_marker) < _HTML_TEMPLATE.index(grid_marker)
    assert "grid-template-columns:minmax(0,1fr) 360px" in _HTML_TEMPLATE
    assert "width:340px; height:340px" in _HTML_TEMPLATE
    assert "width:58mm; height:58mm" in _HTML_TEMPLATE

    docx_source = inspect.getsource(ReportBuilder._write_docx)
    assert docx_source.index("description_paragraph = document.add_paragraph") < (
        docx_source.index("cover_table = document.add_table")
    )
    assert "width=Inches(2.20)" in docx_source

    reportlab_source = inspect.getsource(ReportBuilder._write_pdf_reportlab)
    assert "cover_description_lines" in reportlab_source
    assert "cover_metadata_lines" in reportlab_source
    assert '("SPAN", (0, 1), (1, 1))' in reportlab_source
