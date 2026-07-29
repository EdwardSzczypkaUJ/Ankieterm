from __future__ import annotations

from pathlib import Path
from typing import Literal, Optional, List, Tuple
import sys

from core import pkg_inspector as PKG

BootstrapResult = Literal["ok", "failed", "aborted"]


def _print_banner() -> None:
    print("=" * 80)
    print(" Python application bootstrap")
    print("=" * 80)
    print("Checking minimal Python package requirements...\n")


def _print_summary(summary: PKG.RequirementSummary, label: str = "Minimal") -> None:
    if summary.is_clean:
        print(f"✓ {label} requirements are satisfied.\n")
        return

    if summary.missing:
        print(f"Missing {label.lower()} packages:")
        for s in summary.missing:
            req = s.required or ""
            print(f"  - {s.name} {req}".rstrip())
        print()

    if summary.outdated:
        print(f"Outdated {label.lower()} packages (installed but do not meet minimal spec):")
        for s in summary.outdated:
            installed = s.installed_version or "unknown"
            req = s.required or ""
            print(f"  - {s.name}: installed={installed}, required={req}".rstrip())
        print()


def _ask_user_choice() -> Optional[Literal["min", "all", "no"]]:
    print("What would you like to do?")
    print("  [M] Install / upgrade to MINIMAL required versions")
    print("  [A] Install / upgrade FULL environment (minimal + full requirements)")
    print("  [N] Do NOT install and abort")
    choice = input("Your choice [M/A/N]: ").strip().lower()

    if choice in ("m", "min", "minimum"):
        return "min"
    if choice in ("a", "all"):
        return "all"
    if choice in ("n", "no"):
        return "no"
    print("Unrecognized choice.")
    return None


def _run_pip(args: List[str], upgrade: bool) -> Tuple[int, str]:
    code, out = PKG.run_pip_install(args, upgrade_outdated=upgrade)
    print("\n--- pip output ---")
    print(out)
    print("--- end of pip output ---\n")
    return code, out


def _ensure_from_summary(summary: PKG.RequirementSummary, label: str) -> bool:
    """
    Helper: after we already decided to install/upgrade for a given summary,
    return True if requirements are now satisfied, False otherwise.
    """
    _print_summary(summary, label=label)
    return summary.is_clean


def ensure_minimal_requirements(
    requirements_min_path: Path | str,
    requirements_full_path: Path | str | None = None,
) -> BootstrapResult:
    """
    Bootstrap logic:

    - Always checks MINIMAL requirements (requirements_min_path).
    - If MINIMAL requirements are already satisfied → returns "ok"
      immediately (no questions, no FULL check).
    - If minimal is NOT satisfied, user can choose:
        [M] → install/upgrade minimal only (from requirements_min.txt)
        [A] → install/upgrade minimal, then FULL (from requirements.txt, if present).
    """
    req_min = Path(requirements_min_path)
    req_full = Path(requirements_full_path) if requirements_full_path is not None else None

    if not req_min.exists():
        print(
            f"ERROR: Minimal requirements file not found: {req_min!s}.\n"
            "Create this file first (e.g. requirements_min.txt) and list the core "
            "packages your app needs to start."
        )
        return "failed"

    _print_banner()
    summary_min = PKG.summarize_requirements(req_min)

    if not summary_min.all:
        print(
            f"ERROR: No valid requirement lines were found in {req_min!s}.\n"
            "Make sure it contains at least one non-comment line like:\n"
            "  streamlit>=1.36.0\n"
            "  streamlit-antd-components==0.3.2\n"
        )
        return "failed"

    print("Minimal requirements to verify:")
    for s in summary_min.all:
        print(
            f"  - {s.name}: required={s.required or '(none)'} "
            f"installed={s.installed_version or '(not installed)'} "
            f"status={s.status}"
        )
    print()

    _print_summary(summary_min, label="Minimal")

    # --- NOWE ZACHOWANIE: minimalne OK → od razu "ok" i koniec bootstrapa ---
    if summary_min.is_clean:
        print("Minimal requirements are satisfied; starting application.\n")
        return "ok"

    # --- Stare M/A/N zostaje tylko gdy minimalne NIE są spełnione ---

    choice = _ask_user_choice()
    if choice is None or choice == "no":
        print("Aborting by user request.")
        return "aborted"

    # ---------- MINIMAL PATH (M) ----------
    if choice == "min":
        args_min = PKG.build_install_args(summary_min.all, mode="missing_and_outdated")
        if not args_min:
            # Nothing to install/upgrade for minimal; sprawdź jeszcze raz:
            if summary_min.is_clean:
                print("Minimal requirements are already satisfied; nothing to install.\n")
                return "ok"
            else:
                print("Minimal requirements are not satisfied, but no packages were selected for installation.")
                return "failed"

        print("\nInstalling / upgrading MINIMAL requirements...\n")
        code, _ = _run_pip(args_min, upgrade=True)

        print("Re-checking MINIMAL requirements...\n")
        summary_min2 = PKG.summarize_requirements(req_min)
        if code == 0 and _ensure_from_summary(summary_min2, label="Minimal"):
            print("Minimal requirements are now satisfied.\n")
            return "ok"

        print("Minimal requirements are still not satisfied or pip failed.")
        return "failed"

    # ---------- FULL PATH (A) ----------
    # choice == "all"
    # 1. Najpierw minimal
    args_min = PKG.build_install_args(summary_min.all, mode="missing_and_outdated")
    if args_min:
        print("\nInstalling / upgrading MINIMAL requirements...\n")
        code_min, _ = _run_pip(args_min, upgrade=True)
        print("Re-checking MINIMAL requirements...\n")
        summary_min2 = PKG.summarize_requirements(req_min)
        if code_min != 0 or not _ensure_from_summary(summary_min2, label="Minimal"):
            print("Minimal requirements are still not satisfied after installation; aborting.")
            return "failed"
    else:
        print("Minimal requirements not satisfied, but nothing to install for them; aborting.")
        return "failed"

    # 2. Potem FULL (jeśli istnieje)
    if req_full is None or not req_full.exists():
        print("No FULL requirements file specified or file not found; bootstrap finished after minimal.\n")
        return "ok"

    print("Checking FULL environment requirements...\n")
    summary_full = PKG.summarize_requirements(req_full)
    if not summary_full.all:
        print(
            f"WARNING: No valid requirement lines were found in {req_full!s}.\n"
            "Skipping FULL requirements check."
        )
        return "ok"

    print("Full requirements to verify:")
    for s in summary_full.all:
        print(
            f"  - {s.name}: required={s.required or '(none)'} "
            f"installed={s.installed_version or '(not installed)'} "
            f"status={s.status}"
        )
    print()

    _print_summary(summary_full, label="Full")

    if summary_full.is_clean:
        print("Full environment requirements are already satisfied.\n")
        return "ok"

    args_full = PKG.build_install_args(summary_full.all, mode="missing_and_outdated")
    if not args_full:
        print("FULL requirements are not satisfied, but no packages were selected for installation.")
        return "failed"

    print("\nInstalling / upgrading FULL environment requirements...\n")
    code_full, _ = _run_pip(args_full, upgrade=True)

    print("Re-checking FULL requirements...\n")
    summary_full2 = PKG.summarize_requirements(req_full)
    if code_full == 0 and _ensure_from_summary(summary_full2, label="Full"):
        print("Full environment requirements are now satisfied.\n")
        return "ok"

    print("Full environment requirements are still not satisfied or pip failed.")
    return "failed"
