from __future__ import annotations

import shutil
from pathlib import Path

import pandas as pd
import streamlit as st

from core.dataset_registry import DatasetRegistry
from core.source_registry import SourceRegistry
from survey_studio.streamlit_workspace import SurveyStudioWorkspace
from survey_studio.studio import SurveyAnalyticsStudio


class State:
    def get(self, _key: str, default=None):
        return default

    def set(self, _key: str, _value) -> None:
        return None


analysis = Path("/tmp/survey-studio-dataset-names-apptest")
if not st.session_state.get("dataset_names.fixture_ready"):
    shutil.rmtree(analysis, ignore_errors=True)
    upload_dir = analysis / ".workflow" / "uploads" / "source_customer_satisfaction"
    upload_dir.mkdir(parents=True, exist_ok=True)
    data_path = upload_dir / "answers.csv"
    pd.DataFrame({"ocena": [8, 9], "miasto": ["Warszawa", "Gdańsk"]}).to_csv(
        data_path,
        index=False,
    )
    SourceRegistry(analysis).create_source(
        source_id="source_customer_satisfaction",
        label="Badanie satysfakcji klientów",
        source_type="csv",
        status="validated",
        config={"path": str(data_path), "delimiter": ",", "encoding": "utf-8"},
    )
    DatasetRegistry(analysis).save_dataset(
        {
            "dataset_id": "dataset_source_customer_satisfaction_technical_id",
            "source_id": "source_customer_satisfaction",
            "source_type": "csv",
            "status": "validated",
            "materialized_path": str(data_path),
        }
    )
    st.session_state["dataset_names.fixture_ready"] = True

studio = SurveyAnalyticsStudio(analysis)
workspace = SurveyStudioWorkspace(State(), instance_id="dataset_names")
st.subheader("Filters")
workspace._dataset_picker(studio, key_suffix="filters")
st.subheader("Profiling")
workspace._dataset_picker(studio, key_suffix="statistics")
