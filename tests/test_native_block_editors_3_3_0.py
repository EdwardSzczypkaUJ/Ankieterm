from __future__ import annotations

import json
import shutil
import sys
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from pydantic import ValidationError

from ankieterm_blocks.config_contracts import validate_block_config
from ankieterm_blocks.editor_patterns import (
    BlockEditorBridge,
    ConfigIsolationDecorator,
    ErrorBoundaryDecorator,
    InputContractDecorator,
    MethodEditorImplementor,
    RequiredInputsDecorator,
)

ROOT = Path(__file__).resolve().parents[1]
FRIENDLY = ROOT / "ankieterm_blocks" / "friendly_editors.py"
PATTERNS = ROOT / "ankieterm_blocks" / "editor_patterns.py"
LIBRARY_PANEL = ROOT / "ui" / "panels" / "block_library_panel.py"
PROJECT_PANEL = ROOT / "ui" / "panels" / "project_graph_panel.py"


@dataclass(frozen=True)
class Context:
    config: dict[str, object]
    ready: bool = True


def _install_workspace(tmp_path: Path):
    from ankieterm_blocks.samples import install_samples
    from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository

    source_data = ROOT / "examples" / "block_platform" / "data"
    target_data = tmp_path / "examples" / "block_platform" / "data"
    shutil.copytree(source_data, target_data, dirs_exist_ok=True)
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    first = install_samples(library, projects)
    second = install_samples(library, projects)
    return paths, library, projects, first, second


def test_bridge_and_decorators_keep_native_config_isolated() -> None:
    events: list[str] = []

    def renderer(context: Context) -> dict[str, object]:
        context.config["changed"] = True
        events.append("render")
        return context.config

    implementor = MethodEditorImplementor(renderer, component_name="JoinBlockEditor")
    pipeline = RequiredInputsDecorator(
        implementor,
        is_ready=lambda context: context.ready,
        on_missing=lambda context: {**context.config, "missing": True},
    )
    pipeline = InputContractDecorator(pipeline, render_contract=lambda context: events.append("contract"))
    pipeline = ConfigIsolationDecorator(
        pipeline,
        clone_context=lambda context, config: replace(context, config=config),
        get_config=lambda context: context.config,
    )
    pipeline = ErrorBoundaryDecorator(
        pipeline,
        get_config=lambda context: context.config,
        on_error=lambda context, exc, component: events.append(f"error:{component}"),
    )
    bridge = BlockEditorBridge(pipeline)

    original = {"value": 1}
    result = bridge.render(Context(original))

    assert original == {"value": 1}
    assert result == {"value": 1, "changed": True}
    assert events == ["contract", "render"]
    assert bridge.origin == "native-block-platform"
    assert bridge.component_name == "JoinBlockEditor"


def test_required_input_and_error_decorators_preserve_draft() -> None:
    missing = BlockEditorBridge(
        RequiredInputsDecorator(
            MethodEditorImplementor(lambda context: {"unexpected": True}, component_name="FilterBlockEditor"),
            is_ready=lambda context: context.ready,
            on_missing=lambda context: {**context.config, "blocked": True},
        )
    )
    assert missing.render(Context({"value": 2}, ready=False)) == {"value": 2, "blocked": True}

    errors: list[str] = []

    def fail(context: Context) -> dict[str, object]:
        raise FileNotFoundError("workspace unavailable")

    protected = BlockEditorBridge(
        ErrorBoundaryDecorator(
            MethodEditorImplementor(fail, component_name="JoinBlockEditor"),
            get_config=lambda context: context.config,
            on_error=lambda context, exc, component: errors.append(f"{component}:{type(exc).__name__}"),
        )
    )
    draft = {"left_dataset": "left", "join_steps": []}
    assert protected.render(Context(draft)) == draft
    assert errors == ["JoinBlockEditor:FileNotFoundError"]


