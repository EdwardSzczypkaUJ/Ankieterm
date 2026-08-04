#!/usr/bin/env python3
"""Run the current Ankieterm Block Platform release regression.

The release gate deliberately tests the new platform rather than the removed
pre-block panel wrappers.  It has two modes:

* default: complete release gate, including Streamlit AppTest checks;
* ``--core-only``: dependency-light contracts, runtime, reports and examples.

Counts are observed from pytest output.  A release is not declared successful
because it matches a hard-coded historical count; every selected batch must
finish with return code zero.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Imported after repository-root injection so the script works from any cwd.
from core.version import APP_VERSION  # noqa: E402

VERSION = str(APP_VERSION)
VERSION_TOKEN = VERSION.replace(".", "_")
SUITE_NAME = f"Ankieterm Block Platform {VERSION} release regression"

CORE_BATCHES: list[list[str]] = [
    [
        "tests/test_ai_filter_schema_and_recovery.py",
        "tests/test_block_platform_catalog_3_3_1.py",
        "tests/test_block_platform_hotfix_3_2_1.py",
        "tests/test_block_platform_hotfix_3_2_3.py",
        "tests/test_block_platform_v3.py",
        "tests/test_bootstrap_contract.py",
        "tests/test_chart_axis_titles.py",
        "tests/test_data_modeler.py",
        "tests/test_data_modeler_registry.py",
        "tests/test_declarative_catalog_and_input_navigation_3_3_1.py",
        "tests/test_graph_node_metrics_hotfix_3_3_7.py",
        "tests/test_i18n_inventory_3_3_54.py",
        "tests/test_package_accounting_3_3_54.py",
        "tests/test_ai_live_examples_3_3_54.py",
    ],
    [
        "tests/test_documentation_2620.py",
        "tests/test_i18n_autofill_policy.py",
        "tests/test_i18n_autofill_runtime.py",
        "tests/test_mapping_runtime.py",
        "tests/test_native_block_editors_3_3_0.py",
        "tests/test_native_editor_architecture_3_3.py",
        "tests/test_potential_inputs_3_3_2.py",
        "tests/test_project_authorship.py",
        "tests/test_project_graph_run_hotfix_3_2_2.py",
        "tests/test_project_sidebar_menu_3_3_6.py",
        "tests/test_published_form_runtime_3_3_8.py",
    ],
    [
        "tests/test_project_workspace_integration.py",
        "tests/test_project_workspace_management_3_3_5.py",
        "tests/test_dependency_aware_execution_3_3_9.py",
        "tests/test_interactive_form_gate_and_attention_3_3_13.py",
        "tests/test_interactive_form_continuation_3_3_12.py",
    ],
    [
        # Response continuation tests create and execute several complete
        # projects.  Keep them in their own process so Plotly/pandas objects
        # are released before the next UI/runtime batch starts.
        "tests/test_form_submission_resume_3_3_15.py",
        "tests/test_response_database_and_immediate_receipt_3_3_16.py",
        "tests/test_project_structure_editor_3_3_17.py",
        "tests/test_simple_project_tutorial_3_3_54.py",
    ],
    [
        "tests/test_interactive_graph_runtime_3_3_14.py",
        "tests/test_interactive_graph_runtime_hotfix_3_3_14.py",
        "tests/test_ready_catalog_menu_3_3_2.py",
        "tests/test_report_config_visualizations_hotfix_3_3_3.py",
        "tests/test_report_template_designer.py",
    ],
    [
        "tests/test_interactive_reports_and_gallery_3_3_12.py",
        "tests/test_report_themes_and_templates.py",
        "tests/test_restoration_contract.py",
        "tests/test_sample_reports.py",
        "tests/test_survey_export_and_test_data.py",
        "tests/test_user_friendly_block_platform.py",
        "tests/test_user_friendly_project_editor_3_3_18.py",
        "tests/test_project_editor_actions_3_3_19.py",
        "tests/test_direct_edit_and_english_ui_3_3_20.py",
        "tests/test_project_editor_selection_stability_3_3_21.py",
        "tests/test_project_add_remove_3_3_22.py",
        "tests/test_data_model_join_workflow_3_3_23.py",
        "tests/test_consistent_graph_mutations_3_3_24.py",
        "tests/test_csv_header_data_model_3_3_25.py",
        "tests/test_mapping_pipeline_3_3_26.py",
        "tests/test_value_mapping_categorical_3_3_27.py",
        "tests/test_data_transformation_studio_3_3_28.py",
        "tests/test_responsive_editor_layout_3_3_29.py",
        "tests/test_report_input_binding_3_3_29.py",
        "tests/test_connection_editor_and_report_type_3_3_29.py",
        "tests/test_guided_report_builder_3_3_30.py",
        "tests/test_guided_report_setup_3_3_30.py",
        "tests/test_semantic_chart_legends_3_3_31.py",
        "tests/test_input_output_connection_editor_3_3_32.py",
        "tests/test_chart_artifact_readability_3_3_33.py",
        "tests/test_ai_disclosure_and_report_graph_3_3_34.py",
        "tests/test_graph_layout_overlap_repair_3_3_35.py",
        "tests/test_grouping_studio_and_ai_compat_3_3_36.py",
        "tests/test_grouping_ai_and_graph_persistence_3_3_36.py",
        "tests/test_project_publication_and_revisions_3_3_37.py",
        "tests/test_runtime_artifact_persistence_3_3_38.py",
        "tests/test_explicit_ai_control_3_3_39.py",
        "tests/test_debug_control_3_3_40.py",
        "tests/test_ai_advice_application_everywhere_3_3_41.py",
        "tests/test_ai_friendly_review_and_permission_resilience_3_3_42.py",
        "tests/test_exact_block_removal_3_3_43.py",
        "tests/test_ai_editor_state_and_trace_resilience_3_3_44.py",
        "tests/test_ai_native_editor_and_trace_resilience_3_3_44.py",
        "tests/test_ai_provider_access_3_3_45.py",
        "tests/test_ai_unicode_transport_3_3_46.py",
        "tests/test_chart_editor_redesign_3_3_46.py",
        "tests/test_lineage_continuation_3_3_47.py",
        "tests/test_transform_ai_canonicalization_3_3_48.py",
        "tests/test_ai_grouping_chart_regressions_3_3_49.py",
        "tests/test_shared_dataset_context_3_3_50.py",
        "tests/test_report_shared_context_and_design_3_3_50.py",
        "tests/test_system_integrity_admin_3_3_54.py",
        "tests/test_local_integrity_verification_3_3_54.py",
    ],
]

# The long-lived reporting/editor regression batch is intentionally split into
# three interpreter processes.  This keeps Plotly/pandas/ThreadPoolExecutor
# resources bounded and makes the release gate reliable on Windows and small CI
# runners instead of allowing one very large process to appear stalled.
_large_final_batch = CORE_BATCHES.pop()
CORE_BATCHES.extend(
    [
        _large_final_batch[:15],
        _large_final_batch[15:27],
        _large_final_batch[27:],
    ]
)

UI_BATCHES: list[list[str]] = [
    [
        "tests/test_about_version.py",
        "tests/test_events_status_integration.py",
        "tests/test_filter_system.py",
        "tests/test_i18n_ui_coverage.py",
        "tests/test_menu_selection_stability.py",
        "tests/test_shared_values_labels.py",
        "tests/test_status_details.py",
        "tests/test_widget_initial_mount_stability.py",
    ],
]

HISTORICAL_UI_TESTS_NOT_IN_RELEASE_GATE = [
    "tests/test_source_management.py",
    "tests/test_studio_pipeline.py",
    "tests/test_survey_designer.py",
    "tests/test_survey_export_testdata_ui.py",
    "tests/test_survey_response_data_modeler.py",
    "tests/test_survey_tabular_contract.py",
    "tests/test_ui_runtime_hotfixes.py",
]


def _sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _environment() -> dict[str, str]:
    env = dict(os.environ)
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + existing_pythonpath if existing_pythonpath else "")
    env.update(
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
        NUMEXPR_NUM_THREADS="1",
        # Third-party pytest plugins installed in the build image can keep
        # background threads alive after the tests have completed.  The release
        # gate uses only pytest's built-in functionality, so disable ambient
        # plugin autoloading for deterministic process shutdown.
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
    )
    return env


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _summary_count(output: str, label: str) -> int:
    match = re.search(rf"(\d+)\s+{re.escape(label)}\b", output)
    return int(match.group(1)) if match else 0


def _run_batch(index: int, files: list[str], timeout: int, *, scope: str) -> dict[str, Any]:
    """Run one release batch in one isolated interpreter.

    Earlier revisions launched one interpreter per test module.  On some
    Windows/CI environments a wrapper process could remain alive after the
    individual module had already finished, leaving the release command stuck
    despite a complete pytest log.  A batch is already the intended isolation
    unit (multiple native/core processes), so execute all modules from the batch in
    one child and terminate that child explicitly through ``os._exit``.
    """

    runner_code = (
        "import os, pytest, sys; "
        "code = pytest.main(sys.argv[1:]); "
        "sys.stdout.flush(); sys.stderr.flush(); "
        "os._exit(int(code))"
    )
    log_dir = ROOT / "validation" / f"test_batches_{VERSION_TOKEN}"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"{scope}_batch_{index}.log"
    started = time.monotonic()

    pytest_command = [
        sys.executable,
        "-c",
        runner_code,
        "-q",
        "--disable-warnings",
        *files,
    ]
    use_timeout_command = os.name != "nt" and shutil.which("timeout") is not None
    command = (
        ["timeout", "--signal=TERM", "--kill-after=5s", f"{max(1, timeout)}s", *pytest_command]
        if use_timeout_command
        else pytest_command
    )
    fd, temp_name = tempfile.mkstemp(prefix=f"ankieterm-batch-{index}-", suffix=".log")
    os.close(fd)
    temp_path = Path(temp_name)
    timed_out = False
    try:
        with temp_path.open("w", encoding="utf-8") as captured:
            completed = subprocess.run(
                command,
                cwd=ROOT,
                env=_environment(),
                text=True,
                stdout=captured,
                stderr=subprocess.STDOUT,
                check=False,
                timeout=None if use_timeout_command else max(1, timeout),
            )
        returncode = int(completed.returncode)
        timed_out = returncode in {124, 137}
        output = temp_path.read_text(encoding="utf-8", errors="replace")
        if timed_out:
            output += f"\nERROR: test batch exceeded {timeout} seconds and was terminated.\n"
    except subprocess.TimeoutExpired:
        timed_out = True
        returncode = 124
        output = temp_path.read_text(encoding="utf-8", errors="replace")
        output += f"\nERROR: test batch exceeded {timeout} seconds and was terminated.\n"
    finally:
        temp_path.unlink(missing_ok=True)

    passed = _summary_count(output, "passed")
    skipped = _summary_count(output, "skipped")
    failed = _summary_count(output, "failed")
    errors = _summary_count(output, "error") + _summary_count(output, "errors")
    accepted_returncode = returncode == 0 or (
        returncode == 5 and skipped > 0 and failed == 0 and errors == 0
    )
    log_path.write_text(output, encoding="utf-8")
    result = {
        "scope": scope,
        "batch": index,
        "files": files,
        "file_results": [
            {
                "file": "<isolated batch>",
                "modules": files,
                "returncode": returncode,
                "accepted": accepted_returncode,
                "passed": passed,
                "skipped": skipped,
                "failed": failed,
                "errors": errors,
                "duration_seconds": round(time.monotonic() - started, 3),
                "timed_out": timed_out,
                "tail": "\n".join(output.strip().splitlines()[-12:]),
            }
        ],
        "returncode": 0 if accepted_returncode else (returncode or 1),
        "passed": passed,
        "skipped": skipped,
        "failed": failed,
        "errors": errors,
        "duration_seconds": round(time.monotonic() - started, 3),
        "timed_out": timed_out,
        "log": str(log_path.relative_to(ROOT)),
        "log_sha256": _sha256(log_path),
        "tail": "\n".join(output.strip().splitlines()[-12:]),
    }
    _write_json(log_dir / f"{scope}_batch_{index}.json", result)
    return result

def _combine(batches: list[dict[str, Any]], *, scope: str, expected_batches: int) -> dict[str, Any]:
    complete = len(batches) == expected_batches
    returncodes_ok = complete and all(int(item.get("returncode") or 0) == 0 for item in batches)
    payload: dict[str, Any] = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "suite": SUITE_NAME,
        "scope": scope,
        "execution_model": f"{expected_batches} isolated pytest process(es); no historical pre-block wrapper tests",
        "expected_batches": expected_batches,
        "executed_batches": len(batches),
        "batches": sorted(batches, key=lambda item: int(item.get("batch") or 0)),
        "total_passed": sum(int(item.get("passed") or 0) for item in batches),
        "total_skipped": sum(int(item.get("skipped") or 0) for item in batches),
        "historical_ui_tests_not_in_release_gate": HISTORICAL_UI_TESTS_NOT_IN_RELEASE_GATE,
        "status": "PASS" if returncodes_ok else "FAIL",
    }
    if not complete:
        payload["incomplete"] = {"expected_batches": expected_batches, "executed_batches": len(batches)}
    return payload


def _selected_batches(core_only: bool) -> tuple[str, list[list[str]]]:
    if core_only:
        return "core", CORE_BATCHES
    return "full", [*CORE_BATCHES, *UI_BATCHES]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        default=str(ROOT / "validation" / f"block_platform_{VERSION_TOKEN}_test_results.json"),
        help="Combined JSON evidence file",
    )
    parser.add_argument("--timeout", type=int, default=300, help="Maximum seconds for one batch")
    parser.add_argument("--core-only", action="store_true", help="Run the dependency-light native/core release gate")
    parser.add_argument("--batch", type=int, help="Run only one isolated batch from the selected scope")
    parser.add_argument(
        "--combine-existing",
        action="store_true",
        help=f"Combine validation/test_batches_{VERSION_TOKEN}/<scope>_batch_*.json without rerunning pytest",
    )
    args = parser.parse_args()
    scope, batches = _selected_batches(bool(args.core_only))
    output = Path(args.output).expanduser().resolve()

    if not args.core_only and importlib.util.find_spec("streamlit") is None:
        result = {
            "suite": SUITE_NAME,
            "scope": scope,
            "status": "DEPENDENCY_MISSING",
            "missing": ["streamlit"],
            "message": "Install requirements.txt or run with --core-only.",
        }
        _write_json(output, result)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 3

    if args.batch is not None:
        if args.batch < 1 or args.batch > len(batches):
            raise SystemExit(f"--batch must be between 1 and {len(batches)} for scope {scope}")
        item = _run_batch(args.batch, batches[args.batch - 1], max(1, int(args.timeout)), scope=scope)
        print(json.dumps(item, ensure_ascii=False, indent=2))
        return 0 if int(item["returncode"]) == 0 else 1

    if args.combine_existing:
        evidence: list[dict[str, Any]] = []
        for index in range(1, len(batches) + 1):
            path = ROOT / "validation" / f"test_batches_{VERSION_TOKEN}" / f"{scope}_batch_{index}.json"
            if not path.is_file():
                raise SystemExit(f"Missing batch evidence: {path}")
            evidence.append(json.loads(path.read_text(encoding="utf-8")))
        result = _combine(evidence, scope=scope, expected_batches=len(batches))
        _write_json(output, result)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["status"] == "PASS" else 1

    evidence = []
    for index, files in enumerate(batches, start=1):
        item = _run_batch(index, files, max(1, int(args.timeout)), scope=scope)
        evidence.append(item)
        partial = _combine(evidence, scope=scope, expected_batches=len(batches))
        _write_json(output, partial)
        if int(item["returncode"]) != 0:
            break
    result = _combine(evidence, scope=scope, expected_batches=len(batches))
    _write_json(output, result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
