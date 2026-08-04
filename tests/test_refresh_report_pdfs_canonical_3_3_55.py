from __future__ import annotations

from pathlib import Path


def test_refresh_script_skips_noncanonical_payload_html_by_default() -> None:
    root = Path(__file__).resolve().parents[1]
    source = (root / "scripts" / "refresh_report_pdfs.py").read_text(encoding="utf-8")
    assert 'html_path.name.casefold() == "report.html"' in source
    assert '".workflow" in parts' in source
    assert '"reports" in parts' in source
    assert "if not args.all_html" in source
