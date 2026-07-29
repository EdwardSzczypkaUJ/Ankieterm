from __future__ import annotations

import zipfile
from pathlib import Path

import matplotlib.image as mpimg
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from core.data_model_executor import DataModelExecutor
from core.data_model_registry import DataModelRegistry
from core.dataset_registry import DatasetRegistry
from core.source_registry import SourceRegistry
from survey_studio.ai import AIConfiguration, AIService, AIServiceError
from survey_studio.charts import REPORT_PALETTE, ChartService
from survey_studio.datasets import DatasetLoader
from survey_studio.domain import (
    ChartSpec,
    ChartType,
    FilterCondition,
    FilterGroup,
    FilterOperator,
    NarrativePlan,
    Question,
    QuestionType,
    ReportSpec,
    UserProfile,
)
from survey_studio.filtering import FilterEngine
from survey_studio.profiling import ProfilingService
from survey_studio.reports import ReportBuilder
from survey_studio.repository import StudioRepository
from survey_studio.sql_query import SafeSqlEngine, UnsafeQueryError
from survey_studio.storage import AtomicJsonStore, ensure_within
from survey_studio.surveys import SurveyService, SurveyValidationError


def test_atomic_store_and_path_guard(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "value.json"
    store = AtomicJsonStore()
    store.write(path, {"zażółć": 1})
    assert store.read(path, {}) == {"zażółć": 1}
    store.update(path, {"new": True})
    assert store.read(path, {})["new"] is True
    assert ensure_within(tmp_path, path) == path.resolve()
    with pytest.raises(ValueError):
        ensure_within(tmp_path, tmp_path.parent / "escape.txt")


def test_portable_recovery_of_legacy_windows_path(tmp_path: Path) -> None:
    upload = tmp_path / ".workflow" / "uploads" / "source_demo"
    upload.mkdir(parents=True)
    csv_path = upload / "answers.csv"
    pd.DataFrame({"answer": ["A", "B"]}).to_csv(csv_path, index=False, sep=";")
    source_registry = SourceRegistry(tmp_path)
    source = source_registry.create_source(
        source_id="source_demo",
        label="answers",
        source_type="csv",
        status="validated",
        config={"path": r"C:\old\project\answers.csv", "delimiter": ";", "encoding": "utf-8"},
    )
    source["preview"] = {"path": r"C:\old\project\answers.csv", "rows_preview": 2}
    source_registry.save_source(source, set_active=False)
    DatasetRegistry(tmp_path).save_dataset(
        {
            "dataset_id": "dataset_demo",
            "source_id": "source_demo",
            "source_type": "csv",
            "path": r"C:\old\project\answers.csv",
            "status": "validated",
        }
    )
    loader = DatasetLoader(tmp_path)
    frame = loader.load("dataset_demo")
    assert frame.to_dict(orient="list") == {"answer": ["A", "B"]}
    repaired = loader.repair_portable_paths()
    expected_path = ".workflow/uploads/source_demo/answers.csv"
    assert repaired[0]["new_path"] == expected_path
    dataset = DatasetRegistry(tmp_path).get_dataset("dataset_demo")
    source = SourceRegistry(tmp_path).get_source("source_demo")
    assert dataset is not None and dataset["path"] == expected_path
    assert dataset["materialized_path"] == expected_path
    assert source is not None and source["config"]["path"] == expected_path
    assert source["preview"]["path"] == expected_path
    assert loader.repair_portable_paths() == []
    assert not (tmp_path / ".workflow" / "datasets" / "dataset_demo.json.json").exists()


def test_dataset_display_names_use_user_labels_instead_of_technical_ids(tmp_path: Path) -> None:
    sources = SourceRegistry(tmp_path)
    sources.create_source(
        source_id="source_technical_123",
        label="Odpowiedzi klientów — lipiec",
        source_type="csv",
        status="validated",
    )
    DatasetRegistry(tmp_path).save_dataset(
        {
            "dataset_id": "dataset_source_technical_123",
            "source_id": "source_technical_123",
            "source_type": "csv",
            "status": "validated",
        }
    )
    DataModelRegistry(tmp_path).create_model(model_id="dm_clients", model_name="Połączony model klientów")
    DatasetRegistry(tmp_path).save_dataset(
        {
            "dataset_id": "modeled_dm_clients",
            "source_id": "data_model_dm_clients",
            "source_label": "data_model_dm_clients",
            "model_id": "dm_clients",
            "dataset_kind": "modeled",
            "status": "ready",
        }
    )

    rows = {item["dataset_id"]: item for item in DatasetLoader(tmp_path).list_metadata()}
    assert rows["dataset_source_technical_123"]["display_name"] == "Odpowiedzi klientów — lipiec"
    assert rows["modeled_dm_clients"]["display_name"] == "Połączony model klientów"
    assert "technical" not in rows["dataset_source_technical_123"]["display_name"].casefold()


def test_filter_and_profiling_pickers_render_user_dataset_names() -> None:
    app = Path(__file__).resolve().parent / "_dataset_names_apptest_app.py"
    at = AppTest.from_file(str(app), default_timeout=30).run()

    assert not at.exception
    dataset_pickers = [widget for widget in at.selectbox if widget.label == "Dataset"]
    assert len(dataset_pickers) == 2
    assert all(widget.options == ["Badanie satysfakcji klientów"] for widget in dataset_pickers)
    assert all("technical" not in option.casefold() for widget in dataset_pickers for option in widget.options)


def test_survey_lifecycle_materializes_analytical_dataset(tmp_path: Path) -> None:
    service = SurveyService(tmp_path)
    survey = service.create_survey(
        title="Satysfakcja",
        consent_text="Zgoda",
        questions=[
            Question(
                question_id="q_score",
                label="Ocena",
                question_type=QuestionType.RATING,
                min_value=1,
                max_value=10,
                required=True,
            ),
            Question(
                question_id="q_topics", label="Tematy", question_type=QuestionType.MULTIPLE_CHOICE, options=["A", "B"]
            ),
        ],
    )
    with pytest.raises(SurveyValidationError):
        service.submit_response(survey.survey_id, {"q_score": 8}, consent=True)
    service.publish(survey.survey_id)
    with pytest.raises(SurveyValidationError):
        service.submit_response(survey.survey_id, {"q_score": 8}, consent=False)
    service.submit_response(survey.survey_id, {"q_score": 8, "q_topics": ["A"]}, consent=True)
    frame = service.responses_dataframe(survey.survey_id)
    assert len(frame) == 1
    assert frame.loc[0, "q_topics__A"] == 1
    metadata = service.materialize_responses(survey.survey_id)
    assert metadata["dataset_kind"] == "survey_responses"
    loader = DatasetLoader(tmp_path)
    loaded = loader.load(metadata["dataset_id"])
    assert loaded.loc[0, "Ocena"] == 8
    assert list(loaded.columns[:4]) == ["Ocena", "Tematy", "Tematy — A", "Tematy — B"]
    assert loader.load_raw(metadata["dataset_id"]).loc[0, "q_score"] == 8
    assert loader.resolve_column(metadata["dataset_id"], "q_score") == "Ocena"


def test_nested_filters_and_safe_sql() -> None:
    frame = pd.DataFrame(
        {
            "industry": ["IT", "IT", "Finance", "Health"],
            "experience": [2, 8, 12, 4],
            "score": [7, 9, 8, 6],
        }
    )
    group = FilterGroup(
        combinator="and",
        conditions=[FilterCondition(column="experience", operator=FilterOperator.GTE, value=5)],
        groups=[
            FilterGroup(
                combinator="or",
                conditions=[
                    FilterCondition(column="industry", operator=FilterOperator.EQ, value="IT"),
                    FilterCondition(column="industry", operator=FilterOperator.EQ, value="Finance"),
                ],
            )
        ],
    )
    selected = FilterEngine().apply(frame, group)
    assert selected["experience"].tolist() == [8, 12]

    result = SafeSqlEngine().execute(frame, "SELECT industry, AVG(score) AS avg_score FROM data GROUP BY industry")
    assert set(result.frame.columns) == {"industry", "avg_score"}
    with pytest.raises(UnsafeQueryError):
        SafeSqlEngine().execute(frame, "DELETE FROM data")
    with pytest.raises(UnsafeQueryError):
        SafeSqlEngine().execute(frame, "SELECT * FROM data; DROP TABLE data")


def test_profile_chart_and_ai_fallback() -> None:
    frame = pd.DataFrame(
        {
            "group": ["A", "A", "B", "B"],
            "score": [2, 4, 5, 7],
            "respondent_id": ["r1", "r2", "r3", "r4"],
        }
    )
    profile = ProfilingService().profile(frame, dataset_id="demo")
    assert profile["overview"]["row_count"] == 4
    assert profile["overview"]["quality_score"] == 100
    specs = ChartService().recommend(frame)
    assert specs
    assert all(spec.x != "respondent_id" for spec in specs)

    ai = AIService(config=AIConfiguration(provider="disabled"))
    context = ProfilingService.compact_context(profile)
    filter_plan = ai.plan_filter("score powyżej 3", context)
    assert filter_plan.filter.conditions[0].column == "score"
    sql_plan = ai.plan_sql("średnia score według group", context)
    assert "AVG" in sql_plan.sql.upper()
    survey_plan = ai.draft_survey("Badanie jakości obsługi")
    assert survey_plan.questions


def test_ai_narrative_uses_model_when_available_and_falls_back_without_breaking_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ai = AIService(
        config=AIConfiguration(provider="openai", api_key="test-key", model="test-model")
    )
    context = {
        "overview": {"row_count": 10, "column_count": 2, "missing_share": 0.1, "quality_score": 90},
        "columns": [],
    }

    monkeypatch.setattr(
        ai,
        "narrative",
        lambda **_: NarrativePlan(
            executive_summary="AI summary",
            interpretation="AI interpretation",
            findings=["AI finding"],
        ),
    )
    generated = ai.narrative_with_fallback(report_goal="Cel", context=context, prefer_ai=True)
    assert generated.used_ai is True
    assert generated.source == "ai"
    assert generated.model == "test-model"
    assert generated.narrative.interpretation == "AI interpretation"

    def fail(**_: object) -> NarrativePlan:
        raise AIServiceError("temporary provider failure")

    monkeypatch.setattr(ai, "narrative", fail)
    fallback = ai.narrative_with_fallback(report_goal="Cel", context=context, prefer_ai=True)
    assert fallback.used_ai is False
    assert fallback.source == "local"
    assert "temporary provider failure" in fallback.error
    assert fallback.narrative.interpretation
    assert fallback.narrative.findings


def test_real_data_model_execution_and_materialization(tmp_path: Path) -> None:
    loader = DatasetLoader(tmp_path)
    loader.register_dataframe(pd.DataFrame({"id": [1, 2], "name": ["A", "B"]}), dataset_id="people", label="People")
    loader.register_dataframe(pd.DataFrame({"person_id": [1, 2], "score": [8, 9]}), dataset_id="scores", label="Scores")
    model = DataModelRegistry(tmp_path).create_model(
        model_name="joined",
        base_dataset_id="people",
        input_dataset_ids=["people", "scores"],
        joins=[
            {
                "left_dataset_id": "people",
                "right_dataset_id": "scores",
                "join_type": "left",
                "conditions": [{"left_field": "id", "right_field": "person_id", "op": "="}],
            }
        ],
        projection=[
            {"source": "people.name", "output_name": "person", "include": True},
            {"source": "scores.score", "output_name": "score", "include": True},
        ],
    )
    executor = DataModelExecutor(tmp_path)
    assert executor.validate(model) == []
    frame = executor.execute(model)
    assert frame.to_dict(orient="records") == [{"person": "A", "score": 8}, {"person": "B", "score": 9}]
    preview = executor.preview(model, rows=1)
    assert preview["status"] == "ok"
    assert preview["row_count"] == 2
    assert preview["columns"] == ["person", "score"]
    assert preview["rows_preview"] == [{"person": "A", "score": 8}]
    metadata = executor.materialize(model)
    assert metadata["row_count"] == 2
    assert DatasetLoader(tmp_path).load(metadata["dataset_id"]).shape == (2, 2)


def test_report_bundle_and_personal_template(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SURVEY_STUDIO_STATIC_RENDERER", "matplotlib")
    frame = pd.DataFrame({"group": ["A", "B"], "score": [8, 6]})
    repo = StudioRepository(tmp_path)
    user = repo.save_user(UserProfile(user_id="anna", display_name="Anna"))
    profile = ProfilingService(tmp_path).profile(frame, dataset_id="demo")
    builder = ReportBuilder(tmp_path)
    template = builder.default_template("anna")
    template.include_raw_table = True
    repo.save_template(template)
    spec = ReportSpec(
        title="Raport testowy",
        owner_id="anna",
        dataset_id="demo",
        dataset_label="Badanie satysfakcji klientów",
        narrative_source="ai",
        narrative_provider="openai",
        narrative_model="test-model",
        include_ai_narrative=True,
        chart_specs=[
            ChartSpec(
                title="Liczebność grup",
                chart_type=ChartType.BAR,
                x="group",
                aggregation="count",
                explanation="Rozkład odpowiedzi według grupy.",
            )
        ],
    )
    artifacts = builder.build(
        frame,
        spec=spec,
        profile=profile,
        template=template,
        narrative={
            "executive_summary": "Podsumowanie.",
            "interpretation": "Rozkład wskazuje na zauważalną różnicę między grupami.",
            "findings": ["Wniosek"],
            "recommendations": ["Rekomendacja"],
            "caveats": ["Ograniczenie"],
        },
        author=user,
        save_as_template_name="Anna — cykliczny",
    )
    assert artifacts.html.exists()
    assert artifacts.docx and artifacts.docx.exists()
    assert artifacts.xlsx and artifacts.xlsx.exists()
    assert artifacts.bundle.exists()
    assert (artifacts.directory / "images" / "chart_1.png").stat().st_size > 1_000
    html_text = artifacts.html.read_text(encoding="utf-8")
    assert "images/chart_1.png" in html_text
    assert "linear-gradient" in html_text
    assert "#2563EB" in html_text or "#2563eb" in html_text
    assert "print-color-adjust:exact" in html_text
    assert "grayscale" not in html_text.casefold()
    assert "Interpretacja analityczna" in html_text
    assert "AI · test-model" in html_text
    assert "Badanie satysfakcji klientów" in html_text
    markdown_text = artifacts.markdown.read_text(encoding="utf-8")
    assert "Interpretacja analityczna" in markdown_text
    assert "Badanie satysfakcji klientów" in markdown_text
    manifest = AtomicJsonStore().read(artifacts.manifest, {})
    assert manifest["narrative_provenance"] == {
        "source": "ai",
        "provider": "openai",
        "model": "test-model",
    }
    figure = ChartService().build(
        frame,
        ChartSpec(title="Kolorowy wykres", chart_type=ChartType.BAR, x="group", aggregation="count"),
    )
    assert list(figure.layout.colorway) == REPORT_PALETTE
    assert {str(trace.marker.color) for trace in figure.data}.issubset(set(REPORT_PALETTE))
    chart_image = mpimg.imread(artifacts.directory / "images" / "chart_1.png")
    rgb = chart_image[..., :3]
    chroma = rgb.max(axis=2) - rgb.min(axis=2)
    assert int((chroma > 0.08).sum()) > 100
    with zipfile.ZipFile(artifacts.bundle) as archive:
        names = set(archive.namelist())
    assert {"report.html", "report.md", "report.docx", "manifest.json", "images/chart_1.png"}.issubset(names)
    assert len(repo.list_templates("anna")) == 2
    assert len(repo.list_reports("anna")) == 1
