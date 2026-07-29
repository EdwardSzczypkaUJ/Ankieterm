from __future__ import annotations

from pathlib import Path

import pandas as pd

from core.data_model_executor import DataModelExecutor
from core.schema_mapping_registry import SchemaMappingRegistry
from core.value_mapping_registry import ValueMappingRegistry
from survey_studio.datasets import DatasetLoader
from survey_studio.domain import Question, QuestionType
from survey_studio.source_management import SourceManager
from survey_studio.studio import SurveyAnalyticsStudio
from survey_studio.surveys import SurveyService
from ui.panels.analysis_step_panel import AnalysisStepPanel


class _State:
    def __init__(self, values: dict[str, object] | None = None) -> None:
        self.values = dict(values or {})

    def get(self, key: str, default=None):
        return self.values.get(key, default)

    def set(self, key: str, value) -> None:
        self.values[key] = value


def _survey(tmp_path: Path):
    service = SurveyService(tmp_path)
    survey = service.create_survey(
        title="Badanie jakości",
        questions=[
            Question(question_id="q_age", label="Ile masz lat?", question_type=QuestionType.NUMBER),
            Question(
                question_id="q_city",
                label="W jakim mieście mieszkasz?",
                question_type=QuestionType.SINGLE_CHOICE,
                options=["Kraków", "Warszawa"],
            ),
        ],
    )
    service.set_column_names(
        survey.survey_id,
        {
            "q_age": "wiek",
            "q_city": "miasto",
        },
    )
    service.publish(survey.survey_id)
    service.submit_response(
        survey.survey_id,
        {"q_age": 42, "q_city": "Kraków"},
        consent=False,
    )
    return service, service.repository.get_survey(survey.survey_id)


def test_managed_survey_materializes_a_csv_compatible_source_table(tmp_path: Path) -> None:
    _, survey = _survey(tmp_path)
    assert survey is not None
    loader = DatasetLoader(tmp_path)
    metadata = next(row for row in loader.list_metadata() if row.get("survey_id") == survey.survey_id)

    assert metadata["tabular_contract_version"] == 2
    assert metadata["source_answer_columns"] == ["wiek", "miasto"]
    assert metadata["columns"][:2] == ["wiek", "miasto"]
    assert "q_age" not in metadata["columns"]
    assert "q_city" not in metadata["columns"]

    path = loader.resolve_data_path(metadata)
    assert path is not None
    persisted = pd.read_csv(path, compression="gzip")
    assert list(persisted.columns[:2]) == ["wiek", "miasto"]
    assert persisted.loc[0, "wiek"] == 42
    assert persisted.loc[0, "miasto"] == "Kraków"

    # load_raw remains a storage-level compatibility view.
    raw = loader.load_raw(metadata["dataset_id"])
    assert list(raw.columns[:2]) == ["q_age", "q_city"]

    # Physical question IDs remain backward-compatible aliases.
    assert loader.resolve_column(metadata["dataset_id"], "q_age") == "wiek"
    assert loader.resolve_column(metadata["dataset_id"], "q_city") == "miasto"


def test_schema_editor_uses_answers_and_separates_response_metadata(tmp_path: Path) -> None:
    _, survey = _survey(tmp_path)
    assert survey is not None
    loader = DatasetLoader(tmp_path)
    metadata = next(row for row in loader.list_metadata() if row.get("survey_id") == survey.survey_id)

    rows, contract, preview = loader.schema_editor_rows(metadata["dataset_id"])
    analytical = [row for row in rows if not row["technical"]]
    technical = [row for row in rows if row["technical"]]

    assert [row["raw_name"] for row in analytical] == ["wiek", "miasto"]
    assert [row["physical_name"] for row in analytical] == ["q_age", "q_city"]
    assert all(row["use"] for row in analytical)
    assert all(not row["use"] for row in technical)
    assert {row["raw_name"] for row in technical} >= {
        "response_id",
        "submitted_at",
        "is_test",
    }
    assert not {"owner_id", "created_at", "updated_at", "status", "questions"} & set(preview.columns)
    assert contract.default_visible_columns == ["wiek", "miasto"]


