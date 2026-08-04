"""Shared Streamlit controls for final HTML/PDF report artifacts.

The controls live in one small module so Results gallery, ProjectGraph
inspector and independent Report block tests cannot drift apart.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import streamlit as st

from core.i18n import _tr
from ui.report_formats import (
    refresh_report_pdf_from_html,
    resolve_report_format_path,
    resolve_report_html_path,
)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def render_report_pdf_controls(
    *,
    payload: Mapping[str, Any] | None,
    metadata: Mapping[str, Any] | None,
    project_dir: str | Path,
    artifact_path: str | Path | None = None,
    key_prefix: str,
    show_refresh: bool = True,
) -> Path | None:
    """Render refresh/download controls for one persisted final report."""

    report_payload = _mapping(payload)
    report_metadata = _mapping(metadata)
    project_root = Path(project_dir).resolve()
    html_path = resolve_report_html_path(
        report_payload,
        report_metadata,
        project_dir=project_root,
        artifact_path=artifact_path,
    )

    if html_path is None:
        st.caption(
            _tr(
                "The exact final report HTML file could not be resolved, so PDF cannot be generated."
            )
        )
        return None

    columns = st.columns(2 if show_refresh else 1)
    download_slot = columns[-1]

    if show_refresh:
        if columns[0].button(
            _tr("Generate or refresh PDF from current HTML"),
            key=f"{key_prefix}::refresh-pdf",
            width="stretch",
        ):
            with st.spinner(_tr("Rendering the exact final HTML to PDF...")):
                result = refresh_report_pdf_from_html(
                    report_payload,
                    report_metadata,
                    project_dir=project_root,
                    artifact_path=artifact_path,
                )
            if result.status == "READY":
                st.success(_tr("PDF was regenerated from the exact current HTML."))
                rerun = getattr(st, "rerun", None)
                if callable(rerun):
                    rerun()
            else:
                st.error(f"{_tr('PDF generation failed')}: {result.error}")

    pdf_path = resolve_report_format_path(
        report_payload,
        report_metadata,
        project_dir=project_root,
        format_name="pdf",
        artifact_path=artifact_path,
    )
    if pdf_path is None:
        download_slot.caption(
            _tr("PDF has not been generated for this final HTML yet.")
        )
        return None

    try:
        pdf_bytes = pdf_path.read_bytes()
    except OSError as exc:
        download_slot.warning(
            _tr(
                "The PDF file is temporarily locked or inaccessible: {error}",
                error=exc,
            )
        )
        return None

    download_slot.download_button(
        _tr("Download PDF"),
        pdf_bytes,
        file_name=pdf_path.name,
        mime="application/pdf",
        key=f"{key_prefix}::download-pdf",
        width="stretch",
    )
    return pdf_path


__all__ = ["render_report_pdf_controls"]