def test_no_old_panel_wrapper_or_legacy_project_route_remains() -> None:
    deleted = (
        ROOT / "ankieterm_blocks" / "adapters.py",
        ROOT / "ankieterm_blocks" / "legacy_editor_bridges.py",
        ROOT / "ankieterm_blocks" / "legacy_editor_provenance.json",
        ROOT / "ui" / "panels" / "integrated_analysis_step_panel.py",
        ROOT / "survey_studio" / "condition_tree" / "workspace.py",
    )
    assert all(not path.exists() for path in deleted)

    combined = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (FRIENDLY, PATTERNS, LIBRARY_PANEL, PROJECT_PANEL)
    )
    forbidden = (
        "NativeAnkietermEditorAdapter",
        "FunctionEditorAdapter",
        "AnalysisStepPanel",
        "SurveyStudioPanel",
        "_render_full_source_tools",
        "_render_full_schema_mapping_tools",
        "_render_full_value_mapping_tools",
        "_render_rich_adapter",
        "Full Ankieterm tools",
    )
    for token in forbidden:
        assert token not in combined

    for layout_name in ("admin", "customer", "customer_restricted"):
        payload = json.loads((ROOT / "config" / "layouts" / f"{layout_name}.json").read_text(encoding="utf-8"))
        serialized = json.dumps(payload, ensure_ascii=False)
        assert "projects.legacy-ankieterm" not in serialized
        assert "integrated_analysis_step_panel" not in serialized


def test_every_builtin_has_a_dedicated_registered_editor() -> None:
    source = FRIENDLY.read_text(encoding="utf-8")
    expected = {
        "data_source": "DataSourceBlockEditor",
        "data_model": "DataModelBlockEditor",
        "column_mapping": "ColumnMappingBlockEditor",
        "value_mapping": "ValueMappingBlockEditor",
        "transform": "TransformBlockEditor",
        "filter": "FilterBlockEditor",
        "aggregation": "AggregationBlockEditor",
        "join": "JoinBlockEditor",
        "form_schema": "FormSchemaBlockEditor",
        "form_rules": "FormRulesBlockEditor",
        "form_publisher": "FormPublisherBlockEditor",
        "response_collector": "ResponseCollectorBlockEditor",
        "response_adapter": "ResponseAdapterBlockEditor",
        "preliminary_assessment": "PreliminaryAssessmentBlockEditor",
        "grouping": "GroupingBlockEditor",
        "matching": "MatchingBlockEditor",
        "chart": "ChartBlockEditor",
        "report": "ReportBlockEditor",
        "export": "ExportBlockEditor",
        "passthrough": "PassthroughBlockEditor",
    }
    assert "def register_block_editor" in source
    for implementation, class_name in expected.items():
        assert f'@register_block_editor("{implementation}")\nclass {class_name}(BaseBlockEditor):' in source

    assert "SourceManager.detect_csv_settings" in source
    assert "RichFilterWorkspace" in source
    assert "draft_survey" in source
    assert "plan_charts" in source
    assert "narrative_with_fallback" in source
    assert "ChartService" in source
    assert "def _short_workspace" in source
    assert "len(preview.frame)" in source
    assert "preview.selected" not in source


def test_strict_contracts_reject_all_pre_3_3_aliases() -> None:
    invalid = (
        ("data_source", {"delimiter": ";"}),
        ("value_mapping", {"mapping": {"status": {"A": "Aktywny"}}}),
        ("filter", {"filter_group": {"operator": "AND", "conditions": []}}),
        ("filter", {"conditions": [{"column": "x", "operator": "eq", "value": 1}]}),
        (
            "join",
            {
                "left_dataset": "a",
                "join_steps": [
                    {"right_dataset": "b", "how": "left", "on": "id", "validate": "one_to_one"}
                ],
            },
        ),
        ("join", {"how": "left", "on": "id"}),
        ("form_schema", {"schema": {"name": "Old"}}),
        ("form_schema", {"form_schema": {"name": "Old", "questions": []}}),
    )
    for implementation, config in invalid:
        with pytest.raises(ValidationError):
            validate_block_config(implementation, config)


