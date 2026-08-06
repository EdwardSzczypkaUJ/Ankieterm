from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "generate_all_projectgraph_reports_3_3_56.py"


def _module():
    spec = importlib.util.spec_from_file_location(
        "ankieterm_all_projectgraph_reports_3_3_56",
        SCRIPT,
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_release_gallery_targets_all_eleven_workspace_report_projects() -> None:
    module = _module()
    canonical = {
        "project_ankieter_full",
        "project_client_matching_manual_welcome_v2",
        "project_client_matching_welcome_v2",
        "project_clustering_similarity",
        "project_filter_tree_analysis",
        "project_pycaret_lesson",
        "project_responses_crm",
    }
    ai_live = {
        "project_ai_customer_matching_no_form",
        "project_ai_customer_segmentation",
        "project_ai_data_quality_audit",
        "project_ai_operational_kpi",
    }

    assert set(module.CANONICAL_CATALOG_PROJECT_IDS) == canonical
    assert set(module.AI_LIVE_PROJECT_IDS) == ai_live
    assert canonical.isdisjoint(ai_live)
    assert set(module.EXPECTED_PROJECT_IDS) == canonical | ai_live
    assert len(module.EXPECTED_PROJECT_IDS) == 11
    assert module.PROJECT_SCOPE == "all_workspace_report_projects"


def test_dry_run_parser_accepts_all_eleven_projects() -> None:
    module = _module()
    lines = ["Planned external-AI report runs: 11"]
    for project_id in module.EXPECTED_PROJECT_IDS:
        suffix = " POTENTIAL WAIT: form gate" if project_id in {
            "project_ankieter_full",
            "project_client_matching_welcome_v2",
        } else ""
        lines.append(f"- {project_id} / report{suffix}")
    lines.append("Dry run only.")

    assert set(module.parse_dry_run("\n".join(lines))) == set(
        module.EXPECTED_PROJECT_IDS
    )


def test_release_batch_command_uses_real_ai_and_removable_test_responses(
    tmp_path: Path,
) -> None:
    module = _module()
    command = module.build_batch_command(
        tmp_path / "sandbox",
        tmp_path / "summary",
        execute=True,
    )
    assert "--execute" in command
    assert "--regenerate-narrative" in command
    assert "--seed-test-responses" in command
    assert "--include-interactive" in command
    assert "--keep-test-responses" not in command
    assert "--output-dir" in command


def test_release_timestamp_display_removes_iso_separator() -> None:
    module = _module()
    assert module.display_datetime("2026-08-05T07:45:22Z") == (
        "2026-08-05 07:45:22"
    )
    assert module.display_datetime("2026-08-05T09:45:22+02:00") == (
        "2026-08-05 07:45:22"
    )


def test_sandbox_version_patch_is_isolated_and_complete(tmp_path: Path) -> None:
    module = _module()
    (tmp_path / "core").mkdir()
    (tmp_path / "ankieterm_blocks").mkdir()
    (tmp_path / "config").mkdir()
    (tmp_path / "core" / "version.py").write_text(
        'APP_VERSION = "3.3.55"\nAPP_RELEASE_DATE = "2026-08-01"\n',
        encoding="utf-8",
    )
    (tmp_path / "ankieterm_blocks" / "version.py").write_text(
        'BLOCK_PLATFORM_VERSION = "3.3.55"\n'
        'BLOCK_PLATFORM_RELEASE_DATE = "2026-08-01"\n',
        encoding="utf-8",
    )
    (tmp_path / "config" / "app_metadata.json").write_text(
        json.dumps({"version": "3.3.55", "release_date": "2026-08-01"}),
        encoding="utf-8",
    )

    changed = module.patch_sandbox_version(
        tmp_path,
        release_version="3.3.56",
        release_date="2026-08-05",
    )
    assert set(changed) == {
        "core/version.py",
        "ankieterm_blocks/version.py",
        "config/app_metadata.json",
    }
    assert 'APP_VERSION = "3.3.56"' in (
        tmp_path / "core" / "version.py"
    ).read_text(encoding="utf-8")
    assert 'BLOCK_PLATFORM_VERSION = "3.3.56"' in (
        tmp_path / "ankieterm_blocks" / "version.py"
    ).read_text(encoding="utf-8")
    metadata = json.loads(
        (tmp_path / "config" / "app_metadata.json").read_text(
            encoding="utf-8"
        )
    )
    assert metadata == {"version": "3.3.56", "release_date": "2026-08-05"}
