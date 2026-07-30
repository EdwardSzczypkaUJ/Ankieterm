from __future__ import annotations

import json
from pathlib import Path

from ankieterm_blocks.ai_demo import evaluate_ai_demo_readiness
from ankieterm_blocks.models import BlockDefinition, ProjectGraph
from core.ai_provider_config import AIProviderSnapshot
from survey_studio.ai import AIConfiguration

ROOT = Path(__file__).resolve().parents[1]
PROJECT_IDS = {
    "project_ai_customer_segmentation",
    "project_ai_data_quality_audit",
    "project_ai_operational_kpi",
    "project_ai_customer_matching_no_form",
}


def _snapshot(*, provider: str, model: str, key: bool = False) -> AIProviderSnapshot:
    return AIProviderSnapshot(
        env_path=ROOT / ".env",
        provider=provider,
        model=model,
        temperature=0.1,
        openai_key_present=key,
        openai_base_url="https://api.openai.com/v1",
        ollama_host="http://localhost:11434",
    )


def test_ai_live_projects_require_external_provider_without_fallback() -> None:
    for project_id in sorted(PROJECT_IDS):
        payload = json.loads((ROOT / "Projects_Graph" / project_id / "project.json").read_text(encoding="utf-8"))
        project = ProjectGraph.model_validate(payload)
        assert project.metadata["ai_policy"] == {"mode": "ai_required", "context_scope": "profile"}
        assert project.metadata["ai_demo"]["requires_external_provider"] is True
        assert project.metadata["ai_demo"]["allow_local_fallback"] is False
        assert project.metadata["ai_demo"]["quality_score_kind"] == "report_template_quality"
        blocked = evaluate_ai_demo_readiness(project, _snapshot(provider="disabled", model="gpt-4.1-mini"))
        assert blocked.run_blocked is True
        ready = evaluate_ai_demo_readiness(project, _snapshot(provider="openai", model="gpt-4.1-mini", key=True))
        assert ready.run_blocked is False


def test_ai_live_definitions_inherit_project_policy_and_reports_use_runtime_ai() -> None:
    definitions_root = ROOT / "BlockLibrary" / "definitions"
    definitions = []
    for draft in sorted(definitions_root.glob("def_ai_*/draft.json")):
        definition = BlockDefinition.model_validate(json.loads(draft.read_text(encoding="utf-8")))
        definitions.append(definition)
        assistance = dict(definition.default_config.get("ai_assistance") or {})
        assert assistance.get("mode") == "inherit"
        assert definition.metadata.get("ai_live_example") is True
        if definition.implementation == "report":
            assert assistance.get("allow_runtime_ai") is True
            assert definition.default_config.get("use_ai") is True
        else:
            assert assistance.get("allow_runtime_ai") is False
    assert len(definitions) == 21


def test_auto_provider_selects_openai_only_when_key_is_present() -> None:
    configured = AIConfiguration.from_environment(
        {"MML_PROVIDER": "auto", "MML_OPENAI_API_KEY": "sk-test", "MML_MODEL": "gpt-4.1-mini"}
    )
    assert configured.provider == "openai"
    assert configured.enabled is True
    missing = AIConfiguration.from_environment({"MML_PROVIDER": "auto", "MML_MODEL": "gpt-4.1-mini"})
    assert missing.provider == "disabled"
    assert missing.enabled is False


def test_project_run_screen_contains_explicit_ai_live_gate() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    assert "evaluate_ai_demo_readiness" in source
    assert "This AI LIVE example requires a configured external AI provider" in source
    assert "ai_run_blocked" in source


def test_project_overview_contains_global_provider_setup_and_live_test() -> None:
    source = (ROOT / "ui" / "panels" / "project_workspace_panel.py").read_text(encoding="utf-8")
    assert "Live AI demonstration readiness" in source
    assert "save_ai_provider_configuration" in source
    assert "Test the configured AI provider" in source
    assert "plan_block_configuration" in source
