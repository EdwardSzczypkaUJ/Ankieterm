#!/usr/bin/env python3
from __future__ import annotations

import json
import re
import sys
from pathlib import Path


def _replace_once(
    text: str,
    old: str,
    new: str,
    *,
    label: str,
    already_marker: str | None = None,
) -> tuple[str, bool]:
    if old in text:
        return text.replace(old, new, 1), True
    if already_marker and already_marker in text:
        print(f"UNCHANGED: {label}")
        return text, False
    raise SystemExit(f"Could not apply patch safely: {label}")


def _add_import(path: Path, marker: str, statement: str, label: str) -> None:
    text = path.read_text(encoding="utf-8")
    if statement.strip() in text:
        print(f"UNCHANGED: {label}")
        return
    if marker not in text:
        raise SystemExit(f"Could not add import to {path}: {label}")
    path.write_text(
        text.replace(marker, marker + statement, 1),
        encoding="utf-8",
        newline="\n",
    )
    print(f"CHANGED: {label}")


def patch_requirements(repo: Path) -> None:
    path = repo / "requirements.txt"
    text = path.read_text(encoding="utf-8")
    additions = []
    if not any(line.strip().casefold().startswith("playwright") for line in text.splitlines()):
        additions.append("playwright>=1.50,<2")
    if not any(line.strip().casefold().startswith("pypdf") for line in text.splitlines()):
        additions.append("pypdf>=5,<7")
    if additions:
        path.write_text(text.rstrip() + "\n" + "\n".join(additions) + "\n", encoding="utf-8", newline="\n")
        print("CHANGED: requirements.txt")
    else:
        print("UNCHANGED: requirements.txt PDF dependencies")


def patch_ci(repo: Path) -> None:
    path = repo / ".github/workflows/ci.yml"
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    if "python scripts/setup_pdf_backend.py" in text:
        print("UNCHANGED: CI PDF backend setup")
        return
    markers = [
        "      - name: Compile Python sources\n",
        "      - name: Verify packaged ProjectGraph frontend\n",
        "      - name: Run exhaustive isolated test sweep\n",
    ]
    marker = next((item for item in markers if item in text), None)
    if marker is None:
        print("WARNING: CI workflow marker not found; PDF backend step was not added.")
        return
    step = (
        "      - name: Install PDF browser backend\n"
        "        run: python scripts/setup_pdf_backend.py\n\n"
    )
    path.write_text(text.replace(marker, step + marker, 1), encoding="utf-8", newline="\n")
    print("CHANGED: CI PDF backend setup")


def patch_report_config(repo: Path) -> None:
    path = repo / "ankieterm_blocks/config_contracts.py"
    text = path.read_text(encoding="utf-8")
    if "    generate_pdf: bool = True\n" in text:
        print("UNCHANGED: ReportConfig.generate_pdf")
        return
    marker = "    include_methodology: bool = True\n"
    if marker not in text:
        raise SystemExit("Could not add ReportConfig.generate_pdf safely.")
    path.write_text(
        text.replace(marker, marker + "    generate_pdf: bool = True\n", 1),
        encoding="utf-8",
        newline="\n",
    )
    print("CHANGED: ReportConfig.generate_pdf")


def patch_friendly_editor(repo: Path) -> None:
    path = repo / "ankieterm_blocks/friendly_editors.py"
    text = path.read_text(encoding="utf-8")
    if 'key=_key(prefix, "report.generate_pdf")' in text:
        print("UNCHANGED: report PDF editor option")
        return
    marker = (
        '        result["author"] = st.text_input(_tr("Author"), '
        'value=str(result.get("author") or "Ankieterm"), '
        'key=_key(prefix, "report.author"))\n'
    )
    if marker not in text:
        raise SystemExit("Could not add the report PDF setting safely.")
    addition = marker + (
        '        with st.expander(_tr("Report export formats"), expanded=False):\n'
        '            result["generate_pdf"] = st.checkbox(\n'
        '                _tr("Generate PDF together with HTML"),\n'
        '                value=bool(result.get("generate_pdf", True)),\n'
        '                key=_key(prefix, "report.generate_pdf"),\n'
        '                help=_tr("The PDF is regenerated from the exact final HTML after the AI disclosure, ProjectGraph and lineage are appended."),\n'
        '            )\n'
    )
    path.write_text(text.replace(marker, addition, 1), encoding="utf-8", newline="\n")
    print("CHANGED: report PDF editor option")


