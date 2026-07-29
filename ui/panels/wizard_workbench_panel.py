from __future__ import annotations

from pathlib import Path
from typing import Optional

import streamlit as st

from core.fs_service import ANALYSIS_FILES
from core.source_registry import SourceRegistry, SOURCE_TYPES
from core.workflow_registry import iter_steps, step_index
from core.workflow_runner import WorkflowRunner
from core.workflow_state import WorkflowState
from ui.panels.base_panel import BasePanel
from ui.widgets import Widgets as W


class WizardWorkbenchPanel(BasePanel):
    key = "wizard-workbench"

    def __init__(self, state) -> None:
        super().__init__(state=state)
        self.runner = WorkflowRunner()
        self.workflow_state = WorkflowState(state)
        self.sources = SourceRegistry()
        self._new_source_label = self.sv("wizard.source.label", default="")
        self._new_source_type = self.sv("wizard.source.type", default="csv")
        self._new_source_location = self.sv("wizard.source.location", default="")
        self._new_source_notes = self.sv("wizard.source.notes", default="")

    def _selected_analysis_abs(self) -> Optional[str]:
        root = self.state.get("projects_root", None)
        sp = self.state.get("projects.selected_path", None)
        if not root or not sp:
            return None
        if isinstance(sp, list):
            sp = tuple(sp)
        if not isinstance(sp, tuple):
            return None
        parts = list(sp)
        if parts and parts[0] == Path(root).name:
            parts = parts[1:]
        abs_path = str(Path(root, *parts).resolve())
        p = Path(abs_path)
        if p.is_dir() and all((p / f).exists() for f in ANALYSIS_FILES):
            return abs_path
        return None

    def _button_id(self, name: str) -> str:
        return f"wizard.{name}"

    def render(self, area: str = "body") -> None:
        W.header(self, "Wizard workbench", level=2)
        W.caption(self, "Foundation + Stage 1a: multi-project, multi-analysis, multi-source workflow scaffold.")

        analysis_abs = self._selected_analysis_abs()
        if analysis_abs:
            self.workflow_state.set_selected_analysis(analysis_abs)

        if not analysis_abs:
            W.warning(self,"Select an analysis directory in the Projects tree to initialize and manage workflow sources.")
            return

        W.caption(self, f"Selected analysis: `{analysis_abs}`")

        exists = self.runner.exists(analysis_abs)
        if not exists:
            W.info(self,"Workflow scaffold is not initialized for this analysis yet.")
            if W.button(self, label="Initialize workflow", widget_id=self._button_id("init")):
                self.runner.ensure(analysis_abs)
                self.workflow_state.set_current_step(iter_steps()[0].key)
                st.rerun()
            return

        data = self.runner.load(analysis_abs)
        summary = self.runner.summary(analysis_abs)
        current_step = data["meta"].get("current_step") or self.workflow_state.current_step()      
        self.workflow_state.set_current_step(current_step)
        source_items = self.sources.list_sources(analysis_abs)

        cols = W.columns(self,5)
        with cols[0]: W.caption(self,f"Total steps: **{summary['total']}**")
        with cols[1]: W.caption(self,f"Done: **{summary['done']}**")
        with cols[2]: W.caption(self,f"In progress: **{summary['in_progress']}**")
        with cols[3]: W.caption(self,f"Sources: **{summary['source_count']}**")
        with cols[4]: W.caption(self,f"Datasets: **{summary['dataset_count']}**")

        with W.expander(self, "Workflow steps", expanded=True):
            for idx, step in enumerate(data["steps"], start=1):
                status = step.get("status") or "todo"
                marker = {"done": "[x]", "in_progress": "[~]", "todo": "[ ]"}.get(status, "[ ]")
                current_mark = " ← current" if step.get("key") == current_step else ""
                W.write(f"{marker} {idx}. {step.get('title')} — {step.get('description')}{current_mark}")

        idx_now = step_index(current_step)
        prev_key = data["steps"][idx_now - 1]["key"] if idx_now > 0 else None
        next_key = data["steps"][idx_now + 1]["key"] if idx_now < len(data["steps"]) - 1 else None

        with W.expander(self, "Current step", expanded=True):
            current = data["steps"][idx_now]
            W.header(self, current.get("title") or "Step", level=3)
            W.write(current.get("description") or "")
            W.caption(self,f"Artifact file: `{current.get('artifact')}`")
            W.caption(self,f"Workflow folder: `{summary['root']}`")

            action_cols = W.columns(self,4)
            with action_cols[0]:
                if W.button(self, label="Mark in progress", widget_id=self._button_id("progress")):
                    self.runner.set_step_status(analysis_abs, current.get("key"), "in_progress")
                    st.rerun()
            with action_cols[1]:
                if W.button(self, label="Mark done", widget_id=self._button_id("done")):
                    self.runner.set_step_status(analysis_abs, current.get("key"), "done")
                    st.rerun()
            with action_cols[2]:
                if W.button(self, label="Reset step", widget_id=self._button_id("reset")):
                    self.runner.set_step_status(analysis_abs, current.get("key"), "todo")
                    st.rerun()
            with action_cols[3]:
                if W.button(self, label="Refresh", widget_id=self._button_id("refresh")):
                    st.rerun()

            nav_cols = W.columns(self,3)
            with nav_cols[0]:
                if W.button(self, label="Previous step", widget_id=self._button_id("prev"), disabled=prev_key is None):
                    if prev_key:
                        self.workflow_state.set_current_step(prev_key)
                        st.rerun()
            with nav_cols[1]:
                if W.button(self, label="Next step", widget_id=self._button_id("next"), disabled=next_key is None):
                    if next_key:
                        self.workflow_state.set_current_step(next_key)
                        st.rerun()
            with nav_cols[2]:
                if W.button(self, label="Rebuild scaffold", widget_id=self._button_id("rebuild")):
                    self.runner.ensure(analysis_abs)
                    st.rerun()

        with W.expander(self, "Data sources registry (Stage 1a)", expanded=True):
            W.caption(self,"Each analysis can register many sources. The next stage will attach reader plugins and dataset previews.")

            form_cols = W.columns(self,2)
            with form_cols[0]:
                label = W.text_input(self, label="Source label", default=str(self._new_source_label.get(trace="SVGET_WZ_SRC_LABEL") or ""), widget_id="wizard.source.label")
            with form_cols[1]:
                current_type = str(self._new_source_type.get(trace="SVGET_WZ_SRC_TYPE") or "csv")
                try:
                    idx = SOURCE_TYPES.index(current_type)
                except ValueError:
                    idx = 0
                source_type = W.selectbox(self, label="Source type", options=SOURCE_TYPES, index=idx, widget_id="wizard.source.type")
            location = W.text_input(self, label="Location / URI", default=str(self._new_source_location.get(trace="SVGET_WZ_SRC_LOC") or ""), widget_id="wizard.source.location")
            notes = W.text_input(self, label="Notes", default=str(self._new_source_notes.get(trace="SVGET_WZ_SRC_NOTES") or ""), widget_id="wizard.source.notes")

            self._new_source_label.set(label, trace="SVSET_WZ_SRC_LABEL")
            self._new_source_type.set(source_type, trace="SVSET_WZ_SRC_TYPE")
            self._new_source_location.set(location, trace="SVSET_WZ_SRC_LOC")
            self._new_source_notes.set(notes, trace="SVSET_WZ_SRC_NOTES")

            if W.button(self, label="Register source", widget_id=self._button_id("register_source")):
                self.sources.create_source(
                    analysis_abs,
                    label=label,
                    source_type=source_type,
                    location=location,
                    notes=notes,
                )
                if current_step == "workspace":
                    self.runner.set_step_status(analysis_abs, "workspace", "done")
                    self.runner.set_step_status(analysis_abs, "source", "in_progress")
                    self.workflow_state.set_current_step("source")
                self._new_source_label.set("", trace="SVSET_WZ_SRC_LABEL_CLR")
                self._new_source_location.set("", trace="SVSET_WZ_SRC_LOC_CLR")
                self._new_source_notes.set("", trace="SVSET_WZ_SRC_NOTES_CLR")
                st.rerun()

            if not source_items:
                W.info(self,"No sources registered for this analysis yet.")
            else:
                for item in source_items:
                    sid = str(item.get("source_id") or "")
                    W.write(f"- **{item.get('label') or sid}** | type=`{item.get('source_type')}` | status=`{item.get('status')}` | location=`{item.get('location')}`")
                    row = W.columns(self,3)
                    with row[0]:
                        if W.button(self, label="Select", widget_id=f"wizard.select.{sid}"):
                            self.workflow_state.set_selected_source(sid)
                            st.rerun()
                    with row[1]:
                        if W.button(self, label="Mark ready", widget_id=f"wizard.ready.{sid}"):
                            self.sources.update_source(analysis_abs, sid, status="ready")
                            st.rerun()
                    with row[2]:
                        if W.button(self, label="Delete", widget_id=f"wizard.delete.{sid}"):
                            self.sources.delete_source(analysis_abs, sid)
                            if self.workflow_state.selected_source() == sid:
                                self.workflow_state.set_selected_source(None)
                            st.rerun()

                selected_source = self.workflow_state.selected_source()
                if selected_source:
                    W.caption(self,f"Selected source: `{selected_source}`")

        with W.expander(self, "Foundation checklist", expanded=False):
            W.write("[x] Workflow scaffold inside analysis directory")
            W.write("[x] Workflow steps visible in Streamlit step-by-step panel")
            W.write("[x] Workflow artifacts visible in Projects browser")
            W.write("[x] Multi-source registry inside each analysis")
            W.write("[ ] Reader plugins and dataset previews")
            W.write("[ ] Shared workflow registry integration across future panels")

    def control_spec(self):
        return {}
