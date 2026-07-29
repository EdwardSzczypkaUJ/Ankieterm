from __future__ import annotations

from pathlib import Path

import pandas as pd

from survey_studio.ai import AIConfiguration, AIService
from survey_studio.datasets import DatasetLoader
from survey_studio.domain import Question, QuestionType
from survey_studio.survey_test_data import SurveyTestDataOptions, TestDataProfile, generate_test_responses
from survey_studio.surveys import SurveyService


def _survey(service: SurveyService):
    return service.create_survey(
        title="Badanie doświadczeń",
        anonymous=False,
        consent_text="Zgoda testowa",
        questions=[
            Question(question_id="q_age", label="Ile masz lat?", question_type=QuestionType.NUMBER, min_value=18, max_value=80, order=1),
            Question(question_id="q_city", label="W jakim mieście mieszkasz?", question_type=QuestionType.TEXT, order=2),
            Question(
                question_id="q_rating",
                label="Jak oceniasz jakość obsługi?",
                question_type=QuestionType.RATING,
                min_value=1,
                max_value=5,
                required=True,
                order=3,
            ),
            Question(
                question_id="q_channels",
                label="Z jakich kanałów korzystasz?",
                question_type=QuestionType.MULTIPLE_CHOICE,
                options=["Telefon", "E-mail", "Czat"],
                order=4,
            ),
            Question(question_id="q_recommend", label="Czy polecisz usługę?", question_type=QuestionType.BOOLEAN, order=5),
            Question(question_id="q_comment", label="Dodatkowy komentarz", question_type=QuestionType.TEXTAREA, order=6),
        ],
    )


def test_sensible_column_names_are_generated_persisted_and_used_by_dataset(tmp_path: Path) -> None:
    service = SurveyService(tmp_path)
    survey = _survey(service)

    suggestions = service.local_column_name_suggestions(survey.survey_id)
    assert suggestions["q_age"] == "wiek"
    assert suggestions["q_city"] == "miasto"
    assert suggestions["q_rating"] == "ocena_jakosci_obslugi"
    assert len(set(suggestions.values())) == len(suggestions)

    saved, issues = service.set_column_names(survey.survey_id, suggestions)
    assert not [issue for issue in issues if "reserved" in issue or "duplicates" in issue]
    assert saved.column_names == suggestions
    assert service.repository.get_survey(survey.survey_id).column_names == suggestions  # type: ignore[union-attr]

    metadata = next(item for item in DatasetLoader(tmp_path).list_metadata() if item.get("survey_id") == survey.survey_id)
    logical = DatasetLoader(tmp_path).load(metadata["dataset_id"])
    assert list(logical.columns[:3]) == ["wiek", "miasto", "ocena_jakosci_obslugi"]
    assert DatasetLoader(tmp_path).resolve_column(metadata["dataset_id"], "q_age") == "wiek"


def test_column_name_generator_handles_common_polish_and_english_phrases(tmp_path: Path) -> None:
    service = SurveyService(tmp_path)
    survey = service.create_survey(
        title="Nazwy",
        questions=[
            Question(question_id="q_email", label="Podaj adres e-mail", question_type=QuestionType.TEXT, order=1),
            Question(question_id="q_old", label="How old are you?", question_type=QuestionType.NUMBER, order=2),
            Question(question_id="q_role", label="Jakie jest Twoje stanowisko?", question_type=QuestionType.TEXT, order=3),
            Question(question_id="q_satisfied", label="How satisfied are you?", question_type=QuestionType.RATING, order=4),
        ],
    )
    suggestions = service.local_column_name_suggestions(survey.survey_id)
    assert suggestions == {
        "q_email": "email",
        "q_old": "wiek",
        "q_role": "stanowisko",
        "q_satisfied": "satysfakcja",
    }


def test_ai_column_name_generator_has_local_fallback(tmp_path: Path) -> None:
    service = SurveyService(tmp_path)
    survey = _survey(service)
    ai = AIService(tmp_path, config=AIConfiguration(provider="disabled"))

    result = ai.suggest_survey_column_names(survey, use_ai=True)
    assert result.source == "local"
    assert result.names["q_age"] == "wiek"
    assert result.names["q_city"] == "miasto"


def test_csv_export_modes_and_header_only_export(tmp_path: Path) -> None:
    service = SurveyService(tmp_path)
    survey = _survey(service)
    service.set_column_names(survey.survey_id, service.local_column_name_suggestions(survey.survey_id))

    # Header-only export is useful as a controlled data-entry template.
    payload = service.responses_csv_bytes(
        survey.survey_id,
        naming_mode="business",
        include_metadata=False,
        include_one_hot=False,
        delimiter=";",
    )
    header = payload.decode("utf-8-sig").splitlines()[0]
    assert header.split(";")[:3] == ["wiek", "miasto", "ocena_jakosci_obslugi"]

    service.submit_response(
        survey.survey_id,
        {
            "q_age": 42,
            "q_city": "Kraków",
            "q_rating": 5,
            "q_channels": ["E-mail", "Czat"],
            "q_recommend": True,
            "q_comment": "Dobrze",
        },
        respondent_id="real_1",
        consent=True,
        allow_draft=True,
    )

    business = service.export_responses_dataframe(
        survey.survey_id,
        naming_mode="business",
        include_metadata=False,
        include_one_hot=True,
    )
    assert "wiek" in business.columns
    assert "kanaly__e_mail" in business.columns

    question = service.export_responses_dataframe(
        survey.survey_id,
        naming_mode="question",
        include_metadata=False,
        include_one_hot=False,
    )
    assert "Ile masz lat?" in question.columns

    physical = service.export_responses_dataframe(
        survey.survey_id,
        naming_mode="physical",
        include_metadata=False,
        include_one_hot=False,
    )
    assert "q_age" in physical.columns

    manifest = service.save_responses_csv(survey.survey_id, naming_mode="business", response_scope="real")
    assert (tmp_path / manifest["path"]).is_file()
    assert manifest["rows"] == 1


