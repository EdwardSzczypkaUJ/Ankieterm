from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from ankieterm_blocks.editor_patterns import AIAssistanceDecorator, MethodEditorImplementor
from survey_studio.ai import AIConfiguration, AIService, StructuredBlockConfigPlan
from survey_studio.storage import AtomicJsonStore


@dataclass(slots=True)
class _Context:
    config: dict


def test_assistance_reviews_the_complete_live_editor_draft() -> None:
    seen: dict = {}

    def render_editor(context: _Context) -> dict:
        # Simulate values currently visible in semantic Streamlit widgets.
        return {
            **context.config,
            "title": "manual title typed by the user",
            "columns": ["age", "education_level"],
            "nested": {"keep": True, "threshold": 7},
        }

    def render_assistance(context: _Context) -> dict:
        seen.update(context.config)
        return {**context.config, "ai_assistance": {"mode": "ai_preferred"}}

    decorator = AIAssistanceDecorator(
        MethodEditorImplementor(render_editor, "DemoEditor"),
        render_assistance=render_assistance,
        clone_context=lambda context, config: replace(context, config=dict(config)),
        prepare_config=lambda context: {**context.config, "pending_applied": True},
    )

    result = decorator.render(_Context(config={"persisted": "base"}))

    assert seen["pending_applied"] is True
    assert seen["title"] == "manual title typed by the user"
    assert seen["columns"] == ["age", "education_level"]
    assert seen["nested"] == {"keep": True, "threshold": 7}
    assert result["title"] == "manual title typed by the user"
    assert result["ai_assistance"]["mode"] == "ai_preferred"



def test_assistance_controls_keep_root_namespace_while_business_editor_uses_generation() -> None:
    @dataclass(slots=True)
    class _KeyContext:
        config: dict
        key_prefix: str

    seen: dict[str, str] = {}

    def render_editor(context: _KeyContext) -> dict:
        seen["editor_prefix"] = context.key_prefix
        return {**context.config, "value": "live"}

    def render_assistance(context: _KeyContext) -> dict:
        seen["assistance_prefix"] = context.key_prefix
        return dict(context.config)

    decorator = AIAssistanceDecorator(
        MethodEditorImplementor(render_editor, "DemoEditor"),
        render_assistance=render_assistance,
        clone_context=lambda context, config: replace(
            context, config=dict(config), key_prefix=f"{context.key_prefix}::semantic::gen"
        ),
        clone_assistance_context=lambda context, config: replace(
            context, config=dict(config)
        ),
        prepare_config=lambda context: dict(context.config),
    )

    result = decorator.render(_KeyContext(config={"persisted": True}, key_prefix="root"))

    assert result["value"] == "live"
    assert seen["editor_prefix"] == "root::semantic::gen"
    assert seen["assistance_prefix"] == "root"

def test_ai_trace_failure_never_turns_a_valid_ai_result_into_fallback(tmp_path: Path, monkeypatch) -> None:
    service = AIService(
        tmp_path,
        config=AIConfiguration(provider="openai", model="test-model", api_key="test-key"),
    )

    class _FailingStore:
        def write(self, path, payload):
            raise FileNotFoundError(2, "No such file or directory", str(path))

    service.store = _FailingStore()  # type: ignore[assignment]
    events: list[tuple[str, dict]] = []

    def capture(event_name: str, **kwargs):
        events.append((event_name, kwargs))

    monkeypatch.setattr("survey_studio.ai.emit", capture)

    # Diagnostic tracing is explicitly best-effort and must not raise.
    service._trace("block_config_data_source", "request", {"changes": []})

    assert events
    assert events[-1][0] == "ai.block_config_data_source.trace_failed"
    assert events[-1][1]["payload"]["error_type"] == "FileNotFoundError"



def test_valid_structured_ai_result_survives_trace_failure(tmp_path: Path, monkeypatch) -> None:
    service = AIService(
        tmp_path,
        config=AIConfiguration(provider="openai", model="test-model", api_key="test-key"),
    )

    class _FailingStore:
        def write(self, path, payload):
            raise FileNotFoundError(2, "No such file or directory", str(path))

    service.store = _FailingStore()  # type: ignore[assignment]
    expected = StructuredBlockConfigPlan(
        summary="valid provider proposal",
        changes=[],
        warnings=[],
        explanation=["The response was validated before trace persistence."],
    )
    monkeypatch.setattr(service, "_structured_openai", lambda schema, system, user: expected)

    result = service._structured(
        StructuredBlockConfigPlan,
        system="system",
        user="request",
        operation="block_config_chart",
    )

    assert result.summary == "valid provider proposal"
    assert result.explanation == ["The response was validated before trace persistence."]

def test_atomic_json_store_retries_when_temporary_file_creation_races(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / ".workflow" / "llm_traces" / "trace.json"
    store = AtomicJsonStore()

    import survey_studio.storage as storage_module

    real_mkstemp = storage_module.tempfile.mkstemp
    calls = {"count": 0}

    def flaky_mkstemp(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            raise FileNotFoundError(2, "No such file or directory", str(kwargs.get("dir") or ""))
        return real_mkstemp(*args, **kwargs)

    monkeypatch.setattr(storage_module.tempfile, "mkstemp", flaky_mkstemp)
    store.write(target, {"ready": True})

    assert calls["count"] == 2
    assert store.read(target) == {"ready": True}
