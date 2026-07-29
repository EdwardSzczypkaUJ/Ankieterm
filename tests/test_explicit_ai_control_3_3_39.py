from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from ankieterm_blocks.ai_assistance import (
    apply_assistance_changes,
    execute_assistance,
    resolved_context_scope,
    resolved_mode,
)
from ankieterm_blocks.config_contracts import (
    CONFIG_MODELS,
    FormFieldConfig,
    TransformOperationConfig,
    config_schema,
    validate_block_config,
)
from ankieterm_blocks.models import ProjectGraph
from ankieterm_blocks.project_management import ProjectManager
from ankieterm_blocks.report_design import ReportDesignRequest, ReportDesignService
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)
from survey_studio.ai import StructuredConfigChange

ROOT = Path(__file__).resolve().parents[1]


def test_every_native_top_level_config_exposes_explicit_ai_assistance() -> None:
    assert CONFIG_MODELS
    for implementation, model in CONFIG_MODELS.items():
        schema = config_schema(implementation)
        assert "ai_assistance" in schema.get("properties", {}), implementation
        validated = model.model_validate({}).model_dump(mode="python")
        assert validated["ai_assistance"]["mode"] == "inherit"
        assert validated["ai_assistance"]["context_scope"] == "profile"
        assert validated["ai_assistance"]["allow_runtime_ai"] is False


def test_nested_domain_items_do_not_get_a_second_ai_policy() -> None:
    assert "ai_assistance" not in TransformOperationConfig.model_fields
    assert "ai_assistance" not in FormFieldConfig.model_fields


def test_inherit_resolves_project_policy_and_stable_defaults() -> None:
    config = {"ai_assistance": {"mode": "inherit", "context_scope": ""}}
    assert resolved_mode(config, {"mode": "local"}) == "local"
    assert resolved_mode(config, {"mode": "ai_required"}) == "ai_required"
    assert resolved_mode(config, {}) == "manual"
    assert resolved_context_scope(config, {"context_scope": "schema_only"}) == "schema_only"


def test_local_data_model_and_transformation_assistance_are_reviewable() -> None:
    frame = pd.DataFrame(
        {
            "customer_id": [1, 2, 3],
            "age_band": ["18-24", "25-34", None],
            "score": [1.0, None, 3.5],
        }
    )
    model_plan = execute_assistance(
        implementation="data_model",
        config=validate_block_config("data_model", {}),
        frame=frame,
        frames={"dataset": frame},
        workspace_dir=None,
        mode="local",
        goal="Infer types and semantic roles.",
        context_scope="profile",
    )
    assert model_plan.source == "local"
    paths = {item.path for item in model_plan.plan.changes}
    assert {"/types", "/roles", "/nullable"} <= paths

    transform_plan = execute_assistance(
        implementation="transform",
        config=validate_block_config("transform", {}),
        frame=frame,
        frames={"dataset": frame},
        workspace_dir=None,
        mode="local",
        goal="Fill missing values conservatively.",
        context_scope="profile",
    )
    assert transform_plan.source == "local"
    operation_change = next(item for item in transform_plan.plan.changes if item.path == "/operations")
    applied = apply_assistance_changes("transform", validate_block_config("transform", {}), [operation_change])
    fill_columns = {
        column
        for operation in applied["operations"]
        if operation["type"] == "fillna"
        for column in operation["columns"]
    }
    assert {"age_band", "score"} <= fill_columns


def test_ai_required_without_provider_never_falls_back_silently(tmp_path: Path, monkeypatch) -> None:
    for key in (
        "MML_OPENAI_API_KEY",
        "OPENAI_API_KEY",
        "AI_API_KEY",
        "MML_MODEL",
        "AI_MODEL",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("MML_PROVIDER", "none")

    execution = execute_assistance(
        implementation="chart",
        config=validate_block_config("chart", {}),
        frame=pd.DataFrame({"segment": ["A", "B"], "value": [1, 2]}),
        frames={},
        workspace_dir=tmp_path,
        mode="ai_required",
        goal="Create two charts.",
        context_scope="profile",
    )
    assert execution.requested_ai is True
    assert execution.source == "none"
    assert not execution.plan.changes
    assert execution.error

    with pytest.raises(RuntimeError, match="AI"):
        ReportDesignService(tmp_path).generate(
            ReportDesignRequest(
                report_type="clustering",
                goal="Explain clusters.",
                assistance_mode="ai_required",
                prefer_ai=True,
            ),
            pd.DataFrame({"cluster": [0, 1], "count": [10, 20]}),
        )


def test_ai_changes_cannot_modify_policy_or_credentials() -> None:
    base = validate_block_config("data_source", {})
    with pytest.raises(ValueError, match="own policy"):
        apply_assistance_changes(
            "data_source",
            base,
            [StructuredConfigChange(path="/ai_assistance/mode", value_json='"ai_required"')],
        )
    for secret_path in ("/api_key", "/password", "/access_token"):
        with pytest.raises(ValueError, match="credentials|secrets"):
            apply_assistance_changes(
                "data_source",
                base,
                [StructuredConfigChange(path=secret_path, value_json='"secret"')],
            )


def test_project_ai_policy_is_metadata_only(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    artifacts = ArtifactRepository(projects)
    executions = ExecutionRepository(projects)
    manager = ProjectManager(library, projects, artifacts, executions)
    created = projects.create(ProjectGraph(project_id="project_ai_policy", name="AI policy"))
    revision = created.graph_revision

    updated = manager.update_ai_policy(
        created.project_id,
        mode="ai_preferred",
        context_scope="schema_only",
    )
    assert updated.graph_revision == revision
    assert updated.metadata["ai_policy"] == {
        "mode": "ai_preferred",
        "context_scope": "schema_only",
    }


def test_native_editor_pipeline_has_universal_ai_control_before_business_form() -> None:
    pattern_source = (ROOT / "ankieterm_blocks" / "editor_patterns.py").read_text(encoding="utf-8")
    editor_source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    assistance_source = (ROOT / "ankieterm_blocks" / "ai_assistance.py").read_text(encoding="utf-8")
    workspace_source = (ROOT / "ui" / "panels" / "project_workspace_panel.py").read_text(encoding="utf-8")
    graph_source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")

    assert "class AIAssistanceDecorator" in pattern_source
    assert "How should this block be assisted?" in editor_source
    assert "Generate a configuration proposal" in editor_source
    assert "AI required — do not fall back silently" in assistance_source
    assert "project_ai_policy" in graph_source
    assert "update_ai_policy" in workspace_source
    assert "AIAssistanceDecorator(" in editor_source


def test_report_studio_uses_same_explicit_mode_instead_of_a_second_ai_toggle() -> None:
    source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    assert "assistance_mode=assistant_mode" in source
    assert "Design method" in source
    assert "Use configured AI when available" not in source
    assert 'disabled=assistant_mode not in {"ai_preferred", "ai_required"}' in source
