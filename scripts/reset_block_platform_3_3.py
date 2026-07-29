#!/usr/bin/env python3
"""Create a clean Ankieterm Block Platform 3.3 workspace.

This tool deliberately performs no state migration and imports no 3.0–3.2
block definitions, project graphs or editor metadata. Existing platform state
is moved to a timestamped backup before the native 3.3 sample library is
initialised.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def main() -> int:
    parser = argparse.ArgumentParser(description="Reset only BlockLibrary and Projects_Graph for native 3.3.")
    parser.add_argument("app_dir", nargs="?", default=".", help="Ankieterm application directory")
    parser.add_argument("--apply", action="store_true", help="perform the reset; without it only print the plan")
    parser.add_argument("--backup-dir", default="", help="optional directory in which the backup is created")
    args = parser.parse_args()

    app_dir = Path(args.app_dir).expanduser().resolve()
    if not (app_dir / "ankieterm_blocks").is_dir():
        parser.error(
            "The target must be an unpacked Ankieterm 3.3.2 application directory "
            "containing ankieterm_blocks. Install the full 3.3.2 release first."
        )
    # Import the implementation from the target application, not from an old
    # package next to the helper. This makes the reset tool standalone while
    # still refusing to act as a 3.0-3.2 compatibility/migration layer.
    sys.path.insert(0, str(app_dir))
    from ankieterm_blocks.samples import install_samples
    from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository
    from ankieterm_blocks.version import BLOCK_PLATFORM_VERSION

    if BLOCK_PLATFORM_VERSION != "3.3.2":
        parser.error(
            f"The target exposes Block Platform {BLOCK_PLATFORM_VERSION}; "
            "the clean reset tool requires exactly 3.3.2 and performs no migration."
        )

    library_dir = app_dir / "BlockLibrary"
    projects_dir = app_dir / "Projects_Graph"
    backup_root = Path(args.backup_dir).expanduser().resolve() if args.backup_dir else app_dir / "backups"
    backup_dir = backup_root / f"block_platform_before_3_3_{_stamp()}"

    plan = {
        "application": str(app_dir),
        "backup": str(backup_dir),
        "directories_to_replace": [str(library_dir), str(projects_dir)],
        "migration": False,
        "sample_definitions": 19,
        "sample_projects": 4,
    }
    print(json.dumps(plan, ensure_ascii=False, indent=2))
    if not args.apply:
        print("Dry run only. Re-run with --apply to execute this clean reset.")
        return 0

    app_dir.mkdir(parents=True, exist_ok=True)
    backup_dir.mkdir(parents=True, exist_ok=False)
    moved: list[str] = []
    for source in (library_dir, projects_dir):
        if source.exists():
            target = backup_dir / source.name
            shutil.move(str(source), str(target))
            moved.append(source.name)

    paths = PlatformPaths(app_dir)
    # Ignore process-level path overrides: the requested application directory
    # is the source of truth for this explicit reset command.
    paths.library = library_dir.resolve()
    paths.projects = projects_dir.resolve()
    paths.library.mkdir(parents=True, exist_ok=True)
    paths.projects.mkdir(parents=True, exist_ok=True)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    installed = install_samples(library, projects)

    receipt = {
        **plan,
        "applied_at": datetime.now(timezone.utc).isoformat(),
        "moved": moved,
        "installed": installed,
    }
    receipt_path = backup_dir / "RESET_RECEIPT.json"
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Native 3.3 workspace initialised. Receipt: {receipt_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
