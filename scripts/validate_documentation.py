"""Validate the current Ankieterm Block Platform documentation registry."""

from __future__ import annotations

# ruff: noqa: E402  # executable script intentionally bootstraps repository root
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ankieterm_blocks.version import BLOCK_PLATFORM_VERSION  # noqa: E402
from core.system_integrity import audit_documentation  # noqa: E402


def validate() -> dict[str, object]:
    result = audit_documentation(ROOT)
    return {
        **result,
        "block_platform_version": BLOCK_PLATFORM_VERSION,
        "document_count": int((result.get("summary") or {}).get("required", 0)),
    }


def main() -> int:
    result = validate()
    output = ROOT / "validation" / f"FRESH_SOURCE_DOCUMENTATION_VALIDATION_{BLOCK_PLATFORM_VERSION}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    if result["status"] == "FAIL":
        print("Documentation validation failed:")
        for error in result.get("errors", []):
            print(f"- {error}")
        return 1
    print(
        f"Documentation validation {result['status']}: {result['document_count']} required documents, "
        f"Block Platform {result['block_platform_version']}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
