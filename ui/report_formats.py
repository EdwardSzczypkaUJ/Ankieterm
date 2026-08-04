"""Resolve and refresh HTML/PDF formats of persisted report artifacts."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ankieterm_blocks.report_pdf import PdfExportResult, render_final_html_pdf


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _candidate_paths(raw: Any, bases: list[Path]) -> list[Path]:
    if not raw:
        return []
    path = Path(str(raw))
    if path.is_absolute():
        options = [path]
        if not path.is_file():
            options.extend(base / path.name for base in bases)
        return options
    return [base / path for base in bases]


def resolve_report_html_path(
    payload: Mapping[str, Any],
    metadata: Mapping[str, Any] | None,
    *,
    project_dir: str | Path,
    artifact_path: str | Path | None = None,
) -> Path | None:
    project = Path(project_dir).resolve()
    formats = _mapping(payload.get("formats"))
    meta = _mapping(metadata)
    meta_formats = _mapping(meta.get("formats"))
    candidates = [
        payload.get("html_path"),
        payload.get("html_file"),
        formats.get("html"),
        meta.get("html_path"),
        meta_formats.get("html"),
        artifact_path,
    ]
    seen: set[str] = set()
    for raw in candidates:
        for candidate in _candidate_paths(raw, [project]):
            key = str(candidate)
            if key in seen:
                continue
            seen.add(key)
            if candidate.is_file() and candidate.suffix.casefold() in {".html", ".htm"}:
                return candidate.resolve()
    return None


def resolve_report_format_path(
    payload: Mapping[str, Any],
    metadata: Mapping[str, Any] | None,
    *,
    project_dir: str | Path,
    format_name: str,
    artifact_path: str | Path | None = None,
) -> Path | None:
    name = str(format_name).strip().casefold()
    project = Path(project_dir).resolve()
    formats = _mapping(payload.get("formats"))
    meta = _mapping(metadata)
    meta_formats = _mapping(meta.get("formats"))
    export = _mapping(payload.get("pdf_export") or payload.get("final_export"))
    export_pdf = _mapping(export.get("pdf"))

    html_path = resolve_report_html_path(
        payload,
        metadata,
        project_dir=project,
        artifact_path=artifact_path,
    )
    if name in {"html", "htm"}:
        return html_path

    bases = [project]
    if html_path is not None:
        bases.insert(0, html_path.parent)
    candidates: list[Any] = [
        formats.get(name),
        meta_formats.get(name),
        payload.get(name),
        payload.get(f"{name}_path"),
        meta.get(name),
        meta.get(f"{name}_path"),
        export_pdf.get("path") if name == "pdf" else None,
    ]
    if name == "pdf" and html_path is not None:
        candidates.append(html_path.with_suffix(".pdf"))

    seen: set[str] = set()
    for raw in candidates:
        for candidate in _candidate_paths(raw, bases):
            key = str(candidate)
            if key in seen:
                continue
            seen.add(key)
            if candidate.is_file():
                return candidate.resolve()
    return None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _update_loose_manifest(html_path: Path, result: PdfExportResult) -> None:
    for manifest_path in (
        html_path.parent / "manifest.json",
        html_path.parent / "report_manifest.json",
    ):
        if not manifest_path.is_file():
            continue
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        artifacts = dict(data.get("artifacts") or {})
        artifacts["html"] = html_path.name
        artifacts["pdf"] = Path(result.path).name if result.path else None
        data["artifacts"] = artifacts
        data["final_export"] = {
            "html_sha256": _sha256(html_path),
            "pdf": result.as_dict(),
        }
        manifest_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        break


def refresh_report_pdf_from_html(
    payload: Mapping[str, Any],
    metadata: Mapping[str, Any] | None,
    *,
    project_dir: str | Path,
    artifact_path: str | Path | None = None,
) -> PdfExportResult:
    html_path = resolve_report_html_path(
        payload,
        metadata,
        project_dir=project_dir,
        artifact_path=artifact_path,
    )
    if html_path is None:
        return PdfExportResult(
            status="FAILED",
            renderer="none",
            error="The exact final report HTML file could not be resolved.",
        )
    result = render_final_html_pdf(
        html_path,
        require_final_report=True,
    )
    if result.status == "READY":
        _update_loose_manifest(html_path, result)
    return result


__all__ = [
    "refresh_report_pdf_from_html",
    "resolve_report_format_path",
    "resolve_report_html_path",
]
