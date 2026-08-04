#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Imported after repository-root injection so the script works from any cwd.
from ankieterm_blocks.report_pdf import render_final_html_pdf  # noqa: E402

REQUIRED_IDS = (
    "ankieterm-report-quality",
    "ankieterm-ai-disclosure",
    "ankieterm-project-graph",
)


def _resolve_root(value: str) -> Path:
    candidate = Path(value).expanduser()
    if candidate.is_absolute():
        return candidate.resolve()

    from_cwd = (Path.cwd() / candidate).resolve()
    if from_cwd.exists():
        return from_cwd

    return (REPO_ROOT / candidate).resolve()


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Regenerate persisted report PDFs from their exact final HTML."
        )
    )
    parser.add_argument(
        "root",
        nargs="?",
        default=str(REPO_ROOT / "Projects_Graph"),
    )
    parser.add_argument(
        "--all-html",
        action="store_true",
        help=(
            "Render every HTML file. By default only complete Ankieterm "
            "reports with Quality, AI disclosure and ProjectGraph are used."
        ),
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help=(
            "Return exit code 1 when any historical report cannot be "
            "refreshed. Without this flag failures are reported but do not "
            "invalidate a successful code installation."
        ),
    )
    args = parser.parse_args()

    root = _resolve_root(args.root)
    if not root.exists():
        raise SystemExit(f"Path does not exist: {root}")

    ready = failed = skipped = 0
    for html_path in sorted(root.rglob("*.html")):
        if not args.all_html:
            parts = {part.casefold() for part in html_path.parts}
            canonical = (
                html_path.name.casefold() == "report.html"
                and ".workflow" in parts
                and "reports" in parts
            )
            if not canonical:
                skipped += 1
                continue
        source = html_path.read_text(encoding="utf-8", errors="replace")
        if not args.all_html and not all(
            f'id="{section_id}"' in source
            or f"id='{section_id}'" in source
            for section_id in REQUIRED_IDS
        ):
            skipped += 1
            continue

        result = render_final_html_pdf(
            html_path,
            require_final_report=not args.all_html,
        )
        print(
            f"{result.status:8} {html_path} -> "
            f"{result.path or result.error}"
        )
        if result.status == "READY":
            ready += 1
        else:
            failed += 1

    print(f"READY={ready} FAILED={failed} SKIPPED={skipped}")
    if failed and not args.strict:
        print(
            "WARNING: Some historical reports were not refreshed. "
            "The installed PDF/Arrow-safe code remains valid."
        )
    return 1 if failed and args.strict else 0


if __name__ == "__main__":
    raise SystemExit(main())
