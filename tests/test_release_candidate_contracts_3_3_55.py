from __future__ import annotations

import hashlib
import json
from pathlib import Path

from ankieterm_blocks.executors import _report_format_paths

ROOT = Path(__file__).resolve().parents[1]


def test_report_formats_are_flat_path_values() -> None:
    result = _report_format_paths(
        {
            "formats": {
                "html": "report.html",
                "pdf": "report.pdf",
                "nested": {"not": "a path"},
                "empty": None,
            },
            "bundle": "report.zip",
            "configuration": "report_configuration.json",
            "metadata": {"ignored": True},
        }
    )
    assert result == {
        "html": "report.html",
        "pdf": "report.pdf",
        "bundle": "report.zip",
        "configuration": "report_configuration.json",
    }
    assert all(isinstance(value, str) for value in result.values())


def test_column_mapping_keeps_required_input_and_manual_configuration_mode() -> None:
    source = (ROOT / "ankieterm_blocks/friendly_editors.py").read_text(encoding="utf-8")
    block = source.split("class ColumnMappingBlockEditor", 1)[1].split(
        '@register_block_editor("value_mapping")', 1
    )[0]
    assert "minimum_datasets = 1" in block
    assert "def render_without_inputs" in block
    assert "_column_mapping_editor(context.config, context.key_prefix, None)" in block


def test_reviewed_original_ui_entries_are_exact_fingerprints() -> None:
    registry = json.loads(
        (ROOT / "config/original_ui_exceptions.json").read_text(encoding="utf-8")
    )
    reviewed = [
        "themes/colors.csv",
        "ui/panels/custom_control_panel.py",
        "ui/panels/001/analysis_step_panel.py",
    ]
    manifest = json.loads(
        (ROOT / "config/original_ui_manifest.json").read_text(encoding="utf-8")
    )
    wizard = "ui/panels/wizard_workbench_panel.py"
    wizard_actual = hashlib.sha256((ROOT / wizard).read_bytes()).hexdigest()
    if wizard_actual != str(manifest["files"][wizard]).lower():
        reviewed.append(wizard)
    for relative in reviewed:
        approval = registry["approved"][relative]
        assert isinstance(approval, dict)
        assert len(str(approval.get("sha256") or "")) == 64
        assert str(approval["sha256"]).lower() == hashlib.sha256(
            (ROOT / relative).read_bytes()
        ).hexdigest()
