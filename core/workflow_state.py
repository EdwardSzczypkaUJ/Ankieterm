from __future__ import annotations

from pathlib import Path
from typing import Optional

from core.app_state import AppState
from core.workflow_registry import clamp_step_key
from core.workflow_runner import WorkflowRunner


class WorkflowState:
    ROOT_KEY = "workflow.selected_analysis"
    STEP_KEY = "workflow.current_step"
    SOURCE_KEY = "workflow.selected_source"

    def __init__(self, state: Optional[AppState] = None) -> None:
        self.state = state or AppState.instance()
        self.runner = WorkflowRunner()

    def selected_analysis(self) -> Optional[str]:
        value = self.state.get(self.ROOT_KEY, None)
        return str(value) if value else None

    def set_selected_analysis(self, path: str | Path | None) -> None:
        self.state.set(self.ROOT_KEY, str(path) if path else None)

    def current_step(self) -> str:
        return clamp_step_key(self.state.get(self.STEP_KEY, None))

    def set_current_step(self, step_key: str) -> str:
        step_key = clamp_step_key(step_key)
        self.state.set(self.STEP_KEY, step_key)
        analysis = self.selected_analysis()
        if analysis:
            self.runner.set_current_step(analysis, step_key)
        return step_key

    def selected_source(self) -> Optional[str]:
        value = self.state.get(self.SOURCE_KEY, None)
        return str(value) if value else None

    def set_selected_source(self, source_id: str | None) -> None:
        self.state.set(self.SOURCE_KEY, str(source_id) if source_id else None)
