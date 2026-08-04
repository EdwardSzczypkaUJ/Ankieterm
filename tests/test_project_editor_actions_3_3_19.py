from __future__ import annotations

import shutil
from pathlib import Path

from ankieterm_blocks.graph import GraphEditorService
from ankieterm_blocks.models import VersionMode
from ankieterm_blocks.project_management import ProjectManager
from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS, install_samples
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)

ROOT = Path(__file__).resolve().parents[1]


def _workspace(tmp_path: Path):
    shutil.copytree(
        ROOT / "examples" / "block_platform" / "data",
        tmp_path / "examples" / "block_platform" / "data",
        dirs_exist_ok=True,
    )
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    artifacts = ArtifactRepository(projects)
    executions = ExecutionRepository(projects)
    install_samples(library, projects)
    manager = ProjectManager(library, projects, artifacts, executions)
    return library, projects, manager, GraphEditorService(library, projects)


def test_working_copy_allows_parameter_changes_and_add_block(tmp_path: Path) -> None:
    _library, projects, manager, editor = _workspace(tmp_path)
    template_id = SAMPLE_PROJECT_IDS["ankieter"]
    clone = manager.duplicate(template_id, name="Ankieter — edytowalna kopia")

    assert clone.metadata.get("sample") is False
    assert clone.metadata.get("template") is False
    assert clone.metadata.get("workspace_role") == "working"

    instance = clone.instances["ank_columns"]
    updated = editor.update_instance(
        clone.project_id,
        instance.instance_id,
        name="Mapowanie odpowiedzi — zmienione",
        local_overrides={"mapping": {"satisfaction": "score_new"}, "strict": True},
        version_mode=VersionMode.PINNED,
        definition_version=instance.definition_version,
        disabled=False,
    )
    assert updated.instances[instance.instance_id].name == "Mapowanie odpowiedzi — zmienione"
    assert updated.instances[instance.instance_id].local_overrides["mapping"] == {
        "satisfaction": "score_new"
    }

    before_ids = set(updated.instances)
    added = editor.add_instance(
        clone.project_id,
        definition_id="def_filter",
        name="Nowy filtr",
        version_mode=VersionMode.PINNED,
    )
    new_ids = set(added.instances) - before_ids
    assert len(new_ids) == 1
    assert added.instances[next(iter(new_ids))].name == "Nowy filtr"


def test_canvas_add_opens_dialog_and_read_only_toolbar_is_disabled() -> None:
    panel_source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    workspace_source = (ROOT / "ui" / "panels" / "project_workspace_panel.py").read_text(encoding="utf-8")
    component_source = (ROOT / "ankieterm_blocks" / "graph_component" / "__init__.py").read_text(encoding="utf-8")
    frontend = (
        ROOT / "ankieterm_blocks" / "graph_component" / "frontend" / "build" / "index.html"
    ).read_text(encoding="utf-8")

    assert "def _render_requested_add_dialog" in panel_source
    assert "self._request_add_dialog(project.project_id)" in panel_source
    assert "self._render_requested_add_dialog(current_project, current_view)" in panel_source
    assert "close_after_add=True" in panel_source
    assert "Save parameters" in panel_source
    assert "Unsaved changes are present" in panel_source

    assert "editable: bool = True" in component_source
    assert "editable=bool(editable)" in component_source
    assert "editable=False" in panel_source
    assert "editable=True" in panel_source
    assert "args.editable!==false" in frontend
    assert "Read-only view — create a working copy to edit" in frontend

    assert "You are editing a built-in example directly" in workspace_source
    assert 'target_view in {"graph", "forms"}' in workspace_source
    assert "Create backup copy before editing" in workspace_source
    assert "blocks.add_block_dialog" in panel_source
    assert "The complete add-block wizard is available here immediately" in panel_source
    assert "A real dedicated editor is always visible here" in panel_source


def test_parameter_editor_has_save_actions_above_and_below_form() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    inspector = source[
        source.index("    def _render_inspector(") : source.index("    @staticmethod\n    def _execution_rows")
    ]
    assert "save_toolbar = st.empty()" in inspector
    assert 'with save_toolbar.container()' in inspector
    assert '_render_save_actions("top")' in inspector
    assert '_render_save_actions("bottom")' in inspector
    assert "disabled=not dirty" in inspector


