from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from core.version import APP_VERSION

ROOT = Path(__file__).resolve().parents[1]


def _load_script(relative: str, module_name: str):
    path = ROOT / relative
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def test_main_verifier_targets_current_release_documents_and_version() -> None:
    source = (ROOT / "scripts" / "verify_block_platform_v3.py").read_text(encoding="utf-8")
    assert 'BLOCK_PLATFORM_VERSION == "3.3.54"' not in source
    assert 'INSTALLATION_3.3.54.md' not in source
    assert 'README_DOSTAWA_3.3.54.md' not in source
    assert 'ANKIETERM_{RELEASE_VERSION}_TUTORIAL' in source

    module = _load_script("scripts/verify_block_platform_v3.py", "ankieterm_release_verifier")
    assert module.RELEASE_VERSION == APP_VERSION


def test_legacy_batch_runner_labels_evidence_with_current_release() -> None:
    module = _load_script("scripts/run_block_platform_v3_tests.py", "ankieterm_batch_gate")
    assert module.VERSION == APP_VERSION
    assert APP_VERSION in module.SUITE_NAME
    assert module.VERSION_TOKEN == APP_VERSION.replace(".", "_")


def test_current_installation_uses_exhaustive_isolated_gate() -> None:
    installation = (ROOT / f"INSTALLATION_{APP_VERSION}.md").read_text(encoding="utf-8")
    assert "run_release_gate_isolated.py --inventory all" in installation
