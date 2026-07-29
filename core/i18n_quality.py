from __future__ import annotations

import re
from collections import Counter

_PLACEHOLDER_RE = re.compile(r"(\[[0-9]+\]|\{[A-Za-z0-9_]+\})")
_WORD_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿĀ-žΑ-ωА-яЁёء-ي]+", re.UNICODE)
_WHITESPACE_RE = re.compile(r"\s+")
_PATH_OR_URL_RE = re.compile(
    r"(?:https?://|www\.|^[A-Za-z]:[\\/]|(?:^|\s)[./~][\\/]|[\\/][^\s]+\.[A-Za-z0-9]{1,8}(?:\s|$))",
    re.IGNORECASE,
)

# Terms which are commonly left unchanged in translated user interfaces.
# They must not be mistaken for failed AI output merely because source and target
# strings are identical.
_INVARIANT_TERMS = {
    "ai",
    "api",
    "csv",
    "demo",
    "docker",
    "docx",
    "enps",
    "html",
    "http",
    "https",
    "id",
    "json",
    "markdown",
    "menu",
    "model",
    "nps",
    "ollama",
    "openai",
    "panel",
    "pdf",
    "plotly",
    "raqb",
    "sql",
    "sqlite",
    "status",
    "streamlit",
    "test",
    "url",
    "xlsx",
    "xml",
    "yaml",
}


def _normalized(text: str) -> str:
    value = str(text or "").replace("\u00a0", " ").strip()
    value = _WHITESPACE_RE.sub(" ", value)
    return value.casefold()


def extract_placeholders(text: str) -> Counter[str]:
    return Counter(_PLACEHOLDER_RE.findall(str(text or "")))


def looks_like_stable_ui_source(text: str) -> bool:
    """Return whether unknown text is safe enough to treat as a source UI label.

    The translation API is designed for short labels passed from code.  This
    guard rejects obvious runtime data, logs, paths and serialized payloads so
    they are not appended to language catalogs by accident.
    """

    value = str(text or "").strip()
    if not value or len(value) > 500:
        return False
    if "\x00" in value or value.count("\n") > 4:
        return False
    if _PATH_OR_URL_RE.search(value):
        return False
    if value.startswith(("{", "[")) and value.endswith(("}", "]")) and ":" in value:
        return False
    if value.startswith("```") or "Traceback (most recent call last)" in value:
        return False
    if not any(ch.isalpha() for ch in value):
        return False
    # Unknown strings containing concrete numbers are usually runtime-expanded
    # messages (row counts, timestamps, IDs). Stable numbered headings are
    # collected into english.json during the build, while dynamic values should
    # use placeholders such as ``{count}`` or ``[1]``.
    without_placeholders = _PLACEHOLDER_RE.sub("", value)
    if any(ch.isdigit() for ch in without_placeholders):
        return False
    return True


def looks_like_translatable_phrase(text: str) -> bool:
    """Return whether an unchanged target value is probably a fake fallback.

    International terms such as ``SQL`` or ``Status`` may legitimately remain
    unchanged and are listed explicitly above. Any other ordinary word or phrase
    is expected to be translated for a different target language; this also
    catches stale one-word fallbacks such as ``Reports`` → ``Reports``.
    """

    value = _PLACEHOLDER_RE.sub(" ", str(text or ""))
    words = [word.casefold() for word in _WORD_RE.findall(value)]
    ordinary = [word for word in words if word not in _INVARIANT_TERMS]
    return len(ordinary) >= 1


def is_untranslated_copy(
    source_text: str,
    candidate: str,
    *,
    source_language: str = "english",
    target_language: str,
) -> bool:
    if not str(candidate or "").strip():
        return False
    if str(source_language or "").casefold() == str(target_language or "").casefold():
        return False
    return _normalized(source_text) == _normalized(candidate) and looks_like_translatable_phrase(source_text)


def is_meaningful_translation(
    source_text: str,
    candidate: str,
    *,
    source_language: str = "english",
    target_language: str,
) -> bool:
    translated = str(candidate or "").strip()
    if not translated:
        return False
    if extract_placeholders(source_text) != extract_placeholders(translated):
        return False
    if is_untranslated_copy(
        source_text,
        translated,
        source_language=source_language,
        target_language=target_language,
    ):
        return False
    return True


__all__ = [
    "extract_placeholders",
    "is_meaningful_translation",
    "is_untranslated_copy",
    "looks_like_stable_ui_source",
    "looks_like_translatable_phrase",
]
