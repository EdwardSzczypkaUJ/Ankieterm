#!/usr/bin/env python3
"""Static audit for user-facing Streamlit strings.

The application deliberately uses English source strings and routes them through
``core.i18n._tr``.  This audit catches the most common regression: adding a new
literal label directly to Streamlit without invoking ``_tr`` or one of the
``ui.widgets.Widgets`` wrappers.

It intentionally ignores runtime/user content, SQL, paths, identifiers, logs,
HTML/CSS and data-frame values.  Those values must never be sent to the automatic
translator merely because they happen to be strings.
"""

from __future__ import annotations

import argparse
import ast
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

TRANSLATION_FUNCTIONS = {"_tr", "translate", "gettext", "_"}
WIDGET_WRAPPERS = {"W", "Widgets"}
NON_UI_RECEIVERS = {"D", "S", "E", "PKG", "logger", "log"}
DIRECT_UI_METHODS = {
    "title",
    "header",
    "subheader",
    "caption",
    "write",
    "markdown",
    "text",
    "info",
    "warning",
    "error",
    "success",
    "toast",
    "text_input",
    "text_area",
    "selectbox",
    "multiselect",
    "radio",
    "checkbox",
    "toggle",
    "button",
    "download_button",
    "file_uploader",
    "number_input",
    "slider",
    "date_input",
    "time_input",
    "color_picker",
    "audio_input",
    "pills",
    "segmented_control",
    "status",
    "popover",
    "chat_input",
    "page_link",
    "form_submit_button",
    "link_button",
    "tabs",
    "metric",
    "dialog",
    "expander",
    "spinner",
}
LABEL_KEYWORDS = {"label", "help", "placeholder", "title", "body"}
CHOICE_METHODS = {"selectbox", "radio", "multiselect", "pills", "segmented_control"}
WRAPPER_CHOICE_METHODS = {"select", "radio", "multiselect"}
COLUMN_CONFIG_METHODS = {
    "TextColumn",
    "NumberColumn",
    "CheckboxColumn",
    "SelectboxColumn",
    "DateColumn",
    "DatetimeColumn",
    "TimeColumn",
    "LinkColumn",
    "ImageColumn",
    "ProgressColumn",
    "ListColumn",
    "JsonColumn",
}
INVARIANT_OPTIONS = {
    "ai",
    "api",
    "csv",
    "debug",
    "docx",
    "html",
    "id",
    "info",
    "json",
    "markdown",
    "nps",
    "pdf",
    "sql",
    "url",
    "xlsx",
    "xml",
    "yaml",
    "pl",
    "en",
    "de",
    "left",
    "right",
    "inner",
    "full",
    "none",
    "true",
    "false",
}
ALLOWED_GLYPH_LABELS = {"↑", "↓", "⧉", "✕", "+", "−", "="}


@dataclass(frozen=True)
class Finding:
    path: Path
    line: int
    message: str

    def render(self, root: Path) -> str:
        try:
            relative = self.path.relative_to(root)
        except ValueError:
            relative = self.path
        return f"{relative}:{self.line}: {self.message}"


def _root_name(node: ast.AST) -> str | None:
    current = node
    while isinstance(current, ast.Attribute):
        current = current.value
    return current.id if isinstance(current, ast.Name) else None


def _is_translation_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    if isinstance(node.func, ast.Name):
        return node.func.id in TRANSLATION_FUNCTIONS
    return isinstance(node.func, ast.Attribute) and node.func.attr == "tr"


def _contains_translation(node: ast.AST) -> bool:
    return any(_is_translation_call(item) for item in ast.walk(node))


def _static_text(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            item.value
            for item in node.values
            if isinstance(item, ast.Constant) and isinstance(item.value, str)
        )
    return None


def _literal_options(node: ast.AST | None) -> list[str] | None:
    if not isinstance(node, (ast.List, ast.Tuple)):
        return None
    values: list[str] = []
    for item in node.elts:
        if not isinstance(item, ast.Constant) or not isinstance(item.value, str):
            return None
        values.append(item.value)
    return values


def _looks_user_facing(text: str) -> bool:
    value = str(text or "").strip()
    if not value or value in ALLOWED_GLYPH_LABELS:
        return False
    if value.casefold() in INVARIANT_OPTIONS:
        return False
    if not any(char.isalpha() for char in value):
        return False
    if value.startswith(("<", "```", "{", "[")):
        return False
    if "</" in value or "style=" in value or "class=" in value:
        return False
    if value.startswith(("http://", "https://")):
        return False
    if re.match(r"^[A-Za-z]:[\\/]", value):
        return False
    if value.startswith(("EVENTS_PANEL_RENDER", "STATUS_PANEL_RENDER")):
        return False
    return True


