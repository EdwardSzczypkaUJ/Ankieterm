from __future__ import annotations

import hashlib
import json
from pathlib import Path

from core.system_integrity import audit_original_ui

ROOT = Path(__file__).resolve().parents[1]


def test_current_original_ui_fingerprinted_approvals_are_exact() -> None:
    result = audit_original_ui(ROOT)
    assert result["status"] == "PASS", [item for item in result["items"] if item["status"] in {"UNEXPECTED_CHANGE", "MISSING"}]
    payload = json.loads((ROOT / "config/original_ui_exceptions.json").read_text(encoding="utf-8"))
    structured = {path: value for path, value in dict(payload.get("approved") or {}).items() if isinstance(value, dict) and value.get("sha256")}
    assert {"themes/colors.csv", "ui/panels/custom_control_panel.py", "ui/panels/001/analysis_step_panel.py"}.issubset(structured)
    manifest = json.loads((ROOT / "config/original_ui_manifest.json").read_text(encoding="utf-8"))
    wizard = "ui/panels/wizard_workbench_panel.py"
    wizard_actual = hashlib.sha256((ROOT / wizard).read_bytes()).hexdigest()
    wizard_baseline = str(manifest["files"][wizard]).lower()
    if wizard_actual != wizard_baseline:
        assert wizard in structured
        assert str(structured[wizard]["sha256"]).lower() == wizard_actual
    for relative, approval in structured.items():
        assert hashlib.sha256((ROOT / relative).read_bytes()).hexdigest() == str(approval["sha256"]).lower()


def test_fingerprinted_original_ui_approval_becomes_stale_after_mutation(tmp_path: Path) -> None:
    relative = "ui/example.py"
    target = tmp_path / relative
    target.parent.mkdir(parents=True)
    target.write_text("approved current content\n", encoding="utf-8")
    actual = hashlib.sha256(target.read_bytes()).hexdigest()
    (tmp_path / "config").mkdir(parents=True)
    (tmp_path / "config/original_ui_manifest.json").write_text(json.dumps({"algorithm": "sha256", "source": "test", "files": {relative: "0" * 64}}), encoding="utf-8")
    (tmp_path / "config/original_ui_exceptions.json").write_text(json.dumps({"approved": {relative: {"reason": "test approval", "sha256": actual}}}), encoding="utf-8")
    assert audit_original_ui(tmp_path)["status"] == "PASS"
    target.write_text("mutated after approval\n", encoding="utf-8")
    result = audit_original_ui(tmp_path)
    assert result["status"] == "FAIL"
    assert next(item for item in result["items"] if item["path"] == relative)["status"] == "UNEXPECTED_CHANGE"
