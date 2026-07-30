from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import streamlit as st

from ankieterm_blocks.ai_assistance import CONTEXT_SCOPES, MODE_LABELS
from ankieterm_blocks.ai_demo import evaluate_ai_demo_readiness
from ankieterm_blocks.graph import GraphExporter, GraphValidator, SelectionCoordinator
from ankieterm_blocks.models import (
    DefinitionStatus,
    ProjectGraph,
    ProjectVisibility,
    RuntimeStatus,
)
from ankieterm_blocks.project_management import ProjectCatalogEntry, ProjectManager
from ankieterm_blocks.runtime import ArtifactCodec
from ankieterm_blocks.samples import ensure_samples_installed
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)
from core.app_state import AppState
from core.ai_provider_config import (
    provider_snapshot,
    resolve_ai_env_path,
    save_ai_provider_configuration,
)
from core.i18n import _tr
from core.entity_i18n import instance_display_name, project_display_description, project_display_name
from ui.panels.base_panel import BasePanel
from ui.panels.artifact_gallery import render_project_result_gallery
from ui.panels.project_graph_panel import ProjectGraphPanel


class ProjectWorkspacePanel(BasePanel):
    """Full-width editor for one actual ``ProjectGraph``.

    Stored projects are selected from the existing application menu, exactly
    like reusable block definitions.  This panel never renders a second project
    catalog in the page body: the body is reserved for metadata, graph editing,
    execution, artifacts and lineage of the selected project.
    """

    key = "project-workspace"

    _SELECTED_KEY = "blocks.project_workspace.selected_id"
    _MODE_KEY = "blocks.project_workspace.mode"

    def __init__(
        self,
        state: Any = None,
        selected_project_id: str | None = None,
        route_mode: str = "project",
        workspace_view: str | None = None,
        instance_id: str | None = None,
    ) -> None:
        super().__init__(state=state or AppState.instance(), instance_id=instance_id)
        normalized_mode = str(route_mode or "project").strip().casefold()
        self.route_mode = normalized_mode if normalized_mode in {"project", "create", "import", "empty"} else "project"
        self.requested_project_id = str(selected_project_id or "").strip() or None
        normalized_view = str(workspace_view or "").strip().casefold()
        self.requested_view = (
            normalized_view
            if normalized_view in {"overview", "publication", "graph", "forms", "published_forms", "run", "results", "lineage", "map"}
            else None
        )
        self.paths = PlatformPaths()
        self.library = LibraryRepository(self.paths)
        self.projects = ProjectRepository(self.paths)
        self.artifacts = ArtifactRepository(self.projects)
        self.executions = ExecutionRepository(self.projects)
        self.codec = ArtifactCodec(self.artifacts)
        self.manager = ProjectManager(self.library, self.projects, self.artifacts, self.executions)
        self.validator = GraphValidator(self.library, self.projects)
        self.exporter = GraphExporter(self.library)
        self.selection = SelectionCoordinator(self.state)
        self._bootstrap_access_error: OSError | None = None
        self._bootstrap_access_issues: list[dict[str, str]] = []
        self._bootstrap_access_issues.extend(list(getattr(self.paths, "initialization_errors", []) or []))
        self._bootstrap_access_issues.extend(list(getattr(self.library, "initialization_errors", []) or []))
        try:
            ensure_samples_installed(self.library, self.projects)
        except OSError as exc:
            # Displaying an existing project must not fail merely because the
            # built-in sample catalog cannot be refreshed in a read-only or
            # temporarily locked installation directory.  Existing projects
            # remain usable and the precise storage problem is shown in-body.
            self._bootstrap_access_error = exc
            self._bootstrap_access_issues.append(
                {
                    "operation": "refresh built-in sample catalog",
                    "path": self._access_path(exc),
                    "error_type": exc.__class__.__name__,
                    "message": str(exc) or repr(exc),
                }
            )
        try:
            self.state.set_persistent(self._SELECTED_KEY, True)
        except Exception:
            pass

    def _k(self, suffix: str) -> str:
        return f"{getattr(self, '_key_slot', self._instance_id)}::{suffix}"

    @staticmethod
    def _is_access_error(exc: BaseException) -> bool:
        return isinstance(exc, PermissionError) or getattr(exc, "errno", None) in {1, 13} or getattr(
            exc, "winerror", None
        ) in {5, 32, 33}

    @staticmethod
    def _access_path(exc: BaseException) -> str:
        values = [getattr(exc, "filename", None), getattr(exc, "filename2", None)]
        return " → ".join(str(value) for value in values if value)

    def _render_storage_access_error(self, exc: BaseException, *, operation: str) -> None:
        path = self._access_path(exc)
        st.error(
            _tr(
                "Ankieterm could not access project storage while {operation}. The workspace was kept intact and no project data was changed.",
                operation=operation,
            )
        )
        if path:
            st.code(path, language=None)
        st.caption(
            _tr(
                "Close another Ankieterm/Streamlit process using the same Projects_Graph directory, close an open report or spreadsheet if it locks a result file, and verify that the application directory is writable. You can also set ANKIETERM_HOME to a writable folder."
            )
        )
        with st.expander(_tr("Storage diagnostics"), expanded=False):
            st.write(f"{exc.__class__.__name__}: {exc}")
            st.code(
                "\n".join(
                    [
                        f"ANKIETERM_HOME={self.paths.base}",
                        f"BlockLibrary={self.paths.library}",
                        f"Projects_Graph={self.paths.projects}",
                    ]
                ),
                language=None,
            )
        if st.button(
            _tr("Retry project workspace"),
            key=self._k(f"retry-storage::{operation}"),
            width='stretch',
        ):
            self._rerun()

    def _render_nonfatal_access_warnings(self) -> None:
        issues = self.projects.access_errors(clear=True)
        if not issues:
            return
        st.warning(
            _tr(
                "Some project files or directories were temporarily inaccessible. Other readable projects remain available."
            )
        )
        with st.expander(_tr("Inaccessible project-storage items"), expanded=False):
            st.dataframe(list(issues), width='stretch', hide_index=True)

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

    def _menu_layout_name(self) -> str:
        return str(self.state.get("ui.layout_name", "admin") or "admin")

    def _navigate_to_project(self, project_id: str, view: str = "overview") -> None:
        """Route the existing application menu to one project function.

        Project discovery and project functions live in the existing left
        application menu.  Routing to a concrete child keeps the body free for
        the selected editor instead of rendering a second project navigator.
        """

        normalized = str(view or "overview").strip().casefold()
        if normalized not in {"overview", "publication", "graph", "forms", "published_forms", "run", "results", "lineage", "map"}:
            normalized = "overview"
        st.session_state[f"__menu_sel_key__::{self._menu_layout_name()}"] = (
            f"projects.project.{project_id}.{normalized}"
        )

    def _navigate_to_create(self) -> None:
        st.session_state[f"__menu_sel_key__::{self._menu_layout_name()}"] = "projects.create"

    def _select(
        self,
        project_id: str,
        *,
        source: str = "project-workspace",
        navigate: bool = False,
        reset_view: bool = True,
        target_view: str = "overview",
    ) -> ProjectGraph | None:
        project = self.projects.get(project_id)
        if project is None:
            return None
        view = self.projects.get_view(project_id) or self.exporter.auto_layout(project)
        self.state.set(self._SELECTED_KEY, project_id)
        if reset_view:
            self.state.set(self._MODE_KEY, "overview")
        self.selection.select(
            project_id=project_id,
            node_id=None,
            graph_revision=project.graph_revision,
            view_revision=view.view_revision,
            source=source,
        )
        if navigate:
            self._navigate_to_project(project_id, target_view)
        return project

    def _selected_id(self, entries: list[ProjectCatalogEntry]) -> str | None:
        ids = [entry.project.project_id for entry in entries]
        requested = self.requested_project_id
        persisted = str(self.state.get(self._SELECTED_KEY, "") or "")
        token = self.selection.token()
        if requested in ids:
            selected = requested
        elif persisted in ids:
            selected = persisted
        elif token and token.project_id in ids:
            selected = token.project_id
        else:
            working = next(
                (entry.project.project_id for entry in entries if not entry.is_template and not entry.is_archived),
                None,
            )
            selected = working or (ids[0] if ids else None)
        if selected:
            if persisted != selected:
                self._select(selected, source="project-menu", navigate=False, reset_view=True)
            else:
                self.state.set(self._SELECTED_KEY, selected)
        return selected

    def _render_import(self) -> None:
        st.subheader(f"⇧ {_tr('Import project')}")
        st.caption(
            _tr(
                "Import creates an independent working ProjectGraph. Existing stored projects remain available in the left menu."
            )
        )
        uploaded = st.file_uploader(
            _tr("Project JSON or YAML"),
            type=["json", "yaml", "yml"],
            key=self._k("project-import-file"),
        )
        imported_name = st.text_input(
            _tr("Name of imported working copy"),
            key=self._k("project-import-name"),
        )
        action_col, cancel_col = st.columns([2, 1])
        if action_col.button(
            _tr("Import as new project"),
            key=self._k("project-import-submit"),
            disabled=uploaded is None,
            type="primary",
            width='stretch',
        ):
            try:
                raw = uploaded.getvalue() if uploaded is not None else b""
                suffix = Path(str(getattr(uploaded, "name", "project.json"))).suffix.casefold()
                if suffix in {".yaml", ".yml"}:
                    try:
                        import yaml  # type: ignore
                    except Exception as exc:  # pragma: no cover - optional dependency
                        raise RuntimeError(_tr("YAML import requires PyYAML.")) from exc
                    payload: Any = yaml.safe_load(raw.decode("utf-8-sig"))
                else:
                    payload = raw
                project = self.manager.import_bundle(payload, name=imported_name.strip() or None)
                self._select(project.project_id, source="project-import", navigate=True)
                st.success(_tr("Project imported as an independent working copy."))
                self._rerun()
            except Exception as exc:
                st.error(str(exc))
        if cancel_col.button(_tr("Cancel"), key=self._k("cancel-import"), width='stretch'):
            selected = str(self.state.get(self._SELECTED_KEY, "") or "")
            if selected and self.projects.get(selected) is not None:
                self._navigate_to_project(selected)
            else:
                first = next(iter(self.projects.list_projects(include_archived=True)), None)
                if first is not None:
                    self._navigate_to_project(first.project_id)
                else:
                    self._navigate_to_create()
            self._rerun()

    def _render_create(self, entries: list[ProjectCatalogEntry]) -> None:
        st.subheader(f"＋ {_tr('Create new project')}")
        templates = [entry for entry in entries if entry.is_template and not entry.is_archived]
        source_options = ["__blank__", *[entry.project.project_id for entry in templates]]
        source_id = st.selectbox(
            _tr("Start from"),
            source_options,
            format_func=lambda value: (
                _tr("Empty ProjectGraph")
                if value == "__blank__"
                else next(project_display_name(entry.project) for entry in templates if entry.project.project_id == value)
            ),
            key=self._k("create-source"),
        )
        source = next((entry.project for entry in templates if entry.project.project_id == source_id), None)
        default_name = _tr("New block project") if source is None else _tr("{name} — working project", name=project_display_name(source))
        with st.form(self._k("create-project-form")):
            name = st.text_input(_tr("Project name"), value=default_name)
            description = st.text_area(
                _tr("Description"),
                value=(_tr("The project is a graph of reusable block instances.") if source is None else project_display_description(source)),
            )
            tags = st.text_input(_tr("Tags"), value="" if source is None else ", ".join(source.tags))
            icon = st.text_input(_tr("Icon"), value="🧩" if source is None else source.icon, max_chars=4)
            submitted = st.form_submit_button(_tr("Create working project"), type="primary")
        cancel_col, _ = st.columns([1, 3])
        if cancel_col.button(_tr("Cancel"), key=self._k("cancel-create"), width='stretch'):
            selected = str(self.state.get(self._SELECTED_KEY, "") or "")
            if selected and self.projects.get(selected) is not None:
                self._navigate_to_project(selected)
            else:
                first = next(iter(self.projects.list_projects(include_archived=True)), None)
                if first is not None:
                    self._navigate_to_project(first.project_id)
            self._rerun()
        if submitted:
            try:
                parsed_tags = [item.strip() for item in tags.split(",") if item.strip()]
                if source is None:
                    project = self.manager.create_blank(
                        name=name,
                        description=description,
                        tags=parsed_tags,
                        icon=icon,
                    )
                else:
                    project = self.manager.duplicate(source.project_id, name=name, description=description)
                    project = self.manager.update_metadata(
                        project.project_id,
                        name=name,
                        description=description,
                        tags=parsed_tags,
                        icon=icon,
                    )
                self._select(project.project_id, source="project-create", navigate=True)
                st.success(_tr("Working project created."))
                self._rerun()
            except Exception as exc:
                st.error(str(exc))

    def _render_health(self, entry: ProjectCatalogEntry) -> None:
        health = entry.health
        c1, c2, c3, c4 = st.columns(4)
        c1.metric(_tr("Status"), f"{health.badge} {health.label}")
        c2.metric(_tr("Steps"), len(entry.project.instances))
        c3.metric(_tr("Runs"), entry.run_count)
        c4.metric(_tr("Artifacts"), entry.artifact_count)
        if health.reasons:
            if health.status in {RuntimeStatus.BLOCKED, RuntimeStatus.FAILED}:
                st.error("\n".join(f"• {item}" for item in health.reasons))
            elif health.status == RuntimeStatus.WAITING:
                st.info("\n".join(f"• {item}" for item in health.reasons))
            elif health.status == RuntimeStatus.STALE:
                st.warning("\n".join(f"• {item}" for item in health.reasons))
            else:
                st.caption(" · ".join(health.reasons))

    def _render_ai_demo_readiness(self, project: ProjectGraph) -> None:
        """Show and configure the real external-AI prerequisite for AI demos.

        Report-template quality and live model quality are deliberately shown as
        different concepts.  A project marked as an AI demo never presents a
        deterministic fallback as evidence of external-model quality.
        """

        readiness = evaluate_ai_demo_readiness(project)
        if not readiness.is_ai_example:
            return

        st.markdown(f"#### 🧠 {_tr('Live AI demonstration readiness')}")
        st.caption(
            _tr(
                "This project is intended to evaluate a configured external AI provider. "
                "Its Report Quality score measures the report template and evidence rules, not the quality of a model response."
            )
        )
        c1, c2, c3, c4 = st.columns(4)
        c1.metric(_tr("AI demo mode"), _tr("External AI required") if readiness.requires_external_provider else _tr("AI optional"))
        c2.metric(_tr("Provider"), readiness.provider or "disabled")
        c3.metric(_tr("Model"), readiness.model or "—")
        c4.metric(_tr("Readiness"), _tr("READY") if readiness.configured else _tr("CONFIGURATION REQUIRED"))

        if readiness.configured:
            st.success(
                _tr(
                    "External AI is configured for this project. The report runtime and block-level Generate actions may use {provider} / {model}.",
                    provider=readiness.provider,
                    model=readiness.model or "—",
                )
            )
        else:
            st.error(
                _tr(
                    "This AI demonstration is blocked until an external provider is configured. "
                    "It will not silently replace AI with the deterministic local method."
                )
            )
            st.caption(readiness.detail)

        try:
            snapshot = provider_snapshot(resolve_ai_env_path())
        except Exception as exc:
            st.error(_tr("The AI provider configuration could not be read: {error}", error=exc))
            return

        with st.expander(
            f"🔑 {_tr('Configure and verify the external AI provider')}",
            expanded=not readiness.configured,
        ):
            st.caption(
                _tr(
                    "The configuration is global for the whole Ankieterm installation. Credentials are stored only in .env or the process environment and are never copied into a project."
                )
            )
            provider_options = ["openai", "ollama"]
            provider_default = snapshot.provider if snapshot.provider in provider_options else "openai"
            provider = st.selectbox(
                _tr("AI provider"),
                provider_options,
                index=provider_options.index(provider_default),
                key=self._k(f"ai-demo-provider::{project.project_id}"),
            )
            model = st.text_input(
                _tr("Model"),
                value=snapshot.model or ("gpt-4.1-mini" if provider == "openai" else "llama3.1:8b"),
                key=self._k(f"ai-demo-model::{project.project_id}"),
            )
            temperature = st.slider(
                _tr("Temperature"),
                min_value=0.0,
                max_value=2.0,
                value=float(snapshot.temperature),
                step=0.05,
                key=self._k(f"ai-demo-temperature::{project.project_id}"),
            )
            api_key = ""
            base_url = snapshot.openai_base_url
            ollama_host = snapshot.ollama_host
            if provider == "openai":
                api_key = st.text_input(
                    _tr("OpenAI API key"),
                    value="",
                    type="password",
                    placeholder=_tr("Leave empty to keep the key already stored or supplied by the environment."),
                    key=self._k(f"ai-demo-api-key::{project.project_id}"),
                )
                base_url = st.text_input(
                    _tr("OpenAI-compatible base URL"),
                    value=snapshot.openai_base_url or "https://api.openai.com/v1",
                    key=self._k(f"ai-demo-base-url::{project.project_id}"),
                )
            else:
                ollama_host = st.text_input(
                    _tr("Ollama host"),
                    value=snapshot.ollama_host or "http://localhost:11434",
                    key=self._k(f"ai-demo-ollama-host::{project.project_id}"),
                )

            save_col, test_col = st.columns(2)
            if save_col.button(
                _tr("Save and activate this provider"),
                key=self._k(f"ai-demo-save-provider::{project.project_id}"),
                type="primary",
                width='stretch',
            ):
                try:
                    saved = save_ai_provider_configuration(
                        provider=provider,
                        model=str(model or "").strip(),
                        temperature=float(temperature),
                        openai_api_key=str(api_key or "").strip(),
                        openai_base_url=str(base_url or "").strip(),
                        ollama_host=str(ollama_host or "").strip(),
                        env_path=snapshot.env_path,
                    )
                    st.success(
                        _tr(
                            "AI provider settings were saved: {provider} / {model}.",
                            provider=saved.provider,
                            model=saved.model or "—",
                        )
                    )
                    self._rerun()
                except Exception as exc:
                    st.error(_tr("The AI provider settings could not be saved: {error}", error=exc))

            if test_col.button(
                _tr("Test the configured AI provider"),
                key=self._k(f"ai-demo-test-provider::{project.project_id}"),
                width='stretch',
            ):
                try:
                    from survey_studio.ai import AIService

                    service = AIService()
                    if not service.available:
                        raise RuntimeError(_tr("The provider is not available after configuration."))
                    with st.spinner(_tr("Testing a structured AI response...")):
                        plan = service.plan_block_configuration(
                            implementation="passthrough",
                            request=(
                                "Connectivity test. Return a short summary and no configuration changes. "
                                "Do not include secrets."
                            ),
                            current_config={"name": "ai-provider-test"},
                            config_schema={
                                "type": "object",
                                "properties": {"name": {"type": "string"}},
                                "additionalProperties": False,
                            },
                            context={"columns": [], "record_count": 0},
                        )
                    st.success(
                        _tr(
                            "The external AI provider returned a valid structured response: {summary}",
                            summary=str(plan.summary or "OK"),
                        )
                    )
                except Exception as exc:
                    st.error(_tr("The external AI provider test failed: {error}", error=exc))

        st.info(
            _tr(
                "After the provider is ready, open a block and use Generate → Review → Apply → Save to evaluate design assistance. "
                "Run project evaluates runtime AI in the Report block. No local fallback is accepted in these AI LIVE examples."
            )
        )

    def _render_project_ai_policy(self, project: ProjectGraph) -> None:
        st.markdown(f"#### 🤖 {_tr('Project assistance and AI policy')}")
        policy = dict(project.metadata.get("ai_policy") or {})
        modes = ["manual", "local", "ai_preferred", "ai_required"]
        scopes = list(CONTEXT_SCOPES)
        scope_labels = {
            "schema_only": _tr("Schema only — names, types and missing-value flags"),
            "profile": _tr("Compact profile — schema, counts and top categories"),
            "sample_values": _tr("Profile plus five sample rows — explicit opt-in"),
        }
        st.caption(
            _tr(
                "This is the default for blocks whose assistance mode is Inherit the project default. Every block can override it explicitly, and no AI call is made merely because a provider is configured."
            )
        )
        with st.form(self._k(f"project-ai-policy::{project.project_id}")):
            c1, c2 = st.columns(2)
            mode = c1.selectbox(
                _tr("Default assistance mode"),
                modes,
                index=modes.index(str(policy.get("mode") or "manual")) if str(policy.get("mode") or "manual") in modes else 0,
                format_func=lambda value: _tr(MODE_LABELS[value]),
            )
            scope = c2.selectbox(
                _tr("Default AI context"),
                scopes,
                index=scopes.index(str(policy.get("context_scope") or "profile")) if str(policy.get("context_scope") or "profile") in scopes else 1,
                format_func=lambda value: scope_labels[value],
            )
            if scope == "sample_values":
                st.warning(
                    _tr(
                        "This option permits five sample rows to be sent to a configured external provider. Do not use it for confidential or personal data without an appropriate processing basis."
                    )
                )
            submit = st.form_submit_button(_tr("Save project assistance policy"), type="primary")
        if submit:
            try:
                self.manager.update_ai_policy(
                    project.project_id,
                    mode=mode,
                    context_scope=scope,
                )
                st.success(_tr("Project assistance policy saved."))
                self._rerun()
            except Exception as exc:
                st.error(str(exc))

    def _render_publication(self, project: ProjectGraph) -> None:
        st.markdown(f"#### {_tr('Publication and revisions')}")
        try:
            releases = self.projects.list_releases(project.project_id)
        except OSError as exc:
            if not self._is_access_error(exc):
                raise
            self._render_storage_access_error(exc, operation=_tr("reading publication history"))
            releases = []
        c1, c2, c3, c4 = st.columns(4)
        c1.metric(_tr("Publication status"), str(project.publication_status))
        c2.metric(_tr("Visibility"), str(project.visibility))
        c3.metric(_tr("Published revision"), f"r{project.release_revision}" if project.release_revision else "—")
        c4.metric(_tr("Internal graph revision"), project.graph_revision)

        if project.publication_status == DefinitionStatus.PUBLISHED:
            st.success(
                _tr(
                    "Published as {label} from graph revision {revision}.",
                    label=project.release_label or f"r{project.release_revision}",
                    revision=project.published_graph_revision if project.published_graph_revision is not None else project.graph_revision,
                )
            )
            if project.publication_note:
                st.caption(project.publication_note)
            if st.button(
                _tr("Start a new draft from the published project"),
                key=self._k(f"project-start-draft::{project.project_id}"),
                width='stretch',
            ):
                try:
                    self.manager.mark_project_draft(
                        project.project_id,
                        reason="A new draft was explicitly started after publication.",
                    )
                    self._rerun()
                except Exception as exc:
                    st.error(str(exc))
        elif project.release_revision:
            st.info(
                _tr(
                    "This project is a draft based on published revision r{revision}. Changes are not public until a new revision is published.",
                    revision=project.release_revision,
                )
            )
        else:
            st.info(_tr("The project has not been published yet. It is currently a draft."))

        if project.status != RuntimeStatus.ARCHIVED:
            next_revision = max((item.revision for item in releases), default=0) + 1
            with st.expander(_tr("Publish a new immutable project revision"), expanded=project.publication_status != DefinitionStatus.PUBLISHED):
                with st.form(self._k(f"publish-project::{project.project_id}")):
                    visibility = st.selectbox(
                        _tr("Project visibility"),
                        list(ProjectVisibility),
                        index=list(ProjectVisibility).index(project.visibility),
                        format_func=lambda value: {
                            ProjectVisibility.PRIVATE: _tr("Private"),
                            ProjectVisibility.INTERNAL: _tr("Internal — visible in this Ankieterm installation"),
                            ProjectVisibility.PUBLIC: _tr("Public — available for public outputs and export"),
                        }[value],
                    )
                    label = st.text_input(
                        _tr("Revision label"),
                        value=f"r{next_revision}",
                        help=_tr("Examples: r3, 1.0, 2026-Q3. The numeric revision is assigned automatically."),
                    )
                    published_by = st.text_input(
                        _tr("Published by"),
                        value=project.published_by or "Edward Szczypka",
                    )
                    note = st.text_area(
                        _tr("Release note"),
                        value="",
                        placeholder=_tr("Describe what changed and what this revision is intended for."),
                    )
                    require_ready = st.checkbox(
                        _tr("Require a successful READY execution before publication"),
                        value=True,
                    )
                    submit = st.form_submit_button(
                        _tr("Publish project revision"),
                        type="primary",
                        width='stretch',
                    )
                if submit:
                    try:
                        saved, release = self.manager.publish_project(
                            project.project_id,
                            visibility=visibility,
                            label=label,
                            note=note,
                            published_by=published_by,
                            require_ready=require_ready,
                        )
                        self._select(saved.project_id, source="project-publication", navigate=True)
                        st.success(
                            _tr(
                                "Published immutable revision r{revision}: {label}",
                                revision=release.revision,
                                label=release.label,
                            )
                        )
                        self._rerun()
                    except Exception as exc:
                        st.error(str(exc))

        if releases:
            st.markdown(f"##### {_tr('Publication history')}")
            st.dataframe(
                [
                    {
                        _tr("Revision"): f"r{item.revision}",
                        _tr("Label"): item.label,
                        _tr("Visibility"): str(item.visibility),
                        _tr("Graph revision"): item.graph_revision,
                        _tr("Published"): item.published_at,
                        _tr("Published by"): item.published_by or "—",
                        _tr("Artifacts"): len(item.artifact_manifest),
                        _tr("Note"): item.note,
                    }
                    for item in releases
                ],
                width='stretch',
                hide_index=True,
            )
            selected_revision = st.selectbox(
                _tr("Selected published revision"),
                [item.revision for item in releases],
                format_func=lambda value: next(
                    f"r{item.revision} · {item.label}" for item in releases if item.revision == value
                ),
                key=self._k(f"selected-release::{project.project_id}"),
            )
            selected = next(item for item in releases if item.revision == selected_revision)
            d1, d2, d3 = st.columns(3)
            d1.download_button(
                _tr("Download revision manifest JSON"),
                data=selected.model_dump_json(indent=2),
                file_name=f"{project.project_id}.r{selected.revision}.release.json",
                mime="application/json",
                key=self._k(f"download-release::{project.project_id}::{selected.revision}"),
                width='stretch',
            )
            try:
                release_bundle = self.projects.build_release_bundle(project.project_id, selected.revision)
            except OSError as exc:
                if not self._is_access_error(exc):
                    raise
                release_bundle = None
                d2.warning(_tr("The published ZIP is temporarily unavailable because one release file is locked or inaccessible."))
            if release_bundle is not None:
                d2.download_button(
                    _tr("Download published revision ZIP"),
                    data=release_bundle,
                    file_name=f"{project.project_id}.r{selected.revision}.published.zip",
                    mime="application/zip",
                    key=self._k(f"download-release-bundle::{project.project_id}::{selected.revision}"),
                    width='stretch',
                )
            if d3.button(
                _tr("Restore this revision as a new draft"),
                key=self._k(f"restore-release::{project.project_id}::{selected.revision}"),
                width='stretch',
            ):
                try:
                    self.manager.restore_release_as_draft(project.project_id, selected.revision)
                    self._rerun()
                except Exception as exc:
                    st.error(str(exc))
            published_assets = [
                item for item in selected.artifact_manifest if str(item.get("published_path") or "").strip()
            ]
            if published_assets:
                st.caption(f"**{_tr('Published release assets')}**")
                project_dir = self.projects.project_dir(project.project_id)
                for index, item in enumerate(published_assets):
                    relative = str(item.get("published_path") or "")
                    path = project_dir / relative
                    name = str(item.get("name") or item.get("artifact_id") or path.name)
                    if path.is_file():
                        a1, a2 = st.columns([4, 1])
                        a1.write(
                            _tr(
                                "Published asset summary: • **{name}** · {artifact_type} · "
                                "v{artifact_version} · `{relative_path}`"
                            ).format(
                                name=name,
                                artifact_type=item.get("artifact_type", "artifact"),
                                artifact_version=item.get("artifact_version", "—"),
                                relative_path=relative,
                            )
                        )
                        try:
                            asset_bytes = path.read_bytes()
                        except OSError as exc:
                            if not self._is_access_error(exc):
                                raise
                            a2.warning(_tr("Locked or inaccessible"))
                        else:
                            a2.download_button(
                                _tr("Download"),
                                data=asset_bytes,
                                file_name=path.name,
                                mime=str(item.get("mime_type") or "application/octet-stream"),
                                key=self._k(
                                    f"download-release-asset::{project.project_id}::{selected.revision}::{index}"
                                ),
                                width='stretch',
                            )

    def _render_overview(self, entry: ProjectCatalogEntry) -> None:
        project = entry.project
        self._render_health(entry)
        self._render_ai_demo_readiness(project)
        self._render_publication(project)
        if project.status != RuntimeStatus.ARCHIVED:
            self._render_project_ai_policy(project)
        is_template = entry.is_template
        is_archived = entry.is_archived

        if is_template:
            st.success(
                _tr(
                    "This ready example is directly editable in Edit graph and blocks and in Edit table, tree and friendly forms. Changes are saved to the same ProjectGraph."
                )
            )
            st.caption(
                _tr(
                    "Create a working copy only when you want to preserve the delivered example unchanged before experimenting."
                )
            )
            copy_name = st.text_input(
                _tr("Optional backup-copy name"),
                value=_tr("{name} — backup copy", name=project_display_name(project)),
                key=self._k(f"template-copy-name::{project.project_id}"),
            )
            action1, action2, action3 = st.columns(3)
            if action1.button(
                _tr("Edit graph directly"),
                key=self._k(f"template-direct-graph::{project.project_id}"),
                type="primary",
                width='stretch',
            ):
                self._select(
                    project.project_id,
                    source="template-direct-graph",
                    navigate=True,
                    target_view="graph",
                )
                self._rerun()
            if action2.button(
                _tr("Edit with forms directly"),
                key=self._k(f"template-direct-forms::{project.project_id}"),
                width='stretch',
            ):
                self._select(
                    project.project_id,
                    source="template-direct-forms",
                    navigate=True,
                    target_view="forms",
                )
                self._rerun()
            if action3.button(
                _tr("Create and open backup copy"),
                key=self._k(f"template-copy::{project.project_id}"),
                width='stretch',
            ):
                try:
                    clone = self.manager.duplicate(project.project_id, name=copy_name)
                    self._select(clone.project_id, source="template-working-copy", navigate=True)
                    st.success(_tr("Backup copy created."))
                    self._rerun()
                except Exception as exc:
                    st.error(str(exc))
        elif not is_archived:
            with st.form(self._k(f"project-metadata::{project.project_id}")):
                name = st.text_input(_tr("Project name"), value=project.name)
                description = st.text_area(_tr("Description"), value=project.description)
                tags = st.text_input(_tr("Tags"), value=", ".join(project.tags))
                icon = st.text_input(_tr("Icon"), value=project.icon, max_chars=4)
                save = st.form_submit_button(_tr("Save project metadata"), type="primary")
            if save:
                try:
                    saved = self.manager.update_metadata(
                        project.project_id,
                        name=name,
                        description=description,
                        tags=[item.strip() for item in tags.split(",") if item.strip()],
                        icon=icon,
                    )
                    self._select(saved.project_id, source="project-metadata", navigate=True)
                    st.success(_tr("Project metadata saved without changing graph revision."))
                    self._rerun()
                except Exception as exc:
                    st.error(str(exc))
        else:
            st.warning(_tr("Archived projects are read-only until restored."))

        st.markdown(f"#### {_tr('Project actions')}")
        action_cols = st.columns(3)
        with action_cols[0]:
            if not is_archived and st.button(
                _tr("Duplicate project"),
                key=self._k(f"duplicate::{project.project_id}"),
                width='stretch',
            ):
                try:
                    clone = self.manager.duplicate(project.project_id)
                    self._select(clone.project_id, source="project-duplicate", navigate=True)
                    st.success(_tr("Independent working copy created."))
                    self._rerun()
                except Exception as exc:
                    st.error(str(exc))
        with action_cols[1]:
            if is_archived:
                if st.button(
                    _tr("Restore project"),
                    key=self._k(f"restore::{project.project_id}"),
                    width='stretch',
                ):
                    try:
                        restored = self.manager.restore(project.project_id)
                        self._select(restored.project_id, source="project-restore", navigate=True)
                        self._rerun()
                    except Exception as exc:
                        st.error(str(exc))
            elif not is_template:
                if st.button(
                    _tr("Archive project"),
                    key=self._k(f"archive::{project.project_id}"),
                    width='stretch',
                ):
                    try:
                        archived = self.manager.archive(project.project_id)
                        self._select(archived.project_id, source="project-archive", navigate=True)
                        self._rerun()
                    except Exception as exc:
                        st.error(str(exc))
        with action_cols[2]:
            st.download_button(
                _tr("Export project JSON"),
                data=self.manager.export_json(project.project_id),
                file_name=f"{project.project_id}.project.json",
                mime="application/json",
                key=self._k(f"project-export::{project.project_id}"),
                width='stretch',
            )

        if is_archived:
            with st.expander(f"🗑 {_tr('Delete archived project')}", expanded=False):
                st.warning(
                    _tr(
                        "Deletion removes the ProjectGraph, run history and artifacts. It is blocked while another project depends on this project."
                    )
                )
                confirmation = st.text_input(
                    _tr("Type the exact project name to confirm deletion"),
                    key=self._k(f"delete-confirm::{project.project_id}"),
                )
                if st.button(
                    _tr("Delete permanently"),
                    key=self._k(f"delete-project::{project.project_id}"),
                    disabled=confirmation != project.name,
                    type="primary",
                ):
                    try:
                        self.manager.delete_archived(project.project_id)
                        self.state.set(self._SELECTED_KEY, "")
                        self.state.set(self._MODE_KEY, "overview")
                        remaining = self.projects.list_projects(include_archived=True)
                        if remaining:
                            self._select(remaining[0].project_id, source="project-delete", navigate=True)
                        else:
                            self._navigate_to_create()
                        st.success(_tr("Project deleted."))
                        self._rerun()
                    except Exception as exc:
                        st.error(str(exc))

        st.markdown(f"#### {_tr('Project identity')}")
        st.json(
            {
                "project_id": project.project_id,
                "graph_revision": project.graph_revision,
                "publication_status": str(project.publication_status),
                "visibility": str(project.visibility),
                "release_revision": project.release_revision,
                "release_label": project.release_label,
                "published_graph_revision": project.published_graph_revision,
                "published_at": project.published_at,
                "created_at": project.created_at,
                "modified_at": project.modified_at,
                "template_key": project.template_key,
                "tags": project.tags,
                "public_outputs": list(project.public_outputs),
            },
            expanded=False,
        )

    def _render_read_only_project_actions(self, entry: ProjectCatalogEntry, *, target_view: str) -> bool:
        """Return whether the selected workspace route is read-only.

        Archived projects and execution/inspection routes remain protected.
        Built-in examples are normal ``ProjectGraph`` objects and are editable
        directly in both design routes, as required by the block-platform
        contract.  An optional backup action is shown before direct editing.
        """

        project = entry.project
        if entry.is_archived:
            st.warning(_tr("Restore the project before editing or running it."))
            if st.button(
                _tr("Restore project"),
                key=self._k(f"restore-from-{target_view}::{project.project_id}"),
                type="primary",
            ):
                try:
                    restored = self.manager.restore(project.project_id)
                    self._select(
                        restored.project_id,
                        source=f"project-restore-{target_view}",
                        navigate=True,
                        target_view=target_view,
                    )
                    self._rerun()
                except Exception as exc:
                    st.error(str(exc))
            return True

        if entry.is_template:
            # Ready examples are real ProjectGraph objects and their instances
            # must remain editable.  Earlier builds rendered the route read-only
            # and offered only a working-copy detour, which made Add/Edit appear
            # broken.  Design routes now edit the example directly; the optional
            # copy action remains available as a safety snapshot.
            if target_view in {"graph", "forms"}:
                st.warning(
                    _tr(
                        "You are editing a built-in example directly. Changes are saved to this ProjectGraph. Create a copy first only when you want to preserve the original example unchanged."
                    )
                )
                copy_name = _tr("{name} — backup copy", name=project_display_name(project))
                if st.button(
                    _tr("Create backup copy before editing"),
                    key=self._k(f"template-backup-{target_view}::{project.project_id}"),
                    width='stretch',
                ):
                    try:
                        clone = self.manager.duplicate(project.project_id, name=copy_name)
                        st.success(
                            _tr("Backup copy created: {name}", name=project_display_name(clone))
                        )
                    except Exception as exc:
                        st.error(str(exc))
                return False

            st.info(
                _tr(
                    "This is a ready example. Run and inspection views are read-only; use Edit graph and blocks or Edit table, tree and friendly forms to modify it."
                )
            )
            return True
        return False

    def _render_graph(
        self,
        entry: ProjectCatalogEntry,
        *,
        mode: str = "constructor",
        interface_mode: str | None = None,
        target_view: str = "graph",
    ) -> None:
        read_only = self._render_read_only_project_actions(entry, target_view=target_view)
        effective_mode = "constructor" if entry.is_archived and mode == "run" else mode
        panel = ProjectGraphPanel(
            state=self.state,
            mode=effective_mode,
            selected_project_id=entry.project.project_id,
            interface_mode=interface_mode,
            show_project_selector=False,
            show_create=False,
            embedded=True,
            read_only=read_only,
            instance_id=f"{self._instance_id}::{target_view}::{entry.project.project_id}",
        )
        panel.render()

    def _render_project_map(self, entry: ProjectCatalogEntry) -> None:
        panel = ProjectGraphPanel(
            state=self.state,
            mode="map",
            selected_project_id=entry.project.project_id,
            show_project_selector=False,
            show_create=False,
            embedded=True,
            read_only=True,
            instance_id=f"{self._instance_id}::map::{entry.project.project_id}",
        )
        panel.render()

    def _render_results(self, entry: ProjectCatalogEntry) -> None:
        project = entry.project
        runs = self.executions.list(project.project_id)
        render_project_result_gallery(
            project=project,
            artifact_repository=self.artifacts,
            project_repository=self.projects,
            codec=self.codec,
            execution=runs[0] if runs else None,
            key_prefix=self._k(f"results-gallery::{project.project_id}"),
            title=_tr("Visible reports, charts and project results"),
        )
        st.divider()
        validation = self.validator.validate(project, require_inputs=True)
        st.markdown(f"#### {_tr('Validation and dependencies')}")
        if validation.issues:
            st.dataframe(
                [
                    {
                        _tr("Severity"): issue.severity,
                        _tr("Code"): issue.code,
                        _tr("Message"): issue.message,
                        _tr("Instance"): issue.instance_id or "—",
                    }
                    for issue in validation.issues
                ],
                width='stretch',
                hide_index=True,
            )
        else:
            st.success(_tr("The ProjectGraph contract is valid."))

        upstream = [self.projects.get(item) for item in entry.upstream_project_ids]
        downstream = [self.projects.get(item) for item in entry.downstream_project_ids]
        dep1, dep2 = st.columns(2)
        with dep1:
            st.caption(f"**{_tr('Depends on projects')}**")
            if upstream:
                for item in upstream:
                    st.write(f"• {project_display_name(item) if item else '—'}")
            else:
                st.write("—")
        with dep2:
            st.caption(f"**{_tr('Projects using this project')}**")
            if downstream:
                for item in downstream:
                    st.write(f"• {project_display_name(item) if item else '—'}")
            else:
                st.write("—")

        st.markdown(f"#### {_tr('Execution history')}")
        if runs:
            st.dataframe(
                [
                    {
                        _tr("Execution"): run.execution_id,
                        _tr("Status"): str(run.status),
                        _tr("Mode"): str(run.mode),
                        _tr("Revision"): run.project_revision,
                        _tr("Started"): run.started_at or "—",
                        _tr("Duration (s)"): run.duration_seconds,
                        _tr("Final artifacts"): len(run.final_artifact_ids),
                        _tr("Error"): run.error,
                    }
                    for run in runs
                ],
                width='stretch',
                hide_index=True,
            )
        else:
            st.info(_tr("The project has not been executed yet."))

        st.markdown(f"#### {_tr('Artifacts and public outputs')}")
        artifacts = self.artifacts.list(project.project_id)
        if artifacts:
            st.dataframe(
                [
                    {
                        _tr("Artifact"): artifact.name or artifact.artifact_id,
                        _tr("Type"): artifact.artifact_type,
                        _tr("Version"): artifact.artifact_version,
                        _tr("Instance"): instance_display_name(project, project.instances.get(artifact.instance_id))
                        if project.instances.get(artifact.instance_id)
                        else artifact.instance_id,
                        _tr("Records"): artifact.record_count,
                        _tr("Created"): artifact.created_at,
                        _tr("Visibility"): str(artifact.visibility),
                    }
                    for artifact in artifacts
                ],
                width='stretch',
                hide_index=True,
            )
        else:
            st.info(_tr("No artifacts yet."))
        if project.public_outputs:
            st.dataframe(
                [output.model_dump(mode="json") for output in project.public_outputs.values()],
                width='stretch',
                hide_index=True,
            )

    def _render_workspace_body(self, **_: Any) -> None:
        if self._bootstrap_access_issues:
            st.warning(
                _tr(
                    "One or more project-storage locations are locked or read-only. Existing readable projects are still shown; write actions may remain unavailable until access is restored."
                )
            )
            with st.expander(_tr("Project-storage initialisation details"), expanded=False):
                st.dataframe(list(self._bootstrap_access_issues), width='stretch', hide_index=True)

        try:
            entries = self.manager.catalog(include_archived=True)
        except OSError as exc:
            if not self._is_access_error(exc):
                raise
            self._render_storage_access_error(exc, operation=_tr("building the project catalog"))
            return

        self._render_nonfatal_access_warnings()

        if self.route_mode == "create":
            st.caption(
                _tr(
                    "Projects are selected from the left application menu. This page is reserved for creating a new ProjectGraph."
                )
            )
            self._render_create(entries)
            return

        if self.route_mode == "import":
            self._render_import()
            return

        if self.route_mode == "empty" or not entries:
            st.info(
                _tr(
                    "No stored projects are available. Use Create new project or Import project in the left menu."
                )
            )
            return

        selected_id = self._selected_id(entries)
        if not selected_id:
            st.info(_tr("Select a project from the Projects branch in the left menu."))
            return
        entry = next((item for item in entries if item.project.project_id == selected_id), None)
        if entry is None:
            st.warning(_tr("The selected project no longer exists. Select another project in the left menu."))
            return

        project = entry.project
        st.caption(
            _tr(
                "The project was selected in the left menu. The full page body below is dedicated to this ProjectGraph."
            )
        )
        st.subheader(f"{entry.health.badge} {project.icon} {project_display_name(project)}")
        release_badge = (
            f"{project.publication_status.value} · "
            + (f"r{project.release_revision} {project.release_label}" if project.release_revision else _tr("not published"))
            + f" · {project.visibility.value}"
        )
        st.caption(
            f"{project_display_description(project) or _tr('No description')} · `{project.project_id}` · "
            f"graph rev {project.graph_revision} · {release_badge} · {entry.health.label}"
        )
        views = {
            "overview": _tr("Overview and management"),
            "publication": _tr("Publication and revisions"),
            "graph": _tr("Edit graph and blocks"),
            "forms": _tr("Edit table, tree and friendly forms"),
            "published_forms": _tr("Published forms and responses"),
            "run": _tr("Run project"),
            "results": _tr("Results, history and dependencies"),
            "lineage": _tr("Provenance / Lineage"),
            "map": _tr("Project map"),
        }
        current = self.requested_view or str(self.state.get(self._MODE_KEY, "overview") or "overview")
        view_mode = current if current in views else "overview"
        self.state.set(self._MODE_KEY, view_mode)
        st.caption(
            f"**{_tr('Project workspace view')}:** {views[view_mode]} · "
            + _tr("Choose another project function from the expanded project in the left menu.")
        )
        try:
            if view_mode == "overview":
                self._render_overview(entry)
            elif view_mode == "publication":
                self._render_publication(project)
            elif view_mode == "graph":
                self._render_graph(
                    entry,
                    mode="constructor",
                    interface_mode="canvas",
                    target_view="graph",
                )
            elif view_mode == "forms":
                self._render_graph(
                    entry,
                    mode="constructor",
                    interface_mode="forms",
                    target_view="forms",
                )
            elif view_mode == "published_forms":
                self._render_graph(
                    entry,
                    mode="published_forms",
                    target_view="published_forms",
                )
            elif view_mode == "run":
                self._render_graph(
                    entry,
                    mode="run",
                    target_view="run",
                )
            elif view_mode == "results":
                self._render_results(entry)
            elif view_mode == "lineage":
                self._render_graph(
                    entry,
                    mode="lineage",
                    interface_mode="canvas",
                    target_view="lineage",
                )
            else:
                self._render_project_map(entry)
        except OSError as exc:
            if not self._is_access_error(exc):
                raise
            self._render_storage_access_error(exc, operation=_tr("rendering this project view"))

    def render(self, **kwargs: Any) -> None:
        """Render the complete workspace behind one permission-error boundary.

        Project selection, graph-view reconciliation and header projections all
        touch files before the selected sub-view is rendered.  A Windows file
        lock in any of those phases must produce an actionable in-page message
        rather than escape to ``ui_sac`` as ``Panel render failed``.
        """

        try:
            self._render_workspace_body(**kwargs)
        except OSError as exc:
            if not self._is_access_error(exc):
                raise
            self._render_storage_access_error(exc, operation=_tr("rendering the project workspace"))



__all__ = ["ProjectWorkspacePanel"]
