from __future__ import annotations

import json
import shutil
from pathlib import Path

import streamlit as st

from ui.panels.integrated_analysis_step_panel import IntegratedAnalysisStepPanel


class State:
    def __init__(self, values: dict[str, object]) -> None:
        self.values = dict(values)

    def get(self, key: str, default=None):
        return self.values.get(key, default)

    def set(self, key: str, value) -> None:
        self.values[key] = value


analysis = Path("/tmp/survey-studio-survey-lifecycle-apptest") / "Badanie"
if not st.session_state.get("survey_lifecycle.fixture_ready"):
    shutil.rmtree(analysis.parent, ignore_errors=True)
    analysis.mkdir(parents=True, exist_ok=True)
    (analysis / "meta.json").write_text(
        json.dumps({"kind": "analysis", "name": analysis.name}),
        encoding="utf-8",
    )
    st.session_state["survey_lifecycle.fixture_ready"] = True

state = State(
    {
        "workflow.active_analysis": str(analysis),
        "workflow.active_step": None,
        "workflow.selection_kind": "analysis",
    }
)
IntegratedAnalysisStepPanel(state).render()
