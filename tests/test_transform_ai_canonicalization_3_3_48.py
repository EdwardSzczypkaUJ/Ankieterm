from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from core import event_bus
from survey_studio.ai import StructuredBlockConfigPlan, StructuredConfigChange

from ankieterm_blocks import ai_assistance
from ankieterm_blocks.ai_assistance import apply_assistance_changes, execute_assistance
from ankieterm_blocks.config_contracts import validate_block_config
from ankieterm_blocks.data_transformations import apply_transform_operations
from ankieterm_blocks.ai_history import append_assistance_attempt, make_assistance_attempt, publish_assistance_attempt


def _change(path: str, value: object) -> StructuredConfigChange:
    return StructuredConfigChange(
        path=path,
        value_json=json.dumps(value, ensure_ascii=False),
        reason="test",
        confidence=0.9,
    )


def _base_transform() -> dict[str, object]:
    return {
        "operations": [],
        "strict": True,
        "on_error": "stop",
        "reset_index": True,
    }


def test_strict_transform_contract_canonicalises_ai_imputation_vocabulary() -> None:
    validated = validate_block_config(
        "transform",
        {
            **_base_transform(),
            "operations": [
                {
                    "type": "impute_categorical",
                    "columns": ["fav_place"],
                    "strategy": "most_frequent",
                }
            ],
        },
    )
    operation = validated["operations"][0]
    assert operation["type"] == "fillna"
    assert operation["strategy"] == "mode"
    assert operation["columns"] == ["fav_place"]


def test_complete_ai_proposal_is_executable_and_does_not_leave_empty_pipeline() -> None:
    plan = StructuredBlockConfigPlan(
        summary="Impute categories",
        changes=[
            _change(
                "/operations",
                [
                    {
                        "operation_type": "impute_categorical",
                        "target_columns": ["fav_place"],
                        "strategy": "most_frequent",
                        "description": "provider-only explanation",
                    }
                ],
            )
        ],
    )
    canonical, repairs = ai_assistance._validate_assistance_plan(
        "transform",
        _base_transform(),
        plan,
        goal="Uzupełnij braki najczęstszą wartością.",
    )
    applied = apply_assistance_changes("transform", _base_transform(), canonical.changes)
    assert repairs
    assert len(applied["operations"]) == 1
    assert applied["operations"][0]["type"] == "fillna"
    assert applied["operations"][0]["strategy"] == "mode"
    assert "description" not in applied["operations"][0]


def test_split_ai_paths_can_create_first_operation_in_an_empty_pipeline() -> None:
    changes = [
        _change("/operations/0/type", "impute_categorical"),
        _change("/operations/0/columns", ["fav_place"]),
        _change("/operations/0/strategy", "most_frequent"),
    ]
    plan = StructuredBlockConfigPlan(changes=changes)
    canonical, _ = ai_assistance._validate_assistance_plan(
        "transform", _base_transform(), plan, goal="Uzupełnij braki."
    )
    applied = apply_assistance_changes("transform", _base_transform(), canonical.changes)
    assert len(applied["operations"]) == 1
    assert applied["operations"][0]["type"] == "fillna"
    assert applied["operations"][0]["strategy"] == "mode"


def test_remove_missing_goal_turns_ambiguous_imputation_into_row_removal() -> None:
    plan = StructuredBlockConfigPlan(
        changes=[
            _change(
                "/operations",
                [
                    {
                        "type": "impute_categorical",
                        "columns": ["fav_place"],
                        "strategy": "most_frequent",
                    }
                ],
            )
        ]
    )
    canonical, repairs = ai_assistance._validate_assistance_plan(
        "transform",
        _base_transform(),
        plan,
        goal="Usuń rekordy z pustymi wartościami fav_place.",
    )
    applied = apply_assistance_changes("transform", _base_transform(), canonical.changes)
    assert applied["operations"][0]["type"] == "drop_missing_rows"
    assert any("remove rows" in item for item in repairs)


