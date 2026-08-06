#!/usr/bin/env python3
"""Generate the complete 3.3.56 ProjectGraph report gallery with real AI.

The command runs every report-bearing ProjectGraph present in the current
workspace: seven canonical catalog projects and four AI-live examples. Interactive projects receive explicitly marked test
responses through the real WAITING -> save -> resume workflow. Test responses
are removed by the underlying batch before the sandbox is deleted.

The source repository is never used as the runtime workspace and is verified
unchanged after the batch. API credentials are passed only through the child
process environment and are never copied to the sandbox or output gallery.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from collections.abc import Mapping
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from uuid import uuid4

EXPECTED_BRANCH = "upgrade/3.3.56"
EXPECTED_BASE_COMMIT = "757d96a2ce03c993a8b029855a7468afc725d183"
CANONICAL_CATALOG_PROJECT_IDS = (
    "project_ankieter_full",
    "project_client_matching_manual_welcome_v2",
    "project_client_matching_welcome_v2",
    "project_clustering_similarity",
    "project_filter_tree_analysis",
    "project_pycaret_lesson",
    "project_responses_crm",
)

AI_LIVE_PROJECT_IDS = (
    "project_ai_customer_matching_no_form",
    "project_ai_customer_segmentation",
    "project_ai_data_quality_audit",
    "project_ai_operational_kpi",
)

EXPECTED_PROJECT_IDS = (
    *AI_LIVE_PROJECT_IDS,
    *CANONICAL_CATALOG_PROJECT_IDS,
)
PROJECT_SCOPE = "all_workspace_report_projects"

ALLOWED_CHANGED_PATHS = {
    "survey_studio/reports.py",
    "tests/test_about_version.py",
    "tests/test_report_monogram_branding_3_3_56.py",
    "tests/test_generate_all_projectgraph_reports_3_3_56.py",
    "ui/panels/about_panel.py",
    "scripts/generate_all_projectgraph_reports_3_3_56.py",
    "assets/branding/README.md",
    "assets/branding/ankieterm_about_hero.jpg",
    "assets/branding/ankieterm_monogram.png",
    "assets/branding/branding_manifest.json",
}

AI_ENV_NAMES = (
    "MML_PROVIDER",
    "MML_MODEL",
    "MML_TEMPERATURE",
    "MML_OPENAI_API_KEY",
    "MML_OPENAI_BASE_URL",
    "MML_OPENAI_ORGANIZATION",
    "MML_OPENAI_PROJECT",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "OPENAI_ORG_ID",
    "OPENAI_ORGANIZATION",
    "OPENAI_PROJECT_ID",
    "OPENAI_PROJECT",
    "AI_API_KEY",
    "AI_PROVIDER",
    "AI_MODEL",
    "AI_TEMPERATURE",
    "AI_BASE_URL",
)

SECRET_PATTERNS = (
    re.compile(rb"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20,}"),
    re.compile(rb"(?<![A-Za-z0-9])gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(rb"(?<![A-Za-z0-9])AKIA[0-9A-Z]{16}(?![0-9A-Z])"),
)

REPORT_ENGINE_MARKERS = (
    'class="cover-title"',
    'class="cover-grid',
    'class="cover-text"',
    'class="cover-rule"',
    'data-branding-asset="ankieterm_monogram"',
    "generated_at_display",
    "grid-template-columns:minmax(0,1fr) 280px",
    "width:250px; height:250px",
    "_display_datetime",
)


def run(
    command: list[str],
    *,
    cwd: Path,
    env: Mapping[str, str] | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    completed = subprocess.run(
        command,
        cwd=str(cwd),
        env=dict(env) if env is not None else None,
        capture_output=True,
        check=False,
    )
    if check and completed.returncode != 0:
        stdout = completed.stdout.decode("utf-8", errors="replace")
        stderr = completed.stderr.decode("utf-8", errors="replace")
        raise RuntimeError(
            "Command failed:\n"
            + " ".join(command)
            + f"\nExit code: {completed.returncode}\n"
            + f"STDOUT:\n{stdout}\nSTDERR:\n{stderr}"
        )
    return completed


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    return run(["git", "-C", str(repo), *args], cwd=repo, check=check)


def decode(data: bytes) -> str:
    return data.decode("utf-8", errors="strict").strip()


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def display_datetime(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return re.sub(r"(?<=\d)T(?=\d)", " ", raw).removesuffix("Z")
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC)
    return parsed.strftime("%Y-%m-%d %H:%M:%S")


_ISO_T_TIMESTAMP_RE = re.compile(
    r"(?<!\d)(?P<date>\d{4}-\d{2}-\d{2})[Tt]"
    r"(?P<time>\d{2}:\d{2}:\d{2})(?:\.\d+)?"
    r"(?:Z|[+-]\d{2}:?\d{2})?(?!\d)"
)
_HIDDEN_TIMESTAMP_TAGS = frozenset(
    {"script", "style", "template", "noscript"}
)


class _VisibleTextCollector(HTMLParser):
    """Collect only text that a report reader can see."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._hidden_depth = 0

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        if tag.casefold() in _HIDDEN_TIMESTAMP_TAGS:
            self._hidden_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.casefold() in _HIDDEN_TIMESTAMP_TAGS and self._hidden_depth:
            self._hidden_depth -= 1

    def handle_data(self, data: str) -> None:
        if not self._hidden_depth and data.strip():
            self.parts.append(data)


