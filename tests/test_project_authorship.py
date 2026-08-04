from __future__ import annotations

import json
import tomllib
from pathlib import Path

from core.version import (
    APP_AUTHOR,
    APP_AUTHOR_EMAIL,
    APP_CONTACT,
    APP_COPYRIGHT,
    APP_NAME,
    APP_VERSION,
)
from survey_studio import __author__, __author_email__, __version__

ROOT = Path(__file__).resolve().parents[1]


def test_runtime_authorship_metadata_is_consistent() -> None:
    assert APP_AUTHOR == "Edward Szczypka"
    assert APP_AUTHOR_EMAIL == "edward@szczypka.guru"
    assert APP_CONTACT == "Edward Szczypka <edward@szczypka.guru>"
    assert APP_COPYRIGHT.endswith(APP_AUTHOR)
    assert __author__ == APP_AUTHOR
    assert __author_email__ == APP_AUTHOR_EMAIL
    assert __version__ == APP_VERSION


def test_distribution_metadata_contains_the_same_author() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = pyproject["project"]
    assert project["name"] == "ankieterm-block-platform"
    assert project["version"] == APP_VERSION
    assert project["authors"] == [{"name": APP_AUTHOR, "email": APP_AUTHOR_EMAIL}]
    assert project["maintainers"] == [{"name": APP_AUTHOR, "email": APP_AUTHOR_EMAIL}]

    metadata = json.loads((ROOT / "config" / "app_metadata.json").read_text(encoding="utf-8"))
    assert metadata["name"] == APP_NAME
    assert metadata["version"] == APP_VERSION
    assert metadata["author"] == APP_AUTHOR
    assert metadata["author_email"] == APP_AUTHOR_EMAIL

    legacy_config = json.loads((ROOT / "config" / "config.json").read_text(encoding="utf-8"))
    assert legacy_config["app"] == {"title": APP_NAME}

    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert f'org.opencontainers.image.authors="{APP_CONTACT}"' in dockerfile
    assert f'org.opencontainers.image.version="{APP_VERSION}"' in dockerfile

    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    minimal = (ROOT / "docker-compose.minimal.yml").read_text(encoding="utf-8")
    assert f"ankieterm-block-platform:{APP_VERSION}" in compose
    assert APP_CONTACT in compose
    assert f"ankieterm-block-platform:{APP_VERSION}-minimal" in minimal

    citation = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    assert APP_AUTHOR in citation
    assert APP_AUTHOR_EMAIL in citation
    assert f'version: "{APP_VERSION}"' in citation


def test_current_documentation_identifies_the_author() -> None:
    for relative in (
        "README.md",
        "AUTHOR.md",
        "NOTICE.md",
        f"README_DOSTAWA_{APP_VERSION}.md",
        f"INSTALLATION_{APP_VERSION}.md",
        f"RELEASE_NOTES_{APP_VERSION}.md",
        f"ADMIN_INTEGRITY_AND_DOCUMENTATION_VALIDATION_{APP_VERSION}.md",
        f"REPORT_QUALITY_AND_GRAPH_USABILITY_{APP_VERSION}.md",
        "ANKIETERM_BLOCK_PLATFORM_V3.md",
        f"ANKIETERM_{APP_VERSION}_TUTORIAL_RAPORT_KLASTERYZACJI_KROK_PO_KROKU.md",
        f"DISCORD_KROTKI_ANKIETERM_{APP_VERSION}.md",
    ):
        text = (ROOT / relative).read_text(encoding="utf-8")
        assert APP_AUTHOR in text, relative
        assert APP_AUTHOR_EMAIL in text, relative

