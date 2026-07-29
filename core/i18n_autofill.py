from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import requests

from core import debug as D
from core.i18n_quality import is_meaningful_translation, is_untranslated_copy
from core.http_header_safety import inspect_header_value, require_safe_header_value
from core.shared_var import SharedVar

_BASE_DIR = Path(__file__).resolve().parent.parent
I18N_DIR = _BASE_DIR / "config" / "i18n"
_ENV_PATH = _BASE_DIR / ".env"
_ENV_LINE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$")
_KEEP_TOKENS_RE = re.compile(r"(\[[0-9]+\]|\{[A-Za-z0-9_]+\})")


def _load_env() -> dict[str, str]:
    """Load project ``.env`` values with process-environment precedence.

    Docker Compose normally injects MML settings into ``os.environ`` without
    creating ``/app/.env``.  Reading both sources keeps local and container
    execution consistent while allowing explicit process variables to override
    a stale file value.
    """

    output: dict[str, str] = {}
    if _ENV_PATH.exists():
        for raw in _ENV_PATH.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            match = _ENV_LINE.match(line)
            if not match:
                continue
            key, value = match.group(1), match.group(2)
            if len(value) >= 2 and (
                (value[0] == value[-1] == '"') or (value[0] == value[-1] == "'")
            ):
                value = value[1:-1]
            output[key] = value
    output.update({str(key): str(value) for key, value in os.environ.items()})
    return output


def _guard_placeholders(text: str) -> tuple[str, dict[str, str]]:
    mapping: dict[str, str] = {}
    index = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal index
        index += 1
        token = f"__PH{index}__"
        mapping[token] = match.group(0)
        return token

    return _KEEP_TOKENS_RE.sub(replace, text), mapping


def _restore_placeholders(text: str, mapping: dict[str, str]) -> str:
    output = text
    for token, placeholder in mapping.items():
        output = output.replace(token, placeholder)
    return output


class Translator:
    def translate(self, text: str, *, target_language: str) -> str:
        raise NotImplementedError

    def is_available(self) -> bool:
        """Return whether translation can be attempted without a known failure."""
        return True


