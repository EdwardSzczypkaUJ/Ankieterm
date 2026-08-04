#!/usr/bin/env python3
"""Fail the release only when Ruff finds diagnostics not present in the baseline.

The release candidate is normally materialised as a temporary Git commit whose
first parent is the pre-release baseline.  This checker runs the same Ruff
version and the candidate's Ruff configuration against both trees, then
compares diagnostics using a stable identity:

* repository-relative path,
* Ruff rule code,
* diagnostic message,
* stripped source line.

Using the source line rather than the numeric row keeps inherited diagnostics
stable when unrelated edits move code up or down.  A changed source line, a new
file, a newly undefined name, or an additional duplicate diagnostic still
counts as a regression.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tokenize
import uuid
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

Diagnostic = dict[str, Any]
DiagnosticKey = tuple[str, str, str, str]


def _run(
    command: list[str],
    *,
    cwd: Path,
    accepted_returncodes: set[int] | None = None,
) -> subprocess.CompletedProcess[str]:
    accepted = accepted_returncodes or {0}
    env = dict(os.environ)
    env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    completed = subprocess.run(
        command,
        cwd=str(cwd),
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )
    if completed.returncode not in accepted:
        rendered = " ".join(command)
        details = (completed.stderr or completed.stdout).strip()
        raise RuntimeError(
            f"Command failed with code {completed.returncode}: {rendered}"
            + (f"\n{details}" if details else "")
        )
    return completed


def _git(root: Path, *arguments: str) -> str:
    completed = _run(["git", "-C", str(root), *arguments], cwd=root)
    return completed.stdout.strip()


def _short_temp_parent() -> Path:
    candidates: list[Path] = []
    explicit = str(os.environ.get("ANKIETERM_RUFF_BASELINE_ROOT") or "").strip()
    if explicit:
        candidates.append(Path(explicit))
    if os.name == "nt":
        drive = str(os.environ.get("SystemDrive") or "C:").rstrip("\\/")
        candidates.append(Path(drive + "\\ATR"))
    candidates.append(Path(tempfile.gettempdir()) / "ATR")

    errors: list[str] = []
    for candidate in candidates:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / ("p" + uuid.uuid4().hex[:8])
            probe.mkdir()
            probe.rmdir()
            return candidate.resolve()
        except OSError as exc:
            errors.append(f"{candidate}: {exc}")
    raise RuntimeError("Cannot create a short Ruff baseline directory: " + "; ".join(errors))


def _create_baseline_worktree(root: Path, baseline_ref: str) -> Path:
    parent = _short_temp_parent()
    destination = parent / ("b" + uuid.uuid4().hex[:10])
    completed = _run(
        [
            "git",
            "-C",
            str(root),
            "worktree",
            "add",
            "--detach",
            "--quiet",
            str(destination),
            baseline_ref,
        ],
        cwd=root,
    )
    if completed.stderr.strip():
        print(completed.stderr.strip(), file=sys.stderr)
    return destination


def _remove_baseline_worktree(root: Path, destination: Path) -> None:
    completed = subprocess.run(
        ["git", "-C", str(root), "worktree", "remove", "--force", str(destination)],
        cwd=str(root),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        shutil.rmtree(destination, ignore_errors=True)
        subprocess.run(
            ["git", "-C", str(root), "worktree", "prune"],
            cwd=str(root),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    elif destination.exists():
        shutil.rmtree(destination, ignore_errors=True)


def _ruff_version(root: Path) -> str:
    completed = _run([sys.executable, "-m", "ruff", "--version"], cwd=root)
    return completed.stdout.strip()


def _run_ruff(scan_root: Path, config_path: Path) -> list[Diagnostic]:
    completed = _run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--no-cache",
            "--output-format=json",
            "--config",
            str(config_path),
            ".",
        ],
        cwd=scan_root,
        accepted_returncodes={0, 1},
    )
    raw = completed.stdout.strip() or "[]"
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            "Ruff did not return valid JSON.\n"
            f"stdout:\n{completed.stdout[-4000:]}\n"
            f"stderr:\n{completed.stderr[-4000:]}"
        ) from exc
    if not isinstance(payload, list):
        raise RuntimeError("Unexpected Ruff JSON payload: expected a list.")
    return [item for item in payload if isinstance(item, dict)]


def _relative_filename(filename: str, root: Path) -> str:
    path = Path(filename)
    if not path.is_absolute():
        relative = path.as_posix()
        while relative.startswith("./"):
            relative = relative[2:]
        return relative
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return path.as_posix()


def _source_line(root: Path, relative: str, row: int) -> str:
    if row < 1:
        return ""
    path = root / Path(relative)
    try:
        with tokenize.open(path) as handle:
            for current, line in enumerate(handle, start=1):
                if current == row:
                    return line.strip()
    except (OSError, SyntaxError, UnicodeError):
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return ""
        if row <= len(lines):
            return lines[row - 1].strip()
    return ""


def _normalise_diagnostic(item: Diagnostic, root: Path) -> tuple[DiagnosticKey, Diagnostic]:
    location = item.get("location") if isinstance(item.get("location"), dict) else {}
    row = int(location.get("row") or 0)
    column = int(location.get("column") or 0)
    relative = _relative_filename(str(item.get("filename") or ""), root)
    code = str(item.get("code") or "UNKNOWN")
    message = str(item.get("message") or "").strip()
    source = _source_line(root, relative, row)
    key: DiagnosticKey = (relative.casefold(), code, message, source)
    record: Diagnostic = {
        "path": relative,
        "row": row,
        "column": column,
        "code": code,
        "message": message,
        "source": source,
    }
    return key, record


def compare_diagnostics(
    baseline_items: list[Diagnostic],
    baseline_root: Path,
    candidate_items: list[Diagnostic],
    candidate_root: Path,
) -> dict[str, Any]:
    baseline_counts: Counter[DiagnosticKey] = Counter()
    candidate_counts: Counter[DiagnosticKey] = Counter()
    candidate_records: dict[DiagnosticKey, list[Diagnostic]] = defaultdict(list)

    for item in baseline_items:
        key, _ = _normalise_diagnostic(item, baseline_root)
        baseline_counts[key] += 1

    for item in candidate_items:
        key, record = _normalise_diagnostic(item, candidate_root)
        candidate_counts[key] += 1
        candidate_records[key].append(record)

    new_counts = candidate_counts - baseline_counts
    resolved_counts = baseline_counts - candidate_counts

    new_diagnostics: list[Diagnostic] = []
    for key in sorted(new_counts):
        count = new_counts[key]
        records = candidate_records[key]
        new_diagnostics.extend(records[:count])

    baseline_by_code = Counter(str(item.get("code") or "UNKNOWN") for item in baseline_items)
    candidate_by_code = Counter(str(item.get("code") or "UNKNOWN") for item in candidate_items)
    new_by_code = Counter(str(item.get("code") or "UNKNOWN") for item in new_diagnostics)

    return {
        "baseline_total": len(baseline_items),
        "candidate_total": len(candidate_items),
        "new_total": sum(new_counts.values()),
        "resolved_total": sum(resolved_counts.values()),
        "baseline_by_code": dict(sorted(baseline_by_code.items())),
        "candidate_by_code": dict(sorted(candidate_by_code.items())),
        "new_by_code": dict(sorted(new_by_code.items())),
        "new_diagnostics": sorted(
            new_diagnostics,
            key=lambda item: (
                str(item["path"]).casefold(),
                int(item["row"]),
                int(item["column"]),
                str(item["code"]),
            ),
        ),
    }


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--baseline",
        default="HEAD^",
        help="Git revision used as the inherited-warning baseline (default: HEAD^).",
    )
    parser.add_argument(
        "--output",
        default=str(ROOT / "validation" / "RUFF_REGRESSION.json"),
        help="JSON evidence file.",
    )
    parser.add_argument(
        "--max-print",
        type=int,
        default=100,
        help="Maximum number of new diagnostics printed to the console.",
    )
    args = parser.parse_args()

    config_path = ROOT / "pyproject.toml"
    if not config_path.is_file():
        raise RuntimeError(f"Missing Ruff configuration: {config_path}")

    baseline_commit = _git(ROOT, "rev-parse", args.baseline)
    candidate_commit = _git(ROOT, "rev-parse", "HEAD")
    version = _ruff_version(ROOT)
    output_path = Path(args.output)
    if not output_path.is_absolute():
        output_path = ROOT / output_path

    baseline_root: Path | None = None
    try:
        baseline_root = _create_baseline_worktree(ROOT, args.baseline)
        baseline_config = baseline_root / "pyproject.toml"
        shutil.copyfile(config_path, baseline_config)
        baseline_items = _run_ruff(baseline_root, baseline_config)
        candidate_items = _run_ruff(ROOT, config_path)
        comparison = compare_diagnostics(baseline_items, baseline_root, candidate_items, ROOT)

        payload: dict[str, Any] = {
            "schema_version": 1,
            "status": "PASS" if comparison["new_total"] == 0 else "FAIL",
            "ruff_version": version,
            "baseline_ref": args.baseline,
            "baseline_commit": baseline_commit,
            "candidate_commit": candidate_commit,
            "configuration": config_path.relative_to(ROOT).as_posix(),
            **comparison,
        }
        _write_json(output_path, payload)

        print(f"Ruff version:       {version}")
        print(f"Baseline:           {args.baseline} ({baseline_commit[:12]})")
        print(f"Candidate:          HEAD ({candidate_commit[:12]})")
        print(f"Baseline findings:  {comparison['baseline_total']}")
        print(f"Candidate findings: {comparison['candidate_total']}")
        print(f"Resolved findings:  {comparison['resolved_total']}")
        print(f"New findings:       {comparison['new_total']}")
        print(f"Evidence:           {output_path}")

        if comparison["new_total"]:
            print("\nNew Ruff diagnostics:")
            limit = max(0, int(args.max_print))
            for item in comparison["new_diagnostics"][:limit]:
                print(
                    f"{item['path']}:{item['row']}:{item['column']}: "
                    f"{item['code']} {item['message']}"
                )
            hidden = comparison["new_total"] - min(comparison["new_total"], limit)
            if hidden > 0:
                print(f"... {hidden} additional diagnostic(s) are stored in the JSON evidence file.")
            return 1

        print("PASS: Ruff introduced no diagnostics relative to the baseline.")
        return 0
    finally:
        if baseline_root is not None:
            _remove_baseline_worktree(ROOT, baseline_root)


if __name__ == "__main__":
    raise SystemExit(main())
