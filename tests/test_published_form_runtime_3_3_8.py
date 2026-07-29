from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from ankieterm_blocks.form_publication import (
    FormResponseStore,
    FormSubmissionError,
    mark_response_pipeline_stale,
    validate_form_answers,
)
from ankieterm_blocks.executors import ArtifactValue, ExecutionContext, response_collector
from ankieterm_blocks.models import (
    BlockDefinition,
    BlockInstance,
    ExecutionMode,
    PortSpec,
    ProjectExecution,
    ProjectGraph,
    RuntimeStatus,
)
from ankieterm_blocks.runtime import ArtifactCodec, ProjectRuntime
from ankieterm_blocks.samples import install_samples
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)

ROOT = Path(__file__).resolve().parents[1]


def _paths(tmp_path: Path) -> PlatformPaths:
    paths = PlatformPaths(tmp_path)
    paths.base = ROOT
    paths.library = tmp_path / "BlockLibrary"
    paths.projects = tmp_path / "Projects_Graph"
    paths.library.mkdir(parents=True, exist_ok=True)
    paths.projects.mkdir(parents=True, exist_ok=True)
    return paths


def _publication() -> dict:
    return {
        "publication_id": "pub_test",
        "project_id": "project_test",
        "publisher_instance_id": "publish",
        "status": "PUBLISHED",
        "token_mode": "optional",
        "allow_anonymous": False,
        "single_response": True,
        "success_message": "Dziękujemy.",
        "schema": {
            "name": "Formularz testowy",
            "anonymous": False,
            "consent_text": "Zgadzam się",
            "sections": [
                {
                    "section_id": "main",
                    "enabled": True,
                    "fields": [
                        {
                            "field_id": "score",
                            "label": "Ocena",
                            "field_type": "number",
                            "required": True,
                            "metadata": {"min_value": 1, "max_value": 5},
                        },
                        {
                            "field_id": "department",
                            "label": "Dział",
                            "field_type": "select",
                            "required": True,
                            "options": ["IT", "Sprzedaż"],
                        },
                    ],
                }
            ],
        },
        "rules": [
            {
                "rule_id": "min-score",
                "rule_type": "validation",
                "source_field": "score",
                "operator": "gte",
                "value": 3,
                "message": "Ocena musi wynosić co najmniej 3.",
                "enabled": True,
            }
        ],
    }


def test_published_form_validation_and_atomic_response_store(tmp_path: Path) -> None:
    publication = _publication()
    with pytest.raises(FormSubmissionError) as exc:
        validate_form_answers(publication, {"score": 2, "department": "IT"}, respondent_id="R-1", consent=True)
    assert exc.value.errors["score"] == "Ocena musi wynosić co najmniej 3."

    normalized = validate_form_answers(
        publication,
        {"score": 4, "department": "IT"},
        respondent_id="R-1",
        consent=True,
    )
    assert normalized == {"score": 4, "department": "IT"}

    store = FormResponseStore(tmp_path / "project_test")
    saved = store.save(
        publication,
        normalized,
        respondent_id="R-1",
        consent=True,
        metadata={"source": "published_form"},
    )
    assert store.count("pub_test") == 1
    assert store.collector_payloads("pub_test")[0]["response_id"] == saved.response_id
    assert store.collector_payloads("pub_test")[0]["metadata"]["source"] == "published_form"

    with pytest.raises(FormSubmissionError):
        store.save(publication, normalized, respondent_id="R-1", consent=True)


