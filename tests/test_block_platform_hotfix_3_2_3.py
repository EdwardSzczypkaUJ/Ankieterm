from __future__ import annotations

import ast
import json
from pathlib import Path

import pandas as pd

from ankieterm_blocks.executors import ArtifactValue, ExecutionContext, join_datasets, value_mapping
from ankieterm_blocks.graph import GraphExporter
from ankieterm_blocks.models import (
    BlockDefinition,
    BlockInstance,
    GraphViewState,
    PortSpec,
    ProjectExecution,
    ProjectGraph,
)
from ankieterm_blocks.samples import install_samples
from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository

ROOT = Path(__file__).resolve().parents[1]
FRIENDLY = ROOT / "ankieterm_blocks" / "friendly_editors.py"
PROJECT_PANEL = ROOT / "ui" / "panels" / "project_graph_panel.py"
LIBRARY_PANEL = ROOT / "ui" / "panels" / "block_library_panel.py"
FRONTEND = ROOT / "ankieterm_blocks" / "graph_component" / "frontend" / "build" / "index.html"


def _literal_dict_keys(path: Path, assignment: str) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if not isinstance(node, ast.AnnAssign) or not isinstance(node.target, ast.Name):
            continue
        if node.target.id != assignment or not isinstance(node.value, ast.Dict):
            continue
        return {
            str(key.value)
            for key in node.value.keys
            if isinstance(key, ast.Constant) and isinstance(key.value, str)
        }
    raise AssertionError(f"Cannot find literal dictionary {assignment} in {path}")


def _editor_implementations() -> dict[str, str]:
    tree = ast.parse(FRIENDLY.read_text(encoding="utf-8"))
    result: dict[str, str] = {}
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        bases = {base.id for base in node.bases if isinstance(base, ast.Name)}
        if "BaseBlockEditor" not in bases:
            continue
        for item in node.body:
            if not isinstance(item, ast.Assign):
                continue
            if not any(isinstance(target, ast.Name) and target.id == "implementation" for target in item.targets):
                continue
            if isinstance(item.value, ast.Constant) and isinstance(item.value.value, str):
                result[item.value.value] = node.name
    return result


def test_every_builtin_block_has_a_dedicated_editor_class() -> None:
    expected = _literal_dict_keys(ROOT / "ankieterm_blocks" / "editor_support.py", "IMPLEMENTATION_PROFILES")
    editors = _editor_implementations()
    assert set(editors) == expected
    assert editors["join"] == "JoinBlockEditor"
    assert editors["value_mapping"] == "ValueMappingBlockEditor"
    assert editors["filter"] == "FilterBlockEditor"


def test_filter_preview_uses_the_real_dataframe_field() -> None:
    source = FRIENDLY.read_text(encoding="utf-8")
    assert "len(preview.frame)" in source
    assert "preview.selected" not in source


def test_value_mapping_and_join_are_semantic_editors_not_generic_json() -> None:
    source = FRIENDLY.read_text(encoding="utf-8")
    assert "Column whose values will be mapped" in source
    assert "Values are loaded from input" in source
    assert "Occurrences" in source
    assert "Base (left) dataset" in source
    assert "Different left and right keys" in source
    assert "Relationship validation" in source
    assert "Final JOIN preview" in source


def test_long_streamlit_keys_are_not_used_as_workspace_directory_names() -> None:
    source = FRIENDLY.read_text(encoding="utf-8")
    assert "def _short_workspace" in source
    assert 'root / ".editor_workspaces"' in source
    assert "hashlib.sha256" in source
    assert "key_prefix" in source
    assert "instance_editors" not in source[source.index("def _short_workspace"):source.index("def render_friendly_config_editor")]


def test_no_source_lists_reusable_sources_and_project_can_connect_them() -> None:
    library_source = LIBRARY_PANEL.read_text(encoding="utf-8")
    project_source = PROJECT_PANEL.read_text(encoding="utf-8")
    assert "Currently defined data sources" in library_source
    assert "Use as input" in library_source
    assert "__definition__::" in library_source
    assert "Selected input: {source}" in library_source
    assert "Available project inputs" in project_source
    assert "Add and connect" in project_source
    assert "latest_published_version" in project_source
    assert "Draft data sources — publish before adding to a project" in project_source