def visible_iso_timestamps(source: str) -> tuple[str, ...]:
    parser = _VisibleTextCollector()
    parser.feed(source)
    parser.close()
    visible_text = "\n".join(parser.parts)
    return tuple(
        match.group(0) for match in _ISO_T_TIMESTAMP_RE.finditer(visible_text)
    )


def result_zip_path(result_root: Path) -> Path:
    return result_root.parent / f"{result_root.name}.zip"


def parse_porcelain_z(data: bytes) -> set[tuple[str, str]]:
    result: set[tuple[str, str]] = set()
    records = data.split(b"\0")
    index = 0
    while index < len(records):
        record = records[index]
        index += 1
        if not record:
            continue
        if len(record) < 4:
            raise RuntimeError(f"Malformed Git status record: {record!r}")
        status = record[:2].decode("ascii", errors="strict")
        relative = record[3:].decode("utf-8", errors="strict").replace("\\", "/")
        if status[0] in {"R", "C"} or status[1] in {"R", "C"}:
            if index >= len(records):
                raise RuntimeError("Malformed rename/copy status record.")
            index += 1
        result.add((status, relative))
    return result


def current_status(repo: Path) -> set[tuple[str, str]]:
    return parse_porcelain_z(
        git(
            repo,
            "-c",
            "core.quotepath=false",
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=all",
        ).stdout
    )


def validate_source_repository(repo: Path) -> set[tuple[str, str]]:
    if not (repo / ".git").exists():
        raise RuntimeError(f"Not a Git repository root: {repo}")
    branch = decode(git(repo, "branch", "--show-current").stdout)
    commit = decode(git(repo, "rev-parse", "HEAD").stdout)
    if branch != EXPECTED_BRANCH:
        raise RuntimeError(f"Expected branch {EXPECTED_BRANCH}, found {branch!r}.")
    if commit != EXPECTED_BASE_COMMIT:
        raise RuntimeError(
            f"Expected base commit {EXPECTED_BASE_COMMIT}, found {commit}."
        )
    staged = decode(git(repo, "diff", "--cached", "--name-only").stdout)
    if staged:
        raise RuntimeError("The Git index must be empty before report generation.")

    status = current_status(repo)
    unexpected = sorted(
        (code, relative)
        for code, relative in status
        if relative not in ALLOWED_CHANGED_PATHS
    )
    if unexpected:
        raise RuntimeError(
            "Unexpected repository changes:\n"
            + "\n".join(f"{code} {relative}" for code, relative in unexpected)
        )

    reports_path = repo / "survey_studio" / "reports.py"
    source = reports_path.read_text(encoding="utf-8")
    missing = [marker for marker in REPORT_ENGINE_MARKERS if marker not in source]
    if missing:
        raise RuntimeError(
            "The approved report-cover implementation is incomplete:\n"
            + "\n".join(f"  missing: {marker}" for marker in missing)
        )
    if "background:rgba(255,255,255,.94)" in source:
        raise RuntimeError("The obsolete white monogram tile is still present.")

    run(
        [
            sys.executable,
            "-m",
            "py_compile",
            "survey_studio/reports.py",
            "scripts/regenerate_demo_reports_with_ai.py",
        ],
        cwd=repo,
    )
    git(repo, "diff", "--check")
    return status


