from __future__ import annotations

import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from survey_studio.domain import Question, QuestionType
from survey_studio.source_management import SourceManagementError, SourceManager
from survey_studio.surveys import SurveyService
from ui.panels.data_modeler_step import DataModelerStepPanel

ROOT = Path(__file__).resolve().parents[1]


def _survey_fixture(analysis: Path) -> tuple[SurveyService, str, str, str]:
    service = SurveyService(analysis)
    survey = service.create_survey(
        title="Badanie ręczne",
        questions=[
            Question(question_id="q_age", label="Ile masz lat?", question_type=QuestionType.NUMBER),
            Question(question_id="q_city", label="W jakim mieście mieszkasz?", question_type=QuestionType.TEXT),
        ],
    )
    service.publish(survey.survey_id)
    service.submit_response(
        survey.survey_id,
        {"q_age": 42, "q_city": "Kraków"},
        consent=False,
    )
    dataset_id = f"responses_{survey.survey_id}"
    source_id = f"source_survey_{survey.survey_id}"
    return service, survey.survey_id, source_id, dataset_id



def test_first_survey_response_source_becomes_active_without_stealing_later_focus(tmp_path: Path) -> None:
    service = SurveyService(tmp_path)
    first = service.create_survey(
        title="Pierwsza",
        questions=[Question(question_id="q1", label="Pytanie", question_type=QuestionType.TEXT)],
    )
    manager = SourceManager(tmp_path)
    first_source_id = f"source_survey_{first.survey_id}"
    first_dataset_id = f"responses_{first.survey_id}"
    assert manager.sources.active_source_id() == first_source_id
    assert manager.datasets.active_dataset_id() == first_dataset_id

    second = service.create_survey(
        title="Druga",
        questions=[Question(question_id="q2", label="Drugie pytanie", question_type=QuestionType.TEXT)],
    )
    assert manager.sources.active_source_id() == first_source_id
    assert manager.datasets.active_dataset_id() == first_dataset_id
    assert manager.get(f"source_survey_{second.survey_id}")

def test_survey_source_preview_returns_answers_and_paths_are_identical(tmp_path: Path) -> None:
    _, _, source_id, dataset_id = _survey_fixture(tmp_path)
    manager = SourceManager(tmp_path)

    preview = manager.preview(source_id, logical_view=True)
    assert preview.dataset_id == dataset_id
    assert preview.frame["Ile masz lat?"].tolist() == [42]
    assert preview.frame["W jakim mieście mieszkasz?"].tolist() == ["Kraków"]

    paths = manager.source_paths(source_id)
    assert paths["configured_path"] == paths["dataset_path"]
    assert Path(str(paths["source_resolved_path"])).resolve() == Path(
        str(paths["dataset_resolved_path"])
    ).resolve()

    source = manager.get(source_id)
    dataset = manager.linked_dataset(source_id)
    assert source["dataset_id"] == dataset_id
    assert dataset is not None
    for key in ("materialized_path", "data_path"):
        assert dataset[key] == paths["configured_path"]


def test_missing_survey_analytical_copy_is_rebuilt_before_preview(tmp_path: Path) -> None:
    _, _, source_id, _ = _survey_fixture(tmp_path)
    manager = SourceManager(tmp_path)
    dataset = manager.linked_dataset(source_id)
    assert dataset is not None
    materialized = manager.loader.resolve_data_path(dataset)
    assert materialized is not None and materialized.exists()
    materialized.unlink()

    preview = manager.preview(source_id, logical_view=True)
    assert preview.frame["Ile masz lat?"].tolist() == [42]
    assert materialized.exists()
    assert manager.get(source_id)["status"] == "validated"


def test_existing_external_file_is_imported_into_portable_upload_directory(tmp_path: Path) -> None:
    external = tmp_path.parent / "outside-source.csv"
    external.write_text("name;score\nAda;5\n", encoding="utf-8")
    manager = SourceManager(tmp_path)

    source, dataset = manager.register_file(
        label="Wyniki",
        source_type="csv",
        config={"delimiter": ";", "encoding": "utf-8", "header": True},
        existing_path=external,
        activate=True,
    )

    source_id = str(source["source_id"])
    configured = str(source["config"]["path"])
    assert configured.startswith(f".workflow/uploads/{source_id}/")
    assert not Path(configured).is_absolute()
    assert manager.sources.resolve_source_path(source, config_only=True) is not None
    assert dataset["materialized_path"] == configured
    assert manager.sources.active_source_id() == source_id
    assert manager.datasets.active_dataset_id() == dataset["dataset_id"]


def test_external_reconfiguration_never_falls_back_to_old_validated_file(tmp_path: Path) -> None:
    old_file = tmp_path / "old.csv"
    old_file.write_text("value\nold\n", encoding="utf-8")
    manager = SourceManager(tmp_path)
    source, dataset = manager.register_file(
        label="Dane",
        source_type="csv",
        config={"delimiter": ","},
        existing_path=old_file,
        activate=False,
    )
    source_id = str(source["source_id"])
    old_dataset_path = str(dataset["materialized_path"])

    manager.update_external_config(source_id, {"path": "missing.csv", "delimiter": ","})
    paths = manager.source_paths(source_id)
    assert paths["configured_path"] == "missing.csv"
    assert paths["dataset_path"] == old_dataset_path
    assert paths["source_resolved_path"] is None

    with pytest.raises(Exception, match="missing.csv"):
        manager.preview(source_id)
    with pytest.raises(Exception, match="missing.csv"):
        manager.validate(source_id)

    current = manager.get(source_id)
    linked = manager.linked_dataset(source_id)
    assert current["config"]["path"] == "missing.csv"
    assert linked is not None and linked["materialized_path"] == old_dataset_path
    assert current["status"] == "invalid"