def test_configuration_only_editors_remain_editable_without_datasets() -> None:
    import json
    import subprocess
    import sys
    import textwrap

    script = textwrap.dedent(
        r'''
        import json
        import os
        import sys

        os.environ["MML_PROVIDER"] = "disabled"
        os.environ["MML_MODEL"] = ""
        os.environ["MML_OPENAI_API_KEY"] = ""
        os.environ["OPENAI_API_KEY"] = ""
        os.environ["AI_API_KEY"] = ""
        import types
        from pathlib import Path

        class ColumnConfig:
            def __getattr__(self, name):
                return lambda *args, **kwargs: {"kind": name}

        class WidgetContainer:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def __getattr__(self, name):
                def call(*args, **kwargs):
                    key = str(kwargs.get("key") or "")
                    if name == "button":
                        return "filter.configuration_only.apply_sql" in key
                    if name == "text_input":
                        return kwargs.get("value", "")
                    if name == "text_area":
                        if "filter.configuration_only.sql" in key:
                            return "SELECT * FROM data WHERE score >= 4"
                        return kwargs.get("value", "")
                    if name == "checkbox":
                        return kwargs.get("value", False)
                    if name in {"selectbox", "radio"}:
                        options = kwargs.get("options", args[1] if len(args) > 1 else [])
                        options = list(options or [])
                        return options[int(kwargs.get("index", 0))] if options else None
                    if name == "multiselect":
                        return kwargs.get("default", [])
                    if name == "number_input":
                        return kwargs.get("value", 0)
                    if name == "data_editor":
                        import pandas as pd
                        rows = args[0] if args else []
                        frame = rows.copy() if isinstance(rows, pd.DataFrame) else pd.DataFrame(rows)
                        if "column_mapping.rows.v2" in key and not frame.empty:
                            if {"source_column", "target_column"}.issubset(frame.columns):
                                selected = frame["source_column"].astype(str).eq("satisfaction")
                                if bool(selected.any()):
                                    frame.loc[selected, "target_column"] = "score_changed"
                                else:
                                    frame.loc[frame.index[0], "target_column"] = "score_changed"
                            elif len(frame.columns) >= 3:
                                frame.iloc[0, 2] = "score_changed"
                        if "value_mapping.manual_rows.v2" in key and not frame.empty:
                            frame.iloc[0, -1] = "B_CHANGED"
                        return frame
                    if name == "columns":
                        spec = args[0] if args else kwargs.get("spec", 1)
                        count = spec if isinstance(spec, int) else len(spec)
                        return [WidgetContainer() for _ in range(count)]
                    if name == "tabs":
                        labels = list(args[0] if args else [])
                        return [WidgetContainer() for _ in labels]
                    if name in {"expander", "container", "form", "status", "popover", "spinner"}:
                        return WidgetContainer()
                    if name == "empty":
                        return WidgetContainer()
                    return None
                return call

        streamlit = types.ModuleType("streamlit")
        streamlit.session_state = {}
        streamlit.column_config = ColumnConfig()
        widgets = WidgetContainer()
        for name in (
            "info", "warning", "error", "success", "caption", "markdown", "dataframe",
            "metric", "write", "exception", "divider", "subheader", "header", "code",
            "json", "text", "download_button", "plotly_chart", "text_input", "text_area",
            "checkbox", "selectbox", "radio", "multiselect", "number_input", "data_editor",
            "columns", "expander", "container", "empty", "button", "tabs", "form_submit_button", "toggle", "popover", "spinner",
        ):
            setattr(streamlit, name, getattr(widgets, name))
        streamlit.rerun = lambda: None
        sys.modules["streamlit"] = streamlit

        from ankieterm_blocks.friendly_editors import render_friendly_config_editor

        empty_tree = {
            "type": "group",
            "id": "g-root",
            "children1": {},
            "properties": {"conjunction": "AND", "not": False},
        }
        outputs = {
            "column_mapping": render_friendly_config_editor(
                "column_mapping",
                {"mapping": {"satisfaction": "score"}, "strict": True},
                key_prefix="test-column",
                workspace_dir=Path(__import__("tempfile").gettempdir()) / "ankieterm-editor-test",
            ),
            "value_mapping": render_friendly_config_editor(
                "value_mapping",
                {"mappings": {"department": {"A": "B"}}, "strict": False},
                key_prefix="test-values",
                workspace_dir=Path(__import__("tempfile").gettempdir()) / "ankieterm-editor-test",
            ),
            "filter": render_friendly_config_editor(
                "filter",
                {"condition_tree": empty_tree, "sql": "SELECT * FROM data", "natural_language": ""},
                key_prefix="test-filter",
                workspace_dir=Path(__import__("tempfile").gettempdir()) / "ankieterm-editor-test",
            ),
            "join": render_friendly_config_editor(
                "join",
                {
                    "left_dataset": "left",
                    "join_steps": [{
                        "right_dataset": "right",
                        "how": "left",
                        "on": "customer_id",
                        "suffixes": ["_left", "_right"],
                        "relationship": "many_to_many",
                        "drop_right_keys": False,
                    }],
                },
                key_prefix="test-join",
                workspace_dir=Path(__import__("tempfile").gettempdir()) / "ankieterm-editor-test",
            ),
        }
        print(json.dumps(outputs, ensure_ascii=False))
        '''
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    payload = json.loads(completed.stdout.strip().splitlines()[-1])
    assert payload["column_mapping"]["mapping"]["satisfaction"] == "score_changed"
    assert payload["value_mapping"]["mappings"]["department"]["A"] == "B_CHANGED"
    assert payload["filter"]["condition_tree"]["children1"]
    assert "score" in payload["filter"]["sql"]
    assert payload["join"]["join_steps"][0]["on"] == "customer_id"


def test_missing_inputs_use_configuration_only_mode_instead_of_disabling_forms() -> None:
    source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    assert "def render_without_inputs" in source
    assert "return self.render_without_inputs(context)" in source
    assert "_value_mapping_editor_without_frame" in source
    assert "_filter_editor_without_frame" in source
    assert "_join_editor_without_frames" in source
    assert "Parameters remain editable and can be saved now" in source

    panel = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    assert "Parameter editing remains available in configuration-only mode" in panel
    assert "Streamlit allows one modal dialog per script run" in panel
