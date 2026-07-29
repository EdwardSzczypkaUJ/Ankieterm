# core/pkg_installer.py
from __future__ import annotations
from dataclasses import dataclass
from typing import List, Optional

import subprocess
import sys
import importlib.metadata as importlib_metadata
from packaging import version


@dataclass
class PackageRow:
    """
    Single package row used by both GUI and CLI.

    - name:         package name on PyPI, e.g. 'streamlit'
    - required_spec: requirement string, e.g. '==1.50.0', '>=1.36.0' or '' (any)
    - installed:    installed version (or None if not installed)
    """
    name: str
    required_spec: str
    installed: Optional[str] = None


@dataclass
class Summary:
    total: int
    ok: int
    missing: int


@dataclass
class InstallResult:
    package: str
    success: bool
    returncode: int
    log: str
    new_version: Optional[str]
    updated_rows: List[PackageRow]
    summary: Summary


# ----------------------------
# Version helpers
# ----------------------------

def detect_installed_version(pkg: str) -> Optional[str]:
    """Return installed version or None if package isn't installed."""
    try:
        return importlib_metadata.version(pkg)
    except importlib_metadata.PackageNotFoundError:
        return None


def refresh_rows(rows: List[PackageRow]) -> List[PackageRow]:
    """Update .installed for each row based on current environment."""
    for r in rows:
        r.installed = detect_installed_version(r.name)
    return rows


def _version_satisfies(installed: Optional[str], spec: str) -> bool:
    """Check if installed version satisfies simple '==x.y' / '>=x.y' / '' spec."""
    if not spec:
        # any installed version is OK
        return installed is not None

    if installed is None:
        return False

    if spec.startswith("=="):
        return installed == spec[2:]

    if spec.startswith(">="):
        return version.parse(installed) >= version.parse(spec[2:])

    # fallback: treat as satisfied if installed at all
    return installed is not None


def compute_summary(rows: List[PackageRow]) -> Summary:
    """Return summary: total, ok, missing/outdated."""
    total = len(rows)
    missing = sum(
        1 for r in rows if not _version_satisfies(r.installed, r.required_spec)
    )
    ok = total - missing
    return Summary(total=total, ok=ok, missing=missing)


# ----------------------------
# Main installer
# ----------------------------

def install_package(
    pkg: str,
    spec: str = "",
    rows: Optional[List[PackageRow]] = None,
) -> InstallResult:
    """
    Install / upgrade a package via pip and return:
      - full log (stdout + stderr),
      - updated_rows with refreshed installed versions,
      - summary.

    This function does NOT know about Streamlit or your widgets.
    """
    requirement = f"{pkg}{spec}" if spec else pkg
    cmd = [sys.executable, "-m", "pip", "install", requirement]

    proc = subprocess.run(cmd, capture_output=True, text=True)
    log = (proc.stdout or "") + "\n" + (proc.stderr or "")

    # Refresh versions if we got rows
    updated_rows = rows or []
    if updated_rows:
        updated_rows = refresh_rows(updated_rows)

    new_version = detect_installed_version(pkg)
    summary = compute_summary(updated_rows) if updated_rows else Summary(0, 0, 0)

    return InstallResult(
        package=pkg,
        success=(proc.returncode == 0),
        returncode=proc.returncode,
        log=log,
        new_version=new_version,
        updated_rows=updated_rows,
        summary=summary,
    )
