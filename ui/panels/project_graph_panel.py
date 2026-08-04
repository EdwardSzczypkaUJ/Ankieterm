from __future__ import annotations

import io
import json
from contextlib import nullcontext
from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pandas as pd
import streamlit as st

from ankieterm_blocks.dataset_catalog import DatasetCatalog, source_config_available
from ankieterm_blocks.ai_demo import evaluate_ai_demo_readiness
from ankieterm_blocks.dataset_context import publish_shared_input_context
from ankieterm_blocks.editor_support import (
    IMPLEMENTATION_PROFILES,
    deep_diff,
    deep_merge,
    profile_for,
)
from ankieterm_blocks.executors import ArtifactValue, ExecutionContext
from ankieterm_blocks.form_publication import (
    FormResponseStore,
    FormSubmissionError,
    collector_instances_for_publication,
    mark_response_pipeline_stale,
    publication_field_specs,
    response_import_columns,
)
from ankieterm_blocks.friendly_editors import (
    advanced_json_editor,
    editor_metadata,
    render_friendly_config_editor,
    render_report_type_setup,
    reset_editor_state,
)
from ankieterm_blocks.friendly_preview import build_block_preview
from ankieterm_blocks.graph import (
    GraphEditorService,
    GraphExporter,
    GraphValidator,
    SelectionCoordinator,
    artifact_type_compatible,
)
from ankieterm_blocks.graph_component import available as graph_available
from ankieterm_blocks.graph_component import diagnostic as graph_diagnostic
from ankieterm_blocks.graph_component import project_graph as render_graph_component
from ankieterm_blocks.models import (
    ArtifactVisibility,
    BlockDefinition,
    Connection,
    DefinitionStatus,
    ExecutionMode,
    GraphMode,
    GraphViewState,
    NodeViewState,
    ProjectExecution,
    ProjectGraph,
    ProjectVisibility,
    RuntimeStatus,
    VersionMode,
    ViewportState,
    new_id,
    safe_slug,
)
from ankieterm_blocks.runtime import ArtifactCodec, ProjectRuntime
from ankieterm_blocks.report_connections import build_report_setup_plan
from ankieterm_blocks.source_io import read_configured_source
from ankieterm_blocks.samples import ensure_samples_installed
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)
from ankieterm_blocks.ui_projection import GraphProjectionBuilder
from core.app_state import AppState
from core.entity_i18n import (
    definition_display_name,
    instance_display_name,
    project_display_description,
    project_display_name,
)
from core.i18n import _tr, get_lang
try:
    from core.safe_mask import mask_value
except Exception:  # pragma: no cover - optional hardening fallback
    def mask_value(value: Any, **_: Any) -> Any:
        return value
from ui.panels.base_panel import BasePanel
from ui.panels.artifact_gallery import render_project_result_gallery
from ui.grouping_quality import render_grouping_quality
from ui.report_formats import resolve_report_format_path

_STATUS_ICON = {
    "DRAFT": "○",
    "PENDING": "◌",
    "RUNNING": "▶",
    "WAITING": "⏸",
    "READY": "✓",
    "STALE": "↻",
    "BLOCKED": "⛔",
    "FAILED": "✕",
    "ARCHIVED": "◇",
    "DISABLED": "⊘",
}


