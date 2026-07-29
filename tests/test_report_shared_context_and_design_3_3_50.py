from __future__ import annotations

from pathlib import Path

import pandas as pd

from ankieterm_blocks.config_contracts import validate_block_config
from ankieterm_blocks.report_design import (
    ReportDesignRequest,
    ReportDesignService,
    merge_report_blueprint,
)


ROOT = Path(__file__).resolve().parents[1]


def _grouped_frame() -> pd.DataFrame:
    frame = pd.DataFrame(
        {
            "age_band": ["18-24", "25-34", "18-24", "35-44", "25-34", "45-54", "35-44", "25-34"],
            "education_level": ["higher", "secondary", "higher", "higher", "secondary", "higher", "secondary", "higher"],
            "fav_place": ["mountains", "water", "forest", "mountains", "water", "forest", "water", "mountains"],
            "_group_id": [0, 1, 0, 2, 1, 2, 2, 1],
        }
    )
    frame.attrs.update(
        ankieterm_source_id="cl_group",
        ankieterm_source_port="grouped_dataset",
        ankieterm_artifact_type="grouped_dataset",
        ankieterm_group_column="_group_id",
    )
    return frame


def test_complete_report_design_works_in_manual_local_mode(tmp_path: Path) -> None:
    blueprint = ReportDesignService(tmp_path).generate(
        ReportDesignRequest(
            report_type="clustering",
            goal="Describe cluster sizes, profiles, quality and limitations.",
            assistance_mode="manual",
            prefer_ai=False,
            minimum_chart_count=4,
            maximum_chart_count=6,
        ),
        _grouped_frame(),
    )

    assert blueprint.source == "local"
    assert not blueprint.error
    assert 4 <= len(blueprint.config.get("charts") or []) <= 6
    assert any(
        chart.get("x") == "_group_id" or chart.get("color") == "_group_id"
        for chart in blueprint.config.get("charts") or []
    )


def test_report_blueprint_keeps_primary_grouped_dataset_selection(tmp_path: Path) -> None:
    current = {
        "report_type": "clustering",
        "primary_dataset_ref": "cl_group::grouped_dataset",
        "group_column": "_group_id",
        "title": "Manual title",
    }
    blueprint = ReportDesignService(tmp_path).generate(
        ReportDesignRequest(
            report_type="clustering",
            goal="Prepare a clustering report.",
            assistance_mode="manual",
            prefer_ai=False,
            minimum_chart_count=4,
            maximum_chart_count=6,
        ),
        _grouped_frame(),
    )

    merged = merge_report_blueprint(current, blueprint, replace=True)
    validated = validate_block_config("report", merged)

    assert validated["primary_dataset_ref"] == "cl_group::grouped_dataset"
    assert validated["group_column"] == "_group_id"
    assert validated["title"]
    assert len(validated["charts"]) >= 4


def test_complete_report_design_button_is_available_for_local_manual_mode() -> None:
    source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    marker = '_tr("Generate complete report design")'
    start = source.index(marker)
    fragment = source[start : start + 500]
    assert 'disabled=not bool(design_goal.strip() or preset_key)' in fragment
    assert 'assistant_mode == "manual"' not in fragment
