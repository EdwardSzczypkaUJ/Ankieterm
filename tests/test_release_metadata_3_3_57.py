from __future__ import annotations

import json
import re
from pathlib import Path

from ankieterm_blocks.version import (
    BLOCK_PLATFORM_RELEASE_DATE,
    BLOCK_PLATFORM_VERSION,
)
from core.version import (
    APP_AUTHOR,
    APP_AUTHOR_EMAIL,
    APP_RELEASE_DATE,
    APP_VERSION,
)

ROOT = Path(__file__).resolve().parents[1]


def test_public_metadata_is_aligned_for_3_3_57() -> None:
    assert APP_VERSION == BLOCK_PLATFORM_VERSION == "3.3.57"
    assert APP_RELEASE_DATE == BLOCK_PLATFORM_RELEASE_DATE == "2026-08-07"
    assert APP_AUTHOR == "Edward Szczypka"
    assert APP_AUTHOR_EMAIL == "edward@szczypka.guru"

    metadata = json.loads(
        (ROOT / "config" / "app_metadata.json").read_text(encoding="utf-8")
    )
    assert metadata["version"] == APP_VERSION
    assert metadata["release_date"] == APP_RELEASE_DATE
    assert metadata["author"] == APP_AUTHOR
    assert metadata["author_email"] == APP_AUTHOR_EMAIL

    registry = json.loads(
        (ROOT / "config" / "documentation_registry.json").read_text(
            encoding="utf-8"
        )
    )
    assert registry["current_version"] == APP_VERSION


def test_distribution_metadata_uses_3_3_57() -> None:
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    citation = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")

    assert re.search(r'(?m)^version = "3\.3\.57"$', pyproject)
    assert 'version: "3.3.57"' in citation
    assert 'date-released: "2026-08-07"' in citation
    assert 'org.opencontainers.image.version="3.3.57"' in dockerfile
    assert "ankieterm-block-platform:3.3.57" in compose


def test_openai_report_gallery_3_3_56_is_preserved_for_stable_links() -> None:
    registry = json.loads(
        (ROOT / "config" / "documentation_registry.json").read_text(
            encoding="utf-8"
        )
    )
    required = {str(item.get("path") or ""): item for item in registry["required"]}
    readme = "docs/examples/projectgraph_ai_reports_3.3.56/README.md"
    catalog = "docs/examples/projectgraph_ai_reports_3.3.56/catalog.json"
    index = "docs/examples/projectgraph_ai_reports_3.3.56/index.html"

    assert readme in required
    assert catalog in required
    assert index in required
    assert required[readme]["version_policy"] == ""
    assert required[catalog]["version_policy"] == ""
    assert required[index]["version_policy"] == ""
