from __future__ import annotations

import importlib
import json
import sys
import types
from pathlib import Path

import pytest

from ankieterm_blocks.catalog import install_catalog, load_catalog
from ankieterm_blocks.graph import GraphEditorService, GraphValidator
from ankieterm_blocks.models import (
    BlockDefinition,
    BlockInstance,
    Connection,
    PortSpec,
    ProjectGraph,
    RuntimeStatus,
    VersionMode,
)
from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository

ROOT = Path(__file__).resolve().parents[1]


def _publish(
    library: LibraryRepository,
    *,
    definition_id: str,
    inputs: list[PortSpec] | None = None,
    outputs: list[PortSpec] | None = None,
) -> BlockDefinition:
    library.create(
        BlockDefinition(
            definition_id=definition_id,
            block_type=definition_id,
            category="tests",
            name=definition_id,
            input_ports=inputs or [],
            output_ports=outputs or [],
            implementation="passthrough",
        )
    )
    return library.publish(definition_id, change_note="test")


def _instance(instance_id: str, definition_id: str) -> BlockInstance:
    return BlockInstance(
        instance_id=instance_id,
        definition_id=definition_id,
        name=instance_id,
        version_mode=VersionMode.PINNED,
        definition_version=1,
        resolved_version=1,
        status=RuntimeStatus.READY,
    )


def test_examples_are_declarative_catalog_documents() -> None:
    catalog = load_catalog(app_root=ROOT)
    assert catalog.schema_version == 1
    assert len(catalog.definitions) == 46
    assert len(catalog.projects) == 7
    assert set(catalog.project_aliases) == {"ankieter", "clustering", "filter_tree", "crm_join", "pycaret", "client_matching", "client_matching_form", "client_matching_manual"}
    assert all(path.suffix in {".json", ".yaml", ".yml"} for path in catalog.source_files)
    assert all(item.metadata.get("catalog_file") for item in catalog.definitions)
    assert all(item.metadata.get("catalog_file") for item in catalog.projects)

    samples_source = (ROOT / "ankieterm_blocks" / "samples.py").read_text(encoding="utf-8")
    assert "ProjectGraph(" not in samples_source
    assert "BlockDefinition(" not in samples_source
    assert "install_catalog" in samples_source

    manifest = json.loads(
        (ROOT / "examples" / "block_platform" / "catalog" / "catalog.json").read_text(encoding="utf-8")
    )
    assert len(manifest["definition_files"]) == 46
    assert len(manifest["project_files"]) == 7


def test_declarative_catalog_install_is_idempotent(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)

    first = install_catalog(library, projects)
    second = install_catalog(library, projects)

    assert len(first["definitions"]) == 46
    assert len(first["projects"]) == 7
    assert second["definitions"] == []
    assert second["projects"] == []
    assert len(second["skipped_definitions"]) == 46
    assert len(second["skipped_projects"]) == 7


