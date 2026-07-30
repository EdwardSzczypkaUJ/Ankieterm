from __future__ import annotations

import re
import shutil
from pathlib import Path

import plotly.io as pio

from ankieterm_blocks.config_contracts import validate_block_config
from ankieterm_blocks.models import ExecutionMode, RuntimeStatus
from ankieterm_blocks.runtime import ArtifactCodec, ProjectRuntime
from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS, install_samples
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)

ROOT = Path(__file__).resolve().parents[1]


def _platform(tmp_path: Path):
    shutil.copytree(
        ROOT / "examples" / "block_platform" / "data",
        tmp_path / "examples" / "block_platform" / "data",
        dirs_exist_ok=True,
    )
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    install_samples(library, projects)
    artifacts = ArtifactRepository(projects)
    executions = ExecutionRepository(projects)
    runtime = ProjectRuntime(library, projects, artifacts, executions)
    return projects, artifacts, runtime


def test_chart_config_has_real_readable_height() -> None:
    config = validate_block_config("chart", {})
    assert config["chart_height"] == 520
    assert validate_block_config("chart", {"chart_height": 760})["chart_height"] == 760


def test_chart_artifact_html_has_no_nested_card_scrollbars(tmp_path: Path) -> None:
    _projects, artifacts, runtime = _platform(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["clustering"]
    execution = runtime.run(project_id, mode=ExecutionMode.ALL)
    assert execution.status == RuntimeStatus.READY, execution.error

    artifact = next(item for item in artifacts.list(project_id) if item.artifact_type == "chart")
    payload = ArtifactCodec(artifacts).load(artifact).data
    assert isinstance(payload, dict)
    assert artifact.name == payload["dashboard_title"]
    assert payload["chart_height"] == 520
    assert len(payload["figures_json"]) >= 4

    html = str(payload["html"])
    assert "overflow:auto" not in html
    assert "overflow:hidden" in html
    graph_div = re.search(r'<div[^>]*class="plotly-graph-div"[^>]*>', html)
    assert graph_div is not None
    graph_tag = graph_div.group(0)
    assert re.search(r"height:\s*520px", graph_tag)
    assert re.search(r"width:\s*100%", graph_tag)
    assert ".plotly-graph-div{display:block!important;width:100%!important;height:520px!important" in html
    assert "@media(max-width:1240px){.ankieterm-chart-gallery{grid-template-columns:1fr}}" in html
    assert "Plotly.Plots.resize" in html

    for raw in payload["figures_json"]:
        figure = pio.from_json(raw)
        assert figure.layout.height == 520
        assert figure.layout.autosize is True
        assert int(figure.layout.margin.b or 0) >= 100


def test_results_gallery_uses_native_plotly_instead_of_chart_iframe() -> None:
    source = (ROOT / "ui" / "panels" / "artifact_gallery.py").read_text(encoding="utf-8")
    assert "def _render_chart_mapping" in source
    assert "st.plotly_chart(" in source
    assert "One chart at a time" in source
    assert "All charts vertically" in source
    assert "native view above is used inside Ankieterm" in source
    assert "height=760 if category == \"reports\" else 900" in source


def test_editor_preview_uses_one_full_width_chart_per_row() -> None:
    source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    assert "preview_columns = 1" in source
    assert '_tr("Chart height")' in source
    assert 'height=max(320, min(1000, int(result.get("chart_height") or 520)))' in source
