from __future__ import annotations

import ast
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
from ankieterm_blocks.models import BlockDefinition

ROOT = Path(__file__).resolve().parents[1]
FRIENDLY = ROOT / "ankieterm_blocks" / "friendly_editors.py"
LIBRARY_PANEL = ROOT / "ui" / "panels" / "block_library_panel.py"
PROJECT_PANEL = ROOT / "ui" / "panels" / "project_graph_panel.py"
PLATFORM_FILES = [
    ROOT / "ankieterm_blocks" / "editor_patterns.py",
    FRIENDLY,
    LIBRARY_PANEL,
    PROJECT_PANEL,
]


@dataclass(frozen=True)
class Context:
    config: dict[str, object]
    ready: bool = True


def test_native_bridge_and_decorators_keep_config_isolated() -> None:
    events: list[str] = []

    def renderer(context: Context) -> dict[str, object]:
        context.config["changed"] = True
        events.append("render")
        return context.config

    implementor = MethodEditorImplementor(renderer, component_name="ValueMappingBlockEditor")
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
    assert bridge.component_name == "ValueMappingBlockEditor"


def test_required_input_and_error_decorators_preserve_the_native_draft() -> None:
    missing = BlockEditorBridge(
        RequiredInputsDecorator(
            MethodEditorImplementor(lambda context: {"unexpected": True}, component_name="JoinBlockEditor"),
            is_ready=lambda context: context.ready,
            on_missing=lambda context: {**context.config, "blocked": True},
        )
    )
    assert missing.render(Context({"value": 2}, ready=False)) == {"value": 2, "blocked": True}

    errors: list[str] = []

    def fail(context: Context) -> dict[str, object]:
        raise FileNotFoundError("native workspace unavailable")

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


def test_every_builtin_has_a_dedicated_editor_class_and_registration() -> None:
    source = FRIENDLY.read_text(encoding="utf-8")
    tree = ast.parse(source)
    implementations: dict[str, str] = {}
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        if not any(isinstance(base, ast.Name) and base.id == "BaseBlockEditor" for base in node.bases):
            continue
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Name):
                continue
            if decorator.func.id != "register_block_editor" or not decorator.args:
                continue
            arg = decorator.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                implementations[arg.value] = node.name
    assert implementations == {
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
    assert "return self.bridge.render(context)" in source
    assert "MethodEditorImplementor" in source


def test_new_block_platform_contains_no_old_panel_bridge_or_compatibility_adapter() -> None:
    combined = "\n".join(path.read_text(encoding="utf-8") for path in PLATFORM_FILES)
    forbidden = (
        "NativeAnkietermEditorAdapter",
        "FunctionEditorAdapter",
        "SpecialisedEditorAdapter",
        "AnalysisStepPanel",
        "SurveyStudioPanel",
        "full_tools",
        "legacy_editor_bridges",
        "legacy_schema_mapping_id",
    )
    for token in forbidden:
        assert token not in combined
    assert "calls shared Ankieterm services directly; no old application panel is embedded" in combined


def test_block_definition_rejects_removed_adapter_field() -> None:
    with pytest.raises(ValidationError):
        BlockDefinition.model_validate(
            {
                "definition_id": "def-native",
                "block_type": "filter",
                "category": "filters",
                "name": "Filter",
                "implementation": "filter",
                "adapter": {"panel": "old"},
            }
        )


@pytest.mark.parametrize(
    ("implementation", "old_config"),
    [
        ("filter", {"filter_group": {"operator": "AND", "conditions": []}}),
        ("filter", {"execution_mode": "sql", "sql": "SELECT * FROM data"}),
        ("join", {"how": "left", "on": "id"}),
        ("join", {"left_dataset": "left", "join_steps": [{"right_dataset": "right", "how": "left"}]}),
        ("form_schema", {"questions": [{"question_id": "q1", "text": "Name", "type": "text"}]}),
        ("response_collector", {"responses_path": "responses.json"}),
    ],
)
def test_old_configuration_aliases_are_rejected(implementation: str, old_config: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        validate_block_config(implementation, old_config)


def test_panels_use_one_native_editor_for_library_and_project_instances() -> None:
    library = LIBRARY_PANEL.read_text(encoding="utf-8")
    project = PROJECT_PANEL.read_text(encoding="utf-8")
    assert "render_friendly_config_editor(" in library
    assert "render_friendly_config_editor(" in project
    assert "Block-specific configuration editor" in library
    assert "Expert tools — optional" in project
    assert "Enable raw JSON editing for this instance" in project
    assert "the same ProjectGraph" in project
