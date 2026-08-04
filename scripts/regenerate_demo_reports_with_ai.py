#!/usr/bin/env python3
"""Regenerate Ankieterm demonstration reports with external AI.

The batch is form-aware and dependency-aware:

* ordinary projects run directly;
* a real form gate is classified as ``SKIPPED_INTERACTIVE`` by default;
* ``--seed-test-responses`` completes the real WAITING -> save -> resume path
  through :class:`FormResponseStore`, never by injecting a final dataframe;
* cross-project consumers are ordered after their source projects and become
  ``SKIPPED_DEPENDENCY`` rather than false failures when a public output is not
  available;
* test responses are marked and removed after the run unless
  ``--keep-test-responses`` is used;
* ``--retry-summary`` limits API calls to projects which were not READY in a
  previous batch, while automatically adding their source-project dependencies.

The script never prints or persists API credentials.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import sys
from collections import defaultdict, deque
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any
from uuid import uuid4

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ankieterm_blocks.form_publication import (  # noqa: E402
    FormResponseStore,
    mark_response_pipeline_stale,
)
from ankieterm_blocks.models import ExecutionMode, RuntimeStatus  # noqa: E402
from ankieterm_blocks.report_pdf import render_final_html_pdf  # noqa: E402
from ankieterm_blocks.runtime import ArtifactCodec, ProjectRuntime  # noqa: E402
from ankieterm_blocks.storage import (  # noqa: E402
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)
from ankieterm_blocks.testing import sample_form_answers  # noqa: E402
from core.ai_provider_config import provider_snapshot  # noqa: E402

READY_RESULTS = {"READY", "READY_WITH_TEST_INPUT"}
SKIPPED_RESULTS = {"SKIPPED_INTERACTIVE", "SKIPPED_DEPENDENCY", "SKIPPED"}
AI_FILLABLE_SCALAR_FIELDS = (
    "executive_summary",
    "interpretation",
    "evaluator_assessment",
)
AI_FILLABLE_LIST_FIELDS = (
    "findings",
    "evidence",
    "risks",
    "recommendations",
    "caveats",
    "follow_up_questions",
)


def _deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    output = copy.deepcopy(dict(base))
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(output.get(key), Mapping):
            output[key] = _deep_merge(output[key], value)
        else:
            output[key] = copy.deepcopy(value)
    return output


def _definition(library: LibraryRepository, instance: Any) -> Any | None:
    version = instance.resolved_version or instance.definition_version
    return library.get(instance.definition_id, version=version)


def _report_instances(project: Any, library: LibraryRepository) -> list[tuple[str, Any]]:
    output: list[tuple[str, Any]] = []
    for instance_id, instance in project.instances.items():
        if instance.disabled:
            continue
        definition = _definition(library, instance)
        if definition is not None and definition.implementation == "report":
            output.append((instance_id, definition))
    return output


def _collector_configs(project: Any, library: LibraryRepository) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for instance_id, instance in project.instances.items():
        if instance.disabled:
            continue
        definition = _definition(library, instance)
        if definition is None or definition.implementation != "response_collector":
            continue
        config = _deep_merge(definition.default_config, instance.local_overrides)
        output.append(
            {
                "instance_id": instance_id,
                "name": instance.name,
                "wait_for_submitted_responses": bool(
                    config.get("wait_for_submitted_responses", True)
                ),
                "minimum_submitted_responses": max(
                    1, int(config.get("minimum_submitted_responses") or 1)
                ),
                "require_new_submission": bool(
                    config.get("require_new_submission", False)
                ),
                "include_test_responses": bool(
                    config.get("include_test_responses", False)
                ),
            }
        )
    return output


def _potential_interactive_reason(project: Any, library: LibraryRepository) -> str:
    gates = [
        item
        for item in _collector_configs(project, library)
        if item["wait_for_submitted_responses"]
    ]
    if not gates:
        return ""
    descriptions = []
    for item in gates:
        freshness = (
            "a new submission"
            if item["require_new_submission"]
            else f"at least {item['minimum_submitted_responses']} submitted response(s)"
        )
        descriptions.append(f"{item['name']!r}: {freshness}")
    return "form gate(s): " + "; ".join(descriptions)


def _project_dependencies(project: Any) -> set[str]:
    return {
        str(connection.source_project_id)
        for connection in project.connections
        if getattr(connection, "source_project_id", None)
    }


def _expand_with_dependencies(
    selected: set[str],
    project_map: Mapping[str, Any],
) -> set[str]:
    expanded = set(selected)
    queue = deque(selected)
    while queue:
        project_id = queue.popleft()
        project = project_map.get(project_id)
        if project is None:
            continue
        for dependency_id in _project_dependencies(project):
            if dependency_id in project_map and dependency_id not in expanded:
                expanded.add(dependency_id)
                queue.append(dependency_id)
    return expanded


def _project_order(projects: Iterable[Any], selected: set[str]) -> list[str]:
    project_map = {item.project_id: item for item in projects if item.project_id in selected}
    dependencies = {
        project_id: _project_dependencies(project) & set(project_map)
        for project_id, project in project_map.items()
    }
    reverse: dict[str, set[str]] = defaultdict(set)
    indegree: dict[str, int] = {}
    for project_id, deps in dependencies.items():
        indegree[project_id] = len(deps)
        for dependency in deps:
            reverse[dependency].add(project_id)

    by_name = {
        project_id: (project_map[project_id].name.casefold(), project_id)
        for project_id in project_map
    }
    ready = sorted(
        (project_id for project_id, count in indegree.items() if count == 0),
        key=by_name.get,
    )
    order: list[str] = []
    while ready:
        project_id = ready.pop(0)
        order.append(project_id)
        for consumer in sorted(reverse.get(project_id, ()), key=by_name.get):
            indegree[consumer] -= 1
            if indegree[consumer] == 0:
                ready.append(consumer)
                ready.sort(key=by_name.get)
    if len(order) != len(project_map):
        remaining = sorted(set(project_map) - set(order), key=by_name.get)
        order.extend(remaining)
    return order


def _retry_project_ids(path: str | Path) -> set[str]:
    summary_path = Path(path).expanduser().resolve()
    payload = json.loads(summary_path.read_text(encoding="utf-8"))
    output = {
        str(item.get("project_id"))
        for item in list(payload.get("items") or [])
        if isinstance(item, Mapping)
        and str(item.get("result") or "") not in READY_RESULTS
        and item.get("project_id")
    }
    if not output:
        raise ValueError(f"Retry summary has no non-READY projects: {summary_path}")
    return output


def _connection_artifact_available(
    connection: Any,
    projects: ProjectRepository,
    artifacts: ArtifactRepository,
) -> bool:
    source_project_id = str(getattr(connection, "source_project_id", "") or "")
    if not source_project_id:
        return True
    pinned = str(getattr(connection, "pinned_artifact_id", "") or "")
    if pinned and artifacts.get(source_project_id, pinned) is not None:
        return True
    source_project = projects.get(source_project_id)
    if source_project is None:
        return False
    output_id = str(getattr(connection, "source_public_output_id", "") or "")
    public_output = source_project.public_outputs.get(output_id)
    artifact_id = str(getattr(public_output, "artifact_id", "") or "") if public_output else ""
    return bool(artifact_id and artifacts.get(source_project_id, artifact_id) is not None)


def _dependency_blockers(
    project: Any,
    projects: ProjectRepository,
    artifacts: ArtifactRepository,
    project_results: Mapping[str, str],
) -> list[str]:
    blockers: list[str] = []
    for connection in project.connections:
        source_project_id = str(getattr(connection, "source_project_id", "") or "")
        if not source_project_id:
            continue
        if _connection_artifact_available(connection, projects, artifacts):
            continue
        source_result = project_results.get(source_project_id, "NOT_RUN")
        output_id = str(getattr(connection, "source_public_output_id", "") or "")
        blockers.append(
            f"public output {output_id!r} from source project "
            f"{source_project_id!r} is unavailable (source result: {source_result})"
        )
    return blockers


def _demo_overrides(
    original: Mapping[str, Any],
    *,
    model: str,
    regenerate_narrative: bool,
) -> dict[str, Any]:
    config = copy.deepcopy(dict(original))
    assistance = dict(config.get("ai_assistance") or {})
    assistance.update(
        {
            "mode": "ai_required",
            "allow_runtime_ai": True,
            "context_scope": "profile",
            "last_source": "none",
            "last_provider": "",
            "last_model": "",
            "last_error": "",
        }
    )
    config.update(
        {
            "ai_assistance": assistance,
            "use_ai": True,
            "generate_narrative_on_run": True,
            "narrative_source": "ai",
            "narrative_provider": "openai",
            "narrative_model": model,
            "narrative_error": "",
            "generate_pdf": True,
        }
    )
    if regenerate_narrative:
        for field in AI_FILLABLE_SCALAR_FIELDS:
            config[field] = ""
        for field in AI_FILLABLE_LIST_FIELDS:
            config[field] = []
    return config


def _latest_report_artifact(
    artifacts: ArtifactRepository,
    project_id: str,
    instance_id: str,
    definition: Any,
) -> Any | None:
    for port in definition.output_ports:
        if port.artifact_type == "report":
            artifact = artifacts.latest_for_port(project_id, instance_id, port.name)
            if artifact is not None:
                return artifact
    return None


def _report_manifest_pdf_error(html_path: Path) -> str:
    for name in ("manifest.json", "report_manifest.json"):
        manifest_path = html_path.parent / name
        if not manifest_path.is_file():
            continue
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        final_export = payload.get("final_export") or {}
        pdf = final_export.get("pdf") or {}
        detail = pdf.get("error") or final_export.get("error")
        if detail:
            return str(detail)
    return ""


def _update_report_manifest_after_retry(html_path: Path, result: Any) -> None:
    for name in ("manifest.json", "report_manifest.json"):
        manifest_path = html_path.parent / name
        if not manifest_path.is_file():
            continue
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        artifact_map = dict(payload.get("artifacts") or {})
        artifact_map["html"] = html_path.name
        artifact_map["pdf"] = Path(str(result.path)).name if result.path else None
        payload["artifacts"] = artifact_map
        payload["final_export"] = {
            "source_html_sha256": getattr(result, "source_html_sha256", ""),
            "parity_status": getattr(result, "parity_status", ""),
            "parity_details": getattr(result, "parity_details", {}),
            "pdf": result.as_dict(),
        }
        manifest_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        return


def _verify_generated_report(
    codec: ArtifactCodec,
    artifact: Any,
    *,
    provider: str,
    model: str,
) -> dict[str, Any]:
    value = codec.load(artifact)
    payload = value.data if isinstance(value.data, Mapping) else {}
    html_path_raw = payload.get("html_path") or artifact.metadata.get("html_path")
    if not html_path_raw:
        raise RuntimeError("Generated report artifact has no html_path.")
    html_path = Path(str(html_path_raw))
    if not html_path.is_absolute():
        html_path = Path(artifact.path).resolve().parent / html_path
    html_path = html_path.resolve()
    if not html_path.is_file():
        raise RuntimeError(f"Generated final HTML is missing: {html_path}")
    source = html_path.read_text(encoding="utf-8", errors="replace")
    if (
        'id="ankieterm-ai-disclosure"' not in source
        and "id='ankieterm-ai-disclosure'" not in source
    ):
        raise RuntimeError("Generated report has no AI disclosure section.")
    folded = source.casefold()
    if not any(marker in folded for marker in ("zewnętrzne ai", "external ai")):
        raise RuntimeError("AI disclosure does not confirm external AI use.")
    if model and model.casefold() not in folded:
        raise RuntimeError(f"AI disclosure does not contain model {model!r}.")

    formats = payload.get("formats") if isinstance(payload.get("formats"), Mapping) else {}
    pdf_raw = formats.get("pdf") or artifact.metadata.get("pdf")
    pdf_path = Path(str(pdf_raw)).resolve() if pdf_raw else html_path.with_suffix(".pdf")
    pdf_retry = False
    pdf_retry_renderer = ""
    if not pdf_path.is_file() or pdf_path.stat().st_size < 1024:
        previous_error = _report_manifest_pdf_error(html_path)
        retry = render_final_html_pdf(
            html_path,
            timeout_seconds=180,
            require_final_report=True,
        )
        if retry.status != "READY" or not retry.path:
            details = retry.error
            if previous_error:
                details += "\n\nPrevious runtime PDF error:\n" + previous_error
            raise RuntimeError(
                "Generated final PDF was missing and the forced refresh failed "
                f"for {html_path}: {details}"
            )
        pdf_path = Path(str(retry.path)).resolve()
        if not pdf_path.is_file() or pdf_path.stat().st_size < 1024:
            raise RuntimeError(
                "Forced PDF refresh returned READY but produced no valid file: "
                f"{pdf_path}"
            )
        _update_report_manifest_after_retry(html_path, retry)
        pdf_retry = True
        pdf_retry_renderer = retry.renderer

    quality = artifact.metadata.get("quality_preflight") or {}
    return {
        "html": str(html_path),
        "pdf": str(pdf_path),
        "html_bytes": html_path.stat().st_size,
        "pdf_bytes": pdf_path.stat().st_size,
        "quality_status": quality.get("status"),
        "quality_score": quality.get("score"),
        "provider": provider,
        "model": model,
        "pdf_retry": pdf_retry,
        "pdf_retry_renderer": pdf_retry_renderer,
    }


def _enable_test_collectors(
    project: Any,
    library: LibraryRepository,
) -> dict[str, dict[str, Any]]:
    originals: dict[str, dict[str, Any]] = {}
    for item in _collector_configs(project, library):
        if not item["wait_for_submitted_responses"]:
            continue
        instance = project.instances[item["instance_id"]]
        originals[instance.instance_id] = copy.deepcopy(instance.local_overrides)
        overrides = copy.deepcopy(instance.local_overrides)
        overrides["include_test_responses"] = True
        instance.local_overrides = overrides
    return originals


def _seed_waiting_response(
    *,
    waiting: Any,
    projects: ProjectRepository,
    library: LibraryRepository,
    batch_id: str,
) -> tuple[list[str], tuple[str, str, str]]:
    details = dict(waiting.waiting_details or {})
    if str(details.get("code") or "") != "FORM_RESPONSE_REQUIRED":
        raise RuntimeError(f"Unsupported interactive gate: {details}")
    publication_id = str(details.get("publication_id") or "").strip()
    owner_project_id = str(
        details.get("publication_project_id") or waiting.project_id
    ).strip()
    if not publication_id:
        raise RuntimeError("WAITING form gate has no publication_id.")

    store = FormResponseStore(projects.project_dir(owner_project_id))
    publication_raw = details.get("publication_snapshot")
    publication = dict(publication_raw) if isinstance(publication_raw, Mapping) else {}
    if not publication:
        publication = dict(store.load_publication(publication_id) or {})
    if not publication:
        raise RuntimeError(
            f"Publication {publication_id!r} is unavailable for WAITING execution "
            f"{waiting.execution_id}."
        )

    minimum = max(1, int(details.get("minimum_submitted_responses") or 1))
    eligible = max(0, int(details.get("eligible_submitted_response_count") or 0))
    needed = max(1, minimum - eligible)
    response_ids: list[str] = []
    token_mode = str(publication.get("token_mode") or "optional").casefold()
    consent = bool(
        (publication.get("schema") or {}).get("consent_text")
        or publication.get("consent_text")
    )
    for index in range(needed):
        suffix = uuid4().hex[:10]
        response = store.save(
            publication,
            sample_form_answers(publication),
            respondent_id=f"AI-DEMO-{batch_id[-8:]}-{index + 1}-{suffix}",
            token=(
                f"demo-{batch_id}-{index + 1}-{suffix}"
                if token_mode in {"required", "per_recipient"}
                else None
            ),
            consent=consent,
            is_test=True,
            metadata={
                "source": "ai_demo_batch",
                "import_batch_id": batch_id,
                "waiting_execution_id": waiting.execution_id,
                "collector_instance_id": str(
                    details.get("collector_instance_id")
                    or waiting.waiting_instance_id
                    or ""
                ),
            },
        )
        response_ids.append(response.response_id)

    publisher_instance_id = str(
        publication.get("publisher_instance_id")
        or details.get("publisher_instance_id")
        or ""
    )
    if publisher_instance_id:
        mark_response_pipeline_stale(
            projects,
            library,
            owner_project_id,
            publisher_instance_id,
        )
    return response_ids, (owner_project_id, publication_id, batch_id)


def _restore_overrides(
    projects: ProjectRepository,
    project_id: str,
    originals: Mapping[str, Mapping[str, Any]],
) -> None:
    if not originals:
        return
    current = projects.get(project_id)
    if current is None:
        return
    changed = False
    for instance_id, overrides in originals.items():
        if instance_id not in current.instances:
            continue
        current.instances[instance_id].local_overrides = copy.deepcopy(dict(overrides))
        changed = True
    if changed:
        projects.save(
            current,
            expected_revision=current.graph_revision,
            increment_revision=False,
        )


def _remove_test_responses(
    projects: ProjectRepository,
    cleanup_records: Iterable[tuple[str, str, str]],
) -> int:
    removed = 0
    for owner_project_id, publication_id, batch_id in dict.fromkeys(cleanup_records):
        removed += FormResponseStore(
            projects.project_dir(owner_project_id)
        ).delete_test_responses(publication_id, batch_id=batch_id)
    return removed


def _write_summary(output_dir: Path, summary: dict[str, Any]) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "AI_DEMO_REPORTS_SUMMARY.json"
    md_path = output_dir / "AI_DEMO_REPORTS_SUMMARY.md"
    json_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    lines = [
        "# Ankieterm AI demo report batch",
        "",
        f"- Started: `{summary['started_at']}`",
        f"- Provider: `{summary['provider']}`",
        f"- Model: `{summary['model']}`",
        f"- Planned report blocks: **{summary['planned']}**",
        f"- READY: **{summary['ready']}**",
        f"- READY WITH TEST INPUT: **{summary['ready_with_test_input']}**",
        f"- FAILED: **{summary['failed']}**",
        f"- SKIPPED: **{summary['skipped']}**",
        "",
        "| Project | Report | Result | Test inputs | Quality | HTML | PDF | Detail |",
        "|---|---|---:|---:|---:|---|---|---|",
    ]
    for item in summary["items"]:
        quality = item.get("quality_score")
        lines.append(
            "| {project} | {report} | {result} | {test_inputs} | {quality} | "
            "{html} | {pdf} | {detail} |".format(
                project=str(item.get("project_name") or item.get("project_id") or "").replace("|", "\\|"),
                report=str(item.get("report_name") or item.get("report_id") or "").replace("|", "\\|"),
                result=item.get("result", ""),
                test_inputs=item.get("seeded_test_response_count", 0),
                quality="" if quality is None else quality,
                html=str(item.get("html") or "").replace("|", "\\|"),
                pdf=str(item.get("pdf") or "").replace("|", "\\|"),
                detail=str(item.get("detail") or "").replace("|", "\\|").replace("\n", " "),
            )
        )
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, md_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Regenerate runnable Ankieterm report blocks with external AI."
    )
    parser.add_argument("--repo", default=str(REPO_ROOT))
    parser.add_argument("--project-id", action="append", default=[])
    parser.add_argument("--retry-summary", default="")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--regenerate-narrative", action="store_true")
    parser.add_argument("--seed-test-responses", action="store_true")
    parser.add_argument("--keep-test-responses", action="store_true")
    parser.add_argument("--include-interactive", action="store_true")
    parser.add_argument("--persist-ai-policy", action="store_true")
    parser.add_argument("--stop-on-error", action="store_true")
    parser.add_argument("--max-reports", type=int, default=0)
    parser.add_argument("--max-form-gates", type=int, default=8)
    parser.add_argument("--output-dir", default="")
    args = parser.parse_args()

    repo = Path(args.repo).expanduser().resolve()
    if not (repo / "Projects_Graph").is_dir():
        raise SystemExit(f"Projects_Graph is unavailable: {repo}")

    snapshot = provider_snapshot()
    diagnostic = {
        "env_path": str(snapshot.env_path),
        "provider": snapshot.provider,
        "model": snapshot.model,
        "key_present": snapshot.openai_key_present,
        "key_source": snapshot.openai_key_source,
        "enabled": snapshot.enabled,
        "validation_detail": snapshot.validation_detail,
    }
    print(json.dumps(diagnostic, ensure_ascii=False, indent=2))
    if snapshot.provider != "openai" or not snapshot.enabled:
        raise SystemExit(
            "A usable OpenAI configuration was not found in the application .env: "
            + (snapshot.validation_detail or "provider/model/key is unavailable")
        )

    paths = PlatformPaths(repo)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    artifacts = ArtifactRepository(projects)
    executions = ExecutionRepository(projects)
    runtime = ProjectRuntime(library, projects, artifacts, executions)
    codec = ArtifactCodec(artifacts)

    all_projects = projects.list_projects()
    project_map = {project.project_id: project for project in all_projects}
    selected = set(args.project_id)
    if args.retry_summary:
        selected.update(_retry_project_ids(args.retry_summary))
    if selected:
        selected = _expand_with_dependencies(selected, project_map)
    else:
        selected = set(project_map)

    order = _project_order(all_projects, selected)
    plan: list[dict[str, Any]] = []
    for project_id in order:
        project = project_map[project_id]
        reason = _potential_interactive_reason(project, library)
        for report_id, definition in _report_instances(project, library):
            plan.append(
                {
                    "project_id": project.project_id,
                    "project_name": project.name,
                    "report_id": report_id,
                    "report_name": project.instances[report_id].name,
                    "definition_id": definition.definition_id,
                    "interactive_reason": reason,
                    "dependencies": sorted(_project_dependencies(project)),
                }
            )
    if args.max_reports > 0:
        plan = plan[: args.max_reports]

    print(f"Planned external-AI report runs: {len(plan)}")
    for item in plan:
        hint = f" POTENTIAL WAIT: {item['interactive_reason']}" if item["interactive_reason"] else ""
        print(f"- {item['project_id']} / {item['report_id']}{hint}")
    if not args.execute:
        print("Dry run only. Re-run with --execute to make external AI requests.")
        return 0

    started = dt.datetime.now(dt.UTC).isoformat()
    output_dir = (
        Path(args.output_dir).expanduser().resolve()
        if args.output_dir
        else repo.parent / f"_ANKIETERM_AI_DEMO_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"
    )
    items: list[dict[str, Any]] = []
    project_results: dict[str, str] = {}

    for planned in plan:
        result = dict(planned)
        project = projects.get(planned["project_id"])
        if project is None or planned["report_id"] not in project.instances:
            result.update(result="FAILED", detail="Project/report instance disappeared.")
            items.append(result)
            project_results[planned["project_id"]] = "FAILED"
            if args.stop_on_error:
                break
            continue

        blockers = _dependency_blockers(project, projects, artifacts, project_results)
        if blockers:
            result.update(
                result="SKIPPED_DEPENDENCY",
                detail="; ".join(blockers),
            )
            items.append(result)
            project_results[planned["project_id"]] = "SKIPPED_DEPENDENCY"
            print(
                f"{result['result']:24} {planned['project_id']} / "
                f"{planned['report_id']} {result['detail']}"
            )
            continue

        instance = project.instances[planned["report_id"]]
        definition = _definition(library, instance)
        if definition is None:
            result.update(result="FAILED", detail="Report definition is unavailable.")
            items.append(result)
            project_results[planned["project_id"]] = "FAILED"
            if args.stop_on_error:
                break
            continue

        originals: dict[str, dict[str, Any]] = {
            instance.instance_id: copy.deepcopy(instance.local_overrides)
        }
        collector_originals: dict[str, dict[str, Any]] = {}
        cleanup_records: list[tuple[str, str, str]] = []
        seeded_response_count = 0
        batch_id = f"ai_demo_{uuid4().hex[:16]}"
        try:
            instance.local_overrides = _demo_overrides(
                instance.local_overrides,
                model=snapshot.model,
                regenerate_narrative=args.regenerate_narrative,
            )
            if args.seed_test_responses:
                collector_originals = _enable_test_collectors(project, library)
                originals.update(collector_originals)
            instance.status = RuntimeStatus.STALE
            project.status = RuntimeStatus.STALE
            projects.save(
                project,
                expected_revision=project.graph_revision,
                increment_revision=False,
            )

            execution = runtime.run(
                project.project_id,
                mode=ExecutionMode.SINGLE_NODE,
                from_instance_id=instance.instance_id,
                stop_on_error=True,
            )
            form_gate_count = 0
            while execution.status == RuntimeStatus.WAITING:
                details = dict(execution.waiting_details or {})
                if str(details.get("code") or "") != "FORM_RESPONSE_REQUIRED":
                    raise RuntimeError(
                        "Execution reached an unsupported interactive gate: "
                        + json.dumps(details, ensure_ascii=False, default=str)
                    )
                if not args.seed_test_responses:
                    result.update(
                        result="SKIPPED_INTERACTIVE",
                        detail=(
                            str(execution.error or "")
                            or str(details.get("message") or "")
                            or "A real form submission is required."
                        ),
                        waiting_execution_id=execution.execution_id,
                        publication_id=details.get("publication_id"),
                        collector_instance_id=(
                            details.get("collector_instance_id")
                            or execution.waiting_instance_id
                        ),
                    )
                    break
                form_gate_count += 1
                if form_gate_count > max(1, args.max_form_gates):
                    raise RuntimeError(
                        f"More than {args.max_form_gates} form gates were encountered."
                    )
                response_ids, cleanup_record = _seed_waiting_response(
                    waiting=execution,
                    projects=projects,
                    library=library,
                    batch_id=batch_id,
                )
                cleanup_records.append(cleanup_record)
                seeded_response_count += len(response_ids)
                execution = runtime.resume_waiting(
                    project.project_id,
                    execution_id=execution.execution_id,
                    submitted_response_id=response_ids[-1],
                    stop_on_error=True,
                )

            if result.get("result") == "SKIPPED_INTERACTIVE":
                pass
            else:
                step = execution.steps.get(instance.instance_id)
                if (
                    execution.status != RuntimeStatus.READY
                    or step is None
                    or step.status != RuntimeStatus.READY
                ):
                    raise RuntimeError(
                        step.error
                        if step is not None and step.error
                        else execution.error
                        or f"execution ended as {execution.status}"
                    )
                artifact = _latest_report_artifact(
                    artifacts,
                    project.project_id,
                    instance.instance_id,
                    definition,
                )
                if artifact is None:
                    raise RuntimeError("No final report artifact was published.")
                evidence = _verify_generated_report(
                    codec,
                    artifact,
                    provider=snapshot.provider,
                    model=snapshot.model,
                )
                result.update(
                    result=(
                        "READY_WITH_TEST_INPUT"
                        if seeded_response_count
                        else "READY"
                    ),
                    execution_id=execution.execution_id,
                    artifact_id=artifact.artifact_id,
                    seeded_test_response_count=seeded_response_count,
                    test_response_batch_id=(batch_id if seeded_response_count else ""),
                    **evidence,
                )
        except Exception as exc:
            result.update(result="FAILED", detail=f"{exc.__class__.__name__}: {exc}")
        finally:
            restore_map = (
                collector_originals
                if args.persist_ai_policy
                else originals
            )
            _restore_overrides(
                projects,
                planned["project_id"],
                restore_map,
            )
            if cleanup_records and not args.keep_test_responses:
                try:
                    result["removed_test_response_count"] = _remove_test_responses(
                        projects,
                        cleanup_records,
                    )
                except Exception as cleanup_exc:
                    result["cleanup_warning"] = (
                        f"{cleanup_exc.__class__.__name__}: {cleanup_exc}"
                    )

        items.append(result)
        project_results[planned["project_id"]] = str(result["result"])
        print(
            f"{result['result']:24} {planned['project_id']} / "
            f"{planned['report_id']} {result.get('detail', '')}"
        )
        if result["result"] == "FAILED" and args.stop_on_error:
            break

    summary = {
        "started_at": started,
        "finished_at": dt.datetime.now(dt.UTC).isoformat(),
        "repo": str(repo),
        "provider": snapshot.provider,
        "model": snapshot.model,
        "key_source": snapshot.openai_key_source,
        "seed_test_responses": args.seed_test_responses,
        "keep_test_responses": args.keep_test_responses,
        "retry_summary": str(args.retry_summary or ""),
        "planned": len(plan),
        "ready": sum(item.get("result") in READY_RESULTS for item in items),
        "ready_with_test_input": sum(
            item.get("result") == "READY_WITH_TEST_INPUT" for item in items
        ),
        "failed": sum(item.get("result") == "FAILED" for item in items),
        "skipped": sum(item.get("result") in SKIPPED_RESULTS for item in items),
        "items": items,
    }
    json_path, md_path = _write_summary(output_dir, summary)
    print(
        json.dumps(
            {
                key: summary[key]
                for key in (
                    "planned",
                    "ready",
                    "ready_with_test_input",
                    "failed",
                    "skipped",
                )
            },
            indent=2,
        )
    )
    print(f"Summary JSON: {json_path}")
    print(f"Summary Markdown: {md_path}")
    return 1 if summary["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
