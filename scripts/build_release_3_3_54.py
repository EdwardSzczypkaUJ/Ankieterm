#!/usr/bin/env python3
"""Build a clean Ankieterm Block Platform 3.3.54 full release ZIP.

The release contains the current application, tests, examples and current
3.3.54 documentation.  It excludes mutable user state, secrets, caches,
historical hotfix packages and obsolete release documents.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import stat
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RELEASE = "3.3.54"
RELEASE_FOLDER = "Ankieterm_3.3.54_trusted_local_integrity"
ZIP_NAME = "ANKIETERM_3.3.54_TRUSTED_LOCAL_INTEGRITY_FULL.zip"
ZIP_DATE = (2026, 7, 29, 0, 0, 0)

EXCLUDED_DIRS = {
    ".git",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "__pycache__",
    ".editor_workspaces",
    "Projects",
    "logs",
    "backups",
    "validation",
    ".hotfix_backups",
    "qa_docs_351",
}
EXCLUDED_RELATIVE = {"cache/state.json", ".env", ".streamlit/secrets.toml", "config/local_integrity_trust.json"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".tmp", ".log", ".orig"}

CURRENT_ROOT_DOCS = {
    "README.md",
    "ARCHITECTURE.md",
    "AUTHOR.md",
    "NOTICE.md",
    "CHANGELOG.md",
    "CITATION.cff",
    "README_DOSTAWA_3.3.54.md",
    "INSTALLATION_3.3.54.md",
    "RELEASE_NOTES_3.3.54.md",
    "RELEASE_VALIDATION_REPORT_3.3.54.md",
    "MANIFEST_ZMIAN_3.3.54.md",
    "ADMIN_INTEGRITY_AND_DOCUMENTATION_VALIDATION_3.3.54.md",
    "REPORT_QUALITY_AND_GRAPH_USABILITY_3.3.54.md",
    "DISCORD_KROTKI_ANKIETERM_3.3.54.md",
    "OPIS_ANKIETERM_3.3.54.md",
    "AI_LIVE_EXAMPLES_3.3.54.md",
    "LOCAL_FILE_INTEGRITY_VERIFICATION_3.3.54.md",
    "ANKIETERM_BLOCK_PLATFORM_V3.md",
    "ANKIETERM_BLOCK_PLATFORM_V3.docx",
    "ANKIETERM_BLOCK_PLATFORM_V3.pdf",
    "ANKIETERM_BLOCK_PLATFORM_V3.tex",
    "ANKIETERM_3.3.54_TUTORIAL_RAPORT_KLASTERYZACJI_KROK_PO_KROKU.md",
    "ANKIETERM_3.3.54_TUTORIAL_RAPORT_KLASTERYZACJI_KROK_PO_KROKU.docx",
    "ANKIETERM_3.3.54_TUTORIAL_RAPORT_KLASTERYZACJI_KROK_PO_KROKU.pdf",
}

ROOT_PROGRAM_FILES = {
    ".dockerignore",
    ".env.example",
    ".gitignore",
    "Dockerfile",
    "docker-compose.minimal.yml",
    "docker-compose.yml",
    "app.py",
    "instrument_get_set.py",
    "instrument_widget.py",
    "streamlit_sac.py",
    "pyproject.toml",
    "requirements-dev.txt",
    "requirements.txt",
    "requirements_min.txt",
    "run.bat",
    "run.sh",
}

HISTORICAL_ROOT_PATTERNS = (
    "HOTFIX",
    "PATCH_",
    "BUILD_RESULT_",
    "FRESH_",
    "STATE_SAFE",
    "EXACT_APPLY",
)

# Starter definitions and sample projects are intentionally shipped, but they
# remain mutable application state and therefore are not part of the immutable
# release-integrity manifest checked by the administrator.
MANIFEST_MUTABLE_PREFIXES = ("BlockLibrary/", "Projects_Graph/")



def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def included(path: Path) -> bool:
    relative = path.relative_to(ROOT)
    rel = relative.as_posix()
    if rel in EXCLUDED_RELATIVE:
        return False
    if any(part in EXCLUDED_DIRS for part in relative.parts):
        return False
    if path.suffix.casefold() in EXCLUDED_SUFFIXES:
        return False
    lowered = path.name.casefold()
    if ".bak" in lowered or lowered.endswith("~") or ".before_" in lowered:
        return False
    if path.name == "FILE_MANIFEST_SHA256.txt" or path.name.startswith("SOURCE_MANIFEST_"):
        return False
    if len(relative.parts) == 1:
        if path.name in ROOT_PROGRAM_FILES or path.name in CURRENT_ROOT_DOCS:
            return True
        return not any(token.casefold() in lowered for token in HISTORICAL_ROOT_PATTERNS) and path.suffix.lower() not in {
            ".md", ".pdf", ".docx", ".tex", ".json", ".zip"
        }
    top = relative.parts[0]
    if top == "docs":
        # Keep current architecture manuals and generated inventories.
        # Historical release notes remain outside the clean installation.
        if len(relative.parts) >= 2 and relative.parts[1] in {"generated", "images", "v3"}:
            return True
        return rel == "docs/MANIFEST_DOKUMENTACJI.md"
    if top == "examples":
        if rel.startswith("examples/block_platform/tutorials/"):
            return False
        if rel.startswith("examples/tutorials/"):
            return "3.3.54" in path.name
        return True
    if top == "scripts":
        name = path.name
        if name.startswith(("apply_hotfix_", "build_hotfix_", "validate_hotfix_", "generate_release_evidence_")):
            return False
        if name.startswith("build_release_3_3_"):
            return name == "build_release_3_3_54.py"
        if name.startswith("build_tutorial_3_3_"):
            return False
        return True
    return True


def release_files() -> list[Path]:
    return sorted(
        (path for path in ROOT.rglob("*") if path.is_file() and included(path)),
        key=lambda path: path.relative_to(ROOT).as_posix().casefold(),
    )


def stage_entries(
    stage_root: Path,
    exclude: set[str] | None = None,
    *,
    exclude_mutable_starter: bool = False,
) -> list[dict[str, Any]]:
    excluded = exclude or set()
    result: list[dict[str, Any]] = []
    for path in sorted(stage_root.rglob("*"), key=lambda item: item.relative_to(stage_root).as_posix().casefold()):
        if not path.is_file():
            continue
        rel = path.relative_to(stage_root).as_posix()
        if rel in excluded:
            continue
        if exclude_mutable_starter and rel.startswith(MANIFEST_MUTABLE_PREFIXES):
            continue
        result.append({"path": rel, "bytes": path.stat().st_size, "sha256": sha256(path)})
    return result


def write_manifests(stage_root: Path) -> tuple[Path, Path]:
    source_manifest = stage_root / f"SOURCE_MANIFEST_{RELEASE}.json"
    text_manifest = stage_root / "FILE_MANIFEST_SHA256.txt"
    entries = stage_entries(stage_root, {source_manifest.name, text_manifest.name}, exclude_mutable_starter=True)
    source_manifest.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "release": RELEASE,
                "generated_at_utc": datetime.now(UTC).isoformat(),
                "root_folder": RELEASE_FOLDER,
                "file_count": len(entries),
                "total_bytes": sum(int(item["bytes"]) for item in entries),
                "excluded_runtime_state": sorted(EXCLUDED_DIRS | EXCLUDED_RELATIVE | set(MANIFEST_MUTABLE_PREFIXES)),
                "starter_content_shipped": True,
                "historical_hotfix_documents_removed": True,
                "current_documentation_only": True,
                "editable_starter_state_included": True,
                "files": entries,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    lines = [
        f"# Ankieterm Block Platform {RELEASE} clean source manifest",
        "# Secrets, mutable runtime state, logs, caches and this text manifest are excluded.",
    ]
    for item in stage_entries(stage_root, {text_manifest.name}, exclude_mutable_starter=True):
        lines.append(f"{item['sha256']}  {item['path']}")
    text_manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return source_manifest, text_manifest



def write_starter_content_manifest(stage_root: Path) -> Path:
    definitions_root = stage_root / "BlockLibrary" / "definitions"
    projects_root = stage_root / "Projects_Graph"
    examples_root = stage_root / "examples"
    definitions = sorted(path.name for path in definitions_root.iterdir() if path.is_dir()) if definitions_root.is_dir() else []
    projects = sorted(path.name for path in projects_root.iterdir() if path.is_dir()) if projects_root.is_dir() else []
    payload = {
        "schema_version": 1,
        "release": RELEASE,
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "definitions": {"count": len(definitions), "ids": definitions},
        "projects": {"count": len(projects), "ids": projects},
        "examples": {
            "file_count": sum(1 for path in examples_root.rglob("*") if path.is_file()) if examples_root.is_dir() else 0,
            "root": "examples",
        },
        "integrity_policy": (
            "BlockLibrary and Projects_Graph are shipped as editable starter state and are intentionally excluded "
            "from immutable release-integrity checks. The declarative examples catalog remains the rebuild source."
        ),
    }
    output = stage_root / f"STARTER_CONTENT_{RELEASE}.json"
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return output



def write_root_manifests() -> dict[str, Any]:
    """Regenerate manifests used by the administrator release-integrity audit."""

    stage_parent = Path(tempfile.mkdtemp(prefix="ankieterm-3.3.54-root-manifest-"))
    stage_root = stage_parent / RELEASE_FOLDER
    stage_root.mkdir()
    try:
        for source in release_files():
            target = stage_root / source.relative_to(ROOT)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        starter_manifest = write_starter_content_manifest(stage_root)
        source_manifest, text_manifest = write_manifests(stage_root)
        root_source = ROOT / source_manifest.name
        root_text = ROOT / text_manifest.name
        root_starter = ROOT / starter_manifest.name
        shutil.copy2(source_manifest, root_source)
        shutil.copy2(text_manifest, root_text)
        shutil.copy2(starter_manifest, root_starter)
        return {
            "source_manifest": str(root_source),
            "source_manifest_sha256": sha256(root_source),
            "release_manifest": str(root_text),
            "release_manifest_sha256": sha256(root_text),
            "starter_manifest": str(root_starter),
            "starter_manifest_sha256": sha256(root_starter),
        }
    finally:
        shutil.rmtree(stage_parent, ignore_errors=True)

def zip_stage(stage_parent: Path, output: Path) -> None:
    root = stage_parent / RELEASE_FOLDER
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        names: set[str] = set()
        for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(stage_parent).as_posix().casefold()):
            if not path.is_file():
                continue
            name = path.relative_to(stage_parent).as_posix()
            pure = PurePosixPath(name)
            if pure.is_absolute() or ".." in pure.parts or name in names:
                raise RuntimeError(f"Unsafe or duplicate archive member: {name}")
            names.add(name)
            info = zipfile.ZipInfo(name, date_time=ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (stat.S_IMODE(path.stat().st_mode) & 0xFFFF) << 16
            archive.writestr(info, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def build(delivery: Path, *, update_root_manifest: bool = False) -> dict[str, Any]:
    delivery.mkdir(parents=True, exist_ok=True)
    root_manifest = write_root_manifests() if update_root_manifest else None
    stage_parent = Path(tempfile.mkdtemp(prefix="ankieterm-3.3.54-stage-"))
    stage_root = stage_parent / RELEASE_FOLDER
    stage_root.mkdir()
    try:
        files = release_files()
        for source in files:
            target = stage_root / source.relative_to(ROOT)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        write_starter_content_manifest(stage_root)
        source_manifest, text_manifest = write_manifests(stage_root)
        output = delivery / ZIP_NAME
        output.unlink(missing_ok=True)
        zip_stage(stage_parent, output)
        with zipfile.ZipFile(output) as archive:
            members = archive.namelist()
        result = {
            "status": "BUILT",
            "release": RELEASE,
            "generated_at_utc": datetime.now(UTC).isoformat(),
            "release_folder": RELEASE_FOLDER,
            "zip": str(output),
            "zip_bytes": output.stat().st_size,
            "zip_sha256": sha256(output),
            "source_files_before_manifests": len(files),
            "archive_members": len(members),
            "source_manifest": source_manifest.name,
            "release_manifest": text_manifest.name,
            "root_manifest": root_manifest,
            "features": [
                "administrator original-UI, release-integrity and local fingerprint audit",
                "administrator verification of local files such as .env without storing secrets",
                "documentation registry and currency validation",
                "evidence-based Report Quality Preflight",
                "improved graph drag handles, ports and Auto spread layout",
                "current platform branding and current 3.3.54 documentation",
                "complete EN/PL localization inventory and explicit About _tr calls",
                "fully reconciled requirements package accounting",
                "editable starter BlockLibrary with 46 base and 21 AI LIVE reusable definitions",
                "six base sample ProjectGraphs and four AI LIVE ProjectGraphs",
                "external-AI readiness gate with explicit provider setup and no silent fallback in AI LIVE projects",
            ],
        }
        (delivery / "BUILD_RESULT_3.3.54.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return result
    finally:
        shutil.rmtree(stage_parent, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--delivery", default="/mnt/data/ANKIETERM_V3_3_54_LOCAL_TRUST_FINAL")
    parser.add_argument("--update-root-manifest", action="store_true")
    args = parser.parse_args()
    print(json.dumps(build(Path(args.delivery).expanduser().resolve(), update_root_manifest=args.update_root_manifest), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