class ProjectGraphPanel(BasePanel):
    """Three-area constructor, runner and lineage view for the canonical DAG."""

    key = "graph-projects"

    def __init__(
        self,
        state: Any = None,
        mode: str = "constructor",
        selected_project_id: str | None = None,
        interface_mode: str | None = None,
        show_project_selector: bool = True,
        show_create: bool = True,
        embedded: bool = False,
        read_only: bool = False,
        instance_id: str | None = None,
    ) -> None:
        super().__init__(state=state or AppState.instance(), instance_id=instance_id)
        self.mode = str(mode or "constructor")
        self.requested_project_id = str(selected_project_id or "").strip() or None
        normalized_interface = str(interface_mode or "").strip().casefold()
        self.interface_mode = normalized_interface if normalized_interface in {"canvas", "forms"} else None
        self.show_project_selector = bool(show_project_selector)
        self.show_create = bool(show_create)
        self.embedded = bool(embedded)
        self.read_only = bool(read_only)
        self.paths = PlatformPaths()
        self.library = LibraryRepository(self.paths)
        self.projects = ProjectRepository(self.paths)
        self.datasets = DatasetCatalog(self.library, self.projects)
        self.artifacts = ArtifactRepository(self.projects)
        self.executions = ExecutionRepository(self.projects)
        self.editor = GraphEditorService(self.library, self.projects)
        self.validator = GraphValidator(self.library, self.projects)
        self.exporter = GraphExporter(self.library)
        self.runtime = ProjectRuntime(self.library, self.projects, self.artifacts, self.executions)
        self.codec = ArtifactCodec(self.artifacts)
        self.projection = GraphProjectionBuilder(self.library, self.projects, self.artifacts)
        self.selection = SelectionCoordinator(self.state)
        self._bootstrap_access_error: OSError | None = None
        try:
            ensure_samples_installed(self.library, self.projects)
        except OSError as exc:
            # Existing user projects/definitions remain readable even when the
            # optional built-in catalog cannot be refreshed in a locked or
            # read-only application directory.
            self._bootstrap_access_error = exc
        try:
            self.state.set_persistent(SelectionCoordinator.PROJECT_KEY, True)
        except Exception:
            pass

    def _k(self, suffix: str) -> str:
        return f"{getattr(self, '_key_slot', self._instance_id)}::{suffix}"

    @staticmethod
    def _instance_dialog_state_key(project_id: str) -> str:
        return f"blocks.instance_editor_dialog::{project_id}"

    def _request_instance_dialog(self, project_id: str, instance_id: str | None) -> None:
        """Open the dedicated block editor dialog on the next render.

        The dialog request lives in application state rather than inside the
        custom graph component.  This keeps graph callbacks small and lets the
        same editor be opened from the canvas, tree or toolbar.
        """

        self.state.set(
            self._instance_dialog_state_key(project_id),
            str(instance_id or "").strip() or None,
        )

    def _close_instance_dialog(self, project_id: str) -> None:
        self.state.set(self._instance_dialog_state_key(project_id), None)

    @staticmethod
    def _add_dialog_state_key(project_id: str) -> str:
        return f"blocks.add_block_dialog::{project_id}"

    def _request_add_dialog(self, project_id: str) -> None:
        """Open the add-block wizard next to the canvas instead of above it.

        Earlier versions only switched an inline section rendered above the
        large graph.  Streamlit preserved the user's scroll position, so the
        Add button appeared to do nothing.  A dedicated dialog gives immediate
        feedback and keeps the operation close to the clicked canvas action.
        """

        self.state.set(self._add_dialog_state_key(project_id), True)

    def _close_add_dialog(self, project_id: str) -> None:
        self.state.set(self._add_dialog_state_key(project_id), False)

    @staticmethod
    def _remove_request_state_key(project_id: str) -> str:
        return f"blocks.pending_remove::{project_id}"

    def _pin_remove_request(
        self,
        project: ProjectGraph,
        instance_id: str,
        *,
        source: str,
    ) -> None:
        """Pin removal to one exact instance and one reviewed graph revision.

        A removal request is deliberately richer than the current selection.
        Streamlit widgets, the tree and the custom graph can rerun independently;
        therefore confirmation must never derive the target again from whichever
        widget happens to render last.  The request captures the immutable identity
        reviewed by the user and is invalidated by every later selection change.
        """

        instance = project.instances.get(instance_id)
        if instance is None:
            self.state.set(self._remove_request_state_key(project.project_id), None)
            return
        token = self.selection.token()
        self.state.set(
            self._remove_request_state_key(project.project_id),
            {
                "request_id": new_id("remove_request"),
                "project_id": project.project_id,
                "instance_id": instance_id,
                "instance_name": instance_display_name(project, instance),
                "definition_id": str(instance.definition_id),
                "graph_revision": int(project.graph_revision),
                "selection_epoch": int(getattr(token, "selection_epoch", 0) or 0),
                "source": str(source or "remove"),
            },
        )

    def _pending_remove_request(self, project: ProjectGraph) -> dict[str, Any] | None:
        raw = self.state.get(self._remove_request_state_key(project.project_id), None)
        if not isinstance(raw, Mapping):
            return None
        instance_id = str(raw.get("instance_id") or "").strip()
        request_project_id = str(raw.get("project_id") or project.project_id).strip()
        if not instance_id or request_project_id != project.project_id:
            return None
        return {
            "request_id": str(raw.get("request_id") or "").strip(),
            "project_id": request_project_id,
            "instance_id": instance_id,
            "instance_name": str(raw.get("instance_name") or instance_id),
            "definition_id": str(raw.get("definition_id") or ""),
            "graph_revision": int(raw.get("graph_revision") or 0),
            "selection_epoch": int(raw.get("selection_epoch") or 0),
            "source": str(raw.get("source") or "remove"),
        }

    def _clear_remove_request(self, project_id: str) -> None:
        self.state.set(self._remove_request_state_key(project_id), None)

    def _clear_project_structure_widget_state(self, project_id: str) -> None:
        """Drop only selection widgets belonging to one structurally changed project.

        Streamlit keeps keyed widget values independently of the canonical graph.
        After a deletion an old selectbox value can refer to a node that no longer
        exists.  Clearing these local widget values lets the next render rebuild
        them from ``SelectionCoordinator`` and the freshly persisted graph.
        """

        try:
            keys = list(st.session_state.keys())
        except Exception:
            return
        markers = (
            f"structure-selector::canvas::{project_id}",
            f"structure-selector::forms::{project_id}",
            f"graph-component::{project_id}",
        )
        for key in keys:
            text = str(key)
            if any(marker in text for marker in markers):
                try:
                    del st.session_state[key]
                except Exception:
                    pass

    def _reconcile_project_view(
        self,
        project: ProjectGraph,
        view: GraphViewState | None,
        *,
        persist: bool = True,
    ) -> GraphViewState:
        """Keep graphical presentation state in exact lockstep with ProjectGraph."""

        reconciled, changed = self.exporter.reconcile_view(project, view)
        if changed and persist:
            return self.projects.save_view(reconciled)
        return reconciled

    @staticmethod
    def _rerun() -> None:
        """Request a Streamlit rerun without swallowing control-flow exceptions.

        ``st.rerun()`` stops the current script by raising Streamlit's private
        rerun exception.  Catching a broad ``Exception`` here can consume that
        signal on some Streamlit releases and makes menu actions appear slow or
        ineffective.  Feature-detect the modern API instead and let its control
        flow propagate normally.
        """

        rerun = getattr(st, "rerun", None)
        if callable(rerun):
            rerun()
            return
        legacy_rerun = getattr(st, "experimental_rerun", None)
        if callable(legacy_rerun):
            legacy_rerun()

    @staticmethod
    def _graph_labels() -> dict[str, str]:
        """Localized labels consumed by the controlled SVG graph component."""

        return {
            "inputs": _tr("Inputs"),
            "outputs": _tr("Outputs"),
            "artifacts": _tr("Artifacts"),
            "connections": _tr("Connections"),
            "definition_usages": _tr("Definition usages"),
            "external_projects": _tr("External projects"),
            "add_block": _tr("Add block"),
            "edit_selected": _tr("Edit selected block"),
            "duplicate_selected": _tr("Duplicate selected block"),
            "remove_selected": _tr("Remove selected block"),
            "select_to_edit": _tr("Click a block to open its dedicated editor. Drag ports to create typed connections."),
            "read_only_hint": _tr("Read-only example. Create a working copy to edit blocks and connections."),
        }

    def _create_project(self) -> None:
        with st.expander(f"➕ {_tr('New project')}", expanded=self.mode == "new"):
            with st.form(self._k("new-project-form")):
                name = st.text_input(_tr("Project name"), value=_tr("New block project"))
                description = st.text_area(_tr("Description"), value=_tr("The project is a graph of reusable block instances."))
                tags_text = st.text_input(_tr("Tags"), value="")
                icon = st.text_input(_tr("Icon"), value="🧩", max_chars=4)
                submitted = st.form_submit_button(_tr("Create project"), type="primary")
            if submitted:
                try:
                    project = ProjectGraph(
                        project_id=new_id("project"),
                        name=name,
                        description=description,
                        tags=[item.strip() for item in tags_text.split(",") if item.strip()],
                        icon=icon or "🧩",
                    )
                    self.projects.create(project)
                    view = self.projects.get_view(project.project_id) or GraphViewState(project_id=project.project_id)
                    self.selection.select(
                        project_id=project.project_id,
                        node_id=None,
                        graph_revision=project.graph_revision,
                        view_revision=view.view_revision,
                        source="project-create",
                    )
                    st.success(_tr("Project created."))
                    self._rerun()
                except Exception as exc:
                    st.error(str(exc))

    def _project_pool(self) -> list[ProjectGraph]:
        projects = self.projects.list_projects(include_archived=False)
        if self.mode == "ready":
            return [project for project in projects if bool(project.metadata.get("ready_project"))]
        if self.mode == "templates":
            return [project for project in projects if bool(project.metadata.get("sample"))]
        return projects

    def _clone_template(self, source: ProjectGraph) -> ProjectGraph:
        clone = source.model_copy(deep=True)
        clone.project_id = new_id("project")
        clone.name = _tr("{name} — copy", name=project_display_name(source))
        clone.status = RuntimeStatus.DRAFT
        clone.publication_status = DefinitionStatus.DRAFT
        clone.visibility = ProjectVisibility.PRIVATE
        clone.release_revision = 0
        clone.release_label = ""
        clone.published_graph_revision = None
        clone.published_at = None
        clone.published_by = ""
        clone.publication_note = ""
        clone.graph_revision = 0
        clone.execution_history = []
        clone.final_artifact_ids = []
        clone.metadata = {**deepcopy(source.metadata), "sample": False, "ready_project": False, "cloned_from": source.project_id}
        for instance in clone.instances.values():
            instance.status = RuntimeStatus.PENDING
            instance.local_revision = 0
        for output in clone.public_outputs.values():
            output.artifact_id = None
            output.artifact_version = None
        self.projects.create(clone)
        view = self.exporter.auto_layout(clone)
        self.projects.save_view(view)
        return clone

    def _render_project_catalog(self, projects: list[ProjectGraph]) -> None:
        if not projects:
            st.info(_tr("No projects available."))
            return
        st.dataframe(
            [
                {
                    _tr("Name"): project_display_name(project),
                    _tr("Status"): str(project.status),
                    _tr("Publication"): str(project.publication_status),
                    _tr("Visibility"): str(project.visibility),
                    _tr("Published revision"): f"r{project.release_revision}" if project.release_revision else "—",
                    _tr("Steps"): len(project.instances),
                    _tr("Connections"): len(project.connections),
                    _tr("Public outputs"): len(project.public_outputs),
                    _tr("Tags"): ", ".join(project.tags),
                    _tr("Graph revision"): project.graph_revision,
                }
                for project in projects
            ],
            width='stretch',
            hide_index=True,
        )
        if self.mode == "templates":
            st.markdown(f"#### {_tr('Create from template')}")
            template_id = st.selectbox(
                _tr("Template"),
                [project.project_id for project in projects],
                format_func=lambda value: next(project_display_name(project) for project in projects if project.project_id == value),
                key=self._k("template-picker"),
            )
            if st.button(_tr("Create editable project from template"), key=self._k("template-clone"), type="primary"):
                source = next(project for project in projects if project.project_id == template_id)
                clone = self._clone_template(source)
                view = self.projects.get_view(clone.project_id) or GraphViewState(project_id=clone.project_id)
                self.selection.select(
                    project_id=clone.project_id,
                    node_id=None,
                    graph_revision=clone.graph_revision,
                    view_revision=view.view_revision,
                    source="template-clone",
                )
                st.success(_tr("Editable project created from template."))
                self._rerun()

    def _render_project_map(self, focus_project_id: str | None = None) -> None:
        projects = self.projects.list_projects(include_archived=True)
        dependencies = self.projects.project_dependencies()
        st.header(f"🔗 {_tr('Project map')}")
        st.caption(_tr("Only project references and public outputs are shown; foreign project internals are not loaded into the active canvas."))
        lines = ["digraph projects {", "rankdir=TB;", 'node [shape=box, style="rounded"];']
        for project in projects:
            label = (
                f"{project_display_name(project)}\n{project.status} · {project.publication_status}"
                f"\nrelease: {project.release_label or '—'} · public outputs: {len(project.public_outputs)}"
            )
            attrs = [f"label={json.dumps(label)}"]
            if focus_project_id and project.project_id == focus_project_id:
                # Shape and line width make the focused project visible without
                # relying on colour as the only signal.
                attrs.extend(['shape="doubleoctagon"', "penwidth=3"])
            lines.append(f"{json.dumps(project.project_id)} [{', '.join(attrs)}];")
        for target, sources in dependencies.items():
            for source in sorted(sources):
                lines.append(f'{json.dumps(source)} -> {json.dumps(target)} [label="public artifact"];')
        lines.append("}")
        st.graphviz_chart("\n".join(lines), width='stretch')

        focused = self.projects.get(focus_project_id) if focus_project_id else None
        if focused is not None:
            upstream_ids = sorted(dependencies.get(focused.project_id, set()))
            downstream_ids = sorted(
                project_id
                for project_id, source_ids in dependencies.items()
                if focused.project_id in source_ids
            )
            st.markdown(f"#### {focused.icon} {project_display_name(focused)}")
            c1, c2, c3, c4 = st.columns(4)
            c1.metric(_tr("Status"), str(focused.status))
            c2.metric(_tr("Steps"), len(focused.instances))
            c3.metric(_tr("Depends on projects"), len(upstream_ids))
            c4.metric(_tr("Projects using this project"), len(downstream_ids))
            left, right = st.columns(2)
            with left:
                st.caption(f"**{_tr('Depends on projects')}**")
                if upstream_ids:
                    for project_id in upstream_ids:
                        project = self.projects.get(project_id)
                        st.write(f"• {project_display_name(project) if project else project_id}")
                else:
                    st.write("—")
            with right:
                st.caption(f"**{_tr('Projects using this project')}**")
                if downstream_ids:
                    for project_id in downstream_ids:
                        project = self.projects.get(project_id)
                        st.write(f"• {project_display_name(project) if project else project_id}")
                else:
                    st.write("—")

        rows = []
        for project in projects:
            sources = sorted(dependencies.get(project.project_id, set()))
            rows.append(
                {
                    _tr("Project"): project_display_name(project),
                    _tr("Status"): str(project.status),
                    _tr("Publication"): str(project.publication_status),
                    _tr("Published revision"): f"r{project.release_revision}" if project.release_revision else "—",
                    _tr("Depends on"): ", ".join(project_display_name(self.projects.get(source)) if self.projects.get(source) else source for source in sources) or "—",
                    _tr("Public outputs"): ", ".join(output.name for output in project.public_outputs.values()) or "—",
                    _tr("Revision"): project.graph_revision,
                }
            )
        st.dataframe(rows, width='stretch', hide_index=True)

    def _select_project(self) -> tuple[ProjectGraph | None, GraphViewState | None]:
        projects = self._project_pool()
        requested = self.projects.get(self.requested_project_id) if self.requested_project_id else None
        if requested is not None and requested.project_id not in {item.project_id for item in projects}:
            projects = [requested, *projects]
        if not projects:
            if self.show_create:
                self._create_project()
            return None, None

        token = self.selection.token()
        ids = [project.project_id for project in projects]
        preferred_id = (
            self.requested_project_id
            if self.requested_project_id in ids
            else token.project_id
            if token and token.project_id in ids
            else ids[0]
        )
        if self.show_project_selector:
            selected = st.selectbox(
                _tr("Active project"),
                options=ids,
                index=ids.index(preferred_id),
                format_func=lambda value: next(
                    f"{project.icon} {project_display_name(project)} · {_STATUS_ICON.get(str(project.status), '◌')} {project.status}"
                    for project in projects
                    if project.project_id == value
                ),
                key=self._k("active-project-picker"),
            )
        else:
            selected = preferred_id

        project = self.projects.get(selected)
        if project is None:
            return None, None
        view = self._reconcile_project_view(
            project,
            self.projects.get_view(project.project_id),
            persist=True,
        )
        if selected != (token.project_id if token else None):
            self.selection.select(
                project_id=project.project_id,
                node_id=None,
                graph_revision=project.graph_revision,
                view_revision=view.view_revision,
                source="project-switch",
            )
            token = self.selection.token()
        elif token is None:
            self.selection.select(
                project_id=project.project_id,
                node_id=None,
                graph_revision=project.graph_revision,
                view_revision=view.view_revision,
                source="project-open",
            )
            token = self.selection.token()
        elif token.graph_revision != project.graph_revision or token.view_revision != view.view_revision:
            node_text = str(token.node_id or "")
            node_id = token.node_id if token.node_id in project.instances or node_text.startswith("external::") else None
            self.selection.select(
                project_id=project.project_id,
                node_id=node_id,
                graph_revision=project.graph_revision,
                view_revision=view.view_revision,
                source="project-refresh",
            )
        return project, view

    def _mode_selector(self) -> GraphMode:
        default = {
            "run": GraphMode.EXECUTION,
            "lineage": GraphMode.LINEAGE,
            "constructor": GraphMode.DESIGN,
        }.get(self.mode, GraphMode.DESIGN)
        labels = {
            GraphMode.DESIGN.value: _tr("Design"),
            GraphMode.EXECUTION.value: _tr("Execution"),
            GraphMode.LINEAGE.value: _tr("Provenance / Lineage"),
        }
        # Streamlit serializes widget options through session state. Plain
        # strings are stable across reruns and AppTest/browser callbacks, while
        # StrEnum options could be restored as a string and then iterated as
        # characters by the button-group widget.
        options = list(labels)
        selected = st.radio(
            _tr("Graph view"),
            options=options,
            index=options.index(default.value),
            horizontal=True,
            format_func=lambda value: labels.get(str(value), str(value)),
            key=self._k("graph-mode"),
        )
        try:
            return GraphMode(str(selected or default.value))
        except ValueError:
            return default


    def _restore_graph_locale(self, expected: str) -> None:
        """Never let the graph own or rewrite the application language.

        The selected locale belongs exclusively to the global language control.
        Older builds tried to *restore* a locale captured before rendering the
        graph.  A delayed callback could therefore overwrite a newer user
        selection and produce a screen that was partly English and partly
        Polish.  Graph callbacks now only report the mismatch; they never call
        ``set_lang``.
        """

        current = get_lang()
        if current == expected:
            return
        self.state.set(
            "blocks.last_graph_diagnostic",
            _tr("A delayed graph callback observed a language change and was ignored."),
        )

    def _current_execution(self, project_id: str):
        items = self.executions.list(project_id)
        return items[0] if items else None

    @staticmethod
    def _event_current(event: dict[str, Any], token: Any) -> bool:
        try:
            return bool(
                token
                and str(event.get("project_id") or "") == token.project_id
                and int(event.get("graph_revision", -1)) == token.graph_revision
                and int(event.get("selection_epoch", -1)) == token.selection_epoch
                and int(event.get("view_revision", -1)) == token.view_revision
            )
        except Exception:
            return False

    def _save_view_and_select(
        self,
        project: ProjectGraph,
        view: GraphViewState,
        *,
        node_id: str | None,
        source: str,
    ) -> GraphViewState:
        view.project_id = project.project_id
        view.graph_revision = project.graph_revision
        saved = self.projects.save_view(view)
        self.selection.select(
            project_id=project.project_id,
            node_id=node_id,
            graph_revision=project.graph_revision,
            view_revision=saved.view_revision,
            source=source,
        )
        return saved

    def _save_structural_view_and_select(
        self,
        project: ProjectGraph,
        view: GraphViewState,
        *,
        node_id: str | None,
        source: str,
    ) -> GraphViewState:
        """Persist a graph mutation with a complete, collision-free view.

        Project mutations and canvas layout are stored separately.  A newly
        added instance may therefore exist in ``project.json`` before it has a
        node in ``view.json``.  Reconcile the complete canonical project before
        every structural view save so tree and canvas cannot diverge and a new
        block cannot be hidden directly under an existing one.  Existing
        non-overlapping manual coordinates are preserved.
        """

        view.project_id = project.project_id
        view.graph_revision = project.graph_revision
        reconciled, _changed = self.exporter.reconcile_view(project, view)
        return self._save_view_and_select(
            project,
            reconciled,
            node_id=node_id,
            source=source,
        )

    def _handle_graph_event(self, event: dict[str, Any] | None, project: ProjectGraph, view: GraphViewState) -> None:
        expected_locale = str(self.state.get("blocks.graph_locale_guard", get_lang()) or get_lang())
        allowed_actions = {
            "select",
            "select_edge",
            "clear_selection",
            "move",
            "viewport",
            "auto_layout",
            "connect",
            "connection_rejected",
            "edit",
            "open_add",
            "open_connections",
            "duplicate",
            "remove_request",
        }
        if self.read_only or self.mode in {"run", "lineage", "published_forms", "map"}:
            allowed_actions = {
                "select",
                "select_edge",
                "clear_selection",
                "move",
                "viewport",
                "auto_layout",
                "connection_rejected",
            }
        try:
            if not event or not isinstance(event, dict):
                return
            nonce = str(event.get("nonce") or "")
            if nonce and self.state.get("blocks.last_graph_nonce", "") == nonce:
                return
            self.state.set("blocks.last_graph_nonce", nonce)
            token = self.selection.token()
            if not self._event_current(event, token):
                self.state.set("blocks.last_graph_diagnostic", _tr("Discarded delayed graph callback."))
                return
            action = str(event.get("event") or "")
            if action not in allowed_actions:
                self.state.set("blocks.last_graph_diagnostic", _tr("Rejected unsupported graph callback: {action}", action=action or "—"))
                return
            if action == "select":
                # Any new selection cancels an older removal confirmation.
                # The user must click Remove again for the newly selected block.
                self._clear_remove_request(project.project_id)
                self.selection.consume_graph_event(event)
                self.state.set("blocks.active_edge_id", None)
                self.state.set(
                    f"blocks.project_structure_action::{project.project_id}",
                    "edit",
                )
                selected_node = str(event.get("node_id") or "").strip()
                if selected_node in project.instances:
                    self._request_instance_dialog(project.project_id, selected_node)
                self._rerun()
            elif action == "edit":
                self._clear_remove_request(project.project_id)
                node_id = str(event.get("node_id") or "").strip() or None
                if node_id not in project.instances:
                    st.warning(_tr("Select a project block before opening its editor."))
                    return
                self.selection.select(
                    project_id=project.project_id,
                    node_id=node_id,
                    graph_revision=project.graph_revision,
                    view_revision=view.view_revision,
                    source="graph-edit",
                )
                self.state.set("blocks.active_edge_id", None)
                self.state.set(
                    f"blocks.project_structure_action::{project.project_id}",
                    "edit",
                )
                self._request_instance_dialog(project.project_id, node_id)
                self._rerun()
            elif action == "select_edge":
                self._clear_remove_request(project.project_id)
                self.state.set("blocks.active_edge_id", event.get("edge_id"))
                self.selection.select(
                    project_id=project.project_id,
                    node_id=None,
                    graph_revision=project.graph_revision,
                    view_revision=view.view_revision,
                    source="graph-edge",
                )
                self._rerun()
            elif action == "clear_selection":
                self._clear_remove_request(project.project_id)
                self.selection.select(
                    project_id=project.project_id,
                    node_id=None,
                    graph_revision=project.graph_revision,
                    view_revision=view.view_revision,
                    source="graph-clear",
                )
                self.state.set("blocks.active_edge_id", None)
                self._rerun()
            elif action == "move":
                positions: dict[str, NodeViewState] = {}
                for instance_id, payload in dict(event.get("positions") or {}).items():
                    if instance_id in project.instances:
                        positions[instance_id] = NodeViewState(
                            x=float(payload.get("x", 0.0)),
                            y=float(payload.get("y", 0.0)),
                            collapsed=bool(payload.get("collapsed", False)),
                            manual=True,
                        )
                if not positions:
                    return
                # Merge only final drag coordinates into the newest persisted
                # view.  Never replace all nodes with the stale browser frame.
                saved = self.projects.save_node_positions(
                    project.project_id,
                    positions,
                    graph_revision=project.graph_revision,
                )
                node_id = str(event.get("node_id") or "").strip() or None
                self.selection.select(
                    project_id=project.project_id,
                    node_id=node_id,
                    graph_revision=project.graph_revision,
                    view_revision=saved.view_revision,
                    source="graph-move",
                )
                self.state.set("blocks.last_graph_diagnostic", _tr("Node position saved."))
                self._rerun()
            elif action == "viewport":
                payload = dict(event.get("viewport") or {})
                view.viewport = ViewportState(
                    x=float(payload.get("x", 0.0)),
                    y=float(payload.get("y", 0.0)),
                    zoom=float(payload.get("zoom", 1.0)),
                )
                # The SVG already applied the viewport locally. Persist it without
                # incrementing view_revision and without rerunning the whole app;
                # repeated pan/zoom gestures must stay fluid and subsequent events
                # must keep the same callback token.
                self.projects.save_view(view, increment_revision=False)
                self.state.set("blocks.last_graph_diagnostic", _tr("Canvas viewport saved."))
            elif action == "auto_layout":
                auto = self.exporter.auto_layout(project)
                view.nodes = auto.nodes
                view.viewport = ViewportState()
                self._save_view_and_select(project, view, node_id=token.node_id, source="graph-layout")
                self._rerun()
            elif action == "connect":
                connection = Connection(
                    source_instance_id=str(event.get("source_node_id")),
                    source_port=str(event.get("source_port")),
                    target_instance_id=str(event.get("target_node_id")),
                    target_port=str(event.get("target_port")),
                    version_mode=VersionMode.LATEST,
                )
                saved_project = self.editor.connect(project.project_id, connection)
                view.graph_revision = saved_project.graph_revision
                saved_view = self.projects.save_view(view)
                self.selection.select(
                    project_id=saved_project.project_id,
                    node_id=connection.target_instance_id,
                    graph_revision=saved_project.graph_revision,
                    view_revision=saved_view.view_revision,
                    source="graph-connect",
                )
                st.success(_tr("Connection created."))
                self._rerun()
            elif action == "open_add":
                self.state.set(
                    f"blocks.project_structure_action::{project.project_id}",
                    "add",
                )
                self._request_add_dialog(project.project_id)
                self._rerun()
            elif action == "open_connections":
                node_id = str(event.get("node_id") or "").strip()
                if node_id not in project.instances:
                    node_id = str(getattr(token, "node_id", "") or "").strip()
                definition = (
                    self.validator.resolve_definition(project.instances.get(node_id))
                    if node_id in project.instances
                    else None
                )
                connection_action = (
                    "connect_input"
                    if definition is None or bool(definition.input_ports)
                    else "connect_output"
                )
                self.state.set(
                    f"blocks.project_structure_action::{project.project_id}",
                    connection_action,
                )
                self._rerun()
            elif action == "duplicate":
                node_id = str(event.get("node_id") or "").strip()
                if node_id not in project.instances:
                    st.warning(_tr("Select a project block before duplicating it."))
                    return
                before_ids = set(project.instances)
                saved = self.editor.duplicate_instance(project.project_id, node_id)
                duplicate_id = next((item for item in saved.instances if item not in before_ids), None)
                saved_view = self._save_structural_view_and_select(
                    saved,
                    view,
                    node_id=duplicate_id,
                    source="graph-duplicate",
                )
                self.state.set(
                    f"blocks.project_structure_action::{project.project_id}",
                    "edit",
                )
                self._rerun()
            elif action == "remove_request":
                node_id = str(event.get("node_id") or "").strip()
                if node_id not in project.instances:
                    st.warning(_tr("Select a project block before removing it."))
                    return
                # Pin the exact node and graph revision before the rerun.  The
                # confirmation screen must never derive its target from a later
                # selectbox/canvas callback.
                self._pin_remove_request(project, node_id, source="graph")
                self.selection.select(
                    project_id=project.project_id,
                    node_id=node_id,
                    graph_revision=project.graph_revision,
                    view_revision=view.view_revision,
                    source="graph-remove-request",
                )
                self.state.set(
                    f"blocks.project_structure_action::{project.project_id}",
                    "remove",
                )
                self._rerun()
            elif action == "connection_rejected":
                st.warning(str(event.get("reason") or _tr("Connection is incompatible.")))
        except Exception as exc:
            st.error(f"{_tr('Graph operation failed')}: {exc}")
        finally:
            self._restore_graph_locale(expected_locale)

    @staticmethod
    def _project_node_depths(project: ProjectGraph) -> dict[str, int]:
        """Return one stable dependency depth for each node in the DAG.

        A project is a DAG rather than a strict single-parent tree.  The editor
        therefore shows each block once in topological order and indents it by
        the longest upstream path.  This gives users a readable project outline
        without inventing a second hierarchy or duplicating nodes that have
        multiple parents.
        """

        parents: dict[str, set[str]] = {instance_id: set() for instance_id in project.instances}
        for connection in project.connections:
            if connection.source_project_id:
                continue
            if connection.source_instance_id in parents and connection.target_instance_id in parents:
                parents[connection.target_instance_id].add(connection.source_instance_id)
        order = []
        indegree = {node: len(items) for node, items in parents.items()}
        children: dict[str, set[str]] = {node: set() for node in project.instances}
        for target, source_ids in parents.items():
            for source in source_ids:
                children[source].add(target)
        queue = sorted(node for node, degree in indegree.items() if degree == 0)
        while queue:
            node = queue.pop(0)
            order.append(node)
            for child in sorted(children[node]):
                indegree[child] -= 1
                if indegree[child] == 0:
                    queue.append(child)
                    queue.sort()
        if len(order) != len(project.instances):
            order = sorted(project.instances)
        depths: dict[str, int] = {}
        for node in order:
            depths[node] = max((depths.get(parent, 0) + 1 for parent in parents[node]), default=0)
        return depths

    def _selected_instance_id(self, project: ProjectGraph) -> str | None:
        """Return the canonical block selected for editing.

        Streamlit widgets keep their own value under a stable key.  Before
        3.3.21 the selector could therefore retain the first block and write it
        back after a graph/tree selection.  The SelectionCoordinator is the
        source of truth; a per-project remembered node is the fallback when a
        canvas event temporarily clears the global token.
        """

        token = self.selection.token()
        if token and token.project_id == project.project_id:
            if token.node_id in project.instances:
                return str(token.node_id)
            if token.node_id:
                self.selection.forget_node(project.project_id, str(token.node_id))
        remembered = self.selection.remembered_node(project.project_id)
        if remembered in project.instances:
            return remembered
        if remembered:
            self.selection.forget_node(project.project_id, remembered)
        order = self.validator.topological_order(project) or list(project.instances)
        return order[0] if order else None

    @staticmethod
    def _set_widget_state(widget_key: str, value: Any) -> None:
        """Synchronise a Streamlit widget with canonical application state.

        ``index=...`` does not replace an existing keyed selectbox value.  A
        stale widget value can therefore undo a newer graph/tree selection on
        the next rerun.  Assigning before widget construction is the supported
        Streamlit pattern and does not trigger callbacks.
        """

        try:
            if st.session_state.get(widget_key) != value:
                st.session_state[widget_key] = value
        except Exception:
            # Bare-mode test doubles may not expose a full session_state proxy.
            pass

    def _select_instance(
        self,
        project: ProjectGraph,
        view: GraphViewState,
        instance_id: str | None,
        *,
        source: str,
        action: str | None = None,
        open_dialog: bool = False,
    ) -> None:
        self.selection.select(
            project_id=project.project_id,
            node_id=instance_id,
            graph_revision=project.graph_revision,
            view_revision=view.view_revision,
            source=source,
        )
        self.state.set("blocks.active_edge_id", None)
        if action:
            self.state.set(f"blocks.project_structure_action::{project.project_id}", action)
            if action != "remove":
                self._clear_remove_request(project.project_id)
        if open_dialog and instance_id:
            self._request_instance_dialog(project.project_id, instance_id)

    def _render_tree(
        self,
        project: ProjectGraph,
        view: GraphViewState,
        *,
        key_scope: str = "tree",
        edit_on_select: bool = False,
        open_dialog_on_select: bool = False,
    ) -> None:
        st.markdown(f"#### {_tr('Project tree')}")
        st.caption(
            _tr(
                "Each block is shown once. Click the block name to select it. In editing mode the same click opens its dedicated editor."
            )
        )
        selected_id = self._selected_instance_id(project)
        order = self.validator.topological_order(project) or sorted(project.instances)
        depths = self._project_node_depths(project)
        validation = self.validator.validate(project, require_inputs=True)
        issues_by_instance: dict[str, list[Any]] = {}
        for issue in validation.issues:
            if issue.instance_id:
                issues_by_instance.setdefault(issue.instance_id, []).append(issue)

        for index, instance_id in enumerate(order, start=1):
            instance = project.instances[instance_id]
            incoming = [item for item in project.connections if item.target_instance_id == instance_id]
            outgoing = [item for item in project.connections if item.source_instance_id == instance_id]
            depth = max(0, int(depths.get(instance_id, 0)))
            indent = "\u00a0" * (depth * 4)
            branch = "└─ " if depth else ""
            problem_count = len(issues_by_instance.get(instance_id, []))
            problem_badge = f" · ⚠ {problem_count}" if problem_count else ""
            label = (
                f"{indent}{branch}{index}. {_STATUS_ICON.get(str(instance.status), '◌')} "
                f"{instance_display_name(project, instance)}{problem_badge}"
            )
            row_main, row_ports = st.columns([6.4, 1.6], vertical_alignment="center")
            if row_main.button(
                label,
                key=self._k(
                    f"{key_scope}::{project.project_id}::{instance_id}::r{project.graph_revision}"
                ),
                width='stretch',
                type="primary" if selected_id == instance_id else "secondary",
                help=(
                    "\n".join(issue.message for issue in issues_by_instance.get(instance_id, [])[:4])
                    or (
                        _tr("Open the dedicated editor for this project block.")
                        if edit_on_select
                        else _tr("Select this project block.")
                    )
                ),
            ):
                self._select_instance(
                    project,
                    view,
                    instance_id,
                    source=f"{key_scope}-select",
                    action="edit" if edit_on_select else None,
                    open_dialog=open_dialog_on_select,
                )
                self._rerun()
            row_ports.caption(f"↙ {len(incoming)} · ↗ {len(outgoing)}")
            if issues_by_instance.get(instance_id):
                st.caption(
                    f"{indent}⚠ "
                    + " | ".join(issue.message for issue in issues_by_instance[instance_id][:2])
                )
        if not order:
            st.info(_tr("The project has no block instances. Use Add block to create the first step."))

    def _render_palette(
        self,
        project: ProjectGraph,
        view: GraphViewState,
        *,
        close_after_add: bool = False,
    ) -> None:
        """Add a new block or an existing library block to the project.

        A normal user is not required to create a reusable definition in a
        separate screen first.  The default route creates a native definition
        from a friendly block profile, publishes version 1 automatically and
        immediately adds its first project instance.  The architectural
        definition -> instance separation is preserved, but it is no longer a
        prerequisite the user has to understand before adding a Data Source,
        Filter, Chart or any other block.
        """

        st.markdown(f"#### ＋ {_tr('Add a block to the project')}")
        selected_instance_id = self._selected_instance_id(project)
        selected_instance = project.instances.get(selected_instance_id or "")
        if selected_instance is not None:
            st.info(
                _tr(
                    "Selected block: {name}. The new block can be added independently, before it or after it.",
                    name=instance_display_name(project, selected_instance),
                )
            )
        else:
            st.info(_tr("This project is empty. The first block will be added without a connection."))

        add_mode = st.radio(
            _tr("How do you want to add the block?"),
            options=["new", "existing"],
            horizontal=True,
            format_func=lambda value: {
                "new": _tr("Create a new block from scratch"),
                "existing": _tr("Use an existing block from the library"),
            }[value],
            key=self._k(f"palette-mode::{project.project_id}"),
        )

        chosen_definition: BlockDefinition | None = None
        definition_id: str | None = None
        created_implementation: str | None = None
        mode = VersionMode.PINNED

        if add_mode == "new":
            st.caption(
                _tr(
                    "You do not need to create the block in the library first. Its reusable definition will be created automatically and the dedicated editor will open immediately after insertion."
                )
            )
            implementations = sorted(
                IMPLEMENTATION_PROFILES,
                key=lambda value: str(profile_for(value).get("label") or value).casefold(),
            )
            created_implementation = st.selectbox(
                _tr("Block type"),
                options=implementations,
                format_func=lambda value: _tr(str(profile_for(value).get("label") or value)),
                key=self._k(f"palette-new-implementation::{project.project_id}"),
            )
            profile = profile_for(created_implementation)
            default_name = _tr(str(profile.get("label") or created_implementation))
            instance_name = st.text_input(
                _tr("Name of the new project block"),
                value=default_name,
                key=self._k(
                    f"palette-new-instance-name::{project.project_id}::{created_implementation}"
                ),
            )
            st.caption(_tr(str(profile.get("description") or "")))
            chosen_definition = BlockDefinition(
                definition_id=f"preview_{safe_slug(created_implementation, fallback='block')}",
                block_type=str(profile.get("block_type") or created_implementation),
                category=str(profile.get("category") or "result_stores"),
                name=instance_name or default_name,
                description=str(profile.get("description") or ""),
                implementation=created_implementation,
                input_ports=[item.model_copy(deep=True) for item in profile.get("input_ports", [])],
                output_ports=[item.model_copy(deep=True) for item in profile.get("output_ports", [])],
                default_config=deepcopy(profile.get("default_config") or {}),
                author="user",
            )
        else:
            search = st.text_input(
                _tr("Search existing blocks"),
                key=self._k(f"palette-search::{project.project_id}"),
            )
            definitions = self.library.list_definitions(include_drafts=False)
            if search:
                phrase = search.casefold()
                definitions = [
                    item
                    for item in definitions
                    if phrase in item.name.casefold()
                    or phrase in definition_display_name(item).casefold()
                    or phrase in item.block_type.casefold()
                    or phrase in item.category.casefold()
                ]
            categories = sorted({item.category for item in definitions})
            selected_category = st.selectbox(
                _tr("Category"),
                options=["all", *categories],
                format_func=lambda value: _tr("All") if value == "all" else value,
                key=self._k(f"palette-category::{project.project_id}"),
            )
            if selected_category != "all":
                definitions = [item for item in definitions if item.category == selected_category]
            if not definitions:
                st.warning(
                    _tr(
                        "No existing block matches the search. Choose Create a new block from scratch instead."
                    )
                )
                return

            definition_id = st.selectbox(
                _tr("Existing block"),
                options=[item.definition_id for item in definitions],
                format_func=lambda value: next(
                    f"{definition_display_name(item)} · v{self.library.latest_published_version(value)} · {item.block_type}"
                    for item in definitions
                    if item.definition_id == value
                ),
                key=self._k(f"palette-definition::{project.project_id}"),
            )
            chosen_definition = self.library.get(definition_id)
            default_name = (
                definition_display_name(chosen_definition) if chosen_definition else definition_id
            )
            instance_name = st.text_input(
                _tr("Name of the new project block"),
                value=default_name,
                key=self._k(
                    f"palette-instance-name::{project.project_id}::{definition_id}"
                ),
            )
            mode = st.radio(
                _tr("Version mode"),
                [VersionMode.PINNED, VersionMode.LATEST],
                horizontal=True,
                key=self._k(f"palette-version-mode::{project.project_id}"),
            )

        placement_options = ["unconnected"]
        if selected_instance is not None:
            placement_options.extend(["after", "before"])
        placement = st.radio(
            _tr("Placement in the project"),
            placement_options,
            horizontal=True,
            format_func=lambda value: {
                "unconnected": _tr("Add without a connection"),
                "after": _tr("Add after the selected block"),
                "before": _tr("Add before the selected block"),
            }[value],
            key=self._k(f"palette-placement::{project.project_id}::{add_mode}"),
        )

        pair_payload: tuple[str, str, bool] | None = None
        replace_target_input = False
        if placement != "unconnected" and selected_instance is not None and chosen_definition is not None:
            selected_definition = self.validator.resolve_definition(selected_instance)
            if selected_definition is None:
                st.warning(_tr("The selected block definition could not be resolved."))
            elif placement == "after":
                source_ports = [
                    port
                    for port in selected_definition.output_ports
                    if any(
                        artifact_type_compatible(port.artifact_type, target.accepted_types())
                        for target in chosen_definition.input_ports
                    )
                ]
                if not source_ports:
                    st.warning(
                        _tr(
                            "The selected block has no output compatible with an input of the new block. Add it without a connection or choose another block type."
                        )
                    )
                else:
                    source_port_name = st.selectbox(
                        _tr("Output of the selected block"),
                        [port.name for port in source_ports],
                        format_func=lambda value: next(
                            f"{value} · {port.artifact_type}"
                            for port in source_ports
                            if port.name == value
                        ),
                        key=self._k(
                            f"palette-source-output::{project.project_id}::{add_mode}::{created_implementation or definition_id}::{selected_instance.instance_id}::{placement}"
                        ),
                        help=_tr("Choose which result of the selected block should feed the new block."),
                    )
                    source_port = next(port for port in source_ports if port.name == source_port_name)
                    target_ports = [
                        port
                        for port in chosen_definition.input_ports
                        if artifact_type_compatible(source_port.artifact_type, port.accepted_types())
                    ]
                    target_port_name = st.selectbox(
                        _tr("Input of the new block"),
                        [port.name for port in target_ports],
                        format_func=lambda value: next(
                            (
                                f"{value} · {', '.join(port.accepted_types())} · "
                                f"{_tr('multiple') if port.multiple else _tr('single')}"
                            )
                            for port in target_ports
                            if port.name == value
                        ),
                        key=self._k(
                            f"palette-target-input::{project.project_id}::{add_mode}::{created_implementation or definition_id}::{selected_instance.instance_id}::{placement}::{source_port_name}"
                        ),
                        help=_tr("Choose which input of the new block should receive that result."),
                    )
                    pair_payload = (source_port_name, target_port_name, False)
            else:
                source_ports = [
                    port
                    for port in chosen_definition.output_ports
                    if any(
                        artifact_type_compatible(port.artifact_type, target.accepted_types())
                        for target in selected_definition.input_ports
                    )
                ]
                if not source_ports:
                    st.warning(
                        _tr(
                            "The new block has no output compatible with an input of the selected block. Add it without a connection or choose another block type."
                        )
                    )
                else:
                    source_port_name = st.selectbox(
                        _tr("Output of the new block"),
                        [port.name for port in source_ports],
                        format_func=lambda value: next(
                            f"{value} · {port.artifact_type}"
                            for port in source_ports
                            if port.name == value
                        ),
                        key=self._k(
                            f"palette-new-source-output::{project.project_id}::{add_mode}::{created_implementation or definition_id}::{selected_instance.instance_id}::{placement}"
                        ),
                        help=_tr("Choose which result of the new block should feed the selected block."),
                    )
                    source_port = next(port for port in source_ports if port.name == source_port_name)
                    target_ports = [
                        port
                        for port in selected_definition.input_ports
                        if artifact_type_compatible(source_port.artifact_type, port.accepted_types())
                    ]
                    target_port_name = st.selectbox(
                        _tr("Input of the selected block"),
                        [port.name for port in target_ports],
                        format_func=lambda value: next(
                            (
                                f"{value} · {', '.join(port.accepted_types())} · "
                                f"{_tr('multiple') if port.multiple else _tr('single')}"
                            )
                            for port in target_ports
                            if port.name == value
                        ),
                        key=self._k(
                            f"palette-selected-target-input::{project.project_id}::{add_mode}::{created_implementation or definition_id}::{selected_instance.instance_id}::{placement}::{source_port_name}"
                        ),
                        help=_tr("Choose which input of the selected block should receive the new result."),
                    )
                    target_port = next(port for port in target_ports if port.name == target_port_name)
                    occupied = bool(
                        not target_port.multiple
                        and any(
                            item.target_instance_id == selected_instance.instance_id
                            and item.target_port == target_port_name
                            for item in project.connections
                        )
                    )
                    pair_payload = (source_port_name, target_port_name, occupied)
                    if occupied:
                        st.warning(
                            _tr(
                                "The selected single input already has a source. Confirm replacement to insert the new block before it."
                            )
                        )
                        replace_target_input = st.checkbox(
                            _tr("Replace the current input connection"),
                            key=self._k(
                                f"palette-replace-input::{project.project_id}::{selected_instance.instance_id}::{target_port_name}"
                            ),
                        )

        add_disabled = bool(
            not str(instance_name or "").strip()
            or (
                placement != "unconnected"
                and (pair_payload is None or (pair_payload[2] and not replace_target_input))
            )
        )
        add_label = (
            _tr("Create and add block")
            if add_mode == "new"
            else _tr("Add existing block to project")
        )
        if st.button(
            add_label,
            key=self._k(f"add-block::{project.project_id}::{add_mode}"),
            type="primary",
            width='stretch',
            disabled=add_disabled,
        ):
            try:
                before_ids = set(project.instances)
                if add_mode == "new":
                    if created_implementation is None:
                        raise ValueError(_tr("Choose a block type."))
                    saved, published, added = self.editor.create_definition_and_add_instance(
                        project.project_id,
                        implementation=created_implementation,
                        name=instance_name,
                        selected_instance_id=(
                            selected_instance.instance_id
                            if selected_instance is not None and placement != "unconnected"
                            else None
                        ),
                        direction=placement,
                        source_port=pair_payload[0] if pair_payload else None,
                        target_port=pair_payload[1] if pair_payload else None,
                        replace_target_input=replace_target_input,
                    )
                    definition_id = published.definition_id
                else:
                    if not definition_id:
                        raise ValueError(_tr("Choose an existing block."))
                    if placement == "unconnected" or selected_instance is None or pair_payload is None:
                        saved = self.editor.add_instance(
                            project.project_id,
                            definition_id=definition_id,
                            name=instance_name,
                            version_mode=mode,
                        )
                    else:
                        saved = self.editor.add_instance_connected(
                            project.project_id,
                            definition_id=definition_id,
                            name=instance_name,
                            version_mode=mode,
                            selected_instance_id=selected_instance.instance_id,
                            direction=placement,
                            source_port=pair_payload[0],
                            target_port=pair_payload[1],
                            replace_target_input=replace_target_input,
                        )
                    added = next(
                        (instance_id for instance_id in saved.instances if instance_id not in before_ids),
                        None,
                    )
                saved_view = self._save_structural_view_and_select(
                    saved,
                    view,
                    node_id=added,
                    source="palette-add",
                )
                self.state.set(f"blocks.project_structure_action::{project.project_id}", "edit")
                self.state.set(
                    f"blocks.project_notice::{project.project_id}",
                    {
                        "kind": "success",
                        "message": (
                            _tr("New block created and added to the project.")
                            if add_mode == "new"
                            else _tr("Block added to the project.")
                        ),
                    },
                )
                if close_after_add:
                    self._close_add_dialog(project.project_id)
                    if added:
                        self._request_instance_dialog(project.project_id, added)
                self._rerun()
            except Exception as exc:
                st.error(str(exc))

        if add_mode == "existing" and definition_id:
            if st.button(
                _tr("Open definition in library"),
                key=self._k(f"open-lib::{project.project_id}"),
                width='stretch',
            ):
                self.state.set("blocks.library_selected_id", definition_id)
                st.info(_tr("The definition has been selected in the always-active block library."))

    def _connection_widget_value(self, key: str, options: list[str], default: str) -> str:
        """Keep a connection selector valid without letting stale widget state win.

        Connection editing is deliberately possible before blocks are configured or
        executed.  Therefore selectors use stable keys and are corrected only when
        their previous value no longer exists in the current option set.
        """

        try:
            current = str(st.session_state.get(key) or "")
        except Exception:
            current = ""
        value = current if current in options else default
        self._set_widget_state(key, value)
        return value

    def _connection_widget_values(self, key: str, options: list[str]) -> list[str]:
        """Keep a multi-connection selector limited to currently valid ids."""

        try:
            raw = st.session_state.get(key, [])
            current = list(raw) if isinstance(raw, (list, tuple, set)) else []
        except Exception:
            current = []
        valid = [str(item) for item in current if str(item) in options]
        self._set_widget_state(key, valid)
        return valid

    def _render_project_input_connection_editor(
        self,
        project: ProjectGraph,
        *,
        selected_instance_id: str | None = None,
    ) -> None:
        """Connect one selected input to one compatible upstream output.

        The receiving block and its input port define one side of the operation.
        The user only chooses an upstream output; there is no second, unrelated
        output/input pair to complete elsewhere in the interface.
        """

        target_ids: list[str] = []
        definitions: dict[str, Any] = {}
        for instance_id, instance in project.instances.items():
            if instance.disabled:
                continue
            definition = self.validator.resolve_definition(instance)
            if definition is None or not definition.input_ports:
                continue
            target_ids.append(instance_id)
            definitions[instance_id] = definition
        if not target_ids:
            st.info(_tr("This project has no block inputs that can be connected."))
            return
        if selected_instance_id in target_ids:
            target_ids = [str(selected_instance_id), *[item for item in target_ids if item != selected_instance_id]]

        target_key = self._k(
            f"connect-input-target::{project.project_id}::{selected_instance_id or 'any'}"
        )
        default_target = target_ids[0]
        self._connection_widget_value(target_key, target_ids, default_target)
        target_id = st.selectbox(
            _tr("Block receiving the input"),
            target_ids,
            format_func=lambda value: instance_display_name(project, project.instances[value]),
            key=target_key,
            help=_tr("Choose the block whose input you want to supply."),
        )
        target_definition = definitions[target_id]
        port_names = [port.name for port in target_definition.input_ports]
        port_key = self._k(f"connect-input-port::{project.project_id}::{target_id}")
        self._connection_widget_value(port_key, port_names, port_names[0])
        target_port_name = st.selectbox(
            _tr("Input port"),
            port_names,
            format_func=lambda value: next(
                (
                    f"{port.name} · {', '.join(port.accepted_types())} · "
                    f"{_tr('multiple') if port.multiple else _tr('single')} · "
                    f"{_tr('required') if port.required else _tr('optional')}"
                    for port in target_definition.input_ports
                    if port.name == value
                ),
                value,
            ),
            key=port_key,
        )
        target_port = target_definition.input_port(target_port_name)
        current = [
            item
            for item in project.connections
            if item.target_instance_id == target_id and item.target_port == target_port_name
        ]
        if current:
            st.markdown(f"**{_tr('Current input connections')}**")
            for index, connection in enumerate(current, start=1):
                label_col, action_col = st.columns([5.2, 1], vertical_alignment="center")
                label_col.write(
                    f"{index}. **{self._connection_source_label(project, connection)}** "
                    f"→ `{target_port_name}` · {connection.version_mode}"
                )
                if action_col.button(
                    _tr("Remove"),
                    key=self._k(
                        f"connect-input-remove::{project.project_id}::{connection.connection_id}"
                    ),
                    width='stretch',
                ):
                    self.editor.disconnect(project.project_id, connection.connection_id)
                    self._rerun()
        else:
            (st.warning if target_port and target_port.required else st.info)(
                _tr("This input is not connected yet.")
            )

        options, labels, payloads = self._input_connection_source_options(
            project,
            target_id,
            target_port_name,
            include_unconfigured=True,
        )
        if not options:
            st.warning(
                _tr(
                    "No compatible upstream output is available. Add a block that publishes one of these types: {types}.",
                    types=", ".join(target_port.accepted_types()) if target_port else "—",
                )
            )
            return

        source_key = self._k(
            f"connect-input-source::{project.project_id}::{target_id}::{target_port_name}"
        )
        if target_port and target_port.multiple:
            self._connection_widget_values(source_key, options)
            selected_sources = st.multiselect(
                _tr("Upstream outputs"),
                options,
                format_func=lambda value: labels.get(value, value),
                key=source_key,
                help=_tr(
                    "This input accepts several connections. Select one or more compatible upstream outputs. Unconfigured blocks may be connected now; runtime will require their parameters before execution."
                ),
            )
            action_label = _tr("Add selected input connections")
        else:
            placeholder = "__choose_source_output__"
            choices = [placeholder, *options]
            self._connection_widget_value(source_key, choices, placeholder)
            source_choice = st.selectbox(
                _tr("Upstream output"),
                choices,
                format_func=lambda value: (
                    _tr("Choose an upstream output")
                    if value == placeholder
                    else labels.get(value, value)
                ),
                key=source_key,
                help=_tr(
                    "Unconfigured blocks may be connected now. Execution remains blocked until their required parameters are saved."
                ),
            )
            selected_sources = [] if source_choice == placeholder else [source_choice]
            action_label = (
                _tr("Add input connection")
                if not current
                else _tr("Replace input connection")
            )
        if st.button(
            action_label,
            key=self._k(f"connect-input-submit::{project.project_id}::{target_id}::{target_port_name}"),
            type="primary",
            width='stretch',
        ):
            if not selected_sources:
                st.warning(_tr("Choose at least one upstream output before connecting this input."))
                return
            try:
                connections = [payloads[value] for value in selected_sources]
                if target_port and target_port.multiple:
                    self.editor.bind_inputs(project.project_id, connections)
                else:
                    self.editor.bind_input(project.project_id, connections[0])
                self.state.set(
                    f"blocks.project_notice::{project.project_id}",
                    {
                        "kind": "success",
                        "message": _tr(
                            "Input connection(s) saved: {count} source(s) → {target}.{port}.",
                            count=len(connections),
                            target=instance_display_name(project, project.instances[target_id]),
                            port=target_port_name,
                        ),
                    },
                )
                self._rerun()
            except Exception as exc:
                st.error(str(exc))

    def _render_project_output_connection_editor(
        self,
        project: ProjectGraph,
        *,
        selected_instance_id: str | None = None,
    ) -> None:
        """Connect one selected output to one compatible downstream input."""

        source_ids: list[str] = []
        definitions: dict[str, Any] = {}
        for instance_id, instance in project.instances.items():
            if instance.disabled:
                continue
            definition = self.validator.resolve_definition(instance)
            if definition is None or not definition.output_ports:
                continue
            source_ids.append(instance_id)
            definitions[instance_id] = definition
        if not source_ids:
            st.info(_tr("This project has no block outputs that can be connected."))
            return
        if selected_instance_id in source_ids:
            source_ids = [str(selected_instance_id), *[item for item in source_ids if item != selected_instance_id]]

        source_key = self._k(
            f"connect-output-source-block::{project.project_id}::{selected_instance_id or 'any'}"
        )
        self._connection_widget_value(source_key, source_ids, source_ids[0])
        source_id = st.selectbox(
            _tr("Block publishing the output"),
            source_ids,
            format_func=lambda value: instance_display_name(project, project.instances[value]),
            key=source_key,
            help=_tr("Choose the block whose output you want to send downstream."),
        )
        source_definition = definitions[source_id]
        port_names = [port.name for port in source_definition.output_ports]
        port_key = self._k(f"connect-output-port::{project.project_id}::{source_id}")
        self._connection_widget_value(port_key, port_names, port_names[0])
        source_port_name = st.selectbox(
            _tr("Output port"),
            port_names,
            format_func=lambda value: next(
                (
                    f"{port.name} · {port.artifact_type}"
                    for port in source_definition.output_ports
                    if port.name == value
                ),
                value,
            ),
            key=port_key,
        )
        current = [
            item
            for item in project.connections
            if not item.source_project_id
            and item.source_instance_id == source_id
            and item.source_port == source_port_name
        ]
        if current:
            st.markdown(f"**{_tr('Current output connections')}**")
            for index, connection in enumerate(current, start=1):
                label_col, action_col = st.columns([5.2, 1], vertical_alignment="center")
                label_col.write(
                    f"{index}. `{source_port_name}` → "
                    f"**{self._connection_target_label(project, connection)}** · {connection.version_mode}"
                )
                if action_col.button(
                    _tr("Remove"),
                    key=self._k(
                        f"connect-output-remove::{project.project_id}::{connection.connection_id}"
                    ),
                    width='stretch',
                ):
                    self.editor.disconnect(project.project_id, connection.connection_id)
                    self._rerun()
        else:
            st.info(_tr("This output is not connected yet."))

        options, labels, payloads = self._compatible_target_options_for_output(
            project,
            source_id,
            source_port_name,
        )
        if not options:
            st.warning(
                _tr(
                    "No compatible downstream input is available. Add a downstream block or free an occupied single input."
                )
            )
            return

        target_key = self._k(f"connect-output-target::{project.project_id}::{source_id}::{source_port_name}")
        self._connection_widget_values(target_key, options)
        target_choices = st.multiselect(
            _tr("Downstream inputs"),
            options,
            format_func=lambda value: labels.get(value, value),
            key=target_key,
            help=_tr(
                "One output may feed several downstream inputs. Select every target that should receive this output."
            ),
        )
        replacements: list[Connection] = []
        for value in target_choices:
            connection, target_multiple = payloads[value]
            if target_multiple:
                continue
            if any(
                item.target_instance_id == connection.target_instance_id
                and item.target_port == connection.target_port
                and not (
                    item.source_instance_id == connection.source_instance_id
                    and item.source_port == connection.source_port
                )
                for item in project.connections
            ):
                replacements.append(connection)
        allow_replacements = True
        if replacements:
            st.warning(
                _tr(
                    "{count} selected single input(s) already have a source. Connecting this output will replace those existing bindings.",
                    count=len(replacements),
                )
            )
            allow_replacements = st.checkbox(
                _tr("Replace the existing sources of the selected single inputs"),
                key=self._k(
                    f"connect-output-confirm-replace::{project.project_id}::{source_id}::{source_port_name}"
                ),
            )
        if st.button(
            _tr("Connect output to selected inputs"),
            key=self._k(f"connect-output-submit::{project.project_id}::{source_id}::{source_port_name}"),
            type="primary",
            width='stretch',
        ):
            if not target_choices:
                st.warning(_tr("Choose at least one downstream input before connecting this output."))
                return
            if not allow_replacements:
                st.warning(_tr("Confirm replacement of the occupied single inputs before saving."))
                return
            try:
                connections = [payloads[value][0] for value in target_choices]
                self.editor.bind_inputs(project.project_id, connections)
                self.state.set(
                    f"blocks.project_notice::{project.project_id}",
                    {
                        "kind": "success",
                        "message": _tr(
                            "Output connection(s) saved: {source}.{port} → {count} downstream input(s).",
                            source=instance_display_name(project, project.instances[source_id]),
                            port=source_port_name,
                            count=len(connections),
                        ),
                    },
                )
                self._rerun()
            except Exception as exc:
                st.error(str(exc))

    def _render_existing_project_connections(self, project: ProjectGraph) -> None:
        if not project.connections:
            st.info(_tr("This project has no connections yet."))
            return
        rows = [
            {
                _tr("Source"): self._connection_source_label(project, item),
                _tr("Target"): self._connection_target_label(project, item),
                _tr("Ports"): f"{item.source_port} → {item.target_port}",
                _tr("Mode"): str(item.version_mode),
                _tr("Status"): str(item.status),
            }
            for item in project.connections
        ]
        st.dataframe(rows, width='stretch', hide_index=True)
        st.caption(
            _tr(
                "Remove a connection from the input or output panel of either block. This avoids selecting both endpoints again."
            )
        )

    def _render_connection_fallback(
        self,
        project: ProjectGraph,
        *,
        expanded: bool = False,
        inline: bool = False,
        selected_instance_id: str | None = None,
        focus: str | None = None,
    ) -> None:
        """Accessible connection editor split cleanly into input and output work.

        A connection always has two physical endpoints, but ordinary users must
        never have to configure both sides in one fragile form.  The input view
        fixes the receiving side and asks only for a compatible source output;
        the output view fixes the publishing side and asks only for a compatible
        target input.
        """

        container = nullcontext() if inline else st.expander(
            f"🔌 {_tr('Text connection editor')}", expanded=expanded
        )
        with container:
            if inline:
                st.markdown(f"#### 🔌 {_tr('Connect project blocks')}")
            st.caption(
                _tr(
                    "Work from one side at a time. To supply a block, use Connect an input. To publish a result downstream, use Connect an output."
                )
            )
            if focus == "input":
                st.markdown(f"##### ⬇️ {_tr('Connect an input')}")
                self._render_project_input_connection_editor(
                    project, selected_instance_id=selected_instance_id
                )
                with st.expander(_tr("Existing connections"), expanded=False):
                    self._render_existing_project_connections(project)
                return
            if focus == "output":
                st.markdown(f"##### ⬆️ {_tr('Connect an output')}")
                self._render_project_output_connection_editor(
                    project, selected_instance_id=selected_instance_id
                )
                with st.expander(_tr("Existing connections"), expanded=False):
                    self._render_existing_project_connections(project)
                return

            input_tab, output_tab, overview_tab = st.tabs(
                [
                    f"⬇️ {_tr('Connect an input')}",
                    f"⬆️ {_tr('Connect an output')}",
                    f"🧾 {_tr('Existing connections')}",
                ]
            )
            with input_tab:
                self._render_project_input_connection_editor(
                    project, selected_instance_id=selected_instance_id
                )
            with output_tab:
                self._render_project_output_connection_editor(
                    project, selected_instance_id=selected_instance_id
                )
            with overview_tab:
                self._render_existing_project_connections(project)

    def _render_remove_block_editor(
        self,
        project: ProjectGraph,
        view: GraphViewState,
        instance_id: str | None,
    ) -> None:
        """Render a revision-fenced, exact-target removal transaction.

        The block reviewed by the user is stored when Remove is requested.  A
        later graph/tree/selectbox callback cannot silently substitute another
        instance.  After persistence the method reloads the canonical project,
        verifies the postconditions and rebuilds presentation state from that
        same graph before the next render.
        """

        st.markdown(f"#### 🗑️ {_tr('Remove a project block')}")
        request = self._pending_remove_request(project)
        if request is None:
            st.info(
                _tr(
                    "Select the exact block, then click Remove. No block is inferred automatically from the first or last tree item."
                )
            )
            return

        request_id = str(request.get("request_id") or "")
        target_id = str(request.get("instance_id") or "")
        target_definition_id = str(request.get("definition_id") or "")
        request_revision = int(request.get("graph_revision") or 0)
        if target_id not in project.instances:
            self._clear_remove_request(project.project_id)
            self.selection.forget_node(project.project_id, target_id)
            st.success(
                _tr(
                    "The requested block is no longer present in the project. The tree and graph will be refreshed from storage."
                )
            )
            if st.button(
                _tr("Refresh project"),
                key=self._k(f"refresh-after-missing-remove::{project.project_id}::{target_id}"),
                width='stretch',
            ):
                self._clear_project_structure_widget_state(project.project_id)
                self._rerun()
            return

        instance = project.instances[target_id]
        display_name = instance_display_name(project, instance)
        identity_changed = bool(
            target_definition_id and str(instance.definition_id) != target_definition_id
        )
        current_selected_id = str(instance_id or "").strip()
        selection_changed = bool(
            current_selected_id
            and current_selected_id in project.instances
            and current_selected_id != target_id
        )
        incoming = [item for item in project.connections if item.target_instance_id == target_id]
        outgoing = [item for item in project.connections if item.source_instance_id == target_id]
        downstream_ids = sorted({item.target_instance_id for item in outgoing})
        public_outputs = [
            output for output in project.public_outputs.values() if output.instance_id == target_id
        ]

        st.markdown(f"##### {_tr('Disconnect and remove block')}")
        st.warning(
            _tr(
                "Removing {name} also removes all of its incoming and outgoing connections. Downstream blocks remain in the project but become stale or disconnected.",
                name=display_name,
            )
        )
        st.caption(
            _tr(
                "Exact target: {name} · instance {instance_id} · definition {definition_id} · reviewed project revision {revision} · request {request_id}.",
                name=display_name,
                instance_id=target_id,
                definition_id=instance.definition_id,
                revision=request_revision,
                request_id=request_id or "—",
            )
        )

        revision_changed = int(project.graph_revision) != request_revision
        if revision_changed:
            st.error(
                _tr(
                    "The project changed after this removal request (reviewed revision {reviewed}, current revision {current}). Nothing will be removed. Cancel and select the block again.",
                    reviewed=request_revision,
                    current=project.graph_revision,
                )
            )
        if identity_changed:
            st.error(
                _tr(
                    "The selected instance no longer refers to the reviewed reusable definition. Nothing will be removed; cancel and select the block again."
                )
            )
        if selection_changed:
            st.error(
                _tr(
                    "The current selection is now {current}, while the removal request was for {target}. Nothing will be removed. Click Cancel, select the intended block and click Remove again.",
                    current=instance_display_name(project, project.instances[current_selected_id]),
                    target=display_name,
                )
            )

        removal_blocked = revision_changed or identity_changed or selection_changed
        confirm_col, cancel_col = st.columns([1.7, 1.0])
        remove_now = confirm_col.button(
            _tr('Yes — remove "{name}" now', name=display_name),
            key=self._k(
                f"confirm-remove-action::{project.project_id}::{target_id}::r{request_revision}::{request_id}"
            ),
            type="primary",
            width='stretch',
            disabled=removal_blocked,
        )
        cancel = cancel_col.button(
            _tr("Cancel"),
            key=self._k(
                f"cancel-remove-action::{project.project_id}::{target_id}::r{request_revision}::{request_id}"
            ),
            width='stretch',
        )
        if cancel:
            self._clear_remove_request(project.project_id)
            self.state.set(f"blocks.project_structure_action::{project.project_id}", "edit")
            self._rerun()

        with st.expander(_tr("Affected connections and downstream blocks"), expanded=False):
            c1, c2, c3, c4 = st.columns(4)
            c1.metric(_tr("Incoming connections"), len(incoming))
            c2.metric(_tr("Outgoing connections"), len(outgoing))
            c3.metric(_tr("Direct downstream blocks"), len(downstream_ids))
            c4.metric(_tr("Public outputs removed"), len(public_outputs))
            if downstream_ids:
                st.caption(
                    _tr(
                        "Direct downstream blocks: {names}",
                        names=", ".join(
                            instance_display_name(project, project.instances[item])
                            for item in downstream_ids
                            if item in project.instances
                        ),
                    )
                )
            if incoming or outgoing:
                st.dataframe(
                    [
                        {
                            _tr("Direction"): _tr("incoming"),
                            _tr("Connection"): item.connection_id,
                            _tr("From"): f"{item.source_instance_id}.{item.source_port}",
                            _tr("To"): f"{item.target_instance_id}.{item.target_port}",
                        }
                        for item in incoming
                    ]
                    + [
                        {
                            _tr("Direction"): _tr("outgoing"),
                            _tr("Connection"): item.connection_id,
                            _tr("From"): f"{item.source_instance_id}.{item.source_port}",
                            _tr("To"): f"{item.target_instance_id}.{item.target_port}",
                        }
                        for item in outgoing
                    ],
                    width='stretch',
                    hide_index=True,
                )
            else:
                st.caption(_tr("This block has no project connections."))

        if not remove_now:
            return

        try:
            saved = self.editor.remove_instance(
                project.project_id,
                target_id,
                expected_revision=request_revision,
                expected_definition_id=target_definition_id or str(instance.definition_id),
            )
            persisted = self.projects.get(project.project_id)
            if persisted is None:
                raise RuntimeError(_tr("The project could not be reloaded after removal."))
            if target_id in persisted.instances:
                raise RuntimeError(
                    _tr(
                        "Removal did not persist: block {instance_id} is still present.",
                        instance_id=target_id,
                    )
                )
            if any(
                item.source_instance_id == target_id or item.target_instance_id == target_id
                for item in persisted.connections
            ):
                raise RuntimeError(
                    _tr(
                        "Removal did not persist cleanly: connections for {instance_id} remain.",
                        instance_id=target_id,
                    )
                )

            # Build the next UI state from the persisted ProjectGraph, not from
            # the stale object used to render the confirmation card.
            reconciled_view = self._reconcile_project_view(persisted, view, persist=True)
            self.selection.forget_node(project.project_id, target_id)
            next_id = (
                self.validator.topological_order(persisted)
                or list(persisted.instances)
                or [None]
            )[0]
            self.selection.select(
                project_id=persisted.project_id,
                node_id=next_id,
                graph_revision=persisted.graph_revision,
                view_revision=reconciled_view.view_revision,
                source="structure-remove-verified",
            )
            self._clear_remove_request(project.project_id)
            self._close_instance_dialog(project.project_id)
            self._close_add_dialog(project.project_id)
            self.state.set("blocks.active_edge_id", None)
            self._clear_project_structure_widget_state(project.project_id)
            self.state.set(
                f"blocks.project_structure_action::{project.project_id}",
                "edit" if next_id else "add",
            )
            self.state.set(
                f"blocks.project_notice::{project.project_id}",
                {
                    "kind": "success",
                    "message": _tr(
                        "Block removed and all project views refreshed: {name}",
                        name=display_name,
                    ),
                },
            )
            self.state.set(
                f"blocks.last_structural_mutation::{project.project_id}",
                {
                    "operation": "remove",
                    "instance_id": target_id,
                    "from_revision": request_revision,
                    "to_revision": int(saved.graph_revision),
                },
            )
            self._rerun()
        except Exception as exc:
            st.error(str(exc))

    def _render_project_structure_editor(
        self,
        project: ProjectGraph,
        view: GraphViewState,
        *,
        key_scope: str,
        editor_presentation: str = "inline",
    ) -> None:
        """Always-visible editor for project blocks and typed connections.

        ``editor_presentation='dialog'`` keeps the graphical canvas spacious:
        selecting a node opens its dedicated block editor in a large modal.
        ``'inline'`` preserves the complete non-graphical editing route.
        """

        use_dialog = str(editor_presentation or "inline").casefold() == "dialog"
        st.markdown(f"### 🧱 {_tr('Project structure editor')}")
        st.caption(
            _tr(
                "Select a project block, then add, edit, connect, duplicate or remove it. The tree, graph and forms all modify the same ProjectGraph."
            )
        )
        notice_key = f"blocks.project_notice::{project.project_id}"
        notice = self.state.get(notice_key, None)
        if isinstance(notice, Mapping) and notice.get("message"):
            kind = str(notice.get("kind") or "info").casefold()
            renderer = {
                "success": st.success,
                "warning": st.warning,
                "error": st.error,
            }.get(kind, st.info)
            renderer(str(notice.get("message")))
            self.state.set(notice_key, None)
        selected_id = self._selected_instance_id(project)
        ordered = self.validator.topological_order(project) or list(project.instances)
        if selected_id is None and ordered:
            selected_id = ordered[0]
            self._select_instance(project, view, selected_id, source="structure-default")

        action_key = f"blocks.project_structure_action::{project.project_id}"
        action = str(self.state.get(action_key, "edit" if selected_id else "add") or "add")
        # ``connect`` was the pre-3.3.32 combined endpoint form.  Preserve a
        # harmless migration path for saved UI state, but never render that
        # ambiguous workflow again.
        if action == "connect":
            action = "connect_input"
            self.state.set(action_key, action)
        if action not in {"add", "edit", "connect_input", "connect_output", "remove"}:
            action = "edit" if selected_id else "add"
            self.state.set(action_key, action)

        if ordered:
            selector_key = self._k(f"structure-selector::{key_scope}::{project.project_id}")
            canonical_selection = selected_id if selected_id in ordered else ordered[0]
            self._set_widget_state(selector_key, canonical_selection)

            def _on_structure_selector_change() -> None:
                try:
                    candidate = str(st.session_state.get(selector_key) or "")
                except Exception:
                    candidate = ""
                if candidate not in project.instances:
                    return
                self._select_instance(
                    project,
                    view,
                    candidate,
                    source="structure-selector",
                    action="edit",
                )
                # A selector change is an inline edit request.  Never leave a
                # modal request for a previously selected block behind.
                self._close_instance_dialog(project.project_id)

            selected_from_list = st.selectbox(
                _tr("Selected project block"),
                ordered,
                format_func=lambda value: (
                    f"{_STATUS_ICON.get(str(project.instances[value].status), '•')} "
                    f"{instance_display_name(project, project.instances[value])} · {project.instances[value].definition_id}"
                ),
                key=selector_key,
                on_change=_on_structure_selector_change,
                help=_tr("Choose the block whose parameters or connections you want to change."),
            )
            # ``on_change`` updates the canonical token before this rerun.  The
            # returned value is used only for the remainder of the current pass;
            # it must never overwrite a newer graph/tree selection after render.
            if selected_from_list in project.instances:
                selected_id = selected_from_list

            add_col, edit_col, duplicate_col, remove_col = st.columns(4)
            if add_col.button(
                f"＋ {_tr('Add')}",
                key=self._k(f"structure-add::{key_scope}::{project.project_id}"),
                type="primary" if action == "add" else "secondary",
                width='stretch',
                help=_tr("Add a reusable block before, after or without connecting it."),
            ):
                # Always reveal a real inline wizard first.  Earlier versions
                # only toggled a modal request; when the modal callback was
                # delayed the button looked like a no-op.  The optional large
                # dialog remains available from inside the inline wizard.
                self._close_add_dialog(project.project_id)
                self._clear_remove_request(project.project_id)
                self.state.set(action_key, "add")
                self._rerun()
            if edit_col.button(
                f"✏️ {_tr('Edit')}",
                key=self._k(f"structure-edit::{key_scope}::{project.project_id}"),
                type="primary" if action == "edit" else "secondary",
                width='stretch',
                help=_tr("Open the dedicated user-friendly editor for the selected block."),
            ):
                # The selected block is editable inline immediately.  A large
                # modal can still be opened explicitly, and graph clicks keep
                # opening that modal as requested by the graphical workflow.
                self._close_instance_dialog(project.project_id)
                self._clear_remove_request(project.project_id)
                self.state.set(action_key, "edit")
                self._rerun()
            if duplicate_col.button(
                f"⧉ {_tr('Copy')}",
                key=self._k(f"structure-duplicate::{key_scope}::{project.project_id}"),
                width='stretch',
                help=_tr("Duplicate the selected block as a new project instance."),
            ):
                before_ids = set(project.instances)
                saved = self.editor.duplicate_instance(project.project_id, selected_id)
                duplicate_id = next((item for item in saved.instances if item not in before_ids), None)
                saved_view = self._save_structural_view_and_select(
                    saved,
                    view,
                    node_id=duplicate_id,
                    source="structure-duplicate",
                )
                self.state.set(action_key, "edit")
                if use_dialog and duplicate_id:
                    self._request_instance_dialog(saved.project_id, duplicate_id)
                self._rerun()
            if remove_col.button(
                f"🗑 {_tr('Remove')}",
                key=self._k(f"structure-remove::{key_scope}::{project.project_id}"),
                type="primary" if action == "remove" else "secondary",
                width='stretch',
                help=_tr("Review the impact and remove the selected project block."),
            ):
                if selected_id in project.instances:
                    self._pin_remove_request(project, selected_id, source=f"structure-{key_scope}")
                self.state.set(action_key, "remove")
                self._rerun()

            st.caption(
                _tr(
                    "Connections are edited from one side at a time. Choose an input to supply, or choose an output to publish downstream."
                )
            )
            input_connect_col, output_connect_col = st.columns(2)
            if input_connect_col.button(
                f"⬇️ {_tr('Connect an input')}",
                key=self._k(f"structure-connect-input::{key_scope}::{project.project_id}"),
                type="primary" if action == "connect_input" else "secondary",
                width='stretch',
                help=_tr(
                    "Choose a block input first, then select one or more compatible upstream outputs."
                ),
            ):
                self._clear_remove_request(project.project_id)
                self.state.set(action_key, "connect_input")
                self._rerun()
            if output_connect_col.button(
                f"⬆️ {_tr('Connect an output')}",
                key=self._k(f"structure-connect-output::{key_scope}::{project.project_id}"),
                type="primary" if action == "connect_output" else "secondary",
                width='stretch',
                help=_tr(
                    "Choose a block output first, then select one or more compatible downstream inputs."
                ),
            ):
                self._clear_remove_request(project.project_id)
                self.state.set(action_key, "connect_output")
                self._rerun()
        else:
            st.warning(
                _tr(
                    "The project is empty. Choose Add block below to create the first node of the DAG."
                )
            )
            self.state.set(action_key, "add")
            action = "add"

        tree_ratio = [0.58, 2.42] if use_dialog else [0.52, 2.48]
        tree_col, operation_col = st.columns(tree_ratio, gap="large")
        with tree_col:
            self._render_tree(
                project,
                view,
                key_scope=f"structure-{key_scope}",
                edit_on_select=True,
                # Tree selection must always expose the inline form.  The graph
                # itself still opens the large editor window on node click.
                open_dialog_on_select=False,
            )
        with operation_col:
            if action == "add":
                st.markdown(f"#### ＋ {_tr('Add a block to the project')}")
                add_dialog_active = bool(
                    self.state.get(self._add_dialog_state_key(project.project_id), False)
                )
                if use_dialog and add_dialog_active:
                    st.info(
                        _tr(
                            "The add-block wizard is open in a large window. Close it to return to the inline wizard."
                        )
                    )
                else:
                    if use_dialog:
                        st.caption(
                            _tr(
                                "The complete add-block wizard is available here immediately. You may also open the same wizard in a larger window."
                            )
                        )
                        if st.button(
                            f"↗ {_tr('Open add wizard in a large window')}",
                            key=self._k(f"open-add-dialog::{key_scope}::{project.project_id}"),
                            width='stretch',
                        ):
                            self._request_add_dialog(project.project_id)
                            self._rerun()
                    # This inline wizard is the guaranteed fallback and the
                    # normal route for toolbar users. It performs the same
                    # atomic graph operation as the modal wizard.
                    self._render_palette(project, view)
            elif action == "connect_input":
                self._render_connection_fallback(
                    project,
                    inline=True,
                    selected_instance_id=selected_id,
                    focus="input",
                )
            elif action == "connect_output":
                self._render_connection_fallback(
                    project,
                    inline=True,
                    selected_instance_id=selected_id,
                    focus="output",
                )
            elif action == "remove":
                self._render_remove_block_editor(project, view, selected_id)
            elif use_dialog and bool(
                self.state.get(self._instance_dialog_state_key(project.project_id), "")
            ):
                # Do not render the same Streamlit widgets twice while the modal
                # editor is active; that would create duplicate element keys.
                self._render_selected_block_quick_card(project, view, selected_id)
            else:
                if use_dialog and selected_id:
                    if st.button(
                        f"↗ {_tr('Open selected block in a large editor')}",
                        key=self._k(f"open-large-editor::{key_scope}::{project.project_id}::{selected_id}"),
                        width='stretch',
                    ):
                        self._request_instance_dialog(project.project_id, selected_id)
                        self._rerun()
                # A real dedicated editor is always visible here.  Users no
                # longer have to rely on a modal callback to change parameters.
                self._render_inspector(project, view)

    def _latest_form_publications(self, project_id: str) -> list[tuple[Any, dict[str, Any]]]:
        """Load the latest real ``form_publication`` artifact per publisher."""

        latest: dict[tuple[str, str], Any] = {}
        diagnostics: list[str] = []
        for artifact in self.artifacts.list(project_id):
            if artifact.artifact_type != "form_publication":
                continue
            key = (artifact.instance_id, artifact.output_port)
            current = latest.get(key)
            if current is None or (artifact.artifact_version, artifact.created_at) > (
                current.artifact_version,
                current.created_at,
            ):
                latest[key] = artifact
        output: list[tuple[Any, dict[str, Any]]] = []
        for artifact in sorted(latest.values(), key=lambda item: (item.created_at, item.artifact_version), reverse=True):
            try:
                loaded = self.codec.load(artifact)
                if isinstance(loaded.data, Mapping):
                    output.append((artifact, dict(loaded.data)))
            except Exception as exc:
                diagnostics.append(f"{artifact.artifact_id}: {exc.__class__.__name__}: {exc}")

        # A form publication is persisted at publish time, before a collector
        # can pause the project.  Use that durable copy as a second discovery
        # path so an unreadable/stale artifact index can never leave the user
        # with a WAITING status and no visible form.
        known_publication_ids = {
            str(publication.get("publication_id") or "")
            for _artifact, publication in output
        }
        try:
            stored_publications = FormResponseStore(
                self.projects.project_dir(project_id)
            ).list_publications()
        except Exception as exc:
            stored_publications = []
            diagnostics.append(f"publication store: {exc.__class__.__name__}: {exc}")
        for publication in stored_publications:
            publication_id = str(publication.get("publication_id") or "").strip()
            if not publication_id or publication_id in known_publication_ids:
                continue
            schema = publication.get("schema") if isinstance(publication.get("schema"), Mapping) else {}
            publisher_instance_id = str(publication.get("publisher_instance_id") or "publisher")
            artifact = SimpleNamespace(
                artifact_id=f"stored-{publication_id}",
                artifact_type="form_publication",
                project_id=str(publication.get("project_id") or project_id),
                instance_id=publisher_instance_id,
                output_port="form_publication",
                artifact_version=int(publication.get("version") or 1),
                created_at=str(publication.get("published_at") or ""),
                name=str(schema.get("name") or _tr("Published form")),
            )
            output.append((artifact, dict(publication)))
            known_publication_ids.add(publication_id)
        if diagnostics:
            self.state.set("blocks.form_publication_diagnostics", diagnostics[-8:])
        else:
            self.state.set("blocks.form_publication_diagnostics", [])
        output.sort(
            key=lambda item: (
                str(item[1].get("published_at") or getattr(item[0], "created_at", "")),
                int(getattr(item[0], "artifact_version", item[1].get("version") or 1)),
            ),
            reverse=True,
        )
        return output

    def _waiting_form_publication(
        self,
        project: ProjectGraph,
        waiting: Any | None,
    ) -> tuple[Any, dict[str, Any]] | None:
        """Resolve the exact form requested by a WAITING execution.

        Artifact discovery is normally sufficient, but a Windows filesystem
        refresh, a cross-project publication or a partially migrated run can
        make the publication metadata appear one rerun later.  The collector
        now stores a compact publication snapshot in ``waiting_details``; this
        method prefers the real artifact and uses that snapshot as a reliable
        rendering fallback instead of showing only "waiting for input".
        """

        if waiting is None:
            return None
        details = dict(getattr(waiting, "waiting_details", {}) or {})
        publication_id = str(details.get("publication_id") or "").strip()
        owner_project_id = str(details.get("publication_project_id") or project.project_id).strip() or project.project_id
        snapshot = details.get("publication_snapshot")
        publication = dict(snapshot) if isinstance(snapshot, Mapping) else {}

        candidate_artifact = None
        for artifact_id in list(getattr(waiting, "waiting_artifact_ids", []) or []):
            for candidate_project_id in dict.fromkeys([project.project_id, owner_project_id]):
                artifact = self.artifacts.get(candidate_project_id, str(artifact_id))
                if artifact is None or artifact.artifact_type != "form_publication":
                    continue
                candidate_artifact = artifact
                if not publication:
                    try:
                        loaded = self.codec.load(artifact)
                        if isinstance(loaded.data, Mapping):
                            publication = dict(loaded.data)
                    except Exception:
                        pass
                break
            if candidate_artifact is not None:
                break

        if not publication and publication_id:
            for candidate_project_id in dict.fromkeys([project.project_id, owner_project_id]):
                for artifact in reversed(self.artifacts.list(candidate_project_id)):
                    if artifact.artifact_type != "form_publication":
                        continue
                    try:
                        loaded = self.codec.load(artifact)
                    except Exception:
                        continue
                    if not isinstance(loaded.data, Mapping):
                        continue
                    payload = dict(loaded.data)
                    if str(payload.get("publication_id") or "") != publication_id:
                        continue
                    candidate_artifact = artifact
                    publication = payload
                    break
                if publication:
                    break

        if not publication and publication_id:
            # Publish-time persistence makes the required form independent of
            # artifact-index timing.  This is particularly important on
            # Windows, where the execution can reach WAITING before a rerun has
            # observed the newly written artifact directory.
            for candidate_project_id in dict.fromkeys([project.project_id, owner_project_id]):
                try:
                    stored = FormResponseStore(
                        self.projects.project_dir(candidate_project_id)
                    ).load_publication(publication_id)
                except Exception:
                    stored = None
                if stored:
                    publication = dict(stored)
                    owner_project_id = candidate_project_id
                    break

        if not publication:
            return None
        publication.setdefault("publication_id", publication_id)
        publication.setdefault("project_id", owner_project_id)
        if candidate_artifact is None:
            schema = publication.get("schema") if isinstance(publication.get("schema"), Mapping) else {}
            candidate_artifact = SimpleNamespace(
                artifact_id=f"waiting-{publication_id or getattr(waiting, 'execution_id', 'form')}",
                artifact_type="form_publication",
                project_id=owner_project_id,
                instance_id=str(details.get("publisher_instance_id") or publication.get("publisher_instance_id") or "publisher"),
                output_port="form_publication",
                artifact_version=int(publication.get("version") or 1),
                created_at=str(getattr(waiting, "created_at", "")),
                name=str(schema.get("name") or details.get("form_title") or _tr("Required form")),
            )
        return candidate_artifact, publication

    def _resume_or_process_collector(
        self,
        project: ProjectGraph,
        *,
        publication_id: str,
        collector_instance_id: str,
        waiting_execution_id: str | None = None,
        response_id: str | None = None,
        on_update: Any | None = None,
    ) -> Any:
        """Resume the exact paused request, or process a collector explicitly.

        A generic downstream request such as "show matching for this client"
        may have started as ``SINGLE_NODE`` and paused at a form collector.  A
        plain ``FROM_NODE`` call would lose that intent, rerun unrelated
        branches and could replace the publication the user just completed.
        Prefer the persisted continuation plan whenever one exists.
        """

        waiting = (
            self.executions.get(project.project_id, waiting_execution_id)
            if str(waiting_execution_id or "").strip()
            else self.runtime.latest_waiting_execution(
                project.project_id,
                publication_id=publication_id,
                collector_instance_id=collector_instance_id,
            )
        )
        if waiting is not None:
            return self.runtime.resume_waiting(
                project.project_id,
                execution_id=waiting.execution_id,
                submitted_response_id=response_id,
                on_update=on_update,
            )
        return self.runtime.run(
            project.project_id,
            mode=ExecutionMode.FROM_NODE,
            from_instance_id=collector_instance_id,
            on_update=on_update,
        )

    def _form_processing_flash_key(self, project_id: str) -> str:
        return f"blocks.form_processing_flash::{project_id}"

    def _set_form_processing_flash(
        self,
        project_id: str,
        *,
        status: RuntimeStatus | str,
        response_id: str = "",
        execution_id: str = "",
        message: str = "",
    ) -> None:
        self.state.set(
            self._form_processing_flash_key(project_id),
            {
                "status": str(getattr(status, "value", status) or ""),
                "response_id": str(response_id or ""),
                "execution_id": str(execution_id or ""),
                "message": str(message or ""),
            },
        )

    def _render_form_processing_flash(self, project_id: str) -> None:
        key = self._form_processing_flash_key(project_id)
        payload = self.state.get(key, None)
        if not isinstance(payload, Mapping):
            return
        # A flash belongs to one render pass only.  Clearing it before drawing
        # prevents repeated messages if the user keeps the route open.
        self.state.set(key, None)
        status = str(payload.get("status") or "").upper()
        response_id = str(payload.get("response_id") or "").strip()
        execution_id = str(payload.get("execution_id") or "").strip()
        suffix = ""
        if response_id:
            suffix += f" · {_tr('Response ID')}: `{response_id}`"
        if execution_id:
            suffix += f" · {_tr('Execution ID')}: `{execution_id}`"
        custom = str(payload.get("message") or "").strip()
        if status == RuntimeStatus.READY.value:
            st.success((custom or _tr("The response was saved and the remaining workflow completed.")) + suffix)
        elif status == RuntimeStatus.WAITING.value:
            st.info(
                (custom or _tr("The response was saved. The workflow reached another required input form."))
                + suffix
            )
        elif status in {RuntimeStatus.FAILED.value, RuntimeStatus.BLOCKED.value}:
            st.error((custom or _tr("The response was saved, but downstream processing did not complete.")) + suffix)
        else:
            st.info((custom or _tr("The response was saved.")) + suffix)

    @staticmethod
    def _response_processing_job_id(project_id: str, publication_id: str) -> str:
        return f"{project_id}::{publication_id}"

    def _response_processing_jobs(self) -> dict[str, dict[str, Any]]:
        raw = self.state.get("blocks.pending_response_processing", {})
        if not isinstance(raw, Mapping):
            return {}
        return {str(key): dict(value) for key, value in raw.items() if isinstance(value, Mapping)}

    def _queue_response_processing(
        self,
        *,
        project_id: str,
        publication_id: str,
        collector_instance_id: str,
        waiting_execution_id: str | None,
        response_id: str,
    ) -> None:
        jobs = self._response_processing_jobs()
        jobs[self._response_processing_job_id(project_id, publication_id)] = {
            "project_id": project_id,
            "publication_id": publication_id,
            "collector_instance_id": collector_instance_id,
            "waiting_execution_id": str(waiting_execution_id or ""),
            "response_id": response_id,
        }
        self.state.set("blocks.pending_response_processing", jobs)

    def _queued_response_processing(
        self,
        project_id: str,
        publication_id: str,
    ) -> dict[str, Any] | None:
        return self._response_processing_jobs().get(
            self._response_processing_job_id(project_id, publication_id)
        )

    def _clear_queued_response_processing(self, project_id: str, publication_id: str) -> None:
        jobs = self._response_processing_jobs()
        jobs.pop(self._response_processing_job_id(project_id, publication_id), None)
        self.state.set("blocks.pending_response_processing", jobs)

    def _process_queued_response(
        self,
        project: ProjectGraph,
        *,
        publication_id: str,
    ) -> bool:
        """Resume downstream only after a rerun has exposed durable counters.

        Saving and processing are deliberately two transactions.  The first
        writes the response and immediately reruns the UI.  On the next pass
        the total/real/test counters are loaded from the durable response index
        before clustering, matching, chart generation or reporting starts.
        """

        job = self._queued_response_processing(project.project_id, publication_id)
        if not job:
            return False
        response_id = str(job.get("response_id") or "")
        st.success(
            _tr(
                "Response {response_id} is already saved. The counter above is durable; downstream processing is starting now.",
                response_id=response_id or "—",
            )
        )
        try:
            with st.status(_tr("Processing the saved response"), expanded=True) as status_box:
                st.write(_tr("Resuming the exact collector and downstream execution plan."))
                execution = self._resume_or_process_collector(
                    project,
                    publication_id=publication_id,
                    collector_instance_id=str(job.get("collector_instance_id") or ""),
                    waiting_execution_id=str(job.get("waiting_execution_id") or "") or None,
                    response_id=response_id or None,
                )
                status_box.update(
                    label=_tr("Response processing finished: {status}", status=execution.status.value),
                    state=(
                        "complete"
                        if execution.status in {RuntimeStatus.READY, RuntimeStatus.WAITING}
                        else "error"
                    ),
                )
            self.state.set("blocks.last_execution_id", execution.execution_id)
            self.state.set(
                "blocks.pending_waiting_execution_id",
                execution.execution_id if execution.status == RuntimeStatus.WAITING else None,
            )
            if execution.status == RuntimeStatus.READY:
                message = _tr("The response was processed. Collector and downstream results are READY.")
            elif execution.status == RuntimeStatus.WAITING:
                message = _tr(
                    "The saved answer was processed, and the flow reached another interactive form. Complete the first expanded form to continue."
                )
            else:
                message = f"{_tr('Response processing finished')}: {execution.status} · {execution.error}"
            self._set_form_processing_flash(
                project.project_id,
                status=execution.status,
                response_id=response_id,
                execution_id=execution.execution_id,
                message=message,
            )
        except Exception as exc:
            self._set_form_processing_flash(
                project.project_id,
                status=RuntimeStatus.FAILED,
                response_id=response_id,
                message=str(exc),
            )
        finally:
            self._clear_queued_response_processing(project.project_id, publication_id)
        self._rerun()
        return True

    def _published_form_widget(self, field: Mapping[str, Any], *, prefix: str) -> Any:
        """Render one native widget from a generic form-field contract."""

        field_id = str(field.get("field_id") or "field")
        label = str(field.get("label") or field_id)
        help_text = str(field.get("help_text") or "") or None
        field_type = str(field.get("field_type") or "text").casefold()
        default = field.get("default")
        options = [str(item) for item in list(field.get("options") or [])]
        metadata = dict(field.get("metadata") or {})
        key = self._k(f"{prefix}::field::{field_id}")

        if field_type in {"textarea", "long_text"}:
            return st.text_area(label, value=str(default or ""), help=help_text, key=key)
        if field_type in {"number", "float", "integer"}:
            minimum = metadata.get("min_value", metadata.get("min"))
            maximum = metadata.get("max_value", metadata.get("max"))
            kwargs: dict[str, Any] = {
                "label": label,
                "value": default if default is not None else None,
                "help": help_text,
                "key": key,
            }
            if minimum is not None:
                kwargs["min_value"] = int(minimum) if field_type == "integer" else float(minimum)
            if maximum is not None:
                kwargs["max_value"] = int(maximum) if field_type == "integer" else float(maximum)
            kwargs["step"] = 1 if field_type == "integer" else float(metadata.get("step") or 1.0)
            return st.number_input(**kwargs)
        if field_type in {"rating", "scale"}:
            if options:
                selected_default = str(default) if default is not None else None
                choices: list[str | None] = [None, *options]
                index = choices.index(selected_default) if selected_default in choices else 0
                return st.selectbox(
                    label,
                    choices,
                    index=index,
                    format_func=lambda value: _tr("Choose a value") if value is None else str(value),
                    help=help_text,
                    key=key,
                )
            minimum = int(metadata.get("min_value", metadata.get("min", 1)))
            maximum = int(metadata.get("max_value", metadata.get("max", 5)))
            return st.slider(label, minimum, maximum, int(default or minimum), help=help_text, key=key)
        if field_type in {"single_choice", "select", "radio"}:
            choices: list[str | None] = [None, *options]
            selected_default = str(default) if default is not None else None
            index = choices.index(selected_default) if selected_default in choices else 0
            return st.selectbox(
                label,
                choices,
                index=index,
                format_func=lambda value: _tr("Choose a value") if value is None else str(value),
                help=help_text,
                key=key,
            )
        if field_type in {"multiple_choice", "multiselect", "checkboxes"}:
            defaults = [str(item) for item in (default if isinstance(default, list) else []) if str(item) in options]
            return st.multiselect(label, options, default=defaults, help=help_text, key=key)
        if field_type in {"boolean", "checkbox"}:
            return st.checkbox(label, value=bool(default), help=help_text, key=key)
        if field_type in {"date", "datetime"}:
            return st.date_input(label, value=default if default else None, help=help_text, key=key)
        if field_type == "file":
            allowed = metadata.get("extensions") or metadata.get("file_types") or None
            return st.file_uploader(label, type=allowed, help=help_text, key=key)
        placeholder = str(metadata.get("placeholder") or "") or None
        return st.text_input(
            label,
            value=str(default or ""),
            type="default",
            placeholder=placeholder,
            help=help_text,
            key=key,
        )

    def _response_import_catalog(self, publication: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Return packaged test-response datasets compatible with this form."""

        root = self.paths.base / "examples" / "block_platform" / "test_responses"
        catalog_path = root / "catalog.json"
        if not catalog_path.is_file():
            return []
        try:
            payload = json.loads(catalog_path.read_text(encoding="utf-8"))
        except Exception:
            return []
        schema = publication.get("schema") if isinstance(publication.get("schema"), Mapping) else {}
        schema_id = str(schema.get("schema_id") or "").strip()
        output: list[dict[str, Any]] = []
        for item in list(payload.get("datasets") or []) if isinstance(payload, Mapping) else []:
            if not isinstance(item, Mapping):
                continue
            if str(item.get("schema_id") or "").strip() not in {"", schema_id}:
                continue
            path = root / str(item.get("file") or "")
            if path.is_file():
                output.append({**dict(item), "path": path})
        return output

    @staticmethod
    def _read_response_import_frame(raw: bytes, filename: str) -> pd.DataFrame:
        suffix = Path(filename).suffix.casefold()
        source = io.BytesIO(raw)
        if suffix in {".jsonl", ".ndjson"}:
            frame = pd.read_json(source, lines=True)
        elif suffix == ".json":
            payload = json.loads(raw.decode("utf-8-sig"))
            if isinstance(payload, Mapping):
                payload = payload.get("responses") or payload.get("rows") or payload.get("data") or []
            frame = pd.DataFrame(list(payload or []))
        elif suffix == ".tsv":
            frame = pd.read_csv(source, sep="\t", encoding="utf-8-sig")
        else:
            frame = pd.read_csv(source, sep=None, engine="python", encoding="utf-8-sig")
        # Arrow/Streamlit requires unique column names. Preserve every imported
        # column by assigning deterministic suffixes instead of dropping data.
        seen: dict[str, int] = {}
        columns: list[str] = []
        for raw_name in frame.columns:
            name = str(raw_name)
            seen[name] = seen.get(name, 0) + 1
            columns.append(name if seen[name] == 1 else f"{name}__{seen[name]}")
        frame.columns = columns
        return frame

    @staticmethod
    def _response_template_csv(publication: Mapping[str, Any]) -> bytes:
        columns = response_import_columns(publication)
        return pd.DataFrame(columns=columns).to_csv(index=False).encode("utf-8-sig")

    def _render_test_response_import(
        self,
        project: ProjectGraph,
        publication: Mapping[str, Any],
        store: FormResponseStore,
        *,
        publication_id: str,
        publisher_instance_id: str,
        collectors: list[str],
        waiting_execution_id: str,
        prefix: str,
        refresh_metrics: Any,
    ) -> bool:
        """Render an auditable import surface for test-user responses."""

        imported = False
        with st.expander(f"🧪 {_tr('Test response database and import')}", expanded=False):
            st.caption(
                _tr(
                    "Imported rows are validated against the current published form and stored as is_test=true. "
                    "They are counted separately and cannot unlock a production collector unless test-response mode is explicitly enabled."
                )
            )
            st.download_button(
                _tr("Download CSV import template"),
                data=self._response_template_csv(publication),
                file_name=f"{safe_slug(publication_id, fallback='responses')}_template.csv",
                mime="text/csv",
                key=self._k(f"{prefix}::test-import-template::{publication_id}"),
                width='stretch',
            )

            packaged = self._response_import_catalog(publication)
            mode_options = ["upload"] if not packaged else ["packaged", "upload"]
            source_mode = st.radio(
                _tr("Test response source"),
                mode_options,
                horizontal=True,
                format_func=lambda value: {
                    "packaged": _tr("Packaged test-user database"),
                    "upload": _tr("Upload CSV / JSON / JSONL"),
                }[value],
                key=self._k(f"{prefix}::test-import-mode::{publication_id}"),
            )

            raw: bytes | None = None
            source_name = ""
            if source_mode == "packaged":
                selected_id = st.selectbox(
                    _tr("Available test-response dataset"),
                    [str(item.get("dataset_id") or item["path"].name) for item in packaged],
                    format_func=lambda value: next(
                        str(item.get("name") or item["path"].name)
                        for item in packaged
                        if str(item.get("dataset_id") or item["path"].name) == value
                    ),
                    key=self._k(f"{prefix}::test-import-packaged::{publication_id}"),
                )
                selected = next(
                    item
                    for item in packaged
                    if str(item.get("dataset_id") or item["path"].name) == selected_id
                )
                st.info(str(selected.get("description") or ""))
                raw = selected["path"].read_bytes()
                source_name = selected["path"].name
            else:
                uploaded = st.file_uploader(
                    _tr("Response file"),
                    type=["csv", "tsv", "json", "jsonl", "ndjson"],
                    key=self._k(f"{prefix}::test-import-upload::{publication_id}"),
                )
                if uploaded is not None:
                    raw = uploaded.getvalue()
                    source_name = str(uploaded.name)

            if raw is None:
                st.info(_tr("Choose a packaged dataset or upload a response file to continue."))
                return False
            try:
                frame = self._read_response_import_frame(raw, source_name)
            except Exception as exc:
                st.error(f"{_tr('Could not read the response file')}: {exc}")
                return False
            if frame.empty:
                st.warning(_tr("The selected response file contains no rows."))
                return False

            st.dataframe(frame.head(25), width='stretch', hide_index=True)
            st.caption(
                _tr(
                    "Rows: {rows} · columns: {columns}",
                    rows=len(frame),
                    columns=len(frame.columns),
                )
            )
            available = ["", *[str(item) for item in frame.columns]]
            fields = publication_field_specs(publication)
            mapping: dict[str, str] = {}
            missing_required: list[str] = []
            with st.expander(_tr("Column mapping for imported responses"), expanded=False):
                for field in fields:
                    field_id = str(field.get("field_id") or "").strip()
                    label = str(field.get("label") or field_id)
                    candidates = [field_id, label]
                    default = next((item for item in candidates if item in frame.columns), "")
                    selected = st.selectbox(
                        f"{label} · `{field_id}`" + (" *" if field.get("required") else ""),
                        available,
                        index=available.index(default) if default in available else 0,
                        format_func=lambda value: _tr("Do not import") if not value else value,
                        key=self._k(f"{prefix}::test-map::{publication_id}::{field_id}"),
                    )
                    mapping[field_id] = selected
                    if field.get("required") and not selected:
                        missing_required.append(field_id)

                st.markdown(f"##### {_tr('Response metadata columns')}")
                metadata_mapping: dict[str, str] = {}
                for reserved, label in (
                    ("__respondent_id", _tr("Respondent identifier")),
                    ("__token", _tr("Form token")),
                    ("__consent", _tr("Consent")),
                    ("__submitted_at", _tr("Submitted at")),
                ):
                    default = reserved if reserved in frame.columns else ""
                    metadata_mapping[reserved] = st.selectbox(
                        label,
                        available,
                        index=available.index(default) if default in available else 0,
                        format_func=lambda value: _tr("Not mapped") if not value else value,
                        key=self._k(f"{prefix}::test-meta-map::{publication_id}::{reserved}"),
                    )

            default_consent = st.checkbox(
                _tr("Use consent=true when the import row has no consent column"),
                value=False,
                key=self._k(f"{prefix}::test-default-consent::{publication_id}"),
            )
            replace_test = st.checkbox(
                _tr("Remove existing test responses for this publication before import"),
                value=False,
                key=self._k(f"{prefix}::test-replace::{publication_id}"),
            )
            activate_test_mode = st.checkbox(
                _tr("Enable imported test responses in the connected collector"),
                value=False,
                disabled=not bool(collectors),
                key=self._k(f"{prefix}::test-activate::{publication_id}"),
                help=_tr(
                    "This explicitly changes the collector instance to include is_test responses. Leave disabled for production forms."
                ),
            )
            process_after_import = st.checkbox(
                _tr("Process collector and downstream blocks after import"),
                value=False,
                disabled=not bool(collectors),
                key=self._k(f"{prefix}::test-process::{publication_id}"),
            )

            if missing_required:
                st.warning(
                    _tr(
                        "Map every required form field before importing: {fields}",
                        fields=", ".join(missing_required),
                    )
                )
            if st.button(
                _tr("Import test responses"),
                type="primary",
                disabled=bool(missing_required),
                key=self._k(f"{prefix}::test-import-action::{publication_id}"),
                width='stretch',
            ):
                mapped_rows: list[dict[str, Any]] = []
                for row in frame.to_dict(orient="records"):
                    mapped: dict[str, Any] = {}
                    for field_id, column in mapping.items():
                        if column:
                            mapped[field_id] = row.get(column)
                    for reserved, column in metadata_mapping.items():
                        if column:
                            mapped[reserved] = row.get(column)
                    mapped_rows.append(mapped)
                if replace_test:
                    store.delete_test_responses(publication_id)
                result = store.import_rows(
                    publication,
                    mapped_rows,
                    source_name=source_name,
                    is_test=True,
                    default_consent=default_consent,
                )
                counts = store.counts(publication_id)
                refresh_metrics(counts)
                if result.imported_count:
                    st.success(
                        _tr(
                            "Imported {count} test response(s). They are already persisted and visible in the counters above.",
                            count=result.imported_count,
                        )
                    )
                    imported = True
                if result.skipped_count:
                    st.info(_tr("Skipped rows: {count}", count=result.skipped_count))
                if result.errors:
                    st.dataframe(result.errors, width='stretch', hide_index=True)

                if result.imported_count and collectors:
                    if activate_test_mode:
                        fresh_project = self.projects.get(project.project_id) or project
                        collector = fresh_project.instances.get(collectors[0])
                        if collector is not None:
                            overrides = deepcopy(collector.local_overrides)
                            overrides["include_test_responses"] = True
                            self.editor.update_instance(
                                fresh_project.project_id,
                                collector.instance_id,
                                local_overrides=overrides,
                            )
                            project = self.projects.get(project.project_id) or fresh_project
                    mark_response_pipeline_stale(
                        self.projects,
                        self.library,
                        project.project_id,
                        publisher_instance_id,
                    )
                    if process_after_import:
                        collector_project = self.projects.get(project.project_id) or project
                        collector_instance = collector_project.instances.get(collectors[0])
                        collector_definition = (
                            self.validator.resolve_definition(collector_instance)
                            if collector_instance is not None
                            else None
                        )
                        effective = (
                            deep_merge(collector_definition.default_config, collector_instance.local_overrides)
                            if collector_definition is not None and collector_instance is not None
                            else {}
                        )
                        if not bool(effective.get("include_test_responses", False)):
                            st.warning(
                                _tr(
                                    "The responses were imported, but the collector still excludes test records. Enable test-response mode before processing them."
                                )
                            )
                        else:
                            with st.status(_tr("Processing imported test responses"), expanded=True) as status:
                                execution = self._resume_or_process_collector(
                                    collector_project,
                                    publication_id=publication_id,
                                    collector_instance_id=collectors[0],
                                    waiting_execution_id=waiting_execution_id,
                                    response_id=result.response_ids[-1] if result.response_ids else "",
                                )
                                if execution.status == RuntimeStatus.READY:
                                    status.update(label=_tr("Imported responses processed"), state="complete")
                                elif execution.status == RuntimeStatus.WAITING:
                                    status.update(label=_tr("Another input is required"), state="complete")
                                else:
                                    status.update(label=f"{execution.status}: {execution.error}", state="error")
                # Keep the result visible in this pass; a subsequent natural
                # rerun will reload the same durable counters and rows.
        return imported

    def _render_published_form(
        self,
        project: ProjectGraph,
        artifact: Any,
        publication: Mapping[str, Any],
        *,
        prefix: str,
        expanded: bool = True,
        inline: bool = False,
    ) -> None:
        """Show and persist a real fillable form produced by the publisher block."""

        schema = publication.get("schema") if isinstance(publication.get("schema"), Mapping) else {}
        title = str(schema.get("name") or getattr(artifact, "name", "") or _tr("Published form"))
        description = str(schema.get("description") or "")
        publication_id = str(publication.get("publication_id") or "")
        publisher_instance_id = str(publication.get("publisher_instance_id") or getattr(artifact, "instance_id", ""))
        owner_project_id = str(publication.get("project_id") or getattr(artifact, "project_id", "") or project.project_id)
        store = FormResponseStore(self.projects.project_dir(owner_project_id))
        response_counts = store.counts(publication_id) if publication_id else {"total": 0, "real": 0, "test": 0}
        response_count = int(response_counts.get("total") or 0)
        label = (
            f"📝 {title} · {response_count} {_tr('saved response(s)')} "
            f"({_tr('real')}: {int(response_counts.get('real') or 0)}, "
            f"{_tr('test')}: {int(response_counts.get('test') or 0)})"
        )

        if inline:
            st.markdown(f"#### {label}")
            surface = st.container(border=True)
        else:
            surface = st.expander(label, expanded=expanded)
        with surface:
            if description:
                st.write(description)
            c1, c2, c3, c4, c5, c6 = st.columns(6)
            c1.metric(_tr("Publication status"), str(publication.get("status") or "—"))
            c2.metric(_tr("Publication version"), int(publication.get("version") or 1))
            response_total_metric = c3.empty()
            response_real_metric = c4.empty()
            response_test_metric = c5.empty()
            c6.metric(_tr("Token mode"), str(publication.get("token_mode") or "optional"))

            def refresh_response_metrics(payload: Mapping[str, Any]) -> None:
                response_total_metric.metric(_tr("Saved responses"), int(payload.get("total") or 0))
                response_real_metric.metric(_tr("Real responses"), int(payload.get("real") or 0))
                response_test_metric.metric(_tr("Test responses"), int(payload.get("test") or 0))

            refresh_response_metrics(response_counts)
            st.caption(
                _tr(
                    "This is the live in-app form generated by the Form Publisher block. A submitted response is stored in the project and can be consumed by Response Collector."
                )
            )
            if not publication_id:
                st.error(_tr("This publication is invalid because publication_id is missing."))
                return

            # The previous pass only persisted the response and queued the
            # continuation.  Counters above are therefore visible before the
            # potentially slow downstream plan starts.
            if self._process_queued_response(project, publication_id=publication_id):
                return

            sections = [
                dict(item)
                for item in list(schema.get("sections") or [])
                if isinstance(item, Mapping) and item.get("enabled", True)
            ]
            if not any(list(section.get("fields") or []) for section in sections):
                st.warning(_tr("The published form contains no fields. Edit the Form Schema block and publish it again."))
                return

            token_mode = str(publication.get("token_mode") or "optional").casefold()
            allow_anonymous = bool(publication.get("allow_anonymous", True)) and bool(schema.get("anonymous", True))
            consent_text = str(schema.get("consent_text") or publication.get("consent_text") or "")
            artifact_version = int(getattr(artifact, "artifact_version", publication.get("version") or 1))
            artifact_id = str(getattr(artifact, "artifact_id", f"waiting-{publication_id}"))
            collectors = collector_instances_for_publication(project, self.library, publisher_instance_id)
            waiting_for_submission = self.runtime.latest_waiting_execution(
                project.project_id,
                publication_id=publication_id,
            )
            if (
                waiting_for_submission is not None
                and collectors
                and waiting_for_submission.waiting_instance_id not in collectors
            ):
                waiting_for_submission = None
            waiting_execution_id = (
                waiting_for_submission.execution_id if waiting_for_submission is not None else ""
            )
            form_key = self._k(f"{prefix}::submit::{publication_id}::{artifact_version}")
            with st.form(form_key, clear_on_submit=True):
                respondent_id: str | None = None
                token: str | None = None
                if not allow_anonymous:
                    respondent_id = st.text_input(
                        _tr("Respondent identifier"),
                        key=self._k(f"{prefix}::respondent::{publication_id}"),
                    )
                if token_mode in {"optional", "required", "per_recipient"}:
                    token = st.text_input(
                        _tr("Form token"),
                        help=_tr("Required for token mode required/per_recipient; optional otherwise."),
                        key=self._k(f"{prefix}::token::{publication_id}"),
                    )
                answers: dict[str, Any] = {}
                for section in sorted(
                    sections,
                    key=lambda item: (int(item.get("order") or 0), str(item.get("section_id") or "")),
                ):
                    section_title = str(section.get("title") or "")
                    section_description = str(section.get("description") or "")
                    if section_title:
                        st.markdown(f"#### {section_title}")
                    if section_description:
                        st.caption(section_description)
                    fields = [item for item in list(section.get("fields") or []) if isinstance(item, Mapping)]
                    for field in sorted(
                        fields,
                        key=lambda item: (int(item.get("order") or 0), str(item.get("field_id") or "")),
                    ):
                        field_id = str(field.get("field_id") or "").strip()
                        if field_id:
                            answers[field_id] = self._published_form_widget(
                                field,
                                prefix=f"{prefix}::{publication_id}",
                            )
                consent = st.checkbox(
                    consent_text or _tr("I confirm submission of my response"),
                    value=False,
                    key=self._k(f"{prefix}::consent::{publication_id}"),
                )
                auto_process = st.checkbox(
                    _tr("After saving, process the response collector and downstream blocks"),
                    value=True,
                    key=self._k(f"{prefix}::auto-process::{publication_id}"),
                )
                submitted = st.form_submit_button(_tr("Submit response"), type="primary")

            rerun_after_submit = False
            if submitted:
                try:
                    response = store.save(
                        publication,
                        answers,
                        respondent_id=respondent_id,
                        token=token,
                        consent=consent,
                        metadata={
                            "source": "published_form",
                            "publication_artifact_id": artifact_id,
                            "publication_artifact_version": artifact_version,
                            # Bind the persisted answer to the exact human-input
                            # gate that rendered this form.  The resumed
                            # collector can then consume this response even if
                            # a duplicated callback or a concurrent refresh has
                            # already changed the latest collector artifact.
                            "waiting_execution_id": waiting_execution_id,
                        },
                    )
                    # The response file and the lightweight count index are
                    # durable at this point. Update the visible counters before
                    # running potentially slow downstream analytics/reports so
                    # the user never sees "0 saved" while their answer is
                    # already safely stored.
                    confirmed_counts = store.counts(publication_id)
                    refresh_response_metrics(confirmed_counts)
                    st.success(
                        _tr(
                            "Response saved immediately. Processing can continue without risking the submitted answers."
                        )
                    )
                    st.caption(f"{_tr('Response ID')}: `{response.response_id}`")
                    collectors = mark_response_pipeline_stale(
                        self.projects,
                        self.library,
                        project.project_id,
                        publisher_instance_id,
                    )
                    message = str(publication.get("success_message") or _tr("Thank you. The response was saved."))
                    if auto_process and collectors:
                        # Saving and processing are two explicit transactions.
                        # Queue the exact paused execution and rerun immediately
                        # so the durable counter is visible before slow reports,
                        # charts, matching or clustering are computed.
                        self._queue_response_processing(
                            project_id=project.project_id,
                            publication_id=publication_id,
                            collector_instance_id=collectors[0],
                            waiting_execution_id=waiting_execution_id or None,
                            response_id=response.response_id,
                        )
                        self._set_form_processing_flash(
                            project.project_id,
                            status=RuntimeStatus.PENDING,
                            response_id=response.response_id,
                            message=_tr(
                                "The response is durably saved. Downstream processing will start after the counter refresh."
                            ),
                        )
                    elif not collectors:
                        self._set_form_processing_flash(
                            project.project_id,
                            status=RuntimeStatus.PENDING,
                            response_id=response.response_id,
                            message=_tr(
                                "The response was saved, but no Response Collector is connected to this publisher. Connect one to process the answers."
                            ),
                        )
                    else:
                        self._set_form_processing_flash(
                            project.project_id,
                            status=RuntimeStatus.STALE,
                            response_id=response.response_id,
                            message=(
                                f"{message} "
                                + _tr("The collector and downstream blocks are now STALE. Run them when ready.")
                            ),
                        )
                    rerun_after_submit = True
                except FormSubmissionError as exc:
                    for field_id, message in exc.errors.items():
                        st.error(f"{field_id}: {message}")
                except Exception as exc:
                    st.error(f"{_tr('Could not save the response')}: {exc}")

            if rerun_after_submit:
                # Reload the project, execution and form gate from durable
                # storage.  Continuing to render with the pre-submit ProjectGraph
                # leaves the page showing the old WAITING status even though the
                # continuation has already completed successfully.
                self._rerun()
                return

            self._render_test_response_import(
                project,
                publication,
                store,
                publication_id=publication_id,
                publisher_instance_id=publisher_instance_id,
                collectors=collectors,
                waiting_execution_id=waiting_execution_id,
                prefix=prefix,
                refresh_metrics=refresh_response_metrics,
            )

            if collectors:
                collector_names = [instance_display_name(project, project.instances[item]) for item in collectors if item in project.instances]
                st.caption(f"{_tr('Connected response collector(s)')}: {', '.join(collector_names)}")
                if st.button(
                    _tr("Process saved responses now"),
                    key=self._k(f"{prefix}::process::{publication_id}::{artifact_version}"),
                    width='stretch',
                ):
                    execution = self._resume_or_process_collector(
                        project,
                        publication_id=publication_id,
                        collector_instance_id=collectors[0],
                        waiting_execution_id=waiting_execution_id,
                    )
                    self.state.set("blocks.last_execution_id", execution.execution_id)
                    self.state.set(
                        "blocks.pending_waiting_execution_id",
                        execution.execution_id if execution.status == RuntimeStatus.WAITING else None,
                    )
                    self._set_form_processing_flash(
                        project.project_id,
                        status=execution.status,
                        execution_id=execution.execution_id,
                        message=(
                            _tr("Saved responses were processed successfully.")
                            if execution.status == RuntimeStatus.READY
                            else _tr(
                                "The flow is waiting for another required form response. Complete the first expanded form above."
                            )
                            if execution.status == RuntimeStatus.WAITING
                            else f"{execution.status}: {execution.error}"
                        ),
                    )
                    self._rerun()
                    return

            recent = store.list(publication_id)[-10:]
            if recent:
                with st.expander(_tr("Recent submitted responses"), expanded=False):
                    st.dataframe(
                        [
                            {
                                _tr("Response ID"): item.response_id,
                                _tr("Submitted at"): item.submitted_at,
                                _tr("Respondent identifier"): item.respondent_id or "—",
                                _tr("Status"): item.status,
                                _tr("Kind"): _tr("Test") if item.is_test else _tr("Real"),
                            }
                            for item in reversed(recent)
                        ],
                        width='stretch',
                        hide_index=True,
                    )
                self._render_preliminary_assessment_feedback(
                    project.project_id,
                    response_id=recent[-1].response_id,
                )
            with st.expander(_tr("Publication technical details"), expanded=False):
                st.json({key: value for key, value in publication.items() if key != "html"})

    def _render_published_forms(self, project: ProjectGraph, *, compact: bool = False) -> None:
        st.markdown(f"### 📝 {_tr('Published forms and responses')}")
        self._render_form_processing_flash(project.project_id)
        waiting = self.runtime.latest_waiting_execution(project.project_id)
        waiting_publication_id = (
            str(waiting.waiting_details.get("publication_id") or "")
            if waiting is not None
            else ""
        )
        publications = self._latest_form_publications(project.project_id)

        # A WAITING run must always expose the requested form.  Add the exact
        # publication from the paused execution when the normal artifact list
        # has not caught up yet or when the publication is owned elsewhere.
        waiting_item = self._waiting_form_publication(project, waiting)
        if waiting_item is not None:
            waiting_id = str(waiting_item[1].get("publication_id") or "")
            waiting_publication_id = waiting_publication_id or waiting_id
            if not any(str(item[1].get("publication_id") or "") == waiting_id for item in publications):
                publications.insert(0, waiting_item)

        if not publications:
            if waiting is not None:
                st.error(
                    _tr(
                        "The project is waiting for form input, but the publication contract could not be loaded. Run the Form Publisher step again or open execution diagnostics."
                    )
                )
                with st.expander(_tr("Waiting execution diagnostics"), expanded=True):
                    st.json(
                        {
                            "execution_id": waiting.execution_id,
                            "waiting_instance_id": waiting.waiting_instance_id,
                            "waiting_reason": waiting.waiting_reason,
                            "waiting_details": waiting.waiting_details,
                            "waiting_artifact_ids": waiting.waiting_artifact_ids,
                        }
                    )
                    publication_diagnostics = self.state.get("blocks.form_publication_diagnostics", [])
                    if publication_diagnostics:
                        st.code("\n".join(str(item) for item in publication_diagnostics))
            else:
                st.info(
                    _tr(
                        "No published form artifact exists yet. Run the project (or at least the Form Publisher step) and return here."
                    )
                )
            publisher_ids = []
            for instance in project.instances.values():
                definition = self.validator.resolve_definition(instance)
                if definition and definition.implementation == "form_publisher":
                    publisher_ids.append(instance.instance_id)
            if publisher_ids and st.button(
                _tr("Run project to publish the form"),
                key=self._k(f"publish-form-run::{project.project_id}"),
                type="primary",
            ):
                self._run(project, ExecutionMode.ALL)
            return

        st.caption(
            _tr(
                "These are real artifacts produced by Form Publisher blocks in this project. Fill a form below; the response is persisted before downstream processing."
            )
        )
        if waiting_publication_id:
            publications.sort(
                key=lambda item: (
                    0 if str(item[1].get("publication_id") or "") == waiting_publication_id else 1,
                    -int(getattr(item[0], "artifact_version", 1)),
                    str(getattr(item[0], "created_at", "")),
                )
            )
            st.warning(
                _tr(
                    "Execution is paused for input. Complete the required form displayed directly below; submitting it resumes the saved continuation from the collector."
                )
            )

            # Render the blocking form as an ordinary bordered panel, never as
            # a collapsed expander.  It is the next executable action in the
            # workflow and must be visible immediately after the WAITING rerun.
            waiting_match = next(
                (
                    item
                    for item in publications
                    if str(item[1].get("publication_id") or "") == waiting_publication_id
                ),
                waiting_item,
            )
            if waiting_match is not None:
                self._render_published_form(
                    project,
                    waiting_match[0],
                    waiting_match[1],
                    prefix=(
                        f"waiting::{project.project_id}::"
                        f"{getattr(waiting_match[0], 'artifact_id', waiting_publication_id)}"
                    ),
                    expanded=True,
                    inline=True,
                )
                publications = [
                    item
                    for item in publications
                    if str(item[1].get("publication_id") or "") != waiting_publication_id
                ]

        for index, (artifact, publication) in enumerate(publications):
            self._render_published_form(
                project,
                artifact,
                publication,
                prefix=f"published::{project.project_id}::{getattr(artifact, 'artifact_id', index)}",
                expanded=index == 0 and not compact and not bool(waiting_publication_id),
                inline=False,
            )

    def _render_artifact(self, artifact: Any, *, prefix: str) -> None:
        path = self.projects.project_dir(artifact.project_id) / artifact.path
        st.caption(
            _tr("{port} · {artifact_type} · v{version} · {records} records · {fingerprint}").format(
                port=f"`{artifact.output_port}`",
                artifact_type=artifact.artifact_type,
                version=artifact.artifact_version,
                records=artifact.record_count if artifact.record_count is not None else "—",
                fingerprint=f"`{artifact.fingerprint[:12]}`",
            )
        )
        try:
            value = self.codec.load(artifact)
            render_grouping_quality(
                value.data,
                value.metadata,
                artifact.metadata,
                title=True,
            )
            if isinstance(value.data, pd.DataFrame):
                st.dataframe(value.data.head(100), width='stretch')
            elif isinstance(value.data, dict):
                if artifact.artifact_type == "form_publication":
                    schema = value.data.get("schema") if isinstance(value.data.get("schema"), Mapping) else {}
                    st.success(
                        _tr(
                            "Published form: {title}. Open Published forms and responses in the project menu to fill it.",
                            title=str(schema.get("name") or artifact.name or artifact.artifact_id),
                        )
                    )
                    st.json({key: item for key, item in value.data.items() if key != "html"}, expanded=False)
                else:
                    st.json(value.data)
                html_path = value.data.get("html_path")
                if html_path and Path(html_path).is_file():
                    html_file = Path(html_path)
                    html_bytes = html_file.read_bytes()
                    st.components.v1.html(
                        html_bytes.decode("utf-8", errors="replace"),
                        height=720,
                        scrolling=True,
                    )
                    st.download_button(
                        _tr("Download HTML"),
                        html_bytes,
                        file_name=html_file.name,
                        mime="text/html",
                        key=self._k(f"{prefix}-report-html::{artifact.artifact_id}"),
                    )
                if str(artifact.artifact_type).casefold() in {"report", "report_html"}:
                    pdf_path = resolve_report_format_path(
                        value.data,
                        artifact.metadata,
                        project_dir=self.projects.project_dir(artifact.project_id),
                        format_name="pdf",
                    )
                    if pdf_path is not None:
                        st.download_button(
                            _tr("Download PDF"),
                            pdf_path.read_bytes(),
                            file_name=pdf_path.name,
                            mime="application/pdf",
                            key=self._k(f"{prefix}-report-pdf::{artifact.artifact_id}"),
                            width="stretch",
                        )
            elif isinstance(value.data, str):
                if artifact.mime_type == "text/html":
                    st.components.v1.html(value.data, height=720, scrolling=True)
                    st.caption(
                        _tr(
                            "This HTML is a portable static preview. Submit responses through the live in-app form so they reach Response Collector."
                        )
                    )
                else:
                    st.text(value.data[:4000])
            else:
                st.write(value.data)
        except Exception as exc:
            st.warning(f"{_tr('Preview unavailable')}: {exc}")
        if path.is_file():
            st.download_button(
                _tr("Download artifact"),
                path.read_bytes(),
                file_name=path.name,
                mime=artifact.mime_type,
                key=self._k(f"{prefix}-download::{artifact.artifact_id}"),
            )

    def _render_external_inspector(self, project: ProjectGraph, node_id: str) -> None:
        _, source_project_id, public_id = (node_id.split("::", 2) + [""])[:3]
        source = self.projects.get(source_project_id)
        if not source:
            st.error(_tr("Source project is unavailable."))
            return
        public = source.public_outputs.get(public_id)
        st.subheader(f"🔗 {project_display_name(source)}")
        if public:
            st.write(f"**{_tr('Public output')}:** {public.name}")
            st.write(f"**{_tr('Type')}:** `{public.artifact_type}`")
            st.write(f"**{_tr('Artifact')}:** `{public.artifact_id or '—'}`")
            st.write(f"**{_tr('Version')}:** {public.artifact_version or '—'}")
            if st.button(_tr("Open source project"), key=self._k(f"open-source-project::{source_project_id}")):
                source_view = self.projects.get_view(source_project_id) or GraphViewState(project_id=source_project_id)
                self.selection.select(
                    project_id=source_project_id,
                    node_id=public.instance_id,
                    graph_revision=source.graph_revision,
                    view_revision=source_view.view_revision,
                    source="external-open",
                )
                self._rerun()
            if public.artifact_id:
                artifact = self.artifacts.get(source_project_id, public.artifact_id)
                if artifact:
                    self._render_artifact(artifact, prefix="external")

    def _artifact_for_connection(self, project: ProjectGraph, connection: Connection):
        """Resolve the artifact represented by a connection without mutating runtime state."""

        if connection.source_project_id:
            source_project_id = str(connection.source_project_id)
            if connection.version_mode == VersionMode.PINNED and connection.pinned_artifact_id:
                return self.artifacts.get(source_project_id, str(connection.pinned_artifact_id))
            source_project = self.projects.get(source_project_id)
            public = source_project.public_outputs.get(str(connection.source_public_output_id)) if source_project else None
            if public and public.artifact_id:
                return self.artifacts.get(source_project_id, public.artifact_id)
            if public:
                return self.artifacts.latest_for_port(source_project_id, public.instance_id, public.port)
            return None
        if connection.version_mode == VersionMode.PINNED and connection.pinned_artifact_id:
            return self.artifacts.get(project.project_id, str(connection.pinned_artifact_id))
        return self.artifacts.latest_for_port(project.project_id, connection.source_instance_id, connection.source_port)

    def _source_preview_frame_with_error(
        self,
        project: ProjectGraph,
        instance_id: str,
    ) -> tuple[pd.DataFrame | None, str | None]:
        """Load an upstream Data Source with the exact runtime import contract.

        The Data Model editor is available before the first project run.  It must
        therefore be able to inspect a configured source directly.  Earlier
        releases used an ad-hoc ``pd.read_csv`` call here, which ignored the
        saved ``header``, decimal and quote settings and silently returned no
        frame on failure.  Runtime and editor previews now share ``source_io``.
        """

        instance = project.instances.get(instance_id)
        if not instance:
            return None, _tr("Source instance is unavailable.")
        definition = self.validator.resolve_definition(instance)
        if not definition or str(definition.implementation).casefold() != "data_source":
            return None, None
        config = deep_merge(definition.default_config, instance.local_overrides)
        try:
            frame, source = read_configured_source(
                config,
                base_dir=self.paths.base,
                project_dir=self.projects.project_dir(project.project_id),
                limit=500,
            )
            frame.attrs.update(
                ankieterm_source_path=source,
                ankieterm_header=bool(config.get("header", True)),
                ankieterm_separator=str(config.get("separator") or "auto"),
            )
            return frame, None
        except Exception as exc:
            columns = [
                str(column)
                for column in dict(config.get("detected_schema") or {}).get("columns", [])
                if str(column).strip()
            ]
            if columns:
                schema_only = pd.DataFrame(columns=columns)
                schema_only.attrs.update(
                    ankieterm_schema_only=True,
                    ankieterm_source_error=str(exc),
                    ankieterm_header=bool(config.get("header", True)),
                    ankieterm_separator=str(config.get("separator") or "auto"),
                )
                return schema_only, str(exc)
            return None, str(exc)

    @staticmethod
    def _json_comparable(value: Any) -> Any:
        """Return a deterministic JSON-compatible structure for freshness checks."""

        try:
            return json.loads(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str))
        except Exception:
            return value

    def _artifact_matches_instance_configuration(
        self,
        project: ProjectGraph,
        instance: Any,
        definition: BlockDefinition | None,
        artifact: Any,
    ) -> bool:
        """Check whether an artifact represents current config and upstream inputs.

        The runtime owns the canonical freshness rule.  Reusing it here keeps
        the editor preview and the dependency planner in agreement: an artifact
        generated with an older mapping, definition version or input artifact is
        never preferred merely because the instance still says READY.
        """

        if artifact is None or definition is None or instance is None:
            return False
        try:
            return bool(
                self.runtime._artifact_matches_current_instance(  # noqa: SLF001 - shared internal contract
                    project,
                    instance,
                    artifact,
                )
            )
        except Exception:
            return False

    @staticmethod
    def _frame_from_loaded_artifact(loaded: Any, artifact: Any | None = None) -> pd.DataFrame | None:
        data = getattr(loaded, "data", None)
        if isinstance(data, pd.DataFrame):
            frame = data.copy()
        elif isinstance(data, list):
            frame = pd.DataFrame(data)
        elif isinstance(data, dict):
            try:
                frame = pd.DataFrame(data)
            except Exception:
                return None
        else:
            return None
        metadata = dict(getattr(loaded, "metadata", {}) or {})
        if artifact is not None:
            metadata = {**dict(getattr(artifact, "metadata", {}) or {}), **metadata}
        if isinstance(metadata.get("applied_mapping"), Mapping):
            frame.attrs["ankieterm_column_mapping"] = dict(metadata["applied_mapping"])
        elif isinstance(metadata.get("mapping"), Mapping):
            frame.attrs["ankieterm_column_mapping"] = dict(metadata["mapping"])
        if isinstance(metadata.get("mappings"), Mapping):
            frame.attrs["ankieterm_value_mappings"] = deepcopy(dict(metadata["mappings"]))
        if artifact is not None:
            frame.attrs.update(
                ankieterm_artifact_id=str(getattr(artifact, "artifact_id", "") or ""),
                ankieterm_artifact_type=str(getattr(artifact, "artifact_type", "") or "dataset"),
                ankieterm_output_port=str(getattr(artifact, "output_port", "") or ""),
                ankieterm_source_port=str(getattr(artifact, "output_port", "") or ""),
            )
        group_column = str(
            metadata.get("group_column")
            or dict(metadata.get("statistics") or {}).get("group_column")
            or ""
        ).strip()
        if group_column:
            frame.attrs["ankieterm_group_column"] = group_column
        frame.attrs["ankieterm_artifact_metadata"] = metadata
        return frame

    def _configured_pipeline_preview_with_error(
        self,
        project: ProjectGraph,
        instance_id: str,
        output_port: str | None = None,
        *,
        memo: dict[tuple[str, str], tuple[pd.DataFrame | None, str | None]] | None = None,
        stack: set[str] | None = None,
    ) -> tuple[pd.DataFrame | None, str | None]:
        """Materialise a bounded in-memory preview through saved upstream configs.

        This is intentionally not a second runtime.  It invokes the same native,
        side-effect-free executors used by project execution, but only for a
        conservative set of dataset transformations and on at most 500 rows.
        It exists so a freshly saved Column Mapping immediately feeds renamed
        columns to Value Mapping without forcing the user to visit Run project.
        """

        memo = memo if memo is not None else {}
        key = (str(instance_id), str(output_port or ""))
        if key in memo:
            frame, error = memo[key]
            return (frame.copy() if isinstance(frame, pd.DataFrame) else None, error)
        stack = set(stack or set())
        if instance_id in stack:
            result = (None, _tr("A cycle was detected while preparing the editor preview."))
            memo[key] = result
            return result
        stack.add(instance_id)

        instance = project.instances.get(instance_id)
        if instance is None:
            result = (None, _tr("Source instance is unavailable."))
            memo[key] = result
            return result
        definition = self.validator.resolve_definition(instance)
        if definition is None:
            result = (None, _tr("The reusable definition cannot be resolved."))
            memo[key] = result
            return result
        implementation = str(definition.implementation or "").casefold()
        if implementation == "data_source":
            result = self._source_preview_frame_with_error(project, instance_id)
            memo[key] = result
            frame, error = result
            return (frame.copy() if isinstance(frame, pd.DataFrame) else None, error)

        safe_implementations = {
            "data_model",
            "column_mapping",
            "value_mapping",
            "transform",
            "filter",
            "aggregation",
            "join",
            "passthrough",
        }
        if implementation not in safe_implementations:
            artifact = (
                self.artifacts.latest_for_port(project.project_id, instance_id, output_port)
                if output_port
                else next(
                    (
                        self.artifacts.latest_for_port(project.project_id, instance_id, port.name)
                        for port in definition.output_ports
                        if port.artifact_type == "dataset"
                    ),
                    None,
                )
            )
            if artifact is not None:
                try:
                    frame = self._frame_from_loaded_artifact(self.codec.load(artifact), artifact)
                    result = (frame, None) if frame is not None else (None, _tr("Artifact is not tabular."))
                except Exception as exc:
                    result = (None, str(exc))
            else:
                result = (None, _tr("No current dataset preview is available for this upstream block."))
            memo[key] = result
            return result

        inputs: dict[str, list[ArtifactValue]] = {}
        incoming = sorted(
            [item for item in project.connections if item.target_instance_id == instance_id],
            key=lambda item: (item.target_port, item.created_at, item.connection_id),
        )
        errors: list[str] = []
        for connection in incoming:
            if connection.source_project_id:
                artifact = self._artifact_for_connection(project, connection)
                if artifact is None:
                    errors.append(_tr("A cross-project input artifact is unavailable."))
                    continue
                try:
                    source_frame = self._frame_from_loaded_artifact(self.codec.load(artifact), artifact)
                    source_error = None
                except Exception as exc:
                    source_frame, source_error = None, str(exc)
            else:
                source_frame, source_error = self._configured_pipeline_preview_with_error(
                    project,
                    connection.source_instance_id,
                    connection.source_port,
                    memo=memo,
                    stack=stack,
                )
            if source_error:
                errors.append(source_error)
            if not isinstance(source_frame, pd.DataFrame):
                continue
            source_frame = source_frame.head(500).copy()
            source_instance = project.instances.get(connection.source_instance_id)
            source_name = instance_display_name(project, source_instance) if source_instance else connection.source_instance_id
            value = ArtifactValue(
                "dataset",
                source_frame,
                source_name,
                "text/csv",
                ".csv",
                {
                    "connection_source_id": connection.source_instance_id,
                    "connection_source_name": source_name,
                    "connection_source_instance_id": connection.source_instance_id,
                    "connection_source_port": connection.source_port,
                    "connection_target_port": connection.target_port,
                    "connection_label": f"{connection.target_port} ← {source_name}.{connection.source_port}",
                },
            )
            inputs.setdefault(connection.target_port, []).append(value)

        if not inputs:
            result = (None, " | ".join(dict.fromkeys(errors)) or _tr("No compatible upstream dataset could be previewed."))
            memo[key] = result
            return result

        config = deep_merge(definition.default_config, instance.local_overrides)
        execution = ProjectExecution(
            project_id=project.project_id,
            project_revision=project.graph_revision,
            mode=ExecutionMode.SINGLE_NODE,
            requested_from_instance_id=instance_id,
        )
        context = ExecutionContext(
            project=project,
            instance=instance,
            definition=definition,
            config=config,
            inputs=inputs,
            input_artifacts={port: [] for port in inputs},
            execution=execution,
            project_dir=self.projects.project_dir(project.project_id),
            base_dir=self.paths.base,
            exporter=self.exporter,
            artifact_repository=self.artifacts,
        )
        try:
            outputs = self.runtime.registry.execute(context)
            requested = outputs.get(str(output_port or "")) if output_port else None
            candidates = [requested] if requested is not None else list(outputs.values())
            frame = next(
                (
                    item.data.copy()
                    for item in candidates
                    if item is not None and isinstance(item.data, pd.DataFrame)
                ),
                None,
            )
            if isinstance(frame, pd.DataFrame):
                frame = frame.head(500).copy()
                result = (frame, None)
            else:
                result = (None, _tr("The selected output does not contain a dataset preview."))
        except Exception as exc:
            result = (None, str(exc))
        memo[key] = result
        frame, error = result
        return (frame.copy() if isinstance(frame, pd.DataFrame) else None, error)

    def _source_preview_frame(self, project: ProjectGraph, instance_id: str) -> pd.DataFrame | None:
        frame, _error = self._source_preview_frame_with_error(project, instance_id)
        return frame

    def _source_instance_is_configured(self, instance: Any, definition: Any) -> bool:
        """Return false for an empty data-source template.

        A generic reusable Data Source remains visible in the library, but it
        must not be offered as an execution input until a file, URL or inline
        records have actually been configured on the definition/instance.
        """

        if definition is None or str(definition.implementation).casefold() != "data_source":
            return True
        config = deep_merge(definition.default_config, getattr(instance, "local_overrides", {}) or {})
        return source_config_available(config, base_path=self.paths.base)

    @staticmethod
    def _annotate_editor_frame(
        frame: pd.DataFrame,
        *,
        label: str,
        source_id: str,
        kind: str,
        input_port: str,
        reference: str = "",
        source_port: str = "",
        artifact_type: str = "",
        artifact_id: str = "",
    ) -> pd.DataFrame:
        output = frame.copy()
        output.attrs.update(
            ankieterm_source_label=label,
            ankieterm_source_id=source_id,
            ankieterm_source_kind=kind,
            ankieterm_source_reference=reference,
            ankieterm_input_port=input_port,
            ankieterm_source_port=source_port,
        )
        if artifact_type:
            output.attrs["ankieterm_artifact_type"] = artifact_type
        if artifact_id:
            output.attrs["ankieterm_artifact_id"] = artifact_id
        return output

    def _compatible_dataset_connections(
        self,
        project: ProjectGraph,
        target_instance_id: str,
    ) -> list[tuple[str, str, str, str, str]]:
        """Return compatible project-local source/output → target/input choices."""

        target_instance = project.instances.get(target_instance_id)
        target_definition = self.validator.resolve_definition(target_instance) if target_instance else None
        if target_definition is None:
            return []
        existing = {(item.target_port, item.source_instance_id, item.source_port) for item in project.connections if item.target_instance_id == target_instance_id}
        bound_single = {
            item.target_port
            for item in project.connections
            if item.target_instance_id == target_instance_id
            and (target_definition.input_port(item.target_port) and not target_definition.input_port(item.target_port).multiple)
        }
        choices: list[tuple[str, str, str, str, str]] = []
        for target_port in target_definition.input_ports:
            if target_port.name in bound_single:
                continue
            for source_instance in project.instances.values():
                if source_instance.instance_id == target_instance_id:
                    continue
                source_definition = self.validator.resolve_definition(source_instance)
                if source_definition is None:
                    continue
                if not self._source_instance_is_configured(source_instance, source_definition):
                    continue
                for source_port in source_definition.output_ports:
                    if not artifact_type_compatible(source_port.artifact_type, target_port.accepted_types()):
                        continue
                    key = (target_port.name, source_instance.instance_id, source_port.name)
                    if key in existing:
                        continue
                    probe = Connection(
                        source_instance_id=source_instance.instance_id,
                        source_port=source_port.name,
                        target_instance_id=target_instance_id,
                        target_port=target_port.name,
                        version_mode=VersionMode.LATEST,
                    )
                    if self.validator.validate_connection(project, probe):
                        continue
                    choices.append(
                        (
                            source_instance.instance_id,
                            source_port.name,
                            target_port.name,
                            instance_display_name(project, source_instance),
                            source_port.artifact_type,
                        )
                    )
        return choices

    @staticmethod
    def _binding_option_id(connection: Connection | None) -> str:
        if connection is None:
            return "__none__"
        if connection.source_project_id:
            return (
                f"external::{connection.source_project_id}::"
                f"{connection.source_public_output_id or connection.source_port}"
            )
        return f"local::{connection.source_instance_id}::{connection.source_port}"

    def _replacement_connection_is_valid(self, project: ProjectGraph, connection: Connection) -> bool:
        """Check a proposed single-input replacement without the old binding."""

        candidate = project.model_copy(deep=True)
        candidate.connections = [
            item
            for item in candidate.connections
            if not (
                item.target_instance_id == connection.target_instance_id
                and item.target_port == connection.target_port
            )
        ]
        return not any(
            issue.severity == "ERROR"
            for issue in self.validator.validate_connection(candidate, connection)
        )

    def _dataset_binding_options(
        self,
        project: ProjectGraph,
        target_instance_id: str,
        target_port: str,
    ) -> tuple[list[str], dict[str, str], dict[str, dict[str, Any]]]:
        """Build visible, already validated dataset choices for one input port."""

        options = ["__none__"]
        labels = {"__none__": _tr("No dataset connected")}
        payloads: dict[str, dict[str, Any]] = {"__none__": {"kind": "none"}}

        target_instance = project.instances[target_instance_id]
        target_definition = self.validator.resolve_definition(target_instance)
        port_spec = target_definition.input_port(target_port) if target_definition else None
        if port_spec is None:
            return options, labels, payloads

        for source_instance in project.instances.values():
            if source_instance.instance_id == target_instance_id or source_instance.disabled:
                continue
            source_definition = self.validator.resolve_definition(source_instance)
            if source_definition is None:
                continue
            if not self._source_instance_is_configured(source_instance, source_definition):
                continue
            for source_port in source_definition.output_ports:
                if not artifact_type_compatible(source_port.artifact_type, port_spec.accepted_types()):
                    continue
                connection = Connection(
                    source_instance_id=source_instance.instance_id,
                    source_port=source_port.name,
                    target_instance_id=target_instance_id,
                    target_port=target_port,
                    version_mode=VersionMode.LATEST,
                )
                if not self._replacement_connection_is_valid(project, connection):
                    continue
                option_id = self._binding_option_id(connection)
                options.append(option_id)
                labels[option_id] = (
                    f"{_tr('This project')}: {instance_display_name(project, source_instance)} · "
                    f"{source_port.name}:{source_port.artifact_type} · {source_instance.status}"
                )
                payloads[option_id] = {"kind": "connection", "connection": connection}

        for source_project in self.projects.list_projects(include_archived=False):
            if source_project.project_id == project.project_id:
                continue
            for public in source_project.public_outputs.values():
                if not artifact_type_compatible(public.artifact_type, port_spec.accepted_types()):
                    continue
                connection = Connection(
                    source_instance_id=f"external_{source_project.project_id}",
                    source_port=public.port,
                    target_instance_id=target_instance_id,
                    target_port=target_port,
                    source_project_id=source_project.project_id,
                    source_public_output_id=public.output_id,
                    version_mode=VersionMode.LATEST,
                )
                if not self._replacement_connection_is_valid(project, connection):
                    continue
                option_id = self._binding_option_id(connection)
                options.append(option_id)
                labels[option_id] = (
                    f"{_tr('Public output')}: {project_display_name(source_project)} · "
                    f"{public.name}:{public.artifact_type} · {public.version_mode}"
                )
                payloads[option_id] = {"kind": "connection", "connection": connection}

        existing_definition_ids = {item.definition_id for item in project.instances.values()}
        for current in self.library.list_definitions(
            category="data_sources",
            include_archived=False,
            include_drafts=False,
        ):
            if current.definition_id in existing_definition_ids:
                continue
            latest_version = self.library.latest_published_version(current.definition_id)
            if latest_version is None:
                continue
            definition = self.library.get(current.definition_id, version=latest_version)
            if definition is None:
                continue
            if not source_config_available(dict(definition.default_config or {}), base_path=self.paths.base):
                continue
            source_port = next(
                (
                    item
                    for item in definition.output_ports
                    if artifact_type_compatible(item.artifact_type, port_spec.accepted_types())
                ),
                None,
            )
            if source_port is None:
                continue
            option_id = f"library::{definition.definition_id}::{definition.version}::{source_port.name}"
            config = dict(definition.default_config or {})
            reference = config.get("original_filename") or config.get("path") or config.get("url") or "—"
            options.append(option_id)
            labels[option_id] = (
                f"{_tr('Block library')}: {definition_display_name(definition)} · v{definition.version} · {reference}"
            )
            payloads[option_id] = {
                "kind": "library",
                "definition": definition,
                "source_port": source_port.name,
            }

        return options, labels, payloads

    def _input_connection_source_options(
        self,
        project: ProjectGraph,
        target_instance_id: str,
        target_port_name: str,
        *,
        include_unconfigured: bool = True,
    ) -> tuple[list[str], dict[str, str], dict[str, Connection]]:
        """Return compatible, cycle-free outputs for one concrete input port.

        The same helper powers the per-block **Ports and connections** editor
        and the richer Report input manager.  Unconfigured upstream blocks are
        shown by default because a user must be able to design the graph before
        every source has been executed; their readiness is displayed in the
        option label and checked again by runtime preflight.
        """

        target_instance = project.instances.get(target_instance_id)
        target_definition = self.validator.resolve_definition(target_instance) if target_instance else None
        target_port = target_definition.input_port(target_port_name) if target_definition else None
        if target_port is None:
            return [], {}, {}

        existing = {
            (
                str(item.source_project_id or ""),
                str(item.source_instance_id),
                str(item.source_port),
                str(item.target_port),
            )
            for item in project.connections
            if item.target_instance_id == target_instance_id
        }
        options: list[str] = []
        labels: dict[str, str] = {}
        payloads: dict[str, Connection] = {}

        for source_instance in project.instances.values():
            if source_instance.instance_id == target_instance_id or source_instance.disabled:
                continue
            source_definition = self.validator.resolve_definition(source_instance)
            if source_definition is None:
                continue
            source_configured = self._source_instance_is_configured(source_instance, source_definition)
            if not source_configured and not include_unconfigured:
                continue
            for source_port in source_definition.output_ports:
                if not artifact_type_compatible(source_port.artifact_type, target_port.accepted_types()):
                    continue
                signature = ("", source_instance.instance_id, source_port.name, target_port_name)
                if signature in existing:
                    continue
                connection = Connection(
                    source_instance_id=source_instance.instance_id,
                    source_port=source_port.name,
                    target_instance_id=target_instance_id,
                    target_port=target_port_name,
                    version_mode=VersionMode.LATEST,
                )
                valid = (
                    self._replacement_connection_is_valid(project, connection)
                    if not target_port.multiple
                    else not any(
                        issue.severity == "ERROR"
                        for issue in self.validator.validate_connection(project, connection)
                    )
                )
                if not valid:
                    continue
                option_id = f"local::{source_instance.instance_id}::{source_port.name}"
                options.append(option_id)
                readiness = (
                    ""
                    if source_configured
                    else f" · ⚠ {_tr('requires configuration before execution')}"
                )
                labels[option_id] = (
                    f"{_tr('This project')}: {instance_display_name(project, source_instance)} · "
                    f"{source_port.name}:{source_port.artifact_type} · {source_instance.status}{readiness}"
                )
                payloads[option_id] = connection

        for source_project in self.projects.list_projects(include_archived=False):
            if source_project.project_id == project.project_id:
                continue
            for public in source_project.public_outputs.values():
                if not artifact_type_compatible(public.artifact_type, target_port.accepted_types()):
                    continue
                signature = (
                    str(source_project.project_id),
                    f"external_{source_project.project_id}",
                    str(public.port),
                    target_port_name,
                )
                if signature in existing:
                    continue
                connection = Connection(
                    source_instance_id=f"external_{source_project.project_id}",
                    source_port=public.port,
                    target_instance_id=target_instance_id,
                    target_port=target_port_name,
                    source_project_id=source_project.project_id,
                    source_public_output_id=public.output_id,
                    version_mode=VersionMode.LATEST,
                )
                valid = (
                    self._replacement_connection_is_valid(project, connection)
                    if not target_port.multiple
                    else not any(
                        issue.severity == "ERROR"
                        for issue in self.validator.validate_connection(project, connection)
                    )
                )
                if not valid:
                    continue
                option_id = f"external::{source_project.project_id}::{public.output_id}"
                options.append(option_id)
                labels[option_id] = (
                    f"{_tr('Public output')}: {project_display_name(source_project)} · "
                    f"{public.name}:{public.artifact_type}"
                )
                payloads[option_id] = connection

        return options, labels, payloads

    def _report_input_source_options(
        self,
        project: ProjectGraph,
        target_instance_id: str,
        target_port_name: str,
        *,
        include_unconfigured: bool = True,
    ) -> tuple[list[str], dict[str, str], dict[str, Connection]]:
        """Named wrapper retained for the dedicated Report input manager."""

        return self._input_connection_source_options(
            project,
            target_instance_id,
            target_port_name,
            include_unconfigured=include_unconfigured,
        )

    def _report_connection_source_label(self, project: ProjectGraph, connection: Connection) -> str:
        if connection.source_project_id:
            source_project = self.projects.get(str(connection.source_project_id))
            return (
                f"{project_display_name(source_project) if source_project else connection.source_project_id}"
                f".{connection.source_port}"
            )
        source_instance = project.instances.get(connection.source_instance_id)
        return (
            f"{instance_display_name(project, source_instance) if source_instance else connection.source_instance_id}"
            f".{connection.source_port}"
        )

    def _render_report_port_binding(
        self,
        project: ProjectGraph,
        target_instance_id: str,
        *,
        port_name: str,
        title: str,
        description: str,
        required: bool,
    ) -> None:
        current = [
            item
            for item in project.connections
            if item.target_instance_id == target_instance_id and item.target_port == port_name
        ]
        st.markdown(f"##### {title} · {len(current)}")
        st.caption(description)

        if current:
            st.markdown(f"**{_tr('Currently connected')}**")
            for index, connection in enumerate(current, start=1):
                row_label, row_action = st.columns([5, 1], vertical_alignment="center")
                row_label.write(
                    f"{index}. **{self._report_connection_source_label(project, connection)}** "
                    f"→ `{port_name}` · {connection.version_mode}"
                )
                if row_action.button(
                    _tr("Remove"),
                    key=self._k(
                        f"report-input-remove::{project.project_id}::{target_instance_id}::{connection.connection_id}"
                    ),
                    width='stretch',
                    disabled=self.read_only,
                ):
                    self.editor.disconnect(project.project_id, connection.connection_id)
                    self._rerun()
        elif required:
            st.warning(
                _tr(
                    "This required report input has no connection yet. Choose a compatible output below."
                )
            )
        else:
            st.info(_tr("No input of this optional type is connected yet."))

        options, labels, payloads = self._report_input_source_options(
            project,
            target_instance_id,
            port_name,
        )
        if not options:
            st.caption(
                _tr(
                    "No additional compatible output is available. Add or configure an upstream block that publishes the required artifact type."
                )
            )
            return

        target_instance = project.instances.get(target_instance_id)
        target_definition = self.validator.resolve_definition(target_instance) if target_instance else None
        target_port = target_definition.input_port(port_name) if target_definition else None
        choice_key = self._k(
            f"report-input-choice::{project.project_id}::{target_instance_id}::{port_name}::r{project.graph_revision}"
        )
        if target_port and target_port.multiple:
            self._connection_widget_values(choice_key, options)
            choices = st.multiselect(
                _tr("Compatible outputs to connect"),
                options,
                format_func=lambda value: labels.get(value, value),
                key=choice_key,
                help=_tr(
                    "This report input accepts several artifacts. Select every compatible output that should be added."
                ),
            )
            action_label = _tr("Connect selected outputs")
        else:
            placeholder = "__choose__"
            selector_options = [placeholder, *options]
            self._connection_widget_value(choice_key, selector_options, placeholder)
            choice = st.selectbox(
                _tr("Compatible output to connect"),
                selector_options,
                format_func=lambda value: (
                    _tr("Choose an output") if value == placeholder else labels.get(value, value)
                ),
                key=choice_key,
            )
            choices = [] if choice == placeholder else [choice]
            action_label = _tr("Connect selected output")
        if st.button(
            action_label,
            key=self._k(
                f"report-input-connect::{project.project_id}::{target_instance_id}::{port_name}"
            ),
            type="primary",
            disabled=self.read_only,
            width='stretch',
        ):
            if not choices:
                st.warning(_tr("Choose at least one upstream output before connecting this input."))
            else:
                try:
                    connections = [payloads[value] for value in choices]
                    if target_port and target_port.multiple:
                        self.editor.bind_inputs(project.project_id, connections)
                    else:
                        self.editor.bind_input(project.project_id, connections[0])
                    self._rerun()
                except Exception as exc:
                    st.error(str(exc))

    def _render_guided_report_setup(
        self,
        project: ProjectGraph,
        target_instance_id: str,
        *,
        report_type: str,
    ) -> None:
        """Show one visible, guided path from project outputs to a runnable Report.

        The detailed port editor remains available below, but ordinary users
        should not have to understand graph contracts before producing their
        first report.  This assistant reads the same canonical ProjectGraph,
        proposes only validator-approved connections and applies the selected
        set atomically.
        """

        try:
            plan = build_report_setup_plan(
                project,
                target_instance_id,
                self.validator,
                report_type=report_type,
            )
        except Exception as exc:
            st.warning(_tr("The guided report setup is unavailable: {error}", error=exc))
            return

        st.markdown(f"### 🧭 {_tr('Guided report setup')}")
        st.caption(
            _tr(
                "Complete these four steps in order. Every connection created here is a normal typed ProjectGraph edge and is also visible in Ports and connections."
            )
        )
        try:
            from ankieterm_blocks.report_design import report_type_catalog

            report_type_label = next(
                (
                    str(item.get("name") or report_type)
                    for item in report_type_catalog()
                    if str(item.get("key") or "") == str(report_type or "general")
                ),
                str(report_type or "general"),
            )
        except Exception:
            report_type_label = str(report_type or "general")

        status_by_port = {item.port_name: item for item in plan.statuses}
        datasets = status_by_port.get("datasets")
        charts = status_by_port.get("charts")
        models = status_by_port.get("models")
        completed = 1
        completed += int(bool(datasets and datasets.connected_count))
        completed += int(bool(charts and charts.connected_count))
        completed += int(plan.ready_to_run)
        st.progress(min(1.0, completed / 4.0), text=_tr("Report setup progress: {completed}/4", completed=completed))
        cards = st.columns(4)
        cards[0].metric(_tr("1. Report type"), _tr(report_type_label))
        cards[1].metric(
            _tr("2. Datasets"),
            int(datasets.connected_count if datasets else 0),
            delta=_tr("required") if datasets and datasets.required else None,
        )
        cards[2].metric(
            _tr("3. Charts"),
            int(charts.connected_count if charts else 0),
            delta=_tr("recommended"),
        )
        cards[3].metric(
            _tr("4. Ready to run"),
            _tr("YES") if plan.ready_to_run else _tr("NO"),
        )

        status_rows = []
        for item in plan.statuses:
            state = _tr("Connected") if item.connected_count else (
                _tr("Missing — required") if item.required else _tr("Not connected — optional")
            )
            status_rows.append(
                {
                    _tr("Report input"): item.port_name,
                    _tr("State"): state,
                    _tr("Connected outputs"): item.connected_count,
                    _tr("Why it matters"): _tr(item.explanation),
                }
            )
        st.dataframe(status_rows, width='stretch', hide_index=True)

        if plan.ready_to_run:
            st.success(
                _tr(
                    "The required dataset input is connected. Configure the report text and style below, save parameters, then run the Report with prerequisites."
                )
            )
        else:
            st.warning(
                _tr(
                    "The Report is not ready yet. Connect at least one dataset output. The recommended connections below are safe suggestions, not hidden automatic changes."
                )
            )

        if plan.suggestions:
            with st.expander(
                f"✨ {_tr('Recommended connections')} ({len(plan.suggestions)})",
                expanded=not plan.ready_to_run,
            ):
                selected_connections: list[Connection] = []
                for index, suggestion in enumerate(plan.suggestions):
                    default_selected = suggestion.port_name in {"datasets", "charts", "models", "forms"}
                    selected = st.checkbox(
                        _tr("{source} → Report.{port}", source=suggestion.source_label, port=suggestion.port_name),
                        value=default_selected,
                        key=self._k(
                            f"guided-report-suggestion::{project.project_id}::{target_instance_id}::{index}::r{project.graph_revision}"
                        ),
                        help=_tr(suggestion.reason),
                    )
                    if selected:
                        selected_connections.append(suggestion.connection)
                if st.button(
                    _tr("Connect selected recommended inputs"),
                    key=self._k(
                        f"guided-report-connect::{project.project_id}::{target_instance_id}::r{project.graph_revision}"
                    ),
                    type="primary",
                    disabled=not selected_connections,
                    width='stretch',
                ):
                    try:
                        self.editor.connect_many(project.project_id, selected_connections)
                        self.state.set(
                            f"blocks.project_notice::{project.project_id}",
                            {
                                "kind": "success",
                                "message": _tr(
                                    "The selected Report inputs were connected. Review the connection summary below."
                                ),
                            },
                        )
                        self._rerun()
                    except Exception as exc:
                        st.error(str(exc))
        else:
            st.caption(
                _tr(
                    "No new safe suggestion is available. Use the detailed input selectors below or add/configure an upstream Data, Grouping, Matching or Chart block."
                )
            )

        chart_connected = bool(charts and charts.connected_count)
        if not chart_connected:
            dataset_candidates = [
                suggestion
                for suggestion in plan.suggestions
                if suggestion.port_name == "datasets" and not suggestion.connection.source_project_id
            ]
            if not dataset_candidates:
                for connection in project.connections:
                    if (
                        connection.target_instance_id == target_instance_id
                        and connection.target_port == "datasets"
                        and not connection.source_project_id
                    ):
                        dataset_candidates.append(
                            SimpleNamespace(
                                source_label=self._report_connection_source_label(project, connection),
                                connection=connection,
                            )
                        )
            if dataset_candidates:
                st.markdown(f"#### 📊 {_tr('Create the missing Chart automatically')}")
                st.caption(
                    _tr(
                        "Choose a dataset output. Ankieterm will create a normal reusable Chart block and add both connections: dataset → Chart and Chart → Report."
                    )
                )
                option_ids = list(range(len(dataset_candidates)))
                selected_index = st.selectbox(
                    _tr("Dataset used by the new Chart"),
                    option_ids,
                    format_func=lambda index: dataset_candidates[index].source_label,
                    key=self._k(
                        f"guided-report-chart-source::{project.project_id}::{target_instance_id}::r{project.graph_revision}"
                    ),
                )
                if st.button(
                    _tr("Create Chart and connect it to the Report"),
                    key=self._k(
                        f"guided-report-create-chart::{project.project_id}::{target_instance_id}::r{project.graph_revision}"
                    ),
                    width='stretch',
                ):
                    try:
                        source = dataset_candidates[int(selected_index)].connection
                        saved, _definition, chart_instance_id = self.editor.create_chart_for_report(
                            project.project_id,
                            report_instance_id=target_instance_id,
                            dataset_source_instance_id=source.source_instance_id,
                            dataset_source_port=source.source_port,
                            name=_tr("Chart dashboard for report"),
                        )
                        view = self.projects.get_view(saved.project_id) or GraphViewState(project_id=saved.project_id)
                        saved_view = self._save_structural_view_and_select(
                            saved,
                            view,
                            node_id=chart_instance_id,
                            source="guided-report-create-chart",
                        )
                        self.state.set(f"blocks.project_structure_action::{saved.project_id}", "edit")
                        self._rerun()
                    except Exception as exc:
                        st.error(str(exc))

        st.code(
            "Grouping.grouped_dataset ──> Report.datasets\n"
            "Grouping.model ───────────> Report.models\n"
            "Chart.chart ──────────────> Report.charts",
            language=None,
        )
        st.caption(
            _tr(
                "Advanced or unusual wiring remains available in Report inputs and Ports and connections below."
            )
        )

    def _render_report_input_manager(
        self,
        project: ProjectGraph,
        target_instance_id: str,
    ) -> None:
        """Render the detailed, fully editable Report input manager.

        The ordinary user first sees ``_render_guided_report_setup``.  This
        method is the single advanced fallback: it shows the current bindings
        and lets the user add or remove typed datasets, charts, models, forms
        and text artifacts.  It intentionally does not repeat another
        recommendation wizard.
        """

        target_instance = project.instances.get(target_instance_id)
        target_definition = self.validator.resolve_definition(target_instance) if target_instance else None
        if target_definition is None or target_definition.implementation != "report":
            return

        connections = [
            item for item in project.connections if item.target_instance_id == target_instance_id
        ]
        count_by_port = {
            port.name: sum(1 for item in connections if item.target_port == port.name)
            for port in target_definition.input_ports
        }
        dataset_count = int(count_by_port.get("datasets", 0))
        chart_count = int(count_by_port.get("charts", 0))
        model_count = int(count_by_port.get("models", 0))

        st.markdown(f"#### 🔧 {_tr('Detailed report inputs')}")
        st.caption(
            _tr(
                "The guided assistant above is the fastest route. Open the detailed editor below when you want to choose additional datasets, several chart dashboards, a model, a form or prepared text manually."
            )
        )
        summary_columns = st.columns(4)
        summary_columns[0].metric(_tr("Datasets"), dataset_count)
        summary_columns[1].metric(_tr("Charts"), chart_count)
        summary_columns[2].metric(_tr("Models"), model_count)
        summary_columns[3].metric(
            _tr("Ready"),
            _tr("YES") if dataset_count else _tr("NO"),
        )
        if dataset_count:
            st.success(
                _tr(
                    "The required dataset input is connected. Charts and models remain optional, but they make analytical reports much richer."
                )
            )
        else:
            st.warning(
                _tr(
                    "At least one dataset must be connected before the Report can run. Use the guided recommendations above or open the detailed Datasets tab below."
                )
            )

        with st.expander(
            _tr("Detailed Report inputs and manual connections"),
            expanded=not dataset_count,
        ):
            st.code(
                "Grouping.grouped_dataset ──dataset──> Report.datasets\n"
                "Chart.chart ─────────────chart────> Report.charts\n"
                "Grouping.model ──────────model────> Report.models",
                language=None,
            )
            st.caption(
                _tr(
                    "Every action below creates or removes a normal typed edge in the same ProjectGraph shown on the canvas and in the project tree."
                )
            )

            dataset_tab, chart_tab, other_tab = st.tabs(
                [
                    f"🗃️ {_tr('Datasets')} ({dataset_count})",
                    f"📊 {_tr('Charts')} ({chart_count})",
                    f"🧩 {_tr('Other inputs')} ({sum(count_by_port.get(name, 0) for name in ('forms', 'models', 'texts'))})",
                ]
            )
            with dataset_tab:
                self._render_report_port_binding(
                    project,
                    target_instance_id,
                    port_name="datasets",
                    title=f"🗃️ {_tr('Datasets used by the report')}",
                    description=_tr(
                        "Connect one or more dataset outputs, for example Data Transformation.dataset, Grouping.grouped_dataset or Matching.matching."
                    ),
                    required=True,
                )
            with chart_tab:
                create_col, explanation_col = st.columns([1.35, 2])
                if create_col.button(
                    _tr("Create and connect a new Chart block"),
                    key=self._k(
                        f"report-create-chart::{project.project_id}::{target_instance_id}::r{project.graph_revision}"
                    ),
                    width='stretch',
                    disabled=self.read_only,
                ):
                    try:
                        saved, _definition, added_id = self.editor.create_definition_and_add_instance(
                            project.project_id,
                            implementation="chart",
                            name=_tr("New chart for report"),
                            selected_instance_id=target_instance_id,
                            direction="before",
                            source_port="chart",
                            target_port="charts",
                        )
                        view = self.projects.get_view(saved.project_id) or GraphViewState(project_id=saved.project_id)
                        saved_view = self._save_structural_view_and_select(
                            saved,
                            view,
                            node_id=added_id,
                            source="report-create-chart",
                        )
                        self.state.set(f"blocks.project_structure_action::{saved.project_id}", "edit")
                        self.state.set(
                            f"blocks.project_notice::{saved.project_id}",
                            {
                                "kind": "success",
                                "message": _tr(
                                    "A Chart block was created and connected to the report. Connect a dataset to the new chart and configure its visualisations."
                                ),
                            },
                        )
                        self._rerun()
                    except Exception as exc:
                        st.error(str(exc))
                explanation_col.caption(
                    _tr(
                        "A Chart block needs its own dataset input. Its chart output is then connected to Report.charts."
                    )
                )
                self._render_report_port_binding(
                    project,
                    target_instance_id,
                    port_name="charts",
                    title=f"📊 {_tr('Chart artifacts used by the report')}",
                    description=_tr(
                        "Connect one or more Chart.chart outputs. The report will embed the complete multi-chart artifact produced by each connected Chart block."
                    ),
                    required=False,
                )
            with other_tab:
                for port_name, title, description in (
                    (
                        "models",
                        f"🧠 {_tr('Models')}",
                        _tr("Optional grouping or analytical model metadata used in methodology and interpretation."),
                    ),
                    (
                        "forms",
                        f"📝 {_tr('Forms')}",
                        _tr("Optional published form metadata used to document data collection."),
                    ),
                    (
                        "texts",
                        f"📄 {_tr('Texts')}",
                        _tr("Optional text artifacts, assessments or prepared narrative blocks."),
                    ),
                ):
                    self._render_report_port_binding(
                        project,
                        target_instance_id,
                        port_name=port_name,
                        title=title,
                        description=description,
                        required=False,
                    )


    def _compatible_source_options_for_input(
        self,
        project: ProjectGraph,
        target_instance_id: str,
        target_port_name: str,
    ) -> tuple[list[str], dict[str, str], dict[str, Connection]]:
        """Generic alias for the typed source chooser used by report and block editors."""

        return self._report_input_source_options(
            project,
            target_instance_id,
            target_port_name,
        )

    def _compatible_target_options_for_output(
        self,
        project: ProjectGraph,
        source_instance_id: str,
        source_port_name: str,
    ) -> tuple[list[str], dict[str, str], dict[str, tuple[Connection, bool]]]:
        """Return compatible target inputs for one selected output port.

        The returned boolean tells the caller whether the target input accepts
        multiple connections.  Single-cardinality targets are intentionally
        offered as replace operations and are persisted through ``bind_input``.
        """

        source_instance = project.instances.get(source_instance_id)
        source_definition = self.validator.resolve_definition(source_instance) if source_instance else None
        source_port = source_definition.output_port(source_port_name) if source_definition else None
        if source_port is None:
            return [], {}, {}

        options: list[str] = []
        labels: dict[str, str] = {}
        payloads: dict[str, tuple[Connection, bool]] = {}
        existing_signatures = {
            (
                item.source_instance_id,
                item.source_port,
                item.target_instance_id,
                item.target_port,
            )
            for item in project.connections
            if not item.source_project_id
        }

        for target_instance in project.instances.values():
            if target_instance.instance_id == source_instance_id or target_instance.disabled:
                continue
            target_definition = self.validator.resolve_definition(target_instance)
            if target_definition is None:
                continue
            for target_port in target_definition.input_ports:
                if not artifact_type_compatible(source_port.artifact_type, target_port.accepted_types()):
                    continue
                signature = (
                    source_instance_id,
                    source_port_name,
                    target_instance.instance_id,
                    target_port.name,
                )
                if signature in existing_signatures:
                    continue
                connection = Connection(
                    source_instance_id=source_instance_id,
                    source_port=source_port_name,
                    target_instance_id=target_instance.instance_id,
                    target_port=target_port.name,
                    version_mode=VersionMode.LATEST,
                )
                valid = (
                    self._replacement_connection_is_valid(project, connection)
                    if not target_port.multiple
                    else not any(
                        issue.severity == "ERROR"
                        for issue in self.validator.validate_connection(project, connection)
                    )
                )
                if not valid:
                    continue
                current_count = sum(
                    1
                    for item in project.connections
                    if item.target_instance_id == target_instance.instance_id
                    and item.target_port == target_port.name
                )
                operation = (
                    _tr("add")
                    if target_port.multiple or current_count == 0
                    else _tr("replace current input")
                )
                option_id = f"target::{target_instance.instance_id}::{target_port.name}"
                options.append(option_id)
                labels[option_id] = (
                    f"{instance_display_name(project, target_instance)} · "
                    f"{target_port.name}:{target_port.artifact_type} · {operation}"
                )
                payloads[option_id] = (connection, bool(target_port.multiple))

        return options, labels, payloads

    def _connection_source_label(self, project: ProjectGraph, connection: Connection) -> str:
        """Human-readable source label shared by generic connection controls."""

        return self._report_connection_source_label(project, connection)

    def _connection_target_label(self, project: ProjectGraph, connection: Connection) -> str:
        target = project.instances.get(connection.target_instance_id)
        return (
            f"{instance_display_name(project, target) if target else connection.target_instance_id}"
            f".{connection.target_port}"
        )

    def _render_instance_input_port_editor(
        self,
        project: ProjectGraph,
        instance: Any,
        port: Any,
    ) -> None:
        current = [
            item
            for item in project.connections
            if item.target_instance_id == instance.instance_id and item.target_port == port.name
        ]
        accepted = ", ".join(port.accepted_types())
        badge = _tr("multiple") if port.multiple else _tr("single")
        required = _tr("required") if port.required else _tr("optional")
        with st.container(border=True):
            st.markdown(
                f"##### ⬇️ `{port.name}` · `{accepted}` · {required} · {badge}"
            )
            if port.description:
                st.caption(str(port.description))

            if current:
                for index, connection in enumerate(current, start=1):
                    label_col, remove_col = st.columns([5.2, 1], vertical_alignment="center")
                    label_col.write(
                        f"{index}. **{self._connection_source_label(project, connection)}** "
                        f"→ `{port.name}` · {connection.version_mode}"
                    )
                    if remove_col.button(
                        _tr("Remove"),
                        key=self._k(
                            f"instance-input-remove::{project.project_id}::{instance.instance_id}::{connection.connection_id}"
                        ),
                        disabled=self.read_only,
                        width='stretch',
                    ):
                        self.editor.disconnect(project.project_id, connection.connection_id)
                        self._rerun()
            else:
                message = (
                    _tr("This required input is not connected.")
                    if port.required
                    else _tr("This optional input is not connected.")
                )
                (st.warning if port.required else st.info)(message)

            options, labels, payloads = self._compatible_source_options_for_input(
                project,
                instance.instance_id,
                port.name,
            )
            if self.read_only:
                return
            if not options:
                st.caption(
                    _tr(
                        "No additional compatible output is available. Add or configure an upstream block that publishes one of these artifact types: {types}.",
                        types=accepted,
                    )
                )
                return

            choice_key = self._k(
                f"instance-input-choice::{project.project_id}::{instance.instance_id}::{port.name}::r{project.graph_revision}"
            )
            if port.multiple:
                self._connection_widget_values(choice_key, options)
                choices = st.multiselect(
                    _tr("Compatible upstream outputs"),
                    options,
                    format_func=lambda value: labels.get(value, value),
                    key=choice_key,
                    help=_tr(
                        "This input accepts several sources. Select one or more outputs; existing connections remain unless you remove them explicitly."
                    ),
                )
                action = _tr("Add selected input connections")
            else:
                placeholder = "__choose__"
                selector_options = [placeholder, *options]
                self._connection_widget_value(choice_key, selector_options, placeholder)
                choice = st.selectbox(
                    _tr("Compatible upstream output"),
                    selector_options,
                    format_func=lambda value: (
                        _tr("Choose an output") if value == placeholder else labels.get(value, value)
                    ),
                    key=choice_key,
                )
                choices = [] if choice == placeholder else [choice]
                action = _tr("Add connection") if not current else _tr("Replace input")
            if st.button(
                action,
                key=self._k(
                    f"instance-input-connect::{project.project_id}::{instance.instance_id}::{port.name}"
                ),
                type="primary",
                width='stretch',
            ):
                if not choices:
                    st.warning(_tr("Choose at least one upstream output before connecting this input."))
                else:
                    try:
                        connections = [payloads[value] for value in choices]
                        if port.multiple:
                            self.editor.bind_inputs(project.project_id, connections)
                        else:
                            self.editor.bind_input(project.project_id, connections[0])
                        self._rerun()
                    except Exception as exc:
                        st.error(str(exc))

    def _render_instance_output_port_editor(
        self,
        project: ProjectGraph,
        instance: Any,
        port: Any,
    ) -> None:
        current = [
            item
            for item in project.connections
            if item.source_instance_id == instance.instance_id
            and item.source_port == port.name
            and not item.source_project_id
        ]
        with st.container(border=True):
            st.markdown(f"##### ⬆️ `{port.name}` · `{port.artifact_type}`")
            if port.description:
                st.caption(str(port.description))
            if current:
                for index, connection in enumerate(current, start=1):
                    label_col, remove_col = st.columns([5.2, 1], vertical_alignment="center")
                    label_col.write(
                        f"{index}. `{port.name}` → **{self._connection_target_label(project, connection)}** "
                        f"· {connection.version_mode}"
                    )
                    if remove_col.button(
                        _tr("Remove"),
                        key=self._k(
                            f"instance-output-remove::{project.project_id}::{instance.instance_id}::{connection.connection_id}"
                        ),
                        disabled=self.read_only,
                        width='stretch',
                    ):
                        self.editor.disconnect(project.project_id, connection.connection_id)
                        self._rerun()
            else:
                st.info(_tr("This output is not connected to another block yet."))

            if self.read_only:
                return
            options, labels, payloads = self._compatible_target_options_for_output(
                project,
                instance.instance_id,
                port.name,
            )
            if not options:
                st.caption(
                    _tr(
                        "No compatible target input is currently available. Add a downstream block or free an occupied input."
                    )
                )
                return
            choice_key = self._k(
                f"instance-output-choice::{project.project_id}::{instance.instance_id}::{port.name}::r{project.graph_revision}"
            )
            self._connection_widget_values(choice_key, options)
            choices = st.multiselect(
                _tr("Compatible downstream inputs"),
                options,
                format_func=lambda value: labels.get(value, value),
                key=choice_key,
                help=_tr(
                    "One output may be reused by several blocks. Select every downstream input that should receive this output."
                ),
            )
            replacements: list[Connection] = []
            for value in choices:
                connection, target_multiple = payloads[value]
                if target_multiple:
                    continue
                if any(
                    item.target_instance_id == connection.target_instance_id
                    and item.target_port == connection.target_port
                    and not (
                        item.source_instance_id == connection.source_instance_id
                        and item.source_port == connection.source_port
                    )
                    for item in project.connections
                ):
                    replacements.append(connection)
            allow_replacements = True
            if replacements:
                st.warning(
                    _tr(
                        "{count} selected single input(s) already have a source. Connecting this output will replace those existing bindings.",
                        count=len(replacements),
                    )
                )
                allow_replacements = st.checkbox(
                    _tr("Replace the existing sources of the selected single inputs"),
                    key=self._k(
                        f"instance-output-confirm-replace::{project.project_id}::{instance.instance_id}::{port.name}"
                    ),
                )
            if st.button(
                _tr("Connect output to selected inputs"),
                key=self._k(
                    f"instance-output-connect::{project.project_id}::{instance.instance_id}::{port.name}"
                ),
                type="primary",
                width='stretch',
            ):
                if not choices:
                    st.warning(_tr("Choose at least one downstream input before connecting this output."))
                elif not allow_replacements:
                    st.warning(_tr("Confirm replacement of the occupied single inputs before saving."))
                else:
                    try:
                        connections = [payloads[value][0] for value in choices]
                        self.editor.bind_inputs(project.project_id, connections)
                        self._rerun()
                    except Exception as exc:
                        st.error(str(exc))

    def _render_instance_connection_manager(
        self,
        project: ProjectGraph,
        instance: Any,
        definition: Any,
    ) -> None:
        """Manage the selected block from its input side or output side.

        Input wiring and output wiring are intentionally separate everywhere in
        the application.  The user never has to fill a generic form containing
        an arbitrary source *and* target at the same time.
        """

        st.markdown(f"#### 🔌 {_tr('Ports and connections')}")
        st.caption(
            _tr(
                "Use Input connections to choose what feeds this block. Use Output connections to choose where this block sends its results. Both views update the same ProjectGraph."
            )
        )
        required_ports = [port for port in definition.input_ports if port.required]
        connected_required = [
            port
            for port in required_ports
            if any(
                item.target_instance_id == instance.instance_id and item.target_port == port.name
                for item in project.connections
            )
        ]
        if required_ports:
            readiness = len(connected_required) / len(required_ports)
            st.progress(
                readiness,
                text=_tr(
                    "Required inputs connected: {connected}/{total}",
                    connected=len(connected_required),
                    total=len(required_ports),
                ),
            )
            missing = [port.name for port in required_ports if port not in connected_required]
            if missing:
                st.warning(
                    _tr(
                        "Connect these required input port(s) before execution: {ports}.",
                        ports=", ".join(missing),
                    )
                )
            else:
                st.success(_tr("All required input ports are connected."))
        else:
            st.info(_tr("This block has no required input ports."))
        if definition.implementation == "report":
            st.caption(
                _tr(
                    "Tip: the Friendly configuration tab contains a guided Report setup assistant. The input and output panels below remain the complete manual connection editor."
                )
            )
        if self.read_only:
            st.info(_tr("This project is open in read-only mode. Connections are shown but cannot be changed here."))

        input_tab, output_tab, overview_tab = st.tabs(
            [
                f"⬇️ {_tr('Input connections')} ({len(definition.input_ports)})",
                f"⬆️ {_tr('Output connections')} ({len(definition.output_ports)})",
                f"🧾 {_tr('All connections for this block')}",
            ]
        )
        with input_tab:
            st.caption(
                _tr(
                    "The selected block and input port are already fixed. Choose only the compatible upstream output that should feed it."
                )
            )
            if not definition.input_ports:
                st.info(_tr("This block does not declare input ports."))
            for port in definition.input_ports:
                self._render_instance_input_port_editor(project, instance, port)

        with output_tab:
            st.caption(
                _tr(
                    "The selected block and output port are already fixed. Choose only the compatible downstream input that should receive it."
                )
            )
            if not definition.output_ports:
                st.info(_tr("This block does not declare output ports."))
            for port in definition.output_ports:
                self._render_instance_output_port_editor(project, instance, port)

        with overview_tab:
            incoming = [item for item in project.connections if item.target_instance_id == instance.instance_id]
            outgoing = [item for item in project.connections if item.source_instance_id == instance.instance_id]
            rows: list[dict[str, Any]] = []
            for item in incoming:
                rows.append(
                    {
                        _tr("Direction"): _tr("incoming"),
                        _tr("Source"): self._connection_source_label(project, item),
                        _tr("Target"): self._connection_target_label(project, item),
                        _tr("Ports"): f"{item.source_port} → {item.target_port}",
                        _tr("Mode"): str(item.version_mode),
                        _tr("Status"): str(item.status),
                    }
                )
            for item in outgoing:
                rows.append(
                    {
                        _tr("Direction"): _tr("outgoing"),
                        _tr("Source"): self._connection_source_label(project, item),
                        _tr("Target"): self._connection_target_label(project, item),
                        _tr("Ports"): f"{item.source_port} → {item.target_port}",
                        _tr("Mode"): str(item.version_mode),
                        _tr("Status"): str(item.status),
                    }
                )
            if rows:
                st.dataframe(rows, width='stretch', hide_index=True)
            else:
                st.info(_tr("This block has no incoming or outgoing connections."))
            st.caption(
                _tr(
                    "The project-wide Connect action uses the same separation: Connect an input and Connect an output are independent workflows."
                )
            )


    def _render_dataset_binding_selector(
        self,
        project: ProjectGraph,
        target_instance_id: str,
        *,
        implementation: str,
    ) -> None:
        """Render an explicit execution-input selector above data editors."""

        target_instance = project.instances.get(target_instance_id)
        target_definition = self.validator.resolve_definition(target_instance) if target_instance else None
        if target_definition is None:
            return
        if implementation == "data_model":
            current_model_input = next(
                (
                    item
                    for item in project.connections
                    if item.target_instance_id == target_instance_id and item.target_port == "dataset"
                ),
                None,
            )
            upstream_implementation = ""
            if current_model_input is not None and not current_model_input.source_project_id:
                source_instance = project.instances.get(current_model_input.source_instance_id)
                source_definition = self.validator.resolve_definition(source_instance) if source_instance else None
                upstream_implementation = str(source_definition.implementation if source_definition else "")
            st.markdown(f"#### {_tr('Data Model input and multi-source composition')}")
            st.info(
                _tr(
                    "Data Model works on one already assembled dataset. It defines types, semantic roles, nullable rules and schema validation. "
                    "It does not merge sources; combining 2..N datasets is the responsibility of a separate Data Join block."
                )
            )
            st.code(
                "Data Source A ─┐\n"
                "Data Source B ─┴─> Data Join ─> Data Model ─> next blocks",
                language=None,
            )
            if upstream_implementation == "join":
                st.success(
                    _tr(
                        "This Data Model is already fed by a Data Join. Open the JOIN block to add sources, choose keys and select LEFT / INNER / RIGHT / OUTER / CROSS."
                    )
                )
            else:
                insert_label = (
                    _tr("Convert the current input into a multi-source Data Join")
                    if current_model_input is not None
                    else _tr("Insert a Data Join before this Data Model")
                )
                if st.button(
                    insert_label,
                    key=self._k(
                        f"insert-join-before-model::{project.project_id}::{target_instance_id}::r{project.graph_revision}"
                    ),
                    type="secondary",
                    width='stretch',
                ):
                    try:
                        saved, _definition, added_id = self.editor.insert_join_before_instance(
                            project.project_id,
                            target_instance_id=target_instance_id,
                            target_port="dataset",
                            name=_tr("Join data sources for {name}", name=instance_display_name(project, target_instance)),
                        )
                        view = self.projects.get_view(saved.project_id) or GraphViewState(project_id=saved.project_id)
                        saved_view = self._save_structural_view_and_select(
                            saved,
                            view,
                            node_id=added_id,
                            source="insert-join-before-data-model",
                        )
                        self.state.set(f"blocks.project_structure_action::{saved.project_id}", "edit")
                        self.state.set(
                            f"blocks.project_notice::{saved.project_id}",
                            {
                                "kind": "success",
                                "message": _tr(
                                    "Data Join was inserted before the Data Model. Existing input was preserved as the first JOIN source. Add at least one more dataset and configure keys."
                                ),
                            },
                        )
                        self._rerun()
                    except Exception as exc:
                        st.error(str(exc))
        if implementation == "join":
            st.markdown(f"#### {_tr('JOIN input datasets')}")
            st.caption(
                _tr(
                    "JOIN needs at least two real dataset connections. Add inputs here; the dedicated JOIN editor below then lets you choose left/right datasets, keys, relationship and join type."
                )
            )
            st.code(
                "Data Source A ─┐\n"
                "Data Source B ─┼─> Data Join ─> one combined dataset\n"
                "Data Source C ─┘",
                language=None,
            )
            quick1, quick2 = st.columns(2)
            if quick1.button(
                _tr("Create and connect a new Data Source"),
                key=self._k(
                    f"join-create-source::{project.project_id}::{target_instance_id}::r{project.graph_revision}"
                ),
                type="secondary",
                width='stretch',
            ):
                try:
                    saved, _definition, added_id = self.editor.create_definition_and_add_instance(
                        project.project_id,
                        implementation="data_source",
                        name=_tr("New data source for JOIN"),
                        selected_instance_id=target_instance_id,
                        direction="before",
                        source_port="dataset",
                        target_port="datasets",
                    )
                    view = self.projects.get_view(saved.project_id) or GraphViewState(project_id=saved.project_id)
                    saved_view = self._save_structural_view_and_select(
                        saved,
                        view,
                        node_id=added_id,
                        source="join-create-data-source",
                    )
                    self.state.set(f"blocks.project_structure_action::{saved.project_id}", "edit")
                    self.state.set(
                        f"blocks.project_notice::{saved.project_id}",
                        {
                            "kind": "success",
                            "message": _tr(
                                "A new Data Source was created and connected to the JOIN. Configure its file or connection now."
                            ),
                        },
                    )
                    self._rerun()
                except Exception as exc:
                    st.error(str(exc))
            quick2.caption(
                _tr(
                    "To reuse an existing project dataset or a reusable Data Source, select it from the compatible inputs listed below."
                )
            )
            current_inputs = [
                item
                for item in project.connections
                if item.target_instance_id == target_instance_id
                and any(port.name == item.target_port and artifact_type_compatible("dataset", port.accepted_types()) for port in target_definition.input_ports)
            ]
            if current_inputs:
                for index, connection in enumerate(current_inputs, start=1):
                    source_project = (
                        self.projects.get(str(connection.source_project_id))
                        if connection.source_project_id
                        else None
                    )
                    source_instance = project.instances.get(connection.source_instance_id)
                    source = (
                        project_display_name(source_project)
                        if source_project is not None
                        else instance_display_name(project, source_instance)
                        if source_instance is not None
                        else connection.source_instance_id
                    )
                    c1, c2 = st.columns([5, 1])
                    c1.write(f"**{index}. {source}.{connection.source_port}** → `{connection.target_port}`")
                    if c2.button(
                        _tr("Remove"),
                        key=self._k(f"join-input-remove::{project.project_id}::{target_instance_id}::{connection.connection_id}"),
                        width='stretch',
                    ):
                        self.editor.disconnect(project.project_id, connection.connection_id)
                        self._rerun()
            else:
                st.info(_tr("No dataset is connected to JOIN yet."))
            self._render_available_project_inputs(project, target_instance_id)
            if len(current_inputs) < 2:
                st.warning(
                    _tr(
                        "JOIN is not ready: connect at least {count} more dataset(s).",
                        count=2 - len(current_inputs),
                    )
                )
            return
        dataset_ports = [
            port
            for port in target_definition.input_ports
            if not port.multiple and artifact_type_compatible("dataset", port.accepted_types())
        ]
        if not dataset_ports:
            return

        st.markdown(f"#### {_tr('Execution input dataset')}")
        st.caption(
            _tr(
                "Select the dataset that will really feed this block when the project runs. "
                "Changing it replaces the graph connection and marks this block and its downstream steps STALE."
            )
        )
        st.caption(_tr("Available project inputs and reusable data sources are filtered by the selected input contract."))
        for port in dataset_ports:
            current = next(
                (
                    item
                    for item in project.connections
                    if item.target_instance_id == target_instance_id and item.target_port == port.name
                ),
                None,
            )
            options, labels, payloads = self._dataset_binding_options(project, target_instance_id, port.name)
            current_id = self._binding_option_id(current)
            if current_id not in options and current is not None:
                options.insert(1, current_id)
                if current.source_project_id:
                    source_project = self.projects.get(str(current.source_project_id))
                    source_name = project_display_name(source_project) if source_project else str(current.source_project_id)
                else:
                    source_instance = project.instances.get(current.source_instance_id)
                    source_name = instance_display_name(project, source_instance) if source_instance else current.source_instance_id
                labels[current_id] = f"{_tr('Currently connected')}: {source_name}.{current.source_port}"
                payloads[current_id] = {"kind": "current", "connection": current}

            choice = st.selectbox(
                _tr("Input dataset for port {port}", port=port.name),
                options,
                index=options.index(current_id) if current_id in options else 0,
                format_func=lambda value: labels.get(value, value),
                key=self._k(
                    f"dataset-binding::{project.project_id}::{target_instance_id}::{port.name}::r{project.graph_revision}"
                ),
                help=_tr(
                    "Only type-compatible, non-cyclic datasets are listed. Reusable sources can be added and connected in one action."
                ),
            )
            selected_payload = payloads.get(choice, {"kind": "none"})
            changed = choice != current_id
            action1, action2 = st.columns([3, 1])
            if choice == "__none__":
                action1.info(
                    _tr("No dataset is selected. The filter remains editable only after an input is connected or a temporary preview is uploaded.")
                )
                if current is not None and action2.button(
                    _tr("Disconnect"),
                    key=self._k(f"dataset-unbind::{project.project_id}::{target_instance_id}::{port.name}"),
                    width='stretch',
                ):
                    self.editor.disconnect(project.project_id, current.connection_id)
                    self._rerun()
                continue

            if selected_payload.get("kind") == "library":
                action_label = _tr("Add and connect")
            else:
                action_label = _tr("Replace input") if current is not None else _tr("Use dataset")
            if action1.button(
                action_label,
                key=self._k(f"dataset-bind::{project.project_id}::{target_instance_id}::{port.name}::{choice}"),
                type="primary",
                disabled=not changed,
                width='stretch',
            ):
                try:
                    if selected_payload.get("kind") == "library":
                        definition = selected_payload["definition"]
                        before = set(project.instances)
                        updated = self.editor.add_instance(
                            project.project_id,
                            definition_id=definition.definition_id,
                            name=definition_display_name(definition),
                            version_mode=VersionMode.PINNED,
                            version=definition.version,
                        )
                        new_ids = [item for item in updated.instances if item not in before]
                        if not new_ids:
                            raise RuntimeError(_tr("The source instance could not be created."))
                        try:
                            self.editor.bind_input(
                                project.project_id,
                                Connection(
                                    source_instance_id=new_ids[0],
                                    source_port=str(selected_payload["source_port"]),
                                    target_instance_id=target_instance_id,
                                    target_port=port.name,
                                    version_mode=VersionMode.LATEST,
                                ),
                            )
                        except Exception:
                            self.editor.remove_instance(project.project_id, new_ids[0])
                            raise
                    else:
                        self.editor.bind_input(project.project_id, selected_payload["connection"])
                    self._rerun()
                except Exception as exc:
                    st.error(str(exc))

    def _latest_preliminary_assessment_payload(self, project_id: str) -> dict[str, Any] | None:
        candidates = [
            item
            for item in self.artifacts.list(project_id)
            if item.artifact_type == "preliminary_assessment"
        ]
        if not candidates:
            return None
        artifact = max(candidates, key=lambda item: (item.created_at, item.artifact_version))
        try:
            value = self.codec.load(artifact)
        except Exception:
            return None
        return dict(value.data) if isinstance(value.data, Mapping) else None

    def _render_preliminary_assessment_feedback(
        self,
        project_id: str,
        *,
        response_id: str | None = None,
    ) -> None:
        payload = self._latest_preliminary_assessment_payload(project_id)
        if not payload or not bool(payload.get("publish_to_respondent", True)):
            return
        assessments = [
            dict(item)
            for item in list(payload.get("assessments") or [])
            if isinstance(item, Mapping)
        ]
        if not assessments:
            return
        selected = None
        if response_id:
            selected = next(
                (item for item in assessments if str(item.get("subject_id") or "") == str(response_id)),
                None,
            )
            if selected is None:
                st.info(
                    _tr(
                        "The response is saved, but its preliminary assessment is not available yet. Process the collector and downstream blocks."
                    )
                )
                return
        else:
            selected = assessments[-1]
        title = str(payload.get("title") or _tr("Preliminary assessment"))
        st.markdown(f"#### 🧭 {title}")
        st.caption(
            _tr(
                "This is an automatic first assessment based only on the published rubric and submitted evidence. It is not a final instructor grade."
            )
        )
        c1, c2, c3 = st.columns(3)
        c1.metric(
            _tr("Preliminary score"),
            f"{float(selected.get('preliminary_score') or 0):.1f}/{float(selected.get('score_max') or payload.get('score_max') or 100):g}",
        )
        c2.metric(_tr("Assessment level"), str(selected.get("preliminary_level") or "—"))
        c3.metric(_tr("Confidence"), str(selected.get("confidence") or "—"))
        feedback = str(selected.get("preliminary_feedback") or "").strip()
        if feedback:
            st.info(feedback)
        strengths = [str(item) for item in list(selected.get("strengths") or []) if str(item).strip()]
        improvements = [str(item) for item in list(selected.get("improvements") or []) if str(item).strip()]
        if strengths:
            st.success("**" + _tr("Strengths") + ":** " + " ".join(strengths))
        if improvements:
            st.warning("**" + _tr("To improve or complete") + ":** " + " ".join(improvements))
        if bool(selected.get("review_required", payload.get("human_review_required", True))):
            st.caption(_tr("A human review is required before treating this assessment as final."))

    def _render_available_project_inputs(self, project: ProjectGraph, target_instance_id: str) -> None:
        """Choose and connect one real dataset instead of exposing invalid port pairs."""

        choices = self._compatible_dataset_connections(project, target_instance_id)
        target_instance = project.instances.get(target_instance_id)
        target_definition = self.validator.resolve_definition(target_instance) if target_instance else None
        dataset_ports = [
            port
            for port in (target_definition.input_ports if target_definition else [])
            if artifact_type_compatible("dataset", port.accepted_types())
        ]
        st.markdown(f"##### {_tr('Choose an available project dataset')}")
        if choices:
            option_ids = [
                f"{source_instance_id}|{source_port}|{target_port}"
                for source_instance_id, source_port, target_port, _source_name, _artifact_type in choices
            ]
            labels = {
                f"{source_instance_id}|{source_port}|{target_port}": (
                    f"{source_name}.{source_port} ({artifact_type}) → {target_port}"
                )
                for source_instance_id, source_port, target_port, source_name, artifact_type in choices
            }
            selected = st.selectbox(
                _tr("Dataset input"),
                option_ids,
                format_func=lambda value: labels[value],
                key=self._k(f"available-input-select::{project.project_id}::{target_instance_id}"),
                help=_tr(
                    "Only combinations that are type-compatible, cycle-free and available on the target input are shown."
                ),
            )
            if st.button(
                _tr("Connect selected dataset"),
                key=self._k(f"available-input-connect::{project.project_id}::{target_instance_id}"),
                type="primary",
                width='stretch',
            ):
                source_instance_id, source_port, target_port = selected.split("|", 2)
                try:
                    self.editor.connect(
                        project.project_id,
                        Connection(
                            source_instance_id=source_instance_id,
                            source_port=source_port,
                            target_instance_id=target_instance_id,
                            target_port=target_port,
                            version_mode=VersionMode.LATEST,
                        ),
                    )
                    self._rerun()
                except Exception as exc:
                    st.error(str(exc))
        else:
            st.caption(
                _tr(
                    "No unconnected project output can currently feed this block. "
                    "Occupied inputs, incompatible artifact types and cycle-producing choices are hidden."
                )
            )

        if not dataset_ports:
            return
        existing_definition_ids = {item.definition_id for item in project.instances.values()}
        current_sources = [
            item
            for item in self.library.list_definitions(
                category="data_sources",
                include_archived=False,
                include_drafts=True,
            )
            if item.definition_id not in existing_definition_ids
        ]
        published: list[BlockDefinition] = []
        unconfigured_published: list[BlockDefinition] = []
        draft_only: list[BlockDefinition] = []
        for current in current_sources:
            latest_version = self.library.latest_published_version(current.definition_id)
            if latest_version is None:
                draft_only.append(current)
                continue
            resolved = self.library.get(current.definition_id, version=latest_version)
            if resolved is not None:
                if source_config_available(dict(resolved.default_config or {}), base_path=self.paths.base):
                    published.append(resolved)
                else:
                    unconfigured_published.append(resolved)
        compatible_sources: list[tuple[BlockDefinition, str, str]] = []
        for definition in published:
            for target_port in dataset_ports:
                source_port = next(
                    (
                        port
                        for port in definition.output_ports
                        if artifact_type_compatible(port.artifact_type, target_port.accepted_types())
                    ),
                    None,
                )
                if source_port is not None:
                    compatible_sources.append((definition, source_port.name, target_port.name))
                    break
        if compatible_sources:
            st.markdown(f"##### {_tr('Reusable data sources not yet in this project')}")
            source_ids = [
                f"{definition.definition_id}|{source_port}|{target_port}"
                for definition, source_port, target_port in compatible_sources
            ]
            source_labels = {}
            for definition, source_port, target_port in compatible_sources:
                config = dict(definition.default_config or {})
                reference = config.get("original_filename") or config.get("path") or config.get("url") or "—"
                source_labels[f"{definition.definition_id}|{source_port}|{target_port}"] = (
                    f"{definition_display_name(definition)} · v{definition.version} · {reference} → {target_port}"
                )
            selected_source = st.selectbox(
                _tr("Reusable data source"),
                source_ids,
                format_func=lambda value: source_labels[value],
                key=self._k(f"available-library-source::{project.project_id}::{target_instance_id}"),
            )
            if st.button(
                _tr("Add source block and connect it"),
                key=self._k(f"add-selected-source::{project.project_id}::{target_instance_id}"),
                width='stretch',
            ):
                definition_id, source_port, target_port = selected_source.split("|", 2)
                definition = next(item for item, _source, _target in compatible_sources if item.definition_id == definition_id)
                try:
                    before = set(project.instances)
                    updated = self.editor.add_instance(
                        project.project_id,
                        definition_id=definition.definition_id,
                        name=definition_display_name(definition),
                        version_mode=VersionMode.PINNED,
                        version=definition.version,
                    )
                    new_ids = [item for item in updated.instances if item not in before]
                    if not new_ids:
                        raise RuntimeError(_tr("The source instance could not be created."))
                    self.editor.connect(
                        project.project_id,
                        Connection(
                            source_instance_id=new_ids[0],
                            source_port=source_port,
                            target_instance_id=target_instance_id,
                            target_port=target_port,
                            version_mode=VersionMode.LATEST,
                        ),
                    )
                    self._rerun()
                except Exception as exc:
                    st.error(str(exc))
        if draft_only:
            with st.expander(_tr("Draft data sources — publish before adding to a project"), expanded=False):
                st.dataframe(
                    [
                        {
                            _tr("Data source"): definition_display_name(item),
                            _tr("Source ID"): item.definition_id,
                            _tr("Status"): str(item.status),
                            _tr("Action"): _tr("Open in Block library and publish a version"),
                        }
                        for item in draft_only
                    ],
                    width='stretch',
                    hide_index=True,
                )
        if unconfigured_published:
            with st.expander(_tr("Published data sources requiring configuration"), expanded=False):
                st.dataframe(
                    [
                        {
                            _tr("Data source"): definition_display_name(item),
                            _tr("Source ID"): item.definition_id,
                            _tr("Status"): _tr("CONFIGURE OR UPLOAD DATA FIRST"),
                            _tr("Action"): _tr("Open in Block library → Data sources"),
                        }
                        for item in unconfigured_published
                    ],
                    width='stretch',
                    hide_index=True,
                )

    def _instance_editor_frames(
        self,
        project: ProjectGraph,
        instance_id: str,
        *,
        key_prefix: str | None = None,
        implementation: str = "",
    ) -> tuple[pd.DataFrame | None, dict[str, pd.DataFrame], str]:
        """Build a friendly-editor preview context from real upstream inputs.

        Persisted artifacts are preferred.  Before the first execution, a direct
        reusable data-source definition can still supply its configured file.
        Users may additionally attach one or more temporary preview files; these
        files never become project state until a source block is explicitly saved.
        """

        frames: dict[str, pd.DataFrame] = {}
        source_preview_errors: list[str] = []
        key_prefix = key_prefix or self._k(f"instance-preview::{project.project_id}::{instance_id}")
        context_source = "none"
        incoming = sorted(
            [item for item in project.connections if item.target_instance_id == instance_id],
            key=lambda item: (item.target_port, item.created_at, item.connection_id),
        )
        preview_memo: dict[tuple[str, str], tuple[pd.DataFrame | None, str | None]] = {}
        for index, connection in enumerate(incoming, start=1):
            frame = None
            frame_kind = "upstream artifact"
            source_error: str | None = None
            source_instance = (
                project.instances.get(connection.source_instance_id)
                if not connection.source_project_id
                else None
            )
            source_definition = self.validator.resolve_definition(source_instance) if source_instance else None
            artifact = self._artifact_for_connection(project, connection)
            artifact_current = bool(
                source_instance
                and self._artifact_matches_instance_configuration(
                    project,
                    source_instance,
                    source_definition,
                    artifact,
                )
            )

            # Prefer a bounded live pipeline preview whenever the upstream block
            # was edited or its materialised artifact was created from another
            # configuration. This makes Column Mapping -> Value Mapping update in
            # the editor immediately after Save parameters, without a detour
            # through the Run page.
            prefer_live_preview = bool(
                not connection.source_project_id
                and source_instance
                and (
                    artifact is None
                    or source_instance.status != RuntimeStatus.READY
                    or not artifact_current
                )
            )
            if prefer_live_preview:
                frame, source_error = self._configured_pipeline_preview_with_error(
                    project,
                    connection.source_instance_id,
                    connection.source_port,
                    memo=preview_memo,
                )
                if isinstance(frame, pd.DataFrame):
                    frame_kind = "saved upstream configuration preview"

            if frame is None and artifact is not None:
                try:
                    frame = self._frame_from_loaded_artifact(self.codec.load(artifact), artifact)
                    frame_kind = "upstream artifact"
                    source_error = None
                except Exception as exc:
                    frame = None
                    source_error = str(exc)

            if frame is None and not connection.source_project_id:
                frame, fallback_error = self._configured_pipeline_preview_with_error(
                    project,
                    connection.source_instance_id,
                    connection.source_port,
                    memo=preview_memo,
                )
                if isinstance(frame, pd.DataFrame):
                    frame_kind = "saved upstream configuration preview"
                    source_error = None
                elif fallback_error:
                    source_error = fallback_error

            if source_error:
                source_name_for_error = (
                    instance_display_name(project, source_instance)
                    if source_instance
                    else connection.source_instance_id
                )
                source_preview_errors.append(f"{source_name_for_error}: {source_error}")
            if not isinstance(frame, pd.DataFrame):
                continue
            if connection.source_project_id:
                source_project = self.projects.get(str(connection.source_project_id))
                source_name = project_display_name(source_project) if source_project else str(connection.source_project_id)
            else:
                source_instance = project.instances.get(connection.source_instance_id)
                source_name = instance_display_name(project, source_instance) if source_instance else connection.source_instance_id
            label = f"{connection.target_port} ← {source_name}.{connection.source_port}"
            if label in frames:
                label = f"{label} [{index}]"
            frame = self._annotate_editor_frame(
                frame,
                label=source_name,
                source_id=(
                    f"{connection.source_project_id}:{connection.source_public_output_id}"
                    if connection.source_project_id
                    else connection.source_instance_id
                ),
                kind=frame_kind,
                input_port=connection.target_port,
                reference=f"{source_name}.{connection.source_port}",
                source_port=str(connection.source_port or ""),
                artifact_type=str(getattr(artifact, "artifact_type", "") or frame.attrs.get("ankieterm_artifact_type") or "dataset"),
                artifact_id=str(getattr(artifact, "artifact_id", "") or frame.attrs.get("ankieterm_artifact_id") or ""),
            )
            frames[label] = frame
            if frame_kind == "upstream artifact":
                context_source = "artifacts"
            else:
                context_source = "configured_source"

        with st.expander(_tr("Preview data for the friendly editor"), expanded=not bool(frames)):
            if source_preview_errors:
                st.warning(
                    _tr(
                        "One or more connected Data Sources could not be read with their saved import settings: {details}",
                        details=" | ".join(source_preview_errors),
                    )
                )
                st.caption(
                    _tr(
                        "Open the Data Source, verify the header/separator settings and click Save parameters. "
                        "A schema-only fallback is shown when saved column metadata is available."
                    )
                )
            if frames:
                st.caption(
                    _tr("Loaded {count} real upstream dataset(s) for previews.", count=len(frames))
                )
            else:
                st.info(
                    _tr(
                        "No upstream dataset is connected. Use the execution-input selector above, or upload a temporary preview file below."
                    )
                )
            uploads = st.file_uploader(
                _tr("Temporary CSV, Excel, JSON or Parquet preview files"),
                type=["csv", "txt", "tsv", "xlsx", "xls", "json", "jsonl", "parquet"],
                accept_multiple_files=True,
                key=f"{key_prefix}::preview-files",
                help=_tr("Preview files are used only by the editor and are not silently saved in the project."),
            )
            for uploaded in uploads or []:
                try:
                    suffix = Path(uploaded.name).suffix.casefold()
                    if suffix in {".csv", ".txt", ".tsv"}:
                        preview = pd.read_csv(uploaded, sep="\t" if suffix == ".tsv" else None, engine="python")
                    elif suffix in {".xlsx", ".xls"}:
                        preview = pd.read_excel(uploaded)
                    elif suffix in {".json", ".jsonl"}:
                        preview = pd.read_json(uploaded, lines=suffix == ".jsonl")
                    else:
                        preview = pd.read_parquet(uploaded)
                    label = f"preview:{uploaded.name}"
                    frames[label] = self._annotate_editor_frame(
                        preview,
                        label=str(uploaded.name),
                        source_id=f"temporary-upload:{uploaded.name}",
                        kind="temporary preview upload",
                        input_port="preview",
                        source_port="preview",
                        artifact_type="dataset",
                    )
                    if context_source not in {"artifacts", "configured_source"}:
                        context_source = "preview"
                except Exception as exc:
                    st.warning(f"{uploaded.name}: {exc}")
            if frames:
                st.dataframe(
                    [
                        {
                            _tr("Input"): frame.attrs.get("ankieterm_input_port") or name,
                            _tr("Data source"): frame.attrs.get("ankieterm_source_label") or name,
                            _tr("Source ID"): frame.attrs.get("ankieterm_source_id") or "—",
                            _tr("Origin"): frame.attrs.get("ankieterm_source_kind") or "dataset",
                            _tr("Rows"): len(frame),
                            _tr("Columns"): len(frame.columns),
                        }
                        for name, frame in frames.items()
                    ],
                    width='stretch',
                    hide_index=True,
                )
        publish_shared_input_context(project.project_id, instance_id, frames)
        return (next(iter(frames.values()), None), frames, context_source)

    def _render_form_step_selector(self, project: ProjectGraph, view: GraphViewState) -> None:
        """Keyboard-friendly selection of a project instance without the canvas."""

        if not project.instances:
            st.info(_tr("This project has no block instances yet."))
            return
        current = self._selected_instance_id(project)
        options = list(project.instances)
        selector_key = self._k(f"form-step-selector::{project.project_id}")
        canonical_selection = current if current in options else options[0]
        self._set_widget_state(selector_key, canonical_selection)

        def _on_form_step_change() -> None:
            try:
                candidate = str(st.session_state.get(selector_key) or "")
            except Exception:
                candidate = ""
            if candidate not in project.instances:
                return
            self._select_instance(
                project,
                view,
                candidate,
                source="form-step-selector",
                action="edit",
            )

        st.selectbox(
            _tr("Project step to edit"),
            options,
            format_func=lambda value: (
                f"{_STATUS_ICON.get(str(project.instances[value].status), '•')} "
                f"{instance_display_name(project, project.instances[value])} · {project.instances[value].definition_id}"
            ),
            key=selector_key,
            on_change=_on_form_step_change,
        )
        st.dataframe(
            [
                {
                    _tr("Step"): instance_display_name(project, item),
                    _tr("Definition"): item.definition_id,
                    _tr("Version mode"): str(item.version_mode),
                    _tr("Version"): item.definition_version or item.resolved_version or "—",
                    _tr("Status"): str(item.status),
                    _tr("Disabled"): bool(item.disabled),
                }
                for item in project.instances.values()
            ],
            width='stretch',
            hide_index=True,
        )

    def _render_inspector(
        self,
        project: ProjectGraph,
        view: GraphViewState,
        *,
        instance_id: str | None = None,
    ) -> None:
        """Render one block editor, optionally pinned to an explicit instance.

        Modal dialogs are Streamlit fragments and can rerun independently from
        the page.  Binding the dialog to its requested ``instance_id`` prevents
        a background selector or delayed canvas callback from replacing the
        editor with the first block while the user is changing parameters.
        """

        token = self.selection.token()
        node_id = (
            instance_id
            if instance_id in project.instances
            else token.node_id
            if token and token.project_id == project.project_id
            else None
        )
        edge_id = self.state.get("blocks.active_edge_id", None)
        st.markdown(f"#### {_tr('Inspector')}")

        if edge_id:
            connection = next((item for item in project.connections if item.connection_id == edge_id), None)
            if connection:
                source_instance = project.instances.get(connection.source_instance_id)
                target_instance = project.instances.get(connection.target_instance_id)
                source_definition = self.validator.resolve_definition(source_instance) if source_instance else None
                target_definition = self.validator.resolve_definition(target_instance) if target_instance else None
                source_spec = source_definition.output_port(connection.source_port) if source_definition else None
                target_spec = target_definition.input_port(connection.target_port) if target_definition else None
                st.subheader(_tr("Connection"))
                st.write(
                    f"**{_tr('From')}:** {instance_display_name(project, source_instance) if source_instance else connection.source_instance_id} "
                    f"· `{connection.source_port}:{source_spec.artifact_type if source_spec else '?'}`"
                )
                st.write(
                    f"**{_tr('To')}:** {instance_display_name(project, target_instance) if target_instance else connection.target_instance_id} "
                    f"· `{connection.target_port}:{target_spec.artifact_type if target_spec else '?'}`"
                )
                c1, c2, c3 = st.columns(3)
                c1.metric(_tr("Version mode"), str(connection.version_mode))
                c2.metric(_tr("Status"), str(connection.status))
                c3.metric(_tr("Compatibility"), _tr("compatible") if source_spec and target_spec else _tr("unknown"))
                st.caption(f"`{connection.connection_id}`")
                if connection.source_project_id:
                    st.info(_tr("This edge references a public output of another project."))
                if st.button(
                    _tr("Remove connection"),
                    key=self._k(f"inspector-disconnect::{edge_id}"),
                    type="primary",
                    width='stretch',
                ):
                    self.editor.disconnect(project.project_id, edge_id)
                    self.state.set("blocks.active_edge_id", None)
                    self._rerun()
                return

        if not node_id:
            st.info(_tr("Select a node in the graph, project tree or step table."))
            return
        if str(node_id).startswith("external::"):
            self._render_external_inspector(project, str(node_id))
            return
        instance = project.instances.get(str(node_id))
        if not instance:
            st.warning(_tr("Selected node no longer exists."))
            return
        definition = self.validator.resolve_definition(instance)
        if definition is None:
            st.error(_tr("Reusable definition is unavailable."))
            return

        displayed_instance_name = instance_display_name(project, instance)
        st.subheader(displayed_instance_name)
        st.caption(
            _tr("{definition} · {block_type} · {mode} v{version} · {status}").format(
                definition=definition_display_name(definition),
                block_type=f"`{definition.block_type}`",
                mode=instance.version_mode,
                version=instance.definition_version or instance.resolved_version or "?",
                status=instance.status,
            )
        )
        history_versions = [item.version for item in self.library.history(instance.definition_id, include_draft=False)]
        general1, general2, general3 = st.columns([2, 1, 1])
        name = general1.text_input(
            _tr("Instance name"),
            value=displayed_instance_name,
            key=self._k(f"instance-name::{project.project_id}::{instance.instance_id}::{instance.local_revision}"),
        )
        # Built-in examples have locale-specific display labels, but the stored
        # canonical name is not rewritten merely by opening the editor.  A real
        # user change is saved normally.
        name_for_save = (
            instance.name
            if name == displayed_instance_name and displayed_instance_name != instance.name
            else name
        )
        version_mode = general2.radio(
            _tr("Version mode"),
            [VersionMode.PINNED, VersionMode.LATEST],
            index=0 if instance.version_mode == VersionMode.PINNED else 1,
            horizontal=False,
            key=self._k(f"instance-version-mode::{project.project_id}::{instance.instance_id}"),
        )
        version_options = history_versions or [instance.definition_version or instance.resolved_version or 1]
        selected_version = instance.definition_version or instance.resolved_version or version_options[-1]
        version = general3.selectbox(
            _tr("Pinned version"),
            options=version_options,
            index=version_options.index(selected_version) if selected_version in version_options else len(version_options) - 1,
            disabled=version_mode == VersionMode.LATEST,
            key=self._k(f"instance-version::{project.project_id}::{instance.instance_id}"),
        )
        disabled = st.checkbox(
            _tr("Disable step without removing it"),
            value=instance.disabled,
            key=self._k(f"instance-disabled::{project.project_id}::{instance.instance_id}"),
        )

        # Reserve a visible action area above long block-specific editors.  The
        # placeholder is filled after the current widget values have been read,
        # so Save at the top persists exactly the draft visible in this rerun.
        save_toolbar = st.empty()

        config_tab, contract_tab, actions_tab = st.tabs(
            [_tr("Friendly configuration"), _tr("Ports and connections"), _tr("Run, results and actions")]
        )
        effective_config = deep_merge(definition.default_config, instance.local_overrides)
        edited_effective = deepcopy(effective_config)
        overrides_for_save = deepcopy(instance.local_overrides)

        with config_tab:
            metadata = editor_metadata(definition.implementation)
            st.caption(
                _tr(
                    "This instance uses the native, dedicated {editor} editor. Shared decorators provide input guards and error isolation; no old application panel is embedded.",
                    editor=metadata.get("editor_class"),
                )
            )
            friendly_prefix = self._k(
                f"instance-friendly::{project.project_id}::{instance.instance_id}::"
                f"v{instance.resolved_version or instance.definition_version or 0}::r{instance.local_revision}"
            )
            report_type_pre_rendered = False
            if definition.implementation == "report":
                persisted_report_type = str(effective_config.get("report_type") or "general")
                effective_config, selected_report_type, _report_type_meta = render_report_type_setup(
                    effective_config,
                    friendly_prefix,
                )
                report_type_pre_rendered = True
                if selected_report_type != persisted_report_type:
                    # Report type is the first guided step. Persist it before
                    # any connection button can cause a rerun, otherwise the
                    # user would select Clustering, connect inputs and return
                    # to the previous General type. No other report fields have
                    # been rendered yet, so this focused autosave cannot
                    # overwrite an unsaved title, section or narrative edit.
                    try:
                        self.editor.update_instance(
                            project.project_id,
                            instance.instance_id,
                            name=instance.name,
                            local_overrides=deep_diff(definition.default_config, effective_config),
                            version_mode=instance.version_mode,
                            definition_version=instance.definition_version,
                            disabled=instance.disabled,
                        )
                        self.state.set(
                            f"blocks.instance_save_notice::{project.project_id}::{instance.instance_id}",
                            _tr("Report type saved. Continue with the guided input connections."),
                        )
                        self._rerun()
                        return
                    except Exception as exc:
                        st.error(_tr("The report type could not be saved: {error}", error=exc))
                self._render_guided_report_setup(
                    project,
                    instance.instance_id,
                    report_type=selected_report_type,
                )
                self._render_report_input_manager(project, instance.instance_id)
            else:
                self._render_dataset_binding_selector(
                    project,
                    instance.instance_id,
                    implementation=definition.implementation,
                )
            primary, frames, context_source = self._instance_editor_frames(
                project,
                instance.instance_id,
                implementation=definition.implementation,
            )
            if context_source == "artifacts":
                st.success(_tr("The editor is using the latest real upstream artifacts."))
            elif context_source == "configured_source":
                st.success(_tr("The editor is using the configured upstream data source before the first project run."))
            elif context_source == "preview":
                st.warning(_tr("The editor is using a temporary preview upload. Connect a project source before execution."))
            else:
                st.info(
                    _tr(
                        "No compatible input is connected. Parameter editing remains available in configuration-only mode; connect a source to enable data-driven choices, validation and previews."
                    )
                )
            try:
                edited_effective = render_friendly_config_editor(
                    definition.implementation,
                    effective_config,
                    key_prefix=friendly_prefix,
                    frame=primary,
                    frames=frames,
                    workspace_dir=self.projects.project_dir(project.project_id),
                    ui_options={
                        "report_type_pre_rendered": report_type_pre_rendered,
                        "project_ai_policy": deepcopy(dict(project.metadata.get("ai_policy") or {})),
                        "project_id": project.project_id,
                        "instance_id": instance.instance_id,
                        "definition_id": definition.definition_id,
                        "assistance_history_path": str(
                            self.projects.project_dir(project.project_id)
                            / "history"
                            / "ai_assistance.jsonl"
                        ),
                    },
                )
                overrides_for_save = deep_diff(definition.default_config, edited_effective)
                st.caption(
                    _tr(
                        "Only {count} top-level local override(s) will be stored; the reusable definition remains unchanged.",
                        count=len(overrides_for_save),
                    )
                )
            except Exception as exc:
                st.error(f"{_tr('Friendly editor failed')}: {exc}")
                edited_effective = deepcopy(effective_config)
                overrides_for_save = deepcopy(instance.local_overrides)

            with st.expander(_tr("Expert tools — optional"), expanded=False):
                st.caption(
                    _tr(
                        "The effective configuration is the reusable definition defaults plus this instance's local override. "
                        "A local override can legitimately be empty when the effective values equal the reusable defaults."
                    )
                )
                effective_col, pending_col = st.columns(2)
                with effective_col:
                    st.markdown(f"##### {_tr('Effective configuration')}")
                    st.json(mask_value(edited_effective, str_detect=True), expanded=False)
                with pending_col:
                    st.markdown(f"##### {_tr('Local override to be saved')}")
                    st.json(mask_value(overrides_for_save, str_detect=True), expanded=False)
                if overrides_for_save != instance.local_overrides:
                    st.info(
                        _tr(
                            "The local override shown above contains unsaved changes. Use Save parameters outside this section to persist it."
                        )
                    )
                else:
                    st.caption(
                        _tr(
                            "The persisted local override is shown above. Empty JSON means that this instance currently uses reusable defaults."
                        )
                    )
                enable_json = st.checkbox(
                    _tr("Enable raw JSON editing for this instance"),
                    value=False,
                    key=self._k(
                        f"instance-enable-json::{project.project_id}::{instance.instance_id}::{instance.local_revision}"
                    ),
                    help=_tr(
                        "Normal editing should be done with the block-specific form above. Enable this only for uncommon custom contracts."
                    ),
                )
                if enable_json:
                    st.warning(
                        _tr(
                            "Expert mode only. Applying JSON writes only this project instance, never the reusable definition."
                        )
                    )
                    parsed = advanced_json_editor(
                        instance.local_overrides,
                        key_prefix=self._k(
                            f"instance-advanced::{project.project_id}::{instance.instance_id}::{instance.local_revision}"
                        ),
                        label="Persisted local override JSON",
                        height=360,
                    )
                    if st.button(
                        _tr("Apply advanced JSON to this instance"),
                        key=self._k(f"instance-advanced-apply::{project.project_id}::{instance.instance_id}"),
                        disabled=not isinstance(parsed, Mapping),
                    ):
                        self.editor.update_instance(
                            project.project_id,
                            instance.instance_id,
                            local_overrides=dict(parsed or {}),
                        )
                        reset_editor_state(
                            self._k(f"instance-friendly::{project.project_id}::{instance.instance_id}")
                        )
                        self._close_instance_dialog(project.project_id)
                        self._rerun()

        with contract_tab:
            self._render_instance_connection_manager(project, instance, definition)

        with actions_tab:
            action1, action2, action3, action4 = st.columns(4)
            if action1.button(
                _tr("Open definition in library"),
                key=self._k(f"instance-lib::{instance.instance_id}"),
                width='stretch',
            ):
                self.state.set("blocks.library_selected_id", instance.definition_id)
                layout_name = str(self.state.get("ui.layout_name", "admin") or "admin")
                st.session_state[f"__menu_sel_key__::{layout_name}"] = f"blocks.{definition.category}"
                self._rerun()
            if action2.button(
                _tr("Duplicate instance"),
                key=self._k(f"instance-dup::{instance.instance_id}"),
                width='stretch',
            ):
                self.editor.duplicate_instance(project.project_id, instance.instance_id)
                self._rerun()
            if action3.button(
                _tr("Fork definition"),
                key=self._k(f"instance-fork::{instance.instance_id}"),
                width='stretch',
            ):
                try:
                    forked = self.library.fork(instance.definition_id, version=instance.definition_version or instance.resolved_version)
                    published = self.library.publish(forked.definition_id, change_note=f"Forked from {instance.definition_id}")
                    self.editor.replace_definition(
                        project.project_id,
                        instance.instance_id,
                        definition_id=published.definition_id,
                        version_mode=VersionMode.PINNED,
                        definition_version=published.version,
                    )
                    self.state.set("blocks.library_selected_id", published.definition_id)
                    self._rerun()
                except Exception as exc:
                    st.error(str(exc))
            if action4.button(
                _tr("Archive instance"),
                key=self._k(f"instance-archive::{instance.instance_id}"),
                width='stretch',
            ):
                self.editor.archive_instance(project.project_id, instance.instance_id)
                self._rerun()

            with st.expander(_tr("Replace with another definition"), expanded=False):
                all_definitions = self.library.list_definitions(include_drafts=False)
                replacement = st.selectbox(
                    _tr("Replacement definition"),
                    [item.definition_id for item in all_definitions],
                    format_func=lambda value: next(definition_display_name(item) for item in all_definitions if item.definition_id == value),
                    key=self._k(f"replacement::{instance.instance_id}"),
                )
                if st.button(_tr("Replace"), key=self._k(f"replace-action::{instance.instance_id}")):
                    try:
                        self.editor.replace_definition(
                            project.project_id,
                            instance.instance_id,
                            definition_id=replacement,
                            version_mode=VersionMode.PINNED,
                        )
                        self._rerun()
                    except Exception as exc:
                        st.error(str(exc))

            with st.expander(_tr("Reusable block version"), expanded=False):
                latest_published = self.library.latest_published_version(definition.definition_id)
                draft = self.library.get_draft(definition.definition_id)
                usages = self.projects.usages_of_definition(definition.definition_id)
                u1, u2, u3 = st.columns(3)
                u1.metric(_tr("Current instance version"), f"v{instance.resolved_version or instance.definition_version or definition.version}")
                u2.metric(_tr("Latest published definition"), f"v{latest_published}" if latest_published else "—")
                u3.metric(_tr("Used in projects"), len(usages))
                st.caption(
                    _tr(
                        "A reusable block is published from the global Block Library. Copying instance settings to the draft does not change projects until that draft is published and a project chooses the new version."
                    )
                )
                change_note = st.text_input(
                    _tr("Definition change note"),
                    key=self._k(f"definition-change-note::{instance.instance_id}"),
                )
                b1, b2, b3 = st.columns(3)
                if b1.button(
                    _tr("Copy instance settings to definition draft"),
                    key=self._k(f"promote-instance-draft::{instance.instance_id}"),
                    width='stretch',
                ):
                    try:
                        target = draft or definition.model_copy(deep=True)
                        target.default_config = deep_merge(definition.default_config, instance.local_overrides)
                        target.change_note = change_note
                        saved_draft = self.library.save_draft(target)
                        st.success(_tr("Reusable definition draft v{version} saved.", version=saved_draft.version))
                        self._rerun()
                    except Exception as exc:
                        st.error(str(exc))
                if b2.button(
                    _tr("Publish definition draft"),
                    key=self._k(f"publish-definition-draft::{instance.instance_id}"),
                    disabled=draft is None,
                    type="primary",
                    width='stretch',
                ):
                    try:
                        published = self.library.publish(definition.definition_id, change_note=change_note)
                        impacted = self.editor.mark_latest_definitions_stale(definition.definition_id)
                        st.success(
                            _tr(
                                "Published reusable definition v{version}; {count} LATEST usage(s) marked STALE.",
                                version=published.version,
                                count=len(impacted),
                            )
                        )
                        self._rerun()
                    except Exception as exc:
                        st.error(str(exc))
                if b3.button(
                    _tr("Open definition in Block Library"),
                    key=self._k(f"open-definition-publication::{instance.instance_id}"),
                    width='stretch',
                ):
                    self.state.set("blocks.library_selected_id", instance.definition_id)
                    layout_name = str(self.state.get("ui.layout_name", "admin") or "admin")
                    st.session_state[f"__menu_sel_key__::{layout_name}"] = f"blocks.{definition.category}"
                    self._rerun()

            with st.expander(
                _tr("Publish report or block output"),
                expanded=definition.implementation in {"report", "chart"},
            ):
                if definition.output_ports:
                    output_port = st.selectbox(
                        _tr("Output port to publish"),
                        [port.name for port in definition.output_ports],
                        key=self._k(f"publish-port::{instance.instance_id}"),
                    )
                    available_artifacts = sorted(
                        [
                            artifact
                            for artifact in self.artifacts.list(project.project_id)
                            if artifact.instance_id == instance.instance_id
                            and artifact.output_port == output_port
                        ],
                        key=lambda artifact: (artifact.artifact_version, artifact.created_at),
                        reverse=True,
                    )
                    latest = available_artifacts[0] if available_artifacts else None
                    output_name = st.text_input(
                        _tr("Published output name"),
                        value=f"{instance_display_name(project, instance)} — {output_port}",
                        key=self._k(f"publish-name::{instance.instance_id}"),
                    )
                    output_description = st.text_area(
                        _tr("Published output description"),
                        value="",
                        key=self._k(f"publish-description::{instance.instance_id}"),
                    )
                    visibility = st.selectbox(
                        _tr("Output visibility"),
                        list(ArtifactVisibility),
                        index=list(ArtifactVisibility).index(ArtifactVisibility.PUBLIC),
                        format_func=lambda value: {
                            ArtifactVisibility.PRIVATE: _tr("Private"),
                            ArtifactVisibility.PROJECT: _tr("Current project only"),
                            ArtifactVisibility.PUBLIC: _tr("Public — other projects may connect"),
                        }[value],
                        key=self._k(f"publish-visibility::{instance.instance_id}"),
                    )
                    version_mode = st.radio(
                        _tr("Published output version mode"),
                        [VersionMode.LATEST, VersionMode.PINNED],
                        format_func=lambda value: {
                            VersionMode.LATEST: _tr("LATEST — follow the newest artifact after each run"),
                            VersionMode.PINNED: _tr("PINNED — keep the currently selected artifact"),
                        }[value],
                        horizontal=True,
                        key=self._k(f"publish-version-mode::{instance.instance_id}"),
                    )
                    selected_artifact = latest
                    if version_mode == VersionMode.PINNED and available_artifacts:
                        selected_artifact_id = st.selectbox(
                            _tr("Exact artifact to publish"),
                            [artifact.artifact_id for artifact in available_artifacts],
                            format_func=lambda artifact_id: next(
                                (
                                    f"v{artifact.artifact_version} · "
                                    f"{artifact.name or artifact.output_port} · {artifact.created_at}"
                                )
                                for artifact in available_artifacts
                                if artifact.artifact_id == artifact_id
                            ),
                            key=self._k(f"publish-artifact::{instance.instance_id}::{output_port}"),
                        )
                        selected_artifact = next(
                            artifact for artifact in available_artifacts
                            if artifact.artifact_id == selected_artifact_id
                        )
                    release_note = st.text_input(
                        _tr("Output publication note"),
                        key=self._k(f"publish-output-note::{instance.instance_id}"),
                    )
                    published_by = st.text_input(
                        _tr("Published by"),
                        value="Edward Szczypka",
                        key=self._k(f"publish-output-by::{instance.instance_id}"),
                    )
                    if latest is None:
                        st.warning(
                            _tr(
                                "This output has no artifact yet. Run the block first. LATEST may be declared now, but PINNED requires an existing artifact."
                            )
                        )
                    if st.button(
                        _tr("Publish output"),
                        key=self._k(f"publish-result::{instance.instance_id}"),
                        type="primary",
                        disabled=version_mode == VersionMode.PINNED and selected_artifact is None,
                        width='stretch',
                    ):
                        saved_project = self.editor.publish_output(
                            project.project_id,
                            instance_id=instance.instance_id,
                            port=output_port,
                            name=output_name,
                            description=output_description,
                            visibility=visibility,
                            version_mode=version_mode,
                            artifact_id=selected_artifact.artifact_id if selected_artifact else None,
                            artifact_version=selected_artifact.artifact_version if selected_artifact else None,
                            published_by=published_by,
                            release_note=release_note,
                        )
                        if selected_artifact is not None:
                            selected_artifact.visibility = visibility
                            self.artifacts.save(selected_artifact)
                        st.success(_tr("Output published. Project returned to DRAFT until a project revision is published."))
                        project = saved_project
                        self._rerun()

                    existing_outputs = [
                        output
                        for output in project.public_outputs.values()
                        if output.instance_id == instance.instance_id
                    ]
                    if existing_outputs:
                        st.markdown(f"##### {_tr('Published outputs of this block')}")
                        for output in existing_outputs:
                            row1, row2 = st.columns([4, 1])
                            row1.write(
                                _tr(
                                    "Published output summary: **{name}** · `{port}` · {visibility} · "
                                    "{version_mode} · publication revision {revision}"
                                ).format(
                                    name=output.name,
                                    port=output.port,
                                    visibility=output.visibility.value,
                                    version_mode=output.version_mode.value,
                                    revision=output.publication_revision,
                                )
                            )
                            if row2.button(
                                _tr("Unpublish"),
                                key=self._k(f"unpublish-output::{output.output_id}"),
                                width='stretch',
                            ):
                                try:
                                    self.editor.unpublish_output(project.project_id, output.output_id)
                                    self._rerun()
                                except Exception as exc:
                                    st.error(str(exc))
                else:
                    st.info(_tr("This definition has no output ports."))

            step_preview = self.runtime.preview_plan(
                project.project_id,
                mode=ExecutionMode.SINGLE_NODE,
                from_instance_id=instance.instance_id,
            )
            if step_preview.prerequisite_nodes:
                prerequisite_names = [
                    instance_display_name(project, project.instances[node])
                    for node in step_preview.prerequisite_nodes
                ]
                st.info(
                    _tr(
                        "{count} prerequisite block(s) will run first: {blocks}",
                        count=len(prerequisite_names),
                        blocks=" → ".join(prerequisite_names),
                    )
                )
            elif step_preview.reused_prerequisite_nodes:
                st.success(
                    _tr(
                        "All prerequisite blocks have current artifacts and will be reused. Only the selected block needs execution."
                    )
                )
            with st.expander(
                _tr("Topological plan"),
                expanded=bool(step_preview.prerequisite_nodes or step_preview.blockers),
            ):
                if step_preview.blockers:
                    st.error("; ".join(step_preview.blockers))
                if step_preview.plan:
                    st.caption(
                        f"{_tr('Execution order')}: "
                        + " → ".join(
                            instance_display_name(project, project.instances[node])
                            for node in step_preview.plan
                        )
                    )
                    prerequisite_ids = set(step_preview.prerequisite_nodes)
                    st.dataframe(
                        [
                            {
                                _tr("Order"): order,
                                _tr("Block"): instance_display_name(project, project.instances[instance_id]),
                                _tr("Role"): (
                                    _tr("Required prerequisite")
                                    if instance_id in prerequisite_ids
                                    else _tr("Selected target")
                                ),
                                _tr("Current status"): str(project.instances[instance_id].status),
                            }
                            for order, instance_id in enumerate(step_preview.plan, start=1)
                        ],
                        width='stretch',
                        hide_index=True,
                    )
                if step_preview.reused_prerequisite_nodes:
                    st.caption(
                        f"{_tr('READY prerequisites reused')}: "
                        + ", ".join(
                            instance_display_name(project, project.instances[node]) for node in step_preview.reused_prerequisite_nodes
                        )
                    )

            run1, run2, run3 = st.columns(3)
            if run1.button(
                _tr("Run step with prerequisites"),
                key=self._k(f"run-step::{instance.instance_id}"),
                type="primary",
                width='stretch',
            ):
                self._run(project, ExecutionMode.SINGLE_NODE, instance.instance_id)
            if run2.button(
                _tr("Run from this step with prerequisites"),
                key=self._k(f"run-from::{instance.instance_id}"),
                width='stretch',
            ):
                self._run(project, ExecutionMode.FROM_NODE, instance.instance_id)
            if run3.button(
                _tr("Disconnect and remove"),
                key=self._k(f"remove-instance::{instance.instance_id}"),
                width='stretch',
            ):
                self.editor.remove_instance(project.project_id, instance.instance_id)
                self._close_instance_dialog(project.project_id)
                self.selection.select(
                    project_id=project.project_id,
                    node_id=None,
                    graph_revision=project.graph_revision + 1,
                    view_revision=view.view_revision,
                    source="instance-remove",
                )
                self._rerun()

            artifacts = [item for item in self.artifacts.list(project.project_id) if item.instance_id == instance.instance_id]
            if artifacts:
                st.markdown(f"##### {_tr('Latest outputs')}")
                latest_by_port: dict[str, Any] = {}
                for artifact in artifacts:
                    current = latest_by_port.get(artifact.output_port)
                    if current is None or artifact.artifact_version > current.artifact_version:
                        latest_by_port[artifact.output_port] = artifact
                for artifact in latest_by_port.values():
                    self._render_artifact(artifact, prefix=f"instance::{instance.instance_id}")
            else:
                st.info(_tr("This step has not produced an artifact yet."))

        target_definition_version = version if version_mode == VersionMode.PINNED else None
        dirty = bool(
            name_for_save != instance.name
            or overrides_for_save != instance.local_overrides
            or version_mode != instance.version_mode
            or (
                version_mode == VersionMode.PINNED
                and target_definition_version != instance.definition_version
            )
            or bool(disabled) != bool(instance.disabled)
        )

        def _save_instance_configuration() -> None:
            try:
                self.editor.update_instance(
                    project.project_id,
                    instance.instance_id,
                    name=name_for_save,
                    local_overrides=overrides_for_save,
                    version_mode=version_mode,
                    definition_version=target_definition_version,
                    disabled=disabled,
                )
                # Drop widget and mapping-draft state only after the graph
                # mutation succeeds.  The next render is seeded from the newly
                # persisted local override, preventing a stale data-editor
                # delta from overwriting the saved mapping.
                reset_editor_state(
                    self._k(f"instance-friendly::{project.project_id}::{instance.instance_id}")
                )
                self.state.set(
                    f"blocks.instance_save_notice::{project.project_id}::{instance.instance_id}",
                    _tr("Changes saved."),
                )
                self._rerun()
            except Exception as exc:
                st.error(exc)

        def _reset_instance_configuration() -> None:
            try:
                self.editor.update_instance(
                    project.project_id,
                    instance.instance_id,
                    name=instance.name,
                    local_overrides={},
                    version_mode=instance.version_mode,
                    definition_version=instance.definition_version,
                    disabled=instance.disabled,
                )
                reset_editor_state(
                    self._k(f"instance-friendly::{project.project_id}::{instance.instance_id}")
                )
                self.state.set(
                    f"blocks.instance_save_notice::{project.project_id}::{instance.instance_id}",
                    _tr("Local parameter changes were reset."),
                )
                self._rerun()
            except Exception as exc:
                st.error(exc)

        def _render_save_actions(scope: str) -> None:
            if dirty:
                st.warning(
                    _tr(
                        "Unsaved changes are present. Use Save parameters before closing the editor."
                    )
                )
            else:
                notice = str(
                    self.state.get(
                        f"blocks.instance_save_notice::{project.project_id}::{instance.instance_id}",
                        "",
                    )
                    or ""
                )
                st.success(notice or _tr("The displayed parameters are saved."))
            save_col, reset_col = st.columns([3, 1])
            if save_col.button(
                f"💾 {_tr('Save parameters')}",
                key=self._k(
                    f"save-instance-friendly-{scope}::{project.project_id}::{instance.instance_id}"
                ),
                type="primary",
                width='stretch',
                disabled=not dirty,
            ):
                _save_instance_configuration()
            if reset_col.button(
                _tr("Reset local changes"),
                key=self._k(
                    f"reset-instance-friendly-{scope}::{project.project_id}::{instance.instance_id}"
                ),
                width='stretch',
                disabled=not bool(instance.local_overrides),
            ):
                _reset_instance_configuration()

        with save_toolbar.container():
            _render_save_actions("top")
        st.divider()
        _render_save_actions("bottom")

    @staticmethod
    def _execution_rows(execution: Any, project: ProjectGraph) -> list[dict[str, Any]]:
        rows = []
        if not execution:
            return rows
        for index, instance_id in enumerate(execution.plan, start=1):
            step = execution.steps.get(instance_id)
            instance = project.instances.get(instance_id)
            if not step:
                continue
            rows.append(
                {
                    "#": index,
                    "step": instance_display_name(project, instance) if instance else instance_id,
                    "status": str(step.status),
                    "stage": str(getattr(step, "stage", "") or ""),
                    "progress": f"{step.progress * 100:.0f}%",
                    "attempt": step.attempt,
                    "duration_s": step.duration_seconds,
                    "input_rows": step.input_record_count,
                    "output_rows": step.output_record_count,
                    "message": step.error or step.message,
                }
            )
        return rows

    def _run(self, project: ProjectGraph, mode: ExecutionMode, selected: str | None = None) -> None:
        preview = self.runtime.preview_plan(
            project.project_id,
            mode=mode,
            from_instance_id=selected,
        )
        if preview.blockers:
            st.error("; ".join(preview.blockers))
            return
        if preview.plan:
            prerequisite_ids = set(preview.prerequisite_nodes)
            st.markdown(f"##### {_tr('Execution plan')}")
            st.caption(
                " → ".join(
                    instance_display_name(project, project.instances[node])
                    for node in preview.plan
                )
            )
            st.dataframe(
                [
                    {
                        _tr("Order"): index,
                        _tr("Block"): instance_display_name(project, project.instances[node]),
                        _tr("Role"): (
                            _tr("Required prerequisite")
                            if node in prerequisite_ids
                            else _tr("Selected target")
                        ),
                        _tr("Current status"): str(project.instances[node].status),
                    }
                    for index, node in enumerate(preview.plan, start=1)
                ],
                width='stretch',
                hide_index=True,
            )
        elif preview.reused_prerequisite_nodes:
            st.info(_tr("No block requires execution; current prerequisite artifacts will be reused."))

        table = st.empty()
        message = st.empty()

        def update(execution, current_project):
            table.dataframe(self._execution_rows(execution, current_project), width='stretch', hide_index=True)
            active = next(
                (
                    (instance_id, step)
                    for instance_id, step in execution.steps.items()
                    if step.status == RuntimeStatus.RUNNING
                ),
                None,
            )
            if active is not None:
                instance_id, step = active
                instance = current_project.instances.get(instance_id)
                name = instance_display_name(current_project, instance) if instance is not None else instance_id
                stage = str(getattr(step, "stage", "") or "").replace("_", " ")
                stage_text = f" · {stage}" if stage else ""
                message.caption(
                    f"{name} · {step.progress * 100:.0f}%{stage_text} · {step.message}"
                )
            else:
                message.caption(f"{execution.status} · {execution.execution_id}")

        with st.status(_tr("Project execution"), expanded=True) as status:
            execution = self.runtime.run(
                project.project_id,
                mode=mode,
                from_instance_id=selected,
                on_update=update,
            )
            if execution.status == RuntimeStatus.READY:
                status.update(label=_tr("Project completed"), state="complete", expanded=True)
            elif execution.status == RuntimeStatus.WAITING:
                status.update(
                    label=_tr("Form published — waiting for a response"),
                    state="complete",
                    expanded=True,
                )
                st.info(
                    _tr(
                        "The flow stopped at the interactive response collector. Fill the published form shown at the top of this page; after submission the remaining blocks can resume automatically."
                    )
                )
            else:
                status.update(label=f"{_tr('Execution finished')}: {execution.status}", state="error", expanded=True)
        if bool(getattr(execution, "progress_callback_disabled", False)):
            st.warning(
                _tr(
                    "Live progress rendering was disconnected, but runtime continued independently and persisted the final execution state."
                )
            )
            diagnostic = str(getattr(execution, "progress_callback_error", "") or "").strip()
            if diagnostic:
                with st.expander(_tr("Progress-rendering diagnostic"), expanded=False):
                    st.code(diagnostic)
        self.state.set("blocks.last_execution_id", execution.execution_id)
        if execution.status == RuntimeStatus.WAITING:
            # Do not rely solely on a second Streamlit pass.  On some Windows
            # installations an intercepted/late rerun left the user looking at
            # WAITING_FOR_INPUT without any input surface.  The exact durable
            # publication is rendered immediately in the same interaction,
            # using execution-scoped widget keys.  A later natural rerun moves
            # the same form to the primary form area at the top of the route.
            self.state.set("blocks.pending_waiting_execution_id", execution.execution_id)
            waiting_item = self._waiting_form_publication(project, execution)
            if waiting_item is not None:
                st.divider()
                st.warning(
                    _tr(
                        "Execution is waiting for input. Complete the form below to resume the saved workflow."
                    )
                )
                self._render_published_form(
                    project,
                    waiting_item[0],
                    waiting_item[1],
                    prefix=f"waiting-after-run::{execution.execution_id}",
                    expanded=True,
                    inline=True,
                )
            else:
                st.error(
                    _tr(
                        "Execution is waiting for form input, but the publication could not be loaded. Open waiting diagnostics and rerun the Form Publisher step."
                    )
                )
                st.json(
                    {
                        "execution_id": execution.execution_id,
                        "waiting_instance_id": execution.waiting_instance_id,
                        "waiting_reason": execution.waiting_reason,
                        "waiting_details": execution.waiting_details,
                    }
                )
            return
        self._rerun()

    def _render_run_controls(self, project: ProjectGraph) -> None:
        # Recover only the narrowly defined legacy state in which all required
        # output files for a block already exist but the previous Streamlit
        # script stopped during the old reverse-lineage metadata rewrite.  A
        # concurrently active run keeps the project lock, so this never races a
        # healthy execution in another browser tab.
        recovered = self.runtime.recover_interrupted_after_persistence(project.project_id)
        if recovered is not None:
            self.state.set("blocks.last_execution_id", recovered.execution_id)
            project = self.projects.get(project.project_id) or project
            st.success(
                _tr(
                    "A previously interrupted post-persistence step was recovered automatically and the remaining project flow was continued."
                )
            )
        validation = self.validator.validate(project, require_inputs=True)
        ai_readiness = evaluate_ai_demo_readiness(project)
        ai_run_blocked = bool(ai_readiness.run_blocked)
        st.markdown(f"### ▶ {_tr('RUN PROJECT')}")
        if ai_readiness.is_ai_example:
            if ai_run_blocked:
                st.error(
                    _tr(
                        "This AI LIVE example requires a configured external AI provider. "
                        "Open Overview and configure OpenAI or Ollama before running the demonstration. "
                        "The deterministic local fallback is intentionally disabled for this project."
                    )
                )
                if st.button(
                    _tr("Open AI setup in project Overview"),
                    key=self._k(f"open-ai-demo-setup::{project.project_id}"),
                    width='stretch',
                ):
                    self.state.set("blocks.project_workspace.mode", "overview")
                    self.state.set("blocks.project_workspace.selected_id", project.project_id)
                    self._rerun()
            else:
                st.success(
                    _tr(
                        "AI LIVE readiness: {provider} / {model}. No deterministic fallback will be accepted for AI-required operations.",
                        provider=ai_readiness.provider,
                        model=ai_readiness.model or "—",
                    )
                )
        c1, c2, c3, c4 = st.columns(4)
        c1.metric(_tr("Steps"), len(project.instances))
        c2.metric(_tr("Connections"), len(project.connections))
        c3.metric(_tr("Errors"), len(validation.errors))
        c4.metric(_tr("Warnings"), len(validation.warnings))
        if validation.issues:
            st.dataframe(
                [
                    {
                        "severity": issue.severity,
                        "code": issue.code,
                        "instance": issue.instance_id,
                        "message": issue.message,
                    }
                    for issue in validation.issues
                ],
                width='stretch',
                hide_index=True,
            )
        st.caption(f"{_tr('Topological plan')}: " + " → ".join(instance_display_name(project, project.instances[node]) for node in validation.topological_order))
        b1, b2, b3 = st.columns(3)
        if b1.button(_tr("Run whole project"), key=self._k(f"run-all::{project.project_id}"), type="primary", disabled=not validation.valid or ai_run_blocked, width='stretch'):
            self._run(project, ExecutionMode.ALL)
        if b2.button(_tr("Run PENDING and STALE"), key=self._k(f"run-stale::{project.project_id}"), disabled=not validation.valid or ai_run_blocked, width='stretch'):
            self._run(project, ExecutionMode.PENDING_AND_STALE)
        if b3.button(_tr("Retry failures"), key=self._k(f"run-retry::{project.project_id}"), disabled=not validation.valid or ai_run_blocked, width='stretch'):
            self._run(project, ExecutionMode.RETRY_FAILED)

        st.markdown(f"#### {_tr('Run a selected block or flow')}")
        st.caption(
            _tr(
                "Required upstream blocks are added automatically before the selected block. READY prerequisites with usable artifacts are reused."
            )
        )
        target_options = list(validation.topological_order)
        if target_options:
            selected_token = self.selection.token()
            preferred = selected_token.node_id if selected_token and selected_token.node_id in target_options else target_options[0]
            target_id = st.selectbox(
                _tr("Execution target"),
                target_options,
                index=target_options.index(preferred),
                format_func=lambda value: (
                    f"{_STATUS_ICON.get(str(project.instances[value].status), '◌')} "
                    f"{instance_display_name(project, project.instances[value])} · {project.instances[value].status}"
                ),
                key=self._k(f"execution-target::{project.project_id}"),
            )
            scope = st.radio(
                _tr("Execution scope"),
                options=["single", "downstream"],
                horizontal=True,
                format_func=lambda value: {
                    "single": _tr("Selected block only (with prerequisites)"),
                    "downstream": _tr("Selected block and downstream flow (with prerequisites)"),
                }[value],
                key=self._k(f"execution-scope::{project.project_id}"),
            )
            selected_mode = ExecutionMode.SINGLE_NODE if scope == "single" else ExecutionMode.FROM_NODE
            preview = self.runtime.preview_plan(
                project.project_id,
                mode=selected_mode,
                from_instance_id=target_id,
            )
            if preview.blockers:
                st.error("; ".join(preview.blockers))
            if preview.plan:
                prerequisite_ids = set(preview.prerequisite_nodes)
                rows = []
                for order, instance_id in enumerate(preview.plan, start=1):
                    if instance_id in prerequisite_ids:
                        role = _tr("Required prerequisite")
                    elif instance_id == target_id:
                        role = _tr("Selected target")
                    else:
                        role = _tr("Downstream block")
                    rows.append(
                        {
                            _tr("Order"): order,
                            _tr("Block"): instance_display_name(project, project.instances[instance_id]),
                            _tr("Role"): role,
                            _tr("Current status"): str(project.instances[instance_id].status),
                        }
                    )
                st.dataframe(rows, width='stretch', hide_index=True)
            if preview.reused_prerequisite_nodes:
                st.caption(
                    f"{_tr('READY prerequisites reused')}: "
                    + ", ".join(instance_display_name(project, project.instances[node]) for node in preview.reused_prerequisite_nodes)
                )
            elif preview.prerequisite_nodes:
                st.caption(_tr("All required prerequisites shown above will be executed before the selected block."))
            else:
                st.caption(_tr("The selected block does not require an additional upstream execution."))

            run_label = (
                _tr("Run selected block with prerequisites")
                if selected_mode == ExecutionMode.SINGLE_NODE
                else _tr("Run selected flow with prerequisites")
            )
            if st.button(
                run_label,
                key=self._k(f"run-selected::{project.project_id}::{selected_mode.value}"),
                type="primary",
                disabled=ai_run_blocked or not validation.valid or bool(preview.blockers) or not bool(preview.plan),
                width='stretch',
            ):
                self._run(project, selected_mode, target_id)
        else:
            st.info(_tr("This project has no executable blocks."))

        execution = self._current_execution(project.project_id)
        if execution:
            st.markdown(f"#### {_tr('Last execution')} · `{execution.execution_id}` · {execution.status}")
            if execution.status == RuntimeStatus.WAITING:
                form_title = str(execution.waiting_details.get("form_title") or _tr("Published form"))
                required = int(execution.waiting_details.get("minimum_submitted_responses") or 1)
                received = int(execution.waiting_details.get("eligible_submitted_response_count") or 0)
                st.info(
                    _tr(
                        "Execution is paused at {block}. Complete the form “{form_title}” above. Required responses: {required}; currently available: {received}."
                    ).format(
                        block=instance_display_name(project, project.instances.get(execution.waiting_instance_id))
                        if execution.waiting_instance_id in project.instances
                        else execution.waiting_instance_id or _tr("interactive block"),
                        form_title=form_title,
                        required=required,
                        received=received,
                    )
                )
            st.dataframe(self._execution_rows(execution, project), width='stretch', hide_index=True)
            if execution.error:
                st.error(execution.error)
            for artifact_id in execution.final_artifact_ids:
                artifact = self.artifacts.get(project.project_id, artifact_id)
                if artifact:
                    with st.expander(f"{_tr('Open result')} — {artifact.name or artifact.artifact_id}", expanded=True):
                        self._render_artifact(artifact, prefix="final")

    def _render_lineage(self, project: ProjectGraph) -> None:
        st.markdown(f"### ◇ {_tr('Lineage and public outputs')}")
        artifacts = self.artifacts.list(project.project_id)
        if artifacts:
            st.dataframe(
                [
                    {
                        "artifact": item.artifact_id,
                        "type": item.artifact_type,
                        "version": item.artifact_version,
                        "instance": instance_display_name(project, project.instances.get(item.instance_id)) if item.instance_id in project.instances else item.instance_id,
                        "definition": f"{item.definition_id} v{item.definition_version}",
                        "execution": item.execution_id,
                        "inputs": ", ".join(item.input_artifact_ids),
                        "fingerprint": item.fingerprint[:16],
                        "records": item.record_count,
                        "columns": ", ".join(item.columns[:12]),
                        "visibility": str(item.visibility),
                    }
                    for item in artifacts
                ],
                width='stretch',
                hide_index=True,
            )
        else:
            st.info(_tr("No artifacts yet."))
        if project.public_outputs:
            st.markdown(f"#### {_tr('Public outputs')}")
            st.dataframe(
                [output.model_dump(mode="json") for output in project.public_outputs.values()],
                width='stretch',
                hide_index=True,
            )
        dependencies = [
            {
                "source_project": connection.source_project_id,
                "public_output": connection.source_public_output_id,
                "mode": str(connection.version_mode),
                "pinned_artifact": connection.pinned_artifact_id,
                "target": connection.target_instance_id,
            }
            for connection in project.connections
            if connection.source_project_id
        ]
        if dependencies:
            st.markdown(f"#### {_tr('Cross-project dependencies')}")
            st.dataframe(dependencies, width='stretch', hide_index=True)

    def _render_block_config_preview(self, implementation: str, config: Mapping[str, Any]) -> None:
        """Render a human-readable, read-only block configuration.

        The persisted representation is intentionally not shown here.  Normal
        users see the same concepts as in the dedicated editor: mappings,
        questions, rules, joins, chart specifications and report sections.
        """

        preview = build_block_preview(implementation, config)
        summary = list(preview.get("summary") or [])
        if summary:
            for offset in range(0, len(summary), 4):
                chunk = summary[offset : offset + 4]
                columns = st.columns(len(chunk))
                for column, item in zip(columns, chunk):
                    column.metric(str(item.get("label") or "—"), str(item.get("value") or "—"))

        for section in preview.get("sections") or []:
            title = str(section.get("title") or _tr("Configuration"))
            st.markdown(f"##### {title}")
            caption = str(section.get("caption") or "").strip()
            if caption:
                st.caption(caption)
            kind = str(section.get("kind") or "table")
            if kind == "table":
                rows = list(section.get("rows") or [])
                if rows:
                    st.dataframe(rows, width='stretch', hide_index=True)
                else:
                    st.info(str(section.get("empty_message") or _tr("No configured values.")))
            elif kind == "code":
                st.code(
                    str(section.get("value") or ""),
                    language=str(section.get("language") or "text"),
                )
            elif kind == "list":
                values = [str(value) for value in section.get("values") or [] if str(value).strip()]
                if values:
                    st.markdown("\n".join(f"- {value}" for value in values))
                else:
                    st.info(_tr("No configured values."))
            else:
                st.write(str(section.get("value") or "—"))

    def _render_read_only_instance_detail(self, project: ProjectGraph, instance: Any) -> None:
        definition = self.validator.resolve_definition(instance)
        if definition is None:
            st.error(_tr("Reusable definition is unavailable."))
            return

        incoming = [item for item in project.connections if item.target_instance_id == instance.instance_id]
        outgoing = [item for item in project.connections if item.source_instance_id == instance.instance_id]
        effective_config = deep_merge(definition.default_config, instance.local_overrides)

        st.markdown(f"#### {_STATUS_ICON.get(str(instance.status), '◌')} {instance_display_name(project, instance)}")
        st.caption(
            _tr("{definition} · {block_type} · {mode} v{version} · {status}").format(
                definition=definition_display_name(definition),
                block_type=f"`{definition.block_type}`",
                mode=instance.version_mode,
                version=instance.definition_version or instance.resolved_version or "?",
                status=instance.status,
            )
        )
        metrics = st.columns(4)
        metrics[0].metric(_tr("Status"), str(instance.status))
        metrics[1].metric(_tr("Inputs"), len(incoming))
        metrics[2].metric(_tr("Outputs"), len(outgoing))
        metrics[3].metric(_tr("Local overrides"), len(instance.local_overrides))

        config_tab, connections_tab, results_tab = st.tabs(
            [_tr("Configuration"), _tr("Ports and connections"), _tr("Latest outputs")]
        )
        with config_tab:
            self._render_block_config_preview(definition.implementation, effective_config)
        with connections_tab:
            rows: list[dict[str, Any]] = []
            for item in incoming:
                source = project.instances.get(item.source_instance_id)
                rows.append(
                    {
                        _tr("Direction"): _tr("incoming"),
                        _tr("Other step"): instance_display_name(project, source) if source else item.source_instance_id,
                        _tr("Port"): f"{item.source_port} → {item.target_port}",
                        _tr("Mode"): str(item.version_mode),
                        _tr("Status"): str(item.status),
                    }
                )
            for item in outgoing:
                target = project.instances.get(item.target_instance_id)
                rows.append(
                    {
                        _tr("Direction"): _tr("outgoing"),
                        _tr("Other step"): instance_display_name(project, target) if target else item.target_instance_id,
                        _tr("Port"): f"{item.source_port} → {item.target_port}",
                        _tr("Mode"): str(item.version_mode),
                        _tr("Status"): str(item.status),
                    }
                )
            if rows:
                st.dataframe(rows, width='stretch', hide_index=True)
            else:
                st.info(_tr("This step has no connections."))
        with results_tab:
            artifacts = [
                item
                for item in self.artifacts.list(project.project_id)
                if item.instance_id == instance.instance_id
            ]
            if artifacts:
                latest_by_port: dict[str, Any] = {}
                for artifact in artifacts:
                    current = latest_by_port.get(artifact.output_port)
                    if current is None or artifact.artifact_version > current.artifact_version:
                        latest_by_port[artifact.output_port] = artifact
                for artifact in latest_by_port.values():
                    self._render_artifact(artifact, prefix=f"readonly::{instance.instance_id}")
            else:
                st.info(_tr("This step has not produced an artifact yet."))

        with st.expander(_tr("Technical identifiers — read only"), expanded=False):
            st.dataframe(
                [
                    {_tr("Property"): _tr("Instance ID"), _tr("Value"): instance.instance_id},
                    {_tr("Property"): _tr("Definition ID"), _tr("Value"): instance.definition_id},
                    {
                        _tr("Property"): _tr("Resolved version"),
                        _tr("Value"): instance.resolved_version or instance.definition_version or "—",
                    },
                    {_tr("Property"): _tr("Graph revision"), _tr("Value"): project.graph_revision},
                ],
                width='stretch',
                hide_index=True,
            )

    def _render_selected_block_quick_card(
        self,
        project: ProjectGraph,
        view: GraphViewState,
        instance_id: str | None,
    ) -> None:
        st.markdown(f"#### ✏️ {_tr('Selected block editor')}")
        if not instance_id or instance_id not in project.instances:
            st.info(_tr("Select a block in the tree or on the graph."))
            return
        instance = project.instances[instance_id]
        definition = self.validator.resolve_definition(instance)
        st.markdown(f"**{instance_display_name(project, instance)}**")
        st.caption(
            _tr("{definition} · {block_type} · {mode} v{version} · {status}").format(
                definition=definition_display_name(definition) if definition else instance.definition_id,
                block_type=f"`{definition.block_type if definition else 'block'}`",
                mode=instance.version_mode,
                version=instance.definition_version or instance.resolved_version or "?",
                status=instance.status,
            )
        )
        effective_config = deep_merge(definition.default_config, instance.local_overrides) if definition else {}
        preview = build_block_preview(definition.implementation if definition else "passthrough", effective_config)
        summary = list(preview.get("summary") or [])[:4]
        if summary:
            columns = st.columns(len(summary))
            for column, item in zip(columns, summary):
                column.metric(str(item.get("label") or "—"), str(item.get("value") or "—"))
        st.info(
            _tr(
                "Click Open block editor to change this instance with its dedicated user-friendly form. The JSON contract stays hidden in expert tools."
            )
        )
        if st.button(
            f"✏️ {_tr('Open block editor')}",
            key=self._k(f"open-dialog::{project.project_id}::{instance.instance_id}"),
            type="primary",
            width='stretch',
        ):
            self._select_instance(
                project,
                view,
                instance.instance_id,
                source="quick-card-editor",
                action="edit",
                open_dialog=True,
            )
            self._rerun()

    def _render_requested_add_dialog(self, project: ProjectGraph, view: GraphViewState) -> None:
        """Render a visible add-block wizard next to the graphical canvas.

        The previous implementation only changed an inline section positioned
        above the canvas.  When the user clicked Add while scrolled to a large
        graph, Streamlit kept the scroll position and the action looked like a
        no-op.  This dialog makes the operation immediate and also opens the
        newly added block's dedicated editor after persistence.
        """

        if self.read_only or not bool(self.state.get(self._add_dialog_state_key(project.project_id), False)):
            return

        dialog_factory = getattr(st, "dialog", None)
        if not callable(dialog_factory):
            st.warning(
                _tr(
                    "The modal add-block wizard is unavailable in this Streamlit build. The same wizard is shown inline below."
                )
            )
            with st.expander(f"＋ {_tr('Add a block to the project')}", expanded=True):
                self._render_palette(project, view, close_after_add=True)
                if st.button(
                    _tr("Close add-block wizard"),
                    key=self._k(f"close-add-inline::{project.project_id}"),
                    width='stretch',
                ):
                    self._close_add_dialog(project.project_id)
                    self._rerun()
            return

        def _dismiss() -> None:
            self._close_add_dialog(project.project_id)

        @dialog_factory(
            f"＋ {_tr('Add a block to the project')}",
            width="large",
            on_dismiss=_dismiss,
        )
        def _dialog() -> None:
            st.caption(
                _tr(
                    "Choose a reusable definition, decide where it belongs and connect only type-compatible ports. The graph is changed atomically."
                )
            )
            self._render_palette(project, view, close_after_add=True)
            st.divider()
            if st.button(
                _tr("Cancel"),
                key=self._k(f"cancel-add-dialog::{project.project_id}"),
                width='stretch',
            ):
                self._close_add_dialog(project.project_id)
                self._rerun()

        _dialog()

    def _render_requested_instance_dialog(self, project: ProjectGraph, view: GraphViewState) -> None:
        """Render the selected block's dedicated editor in a large modal."""

        if self.read_only:
            return
        state_key = self._instance_dialog_state_key(project.project_id)
        instance_id = str(self.state.get(state_key, "") or "").strip()
        if not instance_id:
            return
        instance = project.instances.get(instance_id)
        if instance is None:
            self._close_instance_dialog(project.project_id)
            return

        dialog_factory = getattr(st, "dialog", None)
        if not callable(dialog_factory):
            st.warning(
                _tr(
                    "Modal editor is unavailable in this Streamlit build. The same dedicated editor is shown inline below."
                )
            )
            with st.expander(f"✏️ {_tr('Edit')} — {instance_display_name(project, instance)}", expanded=True):
                self._render_inspector(project, view, instance_id=instance_id)
            return

        def _dismiss() -> None:
            self._close_instance_dialog(project.project_id)

        @dialog_factory(
            f"{_tr('Edit block')}: {instance_display_name(project, instance)}",
            width="large",
            on_dismiss=_dismiss,
        )
        def _dialog() -> None:
            st.caption(
                _tr(
                    "This window edits one project instance with the dedicated editor for its block type. Changes are saved to the same ProjectGraph."
                )
            )
            self._render_inspector(project, view, instance_id=instance_id)
            st.divider()
            if st.button(
                _tr("Close editor"),
                key=self._k(f"close-dialog::{project.project_id}::{instance.instance_id}"),
                width='stretch',
            ):
                self._close_instance_dialog(project.project_id)
                self._rerun()

        _dialog()

    def _render_read_only_graph(
        self,
        project: ProjectGraph,
        view: GraphViewState,
        graph_mode: GraphMode,
        nodes: list[dict[str, Any]],
        edges: list[dict[str, Any]],
        token: Any,
        *,
        execution_view: bool = False,
    ) -> None:
        if execution_view:
            st.info(
                _tr(
                    "Execution view is read-only. Use Edit graph and blocks or Edit table, tree and friendly forms in the left project menu to change the project."
                )
            )
        else:
            st.info(
                _tr(
                    "This ready project is shown in protected mode. You can run it, inspect results and create a working copy in Project workspace."
                )
            )
        canvas_height = st.select_slider(
            _tr("Canvas height"),
            options=[820, 980, 1040, 1160, 1280],
            value=980,
            key=self._k(f"read-only-canvas-height::{project.project_id}"),
        )
        locale_before_graph = get_lang()
        self.state.set("blocks.graph_locale_guard", locale_before_graph)
        if graph_available():
            event = render_graph_component(
                project_id=project.project_id,
                graph_revision=project.graph_revision,
                selection_epoch=token.selection_epoch if token else 0,
                view_revision=view.view_revision,
                mode=str(graph_mode),
                nodes=nodes,
                edges=edges,
                selected_node_id=token.node_id if token else None,
                selected_edge_id=self.state.get("blocks.active_edge_id", None),
                viewport=view.viewport.model_dump(mode="json"),
                labels=self._graph_labels(),
                editable=False,
                height=int(canvas_height),
                key=self._k(f"read-only-graph::{project.project_id}"),
            )
            self._handle_graph_event(event, project, view)
            self._restore_graph_locale(locale_before_graph)
        else:
            st.warning(_tr("Graphical layer is unavailable; the project can still be inspected below."))
            st.code(graph_diagnostic())
        tree_col, detail_col = st.columns([0.52, 2.28], gap="large")
        with tree_col:
            self._render_tree(project, view)
        with detail_col:
            current = self.selection.token()
            instance = project.instances.get(current.node_id) if current and current.node_id else None
            if instance is None:
                st.caption(_tr("Select a project step to inspect its definition and status."))
            else:
                self._render_read_only_instance_detail(project, instance)
        self._render_exports(project, view)
        if graph_mode == GraphMode.LINEAGE or self.mode == "lineage":
            self._render_lineage(self.projects.get(project.project_id) or project)

    def _render_exports(self, project: ProjectGraph, view: GraphViewState) -> None:
        with st.expander(f"⬇ {_tr('Export graph')}", expanded=False):
            c1, c2, c3, c4 = st.columns(4)
            c1.download_button(
                _tr("JSON"),
                self.exporter.to_json(project, view),
                file_name=f"{project.project_id}.json",
                mime="application/json",
                key=self._k(f"export-json::{project.project_id}"),
            )
            c2.download_button(
                _tr("Mermaid"),
                self.exporter.to_mermaid(project),
                file_name=f"{project.project_id}.mmd",
                mime="text/plain",
                key=self._k(f"export-mermaid::{project.project_id}"),
            )
            c3.download_button(
                _tr("DOT"),
                self.exporter.to_dot(project),
                file_name=f"{project.project_id}.dot",
                mime="text/vnd.graphviz",
                key=self._k(f"export-dot::{project.project_id}"),
            )
            c4.download_button(
                _tr("SVG"),
                self.exporter.to_svg(project, view),
                file_name=f"{project.project_id}.svg",
                mime="image/svg+xml",
                key=self._k(f"export-svg::{project.project_id}"),
            )

    def render(self, **_: Any) -> None:
        if getattr(self, "_bootstrap_access_error", None) is not None:
            st.warning(
                _tr(
                    "The built-in sample catalog could not be refreshed because storage is locked or read-only. Existing readable content remains available."
                )
            )
            with st.expander(_tr("Sample-catalog storage error"), expanded=False):
                st.write(
                    f"{self._bootstrap_access_error.__class__.__name__}: {self._bootstrap_access_error}"
                )
        if not self.embedded:
            st.header(f"🕸️ {_tr('Projects as block graphs')}")
            st.caption(
                _tr(
                    "There is one project model only. The tree, canvas, inspector, runtime and artifact registry read the same ProjectGraph."
                )
            )
        if self.mode == "map":
            self._render_project_map(self.requested_project_id)
            return
        if self.show_create and not self.embedded:
            self._create_project()
        if not self.embedded and self.mode in {"all", "ready", "templates"}:
            self._render_project_catalog(self._project_pool())
        project, view = self._select_project()
        if project is None or view is None:
            return
        if not self.embedded:
            st.subheader(f"{project.icon} {project_display_name(project)}")
            st.caption(
                _tr("{description} · {project_id} · revision {revision} · {status}").format(
                    description=project.description,
                    project_id=f"`{project.project_id}`",
                    revision=project.graph_revision,
                    status=project.status,
                )
            )
        else:
            if self.mode == "run":
                st.caption(
                    _tr(
                        "Executing project revision {revision}. This screen does not edit the ProjectGraph."
                    ).format(revision=project.graph_revision)
                )
            else:
                st.caption(
                    _tr("Editing project revision {revision}. All changes are saved in the same ProjectGraph.").format(
                        revision=project.graph_revision
                    )
                )
        if self.mode == "published_forms":
            self._render_published_forms(self.projects.get(project.project_id) or project)
            return
        if self.mode == "run":
            # A published form is the primary user-facing result of a form
            # project. Keep it above execution history and report previews so
            # users never need to search below a large final report artifact.
            # Before the first run this section offers a direct publish action.
            current_project = self.projects.get(project.project_id) or project
            self._render_published_forms(current_project)
            # Form submission can synchronously resume the workflow and update
            # instance/project statuses.  Never render the rest of the route
            # from the pre-submit object captured at the beginning of this
            # Streamlit pass.
            current_project = self.projects.get(project.project_id) or current_project
            st.divider()
            self._render_run_controls(current_project)
            st.divider()
            execution = self._current_execution(project.project_id)
            render_project_result_gallery(
                project=current_project,
                artifact_repository=self.artifacts,
                project_repository=self.projects,
                codec=self.codec,
                execution=execution,
                key_prefix=self._k(f"run-gallery::{project.project_id}"),
                title=_tr("Current reports, charts and results"),
            )
            st.divider()
            nodes, edges = self.projection.build(current_project, view, execution)
            token = self.selection.token()
            self.state.set("blocks.graph_locale_guard", get_lang())
            st.markdown(f"### ▶ {_tr('Execution graph (read-only)')}")
            self._render_read_only_graph(
                current_project,
                view,
                GraphMode.EXECUTION,
                nodes,
                edges,
                token,
                execution_view=True,
            )
            return

        # In the project workspace every responsibility has its own sibling
        # route in the existing left menu.  Embedded editing is therefore
        # always DESIGN, the Run route is always EXECUTION (handled above),
        # and the Lineage route is always LINEAGE.  The old standalone panel
        # may still expose the three-way selector for diagnostics.
        if self.embedded:
            graph_mode = GraphMode.LINEAGE if self.mode == "lineage" else GraphMode.DESIGN
        else:
            graph_mode = self._mode_selector()
        execution = self._current_execution(project.project_id)
        nodes, edges = self.projection.build(project, view, execution if graph_mode != GraphMode.DESIGN else None)
        token = self.selection.token()
        # A graph callback is allowed to change project/view selection only.
        # Keep the language chosen by the user outside the graph component.
        self.state.set("blocks.graph_locale_guard", get_lang())

        if self.read_only:
            self._render_read_only_graph(project, view, graph_mode, nodes, edges, token)
            return

        if self.interface_mode is not None:
            interface = self.interface_mode
            st.caption(
                {
                    "canvas": _tr("Large graphical canvas"),
                    "forms": _tr("Table, tree and friendly forms"),
                }[interface]
            )
        else:
            interface = st.radio(
                _tr("Project editing interface"),
                ["canvas", "forms"],
                horizontal=True,
                format_func=lambda value: {
                    "canvas": _tr("Large graphical canvas"),
                    "forms": _tr("Table, tree and friendly forms"),
                }[value],
                key=self._k(f"project-editor-interface::{project.project_id}"),
                help=_tr("Both interfaces edit the same ProjectGraph and stay synchronized."),
            )

        if interface == "canvas":
            st.info(
                _tr(
                    "The project structure editor is always visible above the canvas. Add, edit, connect, duplicate or remove blocks there; use the large graph below to move nodes and drag typed connections."
                )
            )
            self._render_project_structure_editor(
                project,
                view,
                key_scope="canvas",
                editor_presentation="dialog",
            )
            # All structural actions rerun after persistence. Re-read before
            # projecting the canvas so a natural rerun always reflects the
            # latest canonical graph revision.
            project = self.projects.get(project.project_id) or project
            view = self.projects.get_view(project.project_id) or view
            execution = self._current_execution(project.project_id)
            nodes, edges = self.projection.build(
                project,
                view,
                execution if graph_mode != GraphMode.DESIGN else None,
            )
            st.divider()
            toolbar_left, toolbar_right = st.columns([3, 1])
            with toolbar_left:
                st.markdown(f"### 🕸️ {_tr('Interactive project canvas')}")
                st.caption(
                    _tr(
                        "Drag a node to move it. Drag from an output port at the bottom to a compatible input port at the top. Click a node to select and edit it. Use the canvas Add, Connections, Duplicate and Remove buttons for direct operations."
                    )
                )
            with toolbar_right:
                canvas_height = st.select_slider(
                    _tr("Canvas height"),
                    options=[820, 980, 1040, 1160, 1280],
                    value=1040,
                    key=self._k(f"canvas-height::{project.project_id}"),
                )
            locale_before_graph = get_lang()
            self.state.set("blocks.graph_locale_guard", locale_before_graph)
            if graph_available():
                token = self.selection.token()
                event = render_graph_component(
                    project_id=project.project_id,
                    graph_revision=project.graph_revision,
                    selection_epoch=(token.selection_epoch if token else 0),
                    view_revision=view.view_revision,
                    mode=str(graph_mode),
                    nodes=nodes,
                    edges=edges,
                    selected_node_id=(token.node_id if token else None),
                    selected_edge_id=self.state.get("blocks.active_edge_id", None),
                    viewport=view.viewport.model_dump(mode="json"),
                    labels=self._graph_labels(),
                    editable=True,
                    height=int(canvas_height),
                    key=self._k(f"graph-component::{project.project_id}"),
                )
                self._handle_graph_event(event, project, view)
                self._restore_graph_locale(locale_before_graph)
            else:
                st.warning(
                    _tr(
                        "Graphical layer is unavailable. The project structure editor above remains fully functional for adding, editing, connecting and removing blocks."
                    )
                )
                st.code(graph_diagnostic())
            diagnostic = self.state.get("blocks.last_graph_diagnostic", "")
            if diagnostic:
                st.caption(diagnostic)
            st.caption(
                _tr(
                    "Node positions are presentation state only. Business configuration and connections are stored in the canonical ProjectGraph."
                )
            )
            # Add/edit dialogs are rendered once after the canvas.  This avoids
            # duplicate widget keys and means canvas actions remain visible at
            # the current scroll position instead of silently opening a form
            # above a large graph.
            current_project = self.projects.get(project.project_id) or project
            current_view = self.projects.get_view(project.project_id) or view
            # Streamlit allows one modal dialog per script run. Give the add
            # wizard priority; after a successful add it closes itself, stores
            # the new instance as the selected node and requests the dedicated
            # instance editor on the following full rerun.
            if bool(self.state.get(self._add_dialog_state_key(current_project.project_id), False)):
                self._render_requested_add_dialog(current_project, current_view)
            else:
                self._render_requested_instance_dialog(current_project, current_view)
        else:
            st.info(
                _tr(
                    "This mode offers complete project editing without the graphical component. The always-visible structure editor below adds, edits, connects, duplicates and removes project blocks."
                )
            )
            self._render_project_structure_editor(
                project,
                view,
                key_scope="forms",
                editor_presentation="inline",
            )

        self._render_exports(project, view)
        # Execution controls belong to the dedicated Run project route.  Keep
        # them only for the legacy standalone diagnostic panel, never inside
        # the embedded graphical or form editor.
        if not self.embedded and graph_mode == GraphMode.EXECUTION and self.mode != "run":
            self._render_run_controls(self.projects.get(project.project_id) or project)
        if graph_mode == GraphMode.LINEAGE or self.mode == "lineage":
            self._render_lineage(self.projects.get(project.project_id) or project)
