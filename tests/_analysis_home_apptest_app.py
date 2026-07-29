from __future__ import annotations

import json
import tempfile
from pathlib import Path

from ui.panels.integrated_analysis_step_panel import IntegratedAnalysisStepPanel


class State:
    def __init__(self, values: dict[str, object]) -> None:
        self.values = dict(values)

    def get(self, key: str, default=None):
        return self.values.get(key, default)

    def set(self, key: str, value) -> None:
        self.values[key] = value


analysis = Path(tempfile.mkdtemp(prefix="survey-studio-analysis-home-")) / "Badanie"
analysis.mkdir(parents=True, exist_ok=True)
(analysis / "meta.json").write_text(
    json.dumps({"kind": "analysis", "name": analysis.name}),
    encoding="utf-8",
)
state = State(
    {
        "workflow.active_analysis": str(analysis),
        "workflow.active_step": None,
        "workflow.selection_kind": "analysis",
    }
)
IntegratedAnalysisStepPanel(state).render()
