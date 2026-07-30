from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from core import debug as D
from core.i18n_quality import is_meaningful_translation, looks_like_stable_ui_source
from core.shared_var import SharedVar

# ---------------------------------------------------------------------------
# i18n directory
# ---------------------------------------------------------------------------

_BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_I18N_DIR = _BASE_DIR / "config" / "i18n"

# Persisted UI language (stem name of JSON file, e.g. "english", "polski")
_UI_LOCALE = SharedVar("ui.locale", default="english", persist=True)

# If True, a missing stable UI key may be translated with the active AI provider.
_AUTO_TRANSLATE = SharedVar("i18n.auto_translate", default=False, persist=True)

# Matches "[anything]" (non-nested)
_BRACKET_RE = re.compile(r"\[([^\[\]]+)\]")


def get_supported_languages() -> list[str]:
    if not CONFIG_I18N_DIR.exists():
        return []
    languages = {path.stem for path in CONFIG_I18N_DIR.glob("*.json") if path.is_file()}
    # Encoded non-Latin file names begin with ``#`` and therefore used to sort
    # before English.  Control-panel widgets that needed a fallback selected
    # the first item and could silently switch the UI to Russian.  Keep the
    # configured baseline languages first and sort only the remainder.
    priority = {"english": 0, "polski": 1}
    return sorted(languages, key=lambda item: (priority.get(item, 2), item.casefold()))


def _fallback_language() -> str:
    languages = get_supported_languages()
    if "english" in languages:
        return "english"
    return languages[0] if languages else "english"


def get_lang() -> str:
    current = str(_UI_LOCALE.get(trace="SVGET_I18N_0001") or "").strip()
    languages = get_supported_languages()
    if not languages:
        return current or "english"
    if not current or current not in languages:
        fallback = _fallback_language()
        if fallback != current:
            _UI_LOCALE.set(fallback, trace="SVSET_I18N_CLAMP_LANG")
        return fallback
    return current


def set_lang(lang: str) -> None:
    languages = get_supported_languages()
    selected = str(lang or "").strip()
    if languages and selected not in languages:
        selected = _fallback_language()
    _UI_LOCALE.set(selected, trace="SVSET_I18N_0001")
    _load_catalog.cache_clear()


# Legacy aliases
get_language = get_lang
set_language = set_lang


@lru_cache(maxsize=64)
def _load_catalog(lang: str) -> dict[str, str]:
    try:
        path = CONFIG_I18N_DIR / f"{lang}.json"
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        return {str(key): ("" if value is None else str(value)) for key, value in data.items()}
    except Exception as exc:
        D.dbg(f"[i18n] Failed to load {lang}.json: {exc}")
        return {}


def _normalize_brackets(text: str) -> tuple[str, dict[str, str]]:
    mapping: dict[str, str] = {}
    index = 0

    def repl(match: re.Match[str]) -> str:
        nonlocal index
        index += 1
        mapping[str(index)] = match.group(1)
        return f"[{index}]"

    return _BRACKET_RE.sub(repl, text), mapping


def _denormalize_brackets(text: str, mapping: dict[str, str]) -> str:
    out = text
    for key, value in mapping.items():
        out = out.replace(f"[{key}]", f"[{value}]")
    return out


def _render_brackets(text: str, mapping: dict[str, str]) -> str:
    """Render positional bracket placeholders without leaking brackets to UI."""

    out = text
    for key, value in mapping.items():
        out = out.replace(f"[{key}]", str(value))
    return out


def _render_template(template: str, mapping: dict[str, str], kwargs: dict[str, Any]) -> str:
    rendered = _render_brackets(str(template or ""), mapping)
    try:
        return rendered.format(**kwargs) if kwargs else rendered
    except Exception:
        return rendered


def _auto_translate_enabled() -> bool:
    try:
        return bool(_AUTO_TRANSLATE.get(trace="SVGET_I18N_0002"))
    except Exception:
        return False


def _resolve_source_key(src: str, use_lang: str) -> tuple[str, bool]:
    """Resolve the English source key used by catalogs and automatic translation.

    ``_tr`` is an English-source API: code should call ``_tr("Save report")``
    regardless of the currently selected UI language.  Earlier versions refused
    unknown English labels while the Polish UI was active, which prevented the
    automatic translator from ever seeing new strings.  Unknown short UI labels
    are now accepted, while obvious paths/logs/runtime payloads remain excluded.
    """

    normalized, _ = _normalize_brackets(src)
    english = _load_catalog("english")
    if src in english:
        return src, True
    if normalized in english:
        return normalized, True

    if use_lang != "english":
        current = _load_catalog(use_lang)
        for english_key, translated_value in current.items():
            if translated_value == src:
                return english_key, True
        for english_key, translated_value in current.items():
            normalized_value, _ = _normalize_brackets(translated_value)
            if normalized_value == normalized:
                return english_key, True
            try:
                _, mapping = _normalize_brackets(src)
                if _denormalize_brackets(normalized_value, mapping) == src:
                    return english_key, True
            except Exception:
                pass

    source_key = normalized if normalized != src else src
    return source_key, looks_like_stable_ui_source(source_key)


