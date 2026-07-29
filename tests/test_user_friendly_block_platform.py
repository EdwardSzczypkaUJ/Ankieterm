from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest
from pydantic import ValidationError

from ankieterm_blocks.config_contracts import validate_block_config
from ankieterm_blocks.graph import GraphExporter
from ankieterm_blocks.models import BlockDefinition, PortSpec, ProjectExecution, ProjectGraph
from ankieterm_blocks.reporting import generate_rich_report
from ankieterm_blocks.storage import LibraryRepository, PlatformPaths
from ankieterm_blocks.testing import DefinitionTester
from core.i18n import get_supported_languages
from survey_studio.condition_tree import (
    add_rule,
    empty_tree,
    sql_to_tree,
    tree_to_mask,
    tree_to_natural,
    tree_to_select,
    tree_to_sql,
)

ROOT = Path(__file__).resolve().parents[1]


def _definition(
    definition_id: str,
    implementation: str,
    *,
    inputs: list[PortSpec],
    outputs: list[PortSpec],
) -> BlockDefinition:
    return BlockDefinition(
        definition_id=definition_id,
        block_type=implementation,
        category="tests",
        name=definition_id,
        implementation=implementation,
        input_ports=inputs,
        output_ports=outputs,
    )


def test_language_fallback_never_selects_encoded_russian_first() -> None:
    languages = get_supported_languages()
    assert languages[:2] == ["english", "polski"]
    assert not languages[0].startswith("#U")


def test_friendly_editors_cover_every_builtin_and_reuse_domain_services_directly() -> None:
    source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    for class_name in (
        "DataSourceBlockEditor",
        "DataModelBlockEditor",
        "ColumnMappingBlockEditor",
        "ValueMappingBlockEditor",
        "TransformBlockEditor",
        "FilterBlockEditor",
        "AggregationBlockEditor",
        "JoinBlockEditor",
        "FormSchemaBlockEditor",
        "FormRulesBlockEditor",
        "FormPublisherBlockEditor",
        "ResponseCollectorBlockEditor",
        "ResponseAdapterBlockEditor",
        "GroupingBlockEditor",
        "MatchingBlockEditor",
        "ChartBlockEditor",
        "ReportBlockEditor",
        "ExportBlockEditor",
        "PassthroughBlockEditor",
    ):
        assert f"class {class_name}(BaseBlockEditor)" in source
    assert "_EDITOR_REGISTRY" in source
    assert "RichFilterWorkspace" in source
    assert "plan_charts" in source
    assert "narrative_with_fallback" in source
    assert "draft_survey" in source
    assert "ChartService" in source
    assert "SourceManager" in source
    assert "AnalysisStepPanel" not in source
    assert "SurveyStudioPanel" not in source

    library_panel = (ROOT / "ui" / "panels" / "block_library_panel.py").read_text(encoding="utf-8")
    graph_panel = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    assert "render_friendly_config_editor" in library_panel
    assert "Block-specific configuration editor" in library_panel
    assert "Expert mode. JSON" in library_panel
    assert "render_friendly_config_editor" in graph_panel
    assert "Expert tools — optional" in graph_panel
    assert "Enable raw JSON editing for this instance" in graph_panel


def test_graph_has_large_vertical_canvas_and_complete_non_graphical_editor() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    exporter = (ROOT / "ankieterm_blocks" / "graph.py").read_text(encoding="utf-8")
    assert "Large graphical canvas" in source
    assert "Table, tree and friendly forms" in source
    assert "options=[820, 980, 1040, 1160, 1280]" in source
    assert "value=1040" in source
    assert "_render_form_step_selector" in source
    assert "_render_connection_fallback" in source
    assert "Both interfaces edit the same ProjectGraph and stay synchronized." in source
    assert "flowchart TB" in exporter
    assert "rankdir=TB" in exporter


def test_condition_tree_is_the_only_executable_filter_contract(tmp_path: Path) -> None:
    frame = pd.DataFrame(
        {
            "id": [1, 2, 3, 4, 5],
            "age": [17, 18, 32, 44, 29],
            "city": ["Warszawa", "Warszawa", "Kraków", "Warszawa", "Gdańsk"],
        }
    )
    tree = add_rule(empty_tree(), field="age", operator="greater_or_equal", value=18)
    tree = add_rule(tree, field="city", operator="select_any_in", value=["Warszawa", "Kraków"])
    definition = _definition(
        "friendly_filter",
        "filter",
        inputs=[PortSpec(name="dataset", artifact_type="dataset")],
        outputs=[PortSpec(name="dataset", artifact_type="dataset")],
    )
    tester = DefinitionTester(LibraryRepository(PlatformPaths(tmp_path)))

    result, tree_outputs = tester.run(definition, config={"condition_tree": tree}, inputs={"dataset": frame})
    assert result.status == "PASSED"
    assert tree_outputs["dataset"].data["id"].tolist() == [2, 3, 4]

    assert tree_to_natural(tree)
    assert tree_to_sql(tree)
    round_trip = sql_to_tree(tree_to_select(tree), columns=frame.columns)
    assert frame.loc[tree_to_mask(frame, round_trip), "id"].tolist() == [2, 3, 4]

    with pytest.raises(ValidationError):
        validate_block_config("filter", {"filter_group": {"operator": "AND", "conditions": []}})
    with pytest.raises(ValidationError):
        validate_block_config("filter", {"sql": tree_to_select(tree), "execution_mode": "sql"})


