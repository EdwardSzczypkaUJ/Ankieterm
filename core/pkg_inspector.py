# core/pkg_inspector.py
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Literal, Optional, Tuple
import re
import sys

try:  # Python 3.8+
    from importlib.metadata import PackageNotFoundError, metadata
    from importlib.metadata import version as get_version
except ImportError:  # pragma: no cover
    from importlib_metadata import PackageNotFoundError, metadata  # type: ignore[no-redef]
    from importlib_metadata import version as get_version  # type: ignore[no-redef]

# Optional during the very early bootstrap. The full application declares
# packaging transitively through pip/Streamlit, but the inspector remains usable
# even when it is not yet importable.
try:
    from packaging.requirements import Requirement as _PkgRequirement
    from packaging.utils import canonicalize_name as _canonicalize_name
    from packaging.version import InvalidVersion, Version

    HAS_PACKAGING = True
except Exception:  # pragma: no cover - minimal bootstrap fallback
    _PkgRequirement = None  # type: ignore[assignment]
    Version = None  # type: ignore[assignment]
    InvalidVersion = Exception  # type: ignore[assignment]
    HAS_PACKAGING = False

    def _canonicalize_name(value: str) -> str:
        return re.sub(r"[-_.]+", "-", str(value).strip().lower())


StatusKind = Literal[
    "missing",
    "ok",
    "outdated",  # compatibility name; UI describes it as VERSION MISMATCH
    "unknown",
    "not_applicable",
    "invalid",
]

KNOWN_STATUSES: tuple[str, ...] = (
    "ok",
    "missing",
    "outdated",
    "unknown",
    "not_applicable",
    "invalid",
)


@dataclass(frozen=True)
class RequirementEntry:
    line_number: int
    raw_line: str
    requirement_text: str


@dataclass
class PackageStatus:
    name: str
    spec: Optional[str]
    required: Optional[str]
    installed_version: Optional[str]
    status: StatusKind | str
    description: Optional[str]
    reason: Optional[str] = None
    source_line: Optional[int] = None
    raw_requirement: Optional[str] = None
    marker: Optional[str] = None
    normalized_name: Optional[str] = None

    @property
    def install_expression(self) -> str:
        """Return the most faithful pip expression available for this row."""

        raw = str(self.raw_requirement or "").strip()
        if raw and self.status != "invalid":
            # Environment markers have already been evaluated. pip can accept the
            # original expression and will evaluate the marker again consistently.
            return raw
        return f"{self.name}{self.spec or ''}"


@dataclass
class RequirementSummary:
    all: List[PackageStatus]
    missing: List[PackageStatus]
    outdated: List[PackageStatus]
    ok: List[PackageStatus]
    unknown: List[PackageStatus]
    not_applicable: List[PackageStatus] = field(default_factory=list)
    invalid: List[PackageStatus] = field(default_factory=list)
    duplicate_names: Dict[str, List[int]] = field(default_factory=dict)
    requirements_path: Optional[str] = None

    @property
    def counts(self) -> Dict[str, int]:
        counts = Counter(str(item.status) for item in self.all)
        return {status: int(counts.get(status, 0)) for status in KNOWN_STATUSES}

    @property
    def accounted_total(self) -> int:
        return sum(self.counts.values())

    @property
    def unclassified(self) -> List[PackageStatus]:
        return [item for item in self.all if str(item.status) not in KNOWN_STATUSES]

    @property
    def unaccounted_count(self) -> int:
        # A negative value would also indicate broken accounting, therefore do
        # not clamp it silently.
        return len(self.all) - self.accounted_total

    @property
    def needs_attention(self) -> List[PackageStatus]:
        return [
            *self.missing,
            *self.outdated,
            *self.unknown,
            *self.invalid,
        ]

    @property
    def is_clean(self) -> bool:
        return (
            not self.needs_attention
            and not self.unclassified
            and self.unaccounted_count == 0
        )


def _strip_inline_comment(raw: str) -> str:
    """Strip requirement comments without destroying URL fragments.

    A ``#`` starts a comment only at the beginning of a non-empty line or when
    preceded by whitespace. This preserves fragments such as ``#egg=name``.
    """

    text = raw.strip()
    if not text or text.startswith("#"):
        return ""
    match = re.search(r"\s+#", raw)
    if match:
        text = raw[: match.start()].strip()
    return text


