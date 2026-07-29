from __future__ import annotations

import shutil
from pathlib import Path

import pandas as pd
import streamlit as st

from survey_studio.datasets import DatasetLoader
from ui.panels.data_modeler_step import render_data_modeler_step


class State:
    prefix = "data_modeler_preview.state."

    def __init__(self, values: dict[str, object]) -> None:
        for key, value in values.items():
            st.session_state.setdefault(f"{self.prefix}{key}", value)

    def get(self, key: str, default=None):
        return st.session_state.get(f"{self.prefix}{key}", default)

    def set(self, key: str, value) -> None:
        st.session_state[f"{self.prefix}{key}"] = value


analysis = Path("/tmp/stage_a_data_modeler_preview_apptest")
if not st.session_state.get("data_modeler_preview.fixture_ready"):
    shutil.rmtree(analysis, ignore_errors=True)
    analysis.mkdir(parents=True, exist_ok=True)
    DatasetLoader(analysis).register_dataframe(
        pd.DataFrame(
            {
                "respondent_id": [1, 2, 3],
                "city": ["Warszawa", "Kraków", "Gdańsk"],
                "score": [5, 4, 3],
            }
        ),
        dataset_id="survey_answers",
        label="Odpowiedzi ankietowe",
        set_active=True,
    )
    st.session_state["data_modeler_preview.fixture_ready"] = True

state = State(
    {
        "workflow.active_analysis": str(analysis),
        "workflow.active_data_model_id": "dm_preview",
    }
)
render_data_modeler_step(state)
