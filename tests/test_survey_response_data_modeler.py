from __future__ import annotations

from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

from survey_studio.datasets import DatasetLoader
from survey_studio.domain import Question, QuestionType
from survey_studio.surveys import SurveyService
from ui.panels.data_modeler_step import DataModelerStepPanel

ROOT = Path(__file__).resolve().parents[1]


def test_survey_response_dataset_exposes_question_fields_before_metadata(tmp_path: Path) -> None:
    service = SurveyService(tmp_path)
    survey = service.create_survey(
        title="Badanie ręczne",
        questions=[
            Question(question_id="q_age", label="Wiek respondenta", question_type=QuestionType.NUMBER),
            Question(
                question_id="q_topics",
                label="Wybrane tematy",
                question_type=QuestionType.MULTIPLE_CHOICE,
                options=["A", "B"],
            ),
        ],
    )

    # The dataset exists before the first answer, so Data Modeler can already
    # expose the questionnaire schema.
    metadata = next(
        item for item in DatasetLoader(tmp_path).list_metadata() if item.get("survey_id") == survey.survey_id
    )
    assert metadata["row_count"] == 0
    assert metadata["primary_answer_columns"] == ["q_age", "q_topics"]
    assert metadata["technical_columns"] == [
        "response_id",
        "survey_id",
        "respondent_id",
        "submitted_at",
        "consent",
        "is_test",
        "test_batch_id",
    ]

    loader = DatasetLoader(tmp_path)
    logical = loader.load(metadata["dataset_id"])
    assert list(logical.columns[:4]) == [
        "Wiek respondenta",
        "Wybrane tematy",
        "Wybrane tematy — A",
        "Wybrane tematy — B",
    ]
    assert list(logical.columns[-7:]) == metadata["technical_columns"]
    assert loader.resolve_column(metadata["dataset_id"], "q_age") == "Wiek respondenta"


def test_data_modeler_recommended_projection_contains_answers_not_bookkeeping(tmp_path: Path) -> None:
    service = SurveyService(tmp_path)
    survey = service.create_survey(
        title="Badanie",
        questions=[
            Question(question_id="q_age", label="Wiek", question_type=QuestionType.NUMBER),
            Question(question_id="q_city", label="Miasto", question_type=QuestionType.TEXT),
        ],
    )
    loader = DatasetLoader(tmp_path)
    metadata = next(item for item in loader.list_metadata() if item.get("survey_id") == survey.survey_id)
    context = loader.mapping_context(metadata["dataset_id"])
    info = {
        metadata["dataset_id"]: {
            "dataset_kind": "survey_responses",
            "columns": context.effective_columns,
            "primary_answer_columns": [context.resolve_column(value) for value in metadata["primary_answer_columns"]],
            "answer_columns": [context.resolve_column(value) for value in metadata["answer_columns"]],
            "technical_columns": [context.resolve_column(value) for value in metadata["technical_columns"]],
        }
    }
    panel = object.__new__(DataModelerStepPanel)
    panel._new_uid = lambda prefix: f"{prefix}_test"  # type: ignore[method-assign]
    projection = panel._default_projection(metadata["dataset_id"], info)
    assert [row["output_name"] for row in projection] == ["Wiek", "Miasto"]
    assert not any(row["output_name"] in metadata["technical_columns"] for row in projection)


def test_storage_manifest_documents_database_and_analytical_copy(tmp_path: Path) -> None:
    service = SurveyService(tmp_path)
    survey = service.create_survey(
        title="Badanie",
        questions=[Question(question_id="q1", label="Pytanie", question_type=QuestionType.TEXT)],
    )
    manifest = service.storage_manifest(survey.survey_id)
    assert manifest["database_path"] == ".workflow/studio/studio.sqlite3"
    assert manifest["survey_table"] == "surveys"
    assert manifest["responses_table"] == "responses"
    assert manifest["analytical_dataset_path"].endswith(f"responses_{survey.survey_id}.csv.gz")
    assert manifest["dataset_metadata_path"].endswith(f"responses_{survey.survey_id}.json")


