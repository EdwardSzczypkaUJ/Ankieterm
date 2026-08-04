"""System integrity and documentation audit services for Ankieterm.

The module is intentionally independent from Streamlit so it can be used by:
- the administrator panel,
- release verification scripts,
- automated tests,
- command-line documentation validation.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from ankieterm_blocks.version import BASE_APP_VERSION, BLOCK_PLATFORM_VERSION
from core.version import APP_AUTHOR, APP_AUTHOR_EMAIL, APP_NAME, APP_VERSION
from core.i18n_inventory import audit_localization

_TEXT_EXTENSIONS = {".md", ".txt", ".tex", ".json", ".toml", ".yaml", ".yml", ".cff", ".py"}
_DOC_EXTENSIONS = {".md", ".pdf", ".docx", ".tex"}
_VERSION_RE = re.compile(r"(?<!\d)(\d+\.\d+\.\d+)(?!\d)")
_LINK_RE = re.compile(r"(?<!!)\[[^\]]+\]\(([^)]+)\)")

_MUTABLE_PREFIXES = (
    ".git/",
    ".venv/",
    "venv/",
    "Projects_Graph/",
    "Projects/",
    "BlockLibrary/",
    "cache/",
    "logs/",
    "validation/",
    ".editor_workspaces/",
    ".pytest_cache/",
    ".ruff_cache/",
    ".mypy_cache/",
    ".hotfix_backups/",
    "backups/",
)
_MUTABLE_PARTS = {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}

_LOCAL_TRUST_REGISTRY_RELATIVE = "config/local_integrity_trust.json"
_LOCAL_TRUST_REGISTRY_FORMAT = "ankieterm.local-integrity-trust.v1"
_PROTECTED_LOCAL_TRUST_PATHS = {
    "FILE_MANIFEST_SHA256.txt",
    "config/original_ui_manifest.json",
    "config/original_ui_exceptions.json",
    _LOCAL_TRUST_REGISTRY_RELATIVE,
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _word_count(text: str) -> int:
    return len(re.findall(r"\b[\wÀ-ž]+\b", text, flags=re.UNICODE))


def _version_tuple(value: str) -> tuple[int, int, int]:
    try:
        parts = tuple(int(part) for part in value.split("."))
    except (TypeError, ValueError):
        return (0, 0, 0)
    if len(parts) != 3:
        return (0, 0, 0)
    return parts  # type: ignore[return-value]


def _matches_any(path: str, patterns: Iterable[str]) -> bool:
    normalized = path.replace("\\", "/")
    return any(fnmatch.fnmatch(normalized, pattern) for pattern in patterns)


def _is_mutable_or_generated(relative: str) -> bool:
    normalized = relative.replace("\\", "/")
    name = Path(normalized).name
    if normalized == ".git":
        # A linked Git worktree stores repository metadata in a .git file
        # rather than a .git directory. It is never part of the release.
        return True
    if normalized in {"FILE_MANIFEST_SHA256.txt", _LOCAL_TRUST_REGISTRY_RELATIVE}:
        return True
    if name.startswith("SOURCE_MANIFEST_") and name.endswith(".json"):
        # Current and historical source manifests are generated release
        # evidence. The current manifest may still be verified when it is
        # explicitly listed by FILE_MANIFEST_SHA256.txt.
        return True
    if any(normalized.startswith(prefix) for prefix in _MUTABLE_PREFIXES):
        return True
    return any(part in _MUTABLE_PARTS for part in Path(normalized).parts)


def _load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return default



def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _normalize_local_trust_path(root: Path, relative: str) -> tuple[str, Path]:
    raw = str(relative or "").strip().replace("\\", "/")
    if not raw:
        raise ValueError("A file path is required.")
    candidate = Path(raw)
    if candidate.is_absolute():
        raise ValueError("Only paths relative to the application directory can be verified.")
    while raw.startswith("./"):
        raw = raw[2:]
    normalized = Path(raw).as_posix()
    if not normalized or normalized in {".", ".."} or any(part == ".." for part in Path(normalized).parts):
        raise ValueError("The path must stay inside the application directory.")
    resolved_root = root.resolve()
    candidate_path = resolved_root / normalized
    resolved = candidate_path.resolve()
    try:
        resolved.relative_to(resolved_root)
    except ValueError as exc:
        raise ValueError("The path must stay inside the application directory.") from exc
    if normalized in _PROTECTED_LOCAL_TRUST_PATHS:
        raise ValueError("This integrity-control file cannot be added to local verification.")
    return normalized, candidate_path


def load_local_integrity_trust(root: Path) -> dict[str, Any]:
    """Load administrator-approved local file fingerprints.

    The registry stores only relative paths, SHA-256 fingerprints and audit
    metadata. File contents (including values from ``.env``) are never stored.
    """

    registry_path = root / _LOCAL_TRUST_REGISTRY_RELATIVE
    raw = _load_json(registry_path, {})
    entries: dict[str, dict[str, Any]] = {}
    if isinstance(raw, dict):
        source_entries = raw.get("entries") or {}
        if isinstance(source_entries, dict):
            for relative, value in source_entries.items():
                if not isinstance(value, dict):
                    continue
                try:
                    normalized, _ = _normalize_local_trust_path(root, str(relative))
                except ValueError:
                    continue
                fingerprint = str(value.get("sha256") or "").lower()
                if not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
                    continue
                entries[normalized] = {
                    "sha256": fingerprint,
                    "reason": str(value.get("reason") or "Administrator-approved local file."),
                    "approved_at_utc": str(value.get("approved_at_utc") or ""),
                    "approved_by": str(value.get("approved_by") or "administrator"),
                    "category": str(value.get("category") or "LOCAL_FILE"),
                    "size_bytes": int(value.get("size_bytes") or 0),
                }
    return {
        "format": _LOCAL_TRUST_REGISTRY_FORMAT,
        "updated_at_utc": str(raw.get("updated_at_utc") or "") if isinstance(raw, dict) else "",
        "entries": entries,
        "path": _LOCAL_TRUST_REGISTRY_RELATIVE,
    }


def verify_local_integrity_file(
    root: Path,
    relative: str,
    *,
    reason: str,
    approved_by: str = "administrator",
    category: str | None = None,
) -> dict[str, Any]:
    """Pin the current SHA-256 of a local file as administrator-verified.

    This is intended for local configuration such as ``.env`` and explicit
    administrator-approved overrides. A later content change invalidates the
    verification until the administrator verifies the new fingerprint.
    """

    normalized, path = _normalize_local_trust_path(root, relative)
    if not path.is_file():
        raise FileNotFoundError(f"Cannot verify a missing file: {normalized}")
    if path.is_symlink():
        raise ValueError("Symbolic links cannot be added to local verification.")
    cleaned_reason = str(reason or "").strip()
    if not cleaned_reason:
        raise ValueError("A verification reason is required.")
    inferred_category = category
    if not inferred_category:
        inferred_category = "LOCAL_SECRET_CONFIG" if Path(normalized).name == ".env" else "LOCAL_FILE"

    registry = load_local_integrity_trust(root)
    entry = {
        "sha256": _sha256(path),
        "reason": cleaned_reason,
        "approved_at_utc": _now_iso(),
        "approved_by": str(approved_by or "administrator"),
        "category": str(inferred_category),
        "size_bytes": path.stat().st_size,
    }
    registry["entries"][normalized] = entry
    payload = {
        "format": _LOCAL_TRUST_REGISTRY_FORMAT,
        "updated_at_utc": _now_iso(),
        "entries": registry["entries"],
    }
    _atomic_write_json(root / _LOCAL_TRUST_REGISTRY_RELATIVE, payload)
    return {"path": normalized, **entry}


def revoke_local_integrity_verification(root: Path, relative: str) -> bool:
    """Remove a path from the local integrity-verification registry."""

    normalized, _ = _normalize_local_trust_path(root, relative)
    registry = load_local_integrity_trust(root)
    existed = normalized in registry["entries"]
    if not existed:
        return False
    registry["entries"].pop(normalized, None)
    payload = {
        "format": _LOCAL_TRUST_REGISTRY_FORMAT,
        "updated_at_utc": _now_iso(),
        "entries": registry["entries"],
    }
    _atomic_write_json(root / _LOCAL_TRUST_REGISTRY_RELATIVE, payload)
    return True


def _parse_sha_manifest(path: Path) -> tuple[dict[str, str], list[str]]:
    files: dict[str, str] = {}
    errors: list[str] = []
    if not path.is_file():
        return files, [f"Missing release manifest: {path.name}"]
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        return files, [f"Cannot read release manifest: {exc}"]
    for number, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(maxsplit=1)
        if len(parts) != 2 or not re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            errors.append(f"Invalid manifest line {number}: {raw}")
            continue
        relative = parts[1].strip().replace("\\", "/")
        files[relative] = parts[0].lower()
    return files, errors


@dataclass(frozen=True)
class IntegrityItem:
    path: str
    status: str
    expected_sha256: str = ""
    actual_sha256: str = ""
    reason: str = ""
    size_bytes: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def audit_original_ui(root: Path) -> dict[str, Any]:
    """Compare the current installation with the original UI baseline.

    A mismatch listed in ``config/original_ui_exceptions.json`` is an approved
    platform change, not an integrity failure.  An unlisted mismatch is marked
    as unexpected and makes the audit fail.
    """

    manifest_path = root / "config" / "original_ui_manifest.json"
    exceptions_path = root / "config" / "original_ui_exceptions.json"
    manifest = _load_json(manifest_path, {})
    exceptions = _load_json(exceptions_path, {})
    approved = dict(exceptions.get("approved") or {})
    files = dict(manifest.get("files") or {})
    items: list[IntegrityItem] = []

    if str(manifest.get("algorithm") or "").lower() != "sha256":
        return {
            "status": "FAIL",
            "source": str(manifest.get("source") or ""),
            "algorithm": manifest.get("algorithm"),
            "summary": {"tracked": len(files), "original": 0, "approved_changes": 0, "unexpected_changes": 0, "missing": 0},
            "items": [],
            "errors": ["The original UI manifest does not declare sha256."],
        }

    for relative, expected in sorted(files.items()):
        path = root / relative
        if not path.is_file():
            items.append(IntegrityItem(path=relative, status="MISSING", expected_sha256=str(expected)))
            continue
        actual = _sha256(path)
        if actual == str(expected).lower():
            status = "ORIGINAL"
            reason = "Byte-identical to the original UI baseline."
        elif relative in approved:
            approval = approved[relative]
            if isinstance(approval, dict):
                reason = str(approval.get("reason") or "Approved platform change.")
                approved_sha256 = str(approval.get("sha256") or "").strip().lower()
                if approved_sha256 and actual != approved_sha256:
                    status = "UNEXPECTED_CHANGE"
                    reason = (
                        "The file changed after its approved Original UI fingerprint was recorded. "
                        f"Expected approved fingerprint {approved_sha256}, observed {actual}."
                    )
                else:
                    status = "APPROVED_CHANGE"
            else:
                status = "APPROVED_CHANGE"
                reason = str(approval)
        else:
            status = "UNEXPECTED_CHANGE"
            reason = "The file differs from the baseline and is not listed as an approved platform change."
        items.append(
            IntegrityItem(
                path=relative,
                status=status,
                expected_sha256=str(expected).lower(),
                actual_sha256=actual,
                reason=reason,
                size_bytes=path.stat().st_size,
            )
        )

    counts = {
        "tracked": len(items),
        "original": sum(item.status == "ORIGINAL" for item in items),
        "approved_changes": sum(item.status == "APPROVED_CHANGE" for item in items),
        "unexpected_changes": sum(item.status == "UNEXPECTED_CHANGE" for item in items),
        "missing": sum(item.status == "MISSING" for item in items),
    }
    tracked = max(1, counts["tracked"])
    counts["originality_percent"] = round(100.0 * counts["original"] / tracked, 1)
    counts["compatible_percent"] = round(
        100.0 * (counts["original"] + counts["approved_changes"]) / tracked,
        1,
    )
    status = "PASS" if counts["unexpected_changes"] == 0 and counts["missing"] == 0 else "FAIL"
    return {
        "status": status,
        "source": str(manifest.get("source") or ""),
        "algorithm": "sha256",
        "manifest": manifest_path.relative_to(root).as_posix(),
        "approved_exceptions": exceptions_path.relative_to(root).as_posix() if exceptions_path.is_file() else "",
        "summary": counts,
        "items": [item.to_dict() for item in items],
        "errors": [],
    }


def audit_release_integrity(root: Path) -> dict[str, Any]:
    """Compare application files with the release manifest and local approvals.

    Release files must match ``FILE_MANIFEST_SHA256.txt`` unless the current
    fingerprint has been explicitly verified by an administrator. Untracked
    local files (for example ``.env``) may also be fingerprinted locally. The
    registry never stores file contents or secret values.
    """

    manifest_path = root / "FILE_MANIFEST_SHA256.txt"
    expected_files, parse_errors = _parse_sha_manifest(manifest_path)
    trust = load_local_integrity_trust(root)
    trusted_entries: dict[str, dict[str, Any]] = dict(trust.get("entries") or {})
    observed_paths: set[str] = set()
    items: list[IntegrityItem] = []

    for relative, expected in sorted(expected_files.items()):
        path = root / relative
        trusted = trusted_entries.get(relative)
        if not path.is_file():
            items.append(IntegrityItem(path=relative, status="MISSING", expected_sha256=expected))
            observed_paths.add(relative)
            continue
        actual = _sha256(path)
        observed_paths.add(relative)
        if actual == expected:
            status = "EXACT"
            reason = "Matches this release."
        elif trusted and actual == str(trusted.get("sha256") or ""):
            status = "VERIFIED_LOCAL_OVERRIDE"
            reason = str(trusted.get("reason") or "Administrator-verified local override.")
        elif trusted:
            status = "VERIFICATION_STALE"
            reason = "The file changed after its local fingerprint was verified."
        else:
            status = "MODIFIED"
            reason = "Differs from the installed release manifest."
        items.append(
            IntegrityItem(
                path=relative,
                status=status,
                expected_sha256=expected,
                actual_sha256=actual,
                reason=reason,
                size_bytes=path.stat().st_size,
            )
        )

    untracked: list[IntegrityItem] = []
    verified_local: list[IntegrityItem] = []
    stale_verifications: list[IntegrityItem] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if relative in expected_files or _is_mutable_or_generated(relative):
            continue
        actual = _sha256(path)
        observed_paths.add(relative)
        trusted = trusted_entries.get(relative)
        if trusted and actual == str(trusted.get("sha256") or ""):
            verified_local.append(
                IntegrityItem(
                    path=relative,
                    status="VERIFIED_LOCAL",
                    actual_sha256=actual,
                    reason=str(trusted.get("reason") or "Administrator-verified local file."),
                    size_bytes=path.stat().st_size,
                )
            )
        elif trusted:
            stale_verifications.append(
                IntegrityItem(
                    path=relative,
                    status="VERIFICATION_STALE",
                    expected_sha256=str(trusted.get("sha256") or ""),
                    actual_sha256=actual,
                    reason="The local file changed after its fingerprint was verified.",
                    size_bytes=path.stat().st_size,
                )
            )
        else:
            untracked.append(
                IntegrityItem(
                    path=relative,
                    status="UNTRACKED",
                    actual_sha256=actual,
                    reason="File is not listed in the release manifest and has not been locally verified.",
                    size_bytes=path.stat().st_size,
                )
            )

    orphaned_verifications: list[IntegrityItem] = []
    for relative, trusted in sorted(trusted_entries.items()):
        if relative in observed_paths or relative in expected_files:
            continue
        orphaned_verifications.append(
            IntegrityItem(
                path=relative,
                status="VERIFICATION_ORPHANED",
                expected_sha256=str(trusted.get("sha256") or ""),
                reason="The locally verified file no longer exists.",
                size_bytes=int(trusted.get("size_bytes") or 0),
            )
        )

    verified_override_count = sum(item.status == "VERIFIED_LOCAL_OVERRIDE" for item in items)
    counts = {
        "tracked": len(items),
        "exact": sum(item.status == "EXACT" for item in items),
        "verified_local": len(verified_local) + verified_override_count,
        "verified_local_files": len(verified_local),
        "verified_local_overrides": verified_override_count,
        "modified": sum(item.status == "MODIFIED" for item in items),
        "missing": sum(item.status == "MISSING" for item in items),
        "untracked": len(untracked),
        "verification_stale": len(stale_verifications) + sum(item.status == "VERIFICATION_STALE" for item in items),
        "verification_orphaned": len(orphaned_verifications),
    }
    blocking = counts["modified"] + counts["missing"] + counts["verification_stale"]
    status = "PASS" if not parse_errors and blocking == 0 else "FAIL"
    if status == "PASS" and (untracked or orphaned_verifications):
        status = "WARN"
    return {
        "status": status,
        "manifest": manifest_path.name,
        "local_trust_registry": trust.get("path", _LOCAL_TRUST_REGISTRY_RELATIVE),
        "summary": counts,
        "items": [item.to_dict() for item in items],
        "untracked_items": [item.to_dict() for item in untracked],
        "verified_local_items": [item.to_dict() for item in verified_local],
        "stale_verification_items": [item.to_dict() for item in stale_verifications],
        "orphaned_verification_items": [item.to_dict() for item in orphaned_verifications],
        "trusted_entries": trusted_entries,
        "errors": parse_errors,
    }


def _validate_markdown_links(root: Path, path: Path, text: str) -> list[str]:
    issues: list[str] = []
    for raw in _LINK_RE.findall(text):
        target = raw.strip().split("#", 1)[0].strip()
        if not target or target.startswith(("http://", "https://", "mailto:", "sandbox:")):
            continue
        resolved = (path.parent / target).resolve()
        try:
            resolved.relative_to(root.resolve())
        except ValueError:
            issues.append(f"Link leaves the application directory: {raw}")
            continue
        if not resolved.exists():
            issues.append(f"Missing link target: {raw}")
    return issues


def _document_candidate_paths(root: Path) -> list[Path]:
    paths: set[Path] = set()
    for path in root.iterdir():
        if path.is_file() and path.suffix.lower() in _DOC_EXTENSIONS:
            paths.add(path)
    docs = root / "docs"
    if docs.is_dir():
        for path in docs.rglob("*"):
            if path.is_file() and path.suffix.lower() in _DOC_EXTENSIONS:
                paths.add(path)
    return sorted(paths)


def _extract_versions(path: Path, text: str = "") -> list[str]:
    candidates = list(_VERSION_RE.findall(path.name))
    if text:
        candidates.extend(_VERSION_RE.findall(text[:12000]))
    seen: list[str] = []
    for value in candidates:
        if value not in seen:
            seen.append(value)
    return seen


def _current_metadata_issues(root: Path) -> list[str]:
    issues: list[str] = []
    try:
        import tomllib

        project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8")).get("project", {})
        if str(project.get("version")) != APP_VERSION:
            issues.append("pyproject.toml version differs from core.version.APP_VERSION")
        if str(project.get("name")) != "ankieterm-block-platform":
            issues.append("pyproject.toml package name is not ankieterm-block-platform")
    except Exception as exc:  # pragma: no cover - defensive admin diagnostics
        issues.append(f"Cannot validate pyproject.toml: {exc}")

    metadata = _load_json(root / "config" / "app_metadata.json", {})
    expected = {
        "name": APP_NAME,
        "version": APP_VERSION,
        "author": APP_AUTHOR,
        "author_email": APP_AUTHOR_EMAIL,
    }
    for key, value in expected.items():
        if metadata.get(key) != value:
            issues.append(f"config/app_metadata.json field {key!r} differs from core.version")

    config = _load_json(root / "config" / "config.json", {})
    if ((config.get("app") or {}).get("title")) != APP_NAME:
        issues.append("config/config.json app.title differs from the current product name")

    try:
        citation = (root / "CITATION.cff").read_text(encoding="utf-8")
        for value in (APP_NAME, APP_VERSION, APP_AUTHOR, APP_AUTHOR_EMAIL):
            if value not in citation:
                issues.append(f"CITATION.cff is missing current metadata: {value}")
    except OSError as exc:
        issues.append(f"Cannot read CITATION.cff: {exc}")

    if BLOCK_PLATFORM_VERSION != APP_VERSION:
        issues.append(
            f"Public application version {APP_VERSION} differs from Block Platform version {BLOCK_PLATFORM_VERSION}"
        )
    if BASE_APP_VERSION != "2.6.23":
        issues.append(f"Unexpected legacy base version: {BASE_APP_VERSION}")
    return issues


def audit_documentation(root: Path) -> dict[str, Any]:
    """Validate current documentation and classify stale/historical files."""

    registry_path = root / "config" / "documentation_registry.json"
    registry = _load_json(registry_path, {})
    current_version = str(registry.get("current_version") or BLOCK_PLATFORM_VERSION)
    historical_globs = list(registry.get("historical_globs") or [])
    ignored_globs = list(registry.get("ignored_globs") or [])
    forbidden = list(registry.get("forbidden_current_phrases") or [])
    required_rules = list(registry.get("required") or [])
    required_by_path = {str(item.get("path")): item for item in required_rules}

    required_items: list[dict[str, Any]] = []
    errors: list[str] = []
    warnings: list[str] = []

    for rule in required_rules:
        relative = str(rule.get("path") or "")
        path = root / relative
        item: dict[str, Any] = {
            "path": relative,
            "kind": str(rule.get("kind") or path.suffix.lstrip(".")),
            "required": True,
            "status": "CURRENT",
            "issues": [],
            "size_bytes": path.stat().st_size if path.is_file() else 0,
            "words": 0,
            "versions": [],
        }
        if not path.is_file():
            item["status"] = "MISSING"
            item["issues"].append("Required document is missing.")
            errors.append(f"Missing document: {relative}")
            required_items.append(item)
            continue

        minimum_bytes = int(rule.get("minimum_bytes") or 0)
        if minimum_bytes and path.stat().st_size < minimum_bytes:
            item["issues"].append(f"File is too small ({path.stat().st_size} B; minimum {minimum_bytes} B).")

        text = ""
        if path.suffix.lower() in _TEXT_EXTENSIONS:
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                item["issues"].append(f"Cannot read text: {exc}")
            item["words"] = _word_count(text)
            minimum_words = int(rule.get("minimum_words") or 0)
            if minimum_words and item["words"] < minimum_words:
                item["issues"].append(
                    f"Document has {item['words']} words; minimum is {minimum_words}."
                )
            for phrase in rule.get("required_phrases") or []:
                if str(phrase).casefold() not in text.casefold():
                    item["issues"].append(f"Missing required phrase: {phrase}")
            for phrase in forbidden:
                if str(phrase).casefold() in text.casefold():
                    item["issues"].append(f"Outdated product phrase found: {phrase}")
            if path.suffix.lower() == ".md":
                item["issues"].extend(_validate_markdown_links(root, path, text))
            if APP_AUTHOR not in text or APP_AUTHOR_EMAIL not in text:
                item["issues"].append("Current author/contact block is missing.")
        source = str(rule.get("source") or "")
        if source and not (root / source).is_file():
            item["issues"].append(f"Declared source document is missing: {source}")

        versions = _extract_versions(path, text)
        item["versions"] = versions
        policy = str(rule.get("version_policy") or "")
        if policy in {"filename-current", "current-content"} and current_version not in versions:
            item["issues"].append(f"Current version {current_version} is not declared.")
        elif policy == "sidecar-current" and source:
            try:
                source_text = (root / source).read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                source_text = ""
            if current_version not in _extract_versions(root / source, source_text):
                item["issues"].append(f"Source document {source} is not current for {current_version}.")

        if item["issues"]:
            item["status"] = "INVALID"
            errors.extend(f"{relative}: {issue}" for issue in item["issues"])
        required_items.append(item)

    catalog_items: list[dict[str, Any]] = []
    required_paths = set(required_by_path)
    current_tuple = _version_tuple(current_version)
    for path in _document_candidate_paths(root):
        relative = path.relative_to(root).as_posix()
        if _matches_any(relative, ignored_globs):
            continue
        if relative in required_paths:
            continue
        historical = _matches_any(relative, historical_globs)
        text = ""
        if path.suffix.lower() in {".md", ".tex"}:
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                text = ""
        versions = _extract_versions(path, text)
        stale_versions = [value for value in versions if _version_tuple(value) < current_tuple and value != BASE_APP_VERSION]
        has_forbidden = any(str(phrase).casefold() in text.casefold() for phrase in forbidden)
        if historical:
            status = "HISTORICAL"
            reason = "Explicitly classified as historical documentation."
        elif stale_versions or has_forbidden:
            status = "OUTDATED"
            reasons = []
            if stale_versions:
                reasons.append("older version: " + ", ".join(stale_versions))
            if has_forbidden:
                reasons.append("outdated product name")
            reason = "; ".join(reasons)
            warnings.append(f"Outdated document: {relative} ({reason})")
        else:
            status = "UNREGISTERED"
            reason = "Document is not part of the current required documentation registry."
        catalog_items.append(
            {
                "path": relative,
                "status": status,
                "reason": reason,
                "size_bytes": path.stat().st_size,
                "versions": versions,
            }
        )

    metadata_issues = _current_metadata_issues(root)
    errors.extend(metadata_issues)
    counts = {
        "required": len(required_items),
        "current": sum(item["status"] == "CURRENT" for item in required_items),
        "invalid": sum(item["status"] == "INVALID" for item in required_items),
        "missing": sum(item["status"] == "MISSING" for item in required_items),
        "outdated": sum(item["status"] == "OUTDATED" for item in catalog_items),
        "historical": sum(item["status"] == "HISTORICAL" for item in catalog_items),
        "unregistered": sum(item["status"] == "UNREGISTERED" for item in catalog_items),
    }
    status = "FAIL" if errors else ("WARN" if warnings else "PASS")
    return {
        "status": status,
        "current_version": current_version,
        "base_version": str(registry.get("base_version") or BASE_APP_VERSION),
        "registry": registry_path.relative_to(root).as_posix(),
        "summary": counts,
        "required_items": required_items,
        "catalog_items": catalog_items,
        "metadata_issues": metadata_issues,
        "errors": errors,
        "warnings": warnings,
    }


def run_system_audit(root: Path) -> dict[str, Any]:
    root = root.resolve()
    original = audit_original_ui(root)
    release = audit_release_integrity(root)
    documentation = audit_documentation(root)
    localization = audit_localization(root)
    statuses = {
        original["status"],
        release["status"],
        documentation["status"],
        localization["status"],
    }
    if "FAIL" in statuses:
        status = "FAIL"
    elif "WARN" in statuses:
        status = "WARN"
    else:
        status = "PASS"
    return {
        "format": "ankieterm.system-audit.v1",
        "generated_at_utc": _now_iso(),
        "root": str(root),
        "product": APP_NAME,
        "version": APP_VERSION,
        "base_version": BASE_APP_VERSION,
        "status": status,
        "original_ui": original,
        "release_integrity": release,
        "documentation": documentation,
        "localization": localization,
    }


def write_audit_report(root: Path, result: dict[str, Any], path: Path | None = None) -> Path:
    output = path or root / "validation" / f"ADMIN_SYSTEM_AUDIT_{APP_VERSION}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{output.name}.", suffix=".tmp", dir=str(output.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, output)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return output


__all__ = [
    "audit_original_ui",
    "audit_release_integrity",
    "load_local_integrity_trust",
    "verify_local_integrity_file",
    "revoke_local_integrity_verification",
    "audit_documentation",
    "audit_localization",
    "run_system_audit",
    "write_audit_report",
]