def test_categorical_fill_accepts_new_marker_and_drop_missing_really_removes_rows() -> None:
    frame = pd.DataFrame(
        {"fav_place": pd.Series(["W górach", None, "Nad wodą"], dtype="category")}
    )
    filled, _ = apply_transform_operations(
        frame,
        [
            {
                "type": "fillna",
                "columns": ["fav_place"],
                "strategy": "constant",
                "value": "<BRAK>",
            }
        ],
        strict=True,
    )
    assert filled["fav_place"].tolist() == ["W górach", "<BRAK>", "Nad wodą"]
    assert "<BRAK>" in filled["fav_place"].cat.categories

    removed, _ = apply_transform_operations(
        frame,
        [{"type": "drop_missing_rows", "columns": ["fav_place"]}],
        strict=True,
    )
    assert len(removed) == 2
    assert int(removed["fav_place"].isna().sum()) == 0


def test_execute_assistance_keeps_repaired_ai_plan_as_ai(monkeypatch, tmp_path: Path) -> None:
    class FakeService:
        def __init__(self, workspace_dir: object) -> None:
            self.config = SimpleNamespace(
                provider="openai",
                model="test-model",
                api_key="configured",
                enabled=True,
                transport_issues=(),
            )
            self.available = True

        def plan_block_configuration(self, **_: object) -> StructuredBlockConfigPlan:
            return StructuredBlockConfigPlan(
                summary="AI plan",
                changes=[
                    _change(
                        "/operations",
                        [
                            {
                                "type": "impute_categorical",
                                "columns": ["fav_place"],
                                "strategy": "most_frequent",
                            }
                        ],
                    )
                ],
            )

    monkeypatch.setattr(ai_assistance, "AIService", FakeService)
    execution = execute_assistance(
        implementation="transform",
        config=_base_transform(),
        frame=pd.DataFrame({"fav_place": ["A", None]}),
        frames=None,
        workspace_dir=tmp_path,
        mode="ai_preferred",
        goal="Uzupełnij braki najczęstszą kategorią.",
        context_scope="profile",
    )
    assert execution.source == "ai"
    assert execution.proposal_validated is True
    assert execution.repairs
    applied = apply_assistance_changes("transform", _base_transform(), execution.plan.changes)
    assert applied["operations"][0]["type"] == "fillna"
    assert applied["operations"][0]["strategy"] == "mode"


def test_failed_assistance_attempt_is_written_to_history_and_event_bus(tmp_path: Path) -> None:
    event_bus.clear_history()
    history_path = tmp_path / "project" / "history" / "ai_assistance.jsonl"
    record = make_assistance_attempt(
        implementation="transform",
        phase="proposal_validation",
        source="none",
        requested_ai=True,
        provider="openai",
        model="test-model",
        outcome="failed",
        error="invalid transform proposal",
        attempt_id="attempt-1",
        project_id="project-1",
        instance_id="transform-1",
        definition_id="def-transform",
    )
    assert append_assistance_attempt(history_path, record) is True
    publish_assistance_attempt(
        record,
        object_type="block_instance",
        object_id="project-1:transform-1",
    )
    records = [json.loads(line) for line in history_path.read_text(encoding="utf-8").splitlines()]
    assert records[-1]["outcome"] == "failed"
    assert records[-1]["instance_id"] == "transform-1"
    assert any(event.topic == "ai.assistance.failed" for event in event_bus.history())


def test_local_fallback_respects_request_to_remove_missing_rows(monkeypatch, tmp_path: Path) -> None:
    class DisabledService:
        def __init__(self, workspace_dir: object) -> None:
            self.config = SimpleNamespace(
                provider="disabled",
                model="",
                api_key="",
                enabled=False,
                transport_issues=(),
            )
            self.available = False

    monkeypatch.setattr(ai_assistance, "AIService", DisabledService)
    execution = execute_assistance(
        implementation="transform",
        config=_base_transform(),
        frame=pd.DataFrame({"fav_place": ["A", None], "gender": ["K", "M"]}),
        frames=None,
        workspace_dir=tmp_path,
        mode="ai_preferred",
        goal="Usuń wiersze, w których brakuje fav_place.",
        context_scope="profile",
    )
    assert execution.source == "local"
    applied = apply_assistance_changes("transform", _base_transform(), execution.plan.changes)
    assert applied["operations"]
    assert applied["operations"][0]["type"] == "drop_missing_rows"