@dataclass
class OpenAITranslator(Translator):
    api_key: str
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4.1-mini"
    temperature: float = 0.2
    timeout_s: float = 30.0

    def is_available(self) -> bool:
        if not self.api_key.strip() or not self.model.strip():
            return False
        return inspect_header_value(
            self.api_key.strip(),
            field="OpenAI API key",
            required=True,
            reject_whitespace=True,
        ) is None

    def translate(self, text: str, *, target_language: str) -> str:
        guarded, mapping = _guard_placeholders(text)
        api_key = require_safe_header_value(
            self.api_key,
            field="OpenAI API key",
            required=True,
            reject_whitespace=True,
        )
        system = (
            "You are a translation engine for short application UI labels. "
            f"Translate from English into {target_language}. "
            "Return only the translated text, without quotes or explanation. "
            "Preserve punctuation, markdown and every placeholder token exactly. "
            "Do not repeat a multi-word English phrase unchanged; such output is invalid."
        )
        url = self.base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "temperature": float(self.temperature),
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": guarded},
            ],
        }
        response = requests.post(url, headers=headers, json=payload, timeout=self.timeout_s)
        if response.status_code == 400:
            try:
                error_body = response.json()
            except Exception:
                error_body = {}
            error = error_body.get("error") if isinstance(error_body, dict) else {}
            error = error if isinstance(error, dict) else {}
            parameter = str(error.get("param") or "").casefold()
            message = str(error.get("message") or response.text or "").casefold()
            if parameter == "temperature" or (
                "temperature" in message
                and any(
                    phrase in message
                    for phrase in ("unsupported parameter", "not supported with this model", "does not support")
                )
            ):
                retry_payload = dict(payload)
                retry_payload.pop("temperature", None)
                response = requests.post(url, headers=headers, json=retry_payload, timeout=self.timeout_s)
        response.raise_for_status()
        body = response.json()
        result = str(
            ((body.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        ).strip()
        return _restore_placeholders(result, mapping)


@dataclass
class OllamaTranslator(Translator):
    host: str = "http://localhost:11434"
    model: str = "llama3.1"
    temperature: float = 0.2
    timeout_s: float = 30.0

    def is_available(self) -> bool:
        if not self.host.strip() or not self.model.strip():
            return False
        try:
            response = requests.get(self.host.rstrip("/") + "/api/tags", timeout=1.5)
            return response.status_code == 200
        except Exception:
            return False

    def translate(self, text: str, *, target_language: str) -> str:
        guarded, mapping = _guard_placeholders(text)
        system = (
            "You are a translation engine for short application UI labels. "
            f"Translate from English into {target_language}. "
            "Return only the translated text, without quotes or explanation. "
            "Preserve punctuation, markdown and every placeholder token exactly. "
            "Do not repeat a multi-word English phrase unchanged; such output is invalid."
        )
        response = requests.post(
            self.host.rstrip("/") + "/api/chat",
            json={
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": guarded},
                ],
                "stream": False,
                "options": {"temperature": float(self.temperature)},
            },
            timeout=self.timeout_s,
        )
        response.raise_for_status()
        body = response.json()
        result = str((body.get("message") or {}).get("content") or "").strip()
        return _restore_placeholders(result, mapping)


def _configured_secret(value: str) -> bool:
    candidate = str(value or "").strip()
    if not candidate:
        return False
    lowered = candidate.casefold()
    if lowered in {
        "sk-...",
        "changeme",
        "change-me",
        "your-api-key",
        "your_api_key",
        "replace-me",
        "none",
        "null",
    }:
        return False
    return not (candidate.startswith("<") and candidate.endswith(">"))


def _get_active_translator() -> Translator | None:
    """Return only an explicitly configured supported translator."""
    env = _load_env()
    provider = str(
        SharedVar("mml.provider", default=env.get("MML_PROVIDER", "disabled"), persist=True)
        .get(trace="SVGET_I18N_MML_0001")
        or env.get("MML_PROVIDER", "disabled")
        or "disabled"
    ).strip()
    provider_key = provider.casefold()
    if provider_key in {"", "disabled", "none", "off", "local fallback", "local"}:
        return None

    model = str(
        SharedVar("mml.model", default=env.get("MML_MODEL", ""), persist=True)
        .get(trace="SVGET_I18N_MML_0002")
        or env.get("MML_MODEL", "")
        or ""
    ).strip()
    try:
        raw_temperature = SharedVar(
            "mml.temperature",
            default=float(env.get("MML_TEMPERATURE", "0.2")),
            persist=True,
        ).get(trace="SVGET_I18N_MML_0003")
        temperature = float(raw_temperature) if raw_temperature is not None else 0.2
    except Exception:
        temperature = 0.2
    try:
        timeout_s = max(2.0, float(env.get("I18N_TRANSLATOR_TIMEOUT_SECONDS", "20")))
    except Exception:
        timeout_s = 20.0

    if "ollama" in provider_key:
        host = str(
            SharedVar(
                "mml.Ollama.host",
                default=env.get("MML_OLLAMA_HOST")
                or env.get("OLLAMA_HOST", "http://localhost:11434"),
                persist=True,
            ).get(trace="SVGET_I18N_MML_0004")
            or env.get("MML_OLLAMA_HOST")
            or env.get("OLLAMA_HOST", "http://localhost:11434")
        ).strip()
        if not host:
            return None
        return OllamaTranslator(
            host=host,
            model=model or "llama3.1",
            temperature=temperature,
            timeout_s=timeout_s,
        )

    # Preserve the original supported provider set: OpenAI/OpenAI-compatible
    # and Ollama. Other selected providers are not silently routed to OpenAI.
    if not any(token in provider_key for token in ("openai", "azure", "custom", "compatible")):
        return None

    api_key = str(
        SharedVar(
            "mml.OpenAI.api_key",
            default=(
                env.get("MML_OPENAI_API_KEY")
                or env.get("OPENAI_API_KEY")
                or env.get("AI_API_KEY", "")
            ),
            persist=True,
        ).get(trace="SVGET_I18N_MML_0005")
        or env.get("MML_OPENAI_API_KEY")
        or env.get("OPENAI_API_KEY")
        or env.get("AI_API_KEY", "")
    ).strip()
    if not _configured_secret(api_key):
        return None

    base_url = str(
        SharedVar(
            "mml.OpenAI.base_url",
            default=(
                env.get("MML_OPENAI_BASE_URL")
                or env.get("AI_BASE_URL")
                or "https://api.openai.com/v1"
            ),
            persist=True,
        ).get(trace="SVGET_I18N_MML_0006")
        or env.get("MML_OPENAI_BASE_URL")
        or env.get("AI_BASE_URL")
        or "https://api.openai.com/v1"
    ).strip()
    return OpenAITranslator(
        api_key=api_key,
        base_url=base_url,
        model=model or "gpt-4.1-mini",
        temperature=temperature,
        timeout_s=timeout_s,
    )


_LOCK = threading.RLock()
_INFLIGHT: set[str] = set()
_TRANSLATOR_FAILURE_UNTIL: dict[str, float] = {}
_KEY_FAILURE_UNTIL: dict[tuple[str, str, str], float] = {}

_LANGUAGE_NAMES = {
    "english": "English",
    "polski": "Polish",
    "deutsch": "German",
    "greek": "Greek",
    "русский": "Russian",
    "العربية": "Arabic",
    "#u0440#u0443#u0441#u0441#u043a#u0438#u0439": "Russian",
    "#u0627#u0644#u0639#u0631#u0628#u064a#u0629": "Arabic",
}


def _target_language_name(catalog_stem: str) -> str:
    return _LANGUAGE_NAMES.get(str(catalog_stem).casefold(), str(catalog_stem))


def _load_json(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        return {str(key): "" if value is None else str(value) for key, value in data.items()}
    except Exception as exc:
        D.dbg(f"[i18n] Broken JSON: {path.name}: {exc}")
        return {}


def _save_json(path: Path, data: dict[str, str]) -> None:
    """Atomically save a stable, readable catalog."""
    ordered = dict(sorted(data.items(), key=lambda item: item[0].casefold()))
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(ordered, ensure_ascii=False, indent=2) + "\n"
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        Path(temporary_name).replace(path)
    finally:
        try:
            Path(temporary_name).unlink(missing_ok=True)
        except Exception:
            pass


def _translator_signature(translator: Translator) -> str:
    if isinstance(translator, OpenAITranslator):
        secret_hash = hashlib.sha256(translator.api_key.encode("utf-8")).hexdigest()[:12]
        return f"openai:{translator.base_url}:{translator.model}:{secret_hash}"
    if isinstance(translator, OllamaTranslator):
        return f"ollama:{translator.host}:{translator.model}"
    return translator.__class__.__name__


def _cooldown_seconds() -> float:
    env = _load_env()
    try:
        return max(5.0, float(env.get("I18N_TRANSLATOR_FAILURE_COOLDOWN_SECONDS", "60")))
    except Exception:
        return 60.0


def _is_translator_in_cooldown(signature: str) -> bool:
    with _LOCK:
        return _TRANSLATOR_FAILURE_UNTIL.get(signature, 0.0) > time.monotonic()


def _mark_translator_failed(signature: str) -> None:
    with _LOCK:
        _TRANSLATOR_FAILURE_UNTIL[signature] = time.monotonic() + _cooldown_seconds()


def _is_key_in_cooldown(signature: str, language: str, key: str) -> bool:
    with _LOCK:
        return _KEY_FAILURE_UNTIL.get((signature, language, key), 0.0) > time.monotonic()


def _mark_key_failed(signature: str, language: str, key: str) -> None:
    with _LOCK:
        _KEY_FAILURE_UNTIL[(signature, language, key)] = time.monotonic() + _cooldown_seconds()


def clear_translation_cooldowns() -> None:
    """Clear in-memory retry protection after changing provider settings."""
    with _LOCK:
        _TRANSLATOR_FAILURE_UNTIL.clear()
        _KEY_FAILURE_UNTIL.clear()



def ensure_key_translated(
    *,
    key: str,
    source_language: str = "english",
    target_language: str | None = None,
) -> bool:
    """Persist only genuine AI translations.

    Runtime calls pass the current UI language as ``target_language``. The
    target catalogs are never populated with an English fallback such as
    ``key: key``. With no configured or reachable AI provider, it leaves the
    English label visible in memory and performs no catalog write at all. A
    pre-existing copied-English value is ignored and overwritten only after a
    genuine translation succeeds. A source key is committed only together with
    at least one valid translation.
    """
    normalized_key = str(key or "").strip()
    if not normalized_key or not I18N_DIR.exists():
        return False

    inflight_key = f"{source_language}:{target_language or '*'}:{normalized_key}"
    with _LOCK:
        if inflight_key in _INFLIGHT:
            return False
        _INFLIGHT.add(inflight_key)

    try:
        languages = sorted(path.stem for path in I18N_DIR.glob("*.json") if path.is_file())
        if not languages:
            return False
        source = source_language if source_language in languages else (
            "english" if "english" in languages else languages[0]
        )
        if target_language is not None:
            targets = [target_language] if target_language in languages and target_language != source else []
        else:
            targets = [language for language in languages if language != source]
        if not targets:
            return False

        source_path = I18N_DIR / f"{source}.json"
        source_catalog = _load_json(source_path)
        source_text = str(source_catalog.get(normalized_key) or normalized_key)

        # Treat old ``target[key] = key`` entries as missing in memory.  Do not
        # rewrite the catalog merely to remove them: with no working AI provider
        # an ``_tr`` call must be read-only.  A copied-English value is replaced
        # atomically only after a genuine translation has been validated.
        valid_existing: set[str] = set()
        copied_fallbacks: set[str] = set()
        for language in targets:
            target_path = I18N_DIR / f"{language}.json"
            target_catalog = _load_json(target_path)
            existing = str(target_catalog.get(normalized_key) or "")
            if is_meaningful_translation(
                source_text,
                existing,
                source_language=source,
                target_language=language,
            ):
                valid_existing.add(language)
            elif is_untranslated_copy(
                source_text,
                existing,
                source_language=source,
                target_language=language,
            ):
                copied_fallbacks.add(language)

        if len(valid_existing) == len(targets):
            return True

        translator = _get_active_translator()
        if translator is None:
            D.dbg(
                "[i18n] No configured AI translator. "
                f"Showing {source_text!r} in English without catalog writes."
            )
            return False

        signature = _translator_signature(translator)
        if _is_translator_in_cooldown(signature):
            D.dbg("[i18n] Translator is temporarily unavailable; skipping automatic translation.")
            return False

        availability_check = getattr(translator, "is_available", None)
        if callable(availability_check):
            try:
                if not bool(availability_check()):
                    D.dbg(
                        "[i18n] Configured translator is unavailable. "
                        f"Showing {source_text!r} in English without catalog writes."
                    )
                    _mark_translator_failed(signature)
                    return False
            except Exception as exc:
                D.dbg(f"[i18n] Translator availability check failed: {exc}")
                _mark_translator_failed(signature)
                return False

        translated_values: dict[str, str] = {}
        for language in targets:
            if language in valid_existing:
                continue
            if _is_key_in_cooldown(signature, language, normalized_key):
                continue
            try:
                translated = translator.translate(
                    source_text,
                    target_language=_target_language_name(language),
                ).strip()
            except Exception as exc:
                D.dbg(
                    f"[i18n] Translation request failed for key={normalized_key!r}, "
                    f"target={language!r}: {exc}"
                )
                _mark_translator_failed(signature)
                break

            if not is_meaningful_translation(
                source_text,
                translated,
                source_language=source,
                target_language=language,
            ):
                D.dbg(
                    f"[i18n] Rejected empty, damaged or unchanged translation for "
                    f"key={normalized_key!r}, target={language!r}: {translated!r}"
                )
                _mark_key_failed(signature, language, normalized_key)
                continue
            translated_values[language] = translated

        if not translated_values:
            return False

        # Commit after validation. Reload under the lock so parallel keys cannot
        # overwrite one another's catalog changes.
        with _LOCK:
            latest_source = _load_json(source_path)
            if normalized_key not in latest_source:
                latest_source[normalized_key] = source_text
                _save_json(source_path, latest_source)
                D.dbg(f"[i18n] Added source key to {source_path.name}: {normalized_key!r}")

            for language, translated in translated_values.items():
                target_path = I18N_DIR / f"{language}.json"
                latest_target = _load_json(target_path)
                latest_target[normalized_key] = translated
                _save_json(target_path, latest_target)
                replacement = " (replaced copied-English fallback)" if language in copied_fallbacks else ""
                D.dbg(
                    f"[i18n] Translated key={normalized_key!r} -> {language}: "
                    f"{translated!r}{replacement}"
                )

        completed = valid_existing | set(translated_values)
        return all(language in completed for language in targets)
    except Exception as exc:
        D.dbg(f"[i18n] Automatic translation failed for key={normalized_key!r}: {exc}")
        return False
    finally:
        with _LOCK:
            _INFLIGHT.discard(inflight_key)


__all__ = [
    "OllamaTranslator",
    "OpenAITranslator",
    "Translator",
    "clear_translation_cooldowns",
    "ensure_key_translated",
]
