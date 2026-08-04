from __future__ import annotations

import os
import shutil

# This fixture must be deterministic and offline.  Process-level values take
# precedence over any developer .env discovered by SurveyAnalyticsStudio.
os.environ["MML_PROVIDER"] = "disabled"
os.environ["MML_MODEL"] = ""
os.environ["MML_OPENAI_API_KEY"] = ""
os.environ["OPENAI_API_KEY"] = ""
os.environ["AI_API_KEY"] = ""
from pathlib import Path

import pandas as pd
import streamlit as st

from core.dataset_registry import DatasetRegistry
from core.source_registry import SourceRegistry
from survey_studio.condition_tree import add_rule, empty_tree
from survey_studio.domain import ChartSpec, EvaluatorProfile, ReportTemplate, ReportTextContent
from survey_studio.report_design import capture_report_template
from survey_studio.streamlit_workspace import SurveyStudioWorkspace
from survey_studio.studio import SurveyAnalyticsStudio


class State:
    def get(self, _key: str, default=None):
        return default

    def set(self, _key: str, _value) -> None:
        return None


analysis = Path("/tmp/survey-studio-report-designer-apptest")
if not st.session_state.get("report_designer.fixture_ready"):
    shutil.rmtree(analysis, ignore_errors=True)
    upload_dir = analysis / ".workflow" / "uploads" / "source_report"
    upload_dir.mkdir(parents=True, exist_ok=True)
    data_path = upload_dir / "answers.csv"
    frame = pd.DataFrame(
        {
            "wiek": [22, 37, 44, 52],
            "miasto": ["Warszawa", "Kraków", "Warszawa", "Gdańsk"],
            "ocena": [3, 5, 4, 2],
        }
    )
    frame.to_csv(data_path, index=False)
    SourceRegistry(analysis).create_source(
        source_id="source_report",
        label="Badanie raportowe",
        source_type="csv",
        status="validated",
        config={"path": str(data_path), "delimiter": ",", "encoding": "utf-8"},
    )
    DatasetRegistry(analysis).save_dataset(
        {
            "dataset_id": "dataset_report",
            "source_id": "source_report",
            "source_type": "csv",
            "status": "validated",
            "materialized_path": str(data_path),
            "display_name": "Badanie raportowe",
        }
    )
    studio = SurveyAnalyticsStudio(analysis)
    evaluator = EvaluatorProfile(
        owner_id="default",
        name="Komitet jakości",
        role="Komitet jakości",
        priorities=["jakość danych", "ryzyko"],
        evidence_standard="strict",
    )
    studio.repository.save_evaluator_profile(evaluator)
    tree = add_rule(empty_tree(), field="wiek", operator="greater_or_equal", value=25)
    template = capture_report_template(
        analysis,
        template=ReportTemplate(owner_id="default", name="Wzorzec raportu jakości"),
        dataset_id="dataset_report",
        dataset_label="Badanie raportowe",
        frame=frame,
        metadata={"source_id": "source_report"},
        chart_specs=[ChartSpec(title="Ocena według miasta", x="miasto", y="ocena", aggregation="mean")],
        selection_definition={"tree": tree},
        filter_description="Wiek co najmniej 25 lat",
        text_content=ReportTextContent(executive_summary="Edytowalne podsumowanie wzorca."),
        evaluator_profile=evaluator,
        title="Raport jakości",
        description="Ocena wyników badania",
    )
    studio.repository.save_template(template)
    st.session_state["report_designer.fixture_ready"] = True

studio = SurveyAnalyticsStudio(analysis)
workspace = SurveyStudioWorkspace(State(), instance_id="report_designer")
st.header("Reports")
workspace._render_reports(studio)
st.header("Templates")
workspace._render_templates(studio)
