from __future__ import annotations

from types import SimpleNamespace
from pathlib import Path

import httpx
import pandas as pd
import pytest

from ankieterm_blocks.ai_assistance import execute_assistance
from ankieterm_blocks.ai_disclosure import configuration_diagnostic
from ankieterm_blocks.config_contracts import CONFIG_MODELS
from core.ai_provider_config import provider_snapshot, save_ai_provider_configuration
from core.http_header_safety import inspect_header_value, openai_header_issues
from survey_studio.ai import AIConfiguration, AIService, StructuredBlockConfigPlan
from survey_studio.speech import SpeechService


def _clear_ai_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "MML_PROVIDER",
        "AI_PROVIDER",
        "MML_MODEL",
        "AI_MODEL",
        "MML_OPENAI_API_KEY",
        "OPENAI_API_KEY",
        "AI_API_KEY",
        "MML_OPENAI_ORGANIZATION",
        "OPENAI_ORG_ID",
        "OPENAI_ORGANIZATION",
        "MML_OPENAI_PROJECT",
        "OPENAI_PROJECT_ID",
        "OPENAI_PROJECT",
    ):
        monkeypatch.delenv(key, raising=False)


def test_reported_ascii_error_is_an_http_header_error() -> None:
    # This reproduces the exact low-level exception reported by the user.  It
    # is caused by a non-ASCII character in a header value, not by Unicode in a
    # prompt or JSON body.
    header_value = "a" * 110 + "—"
    with pytest.raises(UnicodeEncodeError, match="ascii.*position 110"):
        httpx.Headers({"Authorization": header_value})


def test_header_validator_reports_unicode_without_leaking_secret() -> None:
    secret = "a" * 110 + "—" + "do-not-leak"
    issue = inspect_header_value(
        secret,
        field="OpenAI API key",
        required=True,
        reject_whitespace=True,
    )
    assert issue is not None
    assert issue.reason_code == "non_ascii_header_value"
    assert issue.position == 111
    assert issue.codepoint == "U+2014"
    assert "EM DASH" in issue.character_name
    assert "do-not-leak" not in issue.detail
    assert secret not in issue.detail


def test_invalid_openai_key_is_unavailable_with_specific_diagnostic() -> None:
    config = AIConfiguration(
        provider="openai",
        model="gpt-test",
        api_key="a" * 110 + "—",
    )
    assert config.enabled is False
    assert config.transport_issues
    diagnostic = configuration_diagnostic(config)
    assert diagnostic["available"] is False
    assert diagnostic["reason_code"] == "non_ascii_header_value"
    assert "U+2014" in diagnostic["detail"]
    assert "HTTP authorization headers" in diagnostic["detail"]


