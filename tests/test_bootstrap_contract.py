from __future__ import annotations

import json
from pathlib import Path

from core import bootstrap
from core.pkg_inspector import PackageStatus, RequirementSummary


def _summary(status: str) -> RequirementSummary:
    row = PackageStatus(
        name="streamlit",
        spec=">=1",
        required=">=1",
        installed_version="1.0" if status != "missing" else None,
        status=status,
        description=None,
    )
    return RequirementSummary(
        all=[row],
        missing=[row] if status == "missing" else [],
        outdated=[row] if status == "outdated" else [],
        ok=[row] if status == "ok" else [],
        unknown=[],
    )


def test_clean_minimal_environment_starts_without_prompt(tmp_path: Path, monkeypatch) -> None:
    req = tmp_path / "requirements_min.txt"
    req.write_text("streamlit>=1\n", encoding="utf-8")
    monkeypatch.setattr(bootstrap.PKG, "summarize_requirements", lambda path: _summary("ok"))

    def unexpected_prompt():
        raise AssertionError("clean minimal environment must not prompt")

    monkeypatch.setattr(bootstrap, "_ask_user_choice", unexpected_prompt)
    assert bootstrap.ensure_minimal_requirements(req) == "ok"


def test_launchers_preserve_bootstrap_entrypoint() -> None:
    root = Path(__file__).resolve().parents[1]
    assert "streamlit_sac.py" in (root / "run.bat").read_text(encoding="utf-8")
    assert "streamlit_sac.py" in (root / "run.sh").read_text(encoding="utf-8")


def test_admin_package_panel_uses_full_requirements() -> None:
    root = Path(__file__).resolve().parents[1]
    layout = json.loads((root / "config/layouts/admin.json").read_text(encoding="utf-8"))
    setup = next(item for item in layout["menu"] if item.get("key") == "setup")
    packages = next(item for item in setup["children"] if item.get("key") == "packages")
    assert packages["panel"]["args"]["requirements_path"] == "requirements.txt"
