from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
BUILD = (
    ROOT
    / "ankieterm_blocks"
    / "graph_component"
    / "frontend"
    / "build"
)
INDEX = BUILD / "index.html"


def test_graph_frontend_bundle_is_packaged_and_complete() -> None:
    assert INDEX.is_file(), f"Missing graph frontend: {INDEX}"
    assert INDEX.stat().st_size > 1024, (
        f"Graph frontend is unexpectedly small: "
        f"{INDEX.stat().st_size} bytes"
    )

    text = INDEX.read_text(encoding="utf-8", errors="replace")
    lower = text.lower()

    assert "<html" in lower
    assert "<script" in lower

    references = re.findall(
        r"""(?:src|href)\s*=\s*["']([^"']+)["']""",
        text,
        flags=re.IGNORECASE,
    )

    missing: list[str] = []

    for reference in references:
        value = reference.strip()

        if not value or value.startswith(
            ("http://", "https://", "data:", "javascript:", "#")
        ):
            continue

        relative = urlsplit(value).path.lstrip("/")

        if not relative:
            continue

        candidate = BUILD / relative

        if not candidate.is_file():
            missing.append(
                f"{reference} -> {candidate.relative_to(ROOT)}"
            )

    assert not missing, (
        "Graph frontend references missing local assets:\n"
        + "\n".join(missing)
    )
