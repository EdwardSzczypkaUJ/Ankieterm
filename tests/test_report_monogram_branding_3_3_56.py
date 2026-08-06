from __future__ import annotations

import hashlib
import inspect
import json
import zipfile
from pathlib import Path

from survey_studio import reports as reports_module
from survey_studio.report_examples import (
    generate_sample_reports,
    install_sample_report_pack,
)
from survey_studio.reports import (
    _HTML_TEMPLATE,
    REPORT_MONOGRAM_FILENAME,
    REPORT_MONOGRAM_PATH,
    ReportBuilder,
    _display_datetime,
    _report_monogram_data_uri,
)
from survey_studio.studio import SurveyAnalyticsStudio

ROOT = Path(__file__).resolve().parents[1]
BRANDING_MANIFEST = ROOT / "assets" / "branding" / "branding_manifest.json"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _studio(tmp_path: Path) -> SurveyAnalyticsStudio:
    analysis = tmp_path / "analysis"
    analysis.mkdir(parents=True, exist_ok=True)
    return SurveyAnalyticsStudio(analysis)


def test_report_monogram_asset_matches_branding_manifest() -> None:
    manifest = json.loads(BRANDING_MANIFEST.read_text(encoding="utf-8"))
    assets = {item["id"]: item for item in manifest["assets"]}
    monogram = assets["report_monogram"]

    assert REPORT_MONOGRAM_PATH.is_file()
    assert REPORT_MONOGRAM_PATH.name == REPORT_MONOGRAM_FILENAME
    assert monogram["path"] == "assets/branding/ankieterm_monogram.png"
    assert _sha256(REPORT_MONOGRAM_PATH) == monogram["sha256"]
    assert _report_monogram_data_uri().startswith("data:image/png;base64,")


def test_report_renderers_have_approved_cover_contract() -> None:
    assert 'data-branding-asset="ankieterm_monogram"' in _HTML_TEMPLATE
    assert 'class="cover-title"' in _HTML_TEMPLATE
    assert 'class="cover-grid' in _HTML_TEMPLATE
    assert 'class="cover-text"' in _HTML_TEMPLATE
    assert 'class="cover-rule"' in _HTML_TEMPLATE
    assert "generated_at_display" in _HTML_TEMPLATE
    assert "grid-template-columns:minmax(0,1fr) 360px" in _HTML_TEMPLATE
    assert "width:340px; height:340px" in _HTML_TEMPLATE
    assert "background:rgba(255,255,255,.94)" not in _HTML_TEMPLATE
    assert "right:64px; top:38px" not in _HTML_TEMPLATE

    assert _HTML_TEMPLATE.index('class="cover-title"') < _HTML_TEMPLATE.index(
        'data-report-cover-section="description"'
    )
    assert _HTML_TEMPLATE.index(
        'data-report-cover-section="description"'
    ) < _HTML_TEMPLATE.index('class="cover-grid')

    docx_source = inspect.getsource(ReportBuilder._write_docx)
    reportlab_source = inspect.getsource(ReportBuilder._write_pdf_reportlab)
    assert "cover_table = document.add_table(rows=1, cols=2)" in docx_source
    assert docx_source.index("title_paragraph = document.add_heading") < (
        docx_source.index("cover_table = document.add_table")
    )
    assert "REPORT_MONOGRAM_FILENAME" in reportlab_source
    assert "report_brand_image" in reportlab_source
    assert '("BACKGROUND", (1, 0), (1, 0), colors.white)' not in reportlab_source


def test_report_datetime_is_human_friendly_but_machine_value_can_remain_iso() -> None:
    assert _display_datetime("2026-08-05T07:45:22Z") == "2026-08-05 07:45:22"
    assert _display_datetime("2026-08-05T09:45:22+02:00") == (
        "2026-08-05 07:45:22"
    )
    assert _display_datetime("2026-08-05 07:45:22") == "2026-08-05 07:45:22"


def test_generated_html_docx_manifest_and_bundle_include_monogram(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        ReportBuilder,
        "_write_pdf",
        staticmethod(lambda _report_dir, _rendered_html: None),
    )
    monkeypatch.setattr(
        reports_module,
        "utc_now",
        lambda: "2026-08-05T07:45:22Z",
    )

    studio = _studio(tmp_path)
    owner_id = "branding-test"
    install_sample_report_pack(
        studio,
        owner_id=owner_id,
        selected_keys=["employee_executive"],
    )
    generated = generate_sample_reports(
        studio,
        owner_id=owner_id,
        selected_keys=["employee_executive"],
        prefer_ai=False,
    )

    assert not generated.errors
    assert len(generated.reports_generated) == 1
    artifact = generated.reports_generated[0]
    report_dir = Path(artifact["directory"])
    html = Path(artifact["html"]).read_text(encoding="utf-8")

    assert 'data-branding-asset="ankieterm_monogram"' in html
    assert "data:image/png;base64," in html
    assert "2026-08-05 07:45:22" in html
    assert "2026-08-05T07:45:22" not in html
    assert "background:rgba(255,255,255,.94)" not in html
    assert html.index('class="cover-title"') < html.index(
        'data-report-cover-section="description"'
    )
    assert html.index(
        'data-report-cover-section="description"'
    ) < html.index('class="cover-grid')
    assert html.index('class="cover-grid') < html.index(
        'data-branding-asset="ankieterm_monogram"'
    )

    markdown = Path(artifact["markdown"]).read_text(encoding="utf-8")
    assert "2026-08-05 07:45:22" in markdown
    assert "2026-08-05T07:45:22" not in markdown

    copied_monogram = report_dir / "images" / REPORT_MONOGRAM_FILENAME
    assert copied_monogram.is_file()
    assert _sha256(copied_monogram) == _sha256(REPORT_MONOGRAM_PATH)

    manifest = json.loads(Path(artifact["manifest"]).read_text(encoding="utf-8"))
    assert manifest["created_at"] == "2026-08-05T07:45:22Z"
    assert manifest["created_at_display"] == "2026-08-05 07:45:22"
    assert manifest["branding"]["monogram"] == {
        "asset": "assets/branding/ankieterm_monogram.png",
        "report_copy": f"images/{REPORT_MONOGRAM_FILENAME}",
        "embedded_in_html": True,
    }
    assert manifest["artifacts"]["branding_monogram"] == (
        f"images/{REPORT_MONOGRAM_FILENAME}"
    )

    with zipfile.ZipFile(Path(artifact["bundle"])) as archive:
        names = set(archive.namelist())
        assert f"images/{REPORT_MONOGRAM_FILENAME}" in names
        assert archive.read(f"images/{REPORT_MONOGRAM_FILENAME}") == (
            REPORT_MONOGRAM_PATH.read_bytes()
        )

    docx_path = Path(str(artifact["docx"]))
    assert docx_path.is_file()
    with zipfile.ZipFile(docx_path) as archive:
        media = [
            name
            for name in archive.namelist()
            if name.startswith("word/media/")
        ]
        assert media
        expected_hash = _sha256(REPORT_MONOGRAM_PATH)
        assert any(
            hashlib.sha256(archive.read(name)).hexdigest() == expected_hash
            for name in media
        )
