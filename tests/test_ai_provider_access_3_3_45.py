from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.ai_provider_config import (
    load_ai_environment,
    provider_snapshot,
    resolve_ai_env_path,
    save_ai_provider_configuration,
)
from survey_studio.ai import AIConfiguration

ROOT = Path(__file__).resolve().parents[1]


def _clear_ai_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "MML_PROVIDER",
        "AI_PROVIDER",
        "MML_MODEL",
        "AI_MODEL",
        "MML_TEMPERATURE",
        "AI_TEMPERATURE",
        "MML_OPENAI_API_KEY",
        "OPENAI_API_KEY",
        "AI_API_KEY",
        "MML_OPENAI_BASE_URL",
        "OPENAI_BASE_URL",
        "AI_BASE_URL",
        "MML_OLLAMA_HOST",
        "OLLAMA_HOST",
        "OLLAMA_BASE_URL",
    ):
        monkeypatch.delenv(key, raising=False)


def test_canonical_env_path_is_anchored_at_application_root(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.json").write_text(
        json.dumps({"mml": {"env_root": "settings", "env_name": "ai.env"}}),
        encoding="utf-8",
    )
    assert resolve_ai_env_path(root=tmp_path) == (tmp_path / "settings" / "ai.env").resolve()


def test_inline_provider_save_enables_openai_without_erasing_other_env_values(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_ai_environment(monkeypatch)
    env_path = tmp_path / ".env"
    env_path.write_text("DATABASE_URL=sqlite:///demo.db\nMML_PROVIDER=disabled\n", encoding="utf-8")

    saved = save_ai_provider_configuration(
        provider="openai",
        model="gpt-test",
        temperature=0.25,
        openai_api_key="test-secret",
        openai_base_url="https://example.invalid/v1",
        env_path=env_path,
    )
    assert saved.provider == "openai"
    assert saved.model == "gpt-test"
    assert saved.openai_key_present is True
    assert saved.enabled is True

    _, values = load_ai_environment(env_path, include_process=False)
    assert values["DATABASE_URL"] == "sqlite:///demo.db"
    assert values["MML_PROVIDER"] == "openai"
    assert values["MML_MODEL"] == "gpt-test"
    assert values["MML_OPENAI_API_KEY"] == "test-secret"

    config = AIConfiguration.from_environment(values)
    assert config.provider == "openai"
    assert config.model == "gpt-test"
    assert config.enabled is True


def test_empty_key_keeps_existing_secret_when_provider_is_reconfigured(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_ai_environment(monkeypatch)
    env_path = tmp_path / ".env"
    env_path.write_text(
        "MML_PROVIDER=disabled\nMML_MODEL=gpt-old\nMML_OPENAI_API_KEY=keep-me\n",
        encoding="utf-8",
    )
    saved = save_ai_provider_configuration(
        provider="openai",
        model="gpt-new",
        openai_api_key="",
        env_path=env_path,
    )
    assert saved.openai_key_present is True
    _, values = load_ai_environment(env_path, include_process=False)
    assert values["MML_OPENAI_API_KEY"] == "keep-me"


def test_disabled_provider_with_detected_key_is_reported_for_one_click_enable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_ai_environment(monkeypatch)
    env_path = tmp_path / ".env"
    env_path.write_text(
        "MML_PROVIDER=disabled\nMML_MODEL=gpt-test\nMML_OPENAI_API_KEY=present\n",
        encoding="utf-8",
    )
    snapshot = provider_snapshot(env_path)
    assert snapshot.provider == "disabled"
    assert snapshot.openai_key_present is True
    assert snapshot.enabled is False


def test_ai_controls_are_visually_reserved_before_large_business_editor() -> None:
    patterns = (ROOT / "ankieterm_blocks" / "editor_patterns.py").read_text(encoding="utf-8")
    editors = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")

    assert "create_assistance_slot" in patterns
    assert "assistance_slot = self._create_assistance_slot()" in patterns
    assert "create_assistance_slot=lambda: st.container()" in editors
    assert editors.index("pipeline = InputContractDecorator") < editors.index("pipeline = AIAssistanceDecorator")


def test_generate_proposal_is_not_disabled_in_manual_mode() -> None:
    source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    button_start = source.index('_tr("Generate a configuration proposal")')
    button_region = source[button_start : button_start + 420]
    assert "disabled=effective_mode == \"manual\"" not in button_region
    assert 'execution_mode = "local" if effective_mode == "manual" else effective_mode' in source
    assert "AI provider configuration — global" in source
    assert "Save and activate this provider" in source


def test_chart_summary_uses_live_values_returned_by_each_chart_editor() -> None:
    source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")

    editor_call = source.index("edited_item, action = _chart_spec_expander_editor")
    live_summary = source.index("_chart_summary_rows(edited_specs)")
    stale_seed_summary = "_chart_summary_rows(collection)"

    assert live_summary > editor_call
    assert stale_seed_summary not in source
    assert '_tr("Description"): item.get("explanation") or "—"' in source
    assert "summary_placeholder.dataframe" in source