def patch_reporting(repo: Path) -> None:
    path = repo / "ankieterm_blocks/reporting.py"
    text = path.read_text(encoding="utf-8")

    # Use the exact staged frontend as the graph visual in both HTML and PDF.
    if "render_project_graph_snapshot(" not in text:
        marker = "    svg = exporter.to_svg(project, report_view)\n"
        if marker not in text:
            raise SystemExit("Could not find the report graph export point.")
        addition = marker + '''    from .report_graph_snapshot import render_project_graph_snapshot

    graph_snapshot = render_project_graph_snapshot(
        project_dir=project_path,
        project=project,
        execution=execution,
        view=report_view,
        output_path=artifacts.html.parent / "project_graph_ui.png",
        language=language,
    )
    if graph_snapshot.status == "READY" and graph_snapshot.path:
        graph_snapshot_path = Path(str(graph_snapshot.path))
        graph_visual = (
            '<figure class="project-graph-figure">'
            '<img class="project-graph-ui-snapshot" '
            'data-ankieterm-graph-snapshot="true" '
            f'src="{html.escape(graph_snapshot_path.name)}" '
            f'alt="{html.escape(labels["section"])}">'
            '</figure>'
        )
    else:
        graph_visual = (
            f'<div class="project-graph-svg">{svg}</div>'
            '<p class="muted">'
            + html.escape(
                "Exact ProjectGraph frontend snapshot unavailable; "
                "the canonical static fallback was used. "
                + str(graph_snapshot.error or "")
            )
            + '</p>'
        )
'''
        text = text.replace(marker, addition, 1)
        print("CHANGED: exact ProjectGraph frontend snapshot in reports")
    else:
        print("UNCHANGED: exact ProjectGraph frontend snapshot in reports")

    old_visual = '  <div class="project-graph-svg">{svg}</div>\n'
    if old_visual in text:
        text = text.replace(old_visual, "  {graph_visual}\n", 1)
        print("CHANGED: report graph section uses the frontend snapshot")
    elif "{graph_visual}" in text:
        print("UNCHANGED: report graph section uses the frontend snapshot")
    else:
        raise SystemExit("Could not replace the report graph visual safely.")

    if '"snapshot": graph_snapshot.as_dict(),' not in text:
        marker = '                    "connection_count": len(project.connections),\n'
        if marker not in text:
            raise SystemExit("Could not add graph snapshot metadata safely.")
        text = text.replace(
            marker,
            marker + '                    "snapshot": graph_snapshot.as_dict(),\n',
            1,
        )
        print("CHANGED: graph snapshot metadata")

    # Wrap final appendices and install print/screen parity CSS.
    old_appendix = (
        '    rendered = artifacts.html.read_text(encoding="utf-8")\n'
        '    marker = "</main>"\n'
        '    appendix = quality_section + ai_section + graph_section\n'
        '    rendered = rendered.replace(marker, appendix + marker) if marker in rendered else rendered + appendix\n'
        '    artifacts.html.write_text(rendered, encoding="utf-8")\n'
        '    bundle = artifacts.as_dict()\n'
        '    configuration_path = artifacts.html.parent / "report_configuration.json"\n'
    )
    new_appendix = (
        '    rendered = artifacts.html.read_text(encoding="utf-8")\n'
        '    pdf_print_style = """\n'
        '<style id="ankieterm-final-pdf-style">\n'
        '@page { size: A4; margin: 12mm; }\n'
        '#ankieterm-final-report-appendix,\n'
        '#ankieterm-report-quality,\n'
        '#ankieterm-ai-disclosure,\n'
        '#ankieterm-project-graph {\n'
        '  display: block !important; visibility: visible !important;\n'
        '  opacity: 1 !important; max-height: none !important; overflow: visible !important;\n'
        '}\n'
        '.project-graph-ui-snapshot, .project-graph-svg svg {\n'
        '  display:block !important; width:100% !important; max-width:100% !important; height:auto !important;\n'
        '}\n'
        'table { break-inside: auto; font-size: 8.5pt; }\n'
        'tr, article.figure, .metric, .callout, .project-graph-figure { break-inside: avoid; }\n'
        'h1, h2, h3 { break-after: avoid; }\n'
        '</style>\n'
        '"""\n'
        '    if "</head>" in rendered and "ankieterm-final-pdf-style" not in rendered:\n'
        '        rendered = rendered.replace("</head>", pdf_print_style + "</head>", 1)\n'
        '    marker = "</main>"\n'
        '    appendix = (\n'
        '        \'<div id="ankieterm-final-report-appendix">\'\n'
        '        + quality_section + ai_section + graph_section\n'
        '        + "</div>"\n'
        '    )\n'
        '    rendered = rendered.replace(marker, appendix + marker) if marker in rendered else rendered + appendix\n'
        '    artifacts.html.write_text(rendered, encoding="utf-8")\n'
        '    configuration_path = artifacts.html.parent / "report_configuration.json"\n'
    )
    if old_appendix in text:
        text = text.replace(old_appendix, new_appendix, 1)
        print("CHANGED: final report appendix wrapper and parity CSS")
    elif "ankieterm-final-report-appendix" in text:
        # Ensure image CSS exists in already-patched source.
        if ".project-graph-ui-snapshot" not in text:
            raise SystemExit("Existing final appendix patch lacks graph snapshot CSS.")
        print("UNCHANGED: final report appendix wrapper")
    else:
        appendix_pattern = re.compile(
            r'    rendered = artifacts\.html\.read_text\(encoding="utf-8"\)\n'
            r'    marker = "</main>"\n'
            r'    appendix = quality_section \+ ai_section \+ graph_section\n'
            r'    rendered = rendered\.replace\(marker, appendix \+ marker\) if marker in rendered else rendered \+ appendix\n'
            r'    artifacts\.html\.write_text\(rendered, encoding="utf-8"\)\n'
            r'(?:\n)?'
            r'    bundle = artifacts\.as_dict\(\)\n'
            r'    configuration_path = artifacts\.html\.parent / "report_configuration\.json"\n'
        )
        text, count = appendix_pattern.subn(new_appendix, text, count=1)
        if count != 1:
            raise SystemExit("Could not find the final report appendix block safely.")
        print("CHANGED: final report appendix wrapper and parity CSS")

    canonical_tail = (
        '    from .report_pdf import finalize_rich_report_exports\n\n'
        '    pdf_export = finalize_rich_report_exports(\n'
        '        artifacts,\n'
        '        generate_pdf=bool(config.get("generate_pdf", True)),\n'
        '    )\n'
        '    bundle = artifacts.as_dict()\n'
        '    formats = dict(bundle.get("formats") or {})\n'
        '    formats.update(\n'
        '        {\n'
        '            "html": str(artifacts.html),\n'
        '            "pdf": str(artifacts.pdf) if getattr(artifacts, "pdf", None) else None,\n'
        '            "bundle": str(artifacts.bundle),\n'
        '        }\n'
        '    )\n'
        '    bundle["formats"] = formats\n'
        '    bundle["html_path"] = str(artifacts.html)\n'
        '    bundle["pdf_path"] = str(artifacts.pdf) if getattr(artifacts, "pdf", None) else None\n'
        '    bundle["configuration"] = str(configuration_path)\n'
        '    bundle["pdf_export"] = pdf_export.as_dict()\n'
        '    return artifacts.html, bundle\n'
    )
    old_tail = (
        '    bundle["configuration"] = str(configuration_path)\n'
        '    return artifacts.html, bundle\n'
    )
    if old_tail in text:
        text = text.replace(old_tail, canonical_tail, 1)
        print("CHANGED: PDF finalization moved after final HTML appendices")
    elif "pdf_export = finalize_rich_report_exports(" in text:
        pattern = re.compile(
            r"    from \.report_pdf import finalize_rich_report_exports\n\n"
            r"    pdf_export = finalize_rich_report_exports\(.*?"
            r"    return artifacts\.html, bundle\n",
            flags=re.DOTALL,
        )
        text, count = pattern.subn(canonical_tail, text, count=1)
        if count != 1:
            raise SystemExit("Could not canonicalise the existing PDF finalizer safely.")
        print("CHANGED: canonicalised existing PDF finalizer")
    else:
        raise SystemExit("Could not install the final PDF finalizer safely.")

    path.write_text(text, encoding="utf-8", newline="\n")


