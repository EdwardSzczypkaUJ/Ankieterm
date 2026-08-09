from __future__ import annotations

import hashlib
import json
from pathlib import Path

from streamlit.testing.v1 import AppTest

from core.version import APP_AUTHOR, APP_AUTHOR_EMAIL, APP_VERSION
from survey_studio import __version__

ROOT = Path(__file__).resolve().parents[1]
BRANDING_ROOT = ROOT / "assets" / "branding"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def test_application_uses_one_version_source() -> None:
    assert APP_VERSION == "3.3.57"
    assert __version__ == APP_VERSION


def test_about_branding_manifest_matches_hero_asset() -> None:
    manifest = json.loads(
        (BRANDING_ROOT / "branding_manifest.json").read_text(encoding="utf-8")
    )
    assets = {item["id"]: item for item in manifest["assets"]}
    hero = BRANDING_ROOT / "ankieterm_about_hero.jpg"

    assert hero.is_file()
    assert assets["about_hero"]["path"] == (
        "assets/branding/ankieterm_about_hero.jpg"
    )
    assert _sha256(hero) == assets["about_hero"]["sha256"]


def test_about_panel_displays_current_software_version() -> None:
    app = AppTest.from_file(
        str(ROOT / "tests" / "_about_version_apptest_app.py"),
        default_timeout=30,
    ).run()
    assert not app.exception
    assert not app.error
    rendered = "\n".join(str(item.value) for item in app.markdown)
    assert "Software version" in rendered
    assert f"v{APP_VERSION}" in rendered
    assert APP_AUTHOR in rendered
    assert APP_AUTHOR_EMAIL in rendered
    assert 'data-about-section="headline"' in rendered
    assert 'data-about-column="content"' in rendered
    assert 'data-about-row="app-name"' in rendered
    assert 'data-about-row="software-version"' in rendered
    assert 'data-about-row="release-date"' in rendered
    assert 'data-about-row="author-card"' in rendered
    assert 'data-about-column="visual"' in rendered
    assert 'data-branding-asset="ankieterm_about_hero"' in rendered
    assert 'data-about-section="description"' in rendered
    assert "data:image/jpeg;base64," in rendered
    assert "data:image/svg+xml;base64," not in rendered

    headline_index = rendered.index('data-about-section="headline"')
    content_index = rendered.index('data-about-column="content"')
    visual_index = rendered.index('data-about-column="visual"')
    description_index = rendered.index('data-about-section="description"')

    assert headline_index < content_index < description_index
    assert headline_index < visual_index < description_index

    source = (ROOT / "ui" / "panels" / "about_panel.py").read_text(
        encoding="utf-8"
    )
    assert "ABOUT_COLUMN_WIDTHS = (1.0, 1.0)" in source
