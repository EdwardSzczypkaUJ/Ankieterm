from __future__ import annotations

from pathlib import Path

from core import pkg_inspector as pkg


def _write_requirements(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_every_requirement_line_is_classified_exactly_once(tmp_path: Path, monkeypatch) -> None:
    requirements = _write_requirements(
        tmp_path / "requirements.txt",
        [
            *[f"ok-package-{index}>=1" for index in range(17)],
            "missing-package==2",
            "wrong-version-package==2",
            "unknown-package>=1",
            "marker-package>=1; python_version < '2'",
            "this is not a valid requirement !!!",
        ],
    )

    def installed(name: str):
        if name.startswith("ok-package-"):
            return "1.5", None, False
        if name == "missing-package":
            return None, None, True
        if name == "wrong-version-package":
            return "3.0", None, False
        if name == "unknown-package":
            return None, "metadata backend failed", False
        raise AssertionError(name)

    monkeypatch.setattr(pkg, "_installed_version_info", installed)
    monkeypatch.setattr(pkg, "_describe_package", lambda name: None)

    summary = pkg.summarize_requirements(requirements)

    assert len(summary.all) == 22
    assert len(summary.ok) == 17
    assert len(summary.missing) == 1
    assert len(summary.outdated) == 1
    assert len(summary.unknown) == 1
    assert len(summary.not_applicable) == 1
    assert len(summary.invalid) == 1
    assert summary.accounted_total == 22
    assert summary.unaccounted_count == 0
    assert summary.unclassified == []


def test_invalid_requirement_is_not_silently_dropped(tmp_path: Path) -> None:
    requirements = _write_requirements(
        tmp_path / "requirements.txt",
        ["requests>=2", "not a valid requirement !!!"],
    )
    summary = pkg.summarize_requirements(requirements)
    assert len(summary.all) == 2
    assert len(summary.invalid) == 1
    assert summary.invalid[0].source_line == 2
    assert "cannot be parsed" in (summary.invalid[0].reason or "").lower()


def test_environment_marker_is_counted_as_not_applicable(tmp_path: Path) -> None:
    requirements = _write_requirements(
        tmp_path / "requirements.txt",
        ["typing-extensions>=4; python_version < '2'"],
    )
    summary = pkg.summarize_requirements(requirements)
    assert len(summary.all) == 1
    assert len(summary.not_applicable) == 1
    assert summary.accounted_total == 1
    assert summary.unaccounted_count == 0


def test_version_above_exact_pin_is_reported_as_mismatch_not_ok(tmp_path: Path, monkeypatch) -> None:
    requirements = _write_requirements(tmp_path / "requirements.txt", ["pydantic==2.11.9"])
    monkeypatch.setattr(pkg, "_installed_version_info", lambda name: ("2.13.4", None, False))
    monkeypatch.setattr(pkg, "_describe_package", lambda name: None)
    summary = pkg.summarize_requirements(requirements)
    assert len(summary.outdated) == 1
    assert len(summary.ok) == 0
    assert "does not satisfy ==2.11.9" in (summary.outdated[0].reason or "")


def test_duplicate_requirements_are_visible_and_install_args_are_deduplicated(tmp_path: Path, monkeypatch) -> None:
    requirements = _write_requirements(
        tmp_path / "requirements.txt",
        ["requests>=2", "Requests>=2"],
    )
    monkeypatch.setattr(pkg, "_installed_version_info", lambda name: (None, None, True))
    monkeypatch.setattr(pkg, "_describe_package", lambda name: None)
    summary = pkg.summarize_requirements(requirements)
    assert summary.duplicate_names == {"requests": [1, 2]}
    assert len(summary.all) == 2
    assert pkg.build_install_args(summary.all, mode="missing_and_outdated") == ["requests>=2"]


def test_inline_comment_parser_preserves_url_fragments(tmp_path: Path) -> None:
    requirements = _write_requirements(
        tmp_path / "requirements.txt",
        [
            "demo @ https://example.invalid/archive.whl#sha256=abc",
            "requests>=2  # HTTP client",
        ],
    )
    entries = pkg._read_entries(requirements)
    assert entries[0].requirement_text.endswith("#sha256=abc")
    assert entries[1].requirement_text == "requests>=2"
