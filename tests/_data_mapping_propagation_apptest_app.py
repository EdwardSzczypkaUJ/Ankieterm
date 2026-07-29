from __future__ import annotations

import shutil
from pathlib import Path

import pandas as pd
import streamlit as st

from core.schema_mapping_registry import SchemaMappingRegistry
from core.value_mapping_registry import ValueMappingRegistry
from survey_studio.datasets import DatasetLoader
from ui.panels.data_modeler_step import render_data_modeler_step


class State:
    prefix = "data_mapping_propagation.state."

    def __init__(self, values: dict[str, object]) -> None:
        for key, value in values.items():
            st.session_state.setdefault(f"{self.prefix}{key}", value)

    def get(self, key: str, default=None):
        return st.session_state.get(f"{self.prefix}{key}", default)

    def set(self, key: str, value) -> None:
        st.session_state[f"{self.prefix}{key}"] = value


analysis = Path("/tmp/stage_a_data_mapping_propagation_apptest")
if not st.session_state.get("data_mapping_propagation.fixture_ready"):
    shutil.rmtree(analysis, ignore_errors=True)
    analysis.mkdir(parents=True, exist_ok=True)
    metadata = DatasetLoader(analysis).register_dataframe(
        pd.DataFrame(
            {
                "respondent_id": [1, 2, 3],
                "status_code": [0, 1, 1],
                "city_code": ["WAW", "KRK", "GDN"],
            }
        ),
        dataset_id="survey_answers",
        label="Odpowiedzi ankietowe",
        source_id="source_survey_answers",
        set_active=True,
    )
    source_id = str(metadata["source_id"])
    SchemaMappingRegistry(analysis).create_mapping(
        mapping_name="Nazwy raportowe",
        dataset_id="survey_answers",
        source_id=source_id,
        status="ready",
        columns=[
            {
                "raw_name": "respondent_id",
                "use": True,
                "display_label": "Respondent",
                "semantic_name": "respondent_id",
            },
            {
                "raw_name": "status_code",
                "use": True,
                "display_label": "Status odpowiedzi",
                "semantic_name": "response_status",
            },
            {
                "raw_name": "city_code",
                "use": True,
                "display_label": "Miasto",
                "semantic_name": "city",
            },
        ],
    )
    ValueMappingRegistry(analysis).create_mapping(
        mapping_name="Etykiety odpowiedzi",
        dataset_id="survey_answers",
        source_id=source_id,
        status="ready",
        column_mappings={
            "status_code": [
                {"from": "0", "to": "Niekompletna"},
                {"from": "1", "to": "Kompletna"},
            ],
            "city_code": [
                {"from": "WAW", "to": "Warszawa"},
                {"from": "KRK", "to": "Kraków"},
                {"from": "GDN", "to": "Gdańsk"},
            ],
        },
    )
    st.session_state["data_mapping_propagation.fixture_ready"] = True

state = State(
    {
        "workflow.active_analysis": str(analysis),
        "workflow.active_data_model_id": "dm_mapping_preview",
    }
)
render_data_modeler_step(state)