def test_old_question_id_schema_and_value_mappings_still_apply(tmp_path: Path) -> None:
    _, survey = _survey(tmp_path)
    assert survey is not None
    loader = DatasetLoader(tmp_path)
    metadata = next(row for row in loader.list_metadata() if row.get("survey_id") == survey.survey_id)
    dataset_id = str(metadata["dataset_id"])
    source_id = str(metadata["source_id"])

    schema = SchemaMappingRegistry(tmp_path).create_mapping(
        mapping_name="Legacy mapping",
        dataset_id=dataset_id,
        source_id=source_id,
        columns=[
            {
                "raw_name": "q_age",
                "display_label": "Wiek respondenta",
                "semantic_name": "Wiek respondenta",
                "use": True,
            },
            {
                "raw_name": "q_city",
                "display_label": "Miejscowość",
                "semantic_name": "Miejscowość",
                "use": True,
            },
        ],
        status="ready",
    )
    SchemaMappingRegistry(tmp_path).set_selected(
        schema["mapping_id"], dataset_id=dataset_id, source_id=source_id
    )
    values = ValueMappingRegistry(tmp_path).create_mapping(
        mapping_name="Legacy values",
        dataset_id=dataset_id,
        source_id=source_id,
        column_mappings={"q_city": [{"from": "Kraków", "to": "KRK"}]},
        status="ready",
    )
    ValueMappingRegistry(tmp_path).set_selected(
        values["mapping_id"], dataset_id=dataset_id, source_id=source_id
    )

    logical = loader.load(dataset_id)
    assert logical.loc[0, "Wiek respondenta"] == 42
    assert logical.loc[0, "Miejscowość"] == "KRK"


def test_old_physical_response_copy_is_normalized_at_read_time(tmp_path: Path) -> None:
    service, survey = _survey(tmp_path)
    assert survey is not None
    loader = DatasetLoader(tmp_path)
    metadata = next(row for row in loader.list_metadata() if row.get("survey_id") == survey.survey_id)
    path = loader.resolve_data_path(metadata)
    assert path is not None

    # Simulate a 2.6.18-or-older analytical copy with question IDs in the CSV.
    physical = service.responses_dataframe(survey.survey_id)
    physical.to_csv(path, index=False, compression="gzip", encoding="utf-8")

    source_view = loader.load_source_view(metadata["dataset_id"])
    assert list(source_view.columns[:2]) == ["wiek", "miasto"]
    assert source_view.loc[0, "wiek"] == 42
    assert source_view.loc[0, "miasto"] == "Kraków"


def test_schema_dataset_choices_do_not_treat_survey_definition_as_answer_table(tmp_path: Path) -> None:
    service, survey = _survey(tmp_path)
    assert survey is not None
    loader = DatasetLoader(tmp_path)
    response_metadata = next(row for row in loader.list_metadata() if row.get("survey_id") == survey.survey_id)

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
        label="Definicja ankiety",
        dataset_kind="survey_definition",
        source_id=response_metadata["source_id"],
        source_type="json",
        set_active=False,
    )

    panel = object.__new__(AnalysisStepPanel)
    panel.state = _State()  # type: ignore[attr-defined]
    choices = panel._dataset_choices(str(tmp_path))
    response = next(choice for choice in choices if choice["dataset_id"] == response_metadata["dataset_id"])
    definition = next(choice for choice in choices if choice["dataset_id"] == "survey_definition_export")

    assert response["analytical"] is True
    assert response["row"]["columns"][:2] == ["wiek", "miasto"]
    assert definition["analytical"] is False
    assert definition["looks_like_survey_definition"] is True


