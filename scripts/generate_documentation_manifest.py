"""Generate a human-readable documentation inventory from the current registry."""

from __future__ import annotations

# ruff: noqa: E402  # executable script intentionally bootstraps repository root
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.system_integrity import audit_documentation  # noqa: E402
from core.version import APP_AUTHOR, APP_AUTHOR_EMAIL, APP_NAME, APP_VERSION  # noqa: E402

OUTPUT = ROOT / "docs" / "MANIFEST_DOKUMENTACJI.md"


def _word_count(path: Path) -> int:
    if path.suffix.lower() not in {".md", ".tex", ".txt"}:
        return 0
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return 0
    return len(re.findall(r"\b[\wÀ-ž]+\b", text, flags=re.UNICODE))


def _render_manifest(audit: dict[str, Any]) -> str:
    lines = [
        f"# Manifest dokumentacji {APP_NAME} {APP_VERSION}",
        "",
        f"> **Autor:** {APP_AUTHOR}  ",
        f"> **Kontakt:** [{APP_AUTHOR_EMAIL}](mailto:{APP_AUTHOR_EMAIL})  ",
        f"> **Status walidacji:** {audit['status']}",
        "",
        "Manifest jest generowany z `config/documentation_registry.json`. Dokumenty historyczne są ",
        "widoczne w panelu administratora, ale nie są mylone z dokumentacją bieżącego wydania.",
        "",
        "## Dokumenty wymagane",
        "",
        "| Status | Dokument | Słowa | Rozmiar | Uwagi |",
        "|---|---|---:|---:|---|",
    ]
    for item in audit.get("required_items", []):
        path = ROOT / item["path"]
        notes = "; ".join(item.get("issues") or [])
        lines.append(
            f"| {item['status']} | [{item['path']}](../{item['path']}) | "
            f"{item.get('words') or _word_count(path)} | {item.get('size_bytes', 0)} | {notes} |"
        )
    lines.extend(
        [
            "",
            "## Dokumenty historyczne i nieaktywne",
            "",
            "| Status | Dokument | Wyjaśnienie |",
            "|---|---|---|",
        ]
    )
    for item in audit.get("catalog_items", []):
        if item.get("status") not in {"HISTORICAL", "OUTDATED"}:
            continue
        lines.append(f"| {item['status']} | `{item['path']}` | {item.get('reason', '')} |")
    lines.extend(
        [
            "",
            "## Podsumowanie maszynowe",
            "",
            "```json",
            json.dumps(audit.get("summary", {}), ensure_ascii=False, indent=2),
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def _write_manifest(audit: dict[str, Any]) -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(_render_manifest(audit), encoding="utf-8", newline="\n")


def main() -> int:
    # The manifest is itself a required document. A candidate created from an
    # older release can therefore fail the first audit only because the stale
    # manifest has not been regenerated yet. Write once, audit the generated
    # file, and then write the canonical result from the post-generation audit.
    audit = audit_documentation(ROOT)
    _write_manifest(audit)

    audit = audit_documentation(ROOT)
    _write_manifest(audit)

    print(OUTPUT)
    if audit["status"] == "FAIL":
        for error in audit.get("errors") or []:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
