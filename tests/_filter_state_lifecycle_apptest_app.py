from pathlib import Path

import pandas as pd
import streamlit as st

from survey_studio.domain import FilterCondition, FilterGroup, FilterOperator
from survey_studio.filter_ui import RichFilterWorkspace
from survey_studio.studio import SurveyAnalyticsStudio

analysis = Path("/tmp/survey_filter_lifecycle_apptest")
PREFIX = (
    "projects.analytics.7bf499b103.filters."
    "selection_selection_selection_selection_dataset_source_6db37c8d00_673aaf_c8c2ba"
)
analysis.mkdir(parents=True, exist_ok=True)
studio = SurveyAnalyticsStudio(analysis)
frame = pd.DataFrame({"age": [17, 25, 42], "city": ["Warsaw", "Gdansk", "Warsaw"]})

workspace = RichFilterWorkspace(
    studio=studio,
    dataset_id="demo",
    frame=frame,
    key=lambda suffix: f"{PREFIX}.{suffix}",
    set_selection=lambda *_: None,
    get_profile=lambda: studio.profiling.profile(frame, dataset_id="demo"),
)
workspace.render()

# This deliberately runs after every filter widget (including the SQL editor
# and Value Explorer) has been instantiated.  The canonical model must still
# be synchronizable without touching any widget-backed session-state key.
if st.button("Late synchronize", key=f"{PREFIX}.sync"):
    workspace._synchronize_group(
        FilterGroup(
            conditions=[
                FilterCondition(column="age", operator=FilterOperator.GT, value=25),
            ]
        ),
        origin="natural_language",
        update_tree=True,
    )
    st.success("synchronized")