def test_validation_commits_new_external_path_to_every_legacy_alias(tmp_path: Path) -> None:
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    first.write_text("value\nold\n", encoding="utf-8")
    second.write_text("value\nnew\n", encoding="utf-8")
    manager = SourceManager(tmp_path)
    source, dataset = manager.register_file(
        label="Dane",
        source_type="csv",
        config={"delimiter": ","},
        existing_path=first,
        activate=False,
    )
    source_id = str(source["source_id"])

    # Simulate an intentional replacement by copying the new file into the
    # source-owned upload folder and selecting it as the current config.
    target = tmp_path / ".workflow" / "uploads" / source_id / "replacement.csv"
    target.write_bytes(second.read_bytes())
    manager.update_external_config(
        source_id,
        {"path": manager.sources.portable_path(target), "delimiter": ",", "encoding": "utf-8"},
    )
    validated = manager.validate(source_id)
    expected = manager.sources.portable_path(target)

    source_after = manager.get(source_id)
    dataset_after = manager.linked_dataset(source_id)
    assert source_after["config"]["path"] == expected
    assert source_after["config"]["storage_path"] == expected
    assert source_after["data_path"] == expected
    assert dataset_after is not None
    for key in ("materialized_path", "data_path", "source_path", "path"):
        assert dataset_after[key] == expected
    assert validated["dataset_id"] == dataset["dataset_id"]
    assert manager.preview(source_id).frame["value"].tolist() == ["new"]


def test_managed_source_cannot_be_deleted_from_sources_workspace(tmp_path: Path) -> None:
    _, _, source_id, _ = _survey_fixture(tmp_path)
    manager = SourceManager(tmp_path)
    with pytest.raises(SourceManagementError, match="zarządzane"):
        manager.delete(source_id)
    assert manager.get(source_id)


def test_failed_registration_is_atomic_and_leaves_no_orphan(tmp_path: Path) -> None:
    manager = SourceManager(tmp_path)
    with pytest.raises(SourceManagementError, match="Plik nie istnieje"):
        manager.register_file(
            label="Błędne",
            source_type="csv",
            config={"delimiter": ","},
            existing_path=tmp_path / "does-not-exist.csv",
        )
    assert manager.sources.list_sources() == []
    assert manager.datasets.list_datasets() == []
    assert not any((tmp_path / ".workflow" / "uploads").glob("source_*"))


def test_data_modeler_follows_dataset_activated_from_source_tree(tmp_path: Path) -> None:
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    first.write_text("value\n1\n", encoding="utf-8")
    second.write_text("value\n2\n", encoding="utf-8")
    manager = SourceManager(tmp_path)
    first_source, first_dataset = manager.register_file(
        label="Pierwsze", source_type="csv", config={"delimiter": ","}, existing_path=first, activate=True
    )
    second_source, second_dataset = manager.register_file(
        label="Drugie", source_type="csv", config={"delimiter": ","}, existing_path=second, activate=False
    )
    manager.activate(str(second_source["source_id"]))

    class State:
        def __init__(self) -> None:
            self.values = {
                "workflow.active_analysis": str(tmp_path),
                "workflow.active_dataset_id": str(second_dataset["dataset_id"]),
                "data_modeler.inputs.selected_ids": [str(first_dataset["dataset_id"])],
            }

        def get(self, key: str, default=None):
            return self.values.get(key, default)

        def set(self, key: str, value) -> None:
            self.values[key] = value

    panel = object.__new__(DataModelerStepPanel)
    panel.state = State()  # type: ignore[attr-defined]
    datasets = panel._available_datasets(str(tmp_path))
    ids, _, info = panel._dataset_maps(datasets)
    assert panel._ensure_selection_state(ids, info) == [second_dataset["dataset_id"]]
    assert panel.state.get("data_modeler.base_dataset.id") == second_dataset["dataset_id"]
    assert manager.sources.active_source_id() == second_source["source_id"]


def test_registered_managed_source_detail_has_no_import_widgets_and_can_preview() -> None:
    app = AppTest.from_file(str(ROOT / "tests/_source_management_apptest_app.py"), default_timeout=30).run()
    assert not app.exception
    assert not app.error
    assert app.get("file_uploader") == []
    labels = {button.label for button in app.button}
    assert "Set as active source" in labels
    assert "Preview logical data" in labels
    assert "Refresh and validate managed source" in labels
    assert "Auto detect import settings" not in labels

    app = next(button for button in app.button if button.label == "Preview logical data").click().run()
    assert not app.exception
    previews = [
        item.value
        for item in app.dataframe
        if "Ile masz lat?" in item.value.columns and "W jakim mieście mieszkasz?" in item.value.columns
    ]
    assert len(previews) == 1
    assert previews[0]["Ile masz lat?"].tolist() == [42]


def test_source_and_dataset_registry_files_are_real_reported_paths(tmp_path: Path) -> None:
    _, _, source_id, dataset_id = _survey_fixture(tmp_path)
    manager = SourceManager(tmp_path)
    reported = manager.metadata_paths(source_id)
    assert reported["source_metadata_path"] == f".workflow/sources/{source_id}.json"
    assert reported["dataset_metadata_path"] == f".workflow/datasets/{dataset_id}.json"
    assert (tmp_path / str(reported["source_metadata_path"])).exists()
    assert (tmp_path / str(reported["dataset_metadata_path"])).exists()

    source_json = json.loads((tmp_path / str(reported["source_metadata_path"])).read_text(encoding="utf-8"))
    dataset_json = json.loads((tmp_path / str(reported["dataset_metadata_path"])).read_text(encoding="utf-8"))
    assert source_json["config"]["path"] == dataset_json["materialized_path"]
