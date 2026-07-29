"""Static localization inventory for Ankieterm release and administrator tools.

The module has no Streamlit dependency. It discovers stable UI source strings,
checks the canonical English catalog, inventories every installed language and
verifies a critical English/Polish localization baseline for the About,
package-accounting and administrator-integrity screens.
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from core.i18n_quality import is_meaningful_translation, is_untranslated_copy

TRANSLATION_NAMES = {"_tr", "translate", "gettext", "_"}
WRAPPER_NAMES = {"W", "Widgets"}
WRAPPER_TEXT_METHODS = {
    "text", "text_area", "text_area_display", "file_uploader", "number",
    "slider", "select", "multiselect", "toggle", "radio", "caption",
    "header", "write", "markdown", "info", "warning", "error", "success",
    "spinner", "button", "download_button", "expander", "password",
    "log_output",
}
LAYOUT_TEXT_KEYS = {"label", "title", "default_label", "default_title"}
_LANGUAGE_NEUTRAL_VALUES = {
    "AI", "API", "CSV", "DRAFT", "HTML", "ID", "JSON", "LATEST", "OK",
    "PINNED", "PUBLISHED", "SHA-256", "SQL", "URL", "XML", "YAML",
    "ProjectGraph", "SharedVar", "EventBus", "AppState",
}


def _markdown_translation_source(value: str) -> str:
    source = str(value or "")
    if "<" not in source or ">" not in source:
        return source.strip()
    pattern = r"(<code>.*?</code>|</?[^>]+>)"
    parts: list[str] = []
    position = 0
    counter = 1
    for match in re.finditer(pattern, source, flags=re.DOTALL):
        if match.start() > position:
            parts.append(source[position:match.start()])
        parts.append(f"[{counter}]")
        counter += 1
        position = match.end()
    if position < len(source):
        parts.append(source[position:])
    return "".join(parts).strip()


def _literal(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        value = node.value.strip()
        return value or None
    return None


def _call_name(node: ast.Call) -> tuple[str | None, str | None]:
    if isinstance(node.func, ast.Name):
        return None, node.func.id
    if isinstance(node.func, ast.Attribute):
        receiver = node.func.value
        while isinstance(receiver, ast.Attribute):
            receiver = receiver.value
        return (receiver.id if isinstance(receiver, ast.Name) else None), node.func.attr
    return None, None


def _iter_python_files(root: Path) -> Iterable[Path]:
    for relative in ("core", "ui", "survey_studio", "mml"):
        directory = root / relative
        if not directory.exists():
            continue
        for path in directory.rglob("*.py"):
            if "__pycache__" not in path.parts:
                yield path


def collect_python_keys(root: Path) -> set[str]:
    keys: set[str] = set()
    for path in _iter_python_files(root):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, UnicodeError, SyntaxError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            receiver, name = _call_name(node)
            if name in TRANSLATION_NAMES and node.args:
                value = _literal(node.args[0])
                if value:
                    keys.add(value)
                continue
            if receiver not in WRAPPER_NAMES or name not in WRAPPER_TEXT_METHODS:
                continue
            for keyword in node.keywords:
                if keyword.arg in {"label", "title", "text", "help", "help_text", "placeholder", "message"}:
                    value = _literal(keyword.value)
                    if value:
                        keys.add(_markdown_translation_source(value) if name == "markdown" else value)
            if not any(keyword.arg in {"label", "title", "text", "message"} for keyword in node.keywords):
                candidate = node.args[0] if len(node.args) == 1 else node.args[1] if len(node.args) >= 2 else None
                value = _literal(candidate)
                if value:
                    keys.add(_markdown_translation_source(value) if name == "markdown" else value)
            translate_options = any(
                keyword.arg == "translate_options"
                and isinstance(keyword.value, ast.Constant)
                and bool(keyword.value.value)
                for keyword in node.keywords
            )
            if translate_options:
                options_node: ast.AST | None = None
                for keyword in node.keywords:
                    if keyword.arg == "options":
                        options_node = keyword.value
                if isinstance(options_node, (ast.List, ast.Tuple)):
                    for item in options_node.elts:
                        value = _literal(item)
                        if value:
                            keys.add(value)
    return keys


def _walk_json(value: Any, keys: set[str]) -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            if key in LAYOUT_TEXT_KEYS and isinstance(nested, str) and nested.strip():
                keys.add(nested.strip())
            _walk_json(nested, keys)
    elif isinstance(value, list):
        for nested in value:
            _walk_json(nested, keys)


def collect_layout_keys(root: Path) -> set[str]:
    keys: set[str] = set()
    directory = root / "config" / "layouts"
    if not directory.exists():
        return keys
    for path in directory.glob("*.json"):
        try:
            _walk_json(json.loads(path.read_text(encoding="utf-8")), keys)
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
    return keys


def collect_source_keys(root: Path) -> set[str]:
    return collect_python_keys(root) | collect_layout_keys(root)


def _read_catalog(path: Path) -> dict[str, str]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    return {str(key): "" if value is None else str(value) for key, value in payload.items()}


def _audit_critical(root: Path, english: dict[str, str]) -> dict[str, Any]:
    manifest_path = root / "config" / "i18n" / "critical_ui_keys.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {
            "status": "FAIL",
            "manifest": manifest_path.relative_to(root).as_posix(),
            "summary": {"keys": 0, "locales": 0, "required": 0, "current": 0, "missing": 0, "untranslated": 0},
            "items": [],
            "errors": ["Critical UI localization manifest is missing or invalid."],
        }
    groups = dict(manifest.get("groups") or {})
    locales = [str(value) for value in (manifest.get("required_locales") or ["english", "polski"])]
    keys = sorted({str(key) for values in groups.values() for key in (values or [])}, key=str.casefold)
    key_groups: dict[str, list[str]] = {}
    for group, values in groups.items():
        for key in values or []:
            key_groups.setdefault(str(key), []).append(str(group))
    counts = {"keys": len(keys), "locales": len(locales), "required": len(keys) * len(locales), "current": 0, "missing": 0, "untranslated": 0}
    errors: list[str] = []
    items: list[dict[str, Any]] = []
    for locale in locales:
        catalog = _read_catalog(root / "config" / "i18n" / f"{locale}.json")
        for key in keys:
            source = str(english.get(key) or key)
            target = str(catalog.get(key) or "").strip()
            if not target:
                status, reason = "MISSING", "Required localization key is absent or empty."
                counts["missing"] += 1
                errors.append(f"{locale}: missing {key}")
            elif locale == "english" or target in _LANGUAGE_NEUTRAL_VALUES:
                status, reason = "CURRENT", "Canonical source or language-neutral token."
                counts["current"] += 1
            elif is_meaningful_translation(source, target, source_language="english", target_language=locale):
                status, reason = "CURRENT", "Meaningful target-language translation is present."
                counts["current"] += 1
            else:
                status, reason = "UNTRANSLATED", "The target value is copied from or too similar to the English source."
                counts["untranslated"] += 1
                errors.append(f"{locale}: untranslated {key}")
            items.append({
                "locale": locale,
                "group": ", ".join(sorted(key_groups.get(key, []))),
                "key": key,
                "value": target,
                "status": status,
                "reason": reason,
            })
    return {
        "status": "PASS" if not errors else "FAIL",
        "manifest": manifest_path.relative_to(root).as_posix(),
        "required_locales": locales,
        "groups": sorted(groups),
        "summary": counts,
        "items": items,
        "errors": errors,
    }


def audit_localization(root: Path) -> dict[str, Any]:
    root = root.resolve()
    i18n_dir = root / "config" / "i18n"
    source_keys = sorted(collect_source_keys(root), key=str.casefold)
    english = _read_catalog(i18n_dir / "english.json")
    english_missing = [key for key in source_keys if not str(english.get(key, "")).strip()]
    languages: dict[str, dict[str, Any]] = {}
    for path in sorted(i18n_dir.glob("*.json"), key=lambda item: item.stem.casefold()):
        if path.name == "critical_ui_keys.json":
            continue
        language = path.stem
        catalog = _read_catalog(path)
        missing: list[str] = []
        untranslated: list[str] = []
        quality: list[str] = []
        meaningful = 0
        for key in source_keys:
            source = str(english.get(key) or key)
            target = str(catalog.get(key) or "")
            if not target.strip():
                missing.append(key)
            elif language == "english" or target.strip() in _LANGUAGE_NEUTRAL_VALUES:
                meaningful += 1
            elif is_meaningful_translation(source, target, source_language="english", target_language=language):
                meaningful += 1
            elif is_untranslated_copy(source, target, source_language="english", target_language=language):
                untranslated.append(key)
            else:
                quality.append(key)
        total = len(source_keys)
        languages[language] = {
            "catalog": path.relative_to(root).as_posix(),
            "source_keys": total,
            "catalog_entries": len(catalog),
            "present": total - len(missing),
            "meaningful": meaningful,
            "missing": len(missing),
            "untranslated_copies": len(untranslated),
            "placeholder_or_quality_errors": len(quality),
            "present_percent": round(100.0 * (total - len(missing)) / max(1, total), 1),
            "meaningful_percent": round(100.0 * meaningful / max(1, total), 1),
            "missing_keys": missing,
            "untranslated_keys": untranslated,
            "quality_error_keys": quality,
        }
    critical = _audit_critical(root, english)
    polish = languages.get("polski") or {}
    if english_missing or critical["status"] == "FAIL":
        status = "FAIL"
    elif int(polish.get("missing", 0)) > 0:
        status = "WARN"
    else:
        # Legacy copied values remain visible in the detailed inventory, but
        # only missing current keys or a failed critical baseline affect the
        # certified release status.
        status = "PASS"
    critical_summary = critical.get("summary") or {}
    return {
        "status": status,
        "source_language": "english",
        "source_keys": len(source_keys),
        "english_missing": english_missing,
        "languages": languages,
        "critical": critical,
        "summary": {
            "source_keys": len(source_keys),
            "english_present": len(source_keys) - len(english_missing),
            "polish_present": int(polish.get("present", 0)),
            "critical_keys": int(critical_summary.get("keys", 0)),
            "critical_translated": int(critical_summary.get("current", 0)),
        },
    }


__all__ = ["audit_localization", "collect_layout_keys", "collect_python_keys", "collect_source_keys"]
