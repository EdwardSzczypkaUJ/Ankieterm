from __future__ import annotations

import shutil
from pathlib import Path

import pandas as pd
import streamlit as st

from survey_studio.datasets import DatasetLoader
from survey_studio.domain import Question, QuestionType
from survey_studio.surveys import SurveyService
from ui.panels.data_modeler_step import render_data_modeler_step


class State:
    prefix = "survey_data_modeler.state."

    def __init__(self, values: dict[str, object]) -> None:
        for key, value in values.items():
            st.session_state.setdefault(f"{self.prefix}{key}", value)

    def get(self, key: str, default=None):
        return st.session_state.get(f"{self.prefix}{key}", default)

    def set(self, key: str, value) -> None:
        st.session_state[f"{self.prefix}{key}"] = value


analysis = Path("/tmp/stage_a_survey_data_modeler_apptest")
if not st.session_state.get("survey_data_modeler.fixture_ready"):
    shutil.rmtree(analysis, ignore_errors=True)
    analysis.mkdir(parents=True, exist_ok=True)
    service = SurveyService(analysis)
    survey = service.create_survey(
        title="Badanie wieku i miasta",
        questions=[
            Question(
                question_id="q_age",
                label="Ile masz lat?",
                question_type=QuestionType.NUMBER,
                required=True,
            ),
            Question(
                question_id="q_city",
                label="W jakim mieście mieszkasz?",
                question_type=QuestionType.TEXT,
            ),
        ],
    )
    service.publish(survey.survey_id)
    service.submit_response(
        survey.survey_id,
        {"q_age": 42, "q_city": "Kraków"},
        consent=False,
    )
    service.submit_response(
        survey.survey_id,
        {"q_age": 28, "q_city": "Warszawa"},
        consent=False,
    )
    DatasetLoader(analysis).register_dataframe(
        pd.DataFrame(
            [
                {
                    "survey_id": survey.survey_id,
                    "owner_id": survey.owner_id,
                    "title": survey.title,
                    "status": str(survey.status),
                    "questions": "[...]",
                    "created_at": survey.created_at,
                    "updated_at": survey.updated_at,
                }
            ]
        ),
        dataset_id="survey_definition_export",
        label="Eksport definicji ankiety",
        dataset_kind="survey_definition",
        source_type="json",
        metadata={"survey_id": survey.survey_id},
        set_active=False,
    )
    st.session_state["survey_data_modeler.fixture_ready"] = True

state = State(
    {
        "workflow.active_analysis": str(analysis),
        "workflow.active_data_model_id": "dm_survey_responses",
        # Reproduce state left by an older release: the definition export was
        # remembered as the only model input.  2.6.15 migrates it once to the
        # matching respondent-answer dataset.
        "data_modeler.inputs.selected_ids": ["survey_definition_export"],
    }
)
render_data_modeler_step(state)
