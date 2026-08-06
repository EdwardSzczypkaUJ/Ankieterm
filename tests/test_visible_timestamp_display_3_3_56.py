from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from survey_studio.reports import _humanize_visible_html_timestamps

ROOT = Path(__file__).resolve().parents[1]


def _load_generator():
    path = ROOT / "scripts" / "generate_all_projectgraph_reports_3_3_56.py"
    spec = importlib.util.spec_from_file_location(
        "ankieterm_visible_timestamp_generator",
        path,
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_visible_timestamps_change_but_plotly_javascript_does_not() -> None:
    source = """
    <html><head>
      <script>new Date("2000-01-01T00:00:00.000Z")</script>
      <style>.x::after { content: "2001-02-03T04:05:06Z"; }</style>
    </head><body>
      <p>Wygenerowano: 2026-08-05T07:45:22Z</p>
    </body></html>
    """
    rendered, matches = _humanize_visible_html_timestamps(source)
    assert matches == ("2026-08-05T07:45:22Z",)
    assert "2026-08-05 07:45:22" in rendered
    assert '"2000-01-01T00:00:00.000Z"' in rendered
    assert '"2001-02-03T04:05:06Z"' in rendered


def test_gallery_validator_ignores_hidden_plotly_dates() -> None:
    module = _load_generator()
    source = """
    <html><head><script>const x = "2000-01-01T00:00:00.000Z";</script></head>
    <body><p>Gotowe 2026-08-05 07:45:22</p></body></html>
    """
    assert module.visible_iso_timestamps(source) == ()
    assert module.visible_iso_timestamps(
        "<p>2026-08-05T07:45:22Z</p>"
    ) == ("2026-08-05T07:45:22Z",)


def test_zip_name_keeps_full_release_directory(tmp_path: Path) -> None:
    module = _load_generator()
    root = tmp_path / "ANKIETERM_PROJECTGRAPH_REPORTS_3.3.56_20260805-125324"
    assert module.result_zip_path(root) == root.parent / (root.name + ".zip")