def test_bind_input_replaces_single_connection_and_marks_downstream_stale(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    editor = GraphEditorService(library, projects)

    _publish(library, definition_id="source_1", outputs=[PortSpec(name="dataset", artifact_type="dataset")])
    _publish(library, definition_id="source_2", outputs=[PortSpec(name="dataset", artifact_type="dataset")])
    _publish(
        library,
        definition_id="filter",
        inputs=[PortSpec(name="dataset", artifact_type="dataset")],
        outputs=[PortSpec(name="dataset", artifact_type="dataset")],
    )
    _publish(
        library,
        definition_id="sink",
        inputs=[PortSpec(name="dataset", artifact_type="dataset")],
    )

    project = ProjectGraph(
        project_id="bind-input",
        name="Bind input",
        status=RuntimeStatus.READY,
        instances={
            "source_1": _instance("source_1", "source_1"),
            "source_2": _instance("source_2", "source_2"),
            "filter": _instance("filter", "filter"),
            "sink": _instance("sink", "sink"),
        },
        connections=[
            Connection(
                connection_id="old-input",
                source_instance_id="source_1",
                source_port="dataset",
                target_instance_id="filter",
                target_port="dataset",
            ),
            Connection(
                connection_id="downstream",
                source_instance_id="filter",
                source_port="dataset",
                target_instance_id="sink",
                target_port="dataset",
            ),
        ],
    )
    projects.create(project)

    replacement = Connection(
        connection_id="new-input",
        source_instance_id="source_2",
        source_port="dataset",
        target_instance_id="filter",
        target_port="dataset",
    )
    saved = editor.bind_input(project.project_id, replacement)

    incoming = [
        item
        for item in saved.connections
        if item.target_instance_id == "filter" and item.target_port == "dataset"
    ]
    assert [item.connection_id for item in incoming] == ["new-input"]
    assert saved.instances["filter"].status == RuntimeStatus.STALE
    assert saved.instances["sink"].status == RuntimeStatus.STALE

    revision = saved.graph_revision
    idempotent = editor.bind_input(
        project.project_id,
        Connection(
            source_instance_id="source_2",
            source_port="dataset",
            target_instance_id="filter",
            target_port="dataset",
        ),
    )
    assert idempotent.graph_revision == revision
    assert len(
        [item for item in idempotent.connections if item.target_instance_id == "filter"]
    ) == 1


def test_connection_error_reports_one_actionable_problem(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    editor = GraphEditorService(library, projects)
    validator = GraphValidator(library, projects)

    _publish(
        library,
        definition_id="node_a",
        inputs=[PortSpec(name="dataset", artifact_type="dataset")],
        outputs=[PortSpec(name="dataset", artifact_type="dataset")],
    )
    _publish(
        library,
        definition_id="node_b",
        inputs=[PortSpec(name="responses", artifact_type="responses")],
        outputs=[PortSpec(name="dataset", artifact_type="dataset")],
    )
    _publish(library, definition_id="responses", outputs=[PortSpec(name="responses", artifact_type="responses")])

    project = ProjectGraph(
        project_id="guided-errors",
        name="Guided errors",
        instances={
            "a": _instance("a", "node_a"),
            "b": _instance("b", "node_b"),
            "responses": _instance("responses", "responses"),
        },
        connections=[
            Connection(
                source_instance_id="b",
                source_port="dataset",
                target_instance_id="a",
                target_port="dataset",
            ),
            Connection(
                source_instance_id="responses",
                source_port="responses",
                target_instance_id="b",
                target_port="responses",
            ),
        ],
    )
    projects.create(project)
    proposal = Connection(
        source_instance_id="a",
        source_port="dataset",
        target_instance_id="b",
        target_port="responses",
    )
    codes = {issue.code for issue in validator.validate_connection(project, proposal)}
    assert {"incompatible_ports", "input_already_connected", "cycle"}.issubset(codes)

    with pytest.raises(ValueError) as caught:
        editor.connect(project.project_id, proposal)
    message = str(caught.value)
    assert "Incompatible ports" in message
    assert ";" not in message
    assert "Choose an output" in message


def test_menu_filter_form_and_graph_ui_contracts_are_visible() -> None:
    menu = (ROOT / "core" / "sac_menu.py").read_text(encoding="utf-8")
    kernel = (ROOT / "core" / "kernel.py").read_text(encoding="utf-8")
    config = json.loads((ROOT / "config" / "config.json").read_text(encoding="utf-8"))
    library_panel = (ROOT / "ui" / "panels" / "block_library_panel.py").read_text(encoding="utf-8")
    project_panel = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    form_editor = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    graph_html = (
        ROOT / "ankieterm_blocks" / "graph_component" / "frontend" / "build" / "index.html"
    ).read_text(encoding="utf-8")

    assert "def _augment_block_library" in menu
    assert "requires attention" in menu
    assert "selected_definition_id" in menu
    assert "open_all: bool = False" in menu
    assert 'get("open_all", False)' in kernel
    assert config["sac"]["open_all"] is False

    assert "Available datasets" in library_panel
    assert "Dataset input for the filter" in library_panel
    assert "Use as input" in library_panel
    assert "Execution input dataset" in project_panel
    assert "bind_input" in project_panel
    assert "Only type-compatible, non-cyclic datasets are listed" in project_panel
    assert "Connect an input" in project_panel
    assert "Connect an output" in project_panel
    assert "Upstream outputs" in project_panel
    assert "Downstream inputs" in project_panel

    assert "FORM_QUESTION_TEMPLATES" in form_editor
    assert "Add first question" in form_editor
    assert "Question cards" in form_editor
    assert "Move up" in form_editor
    assert "Duplicate" in form_editor

    assert "Wheel: scroll" in graph_html
    assert "Ctrl+wheel: zoom" in graph_html
    assert "panLeft" in graph_html
    assert "ArrowDown" in graph_html
    assert "emitViewportSoon" in graph_html


def test_collapsed_menu_injects_manage_leaf_and_stale_definition_badge(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    _publish(
        library,
        definition_id="menu_source",
        outputs=[PortSpec(name="dataset", artifact_type="dataset")],
    )
    project = ProjectGraph(
        project_id="menu-project",
        name="Menu project",
        status=RuntimeStatus.STALE,
        instances={"source": _instance("source", "menu_source")},
    )
    project.instances["source"].status = RuntimeStatus.STALE
    projects.create(project)

    fake_streamlit = types.ModuleType("streamlit")
    fake_streamlit.session_state = {}
    fake_sac = types.ModuleType("streamlit_antd_components")
    fake_sac.MenuItem = lambda *args, **kwargs: (args, kwargs)
    fake_sac.menu = lambda *args, **kwargs: 0
    monkeypatch.setitem(sys.modules, "streamlit", fake_streamlit)
    monkeypatch.setitem(sys.modules, "streamlit_antd_components", fake_sac)

    import ankieterm_blocks.storage as storage_module

    monkeypatch.setattr(storage_module, "PlatformPaths", lambda: paths)
    sys.modules.pop("core.sac_menu", None)
    menu_module = importlib.import_module("core.sac_menu")

    layout = [
        {
            "key": "block-library",
            "children": [
                {
                    "key": "blocks.data_sources",
                    "label": "Data sources",
                    "panel": {
                        "class": "ui.panels.block_library_panel.BlockLibraryPanel",
                        "args": {"category": "tests"},
                        "wrappers": [{"name": "Header", "args": {"default_title": "Data sources"}}],
                        "id": "blocks.data_sources.body",
                    },
                }
            ],
        }
    ]
    menu = menu_module.SacMenu(open_all=False)
    menu._augment_block_library(layout)

    category = layout[0]["children"][0]
    assert "panel" not in category
    assert category["label"] == "Data sources · 1 · ⚠ 1"
    children = category["children"]
    assert [item["key"] for item in children] == [
        "blocks.category.tests.existing",
        "blocks.category.tests.create",
    ]
    existing = children[0]
    assert "Edit existing reusable blocks (1)" in existing["label"]
    assert existing["children"][0]["panel"]["args"]["selected_definition_id"] == "menu_source"
    assert "requires attention (1)" in existing["children"][0]["label"]
    create = children[1]
    assert "Create new reusable block" in create["label"]
    assert create["panel"]["args"] == {"category": "tests", "mode": "create"}