def patch_artifact_gallery(repo: Path) -> None:
    path = repo / "ui/panels/artifact_gallery.py"
    text = path.read_text(encoding="utf-8")
    import_marker = "from core.i18n import _tr\n"
    import_line = (
        "from ui.report_formats import (\n"
        "    refresh_report_pdf_from_html,\n"
        "    resolve_report_format_path,\n"
        "    resolve_report_html_path,\n"
        ")\n"
    )
    if "refresh_report_pdf_from_html" not in text:
        if import_marker not in text:
            raise SystemExit("Could not add report format imports to artifact_gallery.py")
        text = text.replace(import_marker, import_marker + import_line, 1)
        print("CHANGED: artifact gallery report-format imports")

    if "def _render_report_pdf_controls(" not in text:
        marker = "def render_artifact_preview(\n"
        if marker not in text:
            raise SystemExit("Could not add report PDF controls helper.")
        helper = '''def _render_report_pdf_controls(
    *,
    artifact: Artifact,
    payload: Mapping[str, Any],
    project_repository: ProjectRepository,
    key_prefix: str,
) -> None:
    project_dir = project_repository.project_dir(artifact.project_id)
    html_path = resolve_report_html_path(
        payload,
        artifact.metadata,
        project_dir=project_dir,
        artifact_path=artifact.path,
    )
    if html_path is None:
        st.warning(_tr("The exact final report HTML file could not be resolved, so PDF cannot be generated."))
        return
    controls = st.columns(2)
    if controls[0].button(
        _tr("Generate or refresh PDF from current HTML"),
        key=f"{key_prefix}::refresh-pdf::{artifact.artifact_id}",
        width="stretch",
    ):
        with st.spinner(_tr("Rendering the exact final HTML to PDF...")):
            result = refresh_report_pdf_from_html(
                payload,
                artifact.metadata,
                project_dir=project_dir,
                artifact_path=artifact.path,
            )
        if result.status == "READY":
            st.success(_tr("PDF was regenerated from the exact current HTML."))
            rerun = getattr(st, "rerun", None)
            if callable(rerun):
                rerun()
        else:
            st.error(f"{_tr('PDF generation failed')}: {result.error}")
    pdf_path = resolve_report_format_path(
        payload,
        artifact.metadata,
        project_dir=project_dir,
        format_name="pdf",
        artifact_path=artifact.path,
    )
    if pdf_path is not None:
        controls[1].download_button(
            _tr("Download PDF"),
            pdf_path.read_bytes(),
            file_name=pdf_path.name,
            mime="application/pdf",
            key=f"{key_prefix}::pdf::{artifact.artifact_id}",
            width="stretch",
        )
    else:
        controls[1].caption(_tr("PDF has not been generated for this final HTML yet."))


'''
        text = text.replace(marker, helper + marker, 1)
        print("CHANGED: artifact gallery PDF controls helper")

    # Render one canonical PDF control row for every report artifact.  This
    # placement is independent of the exact Streamlit download-button keyword
    # used by a particular release (``width`` vs. legacy
    # ``use_container_width``), so the control cannot silently disappear.
    definition_count = text.count("def _render_report_pdf_controls(")
    call_count = text.count("_render_report_pdf_controls(") - definition_count
    if call_count == 0:
        marker = '''    _download_payload(
        artifact=artifact,
        project_repository=project_repository,
        key=f"{key_prefix}::payload::{artifact.artifact_id}",
    )


def render_project_result_gallery(
'''
        addition = '''    if category == "reports" and isinstance(data, (Mapping, str)):
        _render_report_pdf_controls(
            artifact=artifact,
            payload=data if isinstance(data, Mapping) else {"html": data},
            project_repository=project_repository,
            key_prefix=key_prefix,
        )

'''
        if marker not in text:
            raise SystemExit(
                "Could not connect the report PDF controls to the artifact gallery."
            )
        text = text.replace(marker, addition + marker, 1)
        print("CHANGED: report PDF controls are rendered for every report artifact")
    else:
        print("UNCHANGED: report PDF controls are connected to the artifact gallery")
    path.write_text(text, encoding="utf-8", newline="\n")


