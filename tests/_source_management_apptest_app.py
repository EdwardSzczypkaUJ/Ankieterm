from __future__ import annotations

import shutil
from pathlib import Path

import streamlit as st

from survey_studio.domain import Question, QuestionType
from survey_studio.source_management import SourceManager
from survey_studio.surveys import SurveyService
from ui.panels.integrated_analysis_step_panel import IntegratedAnalysisStepPanel

analysis = Path("/tmp/stage_a_source_management_apptest")
if not st.session_state.get("source_management.fixture_ready"):
    shutil.rmtree(analysis, ignore_errors=True)
    analysis.mkdir(parents=True, exist_ok=True)
    service = SurveyService(analysis)
    survey = service.create_survey(
        title="Badanie źródeł",
        questions=[
            Question(question_id="q_age", label="Ile masz lat?", question_type=QuestionType.NUMBER),
            Question(question_id="q_city", label="W jakim mieście mieszkasz?", question_type=QuestionType.TEXT),
        ],
    )
    service.publish(survey.survey_id)
    service.submit_response(survey.survey_id, {"q_age": 42, "q_city": "Kraków"}, consent=False)
    st.session_state["source_management.source_id"] = f"source_survey_{survey.survey_id}"
    st.session_state["source_management.fixture_ready"] = True


class State:
    def __init__(self) -> None:
        self.values = {
            "workflow.active_analysis": str(analysis),
            "workflow.active_step": "sources",
            "workflow.selection_kind": "source",
            "workflow.active_source_id": st.session_state["source_management.source_id"],
        }

    def get(self, key: str, default=None):
        return self.values.get(key, default)

    def set(self, key: str, value) -> None:
        self.values[key] = value


panel = IntegratedAnalysisStepPanel(State())
panel._instance_id = "tests.source_management"
panel._key_slot = "tests.source_management"
panel._area = "body"
manager = SourceManager(analysis)
source = manager.get(st.session_state["source_management.source_id"])
panel._render_source_details(str(analysis), manager, source)