def _read_entries(path: Path) -> List[RequirementEntry]:
    if not path.exists():
        return []

    entries: List[RequirementEntry] = []
    for line_number, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        requirement_text = _strip_inline_comment(raw)
        if not requirement_text:
            continue
        entries.append(
            RequirementEntry(
                line_number=line_number,
                raw_line=raw,
                requirement_text=requirement_text,
            )
        )
    return entries


def _read_lines(path: Path) -> List[str]:
    """Backward-compatible helper used by older tests and bootstrap code."""

    return [entry.requirement_text for entry in _read_entries(path)]


class _SimpleRequirement:
    """Very small fallback used only before ``packaging`` is importable."""

    def __init__(self, line: str):
        self._line = line.strip()
        parts = re.split(r"[<>=!~]", self._line, maxsplit=1)
        self.name = parts[0].strip()
        if not self.name or self.name.startswith(("-", ".", "/")):
            raise ValueError(f"Unsupported requirement expression: {line!r}")
        self.specifier = ""
        self.marker = None

    def __str__(self) -> str:
        return self._line


def _parse_requirement(line: str):
    if HAS_PACKAGING and _PkgRequirement is not None:
        return _PkgRequirement(line)
    return _SimpleRequirement(line)


def _describe_package(name: str) -> Optional[str]:
    try:
        md = metadata(name)
    except PackageNotFoundError:
        return None
    except Exception:
        return None
    return md.get("Summary") or md.get("summary") or None


def _installed_version_info(name: str) -> tuple[Optional[str], Optional[str], bool]:
    """Return ``(version, error, definitely_missing)``."""

    try:
        return get_version(name), None, False
    except PackageNotFoundError:
        return None, None, True
    except Exception as exc:  # metadata backend or permissions issue
        return None, f"Unable to inspect the installed distribution: {exc}", False


def _installed_version(name: str) -> Optional[str]:
    """Backward-compatible helper."""

    installed, _error, _missing = _installed_version_info(name)
    return installed


def _compare_version(installed: str, requirement) -> StatusKind:
    if not HAS_PACKAGING or Version is None:
        return "unknown"
    try:
        parsed = Version(installed)
    except InvalidVersion:
        return "unknown"
    return "ok" if parsed in requirement.specifier else "outdated"


def _invalid_status(entry: RequirementEntry, exc: Exception) -> PackageStatus:
    text = entry.requirement_text
    return PackageStatus(
        name=text,
        spec=None,
        required=text,
        installed_version=None,
        status="invalid",
        description=None,
        reason=f"Requirement line cannot be parsed: {exc}",
        source_line=entry.line_number,
        raw_requirement=text,
        marker=None,
        normalized_name=None,
    )


def check_requirements(requirements_path: Path | str = "requirements.txt") -> List[PackageStatus]:
    """Classify every non-comment requirement line exactly once.

    The earlier inspector silently discarded malformed lines, making the total
    impossible to reconcile with the source file. Every parsed source entry now
    receives one explicit status, including invalid and marker-inapplicable
    entries.
    """

    path = Path(requirements_path)
    results: List[PackageStatus] = []

    for entry in _read_entries(path):
        line = entry.requirement_text
        try:
            req = _parse_requirement(line)
        except Exception as exc:
            results.append(_invalid_status(entry, exc))
            continue

        name = str(getattr(req, "name", "") or "").strip() or line
        normalized_name = _canonicalize_name(name) if name else None
        marker_obj = getattr(req, "marker", None)
        marker_text = str(marker_obj) if marker_obj is not None else None

        if marker_obj is not None:
            try:
                applicable = bool(marker_obj.evaluate())
            except Exception as exc:
                results.append(
                    PackageStatus(
                        name=name,
                        spec=str(getattr(req, "specifier", "") or "") or None,
                        required=str(getattr(req, "specifier", "") or "") or None,
                        installed_version=None,
                        status="unknown",
                        description=None,
                        reason=f"Environment marker could not be evaluated: {exc}",
                        source_line=entry.line_number,
                        raw_requirement=line,
                        marker=marker_text,
                        normalized_name=normalized_name,
                    )
                )
                continue
            if not applicable:
                results.append(
                    PackageStatus(
                        name=name,
                        spec=str(getattr(req, "specifier", "") or "") or None,
                        required=str(getattr(req, "specifier", "") or "") or None,
                        installed_version=None,
                        status="not_applicable",
                        description=None,
                        reason=f"Environment marker is false for this interpreter: {marker_text}",
                        source_line=entry.line_number,
                        raw_requirement=line,
                        marker=marker_text,
                        normalized_name=normalized_name,
                    )
                )
                continue

        spec_text = ""
        if hasattr(req, "specifier"):
            spec_text = str(req.specifier or "")
        spec = spec_text or None

        installed, inspection_error, definitely_missing = _installed_version_info(name)
        if inspection_error:
            status: StatusKind = "unknown"
            reason = inspection_error
        elif definitely_missing:
            status = "missing"
            reason = "Distribution is not installed in the active Python environment."
        elif installed is None:
            status = "unknown"
            reason = "Installed version could not be determined."
        elif spec:
            status = _compare_version(installed, req)
            if status == "ok":
                reason = f"Installed version {installed} satisfies {spec}."
            elif status == "outdated":
                reason = f"Installed version {installed} does not satisfy {spec}."
            else:
                reason = f"Installed version {installed} could not be compared with {spec}."
        else:
            status = "ok"
            reason = f"Installed version {installed}; no version constraint is declared."

        results.append(
            PackageStatus(
                name=name,
                spec=spec,
                required=spec,
                installed_version=installed,
                status=status,
                description=_describe_package(name) if installed is not None else None,
                reason=reason,
                source_line=entry.line_number,
                raw_requirement=line,
                marker=marker_text,
                normalized_name=normalized_name,
            )
        )

    return results


