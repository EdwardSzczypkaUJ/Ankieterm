from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import streamlit as st

from core.source_registry import SourceRegistry
from ui.panels.integrated_analysis_step_panel import IntegratedAnalysisStepPanel

analysis = Path(tempfile.gettempdir()) / "stage_a_relative_source_path_apptest"
if not st.session_state.get("relative_source_path.fixture_ready"):
    shutil.rmtree(analysis, ignore_errors=True)
    upload = analysis / ".workflow" / "uploads" / "source_6db37c8d00" / "welcome.csv"
    upload.parent.mkdir(parents=True, exist_ok=True)
    upload.write_text("name,age\nAda,31\nJan,17\n", encoding="utf-8")
    registry = SourceRegistry(analysis)
    registry.create_source(
        source_id="source_6db37c8d00",
        label="welcome",
        source_type="csv",
        status="validated",
        config={
            "path": ".workflow/uploads/source_6db37c8d00/welcome.csv",
            "delimiter": ",",
            "encoding": "utf-8",
            "header": True,
            "preview_rows": 50,
        },
    )
    st.session_state["relative_source_path.fixture_ready"] = True


class TestState:
    def __init__(self) -> None:
        self.values = {
            "workflow.active_analysis": str(analysis),
            "workflow.active_step": "sources",
            "workflow.selection_kind": "workflow_step",
            "workflow.active_source_id": "source_6db37c8d00",
        }

    def get(self, key: str, default=None):
        return self.values.get(key, default)

    def set(self, key: str, value) -> None:
        self.values[key] = value


panel = IntegratedAnalysisStepPanel(TestState())
panel._instance_id = "tests.relative_source_path"
panel._key_slot = "tests.relative_source_path"
panel._area = "body"
panel.render()
