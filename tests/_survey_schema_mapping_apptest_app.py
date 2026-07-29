from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from survey_studio.domain import Question, QuestionType
from survey_studio.surveys import SurveyService
from ui.panels.integrated_analysis_step_panel import IntegratedAnalysisStepPanel

analysis = Path(tempfile.gettempdir()) / "stage_a_survey_schema_mapping_apptest"
if analysis.exists():
    shutil.rmtree(analysis)
analysis.mkdir(parents=True)

service = SurveyService(analysis)
survey = service.create_survey(
    title="Badanie respondentów",
    questions=[
        Question(question_id="q_age", label="Ile masz lat?", question_type=QuestionType.NUMBER),
        Question(question_id="q_city", label="W jakim mieście mieszkasz?", question_type=QuestionType.TEXT),
    ],
)
service.set_column_names(survey.survey_id, {"q_age": "wiek", "q_city": "miasto"})
service.publish(survey.survey_id)
service.submit_response(survey.survey_id, {"q_age": 42, "q_city": "Kraków"}, consent=False)

dataset_id = f"responses_{survey.survey_id}"
source_id = f"source_survey_{survey.survey_id}"


class State:
    def __init__(self) -> None:
        self.values = {
            "workflow.active_analysis": str(analysis),
            "workflow.active_step": "schema",
            "workflow.selection_kind": "workflow_step",
            "workflow.active_source_id": source_id,
            "workflow.active_dataset_id": dataset_id,
        }

    def get(self, key: str, default=None):
        return self.values.get(key, default)

    def set(self, key: str, value) -> None:
        self.values[key] = value


panel = IntegratedAnalysisStepPanel(State())
panel._instance_id = "tests.survey_schema_mapping"
panel._key_slot = "tests.survey_schema_mapping"
panel._area = "body"
panel.render()
