#!/usr/bin/env python3
"""Remove legacy runtime-expanded keys accidentally persisted in i18n catalogs."""

from __future__ import annotations

import json
import re
from pathlib import Path

_PATTERNS = (
    re.compile(r"^Translating batch (?:\[\d+\] / \[\d+\]|\d+/\d+\.\.\.)$"),
    re.compile(r"^Language catalog ready: \[[^\]]+\](?:.*)?$"),
    re.compile(r"^Language file already exists: [^{}]+\.json$"),
    re.compile(r"^Created [^{}]+\.json, but no active MML translator is configured, so values were copied from english\.json\.$"),
    re.compile(r"^Failed to create [^{}]+\.json: .*No fallback from english\.json was written\.$"),
    re.compile(r"^Control render failed for '\[[^\]]+\] • \[[^\]]+\]'$"),
)


def should_remove(key: str) -> bool:
    return any(pattern.match(key) for pattern in _PATTERNS)


def main() -> int:
    root = Path(__file__).resolve().parents[1] / "config" / "i18n"
    removed = 0
    for path in sorted(root.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            continue
        cleaned = {str(key): value for key, value in data.items() if not should_remove(str(key))}
        delta = len(data) - len(cleaned)
        if delta:
            ordered = dict(sorted(cleaned.items(), key=lambda item: item[0].casefold()))
            path.write_text(json.dumps(ordered, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"{path.name}: removed {delta}")
            removed += delta
    print(f"Removed {removed} legacy runtime-expanded catalog entries.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
