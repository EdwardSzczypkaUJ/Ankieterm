from __future__ import annotations

from pathlib import Path
from typing import Any

from scripts import generate_documentation_manifest


def _audit(status: str, *, errors: list[str] | None = None) -> dict[str, Any]:
    return {
        "status": status,
        "required_items": [],
        "catalog_items": [],
        "summary": {
            "required": 0,
            "current": 0,
            "invalid": 0,
            "missing": 0,
            "outdated": 0,
            "historical": 0,
            "unregistered": 0,
        },
        "errors": list(errors or []),
    }


def test_generator_reaudits_after_replacing_stale_manifest(
    tmp_path: Path,
    monkeypatch,
) -> None:
    output = tmp_path / "docs" / "MANIFEST_DOKUMENTACJI.md"
    audits = iter([_audit("FAIL"), _audit("PASS")])
    calls: list[Path] = []

    def fake_audit(root: Path) -> dict[str, Any]:
        calls.append(root)
        return next(audits)

    monkeypatch.setattr(generate_documentation_manifest, "ROOT", tmp_path)
    monkeypatch.setattr(generate_documentation_manifest, "OUTPUT", output)
    monkeypatch.setattr(generate_documentation_manifest, "audit_documentation", fake_audit)

    assert generate_documentation_manifest.main() == 0
    assert calls == [tmp_path, tmp_path]
    assert "**Status walidacji:** PASS" in output.read_text(encoding="utf-8")


def test_generator_reports_final_documentation_errors(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    output = tmp_path / "docs" / "MANIFEST_DOKUMENTACJI.md"
    calls: list[Path] = []

    def fake_audit(root: Path) -> dict[str, Any]:
        calls.append(root)
        return _audit("FAIL", errors=["Missing document: example.md"])

    monkeypatch.setattr(generate_documentation_manifest, "ROOT", tmp_path)
    monkeypatch.setattr(generate_documentation_manifest, "OUTPUT", output)
    monkeypatch.setattr(generate_documentation_manifest, "audit_documentation", fake_audit)

    assert generate_documentation_manifest.main() == 1
    captured = capsys.readouterr()
    assert "ERROR: Missing document: example.md" in captured.err
    assert calls == [tmp_path, tmp_path]
    assert "**Status walidacji:** FAIL" in output.read_text(encoding="utf-8")
