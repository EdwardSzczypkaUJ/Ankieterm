from pathlib import Path

import pandas as pd
import streamlit as st

from survey_studio.filter_ui import RichFilterWorkspace
from survey_studio.studio import SurveyAnalyticsStudio

analysis = Path("/tmp/survey_filter_apptest")
analysis.mkdir(parents=True, exist_ok=True)
studio = SurveyAnalyticsStudio(analysis)
frame = pd.DataFrame(
    {
        "age": [17, 25, 42, 55],
        "city": ["Warsaw", "Gdansk", "Warsaw", "Krakow"],
        "name": ["Anna", "Bob", "Caroline", "Adam"],
        "score": [1.2, 5.0, 7.5, 10.0],
        "active": [True, False, True, True],
    }
)


def set_selection(selected, description, definition):
    st.session_state["result_count"] = len(selected)
    st.session_state["result_description"] = description
    st.session_state["result_definition"] = definition


workspace = RichFilterWorkspace(
    studio=studio,
    dataset_id="demo",
    frame=frame,
    key=lambda suffix: f"test.{suffix}",
    set_selection=set_selection,
    get_profile=lambda: studio.profiling.profile(frame, dataset_id="demo"),
)
workspace.render()