def test_join_native_plan_requires_named_datasets_and_supports_different_keys(tmp_path: Path) -> None:
    left = pd.DataFrame({"customer_id": [1, 2, 3], "name": ["A", "B", "C"]})
    right = pd.DataFrame({"crm_id": [1, 3], "segment": ["gold", "silver"]})
    left.attrs["ankieterm_source_label"] = "customers"
    right.attrs["ankieterm_source_label"] = "crm"
    definition = _definition(
        "friendly_join",
        "join",
        inputs=[PortSpec(name="datasets", artifact_type="dataset", multiple=True)],
        outputs=[PortSpec(name="dataset", artifact_type="dataset")],
    )
    tester = DefinitionTester(LibraryRepository(PlatformPaths(tmp_path)))
    result, outputs = tester.run(
        definition,
        config={
            "left_dataset": "customers",
            "join_steps": [
                {
                    "right_dataset": "crm",
                    "how": "left",
                    "left_on": "customer_id",
                    "right_on": "crm_id",
                    "suffixes": ["_left", "_crm"],
                    "drop_right_keys": True,
                    "relationship": "one_to_one",
                }
            ],
        },
        inputs={"datasets": [left, right]},
    )
    assert result.status == "PASSED", result.message
    value = outputs["dataset"]
    assert value.data["segment"].fillna("").tolist() == ["gold", "", "silver"]
    assert "crm_id" not in value.data.columns
    assert value.metadata["left_dataset"] == "customers"
    assert value.metadata["join_steps"][0]["keys"] == ["customer_id", "crm_id"]


def test_report_preserves_explicit_titles_and_rich_configuration(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    project = ProjectGraph(project_id="report-friendly", name="Raport przyjazny", description="Opis projektu")
    execution = ProjectExecution(project_id=project.project_id, project_revision=project.graph_revision, plan=[])
    frame = pd.DataFrame({"department": ["IT", "IT", "Sales"], "score": [5, 4, 3]})
    html_path, bundle = generate_rich_report(
        project_dir=tmp_path / "report_project",
        project=project,
        execution=execution,
        frame=frame,
        config={
            "title": "Tytuł użytkownika",
            "description": "Opis użytkownika",
            "language": "pl",
            "theme": "professional",
            "sections": [
                {"key": "executive_summary", "title": "Moje podsumowanie", "enabled": True, "order": 10},
                {"key": "findings", "title": "Najważniejsze ustalenia", "enabled": True, "order": 20},
                {"key": "recommendations", "title": "Co robimy dalej", "enabled": True, "order": 30},
            ],
            "executive_summary": "Ręcznie wpisane podsumowanie.",
            "findings": ["Fakt pierwszy"],
            "recommendations": ["Działanie pierwsze"],
            "evaluator_profile": {
                "name": "Komitet jakości",
                "role": "Oceniający",
                "perspective": "Jakość i ryzyko",
                "target_audience": "Zarząd",
                "decision_context": "Decyzja kwartalna",
                "tone": "critical",
                "evidence_standard": "strict",
                "risk_attitude": "conservative",
            },
        },
        exporter=GraphExporter(library),
        input_summary={"dataset": 1},
    )
    html = html_path.read_text(encoding="utf-8")
    for text in (
        "Tytuł użytkownika",
        "Moje podsumowanie",
        "Najważniejsze ustalenia",
        "Co robimy dalej",
        "Ręcznie wpisane podsumowanie.",
    ):
        assert text in html
    assert "Graf projektu" in html
    assert "plotly" in html.casefold() or "project-graph-svg" in html

    persisted = json.loads(Path(bundle["configuration"]).read_text(encoding="utf-8"))
    assert persisted["section_titles"] == {
        "executive_summary": "Moje podsumowanie",
        "findings": "Najważniejsze ustalenia",
        "recommendations": "Co robimy dalej",
    }
    assert persisted["evaluator_profile"] == "Komitet jakości"