def test_graph_auto_layout_and_exports_are_vertical(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    install_samples(library, projects)
    project = projects.get("project_ankieter_full")
    assert project is not None

    exporter = GraphExporter(library)
    view = exporter.auto_layout(project)
    assert view.layout_version == exporter.LAYOUT_VERSION
    assert exporter.LAYOUT_VERSION >= 3
    for connection in project.connections:
        if connection.source_project_id:
            continue
        assert view.nodes[connection.target_instance_id].y > view.nodes[connection.source_instance_id].y
    assert exporter.to_mermaid(project).startswith("flowchart TB")
    assert "rankdir=TB" in exporter.to_dot(project)


def test_missing_view_is_regenerated_from_project_without_touching_project_logic() -> None:
    view = GraphViewState(project_id="project-1")
    assert view.layout_version == GraphExporter.LAYOUT_VERSION
    source = PROJECT_PANEL.read_text(encoding="utf-8")
    assert "self.exporter.auto_layout(project)" in source
    assert "view is None" in source


def test_browser_graph_has_top_inputs_and_bottom_outputs() -> None:
    source = FRONTEND.read_text(encoding="utf-8")
    assert "a.x+W/2,y1=a.y+H" in source
    assert "b.x+W/2,y2=b.y" in source
    assert "cy:0" in source and "class:'port input'" in source
    assert "cy:H" in source and "class:'port output'" in source


def test_new_user_facing_labels_exist_in_english_and_polish_catalogs() -> None:
    required = {
        "Currently defined data sources",
        "Use as input",
        "Values are loaded from input: {source} · column: {column} · {rows} records.",
        "JOIN inputs",
        "Different left and right keys",
        "Draft data sources — publish before adding to a project",
    }
    for language in ("english", "polski"):
        catalog = json.loads((ROOT / "config" / "i18n" / f"{language}.json").read_text(encoding="utf-8"))
        assert required <= set(catalog)
        assert all(str(catalog[key]).strip() for key in required)


def _execution_context(
    tmp_path: Path,
    *,
    implementation: str,
    config: dict[str, object],
    inputs: dict[str, list[ArtifactValue]],
) -> ExecutionContext:
    definition = BlockDefinition(
        definition_id=f"definition_{implementation}",
        block_type=implementation,
        category="tests",
        name=implementation,
        implementation=implementation,
        output_ports=[PortSpec(name="dataset", artifact_type="dataset")],
    )
    instance = BlockInstance(
        instance_id=f"instance_{implementation}",
        definition_id=definition.definition_id,
        definition_version=1,
        name=implementation,
    )
    project = ProjectGraph(
        project_id="project_test",
        name="Test",
        instances={instance.instance_id: instance},
    )
    execution = ProjectExecution(project_id=project.project_id, project_revision=0)
    return ExecutionContext(
        project=project,
        instance=instance,
        definition=definition,
        config=dict(config),
        inputs=inputs,
        input_artifacts={},
        execution=execution,
        project_dir=tmp_path,
        base_dir=tmp_path,
        exporter=None,  # type: ignore[arg-type]
    )


def test_value_mapping_maps_null_values_from_friendly_editor(tmp_path: Path) -> None:
    frame = pd.DataFrame({"value": [None, "A", None]})
    context = _execution_context(
        tmp_path,
        implementation="value_mapping",
        config={"mappings": {"value": {"<NULL>": "missing"}}},
        inputs={"dataset": [ArtifactValue("dataset", frame)]},
    )
    output = value_mapping(context)["dataset"].data
    assert output["value"].tolist() == ["missing", "A", "missing"]


def test_join_executor_honours_selected_base_dataset(tmp_path: Path) -> None:
    first = pd.DataFrame({"id": [1, 2], "from_first": ["A", "B"]})
    selected_base = pd.DataFrame({"id": [2, 3], "from_base": ["X", "Y"]})
    context = _execution_context(
        tmp_path,
        implementation="join",
        config={
            "left_dataset": "selected-base",
            "join_steps": [
                {
                    "right_dataset": "first-input",
                    "how": "left",
                    "on": "id",
                    "suffixes": ["_left", "_right"],
                }
            ],
        },
        inputs={
            "datasets": [
                ArtifactValue("dataset", first, name="first-input"),
                ArtifactValue("dataset", selected_base, name="selected-base"),
            ]
        },
    )
    value = join_datasets(context)["dataset"]
    assert value.data["id"].tolist() == [2, 3]
    assert value.data["from_base"].tolist() == ["X", "Y"]
    assert value.metadata["left_dataset"] == "selected-base"
