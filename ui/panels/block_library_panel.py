from __future__ import annotations

import io
from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from ankieterm_blocks.dataset_catalog import DatasetCandidate, DatasetCatalog
from ankieterm_blocks.editor_support import (
    implementations_for_category,
    profile_for,
)
from ankieterm_blocks.friendly_editors import (
    advanced_json_editor,
    editor_metadata,
    editor_requirements,
    ports_editor,
    render_friendly_config_editor,
    reset_editor_state,
)
from ankieterm_blocks.graph import GraphEditorService
from ankieterm_blocks.input_catalog import (
    PotentialInputCandidate,
    PotentialInputCatalog,
    TABULAR_ARTIFACT_TYPES,
    compatible_test_frame,
    fixture_value,
)
from ankieterm_blocks.models import BlockDefinition, PortSpec, new_id
from ankieterm_blocks.project_management import DefinitionUsageDiagnostic, ProjectManager
from ankieterm_blocks.samples import ensure_samples_installed
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)
from ankieterm_blocks.testing import DefinitionTester
from core.app_state import AppState
from core.entity_i18n import definition_display_name, instance_display_name, project_display_name
from core.i18n import _tr
from ui.panels.base_panel import BasePanel
from ui.report_formats import resolve_report_format_path

CATEGORY_LABELS = {
    "data_sources": "Data sources",
    "data_models": "Data models and schemas",
    "column_mappings": "Column mappings",
    "value_mappings": "Value mappings",
    "transformations": "Data transformations",
    "filters": "Filters",
    "aggregations": "Aggregations",
    "joins": "Data joins",
    "form_schemas": "Form schemas",
    "form_rules": "Validation and logic rules",
    "form_publishers": "Form publishers",
    "response_collectors": "Response collectors",
    "result_stores": "Result stores",
    "assessments": "Preliminary assessments",
    "grouping": "Grouping configurations",
    "matching": "Matching configurations",
    "charts": "Chart templates",
    "reports": "Report templates",
    "exports": "Exports",
}

_TABULAR_TYPES = {"dataset", "grouped_dataset", "grouping_result", "matching_result"}


