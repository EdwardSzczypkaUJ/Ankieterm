from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from ankieterm_blocks.ai_assistance import (
    apply_assistance_changes,
    config_signature,
    execute_assistance,
    pending_config_envelope,
    resolve_pending_config,
)
from ankieterm_blocks.assistance_application import (
    apply_chart_plan,
    apply_chart_suggestion,
    apply_form_draft,
    apply_report_chart_plan,
    apply_report_narrative,
)
from ankieterm_blocks.config_contracts import CONFIG_MODELS, validate_block_config
from survey_studio.ai import StructuredConfigChange
from survey_studio.domain import ChartSpec, NarrativePlan, Question, SurveyDraftPlan

ROOT = Path(__file__).resolve().parents[1]


def _frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "age": ["18-24", "25-34", None, "35-44"],
            "score": [1.0, 2.5, None, 4.0],
            "category": ["A", "B", "A", "C"],
            "email": ["a@example.invalid", "b@example.invalid", None, "d@example.invalid"],
        }
    )


@pytest.mark.parametrize("implementation", sorted(CONFIG_MODELS))
def test_local_advice_can_be_applied_and_validated_for_every_native_block(
    implementation: str,
    tmp_path: Path,
) -> None:
    model = CONFIG_MODELS[implementation]
    config = model().model_dump(mode="python")
    frame = _frame()
    execution = execute_assistance(
        implementation=implementation,
        config=config,
        frame=frame,
        frames={"dataset": frame, "right": frame.copy()},
        workspace_dir=tmp_path,
        mode="local",
        goal="Prepare a useful, conservative and reviewable configuration.",
        context_scope="profile",
    )

    assert execution.source == "local"
    applied = apply_assistance_changes(implementation, config, execution.plan.changes)
    assert validate_block_config(implementation, applied) == applied


def test_pending_advice_draft_survives_rerun_until_saved_or_replaced() -> None:
    persisted = validate_block_config("chart", {})
    draft = apply_chart_suggestion(
        persisted,
        ChartSpec(title="AI chart", chart_type="bar", x="category", aggregation="count"),
    )
    envelope = pending_config_envelope(persisted, draft, source="ai", operation="chart advice")

    active, state = resolve_pending_config(persisted, envelope)
    assert state == "active"
    assert active["spec"]["title"] == "AI chart"

    saved, state = resolve_pending_config(draft, envelope)
    assert state == "saved"
    assert saved == draft

    externally_changed = {**persisted, "dashboard_title": "Another revision"}
    stale, state = resolve_pending_config(externally_changed, envelope)
    assert state == "stale"
    assert stale["dashboard_title"] == "Another revision"


def test_chart_selected_suggestion_updates_real_primary_and_executable_chart_set() -> None:
    base = validate_block_config(
        "chart",
        {
            "spec": {"title": "Old", "chart_type": "bar", "x": "age"},
            "specs": [
                {"title": "Old first", "chart_type": "bar", "x": "age"},
                {"title": "Second", "chart_type": "histogram", "x": "score"},
            ],
        },
    )
    applied = apply_chart_suggestion(
        base,
        ChartSpec(
            title="Suggested categories",
            chart_type="bar",
            x="category",
            aggregation="count",
            legend_title="Category",
        ),
        target="primary",
    )

    assert applied["spec"]["title"] == "Suggested categories"
    assert applied["specs"][0]["title"] == "Suggested categories"
    assert applied["specs"][1]["title"] == "Second"


def test_complete_chart_plan_populates_primary_and_every_collapsible_chart() -> None:
    applied = apply_chart_plan(
        validate_block_config("chart", {}),
        [
            ChartSpec(title="Counts", chart_type="bar", x="category", aggregation="count"),
            ChartSpec(title="Score", chart_type="histogram", x="score", aggregation="none"),
        ],
    )
    assert [item["title"] for item in applied["specs"]] == ["Counts", "Score"]
    assert applied["spec"] == applied["specs"][0]


def test_form_draft_is_merged_into_native_form_schema_not_only_session_text() -> None:
    plan = SurveyDraftPlan(
        title="Course feedback",
        description="Short feedback form",
        questions=[
            Question(label="How useful was the course?", question_type="rating", required=True, order=10),
            Question(label="What should be improved?", question_type="textarea", order=20),
        ],
    )
    applied = apply_form_draft(
        validate_block_config("form_schema", {}),
        plan,
        goal="Collect actionable course feedback.",
        mode="replace",
    )
    fields = [field for section in applied["form_schema"]["sections"] for field in section["fields"]]
    assert applied["form_schema"]["name"] == "Course feedback"
    assert [field["label"] for field in fields] == [
        "How useful was the course?",
        "What should be improved?",
    ]


def test_report_narrative_and_chart_plan_update_strict_report_configuration() -> None:
    base = validate_block_config("report", {})
    narrative = NarrativePlan(
        executive_summary="Three clusters were found.",
        findings=["Cluster 0 is the largest."],
        risks=["The result depends on selected features."],
        recommendations=["Review cluster profiles with a domain expert."],
    )
    applied = apply_report_narrative(
        base,
        narrative,
        source="ai",
        provider="openai",
        model="test-model",
    )
    assert applied["executive_summary"] == "Three clusters were found."
    assert applied["narrative_source"] == "ai"

    applied = apply_report_chart_plan(
        applied,
        [
            ChartSpec(title="Cluster sizes", chart_type="bar", x="_group_id", aggregation="count"),
            ChartSpec(title="Scores", chart_type="histogram", x="score", aggregation="none"),
        ],
        source="local",
        error="AI provider unavailable",
    )
    assert [item["title"] for item in applied["charts"]] == ["Cluster sizes", "Scores"]
    assert applied["chart_plan_source"] == "local"
    assert applied["chart_plan_error"] == "AI provider unavailable"


def test_assistance_can_change_token_business_settings_but_not_credentials() -> None:
    publisher = validate_block_config("form_publisher", {})
    updated = apply_assistance_changes(
        "form_publisher",
        publisher,
        [StructuredConfigChange(path="/token_mode", value_json='"required"')],
    )
    assert updated["token_mode"] == "required"

    collector = validate_block_config("response_collector", {})
    updated_collector = apply_assistance_changes(
        "response_collector",
        collector,
        [StructuredConfigChange(path="/deduplicate_by_token", value_json="false")],
    )
    assert updated_collector["deduplicate_by_token"] is False

    with pytest.raises(ValueError, match="credentials|secrets"):
        apply_assistance_changes(
            "passthrough",
            validate_block_config("passthrough", {}),
            [StructuredConfigChange(path="/access_token", value_json='"secret"')],
        )


def test_source_contains_collapsible_ai_controls_and_per_chart_editors() -> None:
    source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")

    # Universal policy is injected by the shared decorator into every editor.
    assert 'f"🤖 {_tr(\'Assistance and AI settings\')}"' in source
    assert "AIAssistanceDecorator(" in source

    # Specialised AI operations are collapsed as well.
    assert "Chart advice and AI planning" in source
    assert "Report-local chart assistance" in source
    assert "Narrative assistance and runtime AI" in source
    assert "AI Report Studio" in source
    assert "Generate or extend the form with AI" in source

    # Both Chart and Report use the same full per-chart editor below generated plans.
    assert source.count("_chart_spec_expander_editor(") >= 3
    assert "Apply selected suggestion to the editor" in source
    assert "Apply the whole plan as the chart set" in source
    assert "Review each chart below" in source


def test_config_signature_is_stable_for_equivalent_mappings() -> None:
    assert config_signature({"a": 1, "b": 2}) == config_signature({"b": 2, "a": 1})
