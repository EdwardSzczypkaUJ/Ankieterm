from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "regenerate_demo_reports_with_ai.py"


def _module():
    spec = importlib.util.spec_from_file_location("ai_demo_batch", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ai_demo_overrides_are_strict_temporary_and_secret_free() -> None:
    module = _module()
    original = {
        "title": "Raport",
        "executive_summary": "Manual summary",
        "ai_assistance": {"mode": "manual", "allow_runtime_ai": False},
    }
    configured = module._demo_overrides(
        original,
        model="gpt-demo",
        regenerate_narrative=True,
    )
    assert original["executive_summary"] == "Manual summary"
    assert configured["executive_summary"] == ""
    assert configured["use_ai"] is True
    assert configured["generate_pdf"] is True
    assert configured["ai_assistance"]["mode"] == "ai_required"
    assert configured["ai_assistance"]["allow_runtime_ai"] is True
    assert configured["narrative_model"] == "gpt-demo"
    assert not any("key" in str(key).casefold() for key in configured)


def test_ai_demo_default_preserves_manual_narrative_fields() -> None:
    module = _module()
    original = {"executive_summary": "Manual summary", "findings": ["Fact"]}
    configured = module._demo_overrides(
        original,
        model="gpt-demo",
        regenerate_narrative=False,
    )
    assert configured["executive_summary"] == "Manual summary"
    assert configured["findings"] == ["Fact"]


def test_ai_demo_retries_missing_pdf_from_exact_final_html(
    tmp_path: Path,
    monkeypatch,
) -> None:
    from types import SimpleNamespace

    module = _module()
    html = tmp_path / "report.html"
    html.write_text(
        """<html><body>
        <section id="ankieterm-ai-disclosure">
          external AI · gpt-demo
        </section>
        </body></html>""",
        encoding="utf-8",
    )
    pdf = html.with_suffix(".pdf")

    class Codec:
        def load(self, _artifact):
            return SimpleNamespace(
                data={"html_path": str(html), "formats": {}}
            )

    artifact = SimpleNamespace(
        path=str(tmp_path / "artifact.html"),
        metadata={
            "html_path": str(html),
            "quality_preflight": {"status": "PASS", "score": 100},
        },
    )

    def fake_render(*_args, **_kwargs):
        pdf.write_bytes(b"%PDF-1.7\n" + b"x" * 2048)
        return SimpleNamespace(
            status="READY",
            renderer="playwright:test",
            path=str(pdf),
            error="",
            source_html_sha256="demo",
            parity_status="PASS",
            parity_details={},
            as_dict=lambda: {
                "status": "READY",
                "renderer": "playwright:test",
                "path": str(pdf),
            },
        )

    monkeypatch.setattr(module, "render_final_html_pdf", fake_render)
    evidence = module._verify_generated_report(
        Codec(),
        artifact,
        provider="openai",
        model="gpt-demo",
    )
    assert evidence["pdf_retry"] is True
    assert evidence["pdf_retry_renderer"] == "playwright:test"
    assert evidence["pdf_bytes"] > 1024
