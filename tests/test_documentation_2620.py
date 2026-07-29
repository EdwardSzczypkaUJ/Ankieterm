from __future__ import annotations

import importlib.util
from pathlib import Path


def test_release_documentation_validator_passes() -> None:
    root = Path(__file__).resolve().parents[1]
    script = root / "scripts" / "validate_documentation.py"
    spec = importlib.util.spec_from_file_location("validate_documentation", script)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.main() == 0
