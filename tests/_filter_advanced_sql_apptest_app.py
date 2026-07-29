from pathlib import Path

import pandas as pd
import streamlit as st

from survey_studio.domain import SqlPlan
from survey_studio.filter_ui import RichFilterWorkspace
from survey_studio.studio import SurveyAnalyticsStudio

analysis = Path("/tmp/survey_filter_advanced_sql_apptest")
analysis.mkdir(parents=True, exist_ok=True)
studio = SurveyAnalyticsStudio(analysis)
frame = pd.DataFrame(
    {
        "Favourite Animals": ["Dogs", "Cats", "Dogs"],
        "Respondent Age": [22, 41, 57],
    }
)


class FakeAI:
    @staticmethod
    def plan_sql(request: str, context: dict, *, table_name: str = "data") -> SqlPlan:
        return SqlPlan(
            explanation="Generated deliberately without identifier quotes for regression testing.",
            sql=(
                "SELECT Favourite Animals, Respondent Age FROM data "
                "WHERE Favourite Animals = 'Dogs' AND Respondent Age > 40"
            ),
        )


studio.ai = FakeAI()


def set_selection(selected, description, definition):
    st.session_state["advanced_result_count"] = len(selected)
    st.session_state["advanced_result_description"] = description
    st.session_state["advanced_result_definition"] = definition


RichFilterWorkspace(
    studio=studio,
    dataset_id="advanced_demo",
    frame=frame,
    key=lambda suffix: f"advanced.{suffix}",
    set_selection=set_selection,
    get_profile=lambda: studio.profiling.profile(frame, dataset_id="advanced_demo"),
).render()