def test_schema_mapping_ui_displays_csv_compatible_survey_columns() -> None:
    from streamlit.testing.v1 import AppTest

    root = Path(__file__).resolve().parents[1]
    app = AppTest.from_file(
        str(root / "tests" / "_survey_schema_mapping_apptest_app.py"),
        default_timeout=30,
    ).run()
    assert not app.exception
    assert not app.error
    rendered = "\n".join(str(item.value) for item in [*app.caption, *app.markdown])
    assert "wiek" in rendered
    assert "miasto" in rendered
    # The normal editor is deliberately CSV-like. Stable q_* storage aliases
    # are available only after enabling the technical diagnostics switch.
    assert "q_age" not in rendered
    assert "owner_id" not in rendered
    source_frames = [
        item.value
        for item in app.dataframe
        if list(item.value.columns[:2]) == ["wiek", "miasto"]
    ]
    assert source_frames
    assert "questions" not in source_frames[0].columns


def test_survey_source_link_never_prefers_a_definition_export(tmp_path: Path) -> None:
    service, survey = _survey(tmp_path)
    assert survey is not None
    loader = DatasetLoader(tmp_path)
    response = next(row for row in loader.list_metadata() if row.get("survey_id") == survey.survey_id)
    definition = loader.register_dataframe(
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
        dataset_id="definition_with_same_source",
        label="Definicja ankiety",
        dataset_kind="survey_definition",
        source_id=str(response["source_id"]),
        source_type="json",
        set_active=True,
    )

    linked = loader.linked_dataset(
        str(response["source_id"]),
        preferred_dataset_id=str(definition["dataset_id"]),
    )
    assert linked is not None
    assert linked["dataset_id"] == response["dataset_id"]
    assert linked["dataset_kind"] == "survey_responses"


def test_reconcile_migrates_a_legacy_survey_copy_to_flat_source_table(tmp_path: Path) -> None:
    service, survey = _survey(tmp_path)
    assert survey is not None
    loader = DatasetLoader(tmp_path)
    metadata = next(row for row in loader.list_metadata() if row.get("survey_id") == survey.survey_id)
    path = loader.resolve_data_path(metadata)
    assert path is not None

    # Recreate the old q_* analytical copy and metadata contract.
    service.responses_dataframe(survey.survey_id).to_csv(
        path, index=False, compression="gzip", encoding="utf-8"
    )
    legacy = dict(metadata)
    legacy["columns"] = ["q_age", "q_city", *legacy["technical_columns"]]
    legacy["tabular_contract_version"] = 0
    legacy.pop("source_table_contract", None)
    loader.registry.save_dataset(legacy, set_active=False)

    SourceManager(tmp_path).reconcile(str(metadata["source_id"]))
    migrated = loader.get_metadata(str(metadata["dataset_id"]))
    migrated_path = loader.resolve_data_path(migrated)
    assert migrated_path is not None
    persisted = pd.read_csv(migrated_path, compression="gzip")

    assert migrated["tabular_contract_version"] == 2
    assert migrated["source_table_contract"] == "csv_compatible"
    assert list(persisted.columns[:2]) == ["wiek", "miasto"]
    assert "questions" not in persisted.columns


def test_survey_data_has_one_contract_in_loader_modeler_and_profiling(tmp_path: Path) -> None:
    _, survey = _survey(tmp_path)
    assert survey is not None
    studio = SurveyAnalyticsStudio(tmp_path)
    metadata = next(row for row in studio.datasets.list_metadata() if row.get("survey_id") == survey.survey_id)
    dataset_id = str(metadata["dataset_id"])

    source_table = studio.datasets.load_source_view(dataset_id)
    logical_table, profile = studio.load_and_profile(dataset_id, save=False)
    modeled = DataModelExecutor(tmp_path).execute(
        {
            "model_id": "survey_contract",
            "model_name": "Survey contract",
            "base_dataset_id": dataset_id,
            "input_dataset_ids": [dataset_id],
            "joins": [],
            "projection": [
                {"source": f"{dataset_id}.wiek", "output_name": "wiek", "include": True},
                {"source": f"{dataset_id}.miasto", "output_name": "miasto", "include": True},
            ],
        }
    )

    assert list(source_table.columns[:2]) == ["wiek", "miasto"]
    assert list(logical_table.columns[:2]) == ["wiek", "miasto"]
    assert list(modeled.columns) == ["wiek", "miasto"]
    assert [column["name"] for column in profile["columns"][:2]] == ["wiek", "miasto"]
