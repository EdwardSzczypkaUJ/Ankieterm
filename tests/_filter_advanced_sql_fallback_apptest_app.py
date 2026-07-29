from pathlib import Path

import pandas as pd
import streamlit as st

from survey_studio.domain import FilterCondition, FilterGroup, FilterOperator, FilterPlan, SqlPlan
from survey_studio.filter_ui import RichFilterWorkspace
from survey_studio.studio import SurveyAnalyticsStudio

analysis = Path("/tmp/survey_filter_advanced_sql_fallback_apptest")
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
            explanation="Uses an intentionally unsupported SQL function.",
            sql="SELECT * FROM data WHERE LENGTH(Favourite Animals) > 3",
        )

    @staticmethod
    def plan_filter(request: str, context: dict) -> FilterPlan:
        return FilterPlan(
            explanation="Validated filter fallback.",
            filter=FilterGroup(
                conditions=[
                    FilterCondition(
                        column="Respondent Age",
                        operator=FilterOperator.GT,
                        value=40,
                    )
                ]
            ),
        )


studio.ai = FakeAI()


def set_selection(selected, description, definition):
    st.session_state["fallback_result_count"] = len(selected)
    st.session_state["fallback_result_description"] = description
    st.session_state["fallback_result_definition"] = definition


RichFilterWorkspace(
    studio=studio,
    dataset_id="fallback_demo",
    frame=frame,
    key=lambda suffix: f"fallback.{suffix}",
    set_selection=set_selection,
    get_profile=lambda: studio.profiling.profile(frame, dataset_id="fallback_demo"),
).render()
