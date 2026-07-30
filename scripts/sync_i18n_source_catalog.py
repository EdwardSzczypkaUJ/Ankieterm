#!/usr/bin/env python3
"""Synchronize stable English UI source keys with the code and layouts.

This is a build/development tool.  It never writes target-language catalogs and
therefore does not create fake translations.  Runtime unknown labels are still
handled by ``core.i18n._tr`` and are persisted only after a genuine AI
translation succeeds.
"""

from __future__ import annotations

# ruff: noqa: E402  # executable script intentionally bootstraps repository root
import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.i18n_inventory import collect_source_keys


def _read_catalog(path: Path) -> dict[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {str(key): str(value) for key, value in data.items()} if isinstance(data, dict) else {}


def _write_catalog(path: Path, catalog: dict[str, str]) -> None:
    ordered = dict(sorted(catalog.items(), key=lambda item: item[0].casefold()))
    payload = json.dumps(ordered, ensure_ascii=False, indent=2) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        handle.write(payload)
        temporary = Path(handle.name)
    temporary.replace(path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--check", action="store_true", help="report missing source keys without writing")
    args = parser.parse_args()
    root = args.root.resolve()
    catalog_path = root / "config" / "i18n" / "english.json"
    catalog = _read_catalog(catalog_path)
    keys = collect_source_keys(root)
    missing = sorted(key for key in keys if key not in catalog)
    if args.check:
        for key in missing:
            print(key)
        if missing:
            print(f"\n{len(missing)} English UI source key(s) missing.")
            return 1
        print(f"English source catalog: OK ({len(keys)} referenced keys)")
        return 0
    for key in missing:
        catalog[key] = key
    _write_catalog(catalog_path, catalog)
    print(f"English source catalog updated: +{len(missing)} key(s), {len(catalog)} total")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
