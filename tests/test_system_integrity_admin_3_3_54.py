from __future__ import annotations

import json
import shutil
from pathlib import Path

from ankieterm_blocks.graph import GraphExporter
from ankieterm_blocks.models import BlockInstance, Connection, ProjectGraph
from ankieterm_blocks.report_quality import apply_report_quality_preset, audit_report_quality
from core.i18n_inventory import audit_localization
from core.pkg_inspector import summarize_requirements
from core.system_integrity import audit_documentation, audit_original_ui

ROOT = Path(__file__).resolve().parents[1]


def _copy_original_ui_fixture(target: Path) -> None:
    manifest = json.loads((ROOT / "config" / "original_ui_manifest.json").read_text(encoding="utf-8"))
    for config_name in ("original_ui_manifest.json", "original_ui_exceptions.json"):
        destination = target / "config" / config_name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / "config" / config_name, destination)
    for relative in manifest["files"]:
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, destination)


def _copy_documentation_fixture(target: Path) -> None:
    registry = json.loads((ROOT / "config" / "documentation_registry.json").read_text(encoding="utf-8"))
    required = [item["path"] for item in registry["required"]]
    extras = [
        "config/documentation_registry.json",
        "config/app_metadata.json",
        "config/config.json",
        "pyproject.toml",
        "CITATION.cff",
    ]
    for relative in [*required, *extras]:
        source = ROOT / relative
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)


def test_admin_layout_exposes_integrity_only_to_admin() -> None:
    admin = (ROOT / "config" / "layouts" / "admin.json").read_text(encoding="utf-8")
    customers = "\n".join(
        (ROOT / "config" / "layouts" / name).read_text(encoding="utf-8")
        for name in ("customer.json", "customer_restricted.json")
    )
    assert "SystemIntegrityPanel" in admin
    assert "system-integrity" in admin
    assert "SystemIntegrityPanel" not in customers


def test_original_ui_manifest_passes_and_detects_unapproved_change(tmp_path: Path) -> None:
    current = audit_original_ui(ROOT)
    assert current["status"] == "PASS"
    assert current["summary"]["unexpected_changes"] == 0
    _copy_original_ui_fixture(tmp_path)
    manifest = json.loads((tmp_path / "config" / "original_ui_manifest.json").read_text(encoding="utf-8"))
    approved = json.loads((tmp_path / "config" / "original_ui_exceptions.json").read_text(encoding="utf-8"))["approved"]
    candidate = next(relative for relative in manifest["files"] if relative not in approved)
    with (tmp_path / candidate).open("ab") as handle:
        handle.write(b"\nunapproved mutation\n")
    changed = audit_original_ui(tmp_path)
    assert changed["status"] == "FAIL"
    assert any(item["path"] == candidate and item["status"] == "UNEXPECTED_CHANGE" for item in changed["items"])


def test_documentation_registry_passes_and_detects_stale_required_doc(tmp_path: Path) -> None:
    current = audit_documentation(ROOT)
    assert current["status"] == "PASS", (current.get("warnings"), current.get("errors"), current.get("summary"))
    _copy_documentation_fixture(tmp_path)
    readme = tmp_path / "README.md"
    readme.write_text("Outdated documentation without required architecture terms.", encoding="utf-8")
    result = audit_documentation(tmp_path)
    assert result["status"] == "FAIL"
    item = next(item for item in result["required_items"] if item["path"] == "README.md")
    assert item["status"] == "INVALID"
    assert item["issues"]


def test_report_quality_preset_separates_evidence_categories() -> None:
    preset = apply_report_quality_preset({"report_type": "clustering", "sections": []})
    result = audit_report_quality(preset)
    assert result["status"] == "PASS"
    joined = " ".join(str(item.get("instructions") or "") for item in preset["sections"])
    for phrase in ("FACT", "INTERPRETATION", "RISK", "RECOMMENDATION", "Calinski-Harabasz"):
        assert phrase.casefold() in joined.casefold() or phrase.casefold() in str(preset.get("ai_focus") or "").casefold()


def test_auto_layout_places_nodes_without_overlap_and_respects_layers() -> None:
    instances = {
        key: BlockInstance(instance_id=key, definition_id=f"def-{key}", definition_version=1, name=key)
        for key in ("source-a", "source-b", "join", "report")
    }
    project = ProjectGraph(
        project_id="layout-test",
        name="Layout test",
        instances=instances,
        connections=[
            Connection(source_instance_id="source-a", source_port="dataset", target_instance_id="join", target_port="datasets"),
            Connection(source_instance_id="source-b", source_port="dataset", target_instance_id="join", target_port="datasets"),
            Connection(source_instance_id="join", source_port="dataset", target_instance_id="report", target_port="datasets"),
        ],
    )
    exporter = GraphExporter(None)  # type: ignore[arg-type]
    view = exporter.auto_layout(project)
    positions = list(view.nodes.values())
    for index, left in enumerate(positions):
        for right in positions[index + 1 :]:
            assert not exporter._positions_overlap(left, right)
    assert view.nodes["join"].y > view.nodes["source-a"].y
    assert view.nodes["join"].y > view.nodes["source-b"].y
    assert view.nodes["report"].y > view.nodes["join"].y


def test_localization_and_package_accounting_are_release_gates() -> None:
    localization = audit_localization(ROOT)
    assert localization["status"] == "PASS"
    assert localization["english_missing"] == []
    assert localization["languages"]["polski"]["missing"] == 0
    assert localization["critical"]["status"] == "PASS"

    packages = summarize_requirements(ROOT / "requirements.txt")
    assert packages.accounted_total == len(packages.all)
    assert packages.unaccounted_count == 0
    assert packages.unclassified == []
