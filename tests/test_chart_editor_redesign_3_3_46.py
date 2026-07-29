from __future__ import annotations

from pathlib import Path

import pandas as pd

from ankieterm_blocks.chart_design import (
    chart_quick_editor_rows,
    chart_specs_from_quick_editor,
    complete_chart_plan,
    repair_chart_spec,
)
from survey_studio.charts import ChartService
from survey_studio.domain import ChartSpec


ROOT = Path(__file__).resolve().parents[1]


def _frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "age_band": ["18-24", "25-34", "25-34", "35-44"],
            "education_level": ["średnie", "wyższe", "wyższe", "średnie"],
            "fav_place": ["góry", "woda", "las", "góry"],
            "score": [1.0, 2.5, 3.0, 4.5],
            "income": [1000, 2000, 2500, 4000],
        }
    )


def test_incomplete_ai_bar_gets_real_x_and_is_executable() -> None:
    frame = _frame()
    repaired, warnings = repair_chart_spec(
        {"title": "Segment overview", "chart_type": "bar", "aggregation": "count"},
        frame,
    )
    assert repaired["x"] in frame.columns
    assert repaired["aggregation"] == "count"
    assert warnings
    figure = ChartService().build(frame, ChartSpec.model_validate(repaired))
    assert figure.data


def test_sparse_ai_plan_is_repaired_and_supplemented() -> None:
    frame = _frame()
    local = ChartService().recommend(frame, max_charts=6)
    completion = complete_chart_plan(
        [{"title": "Only one vague chart", "chart_type": "bar"}],
        frame,
        local_suggestions=local,
        minimum=4,
        maximum=6,
    )
    assert len(completion.specs) >= 4
    assert completion.supplemented_count >= 1
    signatures = {
        (item["chart_type"], item.get("x"), item.get("y"), item.get("color"), item["aggregation"])
        for item in completion.specs
    }
    assert len(signatures) == len(completion.specs)
    for item in completion.specs:
        ChartService().build(frame, ChartSpec.model_validate(item))


def test_invalid_scatter_is_converted_to_executable_view() -> None:
    frame = pd.DataFrame({"category": ["A", "B", "A"]})
    repaired, warnings = repair_chart_spec(
        {"chart_type": "scatter", "title": "Bad scatter"},
        frame,
    )
    assert repaired["chart_type"] == "bar"
    assert repaired["x"] == "category"
    assert warnings
    ChartService().build(frame, ChartSpec.model_validate(repaired))


def test_quick_table_edits_core_fields_and_preserves_advanced_fields() -> None:
    original = [
        {
            "enabled": True,
            "title": "Old",
            "chart_type": "bar",
            "x": "age_band",
            "y": None,
            "color": None,
            "aggregation": "count",
            "orientation": "v",
            "top_n": 20,
            "legend_title": "Age group",
            "legend_mode": "always",
            "legend_position": "bottom",
            "color_mode": "discrete",
            "explanation": "Keep this explanation",
        }
    ]
    rows = chart_quick_editor_rows(original)
    rows[0].update(
        {
            "title": "New",
            "chart_type": "horizontal_bar",
            "x": "education_level",
            "orientation": "h",
            "top_n": 8,
        }
    )
    merged = chart_specs_from_quick_editor(original, rows)
    assert merged[0]["title"] == "New"
    assert merged[0]["chart_type"] == "horizontal_bar"
    assert merged[0]["x"] == "education_level"
    assert merged[0]["orientation"] == "h"
    assert merged[0]["top_n"] == 8
    assert merged[0]["legend_title"] == "Age group"
    assert merged[0]["explanation"] == "Keep this explanation"


def test_chart_editor_uses_editable_tables_for_proposals_and_final_set() -> None:
    source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    assert "def _chart_quick_table_editor" in source
    assert 'include_apply=True' in source
    assert 'key_suffix="proposal"' in source
    assert 'key_suffix="collection"' in source
    assert "Replace chart set with selected proposals" in source
    assert "Append selected proposals to current charts" in source
    assert "This table is editable" in source
    assert "st.data_editor(" in source


def test_chart_ai_prompt_requires_executable_axes() -> None:
    source = (ROOT / "survey_studio" / "ai.py").read_text(encoding="utf-8")
    assert "zawsze ustaw x" in source
    assert "Dla scatter ustaw dwa różne" in source
    assert "nigdy nie zwracaj pustego wykresu" in source