def patch_project_graph(repo: Path) -> None:
    path = repo / "ui/panels/project_graph_panel.py"
    _add_import(
        path,
        "from ui.panels.artifact_gallery import render_project_result_gallery\n",
        "from ui.report_formats import resolve_report_format_path\n",
        "ProjectGraph report-format resolver import",
    )
    text = path.read_text(encoding="utf-8")
    if 'f"{prefix}-report-pdf::{artifact.artifact_id}"' in text:
        print("UNCHANGED: PDF download in ProjectGraph artifact inspector")
        return
    old = '''                    st.download_button(
                        _tr("Download HTML"),
                        html_bytes,
                        file_name=html_file.name,
                        mime="text/html",
                        key=self._k(f"{prefix}-report-html::{artifact.artifact_id}"),
                    )
            elif isinstance(value.data, str):
'''
    new = '''                    st.download_button(
                        _tr("Download HTML"),
                        html_bytes,
                        file_name=html_file.name,
                        mime="text/html",
                        key=self._k(f"{prefix}-report-html::{artifact.artifact_id}"),
                    )
                if str(artifact.artifact_type).casefold() in {"report", "report_html"}:
                    pdf_path = resolve_report_format_path(
                        value.data,
                        artifact.metadata,
                        project_dir=self.projects.project_dir(artifact.project_id),
                        format_name="pdf",
                    )
                    if pdf_path is not None:
                        st.download_button(
                            _tr("Download PDF"),
                            pdf_path.read_bytes(),
                            file_name=pdf_path.name,
                            mime="application/pdf",
                            key=self._k(f"{prefix}-report-pdf::{artifact.artifact_id}"),
                            width="stretch",
                        )
            elif isinstance(value.data, str):
'''
    if old not in text:
        print("WARNING: ProjectGraph PDF download marker not found; artifact gallery remains available.")
        return
    path.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")
    print("CHANGED: PDF download in ProjectGraph artifact inspector")


