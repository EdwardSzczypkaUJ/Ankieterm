from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GALLERY = (
    ROOT
    / "docs"
    / "examples"
    / "projectgraph_ai_reports_3.3.56"
)
CATALOG = GALLERY / "catalog.json"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def test_documented_reports_include_processing_diagram_assets() -> None:
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    reports = list(catalog["reports"])

    assert catalog["project_count"] == len(reports) == 11

    for item in reports:
        html_path = GALLERY / item["html"]
        graph_path = GALLERY / item["graph_image"]

        assert html_path.is_file(), item["project_id"]
        assert graph_path.is_file(), item["project_id"]
        assert graph_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        assert graph_path.stat().st_size == item["graph_image_size_bytes"]
        assert _sha256(graph_path) == item["graph_image_sha256"]

        source = html_path.read_text(encoding="utf-8")
        assert "project_graph_ui.png" in source, item["project_id"]
        assert 'id="ankieterm-project-graph"' in source, item["project_id"]