class BlockLibraryPanel(BasePanel):
    """Always-active, form-first editor for project-independent definitions."""

    key = "block-library"

    def __init__(
        self,
        state: Any = None,
        category: str = "all",
        selected_definition_id: str | None = None,
        mode: str = "catalog",
        create_implementation: str | None = None,
        show_create: bool = True,
        instance_id: str | None = None,
    ) -> None:
        super().__init__(state=state or AppState.instance(), instance_id=instance_id)
        self.category = str(category or "all")
        normalized_mode = str(mode or "catalog").strip().casefold()
        self.mode = normalized_mode if normalized_mode in {"catalog", "create", "edit"} else "catalog"
        self.create_implementation = str(create_implementation or "").strip().casefold() or None
        self.show_create = bool(show_create)
        self.requested_definition_id = str(selected_definition_id or "").strip() or None
        self.paths = PlatformPaths()
        self.library = LibraryRepository(self.paths)
        self.projects = ProjectRepository(self.paths)
        self.artifacts = ArtifactRepository(self.projects)
        self.executions = ExecutionRepository(self.projects)
        self.project_manager = ProjectManager(
            self.library,
            self.projects,
            self.artifacts,
            self.executions,
        )
        self.editor = GraphEditorService(self.library, self.projects)
        self.tester = DefinitionTester(self.library)
        self.datasets = DatasetCatalog(self.library, self.projects, tester=self.tester)
        self.input_catalog = PotentialInputCatalog(
            self.library,
            self.projects,
            tester=self.tester,
            datasets=self.datasets,
        )
        self._bootstrap_access_error: OSError | None = None
        try:
            ensure_samples_installed(self.library, self.projects)
        except OSError as exc:
            # Existing user projects/definitions remain readable even when the
            # optional built-in catalog cannot be refreshed in a locked or
            # read-only application directory.
            self._bootstrap_access_error = exc
        if self.requested_definition_id:
            self._remember_selected(self.requested_definition_id, category=self.category)

    def _k(self, suffix: str) -> str:
        return f"{getattr(self, '_key_slot', self._instance_id)}::{suffix}"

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

    def _selection_state_key(self, category: str | None = None) -> str:
        return f"blocks.library_selected_id::{category or self.category or 'all'}"

    def _remember_selected(self, definition_id: str, *, category: str | None = None) -> None:
        """Remember selection per category while keeping a global navigation target."""

        self.state.set("blocks.library_selected_id", definition_id)
        self.state.set(self._selection_state_key(category), definition_id)

    def _navigate_to_definition(self, definition: BlockDefinition) -> None:
        """Commit direct sidebar navigation to a freshly created definition."""

        self._remember_selected(definition.definition_id, category=definition.category)
        layout_name = str(self.state.get("ui.layout_name", "admin") or "admin")
        st.session_state[f"__menu_sel_key__::{layout_name}"] = f"blocks.definition.{definition.definition_id}"

    def _selected_id(self, definitions: list[BlockDefinition]) -> str | None:
        if not definitions:
            return None
        ids = [item.definition_id for item in definitions]
        requested = self.state.get(self._selection_state_key(), None)
        if requested not in ids:
            requested = self.state.get("blocks.library_selected_id", None)
        selected = requested if requested in ids else ids[0]
        self._remember_selected(selected)
        return selected

    def _definition_health_label(
        self,
        definition: BlockDefinition,
        usages: list[DefinitionUsageDiagnostic],
    ) -> tuple[str, str, str]:
        """Return a visible health badge derived from tests, versions and usages."""

        failing_usage = next((usage for usage in usages if usage.attention_required), None)
        if failing_usage is not None:
            usage_project = self.projects.get(failing_usage.project_id)
            usage_instance = (
                usage_project.instances.get(failing_usage.instance_id)
                if usage_project is not None
                else None
            )
            context = (
                f"{project_display_name(usage_project) if usage_project is not None else failing_usage.project_name} / "
                f"{instance_display_name(usage_project, usage_instance) if usage_project is not None and usage_instance is not None else failing_usage.instance_name}"
            )
            reason = f"{context}: {failing_usage.reason}"
            if len([item for item in usages if item.attention_required]) > 1:
                reason += f" (+{len([item for item in usages if item.attention_required]) - 1} more usage(s))"
            return f"⚠ {_tr('NEEDS ATTENTION')}", reason, failing_usage.action
        waiting_usage = next((usage for usage in usages if usage.status.value == "WAITING"), None)
        if waiting_usage is not None:
            usage_project = self.projects.get(waiting_usage.project_id)
            usage_instance = (
                usage_project.instances.get(waiting_usage.instance_id)
                if usage_project is not None
                else None
            )
            usage_project_name = (
                project_display_name(usage_project)
                if usage_project is not None
                else waiting_usage.project_name
            )
            usage_instance_name = (
                instance_display_name(usage_project, usage_instance)
                if usage_project is not None and usage_instance is not None
                else waiting_usage.instance_name
            )
            return (
                f"⏸ {_tr('WAITING')}",
                f"{usage_project_name} / {usage_instance_name}: {waiting_usage.reason}",
                waiting_usage.action,
            )
        if definition.latest_test and str(definition.latest_test.status).upper() == "FAILED":
            return f"✕ {_tr('TEST FAILED')}", str(definition.latest_test.message or "Definition test failed"), _tr("Correct the definition and run its independent test again.")
        latest_published = self.library.latest_published_version(definition.definition_id)
        if latest_published is None:
            return f"○ {_tr('DRAFT')}", _tr("The definition has not been published yet."), _tr("Publish a version when the definition is ready for projects.")
        if self.library.has_unpublished_changes(definition.definition_id):
            return (
                f"○ {_tr('DRAFT')}",
                _tr("The definition has unpublished changes over v{version}.", version=latest_published),
                _tr("Test and publish the new version, or discard the draft changes."),
            )
        if definition.latest_test and str(definition.latest_test.status).upper() == "PASSED":
            return f"✓ {_tr('READY')}", _tr("The latest definition test passed."), _tr("No corrective action is required.")
        return (
            f"✓ {_tr('PUBLISHED')}",
            _tr("Published reusable definition v{version}.", version=latest_published),
            _tr("Run an independent test when you want to verify it on a selected input."),
        )

    def _render_definition_list(
        self,
        definitions: list[BlockDefinition],
        *,
        selected_id: str | None,
        group_key: str,
    ) -> str | None:
        """Render definitions as an always-visible library tree/list, not a hidden selectbox."""

        selected = selected_id
        for definition in definitions:
            usages = self.project_manager.definition_usage_diagnostics(definition.definition_id)
            health, reason, action = self._definition_health_label(definition, usages)
            active = definition.definition_id == selected
            if st.button(
                f"{health} · {definition_display_name(definition)}",
                key=self._k(f"definition-item::{group_key}::{definition.definition_id}"),
                type="primary" if active else "secondary",
                width='stretch',
                help=f"{reason}\n\n{_tr('Recommended action')}: {action}",
            ):
                self._remember_selected(definition.definition_id, category=self.category)
                selected = definition.definition_id
                self._rerun()
            details = [f"v{definition.version}", str(definition.status)]
            if usages:
                details.append(_tr("used in {count} project instance(s)", count=len(usages)))
            if reason:
                details.append(reason)
            if action and health.startswith(("⚠", "⏸", "✕")):
                details.append(f"{_tr('Recommended action')}: {action}")
            st.caption(" · ".join(details))
        return selected

    def _example_files(self) -> list[Path]:
        roots = [
            self.paths.base / "examples" / "block_platform" / "data",
            self.paths.base / "examples" / "data",
        ]
        output: list[Path] = []
        for root in roots:
            if root.exists():
                output.extend(sorted(root.glob("*.csv")))
                output.extend(sorted(root.glob("*.xlsx")))
                output.extend(sorted(root.glob("*.json")))
        return list(dict.fromkeys(path.resolve() for path in output if path.is_file()))

    @staticmethod
    def _read_uploaded(uploaded: Any) -> pd.DataFrame:
        name = str(getattr(uploaded, "name", "uploaded.csv"))
        suffix = Path(name).suffix.casefold()
        raw = uploaded.getvalue()
        if suffix in {".xlsx", ".xls"}:
            return pd.read_excel(io.BytesIO(raw))
        if suffix in {".json", ".jsonl"}:
            return pd.read_json(io.BytesIO(raw), lines=suffix == ".jsonl")
        if suffix in {".parquet", ".pq"}:
            return pd.read_parquet(io.BytesIO(raw))
        return pd.read_csv(io.BytesIO(raw), sep="\t" if suffix == ".tsv" else None, engine="python", encoding="utf-8-sig")

    @staticmethod
    def _read_path(path: Path) -> pd.DataFrame:
        suffix = path.suffix.casefold()
        if suffix in {".xlsx", ".xls"}:
            return pd.read_excel(path)
        if suffix in {".json", ".jsonl"}:
            return pd.read_json(path, lines=suffix == ".jsonl")
        if suffix in {".parquet", ".pq"}:
            return pd.read_parquet(path)
        return pd.read_csv(path, sep="\t" if suffix == ".tsv" else None, engine="python", encoding="utf-8-sig")

    @staticmethod
    def _synthetic_frame(seed: int = 1) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "record_id": [seed * 100 + value for value in range(1, 9)],
                "category": ["A", "A", "B", "B", "C", "C", "A", "B"],
                "score": [12, 18, 7, 21, 14, 26, 17, 10],
                "active": [True, True, False, True, False, True, True, False],
                "region": ["Północ", "Południe", "Północ", "Zachód", "Wschód", "Zachód", "Południe", "Wschód"],
            }
        )

    @staticmethod
    def _annotate_frame(
        frame: pd.DataFrame,
        *,
        label: str,
        source_id: str,
        kind: str,
        reference: str = "",
        input_port: str = "dataset",
    ) -> pd.DataFrame:
        output = frame.copy()
        output.attrs.update(
            ankieterm_source_label=label,
            ankieterm_source_id=source_id,
            ankieterm_source_kind=kind,
            ankieterm_source_reference=reference,
            ankieterm_input_port=input_port,
        )
        return output

    def _defined_source_definitions(self) -> list[BlockDefinition]:
        return self.library.list_definitions(category="data_sources", include_archived=False, include_drafts=True)

    def _load_source_definition(self, definition: BlockDefinition) -> pd.DataFrame:
        candidate = DatasetCandidate(
            candidate_id=f"__definition__::{definition.definition_id}",
            label=definition_display_name(definition),
            origin="reusable data source",
            reference=str(
                definition.default_config.get("original_filename")
                or definition.default_config.get("path")
                or definition.default_config.get("url")
                or "—"
            ),
            source_kind="definition",
            definition_id=definition.definition_id,
            version=definition.version,
        )
        return self.datasets.load(candidate)

    def _render_dataset_candidates(
        self,
        candidates: list[DatasetCandidate],
        *,
        choice_key: str,
        key_prefix: str,
    ) -> None:
        st.markdown(f"##### {_tr('Available datasets')}")
        if not candidates:
            st.info(
                _tr(
                    "No reusable source or project dataset is available yet. "
                    "Create a data source or run a project that publishes a dataset."
                )
            )
            return
        groups = [
            ("definition", _tr("Currently defined data sources")),
            ("artifact", _tr("Latest project datasets")),
        ]
        for kind, title in groups:
            items = [item for item in candidates if item.source_kind == kind]
            if not items:
                continue
            st.markdown(f"###### {title}")
            for candidate in items:
                row1, row2 = st.columns([5, 1])
                with row1:
                    st.write(f"**{candidate.label}**")
                    details = [candidate.origin]
                    if candidate.version:
                        details.append(f"v{candidate.version}")
                    if candidate.record_count is not None:
                        details.append(_tr("{count} records", count=candidate.record_count))
                    if candidate.reference:
                        details.append(candidate.reference)
                    details.append(
                        _tr("READY TO USE") if candidate.available else _tr("CONFIGURE OR UPLOAD DATA FIRST")
                    )
                    st.caption(" · ".join(str(item) for item in details if str(item).strip()))
                if row2.button(
                    _tr("Use as input"),
                    key=self._k(f"{key_prefix}::use-dataset::{candidate.candidate_id}"),
                    width='stretch',
                    disabled=not candidate.available,
                    help=(
                        _tr("Select this dataset as the editor input.")
                        if candidate.available
                        else _tr("Open this item in Data sources and upload or configure its data first.")
                    ),
                ):
                    st.session_state[f"{choice_key}::pending"] = candidate.candidate_id
                    self._rerun()

    def _dataset_picker(
        self,
        *,
        key_prefix: str,
        label: str,
        default_index: int = 0,
        required: bool = False,
        prefer_generated: bool = False,
        generated_frame: pd.DataFrame | None = None,
    ) -> pd.DataFrame | None:
        """Choose one concrete dataset while keeping every actual source visible.

        Required editor/test inputs no longer start on an empty value.  They
        default to a generated contract-compatible fixture (or the first ready
        real dataset), while reusable sources and project artifacts remain
        visible in the selector and in the expandable catalogue below it.
        """

        candidates = self.datasets.candidates()
        candidate_by_option = {item.candidate_id: item for item in candidates if item.available}
        examples = self._example_files()
        options = [
            "__none__",
            *candidate_by_option,
            "__upload__",
            *[str(path) for path in examples],
            "__synthetic__",
        ]
        generated_label = (
            str(generated_frame.attrs.get("ankieterm_source_label") or "").strip()
            if isinstance(generated_frame, pd.DataFrame)
            else ""
        )
        display = {
            "__none__": _tr("No data source"),
            "__synthetic__": generated_label or _tr("Generated compatible test dataset"),
            "__upload__": _tr("Upload CSV / Excel / JSON / Parquet"),
            **{
                candidate_id: (
                    f"{_tr('Library source')} — {candidate.display_label}"
                    if candidate.source_kind == "definition"
                    else f"{_tr('Project result')} — {candidate.display_label}"
                )
                for candidate_id, candidate in candidate_by_option.items()
            },
            **{str(path): f"{_tr('Example file')}: {path.name}" for path in examples},
        }
        choice_key = self._k(f"{key_prefix}::dataset-choice")
        pending_key = f"{choice_key}::pending"
        if pending_key in st.session_state:
            pending = st.session_state.pop(pending_key)
            if pending in options:
                st.session_state[choice_key] = pending

        if choice_key in st.session_state and st.session_state[choice_key] in options:
            default_choice = st.session_state[choice_key]
        elif required and prefer_generated:
            default_choice = "__synthetic__"
        elif required and candidate_by_option:
            default_choice = next(iter(candidate_by_option))
        elif required:
            default_choice = "__synthetic__"
        else:
            default_choice = "__none__"
        choice = st.selectbox(
            label,
            options,
            index=options.index(default_choice) if default_choice in options else 0,
            format_func=lambda value: display.get(value, value),
            key=choice_key,
            help=_tr(
                "Choose a reusable source, a dataset produced by a project, a generated compatible input, "
                "a temporary upload, or leave an optional input unselected."
            ),
        )
        frame: pd.DataFrame | None = None
        try:
            if choice == "__none__":
                if required:
                    st.warning(_tr("This input is required. Select one of the ready datasets shown below."))
                else:
                    st.info(
                        _tr(
                            "No data source is selected. All reusable data sources are listed below for direct use. "
                            "Latest project datasets are listed there as well."
                        )
                    )
            elif choice in candidate_by_option:
                frame = self.datasets.load(candidate_by_option[choice])
            elif choice == "__synthetic__":
                source = generated_frame if isinstance(generated_frame, pd.DataFrame) else self._synthetic_frame(default_index + 1)
                frame = source.copy()
                if not frame.attrs.get("ankieterm_source_label"):
                    frame = self._annotate_frame(
                        frame,
                        label=_tr("Generated compatible test dataset"),
                        source_id=f"synthetic::{default_index}",
                        kind="generated compatible test input",
                    )
            elif choice == "__upload__":
                uploaded = st.file_uploader(
                    _tr("Dataset file"),
                    type=["csv", "txt", "tsv", "xlsx", "xls", "json", "jsonl", "parquet"],
                    key=self._k(f"{key_prefix}::dataset-upload"),
                )
                if uploaded is not None:
                    frame = self._annotate_frame(
                        self._read_uploaded(uploaded),
                        label=str(uploaded.name),
                        source_id=f"temporary-upload:{uploaded.name}",
                        kind="temporary upload",
                    )
            else:
                path = Path(choice)
                frame = self._annotate_frame(
                    self._read_path(path),
                    label=path.name,
                    source_id=str(path),
                    kind="example file",
                    reference=str(path),
                )
        except Exception as exc:
            st.error(f"{_tr('Cannot load dataset')}: {exc}")
            frame = None

        with st.expander(
            _tr("Available actual datasets ({count})", count=len(candidates)),
            expanded=choice == "__none__",
        ):
            self._render_dataset_candidates(candidates, choice_key=choice_key, key_prefix=key_prefix)

        if isinstance(frame, pd.DataFrame):
            attrs = frame.attrs
            st.success(
                _tr(
                    "Selected input: {source} · {rows} records · {columns} columns.",
                    source=attrs.get("ankieterm_source_label") or label,
                    rows=len(frame),
                    columns=len(frame.columns),
                )
            )
            st.dataframe(
                [
                    {
                        _tr("Data source"): attrs.get("ankieterm_source_label") or label,
                        _tr("Source ID"): attrs.get("ankieterm_source_id") or "—",
                        _tr("Origin"): attrs.get("ankieterm_source_kind") or "dataset",
                        _tr("Rows"): len(frame),
                        _tr("Columns"): len(frame.columns),
                    }
                ],
                width='stretch',
                hide_index=True,
            )
        return frame

    def _editor_context(
        self,
        implementation: str,
        *,
        key_prefix: str,
        expanded: bool = False,
        definition: BlockDefinition | None = None,
    ) -> tuple[pd.DataFrame | None, dict[str, pd.DataFrame]]:
        requirements = editor_requirements(implementation)
        count = int(requirements.get("context_slots", 0))
        minimum = int(requirements.get("minimum_datasets", 0))
        if count <= 0:
            return None, {}
        frames: dict[str, pd.DataFrame] = {}
        always_visible = implementation in {
            "filter",
            "value_mapping",
            "data_model",
            "column_mapping",
            "join",
        }
        context_box = st.container(border=True) if always_visible else st.expander(
            _tr("Data source / input for this block editor"),
            expanded=expanded or minimum > 0,
        )
        with context_box:
            st.markdown(
                f"#### {_tr('Dataset input for the filter')}"
                if implementation == "filter"
                else f"#### {_tr('Data source / input for this block editor')}"
            )
            st.caption(
                _tr(
                    "The selected source is the visible input for editing, validation, value detection, previews and AI. "
                    "It is not embedded in the reusable block. Project execution still uses typed graph connections."
                )
            )
            for index in range(count):
                generated = compatible_test_frame(definition, slot_index=index)
                frame = self._dataset_picker(
                    key_prefix=f"{key_prefix}::context::{index}",
                    label=_tr("Data source {number}", number=index + 1),
                    default_index=index,
                    required=index < minimum,
                    prefer_generated=definition is not None and index < minimum,
                    generated_frame=generated,
                )
                if isinstance(frame, pd.DataFrame):
                    label = str(frame.attrs.get("ankieterm_source_label") or f"dataset_{index + 1}")
                    if label in frames:
                        label = f"{label} [{index + 1}]"
                    frames[label] = frame
            if implementation == "join":
                extra = int(
                    st.number_input(
                        _tr("Additional JOIN datasets"),
                        min_value=0,
                        max_value=4,
                        value=0,
                        key=self._k(f"{key_prefix}::join-extra-count"),
                    )
                )
                for extra_index in range(extra):
                    index = count + extra_index
                    frame = self._dataset_picker(
                        key_prefix=f"{key_prefix}::context::{index}",
                        label=_tr("Data source {number}", number=index + 1),
                        default_index=index,
                        required=False,
                        prefer_generated=False,
                        generated_frame=compatible_test_frame(definition, slot_index=index),
                    )
                    if isinstance(frame, pd.DataFrame):
                        label = str(frame.attrs.get("ankieterm_source_label") or f"dataset_{index + 1}")
                        if label in frames:
                            label = f"{label} [{index + 1}]"
                        frames[label] = frame
        return next(iter(frames.values()), None), frames

    @staticmethod
    def _default_non_tabular_input(artifact_type: str) -> Any:
        """Backward-compatible helper backed by the visible fixture catalogue."""

        return fixture_value(artifact_type).data

    def _render_potential_candidates(
        self,
        candidates: list[PotentialInputCandidate],
        *,
        key_prefix: str,
        expanded: bool = False,
    ) -> None:
        with st.expander(
            _tr("Potential upstream providers ({count})", count=len(candidates)),
            expanded=expanded,
        ):
            if not candidates:
                st.info(_tr("No compatible reusable output or project artifact is currently known."))
                return
            st.caption(
                _tr(
                    "Ready items can be selected for an independent test. Items marked as requiring upstream input "
                    "show which reusable blocks can feed this port after they are connected in a project."
                )
            )
            st.dataframe(
                [
                    {
                        _tr("Ready"): _tr("YES") if item.available else _tr("NO"),
                        _tr("Provider"): item.label,
                        _tr("Artifact type"): item.artifact_type,
                        _tr("Origin"): item.origin,
                        _tr("Details"): item.reason,
                    }
                    for item in candidates
                ],
                width='stretch',
                hide_index=True,
                key=self._k(f"{key_prefix}::potential-provider-table"),
            )

    def _non_tabular_input_picker(
        self,
        definition: BlockDefinition,
        port: PortSpec,
        *,
        key_prefix: str,
        slot_index: int = 0,
    ) -> Any | None:
        candidates = self.input_catalog.candidates_for_port(
            port,
            exclude_definition_id=definition.definition_id,
            include_fixture=True,
        )
        available = [item for item in candidates if item.available]
        by_id = {item.candidate_id: item for item in available}
        options = (["__none__"] if not port.required else []) + list(by_id)
        if not options:
            st.error(
                _tr(
                    "No ready input is available for required port {port}. Create or run a compatible upstream block first.",
                    port=port.name,
                )
            )
            self._render_potential_candidates(candidates, key_prefix=key_prefix, expanded=True)
            return None

        selection_key = self._k(f"{key_prefix}::candidate-choice")
        if selection_key in st.session_state and st.session_state[selection_key] in options:
            default_selection = st.session_state[selection_key]
        else:
            recommended = self.input_catalog.recommended_candidate_id(
                candidates,
                prefer_fixture=port.required,
            )
            default_selection = recommended if recommended in by_id else ("__none__" if not port.required else options[0])
        selected_id = st.selectbox(
            _tr(
                "Input for port {port} · accepted: {types}",
                port=port.name,
                types=", ".join(sorted(port.accepted_types())),
            ),
            options,
            index=options.index(default_selection),
            format_func=lambda value: (
                _tr("No input") if value == "__none__" else by_id[value].display_label
            ),
            key=selection_key,
            help=_tr(
                "This is a temporary input for preview and independent testing. It is not written into the reusable block definition."
            ),
        )
        self._render_potential_candidates(candidates, key_prefix=key_prefix, expanded=False)
        if selected_id == "__none__":
            return None
        candidate = by_id[selected_id]
        try:
            value = self.input_catalog.load_value(
                candidate,
                target_definition=definition,
                slot_index=slot_index,
            )
        except Exception as exc:
            st.error(f"{_tr('Cannot load selected input')}: {exc}")
            return None
        st.success(
            _tr(
                "Selected input: {source} · type {artifact_type}.",
                source=candidate.label,
                artifact_type=value.artifact_type,
            )
        )
        if isinstance(value.data, pd.DataFrame):
            st.dataframe(value.data.head(50), width='stretch', hide_index=True)
        elif isinstance(value.data, Mapping):
            st.json(dict(value.data), expanded=False)
        elif isinstance(value.data, list):
            st.json(value.data[:20], expanded=False)
        else:
            st.code(str(value.data)[:4000])
        return value

    def _test_inputs(
        self,
        definition: BlockDefinition,
        *,
        key_prefix: str,
    ) -> tuple[dict[str, Any], pd.DataFrame | None, dict[str, pd.DataFrame]]:
        """Render typed potential inputs and return the user's concrete choices."""

        frames: dict[str, pd.DataFrame] = {}
        inputs: dict[str, Any] = {}
        if not definition.input_ports:
            st.success(_tr("This block has no input ports and can be tested directly."))
            return inputs, None, frames

        st.subheader(_tr("Potential inputs for this independent block test"))
        st.caption(
            _tr(
                "Each port shows real configured sources, latest project artifacts, compatible reusable block outputs, "
                "and a generated contract-compatible fixture. Choose one to verify that the block works."
            )
        )

        for port_index, port in enumerate(definition.input_ports):
            with st.container(border=True):
                requirement = _tr("required") if port.required else _tr("optional")
                multiplicity = _tr("multiple") if port.multiple else _tr("single")
                st.markdown(
                    f"#### `{port.name}` · `{port.artifact_type}` · {requirement} · {multiplicity}"
                )
                if port.description:
                    st.caption(port.description)

                accepted = port.accepted_types()
                is_tabular = port.artifact_type in TABULAR_ARTIFACT_TYPES or bool(accepted & TABULAR_ARTIFACT_TYPES)
                if is_tabular:
                    number = 2 if port.multiple and definition.implementation == "join" else 1
                    selected_frames: list[pd.DataFrame] = []
                    for value_index in range(number):
                        frame = self._dataset_picker(
                            key_prefix=f"{key_prefix}::{port.name}::{value_index}",
                            label=_tr(
                                "Input for port {port} · dataset {number}",
                                port=port.name,
                                number=value_index + 1,
                            ),
                            default_index=port_index + value_index,
                            required=port.required,
                            prefer_generated=port.required,
                            generated_frame=compatible_test_frame(definition, slot_index=value_index),
                        )
                        if isinstance(frame, pd.DataFrame):
                            selected_frames.append(frame)
                            frames[f"{port.name}_{value_index + 1}"] = frame
                    providers = self.input_catalog.candidates_for_port(
                        port,
                        exclude_definition_id=definition.definition_id,
                        include_fixture=True,
                    )
                    self._render_potential_candidates(
                        providers,
                        key_prefix=f"{key_prefix}::{port.name}",
                        expanded=False,
                    )
                    if selected_frames:
                        inputs[port.name] = selected_frames if port.multiple else selected_frames[0]
                else:
                    selected = self._non_tabular_input_picker(
                        definition,
                        port,
                        key_prefix=f"{key_prefix}::{port.name}",
                        slot_index=0,
                    )
                    if selected is not None:
                        inputs[port.name] = [selected] if port.multiple else selected

        return inputs, next(iter(frames.values()), None), frames

    def _render_create(
        self,
        *,
        direct: bool = False,
        fixed_implementation: str | None = None,
    ) -> None:
        """Render creation as a dedicated route or a compact catalogue action."""

        initial_category = self.category if self.category in CATEGORY_LABELS else "data_sources"
        category_label = _tr(CATEGORY_LABELS.get(initial_category, "Block"))

        def render_form() -> None:
            if direct:
                category = initial_category
                st.subheader(f"➕ {_tr('Create a new reusable block')} — {category_label}")
                st.caption(
                    _tr(
                        "This route creates a new reusable definition. Existing elements from this block category are listed in the separate Edit existing branch in the left menu."
                    )
                )
            else:
                category = st.selectbox(
                    _tr("Category"),
                    options=list(CATEGORY_LABELS),
                    index=list(CATEGORY_LABELS).index(initial_category),
                    format_func=lambda value: _tr(CATEGORY_LABELS.get(value, value)),
                    key=self._k("create.category"),
                )

            implementations = implementations_for_category(category)
            requested_implementation = str(fixed_implementation or "").strip().casefold()
            if requested_implementation in implementations:
                implementation = requested_implementation
                if direct:
                    st.caption(
                        _tr("Dedicated editor: {editor}", editor=_tr(profile_for(implementation).get("label", implementation)))
                    )
            else:
                implementation = st.selectbox(
                    _tr("Built-in implementation"),
                    options=implementations,
                    format_func=lambda value: _tr(profile_for(value).get("label", value)),
                    key=self._k(f"create.implementation::{category}"),
                )

            profile = profile_for(implementation)
            c1, c2 = st.columns([2, 1])
            name = c1.text_input(
                _tr("Name"),
                value=f"{profile.get('label', _tr('New block'))}",
                key=self._k(f"create.name::{implementation}"),
            )
            block_type = c2.text_input(
                _tr("Technical type"),
                value=str(profile.get("block_type") or implementation),
                key=self._k(f"create.type::{implementation}"),
            )
            description = st.text_area(
                _tr("Description"),
                value=str(profile.get("description") or ""),
                key=self._k(f"create.description::{implementation}"),
            )
            frame, frames = self._editor_context(implementation, key_prefix=f"create::{implementation}")
            st.markdown(f"#### {_tr('Friendly configuration')}")
            default_config = render_friendly_config_editor(
                implementation,
                profile.get("default_config") or {},
                key_prefix=self._k(f"create.config::{implementation}"),
                frame=frame,
                frames=frames,
                workspace_dir=self.paths.library,
            )
            with st.expander(_tr("Typed ports and technical contract"), expanded=False):
                input_ports = ports_editor(
                    [item.model_copy(deep=True) for item in profile.get("input_ports", [])],
                    key_prefix=self._k(f"create.inputs::{implementation}"),
                    label="inputs",
                )
                output_ports = ports_editor(
                    [item.model_copy(deep=True) for item in profile.get("output_ports", [])],
                    key_prefix=self._k(f"create.outputs::{implementation}"),
                    label="outputs",
                )
                dependencies = st.text_input(
                    _tr("Package dependencies"),
                    value="",
                    key=self._k(f"create.dependencies::{implementation}"),
                    help=_tr("Comma-separated package names. Optional dependencies should still be loaded lazily."),
                )
            if st.button(
                _tr("Create draft"),
                key=self._k(f"create.submit::{category}::{implementation}"),
                type="primary",
            ):
                try:
                    definition = BlockDefinition(
                        definition_id=new_id("definition"),
                        block_type=block_type,
                        category=category,
                        name=name,
                        description=description,
                        implementation=implementation,
                        input_ports=input_ports,
                        output_ports=output_ports,
                        default_config=default_config,
                        package_dependencies=[item.strip() for item in dependencies.split(",") if item.strip()],
                        author="user",
                    )
                    self.library.create(definition)
                    self._navigate_to_definition(definition)
                    st.success(_tr("Draft created. Opening its dedicated editor."))
                    self._rerun()
                except Exception as exc:
                    st.error(f"{_tr('Cannot create definition')}: {exc}")

        if direct:
            with st.container(border=True):
                render_form()
        else:
            with st.expander(f"➕ {_tr('Create a new reusable block')} — {category_label}", expanded=False):
                render_form()

    def _render_header(self, definition: BlockDefinition) -> None:
        latest = self.library.latest_published_version(definition.definition_id)
        usages = self.project_manager.definition_usage_diagnostics(definition.definition_id)
        c1, c2, c3, c4 = st.columns(4)
        c1.metric(_tr("Version"), f"v{definition.version}")
        c2.metric(_tr("Status"), str(definition.status))
        c3.metric(_tr("Published"), f"v{latest}" if latest else "—")
        c4.metric(_tr("Used by"), len(usages))
        st.caption(
            _tr("{definition_id} · {block_type} · {inputs} input(s) · {outputs} output(s)").format(
                definition_id=f"`{definition.definition_id}`",
                block_type=f"`{definition.block_type}`",
                inputs=len(definition.input_ports),
                outputs=len(definition.output_ports),
            )
        )
        if definition.package_dependencies:
            st.caption(f"{_tr('Dependencies')}: {', '.join(definition.package_dependencies)}")
        if definition.latest_test:
            st.caption(
                f"{_tr('Last test')}: {definition.latest_test.status} · "
                f"{definition.latest_test.tested_at} · {definition.latest_test.message}"
            )
        attention = [item for item in usages if item.attention_required]
        waiting = [item for item in usages if item.status.value == "WAITING"]
        if attention:
            st.warning(
                "\n".join(
                    f"• {item.project_name} / {item.instance_name}: {item.reason}\n  {_tr('Recommended action')}: {item.action}"
                    for item in attention
                )
            )
        elif waiting:
            st.info(
                "\n".join(
                    f"• {item.project_name} / {item.instance_name}: {item.reason}\n  {_tr('Next action')}: {item.action}"
                    for item in waiting
                )
            )

    def _render_definition_form(self, draft: BlockDefinition) -> tuple[BlockDefinition, str]:
        prefix = f"definition::{draft.definition_id}::v{draft.version}"
        c1, c2 = st.columns([2, 1])
        name = c1.text_input(_tr("Name"), value=draft.name, key=self._k(f"{prefix}::name"))
        block_type = c2.text_input(_tr("Technical type"), value=draft.block_type, key=self._k(f"{prefix}::type"))
        description = st.text_area(_tr("Description"), value=draft.description, key=self._k(f"{prefix}::description"))
        c3, c4 = st.columns(2)
        categories = list(CATEGORY_LABELS)
        category = c3.selectbox(
            _tr("Category"),
            options=categories,
            index=categories.index(draft.category) if draft.category in categories else 0,
            format_func=lambda value: _tr(CATEGORY_LABELS.get(value, value)),
            key=self._k(f"{prefix}::category"),
        )
        registry_keys = self.tester.registry.keys()
        implementation = c4.selectbox(
            _tr("Built-in implementation"),
            options=registry_keys,
            index=registry_keys.index(draft.implementation) if draft.implementation in registry_keys else 0,
            format_func=lambda value: _tr(profile_for(value).get("label", value)),
            key=self._k(f"{prefix}::implementation"),
        )
        frame, frames = self._editor_context(
            implementation,
            key_prefix=prefix,
            expanded=implementation in {"filter", "chart", "report", "join"},
            definition=draft,
        )
        metadata = editor_metadata(implementation)
        st.markdown(f"#### {_tr('Block-specific configuration editor')}")
        st.caption(
            _tr(
                "Native block editor: {editor}. It owns its domain controls and calls shared Ankieterm services directly; no old application panel is embedded.",
                editor=metadata.get("editor_class"),
            )
        )
        default_config = render_friendly_config_editor(
            implementation,
            draft.default_config,
            key_prefix=self._k(f"{prefix}::config"),
            frame=frame,
            frames=frames,
            workspace_dir=self.paths.library / "definition_editors" / draft.definition_id,
            ui_options={
                "definition_id": draft.definition_id,
                "assistance_history_path": str(
                    self.paths.library / "definition_history" / draft.definition_id / "ai_assistance.jsonl"
                ),
            },
        )
        with st.expander(_tr("Typed inputs, outputs and technical contract"), expanded=False):
            st.caption(_tr("Use this section for port contracts. JSON is not required."))
            st.markdown(f"##### {_tr('Input ports')}")
            input_ports = ports_editor(draft.input_ports, key_prefix=self._k(f"{prefix}::inputs"), label="inputs")
            st.markdown(f"##### {_tr('Output ports')}")
            output_ports = ports_editor(draft.output_ports, key_prefix=self._k(f"{prefix}::outputs"), label="outputs")
            dependencies = st.text_input(
                _tr("Package dependencies"),
                value=", ".join(draft.package_dependencies),
                key=self._k(f"{prefix}::dependencies"),
            )
            author = st.text_input(_tr("Author"), value=draft.author, key=self._k(f"{prefix}::author"))
        change_note = st.text_input(_tr("Change note"), value=draft.change_note, key=self._k(f"{prefix}::change-note"))
        updated = draft.model_copy(deep=True)
        updated.name = name
        updated.description = description
        updated.block_type = block_type
        updated.category = category
        updated.implementation = implementation
        updated.input_ports = input_ports
        updated.output_ports = output_ports
        updated.default_config = default_config
        updated.package_dependencies = [item.strip() for item in dependencies.split(",") if item.strip()]
        updated.author = author
        updated.change_note = change_note
        return updated, change_note

    def _render_actions(self, draft: BlockDefinition, change_note: str) -> None:
        a1, a2, a3, a4, a5 = st.columns(5)
        if a1.button(_tr("Publish new version"), key=self._k(f"publish::{draft.definition_id}"), type="primary", width='stretch'):
            try:
                published = self.library.publish(draft.definition_id, change_note=change_note)
                impacted = self.editor.mark_latest_definitions_stale(draft.definition_id)
                st.success(f"{_tr('Published')} v{published.version}; STALE: {len(impacted)}")
                self._rerun()
            except Exception as exc:
                st.error(str(exc))
        if a2.button(_tr("Duplicate"), key=self._k(f"duplicate::{draft.definition_id}"), width='stretch'):
            copied = self.library.duplicate(draft.definition_id)
            self._remember_selected(copied.definition_id, category=copied.category)
            self._rerun()
        if a3.button(_tr("Fork"), key=self._k(f"fork::{draft.definition_id}"), width='stretch'):
            forked = self.library.fork(draft.definition_id)
            self._remember_selected(forked.definition_id, category=forked.category)
            self._rerun()
        if a4.button(_tr("Archive"), key=self._k(f"archive::{draft.definition_id}"), width='stretch'):
            self.library.archive(draft.definition_id)
            self._rerun()
        a5.download_button(
            _tr("Export JSON"),
            data=self.library.export_json(draft.definition_id),
            file_name=f"{draft.definition_id}.json",
            mime="application/json",
            key=self._k(f"export::{draft.definition_id}"),
            width='stretch',
        )

    def _render_test(self, draft: BlockDefinition) -> None:
        st.write(_tr("The block is executed independently of any saved project using the same runtime executor."))
        st.caption(
            _tr(
                "Select a real materialized input or a generated contract-compatible input for every required port, then run the test. "
                "This temporary selection does not change the reusable definition or any project graph."
            )
        )
        inputs, primary, frames = self._test_inputs(draft, key_prefix=f"test::{draft.definition_id}")
        test_config = deepcopy(draft.default_config)
        if draft.implementation == "data_source" and isinstance(primary, pd.DataFrame):
            test_config = {**test_config, "source_mode": "inline", "records": primary.where(pd.notna(primary), None).to_dict(orient="records")}
        workspace_dir = self.paths.library / "definition_tests" / draft.definition_id
        with st.expander(_tr("Temporary friendly test override"), expanded=False):
            test_config = render_friendly_config_editor(
                draft.implementation,
                test_config,
                key_prefix=self._k(f"test-config::{draft.definition_id}::v{draft.version}"),
                frame=primary,
                frames=frames,
                workspace_dir=workspace_dir,
            )
        if st.button(_tr("Run independent block test"), key=self._k(f"test-run::{draft.definition_id}"), type="primary"):
            try:
                result, outputs = self.tester.run(draft, config=test_config, inputs=inputs)
                updated = draft.model_copy(deep=True)
                updated.latest_test = result
                self.library.save_draft(updated)
                if result.status == "PASSED":
                    st.success(result.message)
                    st.dataframe(
                        [{"port": port, **summary} for port, summary in result.output_summary.items()],
                        width='stretch',
                        hide_index=True,
                    )
                    for port, value in outputs.items():
                        with st.expander(f"{_tr('Output')} — {port}:{value.artifact_type}", expanded=True):
                            if isinstance(value.data, pd.DataFrame):
                                st.dataframe(value.data.head(500), width='stretch', hide_index=True)
                            elif value.mime_type == "text/html" and isinstance(value.data, Mapping):
                                html_payload = value.data.get("html")
                                html_path = Path(str(value.data.get("html_path") or ""))
                                if not html_payload and html_path.is_file():
                                    html_payload = html_path.read_text(encoding="utf-8", errors="replace")
                                if html_payload:
                                    st.components.v1.html(str(html_payload), height=850, scrolling=True)
                                    st.download_button(
                                        _tr("Download rich HTML preview"),
                                        str(html_payload).encode("utf-8"),
                                        file_name=html_path.name if html_path.is_file() else "report_preview.html",
                                        mime="text/html",
                                        key=self._k(f"test-html-download::{draft.definition_id}::{port}"),
                                    )
                                    pdf_path = resolve_report_format_path(
                                        value.data,
                                        value.metadata,
                                        project_dir=workspace_dir,
                                        format_name="pdf",
                                    )
                                    if pdf_path is not None:
                                        st.download_button(
                                            _tr("Download PDF"),
                                            pdf_path.read_bytes(),
                                            file_name=pdf_path.name,
                                            mime="application/pdf",
                                            key=self._k(f"test-pdf-download::{draft.definition_id}::{port}"),
                                            width="stretch",
                                        )
                                else:
                                    st.json(dict(value.data))
                            else:
                                st.json(value.data if isinstance(value.data, (dict, list)) else {"value": str(value.data)})
                else:
                    st.error(result.message)
            except Exception as exc:
                st.error(str(exc))

    def _render_versions(self, draft: BlockDefinition) -> None:
        history = self.library.history(draft.definition_id)
        rows = [
            {
                _tr("Version"): item.version,
                _tr("Status"): str(item.status),
                _tr("Modified"): item.modified_at,
                _tr("Change note"): item.change_note,
                _tr("Parent"): f"{item.parent_definition_id or ''} v{item.parent_version or ''}".strip(),
            }
            for item in history
        ]
        st.dataframe(rows, width='stretch', hide_index=True)
        versions = [item.version for item in history if str(item.status) != "DRAFT"]
        if len(versions) >= 2:
            left, right = st.columns(2)
            v1 = left.selectbox(_tr("Version A"), versions, index=max(0, len(versions) - 2), key=self._k(f"diff-a::{draft.definition_id}"))
            v2 = right.selectbox(_tr("Version B"), versions, index=len(versions) - 1, key=self._k(f"diff-b::{draft.definition_id}"))
            d1 = self.library.get(draft.definition_id, version=v1)
            d2 = self.library.get(draft.definition_id, version=v2)
            if d1 and d2:
                st.json({"A": d1.model_dump(mode="json"), "B": d2.model_dump(mode="json")}, expanded=False)

    def _render_usages(self, draft: BlockDefinition) -> None:
        usages = self.project_manager.definition_usage_diagnostics(draft.definition_id)
        if usages:
            st.dataframe(
                [item.as_dict() for item in usages],
                width='stretch',
                hide_index=True,
            )
            for item in usages:
                if not item.attention_required and item.status.value != "WAITING":
                    continue
                with st.container(border=True):
                    st.markdown(f"**{item.project_name} → {item.instance_name}** · `{item.status.value}`")
                    st.write(item.reason)
                    st.info(f"{_tr('Recommended action')}: {item.action}")
        else:
            st.info(_tr("This definition is not used by a project."))
        st.subheader(_tr("Change impact preview"))
        impact = self.editor.impact_of_definition(draft.definition_id)
        if impact:
            st.dataframe(
                [
                    {
                        **item,
                        "effect": "STALE" if item["will_be_stale"] else "PINNED — unchanged",
                        "downstream": ", ".join(item["downstream_instance_ids"]),
                    }
                    for item in impact
                ],
                width='stretch',
                hide_index=True,
            )
        else:
            st.caption(_tr("No downstream impact."))

    def _render_advanced(self, draft: BlockDefinition) -> None:
        st.warning(
            _tr(
                "Expert mode. JSON is intended for import, export and uncommon custom contracts. "
                "The friendly editor remains the primary and safer editing path."
            )
        )
        parsed = advanced_json_editor(
            draft.model_dump(mode="json"),
            key_prefix=self._k(f"advanced::{draft.definition_id}::v{draft.version}"),
            label="Complete definition JSON",
            height=620,
        )
        if st.button(
            _tr("Apply validated JSON to draft"),
            key=self._k(f"advanced-apply::{draft.definition_id}"),
            disabled=not isinstance(parsed, Mapping),
            type="primary",
        ):
            try:
                updated = BlockDefinition.model_validate(dict(parsed))
                updated.definition_id = draft.definition_id
                self.library.save_draft(updated)
                reset_editor_state(self._k(f"definition::{draft.definition_id}"))
                st.success(_tr("Advanced JSON applied to the draft."))
                self._rerun()
            except Exception as exc:
                st.error(str(exc))
        st.divider()
        uploaded = st.file_uploader(_tr("Import definition JSON as a new block"), type=["json"], key=self._k(f"import-file::{draft.definition_id}"))
        if uploaded and st.button(_tr("Import as new definition"), key=self._k(f"import::{draft.definition_id}")):
            imported = self.library.import_json(uploaded.getvalue(), as_new=True)
            self._remember_selected(imported.definition_id, category=imported.category)
            self._rerun()

    def _render_editor(self, definition_id: str) -> None:
        draft = self.library.get_draft(definition_id)
        if draft is None:
            st.error(_tr("Draft is unavailable."))
            return
        self._render_header(draft)
        sections: list[tuple[str, str]] = [
            ("friendly", _tr("Block-specific editor")),
            ("test", _tr("Potential inputs and test")),
        ]
        sections.extend(
            [
                ("versions", _tr("Versions")),
                ("usages", _tr("Usages and impact")),
                ("advanced", _tr("Advanced JSON")),
            ]
        )
        tabs = st.tabs([label for _, label in sections])
        tab_map = {name: tab for (name, _), tab in zip(sections, tabs, strict=True)}
        with tab_map["friendly"]:
            updated, change_note = self._render_definition_form(draft)
            if st.button(_tr("Save draft"), key=self._k(f"save::{definition_id}"), type="primary"):
                try:
                    saved = self.library.save_draft(updated)
                    st.success(_tr("Draft saved as v{version}.", version=saved.version))
                    self._rerun()
                except Exception as exc:
                    st.error(f"{_tr('Cannot save draft')}: {exc}")
            self._render_actions(draft, change_note)
        with tab_map["test"]:
            self._render_test(draft)
        with tab_map["versions"]:
            self._render_versions(draft)
        with tab_map["usages"]:
            self._render_usages(draft)
        with tab_map["advanced"]:
            self._render_advanced(draft)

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
        st.header(f"🧩 {_tr('Block library')}")
        st.caption(
            _tr(
                "Definitions are global, reusable and testable without an active project. "
                "Every block category in the left menu has a Create new branch and an Edit existing branch containing the actual saved reusable elements. "
                "Selecting any existing element opens its dedicated editor directly."
            )
        )
        definitions = self.library.list_definitions(
            category=None if self.category == "all" else self.category,
            include_archived=False,
            include_drafts=True,
        )

        if self.mode == "create":
            self._render_create(direct=True, fixed_implementation=self.create_implementation)
            return

        if self.mode == "edit":
            selected_id = self.requested_definition_id
            if not selected_id:
                selected_id = self.state.get(self._selection_state_key(), None)
            definition = self.library.get_draft(str(selected_id or "")) if selected_id else None
            if definition is None:
                st.error(_tr("The selected reusable definition no longer exists."))
                return
            if self.category != "all" and definition.category != self.category:
                st.error(
                    _tr(
                        "The selected definition belongs to {actual}, not {expected}.",
                        actual=_tr(CATEGORY_LABELS.get(definition.category, definition.category)),
                        expected=_tr(CATEGORY_LABELS.get(self.category, self.category)),
                    )
                )
                return
            self._remember_selected(definition.definition_id, category=definition.category)
            self._render_editor(definition.definition_id)
            return

        if not definitions:
            if self.show_create:
                self._render_create()
            st.info(_tr("No definitions in this category."))
            return

        selected_id = self._selected_id(definitions)
        catalogue, editor = st.columns([1.05, 2.95], gap="large")
        with catalogue:
            category_label = CATEGORY_LABELS.get(self.category, "All block definitions")
            st.subheader(_tr(category_label))
            st.caption(
                _tr(
                    "Categories in the application menu start collapsed. Definitions appear here after the category is opened. "
                    "⚠ NEEDS ATTENTION means that a real project usage is STALE, FAILED or BLOCKED after an upstream change."
                )
            )
            if self.show_create:
                self._render_create()
            search = st.text_input(
                _tr("Search definitions"),
                value="",
                key=self._k(f"definition-search::{self.category}"),
                placeholder=_tr("Name, type or description"),
            ).strip().casefold()
            visible = [
                item
                for item in definitions
                if not search
                or search in item.name.casefold()
                or search in item.block_type.casefold()
                or search in item.description.casefold()
            ]
            if not visible:
                st.info(_tr("No definitions match the search."))
            elif self.category == "all":
                grouped: dict[str, list[BlockDefinition]] = {}
                for item in visible:
                    grouped.setdefault(item.category, []).append(item)
                for category, items in sorted(grouped.items(), key=lambda pair: CATEGORY_LABELS.get(pair[0], pair[0]).casefold()):
                    with st.expander(_tr(CATEGORY_LABELS.get(category, category)), expanded=False):
                        selected_id = self._render_definition_list(
                            items,
                            selected_id=selected_id,
                            group_key=category,
                        )
            else:
                selected_id = self._render_definition_list(
                    visible,
                    selected_id=selected_id,
                    group_key=self.category,
                )

        with editor:
            if selected_id and any(item.definition_id == selected_id for item in definitions):
                self._render_editor(selected_id)
            else:
                st.info(_tr("Select a reusable definition in the catalogue on the left."))