def test_survey_data_modeler_ui_previews_answers_by_default() -> None:
    app = AppTest.from_file(
        str(ROOT / "tests/_survey_data_modeler_apptest_app.py"),
        default_timeout=30,
    ).run()
    assert not app.exception
    assert not app.error
    assert any("Question answers are analytical fields" in str(item.value) for item in app.info)

    preview = next(button for button in app.button if button.label == "Preview")
    app = preview.click().run()
    assert not app.exception
    assert not app.error

    result_frames = [
        item.value
        for item in app.dataframe
        if list(item.value.columns) == ["Ile masz lat?", "W jakim mieście mieszkasz?"]
    ]
    assert len(result_frames) == 1
    assert result_frames[0].to_dict(orient="records") == [
        {"Ile masz lat?": 42, "W jakim mieście mieszkasz?": "Kraków"},
        {"Ile masz lat?": 28, "W jakim mieście mieszkasz?": "Warszawa"},
    ]


class _MemoryState:
    def __init__(self, values: dict[str, object] | None = None) -> None:
        self.values = dict(values or {})

    def get(self, key: str, default=None):
        return self.values.get(key, default)

    def set(self, key: str, value) -> None:
        self.values[key] = value


def test_data_modeler_lists_response_dataset_first_and_definition_last(tmp_path: Path) -> None:
    service = SurveyService(tmp_path)
    survey = service.create_survey(
        title="Badanie ręczne",
        questions=[Question(question_id="q1", label="Jak oceniasz usługę?", question_type=QuestionType.RATING)],
    )
    loader = DatasetLoader(tmp_path)
    loader.register_dataframe(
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
        label="Eksport definicji",
        dataset_kind="survey_definition",
        source_type="json",
        metadata={"survey_id": survey.survey_id},
        set_active=False,
    )

    panel = object.__new__(DataModelerStepPanel)
    panel.state = _MemoryState()  # type: ignore[attr-defined]
    datasets = panel._available_datasets(str(tmp_path))

    assert datasets[0]["dataset_kind"] == "survey_responses"
    assert datasets[0]["label"].startswith("📝 ")
    assert datasets[-1]["looks_like_survey_definition"] is True
    assert datasets[-1]["label"].startswith("⚠ ")


def test_old_definition_selection_migrates_once_to_matching_response_dataset(tmp_path: Path) -> None:
    service = SurveyService(tmp_path)
    survey = service.create_survey(
        title="Badanie",
        questions=[Question(question_id="q1", label="Odpowiedź", question_type=QuestionType.TEXT)],
    )
    loader = DatasetLoader(tmp_path)
    definition_id = "survey_definition_export"
    loader.register_dataframe(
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
        dataset_id=definition_id,
        label="Definicja",
        dataset_kind="survey_definition",
        source_type="json",
        metadata={"survey_id": survey.survey_id},
        set_active=False,
    )

    state = _MemoryState({"data_modeler.inputs.selected_ids": [definition_id]})
    panel = object.__new__(DataModelerStepPanel)
    panel.state = state  # type: ignore[attr-defined]
    datasets = panel._available_datasets(str(tmp_path))
    dataset_ids, _, dataset_info = panel._dataset_maps(datasets)
    response_id = next(
        dataset_id
        for dataset_id in dataset_ids
        if dataset_info[dataset_id]["dataset_kind"] == "survey_responses"
    )

    assert panel._ensure_selection_state(dataset_ids, dataset_info) == [response_id]

    # The migration is deliberately one-time: a later conscious selection of
    # the definition export remains possible for diagnostics.
    state.set("data_modeler.inputs.selected_ids", [definition_id])
    assert panel._ensure_selection_state(dataset_ids, dataset_info) == [definition_id]


def test_legacy_technical_only_projection_is_detected_without_overwriting_custom_alias() -> None:
    dataset_id = "responses_survey_1"
    info = {
        dataset_id: {
            "dataset_kind": "survey_responses",
            "answer_columns": ["Pytanie 1"],
            "technical_columns": ["response_id", "survey_id", "submitted_at"],
        }
    }
    legacy = [
        {"source": f"{dataset_id}.response_id", "output_name": "response_id"},
        {"source": f"{dataset_id}.submitted_at", "output_name": "submitted_at"},
    ]
    custom = [
        {"source": f"{dataset_id}.response_id", "output_name": "Klucz rekordu"},
    ]

    assert DataModelerStepPanel._is_legacy_survey_metadata_projection(legacy, dataset_id, info)
    assert not DataModelerStepPanel._is_legacy_survey_metadata_projection(custom, dataset_id, info)