def _catalog_value(
    catalog: dict[str, str],
    *,
    key: str,
    source_text: str,
    language: str,
) -> str | None:
    candidate = catalog.get(key)
    if candidate is None:
        return None
    if language == "english":
        return candidate or source_text
    if not is_meaningful_translation(
        source_text,
        candidate,
        source_language="english",
        target_language=language,
    ):
        return None
    return candidate


def translate(text: str | None, lang: str | None = None, **kwargs: Any) -> str:
    """Translate a short English UI label.

    Missing target translations follow three strict rules:

    1. With ``Active translator`` disabled, the English label is shown and no
       catalog is modified.
    2. With the switch enabled but no configured/available AI provider, the
       English label is shown and *nothing is written to the target catalog*.
    3. Only a non-empty, placeholder-safe and genuine target-language result is
       persisted.  Legacy entries that merely copied the English sentence are
       treated as missing, so they can be translated correctly later.
    """

    if text is None:
        return ""

    source_input = str(text)
    normalized_input, input_mapping = _normalize_brackets(source_input)
    use_lang = str(lang or get_lang()).strip() or _fallback_language()
    resolved_key, trusted_source = _resolve_source_key(source_input, use_lang)

    english_catalog = _load_catalog("english")
    # English is the source language used by the Python UI.  When English is
    # selected, render the caller's source phrase directly instead of trusting
    # a previously auto-filled catalog value.  This prevents a damaged catalog
    # entry (or a legacy Polish key copied into english.json) from changing only
    # part of an otherwise English screen.
    if use_lang == "english":
        # Render the normalized placeholder template; input_mapping below
        # restores values without leaking square brackets into English UI.
        source_text = normalized_input
    else:
        source_text = str(
            english_catalog.get(resolved_key)
            or english_catalog.get(normalized_input)
            or resolved_key
            or source_input
        )
    # English is the canonical source language.  Do not consult english.json
    # at all for rendering: a stale or auto-filled catalog entry must never
    # replace the caller's English phrase with Polish (or any other language).
    if use_lang == "english":
        return _render_template(source_text, input_mapping, kwargs)

    target_catalog = _load_catalog(use_lang)

    candidate_keys: list[str] = []
    for candidate_key in (resolved_key, normalized_input, source_input):
        if candidate_key and candidate_key not in candidate_keys:
            candidate_keys.append(candidate_key)

    for candidate_key in candidate_keys:
        candidate_source = str(english_catalog.get(candidate_key) or source_text)
        translated = _catalog_value(
            target_catalog,
            key=candidate_key,
            source_text=candidate_source,
            language=use_lang,
        )
        if translated is not None:
            return _render_template(translated, input_mapping, kwargs)

    # Rendering never mutates catalogs; a new key is persisted only together
    # with a successful non-English translation.
    if _auto_translate_enabled() and trusted_source:
        try:
            from core.i18n_autofill import ensure_key_translated

            ensure_key_translated(
                key=resolved_key,
                source_language="english",
                target_language=use_lang,
            )
            _load_catalog.cache_clear()
            refreshed_english = _load_catalog("english")
            refreshed_target = _load_catalog(use_lang)
            refreshed_source = str(refreshed_english.get(resolved_key) or source_text)
            translated = _catalog_value(
                refreshed_target,
                key=resolved_key,
                source_text=refreshed_source,
                language=use_lang,
            )
            if translated is not None:
                return _render_template(translated, input_mapping, kwargs)
        except Exception as exc:
            D.dbg(f"[i18n] Autofill failed for key={resolved_key!r}: {exc}")
    elif _auto_translate_enabled() and not trusted_source:
        D.dbg(
            f"[i18n] Runtime value was not added to catalogs "
            f"(lang={use_lang!r}, text={source_input!r})."
        )

    # Missing translation: render English in memory only.  In particular, do not
    # write ``key: key`` into the target language catalog.
    return _render_template(source_text or normalized_input, input_mapping, kwargs)


# aliases
_tr = translate
_ = translate
gettext = translate

__all__ = [
    "translate",
    "_tr",
    "_",
    "gettext",
    "get_supported_languages",
    "get_lang",
    "set_lang",
    "get_language",
    "set_language",
]
