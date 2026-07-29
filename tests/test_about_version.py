from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

from core.version import APP_AUTHOR, APP_AUTHOR_EMAIL, APP_VERSION
from survey_studio import __version__

ROOT = Path(__file__).resolve().parents[1]


def test_application_uses_one_version_source() -> None:
    assert APP_VERSION == "3.3.52"
    assert __version__ == APP_VERSION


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
