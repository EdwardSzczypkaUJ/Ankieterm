from __future__ import annotations

from pathlib import Path
from typing import Any

from scripts.check_ruff_regressions import compare_diagnostics


def _diagnostic(path: Path, row: int, *, code: str = "F821", message: str = "Undefined name `value`") -> dict[str, Any]:
    return {
        "filename": str(path),
        "location": {"row": row, "column": 1},
        "end_location": {"row": row, "column": 2},
        "code": code,
        "message": message,
        "fix": None,
    }


def test_inherited_diagnostic_is_stable_when_its_line_number_moves(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline"
    candidate = tmp_path / "candidate"
    baseline.mkdir()
    candidate.mkdir()
    (baseline / "module.py").write_text("problem = missing\n", encoding="utf-8")
    (candidate / "module.py").write_text("header = 1\nproblem = missing\n", encoding="utf-8")

    result = compare_diagnostics(
        [_diagnostic(baseline / "module.py", 1)],
        baseline,
        [_diagnostic(candidate / "module.py", 2)],
        candidate,
    )

    assert result["new_total"] == 0
    assert result["resolved_total"] == 0


def test_changed_source_line_with_same_rule_is_a_regression(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline"
    candidate = tmp_path / "candidate"
    baseline.mkdir()
    candidate.mkdir()
    (baseline / "module.py").write_text("problem = missing\n", encoding="utf-8")
    (candidate / "module.py").write_text("problem = another_missing\n", encoding="utf-8")

    result = compare_diagnostics(
        [_diagnostic(baseline / "module.py", 1)],
        baseline,
        [_diagnostic(candidate / "module.py", 1)],
        candidate,
    )

    assert result["new_total"] == 1
    assert result["resolved_total"] == 1


def test_additional_duplicate_diagnostic_is_not_hidden(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline"
    candidate = tmp_path / "candidate"
    baseline.mkdir()
    candidate.mkdir()
    (baseline / "module.py").write_text("problem = missing\n", encoding="utf-8")
    (candidate / "module.py").write_text(
        "problem = missing\nproblem = missing\n",
        encoding="utf-8",
    )

    result = compare_diagnostics(
        [_diagnostic(baseline / "module.py", 1)],
        baseline,
        [
            _diagnostic(candidate / "module.py", 1),
            _diagnostic(candidate / "module.py", 2),
        ],
        candidate,
    )

    assert result["new_total"] == 1
    assert len(result["new_diagnostics"]) == 1


def test_diagnostic_in_new_file_is_a_regression(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline"
    candidate = tmp_path / "candidate"
    baseline.mkdir()
    candidate.mkdir()
    (candidate / "new_module.py").write_text("problem = missing\n", encoding="utf-8")

    result = compare_diagnostics(
        [],
        baseline,
        [_diagnostic(candidate / "new_module.py", 1)],
        candidate,
    )

    assert result["new_total"] == 1
    assert result["new_by_code"] == {"F821": 1}
