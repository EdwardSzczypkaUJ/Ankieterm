#!/usr/bin/env python3
"""Generate release SHA-256 manifests for the current installation tree.

This command is intended for controlled release builds.  It deliberately
excludes mutable user state, caches, logs, validation evidence and secrets.
"""
from __future__ import annotations

# ruff: noqa: E402  # executable script intentionally bootstraps repository root
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.system_integrity import _is_mutable_or_generated
from core.version import APP_NAME, APP_VERSION


def _is_release_secret(relative: str) -> bool:
    """Return True for local secret files that must never enter release manifests."""

    normalized = relative.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    name = Path(normalized).name
    if name == ".env":
        return True
    if name.startswith(".env.") and name != ".env.example":
        return True
    return normalized == ".streamlit/secrets.toml"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def included(path: Path) -> bool:
    relative = path.relative_to(ROOT).as_posix()
    if _is_release_secret(relative):
        return False
    if _is_mutable_or_generated(relative):
        return False
    if path.name.startswith("SOURCE_MANIFEST_"):
        return False
    if path.suffix.lower() in {".pyc", ".pyo", ".tmp", ".log"}:
        return False
    return True


def entries(*, include_source_manifest: bool = False) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    source_name = f"SOURCE_MANIFEST_{APP_VERSION}.json"
    for path in sorted(ROOT.rglob("*"), key=lambda item: item.relative_to(ROOT).as_posix().casefold()):
        if not path.is_file():
            continue
        relative = path.relative_to(ROOT).as_posix()
        if path.name == source_name and include_source_manifest:
            pass
        elif not included(path):
            continue
        output.append({"path": relative, "bytes": path.stat().st_size, "sha256": sha256(path)})
    return output


def main() -> int:
    source_path = ROOT / f"SOURCE_MANIFEST_{APP_VERSION}.json"
    text_path = ROOT / "FILE_MANIFEST_SHA256.txt"
    source_entries = entries()
    source_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "product": APP_NAME,
                "release": APP_VERSION,
                "generated_at_utc": datetime.now(UTC).isoformat(),
                "file_count": len(source_entries),
                "total_bytes": sum(int(item["bytes"]) for item in source_entries),
                "files": source_entries,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    manifest_entries = entries(include_source_manifest=True)
    lines = [
        f"# {APP_NAME} {APP_VERSION} clean source manifest",
        "# Secrets, mutable runtime state, logs, caches, validation evidence and this text manifest are excluded.",
    ]
    lines.extend(f"{item['sha256']}  {item['path']}" for item in manifest_entries)
    text_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({"source_manifest": source_path.name, "file_manifest": text_path.name, "files": len(manifest_entries)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