def test_native_canonical_contracts_use_one_shape() -> None:
    join = validate_block_config(
        "join",
        {
            "left_dataset": "left",
            "join_steps": [
                {
                    "right_dataset": "right",
                    "how": "left",
                    "on": "id",
                    "relationship": "one_to_one",
                }
            ],
        },
    )
    assert join["join_steps"][0]["relationship"] == "one_to_one"
    assert "validate" not in join["join_steps"][0]

    form = validate_block_config(
        "form_schema",
        {
            "form_schema": {
                "schema_id": "form-1",
                "name": "Formularz",
                "sections": [
                    {
                        "section_id": "main",
                        "title": "Dane",
                        "metadata": {"source": "native"},
                        "fields": [
                            {
                                "field_id": "email",
                                "section_id": "main",
                                "label": "E-mail",
                                "field_type": "email",
                            }
                        ],
                    }
                ],
            }
        },
    )
    assert form["form_schema"]["sections"][0]["metadata"] == {"source": "native"}
    field = form["form_schema"]["sections"][0]["fields"][0]
    assert set(field).issuperset({"field_id", "section_id", "label", "field_type"})
    assert "questions" not in form["form_schema"]
    assert "schema" not in form


def test_condition_tree_runtime_is_ui_independent_and_canonical() -> None:
    import pandas as pd

    before = "streamlit" in sys.modules
    from survey_studio.condition_tree import tree_to_mask, tree_to_natural, tree_to_select, tree_to_sql

    frame = pd.DataFrame({"id": [1, 2, 3], "score": [2, 4, 5]})
    tree = {
        "type": "group",
        "id": "g-root",
        "children1": {
            "r-score": {
                "type": "rule",
                "id": "r-score",
                "properties": {"field": "score", "operator": "greater_or_equal", "value": 4},
            }
        },
        "properties": {"conjunction": "AND", "not": False},
    }
    assert frame.loc[tree_to_mask(frame, tree), "id"].tolist() == [2, 3]
    assert tree_to_sql(tree)
    assert tree_to_select(tree).upper().startswith("SELECT")
    assert tree_to_natural(tree)
    if not before:
        assert "streamlit" not in sys.modules


def test_project_instance_validation_rejects_legacy_local_overrides(tmp_path: Path) -> None:
    from ankieterm_blocks.graph import GraphEditorService

    _, library, projects, _, _ = _install_workspace(tmp_path)
    editor = GraphEditorService(library, projects)
    with pytest.raises(ValidationError):
        editor.update_instance(
            "project_ankieter_full",
            "ank_filter",
            local_overrides={"filter_group": {"operator": "AND", "conditions": []}},
        )
    project = projects.get("project_ankieter_full")
    assert project is not None
    assert "filter_group" not in project.instances["ank_filter"].local_overrides


def test_source_picker_exposes_existing_definitions_and_visible_input_provenance() -> None:
    source = LIBRARY_PANEL.read_text(encoding="utf-8")
    for token in (
        "Currently defined data sources",
        "Use as input",
        "__definition__::",
        "No data source is selected. All reusable data sources are listed below for direct use.",
        "Selected input: {source}",
        "ankieterm_source_label",
        "ankieterm_source_id",
        "Data source / input for this block editor",
    ):
        assert token in source

    editor_source = FRIENDLY.read_text(encoding="utf-8")
    for token in (
        "Upload file",
        "SourceManager.detect_csv_settings",
        "SourceManager.preview_candidate",
        "column_types",
        "detected_schema",
        "Input data",
    ):
        assert token in editor_source


def test_graph_is_vertical_and_graphical_and_form_modes_share_project_graph() -> None:
    source = PROJECT_PANEL.read_text(encoding="utf-8")
    for token in (
        "Large graphical canvas",
        "Table, tree and friendly forms",
        "options=[820, 980, 1040, 1160, 1280]",
        "value=1040",
        "render_friendly_config_editor(",
        "local_overrides",
        "Available project inputs",
        "Add and connect",
    ):
        assert token in source

    graph_source = (ROOT / "ankieterm_blocks" / "graph.py").read_text(encoding="utf-8")
    assert "flowchart TB" in graph_source
    assert "rankdir=TB" in graph_source
    assert "rank * self.VERTICAL_SPACING" in graph_source
    assert "_positions_overlap" in graph_source


