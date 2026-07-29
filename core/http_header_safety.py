"""Validation helpers for values that will be sent as HTTP headers.

HTTP client libraries such as httpx intentionally encode ``str`` header values
as ASCII.  API keys, organisation identifiers and project identifiers are
therefore transport metadata, not arbitrary Unicode text.  A typographic dash,
non-breaking space or copied explanatory suffix can otherwise surface as the
misleading low-level error::

    'ascii' codec can't encode character ...

The helpers in this module reject such values *before* a network request is
built.  They never include a secret value in an exception or diagnostic.
Unicode remains fully supported in prompts, schemas, labels and JSON bodies.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable


@dataclass(frozen=True, slots=True)
class HeaderValueIssue:
    """One safe, credential-free header validation problem."""

    field: str
    reason_code: str
    detail: str
    position: int | None = None
    codepoint: str = ""
    character_name: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "reason_code": self.reason_code,
            "detail": self.detail,
            "position": self.position,
            "codepoint": self.codepoint,
            "character_name": self.character_name,
        }


def _character_details(character: str) -> tuple[str, str]:
    if not character:
        return "", ""
    return f"U+{ord(character):04X}", unicodedata.name(character, "UNKNOWN CHARACTER")


def inspect_header_value(
    value: Any,
    *,
    field: str,
    required: bool = False,
    reject_whitespace: bool = False,
) -> HeaderValueIssue | None:
    """Return a safe diagnostic when ``value`` cannot be used as a header.

    Header values are required to be ASCII and must not contain CR/LF or other
    control characters.  For credentials/IDs, embedded whitespace is rejected
    as well because it almost always means that a label or comment was pasted
    together with the real secret.
    """

    text = str(value or "")
    if required and not text:
        return HeaderValueIssue(
            field=field,
            reason_code="missing_header_value",
            detail=f"{field} is missing.",
        )
    if not text:
        return None

    for index, character in enumerate(text):
        codepoint = ord(character)
        if character in {"\r", "\n"}:
            cp, name = _character_details(character)
            return HeaderValueIssue(
                field=field,
                reason_code="header_line_break",
                detail=(
                    f"{field} contains a line break at position {index + 1}. "
                    "Paste only the credential or identifier, without labels or comments."
                ),
                position=index + 1,
                codepoint=cp,
                character_name=name,
            )
        if codepoint < 32 or codepoint == 127:
            cp, name = _character_details(character)
            return HeaderValueIssue(
                field=field,
                reason_code="header_control_character",
                detail=(
                    f"{field} contains control character {cp} ({name}) at position {index + 1}. "
                    "Re-enter the value manually."
                ),
                position=index + 1,
                codepoint=cp,
                character_name=name,
            )
        if reject_whitespace and character.isspace():
            cp, name = _character_details(character)
            return HeaderValueIssue(
                field=field,
                reason_code="credential_whitespace",
                detail=(
                    f"{field} contains whitespace {cp} ({name}) at position {index + 1}. "
                    "Paste only the credential value; do not append a description."
                ),
                position=index + 1,
                codepoint=cp,
                character_name=name,
            )

    try:
        text.encode("ascii")
    except UnicodeEncodeError as exc:
        character = text[exc.start : exc.start + 1]
        cp, name = _character_details(character)
        return HeaderValueIssue(
            field=field,
            reason_code="non_ascii_header_value",
            detail=(
                f"{field} contains non-ASCII character {cp} ({name}) at position {exc.start + 1}. "
                "HTTP authorization headers accept ASCII only. Re-enter the value and paste only the "
                "credential/identifier; do not include a typographic dash, quotation marks or explanatory text."
            ),
            position=exc.start + 1,
            codepoint=cp,
            character_name=name,
        )
    return None


def openai_header_issues(
    *,
    api_key: Any,
    organization: Any = "",
    project: Any = "",
) -> tuple[HeaderValueIssue, ...]:
    """Validate every user-controlled value that can become an OpenAI header."""

    issues: list[HeaderValueIssue] = []
    for value, field, required in (
        (api_key, "OpenAI API key", True),
        (organization, "OpenAI organization ID", False),
        (project, "OpenAI project ID", False),
    ):
        issue = inspect_header_value(
            value,
            field=field,
            required=required,
            reject_whitespace=True,
        )
        if issue is not None:
            if field == "OpenAI API key" and issue.reason_code == "missing_header_value":
                issue = HeaderValueIssue(
                    field=field,
                    reason_code="missing_api_key",
                    detail="AI was requested, but the OpenAI configuration has a missing API key.",
                )
            issues.append(issue)
    return tuple(issues)


def first_issue_detail(issues: Iterable[HeaderValueIssue]) -> str:
    issue = next(iter(issues), None)
    return issue.detail if issue is not None else ""


def require_safe_header_value(
    value: Any,
    *,
    field: str,
    required: bool = False,
    reject_whitespace: bool = False,
) -> str:
    """Return a normalised string or raise a secret-safe ``ValueError``."""

    text = str(value or "").strip()
    issue = inspect_header_value(
        text,
        field=field,
        required=required,
        reject_whitespace=reject_whitespace,
    )
    if issue is not None:
        raise ValueError(issue.detail)
    return text


__all__ = [
    "HeaderValueIssue",
    "first_issue_detail",
    "inspect_header_value",
    "openai_header_issues",
    "require_safe_header_value",
]
