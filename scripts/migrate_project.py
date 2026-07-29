from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from survey_studio.datasets import DatasetLoader  # noqa: E402  (repository-local CLI bootstrap)


def main() -> int:
    parser = argparse.ArgumentParser(description="Repair portable dataset paths in one analysis")
    parser.add_argument("analysis", type=Path, help="Path to the analysis directory")
    parser.add_argument("--dry-run", action="store_true", help="Only show datasets and resolvable paths")
    args = parser.parse_args()

    loader = DatasetLoader(args.analysis)
    if args.dry_run:
        rows = []
        for metadata in loader.list_metadata():
            dataset_id = str(metadata.get("dataset_id"))
            try:
                resolved = str(loader.resolve_data_path(metadata))
                status = "ok"
            except Exception as exc:
                resolved = str(exc)
                status = "error"
            rows.append({"dataset_id": dataset_id, "status": status, "path": resolved})
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0 if all(row["status"] == "ok" for row in rows) else 2

    repaired = loader.repair_portable_paths()
    print(json.dumps(repaired, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
