from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from core import event_bus, status
from core.telemetry import emit, operation
from survey_studio.domain import Survey
from survey_studio.repository import StudioRepository
from survey_studio.sql_query import SafeSqlEngine

ROOT = Path(__file__).resolve().parents[1]


def _reset_telemetry() -> None:
    event_bus.clear_history()
    status.clear()
    status.set_active(True)


def test_telemetry_updates_events_and_latest_status_without_raw_content() -> None:
    _reset_telemetry()
    emit(
        "survey.response.received",
        message="Response received.",
        source="test",
        object_type="survey_response",
        object_id="response_1",
        payload={
            "answers": {"email": "person@example.com", "score": 5},
            "prompt": "include private respondent text",
            "answer_count": 2,
            "api_key": "secret-value",
        },
    )

    events = event_bus.history()
    assert len(events) == 1
    assert events[0].topic == "survey.response.received"
    assert events[0].payload["answers"] == {"omitted": True, "fields": 2}
    assert events[0].payload["prompt"] == {"omitted": True, "length": 31}
    assert events[0].payload["answer_count"] == 2
    assert "secret-value" not in str(events[0].payload)

    latest = status.latest()
    assert len(latest) == 1
    assert latest[0].object_type == "survey_response"
    assert latest[0].object_id == "response_1"
    assert latest[0].level == "INFO"


def test_operation_records_success_and_failure_transitions() -> None:
    _reset_telemetry()
    with operation(
        "dataset.profile",
        object_type="dataset",
        object_id="dataset_1",
        source="test",
        started_message="Profiling started.",
        success_message="Profiling completed.",
        failure_message="Profiling failed",
        metadata={"rows": 3},
    ) as span:
        span.add(columns=2)

    topics = [item.topic for item in event_bus.history()]
    assert topics == ["dataset.profile.started", "dataset.profile.completed"]
    assert event_bus.history()[-1].payload["columns"] == 2
    assert status.latest()[0].level == "SUCCESS"

    with pytest.raises(ValueError, match="broken"):
        with operation(
            "dataset.profile",
            object_type="dataset",
            object_id="dataset_1",
            source="test",
            started_message="Profiling started.",
            success_message="Profiling completed.",
            failure_message="Profiling failed",
        ):
            raise ValueError("broken")

    assert event_bus.history()[-1].topic == "dataset.profile.failed"
    assert event_bus.history()[-1].payload["error_type"] == "ValueError"
    assert status.latest()[0].level == "ERROR"


def test_repository_audit_is_bridged_to_events_and_status(tmp_path: Path) -> None:
    _reset_telemetry()
    repository = StudioRepository(tmp_path / "analysis")
    survey = Survey(owner_id="owner", title="Test survey")
    repository.save_survey(survey)

    matching = [item for item in event_bus.history() if item.topic == "studio.survey.save"]
    assert matching
    assert matching[-1].object_id == survey.survey_id
    latest = [item for item in status.latest() if item.object_type == "survey" and item.object_id == survey.survey_id]
    assert latest
    assert latest[-1].level == "SUCCESS"


def test_read_only_sql_uses_the_same_operation_timeline() -> None:
    _reset_telemetry()
    frame = pd.DataFrame({"city": ["Warsaw", "Krakow"], "score": [4, 5]})
    result = SafeSqlEngine(max_rows=10).execute(frame, 'SELECT city FROM data WHERE score >= 5')

    assert result.frame.to_dict(orient="records") == [{"city": "Krakow"}]
    events = event_bus.history()
    assert [item.topic for item in events] == ["sql.execute.started", "sql.execute.completed"]
    assert events[-1].payload["result_rows"] == 1
    assert "SELECT city" not in str(events[-1].payload)


def test_generating_and_deleting_survey_does_not_mutate_instantiated_selectbox() -> None:
    app = AppTest.from_file(
        str(ROOT / "tests/_survey_designer_lifecycle_apptest_app.py"),
        default_timeout=30,
    ).run()
    assert not app.exception
    assert not app.error

    generate = next(item for item in app.button if item.label == "Generate draft")
    # The browser must always be able to submit the form.  The previous
    # ``disabled=not goal.strip()`` implementation could remain disabled while
    # the textarea still held an uncommitted browser value.
    assert not generate.disabled

    goal = next(item for item in app.text_area if item.label == "Research goal")
    app = goal.set_value("Badanie satysfakcji pracowników").run()
    generate = next(item for item in app.button if item.label == "Generate draft")
    app = generate.click().run()

    assert not app.exception
    assert not app.error
    selector = next(item for item in app.selectbox if item.label == "Survey to edit")
    assert selector.value

    duplicate = next(item for item in app.button if item.label == "Duplicate")
    app = duplicate.click().run()
    assert not app.exception
    assert not app.error

    confirm = next(item for item in app.checkbox if item.label == "Confirm deletion")
    app = confirm.set_value(True).run()
    delete = next(item for item in app.button if item.label == "Delete survey")
    app = delete.click().run()
    assert not app.exception
    assert not app.error


def test_generate_draft_submit_is_enabled_before_textarea_commit() -> None:
    app = AppTest.from_file(
        str(ROOT / "tests/_survey_designer_lifecycle_apptest_app.py"),
        default_timeout=30,
    ).run()
    assert not app.exception
    assert not app.error

    generate = next(item for item in app.button if item.label == "Generate draft")
    assert not generate.disabled

    # Empty submission gives actionable feedback instead of behaving like an
    # inert disabled button in a real browser.
    app = generate.click().run()
    assert not app.exception
    assert not app.error
    assert any("Describe the survey" in str(item.value) for item in app.warning)
