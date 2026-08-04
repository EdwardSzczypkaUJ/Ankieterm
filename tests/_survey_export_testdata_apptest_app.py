from __future__ import annotations

import shutil
from pathlib import Path

import streamlit as st

from survey_studio.domain import Question, QuestionType
from survey_studio.streamlit_workspace import SurveyStudioWorkspace
from survey_studio.studio import SurveyAnalyticsStudio
from survey_studio.surveys import SurveyService


class State:
    def __init__(self, values: dict[str, object]) -> None:
        self.values = dict(values)

    def get(self, key: str, default=None):
        return self.values.get(key, default)

    def set(self, key: str, value) -> None:
        self.values[key] = value


analysis = Path("/tmp/stage_a_survey_export_testdata_apptest")
if not st.session_state.get("survey_export_testdata.fixture_ready"):
    shutil.rmtree(analysis, ignore_errors=True)
    analysis.mkdir(parents=True, exist_ok=True)
    service = SurveyService(analysis)
    survey = service.create_survey(
        title="Badanie eksportu",
        questions=[
            Question(question_id="q_age", label="Ile masz lat?", question_type=QuestionType.NUMBER, order=1),
            Question(
                question_id="q_rating",
                label="Jak oceniasz jakość obsługi?",
                question_type=QuestionType.RATING,
                min_value=1,
                max_value=5,
                order=2,
            ),
        ],
    )
    service.submit_response(
        survey.survey_id,
        {"q_age": 38, "q_rating": 4},
        consent=False,
        allow_draft=True,
    )
    st.session_state["survey_export_testdata.fixture_ready"] = True

state = State({"workflow.active_analysis": str(analysis)})
workspace = SurveyStudioWorkspace(state, instance_id="survey-export-testdata")
studio = SurveyAnalyticsStudio(analysis)
# This test verifies the deterministic local naming contract.  A developer's
# real .env must not silently turn it into a paid external-AI test.
studio.ai.config.provider = "disabled"
studio.ai.config.model = ""
studio.ai.config.api_key = ""
workspace._render_survey_responses(studio)
