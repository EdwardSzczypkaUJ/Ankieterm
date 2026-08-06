from __future__ import annotations

import hashlib
import json
from pathlib import Path

from pypdf import PdfReader

from core.version import APP_AUTHOR, APP_AUTHOR_EMAIL, APP_NAME, APP_VERSION
from survey_studio.report_examples import sample_report_catalog

ROOT = Path(__file__).resolve().parents[1]
GALLERY = ROOT / "docs" / "examples" / "sample_reports"
CATALOG_PATH = GALLERY / "catalog.json"
README_PATH = GALLERY / "README.md"


def _catalog() -> dict[str, object]:
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def test_sample_report_pdf_gallery_matches_the_complete_catalog() -> None:
    catalog = _catalog()
    blueprints = sample_report_catalog()
    items = list(catalog["items"])

    assert catalog["format"] == "ankieterm.sample-report-pdf-gallery.v1"
    assert catalog["product"] == APP_NAME
    assert catalog["version"] == APP_VERSION == "3.3.56"
    assert catalog["author"] == APP_AUTHOR
    assert catalog["author_email"] == APP_AUTHOR_EMAIL
    assert catalog["count"] == len(blueprints) == 19
    assert [item["key"] for item in items] == [item.key for item in blueprints]
    assert [item["order"] for item in items] == list(range(1, 20))


def test_every_sample_pdf_is_readable_and_matches_its_manifest() -> None:
    for item in _catalog()["items"]:
        path = GALLERY / item["file"]
        raw = path.read_bytes()
        assert raw.startswith(b"%PDF-"), path
        assert len(raw) == item["size_bytes"], path
        assert hashlib.sha256(raw).hexdigest() == item["sha256"], path
        assert len(PdfReader(str(path)).pages) == item["pages"] > 0, path


def test_gallery_is_linked_from_release_documentation() -> None:
    gallery_readme = README_PATH.read_text(encoding="utf-8")
    for item in _catalog()["items"]:
        assert f"]({item['file']})" in gallery_readme

    documentation_links = {
        "README.md": "docs/examples/sample_reports/README.md",
        "examples/report_examples/README.md": "../../docs/examples/sample_reports/README.md",
        "docs/v3/README.md": "../examples/sample_reports/README.md",
        "RELEASE_NOTES_3.3.56.md": "docs/examples/sample_reports/README.md",
    }
    for relative, link in documentation_links.items():
        text = (ROOT / relative).read_text(encoding="utf-8")
        assert link in text, relative