def load_ai_configuration(repo: Path) -> tuple[Any, dict[str, str], str]:
    sys.path.insert(0, str(repo))
    try:
        from core.ai_provider_config import (  # type: ignore
            load_ai_environment,
            provider_snapshot,
        )

        snapshot = provider_snapshot()
        _, values = load_ai_environment(snapshot.env_path, include_process=True)
    finally:
        if sys.path and sys.path[0] == str(repo):
            sys.path.pop(0)

    if snapshot.provider != "openai":
        raise RuntimeError(
            f"Expected provider 'openai', found {snapshot.provider!r}."
        )
    if not snapshot.enabled:
        raise RuntimeError(
            "OpenAI configuration is not ready: "
            + (snapshot.validation_detail or "model or API key is missing")
        )

    key = str(
        values.get("MML_OPENAI_API_KEY")
        or values.get("OPENAI_API_KEY")
        or values.get("AI_API_KEY")
        or ""
    ).strip()
    if not key:
        raise RuntimeError("OpenAI API key is unavailable after validation.")

    selected: dict[str, str] = {}
    for name in AI_ENV_NAMES:
        value = str(values.get(name) or "").strip()
        if value:
            selected[name] = value
    selected["MML_PROVIDER"] = "openai"
    selected["MML_MODEL"] = str(snapshot.model)
    selected["MML_TEMPERATURE"] = str(snapshot.temperature)
    selected["MML_OPENAI_API_KEY"] = key
    selected["MML_OPENAI_BASE_URL"] = str(snapshot.openai_base_url)
    return snapshot, selected, key


def short_sandbox_path() -> Path:
    drive = os.environ.get("SystemDrive") or "C:"
    preferred = Path(f"{drive}\\ATG")
    try:
        preferred.mkdir(parents=True, exist_ok=True)
        root = preferred
    except OSError:
        root = Path(tempfile.gettempdir())
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    return root / f"pg{stamp}{uuid4().hex[:6]}"


def copy_working_tree(repo: Path, sandbox: Path, status: set[tuple[str, str]]) -> int:
    sandbox.mkdir(parents=True, exist_ok=False)
    tracked_raw = git(repo, "-c", "core.quotepath=false", "ls-files", "-z").stdout
    tracked = [
        item.decode("utf-8", errors="strict").replace("\\", "/")
        for item in tracked_raw.split(b"\0")
        if item
    ]
    copied = 0
    for relative in tracked:
        source = repo / relative
        if source.is_dir():
            continue
        if not source.is_file():
            raise RuntimeError(f"Tracked file is missing: {relative}")
        destination = sandbox / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        copied += 1

    for code, relative in sorted(status):
        if code != "??":
            continue
        source = repo / relative
        if not source.is_file():
            raise RuntimeError(f"Expected untracked file is missing: {relative}")
        destination = sandbox / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        copied += 1

    if (sandbox / ".env").exists():
        raise RuntimeError("Security stop: .env was copied to the sandbox.")
    return copied


def patch_sandbox_version(
    sandbox: Path,
    *,
    release_version: str,
    release_date: str,
) -> list[str]:
    changed: list[str] = []

    replacements = {
        "core/version.py": (
            (r'^APP_VERSION = ".*"$', f'APP_VERSION = "{release_version}"'),
            (r'^APP_RELEASE_DATE = ".*"$', f'APP_RELEASE_DATE = "{release_date}"'),
        ),
        "ankieterm_blocks/version.py": (
            (
                r'^BLOCK_PLATFORM_VERSION = ".*"$',
                f'BLOCK_PLATFORM_VERSION = "{release_version}"',
            ),
            (
                r'^BLOCK_PLATFORM_RELEASE_DATE = ".*"$',
                f'BLOCK_PLATFORM_RELEASE_DATE = "{release_date}"',
            ),
        ),
    }
    for relative, rules in replacements.items():
        path = sandbox / relative
        source = path.read_text(encoding="utf-8")
        updated = source
        for pattern, replacement in rules:
            updated, count = re.subn(
                pattern,
                replacement,
                updated,
                count=1,
                flags=re.MULTILINE,
            )
            if count != 1:
                raise RuntimeError(
                    f"Could not patch version metadata in {relative}: {pattern}"
                )
        path.write_text(updated, encoding="utf-8", newline="\n")
        changed.append(relative)

    metadata_path = sandbox / "config" / "app_metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["version"] = release_version
    metadata["release_date"] = release_date
    metadata_path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    changed.append("config/app_metadata.json")
    return changed


def child_environment(
    sandbox: Path,
    ai_values: Mapping[str, str],
) -> dict[str, str]:
    env = dict(os.environ)
    for name in AI_ENV_NAMES:
        env.pop(name, None)
    env.update({str(key): str(value) for key, value in ai_values.items()})
    env.update(
        {
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUNBUFFERED": "1",
            "ANKIETERM_HOME": str(sandbox),
            "ANKIETERM_BLOCK_LIBRARY": str(sandbox / "BlockLibrary"),
            "ANKIETERM_GRAPH_PROJECTS": str(sandbox / "Projects_Graph"),
            "ANKIETERM_PDF_RENDERER": "playwright",
        }
    )
    return env


