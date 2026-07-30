"""Run the administrator originality, release-integrity and documentation audit."""

from __future__ import annotations

# ruff: noqa: E402  # executable script intentionally bootstraps repository root
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.system_integrity import run_system_audit, write_audit_report  # noqa: E402
from core.version import APP_VERSION  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--output")
    parser.add_argument("--allow-warnings", action="store_true")
    args = parser.parse_args()
    root = Path(args.root).expanduser().resolve()
    result = run_system_audit(root)
    output = Path(args.output).expanduser().resolve() if args.output else root / "validation" / f"ADMIN_SYSTEM_AUDIT_{APP_VERSION}.json"
    write_audit_report(root, result, output)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["status"] == "FAIL":
        return 1
    if result["status"] == "WARN" and not args.allow_warnings:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
