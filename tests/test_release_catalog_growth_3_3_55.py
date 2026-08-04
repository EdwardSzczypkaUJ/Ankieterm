from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

from ankieterm_blocks.catalog import load_catalog

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_CLIENT_MATCHING_FIXTURE_SHA256 = (
    "12e870d90af70877fd791845d8b31dfd61d4286a6df6f39d1487065229c50d9e"
)


def _load_verifier():
    path = ROOT / "scripts" / "verify_block_platform_v3.py"
    spec = importlib.util.spec_from_file_location("ankieterm_catalog_release_verifier", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_declarative_catalog_and_workspace_cover_filter_tree_project() -> None:
    verifier = _load_verifier()
    catalog = load_catalog(app_root=ROOT)
    project_ids = {project.project_id for project in catalog.projects}
    declared_project_ids = set(catalog.project_aliases.values())
    runtime_project_ids = {
        catalog.project_aliases[alias]
        for alias in verifier.RUNTIME_SAMPLE_ALIASES
    }

    assert catalog.project_aliases["filter_tree"] == "project_filter_tree_analysis"
    assert len(catalog.definitions) == 46
    assert len(project_ids) == 7
    assert project_ids == declared_project_ids == runtime_project_ids

    workspace = verifier._project_workspace_checks()
    assert workspace["lifecycle"]["expected_project_count"] == 7
    assert workspace["lifecycle"]["initial_count"] == 7
    assert workspace["lifecycle"]["final_count"] == 10
    assert workspace["verified"] is True


def test_client_matching_jsonl_fixture_is_complete_and_deterministic() -> None:
    path = (
        ROOT
        / "examples"
        / "block_platform"
        / "test_responses"
        / "client_matching_test_profiles_10.jsonl"
    )
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    rows = [json.loads(line) for line in lines]

    assert len(rows) == 10
    assert rows[0]["__token"] == "profile-test-001"
    assert rows[-1]["__token"] == "profile-test-010"
    assert all(row["__consent"] == "false" for row in rows)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == EXPECTED_CLIENT_MATCHING_FIXTURE_SHA256


def test_rich_report_graph_contract_is_locale_neutral() -> None:
    verifier = _load_verifier()
    graph_section = """
<section id="ankieterm-project-graph">
  <p>Layout source: saved_project_view · graph revision 2</p>
  <div class="project-graph-svg"><svg></svg></div>
  <table class="raw-table"><tbody></tbody></table>
  <table class="raw-table"><tbody></tbody></table>
</section>
"""
    polish_report = f"<html><h2>Graf projektu i pochodzenie danych</h2>{graph_section}</html>"

    assert verifier._has_rich_project_graph_section(polish_report) is True
    assert verifier._has_rich_project_graph_section("<html>Project graph</html>") is False