def test_ankieter_project_exposes_publication_and_processes_real_submitted_response(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    artifacts = ArtifactRepository(projects)
    executions = ExecutionRepository(projects)
    install_samples(library, projects)
    runtime = ProjectRuntime(library, projects, artifacts, executions)
    codec = ArtifactCodec(artifacts)

    initial = runtime.run("project_ankieter_full", mode=ExecutionMode.ALL)
    assert initial.status == RuntimeStatus.WAITING
    assert initial.waiting_instance_id == "ank_collect"
    assert initial.waiting_details["code"] == "FORM_RESPONSE_REQUIRED"
    assert artifacts.latest_for_port("project_ankieter_full", "ank_collect", "responses") is None

    publication_artifact = artifacts.latest_for_port("project_ankieter_full", "ank_publish", "publication")
    assert publication_artifact is not None
    publication_value = codec.load(publication_artifact)
    publication = publication_value.data
    assert isinstance(publication, dict)
    assert publication["status"] == "PUBLISHED"
    assert publication["interactive_in_app"] is True
    assert publication["publisher_instance_id"] == "ank_publish"
    assert publication["schema"]["sections"][0]["fields"]

    response_store = FormResponseStore(projects.project_dir("project_ankieter_full"))
    saved = response_store.save(
        publication,
        {
            "respondent_id": "R-LIVE-001",
            "satisfaction": 5,
            "department": "IT",
            "recommend": "Tak",
            "comment": "Odpowiedź wpisana w opublikowanym formularzu",
            "work_summary": (
                "Przygotowałem działający przepływ formularza, zebrałem odpowiedź, "
                "sprawdziłem mapowanie danych i wygenerowałem raport z wynikiem."
            ),
            "work_evidence": (
                "Dowodem jest zapis odpowiedzi, dataset wynikowy, artefakty wykonania "
                "oraz raport HTML możliwy do ponownego otwarcia."
            ),
            "next_step": (
                "Dodam przypadek błędny i sprawdzę, czy diagnostyka dokładnie wskazuje "
                "blok oraz wymagane działanie naprawcze."
            ),
        },
        respondent_id="R-LIVE-001",
        consent=False,
        metadata={"source": "published_form"},
    )
    assert response_store.count(publication["publication_id"]) == 1

    collectors = mark_response_pipeline_stale(projects, library, "project_ankieter_full", "ank_publish")
    assert collectors == ["ank_collect"]
    stale = projects.get("project_ankieter_full")
    assert stale is not None
    assert stale.instances["ank_collect"].status == RuntimeStatus.STALE
    assert stale.instances["ank_report"].status == RuntimeStatus.STALE

    processed = runtime.resume_waiting(
        "project_ankieter_full",
        execution_id=initial.execution_id,
    )
    assert processed.status == RuntimeStatus.READY

    responses_artifact = artifacts.latest_for_port("project_ankieter_full", "ank_collect", "responses")
    assert responses_artifact is not None
    responses = codec.load(responses_artifact)
    assert responses.metadata["submitted_response_count"] == 1
    assert responses.metadata["selected_response_count"] == 1
    assert len(responses.data) == 1
    assert responses.data[0]["response_id"] == saved.response_id
    assert responses.data[0]["answers"]["comment"].startswith("Odpowiedź wpisana")

    dataset_artifact = artifacts.latest_for_port("project_ankieter_full", "ank_adapter", "dataset")
    assert dataset_artifact is not None
    frame = codec.load(dataset_artifact).data
    assert isinstance(frame, pd.DataFrame)
    assert len(frame) == 1
    assert frame.loc[0, "respondent_id"] == "R-LIVE-001"
    assert int(frame.loc[0, "satisfaction"]) == 5

    assessment_artifact = artifacts.latest_for_port(
        "project_ankieter_full", "ank_assessment", "assessment"
    )
    assert assessment_artifact is not None
    assessment_payload = codec.load(assessment_artifact).data
    assert assessment_payload["assessment_type"] == "PRELIMINARY"
    assert assessment_payload["human_review_required"] is True
    assert assessment_payload["assessment_count"] == 1
    assessment = assessment_payload["assessments"][0]
    assert assessment["subject_id"] == saved.response_id
    assert assessment["review_required"] is True
    assert "nie zastępuje" in assessment["disclaimer"].casefold()
    assert "wstępna" in assessment["preliminary_feedback"].casefold()


def test_project_ui_has_dedicated_published_form_route_and_run_view_surface() -> None:
    panel = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    workspace = (ROOT / "ui" / "panels" / "project_workspace_panel.py").read_text(encoding="utf-8")
    menu = (ROOT / "core" / "sac_menu.py").read_text(encoding="utf-8")

    assert 'self.mode == "published_forms"' in panel
    assert "self._render_published_forms" in panel
    assert "FormResponseStore" in panel
    assert "st.form(form_key, clear_on_submit=True)" in panel
    assert "Submit response" in panel
    assert "Process saved responses now" in panel
    run_branch = panel.index('if self.mode == "run":')
    form_surface = panel.index("self._render_published_forms(current_project)", run_branch)
    run_controls = panel.index("self._render_run_controls", run_branch)
    assert form_surface < run_controls
    assert '"published_forms": _tr("Published forms and responses")' in workspace
    assert 'action("published_forms", "Published forms and responses", "ui-checks")' in menu


def test_response_collector_reads_publication_responses_from_owner_project(tmp_path: Path) -> None:
    projects_root = tmp_path / "Projects_Graph"
    owner_dir = projects_root / "project_owner"
    consumer_dir = projects_root / "project_consumer"
    publication = _publication() | {
        "project_id": "project_owner",
        "allow_anonymous": True,
        "schema": _publication()["schema"] | {"anonymous": True, "consent_text": ""},
    }
    FormResponseStore(owner_dir).save(
        publication,
        {"score": 4, "department": "IT"},
        metadata={"source": "published_form"},
    )

    definition = BlockDefinition(
        definition_id="def_collector",
        block_type="response_collector",
        category="response_collectors",
        name="Collector",
        implementation="response_collector",
        input_ports=[PortSpec(name="form_publication", artifact_type="form_publication")],
        output_ports=[PortSpec(name="responses", artifact_type="responses")],
    )
    instance = BlockInstance(
        instance_id="collector",
        definition_id=definition.definition_id,
        definition_version=1,
        name="Collector",
    )
    project = ProjectGraph(
        project_id="project_consumer",
        name="Consumer",
        instances={instance.instance_id: instance},
    )
    context = ExecutionContext(
        project=project,
        instance=instance,
        definition=definition,
        config={"collection_mode": "submitted_only"},
        inputs={"form_publication": [ArtifactValue("form_publication", publication)]},
        input_artifacts={},
        execution=ProjectExecution(project_id=project.project_id, project_revision=0),
        project_dir=consumer_dir,
        base_dir=tmp_path,
        exporter=None,  # type: ignore[arg-type]
    )
    result = response_collector(context)["responses"]
    assert result.metadata["publication_project_id"] == "project_owner"
    assert result.metadata["selected_response_count"] == 1
    assert result.data[0]["answers"] == {"score": 4, "department": "IT"}