def test_test_data_generation_is_deterministic_and_respects_question_types(tmp_path: Path) -> None:
    service = SurveyService(tmp_path)
    survey = _survey(service)
    options = SurveyTestDataOptions(
        count=8,
        seed=123,
        profile=TestDataProfile.POSITIVE,
        optional_missing_rate=0.0,
        submitted_within_days=30,
    )

    first = generate_test_responses(survey, options, batch_id="batch")
    second = generate_test_responses(survey, options, batch_id="batch")
    assert [item.answers for item in first] == [item.answers for item in second]
    assert all(item.is_test for item in first)
    assert all(item.metadata["test_batch_id"] == "batch" for item in first)
    assert all(18 <= item.answers["q_age"] <= 80 for item in first)
    assert all(item.answers["q_rating"] in {1, 2, 3, 4, 5} for item in first)
    assert all(set(item.answers["q_channels"]).issubset({"Telefon", "E-mail", "Czat"}) for item in first)


def test_generated_test_data_can_be_exported_or_deleted_without_real_responses(tmp_path: Path) -> None:
    service = SurveyService(tmp_path)
    survey = _survey(service)
    service.set_column_names(survey.survey_id, service.local_column_name_suggestions(survey.survey_id))
    service.submit_response(
        survey.survey_id,
        {
            "q_age": 33,
            "q_city": "Warszawa",
            "q_rating": 4,
            "q_channels": ["Telefon"],
            "q_recommend": True,
            "q_comment": "Realna odpowiedź",
        },
        respondent_id="real_respondent",
        consent=True,
        allow_draft=True,
    )

    result = service.generate_test_responses(
        survey.survey_id,
        SurveyTestDataOptions(count=5, seed=77, profile="mixed"),
    )
    assert result["generated"] == 5
    assert result["real_count"] == 1
    assert result["test_count"] == 5

    real = service.export_responses_dataframe(survey.survey_id, response_scope="real", include_metadata=True)
    test = service.export_responses_dataframe(survey.survey_id, response_scope="test", include_metadata=True)
    all_rows = service.responses_dataframe(survey.survey_id)
    assert len(real) == 1
    assert len(test) == 5
    assert len(all_rows) == 6
    assert real["is_test"].eq(False).all()
    assert test["is_test"].eq(True).all()
    assert test["test_batch_id"].astype(str).str.startswith("test_").all()

    removed = service.delete_test_responses(survey.survey_id)
    assert removed == 5
    assert service.repository.response_count(survey.survey_id, scope="real") == 1
    assert service.repository.response_count(survey.survey_id, scope="test") == 0


def test_replacing_test_data_never_replaces_real_data(tmp_path: Path) -> None:
    service = SurveyService(tmp_path)
    survey = _survey(service)
    service.submit_response(
        survey.survey_id,
        {
            "q_age": 29,
            "q_city": "Poznań",
            "q_rating": 3,
            "q_channels": [],
            "q_recommend": False,
            "q_comment": "Real",
        },
        respondent_id="real",
        consent=True,
        allow_draft=True,
    )
    service.generate_test_responses(survey.survey_id, SurveyTestDataOptions(count=3, seed=1))
    result = service.generate_test_responses(
        survey.survey_id,
        SurveyTestDataOptions(count=2, seed=2, replace_existing_test_data=True),
    )
    assert result["removed"] == 3
    assert service.repository.response_count(survey.survey_id, scope="real") == 1
    assert service.repository.response_count(survey.survey_id, scope="test") == 2


def test_export_frame_remains_a_dataframe_for_empty_survey(tmp_path: Path) -> None:
    service = SurveyService(tmp_path)
    survey = service.create_survey(title="Pusta")
    frame = service.export_responses_dataframe(survey.survey_id, include_metadata=False)
    assert isinstance(frame, pd.DataFrame)
    assert frame.empty
    assert list(frame.columns) == []


def test_repository_migrates_legacy_response_table_for_test_metadata(tmp_path: Path) -> None:
    import sqlite3

    database = tmp_path / ".workflow" / "studio" / "studio.sqlite3"
    database.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(database) as con:
        con.execute(
            """
            CREATE TABLE responses (
                response_id TEXT PRIMARY KEY,
                survey_id TEXT NOT NULL,
                respondent_id TEXT,
                consent INTEGER NOT NULL DEFAULT 0,
                answers_json TEXT NOT NULL,
                submitted_at TEXT NOT NULL
            )
            """
        )
        con.commit()

    repository = SurveyService(tmp_path).repository
    with repository.connection() as con:
        columns = {row[1] for row in con.execute("PRAGMA table_info(responses)").fetchall()}
    assert {"is_test", "metadata_json"}.issubset(columns)