def test_sample_install_is_idempotent_and_vertical_layout_is_derived(tmp_path: Path) -> None:
    from ankieterm_blocks.graph import GraphExporter, GraphValidator
    from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS

    _, library, projects, first, second = _install_workspace(tmp_path)
    assert len(first["definitions"]) == 46
    assert len(first["projects"]) == len(set(SAMPLE_PROJECT_IDS.values()))
    assert second == {"definitions": [], "projects": []}
    assert sorted(project.project_id for project in projects.list_projects()) == sorted(set(SAMPLE_PROJECT_IDS.values()))

    validator = GraphValidator(library, projects)
    exporter = GraphExporter(library)
    project = projects.get("project_ankieter_full")
    assert project is not None
    validation = validator.validate(project)
    assert validation.valid
    view = exporter.auto_layout(project)
    for connection in project.connections:
        if connection.source_project_id:
            continue
        assert view.nodes[connection.target_instance_id].y > view.nodes[connection.source_instance_id].y
    assert exporter.to_mermaid(project).startswith("flowchart TB")
    assert "rankdir=TB" in exporter.to_dot(project)


def test_all_four_native_projects_execute_ready_and_generate_rich_reports(tmp_path: Path) -> None:
    from ankieterm_blocks.models import ExecutionMode, RuntimeStatus
    from ankieterm_blocks.runtime import ArtifactCodec, ProjectRuntime
    from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS
    from ankieterm_blocks.storage import ArtifactRepository, ExecutionRepository
    from ankieterm_blocks.testing import run_interactive_sample_to_ready

    _, library, projects, _, _ = _install_workspace(tmp_path)
    artifacts = ArtifactRepository(projects)
    executions = ExecutionRepository(projects)
    runtime = ProjectRuntime(library, projects, artifacts, executions)
    codec = ArtifactCodec(artifacts)

    ready: dict[str, str] = {}
    report_paths: list[Path] = []
    for key in ("ankieter", "clustering", "pycaret", "crm_join"):
        project_id = SAMPLE_PROJECT_IDS[key]
        initial, execution, _response = run_interactive_sample_to_ready(
            runtime, projects, artifacts, project_id, mode=ExecutionMode.ALL
        )
        if key == "ankieter":
            assert initial.status == RuntimeStatus.WAITING
            assert initial.waiting_instance_id == "ank_collect"
        ready[project_id] = str(execution.status)
        assert execution.status == RuntimeStatus.READY, execution.error
        assert execution.final_artifact_ids
        assert all(step.status in {RuntimeStatus.READY, RuntimeStatus.DISABLED} for step in execution.steps.values())
        report_artifacts = [
            artifacts.get(project_id, artifact_id)
            for artifact_id in execution.final_artifact_ids
        ]
        report_artifact = next(
            artifact for artifact in report_artifacts if artifact is not None and artifact.artifact_type == "report"
        )
        payload = codec.load(report_artifact).data
        html_path = Path(str(payload["html_path"]))
        html = html_path.read_text(encoding="utf-8")
        assert 'id="ankieterm-project-graph"' in html
        assert (
            "project_graph_ui.png" in html
            or "project-graph-ui-snapshot" in html
            or "data:image/png" in html
            or "<svg" in html
        )
        assert "Lineage" in html
        assert "Input artifact classes" in html
        report_paths.append(html_path)

    assert set(ready.values()) == {"READY"}
    assert len(report_paths) == 4

    crm_execution = executions.list(SAMPLE_PROJECT_IDS["crm_join"])[-1]
    join_step = crm_execution.steps["crm_join"]
    assert join_step.status == RuntimeStatus.READY
    assert join_step.input_artifact_ids


def test_project_instance_uses_same_native_editor_and_project_graph_state() -> None:
    source = PROJECT_PANEL.read_text(encoding="utf-8")
    assert "render_friendly_config_editor(" in source
    assert "local_overrides" in source
    assert "ProjectGraph" in source


def test_every_builtin_profile_uses_its_canonical_contract() -> None:
    from ankieterm_blocks.editor_support import IMPLEMENTATION_PROFILES

    for implementation, profile in IMPLEMENTATION_PROFILES.items():
        validated = validate_block_config(implementation, profile.get("default_config") or {})
        assert isinstance(validated, dict), implementation
    assert "form_schema" in IMPLEMENTATION_PROFILES["form_schema"]["default_config"]
    assert "schema" not in IMPLEMENTATION_PROFILES["form_schema"]["default_config"]
