"""Shared, safe configuration access for block-level AI assistance.

The application has one global provider configuration stored in ``.env``.
Block editors may choose whether to use AI, but they never store credentials in
block JSON.  This module resolves the same configuration file for the global
MML panel and for the compact provider setup shown inside every block editor.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from core.env_manager import EnvManager
from core.http_header_safety import first_issue_detail, openai_header_issues

_PROVIDER_ALIASES = {
    "": "disabled",
    "none": "disabled",
    "off": "disabled",
    "disabled": "disabled",
    "auto": "auto",
    "open-ai": "openai",
    "open_ai": "openai",
    "openai-compatible": "openai",
    "openai": "openai",
    "local": "ollama",
    "ollama": "ollama",
}


@dataclass(frozen=True, slots=True)
class AIProviderSnapshot:
    """Credential-free view of the global AI configuration."""

    env_path: Path
    provider: str
    model: str
    temperature: float
    openai_key_present: bool
    openai_base_url: str
    ollama_host: str
    validation_reason_code: str = ""
    validation_detail: str = ""
    openai_key_source: str = "missing"

    @property
    def enabled(self) -> bool:
        if self.validation_detail:
            return False
        if self.provider == "ollama":
            return bool(self.model)
        if self.provider == "openai":
            return bool(self.model and self.openai_key_present)
        return False


def normalize_provider(value: Any) -> str:
    text = str(value or "").strip().casefold()
    return _PROVIDER_ALIASES.get(text, text or "disabled")


def application_root() -> Path:
    return Path(__file__).resolve().parents[1]


def resolve_ai_env_path(
    *,
    root: str | Path | None = None,
    config_path: str | Path | None = None,
) -> Path:
    """Resolve the canonical application ``.env`` path.

    Relative ``mml.env_root`` values are anchored at the application root, not
    at an arbitrary process working directory.  This prevents the settings
    panel and block editors from silently reading/writing different files.
    """

    app_root = Path(root).expanduser().resolve() if root is not None else application_root()
    config_file = (
        Path(config_path).expanduser().resolve()
        if config_path is not None
        else app_root / "config" / "config.json"
    )
    data: dict[str, Any] = {}
    try:
        data = json.loads(config_file.read_text(encoding="utf-8")) or {}
    except Exception:
        data = {}
    mml = dict(data.get("mml") or {})
    env_root_raw = str(mml.get("env_root") or ".").strip() or "."
    env_name = str(mml.get("env_name") or ".env").strip() or ".env"
    env_root = Path(env_root_raw).expanduser()
    if not env_root.is_absolute():
        env_root = app_root / env_root
    return (env_root / env_name).resolve()


def load_ai_environment(
    env_path: str | Path | None = None,
    *,
    include_process: bool = True,
) -> tuple[Path, dict[str, str]]:
    path = Path(env_path).expanduser().resolve() if env_path is not None else resolve_ai_env_path()
    values = EnvManager().load(path)
    if include_process:
        values.update({str(key): str(value) for key, value in os.environ.items()})
    return path, values


def _temperature(value: Any, default: float = 0.1) -> float:
    try:
        return min(2.0, max(0.0, float(value)))
    except (TypeError, ValueError):
        return default


def provider_snapshot(env_path: str | Path | None = None) -> AIProviderSnapshot:
    path = Path(env_path).expanduser().resolve() if env_path is not None else resolve_ai_env_path()
    _, file_values = load_ai_environment(path, include_process=False)
    _, values = load_ai_environment(path, include_process=True)
    key = str(
        values.get("MML_OPENAI_API_KEY")
        or values.get("OPENAI_API_KEY")
        or values.get("AI_API_KEY")
        or ""
    ).strip()
    key_source = "missing"
    for env_name in ("MML_OPENAI_API_KEY", "OPENAI_API_KEY", "AI_API_KEY"):
        process_value = str(os.environ.get(env_name) or "").strip()
        if process_value and process_value == key:
            key_source = f"process:{env_name}"
            break
    if key_source == "missing":
        for env_name in ("MML_OPENAI_API_KEY", "OPENAI_API_KEY", "AI_API_KEY"):
            file_value = str(file_values.get(env_name) or "").strip()
            if file_value and file_value == key:
                key_source = f"file:{env_name}"
                break
    raw_provider = str(values.get("MML_PROVIDER") or values.get("AI_PROVIDER") or "").strip()
    provider = normalize_provider(raw_provider)
    if provider == "auto" or (provider == "disabled" and not raw_provider):
        provider = "openai" if key else "disabled"
    organization = str(
        values.get("MML_OPENAI_ORGANIZATION")
        or values.get("OPENAI_ORG_ID")
        or values.get("OPENAI_ORGANIZATION")
        or ""
    ).strip()
    project = str(
        values.get("MML_OPENAI_PROJECT")
        or values.get("OPENAI_PROJECT_ID")
        or values.get("OPENAI_PROJECT")
        or ""
    ).strip()
    issues = openai_header_issues(api_key=key, organization=organization, project=project) if (provider == "openai" or key) else ()
    return AIProviderSnapshot(
        env_path=path,
        provider=provider,
        model=str(values.get("MML_MODEL") or values.get("AI_MODEL") or "gpt-4.1-mini").strip(),
        temperature=_temperature(values.get("MML_TEMPERATURE") or values.get("AI_TEMPERATURE") or 0.1),
        openai_key_present=bool(key),
        openai_base_url=str(
            values.get("MML_OPENAI_BASE_URL")
            or values.get("OPENAI_BASE_URL")
            or values.get("AI_BASE_URL")
            or "https://api.openai.com/v1"
        ).strip(),
        ollama_host=str(
            values.get("MML_OLLAMA_HOST")
            or values.get("OLLAMA_HOST")
            or values.get("OLLAMA_BASE_URL")
            or "http://localhost:11434"
        ).strip(),
        validation_reason_code=(str(issues[0].reason_code) if issues else ""),
        validation_detail=first_issue_detail(issues),
        openai_key_source=key_source,
    )


def save_ai_provider_configuration(
    *,
    provider: str,
    model: str,
    temperature: float = 0.1,
    openai_api_key: str = "",
    openai_base_url: str = "",
    ollama_host: str = "",
    env_path: str | Path | None = None,
) -> AIProviderSnapshot:
    """Persist global provider settings without exposing or erasing secrets.

    An empty ``openai_api_key`` means "keep the currently stored key".  The
    provider can be disabled without deleting credentials, allowing a later
    explicit re-enable.  Existing unrelated ``.env`` variables are preserved.
    """

    path = Path(env_path).expanduser().resolve() if env_path is not None else resolve_ai_env_path()
    manager = EnvManager()
    current = manager.load(path)
    normalized = normalize_provider(provider)
    if normalized not in {"auto", "disabled", "openai", "ollama"}:
        raise ValueError(f"Unsupported AI provider: {provider!r}")

    current["MML_PROVIDER"] = normalized
    current["MML_MODEL"] = str(model or "").strip()
    current["MML_TEMPERATURE"] = f"{_temperature(temperature):.3f}"

    if normalized == "openai":
        key = str(openai_api_key or "").strip()
        effective_key = key or str(
            current.get("MML_OPENAI_API_KEY")
            or current.get("OPENAI_API_KEY")
            or current.get("AI_API_KEY")
            or ""
        ).strip()
        organization = str(
            current.get("MML_OPENAI_ORGANIZATION")
            or current.get("OPENAI_ORG_ID")
            or current.get("OPENAI_ORGANIZATION")
            or ""
        ).strip()
        project = str(
            current.get("MML_OPENAI_PROJECT")
            or current.get("OPENAI_PROJECT_ID")
            or current.get("OPENAI_PROJECT")
            or ""
        ).strip()
        issues = openai_header_issues(
            api_key=effective_key,
            organization=organization,
            project=project,
        )
        if issues:
            raise ValueError(first_issue_detail(issues))
        if key:
            current["MML_OPENAI_API_KEY"] = key
        if str(openai_base_url or "").strip():
            current["MML_OPENAI_BASE_URL"] = str(openai_base_url).strip()
    elif normalized == "ollama" and str(ollama_host or "").strip():
        current["MML_OLLAMA_HOST"] = str(ollama_host).strip().rstrip("/")

    manager.save(path, current, replace=True)
    return provider_snapshot(path)


__all__ = [
    "AIProviderSnapshot",
    "application_root",
    "load_ai_environment",
    "normalize_provider",
    "provider_snapshot",
    "resolve_ai_env_path",
    "save_ai_provider_configuration",
]