def summarize_requirements(requirements_path: Path | str = "requirements.txt") -> RequirementSummary:
    path = Path(requirements_path)
    all_status = check_requirements(path)
    missing = [item for item in all_status if item.status == "missing"]
    outdated = [item for item in all_status if item.status == "outdated"]
    ok = [item for item in all_status if item.status == "ok"]
    unknown = [item for item in all_status if item.status == "unknown"]
    not_applicable = [item for item in all_status if item.status == "not_applicable"]
    invalid = [item for item in all_status if item.status == "invalid"]

    locations: Dict[str, List[int]] = defaultdict(list)
    for item in all_status:
        if item.normalized_name:
            locations[item.normalized_name].append(int(item.source_line or 0))
    duplicate_names = {
        name: sorted(lines)
        for name, lines in locations.items()
        if len(lines) > 1
    }

    return RequirementSummary(
        all=all_status,
        missing=missing,
        outdated=outdated,
        ok=ok,
        unknown=unknown,
        not_applicable=not_applicable,
        invalid=invalid,
        duplicate_names=duplicate_names,
        requirements_path=str(path),
    )


def build_install_args(
    pkgs: Iterable[PackageStatus],
    mode: Literal["missing_only", "missing_and_outdated"] = "missing_only",
) -> List[str]:
    expressions: List[str] = []
    seen: set[str] = set()
    for item in pkgs:
        include = item.status == "missing" if mode == "missing_only" else item.status in {"missing", "outdated"}
        if not include:
            continue
        expression = item.install_expression
        normalized = str(item.normalized_name or _canonicalize_name(item.name))
        if normalized in seen:
            continue
        seen.add(normalized)
        expressions.append(expression)
    return expressions


def run_pip_install(args: List[str], upgrade_outdated: bool = False) -> Tuple[int, str]:
    """Run ``pip install`` while streaming safely on Windows consoles."""

    if not args:
        return 0, "Nothing to install."

    cmd = [sys.executable, "-m", "pip", "install"]
    if upgrade_outdated:
        cmd.append("--upgrade")
    cmd.extend(args)

    def _safe_console_write(value: str) -> None:
        try:
            sys.stdout.write(value)
        except UnicodeEncodeError:
            encoding = sys.stdout.encoding or "utf-8"
            try:
                sys.stdout.buffer.write(value.encode(encoding, errors="replace"))
            except Exception:
                sys.stdout.write(value.encode("ascii", errors="ignore").decode("ascii"))
        try:
            sys.stdout.flush()
        except Exception:
            pass

    _safe_console_write("Executing pip command:\n")
    _safe_console_write("  " + " ".join(cmd) + "\n\n")

    import subprocess

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    out_lines: List[str] = []
    assert proc.stdout is not None
    for line in proc.stdout:
        _safe_console_write(line)
        out_lines.append(line)

    proc.wait()
    return proc.returncode, "".join(out_lines).strip()
