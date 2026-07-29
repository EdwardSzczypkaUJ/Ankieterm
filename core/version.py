"""Canonical public application and authorship metadata."""

from __future__ import annotations

APP_NAME = "Ankieterm Block Platform"
APP_VERSION = "3.3.52"
BASE_APP_VERSION = "2.6.23"
APP_RELEASE_DATE = "2026-07-28"
APP_AUTHOR = "Edward Szczypka"
APP_AUTHOR_EMAIL = "edward@szczypka.guru"
APP_COPYRIGHT_YEAR = "2026"
APP_COPYRIGHT = f"© {APP_COPYRIGHT_YEAR} {APP_AUTHOR}"
APP_CONTACT = f"{APP_AUTHOR} <{APP_AUTHOR_EMAIL}>"


def version_label(*, prefix: str = "v") -> str:
    """Return the human-readable public platform version."""

    return f"{prefix}{APP_VERSION}" if prefix else APP_VERSION


def base_version_label(*, prefix: str = "v") -> str:
    """Return the retained legacy shell version."""

    return f"{prefix}{BASE_APP_VERSION}" if prefix else BASE_APP_VERSION


def author_label(*, include_email: bool = True) -> str:
    """Return the canonical software-author attribution."""

    return APP_CONTACT if include_email else APP_AUTHOR