def test_unicode_in_prompt_is_allowed_with_an_ascii_credential(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = AIService(
        tmp_path,
        config=AIConfiguration(provider="openai", model="gpt-test", api_key="ascii-test-key"),
    )
    seen: dict = {}

    class _Responses:
        def parse(self, **kwargs):
            seen.update(kwargs)
            return SimpleNamespace(
                output_parsed=StructuredBlockConfigPlan(
                    summary="Unicode prompt accepted — poprawnie",
                    changes=[],
                )
            )

    fake_client = SimpleNamespace(responses=_Responses())
    monkeypatch.setattr(service, "_openai_client", lambda: fake_client)

    result = service._structured_openai(
        StructuredBlockConfigPlan,
        "System — może zawierać polskie znaki: ąęłńóśźż.",
        "User — opis kolumny i transformacji.",
    )

    assert result.summary.startswith("Unicode prompt accepted")
    assert "—" in seen["input"][0]["content"]
    assert "ąęłńóśźż" in seen["input"][0]["content"]


def test_every_native_block_uses_safe_fallback_for_invalid_header_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_ai_env(monkeypatch)
    monkeypatch.setenv("MML_PROVIDER", "openai")
    monkeypatch.setenv("MML_MODEL", "gpt-test")
    monkeypatch.setenv("MML_OPENAI_API_KEY", "a" * 110 + "—")

    frame = pd.DataFrame({"age": ["25-34", "35-44"], "value": [1, 2]})
    for implementation, model in CONFIG_MODELS.items():
        config = model().model_dump(mode="python")
        result = execute_assistance(
            implementation=implementation,
            config=config,
            frame=frame,
            frames={"dataset": frame},
            workspace_dir=tmp_path / implementation,
            mode="ai_preferred",
            goal="Zaproponuj ustawienia — bez utraty Unicode.",
            context_scope="profile",
        )
        assert result.requested_ai is True, implementation
        assert result.source == "local", implementation
        assert "U+2014" in result.error, implementation
        assert result.diagnostic and result.diagnostic["reason_code"] == "non_ascii_header_value"


def test_ai_required_does_not_hide_invalid_header_as_structured_response_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_ai_env(monkeypatch)
    monkeypatch.setenv("MML_PROVIDER", "openai")
    monkeypatch.setenv("MML_MODEL", "gpt-test")
    monkeypatch.setenv("MML_OPENAI_API_KEY", "a" * 110 + "—")

    result = execute_assistance(
        implementation="data_model",
        config=CONFIG_MODELS["data_model"]().model_dump(mode="python"),
        frame=pd.DataFrame({"age": ["25-34"]}),
        frames=None,
        workspace_dir=tmp_path,
        mode="ai_required",
        goal="Sprawdź model danych — użyj AI.",
        context_scope="profile",
    )
    assert result.source == "none"
    assert "U+2014" in result.error
    assert "ascii codec" not in result.error.casefold()
    assert "odpowiedzi strukturalnej" not in result.error.casefold()


def test_provider_save_rejects_bad_key_and_preserves_existing_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_ai_env(monkeypatch)
    env_path = tmp_path / ".env"
    original = "DATABASE_URL=sqlite:///demo.db\nMML_PROVIDER=disabled\n"
    env_path.write_text(original, encoding="utf-8")

    with pytest.raises(ValueError, match="U\\+2014"):
        save_ai_provider_configuration(
            provider="openai",
            model="gpt-test",
            openai_api_key="ascii-prefix—copied-description",
            env_path=env_path,
        )

    assert env_path.read_text(encoding="utf-8") == original


def test_provider_snapshot_reports_invalid_existing_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_ai_env(monkeypatch)
    env_path = tmp_path / ".env"
    env_path.write_text(
        "MML_PROVIDER=openai\nMML_MODEL=gpt-test\nMML_OPENAI_API_KEY=abc—def\n",
        encoding="utf-8",
    )
    snapshot = provider_snapshot(env_path)
    assert snapshot.enabled is False
    assert snapshot.validation_reason_code == "non_ascii_header_value"
    assert "U+2014" in snapshot.validation_detail


def test_openai_org_and_project_headers_are_validated() -> None:
    issues = openai_header_issues(
        api_key="ascii-key",
        organization="org—bad",
        project="project-ok",
    )
    assert len(issues) == 1
    assert issues[0].field == "OpenAI organization ID"
    assert issues[0].reason_code == "non_ascii_header_value"


def test_speech_service_is_unavailable_for_invalid_header_key() -> None:
    service = SpeechService(
        config=AIConfiguration(
            provider="openai",
            model="gpt-test",
            api_key="abc—def",
        )
    )
    assert service.available is False


def test_translation_transport_rejects_bad_key_before_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    from core.i18n_autofill import OpenAITranslator

    called = {"value": False}

    def unexpected(*args, **kwargs):
        called["value"] = True
        raise AssertionError("network request must not be built")

    monkeypatch.setattr("core.i18n_autofill.requests.post", unexpected)
    translator = OpenAITranslator(api_key="abc—def", model="gpt-test")
    assert translator.is_available() is False
    with pytest.raises(ValueError, match="U\\+2014"):
        translator.translate("Hello — world", target_language="Polish")
    assert called["value"] is False


def test_model_fetch_panels_report_invalid_header_without_network(monkeypatch: pytest.MonkeyPatch) -> None:
    from mml.providers.mistral_provider import MistralProvider
    from mml.providers.openai_provider import OpenAIProvider

    def unexpected(*args, **kwargs):
        raise AssertionError("network request must not be built")

    monkeypatch.setattr("mml.providers.openai_provider.requests.get", unexpected)
    monkeypatch.setattr("mml.providers.mistral_provider.requests.get", unexpected)

    for provider in (OpenAIProvider(), MistralProvider()):
        models, message = provider.fetch_models({"api_key": "abc—def"})
        assert models == []
        assert "U+2014" in message
        assert provider.can_fetch({"api_key": "abc—def"}) is False
