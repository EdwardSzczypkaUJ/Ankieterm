from __future__ import annotations

from pathlib import Path

from ankieterm_blocks.assistance_review import top_level_changes_from_draft
from survey_studio.ai import AIConfiguration, AIService, StructuredBlockConfigPlan
from survey_studio.storage import AtomicJsonStore

ROOT = Path(__file__).resolve().parents[1]


def test_ai_trace_failure_never_turns_a_valid_provider_result_into_fallback(tmp_path: Path, monkeypatch) -> None:
    service = AIService(
        tmp_path / "disposable_editor_workspace",
        config=AIConfiguration(provider="openai", model="test-structured", api_key="secret"),
    )
    expected = StructuredBlockConfigPlan(summary="provider result")
    monkeypatch.setattr(service, "_structured_openai", lambda schema, system, user: expected)

    def unavailable_trace(_path, _payload):
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr(service.store, "write", unavailable_trace)
    result = service._structured(
        StructuredBlockConfigPlan,
        system="system",
        user="request",
        operation="block_config_data_source",
    )
    assert result.summary == "provider result"


def test_studio_atomic_store_retries_when_temp_creation_briefly_reports_missing_parent(
    tmp_path: Path, monkeypatch
) -> None:
    import survey_studio.storage as storage_module

    store = AtomicJsonStore()
    target = tmp_path / "volatile" / ".workflow" / "llm_traces" / "trace.json"
    real_mkstemp = storage_module.tempfile.mkstemp
    calls = {"count": 0}

    def flaky_mkstemp(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            raise FileNotFoundError(2, "No such file or directory")
        return real_mkstemp(*args, **kwargs)

    monkeypatch.setattr(storage_module.tempfile, "mkstemp", flaky_mkstemp)
    store.write(target, {"ok": True})
    assert calls["count"] >= 2
    assert store.read(target) == {"ok": True}


def test_native_draft_changes_are_top_level_friendly_and_never_rewrite_ai_policy() -> None:
    changes = top_level_changes_from_draft(
        {
            "mapping": {"age": "age"},
            "strict": False,
            "ai_assistance": {"mode": "manual"},
        },
        {
            "mapping": {"age": "age_band"},
            "strict": True,
            "ai_assistance": {"mode": "ai_required"},
        },
    )
    by_path = {change.path: change for change in changes}
    assert set(by_path) == {"/mapping", "/strict"}
    assert "age_band" in by_path["/mapping"].value_json
    assert by_path["/strict"].value_json == "true"


def test_universal_ai_apply_uses_configuration_generation_instead_of_clearing_all_widgets() -> None:
    source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    assert "def _business_config_signature" in source
    assert "def _semantic_editor_prefix" in source
    assert "key_prefix=_semantic_editor_prefix(context.key_prefix, config)" in source

    apply_section = source[
        source.index("Apply selected suggestions to the editor draft") :
        source.index("Discard proposal", source.index("Apply selected suggestions to the editor draft"))
    ]
    assert "_clear_block_editor_widget_state(context.key_prefix)" not in apply_section
    assert "Editable proposal in the normal block editor" in source
    assert "editor_for(context.implementation).render_form(proposal_context)" in source
    assert "Complete technical proposal JSON — expert use only" in source


def test_ai_trace_is_documented_as_non_fatal_observability() -> None:
    source = (ROOT / "survey_studio" / "ai.py").read_text(encoding="utf-8")
    trace = source[source.index("    def _trace(") : source.index("    @staticmethod", source.index("    def _trace("))]
    assert "best-effort basis" in trace
    assert "trace_failed" in trace
    assert "except Exception as exc" in trace


def test_specialized_ai_apply_uses_a_draft_generation_without_clearing_the_form() -> None:
    source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    queue = source[
        source.index("def _queue_specialized_editor_draft(") :
        source.index("def _consume_specialized_editor_draft(")
    ]
    assert "widget_generation" in queue
    assert "_clear_block_editor_widget_state(prefix)" not in queue
    assert "erase values" in queue
    consume = source[
        source.index("def _consume_specialized_editor_draft(") :
        source.index("def _index(", source.index("def _consume_specialized_editor_draft("))
    ]
    assert "effective_prefix" in consume
    assert "return result, effective_prefix" in consume