def patch_block_library(repo: Path) -> None:
    path = repo / "ui/panels/block_library_panel.py"
    _add_import(
        path,
        "from ui.panels.base_panel import BasePanel\n",
        "from ui.report_formats import resolve_report_format_path\n",
        "BlockLibrary report-format resolver import",
    )
    text = path.read_text(encoding="utf-8")
    if 'f"test-pdf-download::{draft.definition_id}::{port}"' in text:
        print("UNCHANGED: PDF download in independent Report block test")
        return
    old = '''                                    st.download_button(
                                        _tr("Download rich HTML preview"),
                                        str(html_payload).encode("utf-8"),
                                        file_name=html_path.name if html_path.is_file() else "report_preview.html",
                                        mime="text/html",
                                        key=self._k(f"test-html-download::{draft.definition_id}::{port}"),
                                    )
                                else:
'''
    new = '''                                    st.download_button(
                                        _tr("Download rich HTML preview"),
                                        str(html_payload).encode("utf-8"),
                                        file_name=html_path.name if html_path.is_file() else "report_preview.html",
                                        mime="text/html",
                                        key=self._k(f"test-html-download::{draft.definition_id}::{port}"),
                                    )
                                    pdf_path = resolve_report_format_path(
                                        value.data,
                                        value.metadata,
                                        project_dir=workspace_dir,
                                        format_name="pdf",
                                    )
                                    if pdf_path is not None:
                                        st.download_button(
                                            _tr("Download PDF"),
                                            pdf_path.read_bytes(),
                                            file_name=pdf_path.name,
                                            mime="application/pdf",
                                            key=self._k(f"test-pdf-download::{draft.definition_id}::{port}"),
                                            width="stretch",
                                        )
                                else:
'''
    if old not in text:
        print("WARNING: BlockLibrary PDF download marker not found.")
        return
    path.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")
    print("CHANGED: PDF download in independent Report block test")


