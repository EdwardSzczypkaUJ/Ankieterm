#!/usr/bin/env python3
"""Re-render canonical report ProjectGraph snapshots without calling AI.

The script loads the current ProjectGraph, saved GraphViewState and the most
relevant persisted execution, overwrites ``project_graph_ui.png`` in each
canonical report directory, then refreshes the PDF from the unchanged final
HTML.  Narrative generation and external AI are never invoked.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ankieterm_blocks.models import GraphViewState, RuntimeStatus  # noqa: E402
from ankieterm_blocks.report_graph_snapshot import (  # noqa: E402
    render_project_graph_snapshot,
)
from ankieterm_blocks.report_pdf import render_final_html_pdf  # noqa: E402
from ankieterm_blocks.storage import (  # noqa: E402
    ExecutionRepository,
    PlatformPaths,
    ProjectRepository,
)


def _recursive_value(value: Any, keys: set[str]) -> Any | None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            if str(key).casefold() in keys and item:
                return item
        for item in value.values():
            found = _recursive_value(item, keys)
            if found:
                return found
    elif isinstance(value, list):
        for item in value:
            found = _recursive_value(item, keys)
            if found:
                return found
    return None


def _execution_for_report(
    report_dir: Path,
    project_id: str,
    executions: ExecutionRepository,
) -> Any | None:
    for name in ("manifest.json", "report_manifest.json", "report_configuration.json"):
        path = report_dir / name
        if not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        execution_id = _recursive_value(
            payload,
            {"execution_id", "project_execution_id", "run_id"},
        )
        if execution_id:
            execution = executions.get(project_id, str(execution_id))
            if execution is not None:
                return execution
    candidates = executions.list(project_id)
    return next(
        (item for item in candidates if item.status == RuntimeStatus.READY),
        candidates[0] if candidates else None,
    )



def _report_language(report_dir: Path) -> str:
    path = report_dir / "report_configuration.json"
    if path.is_file():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            language = str(payload.get("language") or "").strip()
            if language:
                return language
        except (OSError, json.JSONDecodeError):
            pass
    return "pl"

def _canonical_reports(root: Path) -> list[Path]:
    return sorted(
        path
        for path in root.rglob("report.html")
        if ".workflow" in {part.casefold() for part in path.parts}
        and "reports" in {part.casefold() for part in path.parts}
    )


def _project_id_from_path(path: Path) -> str | None:
    parts = list(path.resolve().parts)
    folded = [part.casefold() for part in parts]
    try:
        index = folded.index("projects_graph")
    except ValueError:
        return None
    return parts[index + 1] if index + 1 < len(parts) else None


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Re-render cropped ProjectGraph snapshots and PDFs without AI."
    )
    parser.add_argument("root", nargs="?", default=str(REPO_ROOT / "Projects_Graph"))
    parser.add_argument("--project-id", action="append", default=[])
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--no-pdf", action="store_true")
    args = parser.parse_args()

    root = Path(args.root).expanduser().resolve()
    if not root.exists():
        raise SystemExit(f"Path does not exist: {root}")
    paths = PlatformPaths(REPO_ROOT)
    projects = ProjectRepository(paths)
    executions = ExecutionRepository(projects)
    wanted = set(args.project_id)

    ready = failed = skipped = 0
    for html_path in _canonical_reports(root):
        project_id = _project_id_from_path(html_path)
        if not project_id or (wanted and project_id not in wanted):
            skipped += 1
            continue
        project = projects.get(project_id)
        if project is None:
            print(f"FAILED   {html_path} -> project {project_id!r} is unavailable")
            failed += 1
            continue
        view = projects.get_view(project_id) or GraphViewState(
            project_id=project_id,
            graph_revision=project.graph_revision,
        )
        execution = _execution_for_report(html_path.parent, project_id, executions)
        graph_path = html_path.parent / "project_graph_ui.png"
        result = render_project_graph_snapshot(
            project_dir=projects.project_dir(project_id),
            project=project,
            execution=execution,
            view=view,
            output_path=graph_path,
            language=_report_language(html_path.parent),
        )
        if result.status != "READY":
            print(f"FAILED   {html_path} -> graph snapshot: {result.error}")
            failed += 1
            continue
        if not args.no_pdf:
            pdf = render_final_html_pdf(
                html_path,
                timeout_seconds=180,
                require_final_report=True,
            )
            if pdf.status != "READY":
                print(f"FAILED   {html_path} -> PDF: {pdf.error}")
                failed += 1
                continue
        ready += 1
        print(
            f"READY    {html_path} -> graph {result.width}x{result.height} "
            f"(source {result.source_width}x{result.source_height}, cropped={result.cropped})"
        )

    print(f"READY={ready} FAILED={failed} SKIPPED={skipped}")
    return 1 if failed and args.strict else 0


if __name__ == "__main__":
    raise SystemExit(main())