def build_batch_command(
    sandbox: Path,
    summary_dir: Path,
    *,
    execute: bool,
) -> list[str]:
    command = [
        sys.executable,
        "scripts/regenerate_demo_reports_with_ai.py",
        "--repo",
        str(sandbox),
        "--include-interactive",
    ]
    if execute:
        command.extend(
            [
                "--execute",
                "--regenerate-narrative",
                "--seed-test-responses",
                "--output-dir",
                str(summary_dir),
            ]
        )
    return command


def run_with_heartbeat(
    command: list[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    log_path: Path,
    timeout_seconds: int,
) -> int:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    with log_path.open("w", encoding="utf-8", newline="\n") as log:
        process = subprocess.Popen(
            command,
            cwd=str(cwd),
            env=dict(env),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        assert process.stdout is not None
        output_queue: queue.Queue[str | None] = queue.Queue()

        def reader() -> None:
            try:
                for line in process.stdout:
                    output_queue.put(line)
            finally:
                output_queue.put(None)

        threading.Thread(target=reader, daemon=True).start()
        stream_done = False
        next_heartbeat = time.monotonic() + 15
        while True:
            try:
                item = output_queue.get(timeout=0.5)
            except queue.Empty:
                item = ""
            if item is None:
                stream_done = True
            elif item:
                log.write(item)
                log.flush()
                print(item, end="", flush=True)

            now = time.monotonic()
            if process.poll() is None and now >= next_heartbeat:
                print(
                    f"[PROJECTGRAPH AI] running for {int(now - started)}s ...",
                    flush=True,
                )
                next_heartbeat = now + 15
            if process.poll() is not None and stream_done:
                break
            if now - started > timeout_seconds:
                process.kill()
                raise TimeoutError(
                    f"ProjectGraph AI batch exceeded {timeout_seconds} seconds."
                )
        return int(process.returncode or 0)


def parse_dry_run(output: str) -> list[str]:
    planned = re.search(r"Planned external-AI report runs:\s*(\d+)", output)
    if not planned:
        raise RuntimeError("Dry-run output has no planned-report count.")
    if int(planned.group(1)) != len(EXPECTED_PROJECT_IDS):
        raise RuntimeError(
            f"Expected {len(EXPECTED_PROJECT_IDS)} reports, "
            f"dry-run planned {planned.group(1)}."
        )
    project_ids = re.findall(r"^-\s+(project_[^\s]+)\s+/", output, flags=re.MULTILINE)
    if set(project_ids) != set(EXPECTED_PROJECT_IDS):
        raise RuntimeError(
            "Dry-run project set differs from the expected 11 workspace report projects.\n"
            f"Expected: {sorted(EXPECTED_PROJECT_IDS)}\n"
            f"Actual:   {sorted(set(project_ids))}"
        )
    if "Dry run only." not in output:
        raise RuntimeError("Dry-run output is incomplete.")
    return project_ids


def load_summary(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise RuntimeError(f"Batch summary is missing: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError("Batch summary is not a JSON object.")
    items = list(payload.get("items") or [])
    if int(payload.get("planned") or 0) != len(EXPECTED_PROJECT_IDS):
        raise RuntimeError(
            f"Batch did not plan all {len(EXPECTED_PROJECT_IDS)} ProjectGraphs."
        )
    if int(payload.get("failed") or 0) != 0:
        raise RuntimeError(
            f"Batch contains {payload.get('failed')} failed report(s)."
        )
    if int(payload.get("skipped") or 0) != 0:
        raise RuntimeError(
            f"Batch contains {payload.get('skipped')} skipped report(s)."
        )
    if int(payload.get("ready") or 0) != len(EXPECTED_PROJECT_IDS):
        raise RuntimeError("Not every planned report reached READY.")
    if len(items) != len(EXPECTED_PROJECT_IDS):
        raise RuntimeError(
            f"Summary item count differs from {len(EXPECTED_PROJECT_IDS)}."
        )
    if {str(item.get("project_id") or "") for item in items} != set(
        EXPECTED_PROJECT_IDS
    ):
        raise RuntimeError(
            "Summary project IDs differ from the expected workspace set."
        )
    return payload


def validate_report_item(
    item: Mapping[str, Any],
    *,
    model: str,
) -> tuple[Path, Path]:
    result = str(item.get("result") or "")
    if result not in {"READY", "READY_WITH_TEST_INPUT"}:
        raise RuntimeError(f"Project report is not READY: {item}")
    seeded = int(item.get("seeded_test_response_count") or 0)
    removed = int(item.get("removed_test_response_count") or 0)
    if seeded and removed != seeded:
        raise RuntimeError(
            f"Test-response cleanup mismatch for {item.get('project_id')}: "
            f"seeded={seeded}, removed={removed}"
        )

    html_path = Path(str(item.get("html") or "")).resolve()
    pdf_path = Path(str(item.get("pdf") or "")).resolve()
    if not html_path.is_file():
        raise RuntimeError(f"Generated HTML is missing: {html_path}")
    if not pdf_path.is_file() or pdf_path.stat().st_size < 1024:
        raise RuntimeError(f"Generated PDF is missing or invalid: {pdf_path}")

    source = html_path.read_text(encoding="utf-8", errors="replace")
    folded = source.casefold()
    required = (
        'class="cover-title"',
        'class="cover-grid',
        'data-branding-asset="ankieterm_monogram"',
        'id="ankieterm-ai-disclosure"',
        "v3.3.56",
    )
    missing = [marker for marker in required if marker.casefold() not in folded]
    if missing:
        raise RuntimeError(
            f"Generated report {html_path} misses: {', '.join(missing)}"
        )
    if "background:rgba(255,255,255,.94)" in source:
        raise RuntimeError("Generated report still contains the obsolete white tile.")
    exposed_timestamps = visible_iso_timestamps(source)
    if exposed_timestamps:
        raise RuntimeError(
            "Generated report exposes an ISO T timestamp on screen: "
            + ", ".join(exposed_timestamps[:5])
        )
    if model and model.casefold() not in folded:
        raise RuntimeError(
            f"AI disclosure does not contain configured model {model!r}."
        )
    return html_path, pdf_path


def safe_slug(value: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-.")
    return slug or "report"


def copy_report_directory(source: Path, destination: Path) -> None:
    if destination.exists():
        raise RuntimeError(f"Report destination already exists: {destination}")
    shutil.copytree(source, destination)


def build_gallery(
    *,
    gallery_root: Path,
    summary: Mapping[str, Any],
    sandbox: Path,
    release_version: str,
    release_date: str,
) -> list[dict[str, Any]]:
    reports_root = gallery_root / "reports"
    projects_root = gallery_root / "project_snapshots"
    reports_root.mkdir(parents=True, exist_ok=True)
    projects_root.mkdir(parents=True, exist_ok=True)

    catalog_items: list[dict[str, Any]] = []
    model = str(summary.get("model") or "")
    for item in sorted(
        list(summary.get("items") or []),
        key=lambda entry: str(entry.get("project_id") or ""),
    ):
        project_id = str(item.get("project_id") or "")
        html_path, pdf_path = validate_report_item(item, model=model)
        destination = reports_root / safe_slug(project_id)
        copy_report_directory(html_path.parent, destination)

        project_source = sandbox / "Projects_Graph" / project_id / "project.json"
        if project_source.is_file():
            shutil.copy2(project_source, projects_root / f"{project_id}.json")
        view_source = sandbox / "Projects_Graph" / project_id / "view.json"
        if view_source.is_file():
            shutil.copy2(view_source, projects_root / f"{project_id}.view.json")

        html_relative = (destination / html_path.name).relative_to(gallery_root).as_posix()
        pdf_relative = (destination / pdf_path.name).relative_to(gallery_root).as_posix()
        catalog_items.append(
            {
                "project_id": project_id,
                "project_group": (
                    "ai_live"
                    if project_id in AI_LIVE_PROJECT_IDS
                    else "canonical_catalog"
                ),
                "project_name": item.get("project_name"),
                "report_id": item.get("report_id"),
                "report_name": item.get("report_name"),
                "result": item.get("result"),
                "execution_id": item.get("execution_id"),
                "artifact_id": item.get("artifact_id"),
                "seeded_test_response_count": int(
                    item.get("seeded_test_response_count") or 0
                ),
                "removed_test_response_count": int(
                    item.get("removed_test_response_count") or 0
                ),
                "quality_status": item.get("quality_status"),
                "quality_score": item.get("quality_score"),
                "html": html_relative,
                "pdf": pdf_relative,
                "html_sha256": sha256(destination / html_path.name),
                "pdf_sha256": sha256(destination / pdf_path.name),
            }
        )

    catalog = {
        "schema_version": 1,
        "release_version": release_version,
        "release_date": release_date,
        "provider": summary.get("provider"),
        "model": summary.get("model"),
        "started_at": summary.get("started_at"),
        "started_at_display": display_datetime(summary.get("started_at")),
        "finished_at": summary.get("finished_at"),
        "finished_at_display": display_datetime(summary.get("finished_at")),
        "project_count": len(catalog_items),
        "project_scope": PROJECT_SCOPE,
        "canonical_catalog_project_count": len(CANONICAL_CATALOG_PROJECT_IDS),
        "ai_live_project_count": len(AI_LIVE_PROJECT_IDS),
        "reports": catalog_items,
    }
    (gallery_root / "catalog.json").write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    rows = []
    for item in catalog_items:
        badge = (
            "test input"
            if item["seeded_test_response_count"]
            else "bez formularza testowego"
        )
        rows.append(
            "<article class='card'>"
            f"<h2>{html.escape(str(item['project_name'] or item['project_id']))}</h2>"
            f"<p><code>{html.escape(item['project_id'])}</code></p>"
            f"<p>Wynik: <strong>{html.escape(str(item['result']))}</strong> · "
            f"{html.escape(badge)} · jakość: "
            f"{html.escape(str(item['quality_score'] if item['quality_score'] is not None else 'n/a'))}</p>"
            f"<p><a href='{html.escape(item['html'])}'>HTML</a> "
            f"<a href='{html.escape(item['pdf'])}'>PDF</a></p>"
            "</article>"
        )
    index_html = f"""<!doctype html>
<html lang="pl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Ankieterm {html.escape(release_version)} - ProjectGraph reports</title>
<style>
body{{margin:0;background:#eef3f8;color:#172033;font-family:Inter,Segoe UI,Arial,sans-serif}}
main{{max-width:1180px;margin:0 auto;padding:40px 24px 64px}}
header{{padding:34px;border-radius:20px;color:white;background:linear-gradient(110deg,#1d4ed8,#2563eb 48%,#0d9488)}}
h1{{margin:0 0 12px;font-size:2.4rem}} .meta{{opacity:.9}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(290px,1fr));gap:18px;margin-top:24px}}
.card{{background:white;border:1px solid #dce5f0;border-radius:16px;padding:20px;box-shadow:0 8px 24px rgba(20,35,55,.08)}}
.card h2{{margin-top:0;font-size:1.15rem}} a{{display:inline-block;margin-right:10px;color:#1d4ed8;font-weight:700}}
code{{font-size:.82rem}}
</style></head><body><main>
<header><div>ANKIETERM BLOCK PLATFORM</div><h1>ProjectGraph report gallery - {html.escape(release_version)}</h1>
<div class="meta">Model: {html.escape(str(summary.get('model') or ''))} · Zakończono: {html.escape(display_datetime(summary.get('finished_at')))}</div></header>
<section class="grid">{''.join(rows)}</section>
</main></body></html>"""
    (gallery_root / "index.html").write_text(
        index_html,
        encoding="utf-8",
        newline="\n",
    )

    readme_lines = [
        f"# Ankieterm {release_version} - wszystkie raporty ProjectGraph",
        "",
        f"- Provider: `{summary.get('provider')}`",
        f"- Model: `{summary.get('model')}`",
        f"- Rozpoczęto: `{display_datetime(summary.get('started_at'))}`",
        f"- Zakończono: `{display_datetime(summary.get('finished_at'))}`",
        f"- Zakres: `{PROJECT_SCOPE}`",
        f"- Raporty: **{len(catalog_items)}**",
        f"- Projekty katalogowe: **{len(CANONICAL_CATALOG_PROJECT_IDS)}**",
        f"- Projekty AI live: **{len(AI_LIVE_PROJECT_IDS)}**",
        f"- Raporty z fikcyjnym wejściem formularza: **{sum(bool(item['seeded_test_response_count']) for item in catalog_items)}**",
        "",
        "Fikcyjne odpowiedzi zostały zapisane przez rzeczywisty mechanizm formularza z `is_test=true` i usunięte po zakończeniu przebiegu.",
        "",
        "| ProjectGraph | Wynik | Test inputs | HTML | PDF |",
        "|---|---:|---:|---|---|",
    ]
    for item in catalog_items:
        readme_lines.append(
            f"| `{item['project_id']}` | {item['result']} | "
            f"{item['seeded_test_response_count']} | "
            f"[{Path(item['html']).name}]({item['html']}) | "
            f"[{Path(item['pdf']).name}]({item['pdf']}) |"
        )
    (gallery_root / "README.md").write_text(
        "\n".join(readme_lines) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return catalog_items


def ensure_no_secrets(root: Path, api_key: str) -> None:
    key_bytes = api_key.encode("utf-8")
    text_suffixes = {
        ".txt",
        ".md",
        ".json",
        ".jsonl",
        ".html",
        ".xml",
        ".log",
        ".csv",
        ".yaml",
        ".yml",
    }
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if path.name.lower() in {".env", "secrets.toml", "credentials.json"}:
            raise RuntimeError(f"Forbidden secret file in gallery: {path}")
        data = path.read_bytes()
        if key_bytes and key_bytes in data:
            raise RuntimeError(f"API key leaked into output: {path}")
        if path.suffix.lower() in text_suffixes:
            for pattern in SECRET_PATTERNS:
                if pattern.search(data):
                    raise RuntimeError(f"Potential credential in output: {path}")


def write_checksums(root: Path) -> None:
    lines: list[str] = []
    checksum_path = root / "SHA256SUMS.txt"
    for path in sorted(root.rglob("*")):
        if path.is_file() and path != checksum_path:
            lines.append(f"{sha256(path)}  {path.relative_to(root).as_posix()}")
    checksum_path.write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def create_zip(source: Path, destination: Path) -> None:
    if destination.exists():
        destination.unlink()
    with zipfile.ZipFile(
        destination,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=6,
    ) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_file():
                archive.write(
                    path,
                    arcname=f"{source.name}/{path.relative_to(source).as_posix()}",
                )
    with zipfile.ZipFile(destination, "r") as archive:
        bad = archive.testzip()
        if bad is not None:
            raise RuntimeError(f"Corrupt ZIP member: {bad}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".")
    parser.add_argument("--output-root", default=str(Path.home() / "Downloads"))
    parser.add_argument("--release-version", default="3.3.56")
    parser.add_argument("--release-date", default=date.today().isoformat())
    parser.add_argument("--timeout-seconds", type=int, default=7200)
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Make real external-AI requests. Without it only a dry-run is executed.",
    )
    args = parser.parse_args()

    repo = Path(args.repo).resolve()
    initial_status = validate_source_repository(repo)
    snapshot, ai_values, api_key = load_ai_configuration(repo)

    output_parent = Path(args.output_root).expanduser().resolve()
    output_parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    result_root = output_parent / f"ANKIETERM_PROJECTGRAPH_REPORTS_{args.release_version}_{stamp}"
    if result_root.exists():
        raise RuntimeError(f"Output already exists: {result_root}")
    result_root.mkdir(parents=True)

    sandbox = short_sandbox_path()
    success = False
    try:
        copied_files = copy_working_tree(repo, sandbox, initial_status)
        version_patches = patch_sandbox_version(
            sandbox,
            release_version=str(args.release_version),
            release_date=str(args.release_date),
        )
        env = child_environment(sandbox, ai_values)

        summary_dir = sandbox / "_release_ai_summary"
        dry_command = build_batch_command(sandbox, summary_dir, execute=False)
        dry = run(dry_command, cwd=sandbox, env=env, check=False)
        dry_output = (
            dry.stdout.decode("utf-8", errors="replace")
            + dry.stderr.decode("utf-8", errors="replace")
        )
        (result_root / "01_DRY_RUN.log").write_text(
            dry_output,
            encoding="utf-8",
            newline="\n",
        )
        print(dry_output, end="")
        if dry.returncode != 0:
            raise RuntimeError("The isolated ProjectGraph dry-run failed.")
        planned_ids = parse_dry_run(dry_output)

        if not args.execute:
            plan = {
                "release_version": args.release_version,
                "release_date": args.release_date,
                "provider": snapshot.provider,
                "model": snapshot.model,
                "project_scope": PROJECT_SCOPE,
                "project_ids": planned_ids,
                "canonical_catalog_project_ids": list(
                    CANONICAL_CATALOG_PROJECT_IDS
                ),
                "ai_live_project_ids": list(AI_LIVE_PROJECT_IDS),
                "sandbox": str(sandbox),
                "copied_files": copied_files,
                "version_patches": version_patches,
                "real_ai_requests": False,
            }
            (result_root / "DRY_RUN_PLAN.json").write_text(
                json.dumps(plan, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
                newline="\n",
            )
            print()
            print("=" * 78)
            print("PASS: ALL 11 PROJECTGRAPH REPORTS DRY-RUN READY")
            print("=" * 78)
            print(f"Planned reports: {len(planned_ids)}")
            print(f"Provider:        {snapshot.provider}")
            print(f"Model:           {snapshot.model}")
            print("Real AI calls:   NO")
            print(f"Plan:            {result_root / 'DRY_RUN_PLAN.json'}")
            print()
            print("Re-run with --execute to generate all reports.")
            success = True
            return 0

        command = build_batch_command(sandbox, summary_dir, execute=True)
        execution_log = result_root / "02_REAL_AI_BATCH.log"
        print()
        print("=" * 78)
        print(
            f"STARTING ALL {len(EXPECTED_PROJECT_IDS)} "
            "PROJECTGRAPH REPORTS WITH REAL AI"
        )
        print("=" * 78)
        print(f"Provider: {snapshot.provider}")
        print(f"Model:    {snapshot.model}")
        print(f"Version:  {args.release_version}")
        print("Interactive projects: synthetic responses with is_test=true")
        print("Test responses are removed after each project run.")
        print()

        exit_code = run_with_heartbeat(
            command,
            cwd=sandbox,
            env=env,
            log_path=execution_log,
            timeout_seconds=max(300, int(args.timeout_seconds)),
        )
        if exit_code != 0:
            raise RuntimeError(f"AI batch returned code {exit_code}.")

        summary_path = summary_dir / "AI_DEMO_REPORTS_SUMMARY.json"
        summary = load_summary(summary_path)
        shutil.copytree(summary_dir, result_root / "batch_summary")

        gallery_root = result_root / "gallery"
        gallery_root.mkdir(parents=True)
        catalog_items = build_gallery(
            gallery_root=gallery_root,
            summary=summary,
            sandbox=sandbox,
            release_version=str(args.release_version),
            release_date=str(args.release_date),
        )

        metadata = {
            "schema_version": 1,
            "release_version": args.release_version,
            "release_date": args.release_date,
            "provider": snapshot.provider,
            "model": snapshot.model,
            "temperature": snapshot.temperature,
            "key_present": True,
            "key_source": snapshot.openai_key_source,
            "real_external_ai": True,
            "project_scope": PROJECT_SCOPE,
            "project_count": len(catalog_items),
            "project_ids": list(EXPECTED_PROJECT_IDS),
            "canonical_catalog_project_ids": list(
                CANONICAL_CATALOG_PROJECT_IDS
            ),
            "ai_live_project_ids": list(AI_LIVE_PROJECT_IDS),
            "reports_with_test_input": [
                item["project_id"]
                for item in catalog_items
                if item["seeded_test_response_count"]
            ],
            "total_seeded_test_responses": sum(
                item["seeded_test_response_count"] for item in catalog_items
            ),
            "total_removed_test_responses": sum(
                item["removed_test_response_count"] for item in catalog_items
            ),
            "source_repository": str(repo),
            "sandbox_file_count": copied_files,
            "sandbox_version_patches": version_patches,
            "source_status_unchanged": True,
            "completed_at": datetime.now(UTC).isoformat(),
            "completed_at_display": display_datetime(
                datetime.now(UTC).isoformat()
            ),
        }
        (result_root / "RUN_METADATA.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )

        ensure_no_secrets(result_root, api_key)
        final_status = current_status(repo)
        if final_status != initial_status:
            raise RuntimeError(
                "Source repository changed during isolated generation.\n"
                f"Before: {sorted(initial_status)}\nAfter: {sorted(final_status)}"
            )

        write_checksums(result_root)
        zip_path = result_zip_path(result_root)
        create_zip(result_root, zip_path)
        success = True

        print()
        print("=" * 78)
        print("PASS: ALL 11 PROJECTGRAPH REPORTS GENERATED FOR 3.3.56")
        print("=" * 78)
        print(f"Reports:         {len(catalog_items)}")
        print(f"Provider:        {snapshot.provider}")
        print(f"Model:           {snapshot.model}")
        print(f"Gallery:         {gallery_root / 'index.html'}")
        print(f"Catalog:         {gallery_root / 'catalog.json'}")
        print(f"Summary:         {result_root / 'batch_summary' / 'AI_DEMO_REPORTS_SUMMARY.json'}")
        print(f"ZIP:             {zip_path}")
        print(f"ZIP SHA-256:     {sha256(zip_path)}")
        print(
            "Test responses:  "
            f"{metadata['total_seeded_test_responses']} seeded / "
            f"{metadata['total_removed_test_responses']} removed"
        )
        print("Source repo:     unchanged")
        print()
        print("The sandbox will now be removed.")
        return 0
    finally:
        if success:
            shutil.rmtree(sandbox, ignore_errors=False)
        else:
            print(f"INFO: failed-run sandbox retained: {sandbox}", file=sys.stderr)
            print(f"INFO: partial output retained: {result_root}", file=sys.stderr)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
