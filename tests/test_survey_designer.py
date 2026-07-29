from __future__ import annotations

import shutil
from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

from survey_studio.datasets import DatasetLoader
from survey_studio.domain import QuestionType, SurveyStatus
from survey_studio.repository import StudioRepository
from survey_studio.survey_designer import (
    QUESTION_EDITOR_COLUMNS,
    new_question_row,
    question_rows_frame,
    rows_to_questions,
    validate_question_rows,
)

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "tests/_survey_designer_empty_apptest_app.py"
ANALYSIS = Path("/tmp/survey-studio-survey-empty-apptest") / "Badanie"


def _blank_survey_app() -> AppTest:
    # Every AppTest instance must start from a clean physical workspace.
    # Streamlit test sessions can occasionally retain session_state between
    # instances, so cleanup inside the fixture app alone is not sufficient.
    shutil.rmtree(ANALYSIS.parent, ignore_errors=True)
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not app.exception
    assert not app.error
    create = next(item for item in app.button if item.label == "Create a blank survey")
    app = create.click().run()
    assert not app.exception
    assert not app.error
    return app


def test_empty_question_frame_has_editable_schema() -> None:
    frame = question_rows_frame([])
    assert isinstance(frame, pd.DataFrame)
    assert frame.empty
    assert list(frame.columns) == list(QUESTION_EDITOR_COLUMNS)


def test_question_draft_validation_and_conversion() -> None:
    row = new_question_row(QuestionType.SINGLE_CHOICE.value)
    issues = validate_question_rows([row])
    assert {issue.code for issue in issues} == {"missing_label", "missing_options"}

    row["label"] = "Preferred channel"
    row["options"] = "E-mail | Phone | E-mail"
    questions = rows_to_questions([row])
    assert len(questions) == 1
    assert questions[0].options == ["E-mail", "Phone"]
    assert questions[0].order == 0


def test_blank_survey_can_be_saved_without_questions() -> None:
    app = _blank_survey_app()
    title = next(item for item in app.text_input if item.label == "Title")
    app = title.set_value("Empty working draft").run()
    save = next(item for item in app.button if item.label == "Save draft")
    app = save.click().run()
    assert not app.exception
    assert not app.error

    repository = StudioRepository(ANALYSIS)
    surveys = repository.list_surveys("default")
    assert len(surveys) == 1
    assert surveys[0].title == "Empty working draft"
    assert surveys[0].questions == []
    assert str(surveys[0].status) == SurveyStatus.DRAFT.value


def test_blank_survey_can_add_first_question_and_save() -> None:
    app = _blank_survey_app()
    assert next(item for item in app.selectbox if item.label == "Survey to edit").value
    add = next(item for item in app.button if item.label == "Add the first question")
    app = add.click().run()
    assert not app.exception
    assert not app.error

    label = next(item for item in app.text_input if item.label == "Question text")
    app = label.set_value("What is your age?").run()
    qtype = next(item for item in app.selectbox if item.label == "Question type")
    app = qtype.set_value(QuestionType.NUMBER.value).run()
    assert not app.exception
    assert not app.error

    save = next(item for item in app.button if item.label == "Save draft")
    app = save.click().run()
    assert not app.exception
    assert not app.error

    repository = StudioRepository(ANALYSIS)
    surveys = repository.list_surveys("default")
    assert len(surveys) == 1
    assert len(surveys[0].questions) == 1
    assert surveys[0].questions[0].label == "What is your age?"
    assert str(surveys[0].questions[0].question_type) == QuestionType.NUMBER.value

    datasets = DatasetLoader(ANALYSIS).list_metadata()
    response_dataset = next(item for item in datasets if item.get("survey_id") == surveys[0].survey_id)
    logical = DatasetLoader(ANALYSIS).load(response_dataset["dataset_id"])
    assert list(logical.columns)[0] == "What is your age?"


def test_save_and_publish_uses_current_unsaved_question_draft() -> None:
    app = _blank_survey_app()
    add = next(item for item in app.button if item.label == "Add the first question")
    app = add.click().run()
    label = next(item for item in app.text_input if item.label == "Question text")
    app = label.set_value("Do you agree?").run()
    qtype = next(item for item in app.selectbox if item.label == "Question type")
    app = qtype.set_value(QuestionType.BOOLEAN.value).run()

    publish = next(item for item in app.button if item.label == "Save and publish")
    assert not publish.disabled
    app = publish.click().run()
    assert not app.exception
    assert not app.error

    repository = StudioRepository(ANALYSIS)
    survey = repository.list_surveys("default")[0]
    assert str(survey.status) == SurveyStatus.PUBLISHED.value
    assert [question.label for question in survey.questions] == ["Do you agree?"]


def test_blank_survey_bulk_editor_is_rendered_with_dynamic_rows() -> None:
    app = _blank_survey_app()
    mode = next(item for item in app.radio if item.label == "Question editing mode")
    app = mode.set_value("bulk").run()
    assert not app.exception
    assert not app.error
    assert app.dataframe
    assert any("also works when the survey has no questions" in item.value for item in app.info)
