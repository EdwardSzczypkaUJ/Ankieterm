from __future__ import annotations

import hashlib
import json
import re
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GALLERY = ROOT / "docs" / "examples" / "projectgraph_ai_reports_3.3.56"
CATALOG_PATH = GALLERY / "catalog.json"
README_PATH = GALLERY / "README.md"

EXPECTED_IDS = {
    "project_ai_customer_matching_no_form",
    "project_ai_customer_segmentation",
    "project_ai_data_quality_audit",
    "project_ai_operational_kpi",
    "project_ankieter_full",
    "project_client_matching_manual_welcome_v2",
    "project_client_matching_welcome_v2",
    "project_clustering_similarity",
    "project_filter_tree_analysis",
    "project_pycaret_lesson",
    "project_responses_crm",
}
HIDDEN = {"script", "style", "template", "noscript"}
ISO_T = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}")


class VisibleText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.depth = 0

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        if tag.casefold() in HIDDEN:
            self.depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.casefold() in HIDDEN and self.depth:
            self.depth -= 1

    def handle_data(self, data: str) -> None:
        if not self.depth:
            self.parts.append(data)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _catalog() -> dict[str, object]:
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def test_documented_projectgraph_ai_catalog_is_complete() -> None:
    catalog = _catalog()
    reports = list(catalog["reports"])

    assert catalog["format"] == "ankieterm.projectgraph-ai-report-gallery.v1"
    assert catalog["version"] == "3.3.56"
    assert str(catalog["provider"]).casefold() == "openai"
    assert catalog["project_count"] == len(reports) == 11
    assert catalog["canonical_catalog_project_count"] == 7
    assert catalog["ai_live_project_count"] == 4
    assert catalog["reports_with_test_input"] == 2
    assert {item["project_id"] for item in reports} == EXPECTED_IDS


def test_every_documented_report_has_final_html_and_pdf() -> None:
    for item in _catalog()["reports"]:
        html_path = GALLERY / item["html"]
        pdf_path = GALLERY / item["pdf"]

        assert html_path.is_file(), item["project_id"]
        assert pdf_path.is_file(), item["project_id"]
        assert html_path.stat().st_size == item["html_size_bytes"]
        assert pdf_path.stat().st_size == item["pdf_size_bytes"]
        assert _sha256(html_path) == item["html_sha256"]
        assert _sha256(pdf_path) == item["pdf_sha256"]
        assert pdf_path.read_bytes().startswith(b"%PDF-")

        source = html_path.read_text(encoding="utf-8")
        for marker in (
            'data-report-cover-layout="full-width-description-metadata-brand"',
            'data-branding-asset="ankieterm_monogram"',
            'data-report-meta="release-number"',
            'data-report-meta="release-date"',
            'data-report-meta="author"',
            'data-report-meta="contact"',
            'data-report-meta="generated-at"',
            'data-report-meta="dataset"',
            "Edward Szczypka",
            "edward@szczypka.guru",
            "v3.3.56",
        ):
            assert marker.casefold() in source.casefold(), (
                item["project_id"],
                marker,
            )

        parser = VisibleText()
        parser.feed(source)
        assert not ISO_T.search("\n".join(parser.parts))


def test_documentation_readme_links_all_reports() -> None:
    readme = README_PATH.read_text(encoding="utf-8")
    for item in _catalog()["reports"]:
        assert f"]({item['html']})" in readme
        assert f"]({item['pdf']})" in readme