def update_i18n(repo: Path) -> None:
    translations = {
        "english.json": {
            "Download PDF": "Download PDF",
            "Generate or refresh PDF from current HTML": "Generate or refresh PDF from current HTML",
            "Rendering the exact final HTML to PDF...": "Rendering the exact final HTML to PDF...",
            "PDF was regenerated from the exact current HTML.": "PDF was regenerated from the exact current HTML.",
            "PDF generation failed": "PDF generation failed",
            "PDF has not been generated for this final HTML yet.": "PDF has not been generated for this final HTML yet.",
            "The exact final report HTML file could not be resolved, so PDF cannot be generated.": "The exact final report HTML file could not be resolved, so PDF cannot be generated.",
            "Report export formats": "Report export formats",
            "Generate PDF together with HTML": "Generate PDF together with HTML",
            "The PDF is regenerated from the exact final HTML after the AI disclosure, ProjectGraph and lineage are appended.": "The PDF is regenerated from the exact final HTML after the AI disclosure, ProjectGraph and lineage are appended.",
        },
        "polski.json": {
            "Download PDF": "Pobierz PDF",
            "Generate or refresh PDF from current HTML": "Wygeneruj lub odśwież PDF z bieżącego HTML",
            "Rendering the exact final HTML to PDF...": "Renderowanie dokładnie bieżącej końcowej wersji HTML do PDF...",
            "PDF was regenerated from the exact current HTML.": "PDF został odtworzony dokładnie z bieżącego końcowego HTML.",
            "PDF generation failed": "Generowanie PDF nie powiodło się",
            "PDF has not been generated for this final HTML yet.": "Dla tej końcowej wersji HTML nie wygenerowano jeszcze PDF.",
            "The exact final report HTML file could not be resolved, so PDF cannot be generated.": "Nie odnaleziono dokładnego końcowego pliku HTML raportu, więc PDF nie może zostać wygenerowany.",
            "Report export formats": "Formaty eksportu raportu",
            "Generate PDF together with HTML": "Generuj PDF razem z HTML",
            "The PDF is regenerated from the exact final HTML after the AI disclosure, ProjectGraph and lineage are appended.": "PDF jest generowany dopiero z dokładnej końcowej wersji HTML, po dodaniu informacji o AI, grafu projektu i lineage.",
        },
    }
    for filename, values in translations.items():
        path = repo / "config/i18n" / filename
        data = json.loads(path.read_text(encoding="utf-8"))
        changed = False
        for key, value in values.items():
            if data.get(key) != value:
                data[key] = value
                changed = True
        if changed:
            path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
                newline="\n",
            )
            print(f"CHANGED: {path.relative_to(repo)}")


def main() -> int:
    repo = Path(sys.argv[1]).resolve()
    patch_requirements(repo)
    patch_ci(repo)
    patch_report_config(repo)
    patch_friendly_editor(repo)
    patch_reporting(repo)
    patch_artifact_gallery(repo)
    patch_project_graph(repo)
    patch_block_library(repo)
    update_i18n(repo)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