def _choice_is_human(value: str) -> bool:
    normalized = str(value or "").strip()
    if not normalized or normalized.casefold() in INVARIANT_OPTIONS:
        return False
    if len(normalized) == 1 and normalized.isalnum():
        return False
    if normalized in ALLOWED_GLYPH_LABELS:
        return False
    # Enum-like and technical tokens stay raw.  Ordinary words/phrases should
    # be displayed through a translating format_func while their stored value
    # remains unchanged.
    if re.fullmatch(r"[a-z0-9_.:-]+", normalized) and "_" in normalized:
        return False
    return any(char.isalpha() for char in normalized) and (
        " " in normalized or normalized[:1].isupper()
    )


def _iter_python_files(root: Path) -> Iterable[Path]:
    for relative in ("core", "ui", "survey_studio", "mml"):
        directory = root / relative
        if not directory.exists():
            continue
        for path in directory.rglob("*.py"):
            if "__pycache__" not in path.parts:
                yield path


def audit_file(path: Path) -> list[Finding]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError) as exc:
        return [Finding(path, getattr(exc, "lineno", 1) or 1, f"cannot parse file: {exc}")]

    findings: list[Finding] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        method = node.func.attr
        receiver = _root_name(node.func.value)
        is_column_config = receiver == "st" and method in COLUMN_CONFIG_METHODS
        is_wrapper_choice = receiver in WIDGET_WRAPPERS and method in WRAPPER_CHOICE_METHODS
        if method not in DIRECT_UI_METHODS and not is_column_config and not is_wrapper_choice:
            continue
        if receiver in NON_UI_RECEIVERS:
            continue
        if receiver in WIDGET_WRAPPERS and not is_wrapper_choice:
            # Widgets translates labels itself. Static option values are the
            # only exception because they need an explicit display formatter.
            continue

        candidates: list[tuple[str, ast.AST]] = []
        if node.args:
            candidates.append(("first argument", node.args[0]))
        for keyword in node.keywords:
            if keyword.arg in LABEL_KEYWORDS:
                candidates.append((keyword.arg, keyword.value))

        # Direct Streamlit UI labels must be translated.  A wrapper call is
        # already safe and therefore skipped above.
        if receiver not in WIDGET_WRAPPERS:
            for role, candidate in candidates:
                text = _static_text(candidate)
                if text is None or not _looks_user_facing(text):
                    continue
                if not _contains_translation(candidate):
                    findings.append(
                        Finding(
                            path,
                            node.lineno,
                            f"literal {role} for {method} bypasses _tr(): {text!r}",
                        )
                    )

        # Tabs use a list as the first argument; inspect every label.
        if method == "tabs" and node.args and isinstance(node.args[0], (ast.List, ast.Tuple)):
            for item in node.args[0].elts:
                text = _static_text(item)
                if text and _looks_user_facing(text) and not _contains_translation(item):
                    findings.append(
                        Finding(path, node.lineno, f"tab label bypasses _tr(): {text!r}")
                    )

        if method in CHOICE_METHODS or is_wrapper_choice:
            options_node: ast.AST | None = node.args[1] if len(node.args) > 1 else None
            translate_options = False
            has_format_func = False
            for keyword in node.keywords:
                if keyword.arg == "options":
                    options_node = keyword.value
                elif keyword.arg == "format_func":
                    has_format_func = True
                elif keyword.arg == "translate_options":
                    translate_options = isinstance(keyword.value, ast.Constant) and bool(keyword.value.value)
            options = _literal_options(options_node)
            if options and any(_choice_is_human(value) for value in options):
                if not has_format_func and not translate_options:
                    findings.append(
                        Finding(
                            path,
                            node.lineno,
                            f"human-readable options need format_func or translate_options=True: {options!r}",
                        )
                    )

    # De-duplicate overlapping first-argument/tab findings.
    unique: dict[tuple[int, str], Finding] = {}
    for finding in findings:
        unique[(finding.line, finding.message)] = finding
    return sorted(unique.values(), key=lambda item: (item.line, item.message))


def audit_tree(root: Path) -> list[Finding]:
    findings: list[Finding] = []
    for path in _iter_python_files(root):
        findings.extend(audit_file(path))
    return sorted(findings, key=lambda item: (str(item.path), item.line, item.message))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", default=Path(__file__).resolve().parents[1], type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    findings = audit_tree(root)
    for finding in findings:
        print(finding.render(root))
    if findings:
        print(f"\n{i18n_count(findings)} i18n UI issue(s) found.")
        return 1
    print("i18n UI audit: OK")
    return 0


def i18n_count(findings: list[Finding]) -> int:
    return len(findings)


if __name__ == "__main__":
    raise SystemExit(main())
