from pathlib import Path

import pandas as pd
import streamlit as st

from survey_studio.filter_ui import RichFilterWorkspace
from survey_studio.studio import SurveyAnalyticsStudio

analysis = Path("/tmp/survey_rich_tree_apply_apptest")
analysis.mkdir(parents=True, exist_ok=True)
studio = SurveyAnalyticsStudio(analysis)
frame = pd.DataFrame(
    {
        "age": [17, 25, 42, 55],
        "city": ["Warsaw", "Gdansk", "Warsaw", "Krakow"],
        "name": ["Anna", "Bob", "Caroline", "Adam"],
        "active": [True, False, True, True],
    }
)

st.session_state.setdefault(
    "rich.builder.tree",
    {
        "type": "group",
        "id": "g-root",
        "properties": {"conjunction": "AND", "not": False},
        "children1": {
            "r-age": {
                "type": "rule",
                "id": "r-age",
                "properties": {"field": "age", "operator": "greater_or_equal", "value": 25},
            },
            "g-place": {
                "type": "group",
                "id": "g-place",
                "properties": {"conjunction": "OR", "not": False},
                "children1": {
                    "r-waw": {
                        "type": "rule",
                        "id": "r-waw",
                        "properties": {"field": "city", "operator": "equal", "value": "Warsaw"},
                    },
                    "r-krk": {
                        "type": "rule",
                        "id": "r-krk",
                        "properties": {"field": "city", "operator": "equal", "value": "Krakow"},
                    },
                },
            },
        },
    },
)


def set_selection(selected, description, definition):
    st.session_state["rich_result_count"] = len(selected)
    st.session_state["rich_result_description"] = description
    st.session_state["rich_result_definition"] = definition


workspace = RichFilterWorkspace(
    studio=studio,
    dataset_id="demo",
    frame=frame,
    key=lambda suffix: f"rich.{suffix}",
    set_selection=set_selection,
    get_profile=lambda: studio.profiling.profile(frame, dataset_id="demo"),
)
workspace.render()
