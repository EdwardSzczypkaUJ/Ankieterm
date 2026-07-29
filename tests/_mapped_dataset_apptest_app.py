from __future__ import annotations

import shutil
from pathlib import Path

import pandas as pd
import streamlit as st

from core.schema_mapping_registry import SchemaMappingRegistry
from core.value_mapping_registry import ValueMappingRegistry
from survey_studio.datasets import DatasetLoader
from survey_studio.streamlit_workspace import SurveyStudioWorkspace
from survey_studio.studio import SurveyAnalyticsStudio


class State:
    def get(self, _key: str, default=None):
        return default

    def set(self, _key: str, _value) -> None:
        return None


analysis = Path("/tmp/survey-studio-mapped-dataset-apptest")
if not st.session_state.get("mapped_dataset.fixture_ready"):
    shutil.rmtree(analysis, ignore_errors=True)
    loader = DatasetLoader(analysis)
    loader.register_dataframe(
        pd.DataFrame(
            {
                "old_score": [1, 2, 3],
                "status_code": [0, 1, 1],
                "technical": ["a", "b", "c"],
            }
        ),
        dataset_id="dataset_mapped",
        source_id="source_mapped",
        label="Badanie po mapowaniu",
        dataset_kind="studio",
        source_type="studio",
    )
    SchemaMappingRegistry(analysis).create_mapping(
        mapping_name="Nazwy biznesowe",
        dataset_id="dataset_mapped",
        source_id="source_mapped",
        status="ready",
        columns=[
            {
                "raw_name": "old_score",
                "dtype": "int64",
                "use": True,
                "display_label": "Ocena",
                "semantic_name": "Ocena respondenta",
            },
            {
                "raw_name": "status_code",
                "dtype": "int64",
                "use": True,
                "display_label": "Status",
                "semantic_name": "Status aktywności",
            },
            {
                "raw_name": "technical",
                "dtype": "object",
                "use": False,
                "display_label": "Techniczne",
                "semantic_name": "Techniczne",
            },
        ],
    )
    ValueMappingRegistry(analysis).create_mapping(
        mapping_name="Etykiety statusu",
        dataset_id="dataset_mapped",
        source_id="source_mapped",
        status="ready",
        column_mappings={
            "status_code": [
                {"from": "0", "to": "Nieaktywny"},
                {"from": "1", "to": "Aktywny"},
            ]
        },
    )
    st.session_state["mapped_dataset.fixture_ready"] = True

studio = SurveyAnalyticsStudio(analysis)
workspace = SurveyStudioWorkspace(State(), instance_id="mapped_dataset")
dataset_id, frame, metadata = workspace._dataset_picker(studio, key_suffix="mapping_test")
if dataset_id and frame is not None:
    st.dataframe(frame, hide_index=True)
    profile = workspace._profile(studio, frame, dataset_id)
    st.json(
        {
            "columns": [item["name"] for item in profile["columns"]],
            "mapping": metadata.get("mapping_summary") if metadata else {},
        }
    )
    chart_key = workspace._chart_state_key(studio, dataset_id)
    if chart_key not in st.session_state:
        st.session_state[chart_key] = [
            {
                "chart_id": "legacy_chart",
                "title": "Legacy chart",
                "chart_type": "bar",
                "x": "old_score",
                "color": "status_code",
                "aggregation": "count",
                "orientation": "v",
                "top_n": 20,
                "explanation": "",
            }
        ]
    chart_specs = workspace._get_chart_specs(studio, dataset_id)
    st.json([spec.model_dump(mode="json") for spec in chart_specs])
