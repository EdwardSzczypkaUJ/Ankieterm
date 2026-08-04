"""Portable PDF export for rich Ankieterm report artifacts.

Renderer order in ``auto`` mode:

Windows:
1. Playwright Chromium using ``page.set_content`` + ``page.pdf``.
2. WeasyPrint, if native Pango/GTK libraries are available.
3. System Chrome/Edge CLI as a diagnostic legacy fallback.

Linux/macOS:
1. WeasyPrint.
2. Playwright Chromium.
3. System Chromium CLI.

The Playwright renderer does not navigate to ``file://`` or ``localhost``.
It injects the final HTML directly into a fresh page, which avoids enterprise
URL policies and the unreliable Windows ``--print-to-pdf`` launcher behavior.
"""

from __future__ import annotations

import base64
import hashlib
import html as html_std
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class PdfExportResult:
    status: str
    renderer: str
    path: str | None = None
    sha256: str | None = None
    size: int = 0
    error: str = ""
    source_html_sha256: str | None = None
    parity_status: str = "UNVERIFIED"
    parity_details: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _valid_pdf(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size < 1024:
        return False
    try:
        with path.open("rb") as handle:
            return handle.read(5) == b"%PDF-"
    except OSError:
        return False



_REQUIRED_REPORT_SECTION_IDS = (
    "ankieterm-report-quality",
    "ankieterm-ai-disclosure",
    "ankieterm-project-graph",
)


def _normalise_semantic_text(value: str) -> str:
    normalised = unicodedata.normalize("NFKD", str(value))
    normalised = "".join(
        character for character in normalised
        if not unicodedata.combining(character)
    )
    normalised = html_std.unescape(normalised).casefold()
    return " ".join(re.findall(r"[a-z0-9]+", normalised))


def _strip_html(value: str) -> str:
    without_tags = re.sub(r"<[^>]+>", " ", value, flags=re.DOTALL)
    return " ".join(html_std.unescape(without_tags).split())


def _final_html_contract(html_file: Path) -> dict[str, Any]:
    text = html_file.read_text(encoding="utf-8", errors="replace")
    sections: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    for section_id in _REQUIRED_REPORT_SECTION_IDS:
        match = re.search(
            rf"<section\b[^>]*\bid=[\\\"']{re.escape(section_id)}[\\\"'][^>]*>(?P<body>.*?)</section>",
            text,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if match is None:
            missing.append(section_id)
            continue
        body = match.group("body")
        heading_match = re.search(
            r"<h[1-3]\b[^>]*>(?P<heading>.*?)</h[1-3]>",
            body,
            flags=re.IGNORECASE | re.DOTALL,
        )
        headings = [
            _strip_html(item)
            for item in re.findall(
                r"<h[1-3]\b[^>]*>(.*?)</h[1-3]>",
                body,
                flags=re.IGNORECASE | re.DOTALL,
            )
            if _strip_html(item)
        ]
        sections[section_id] = {
            "heading": _strip_html(heading_match.group("heading"))
            if heading_match
            else "",
            "headings": headings,
            "table_rows": len(
                re.findall(r"<tr\b", body, flags=re.IGNORECASE)
            ),
            "has_svg": bool(
                re.search(r"<svg\b", body, flags=re.IGNORECASE)
            ),
            "has_image": bool(
                re.search(
                    r"<img\b[^>]*(?:project-graph-ui-snapshot|data-ankieterm-graph-snapshot)",
                    body,
                    flags=re.IGNORECASE,
                )
            ),
        }

    graph = sections.get("ankieterm-project-graph") or {}
    ai = sections.get("ankieterm-ai-disclosure") or {}
    problems = list(missing)
    if graph and not (graph.get("has_svg") or graph.get("has_image")):
        problems.append("ankieterm-project-graph:missing-visual")
    if ai and int(ai.get("table_rows") or 0) < 1:
        problems.append("ankieterm-ai-disclosure:missing-table-rows")

    return {
        "ok": not problems,
        "problems": problems,
        "sections": sections,
        "source_html_sha256": _sha256(html_file),
    }


def _prepare_playwright_report_dom(page: Any) -> dict[str, Any]:
    """Prepare the exact final report for an A4 printable viewport.

    The HTML report is responsive on screen, while Playwright's default
    viewport is much wider than the printable A4 content area.  Without an
    explicit print-width contract Plotly, SVG and image elements can be laid
    out at desktop width and then clipped by the right page edge.  This helper
    constrains the complete report to the 186 mm content box produced by an A4
    page with 12 mm margins and normalises every visual container before PDF
    rendering.
    """

    page.add_style_tag(
        content="""
        :root { --ankieterm-print-width: 186mm; }
        @page { size: A4; margin: 12mm; }

        html,
        body {
          box-sizing: border-box !important;
          width: var(--ankieterm-print-width) !important;
          max-width: var(--ankieterm-print-width) !important;
          min-width: 0 !important;
          margin: 0 auto !important;
          padding: 0 !important;
          overflow-x: hidden !important;
        }

        *, *::before, *::after { box-sizing: border-box !important; }

        main,
        article,
        section,
        figure,
        .report,
        .report-shell,
        .report-container,
        .report-content,
        .report-section,
        .report-card,
        .card,
        .chart-card,
        .visualization-card,
        .plotly-graph-div,
        .js-plotly-plot,
        .svg-container,
        .project-graph-svg,
        .project-graph-ui-snapshot {
          min-width: 0 !important;
          max-width: 100% !important;
        }

        main,
        article,
        .report,
        .report-shell,
        .report-container,
        .report-content {
          width: 100% !important;
          margin-left: 0 !important;
          margin-right: 0 !important;
          padding-left: 0 !important;
          padding-right: 0 !important;
          overflow-x: hidden !important;
        }

        #ankieterm-report-quality,
        #ankieterm-ai-disclosure,
        #ankieterm-project-graph {
          display: block !important;
          visibility: visible !important;
          opacity: 1 !important;
          width: 100% !important;
          max-width: 100% !important;
          min-width: 0 !important;
          max-height: none !important;
          height: auto !important;
          overflow: visible !important;
          position: static !important;
        }

        img,
        canvas,
        .plotly-graph-div,
        .js-plotly-plot,
        .plot-container,
        .svg-container,
        #ankieterm-project-graph .project-graph-svg,
        #ankieterm-project-graph .project-graph-svg svg,
        #ankieterm-project-graph .project-graph-ui-snapshot {
          display: block !important;
          visibility: visible !important;
          opacity: 1 !important;
          max-width: 100% !important;
          min-width: 0 !important;
          height: auto !important;
          object-fit: contain !important;
          overflow: visible !important;
          margin-left: auto !important;
          margin-right: auto !important;
        }

        /* Generic SVG nodes can be hidden/off-screen measurement helpers
           created by Plotly or browser libraries. Do not force every SVG
           visible. Real report SVGs are covered by the scoped selectors
           above and by the DOM normalisation step below. */
        svg {
          max-width: 100% !important;
          min-width: 0 !important;
          height: auto;
        }

        figure { margin-left: 0 !important; margin-right: 0 !important; }

        table {
          width: 100% !important;
          max-width: 100% !important;
          table-layout: fixed !important;
          overflow-wrap: anywhere !important;
          word-break: break-word !important;
        }

        th, td, pre, code {
          max-width: 100% !important;
          overflow-wrap: anywhere !important;
          word-break: break-word !important;
          white-space: pre-wrap !important;
        }

        details { display: block !important; }
        details > * { visibility: visible !important; }
        """
    )

    return page.evaluate(
        """
        async () => {
          const PRINTABLE_PX = 703;
          const root = document.documentElement;
          const body = document.body;
          root.style.width = '186mm';
          root.style.maxWidth = '186mm';
          root.style.overflowX = 'hidden';
          body.style.width = '186mm';
          body.style.maxWidth = '186mm';
          body.style.overflowX = 'hidden';

          document.querySelectorAll('details').forEach((node) => {
            node.open = true;
            node.setAttribute('open', '');
          });

          const widthTargets = document.querySelectorAll([
            'main', 'article', 'section', 'figure',
            '.report', '.report-shell', '.report-container',
            '.report-content', '.report-section', '.report-card',
            '.card', '.chart-card', '.visualization-card',
            '.plotly-graph-div', '.js-plotly-plot', '.plot-container',
            '.svg-container', '.project-graph-svg',
            '.project-graph-ui-snapshot'
          ].join(','));
          widthTargets.forEach((node) => {
            node.style.minWidth = '0';
            node.style.maxWidth = '100%';
            node.style.boxSizing = 'border-box';
            if (node.matches(
              '.plotly-graph-div, .js-plotly-plot, .plot-container, '
              + '.svg-container, .project-graph-svg, '
              + '.project-graph-ui-snapshot'
            )) {
              node.style.width = '100%';
            }
          });

          document.querySelectorAll('img, canvas').forEach((node) => {
            node.style.maxWidth = '100%';
            node.style.height = 'auto';
            node.style.objectFit = 'contain';
            const rect = node.getBoundingClientRect();
            if (rect.width > PRINTABLE_PX) {
              node.style.width = '100%';
            }
          });

          document.querySelectorAll('svg').forEach((svg) => {
            const insidePlotly = Boolean(svg.closest('.plotly-graph-div'));
            const insideRequiredSection = Boolean(svg.closest(
              '#ankieterm-report-quality, #ankieterm-ai-disclosure, '
              + '#ankieterm-project-graph'
            ));
            const style = window.getComputedStyle(svg);
            const rect = svg.getBoundingClientRect();
            const opacity = Number.parseFloat(style.opacity || '1');
            const hidden = (
              svg.hidden
              || svg.getAttribute('aria-hidden') === 'true'
              || style.display === 'none'
              || style.visibility === 'hidden'
              || Number.isFinite(opacity) && opacity <= 0.001
            );
            const measurementHelper = (
              !insideRequiredSection
              && rect.right < -1000
              && rect.left < -1000
            );
            if (hidden || measurementHelper || svg.closest('defs')) {
              return;
            }
            if (!insidePlotly) {
              const width = Number.parseFloat(svg.getAttribute('width') || '');
              const height = Number.parseFloat(svg.getAttribute('height') || '');
              if (!svg.getAttribute('viewBox') && width > 0 && height > 0) {
                svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
              }
              svg.removeAttribute('width');
              svg.removeAttribute('height');
              svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
              svg.style.width = '100%';
              svg.style.maxWidth = '100%';
              svg.style.height = 'auto';
            }
          });

          const main = document.querySelector('main') || body;
          const available = Math.max(
            320,
            Math.min(PRINTABLE_PX, main.getBoundingClientRect().width || PRINTABLE_PX)
          );
          if (window.Plotly && window.Plotly.relayout) {
            for (const node of document.querySelectorAll('.js-plotly-plot')) {
              node.style.width = '100%';
              node.style.maxWidth = '100%';
              try {
                await window.Plotly.relayout(node, {
                  width: Math.floor(available),
                  autosize: false
                });
              } catch (_error) {
                try { window.Plotly.Plots.resize(node); } catch (_ignored) {}
              }
            }
          }

          window.dispatchEvent(new Event('resize'));
          await new Promise((resolve) => requestAnimationFrame(
            () => requestAnimationFrame(resolve)
          ));

          const ids = [
            'ankieterm-report-quality',
            'ankieterm-ai-disclosure',
            'ankieterm-project-graph'
          ];
          const sections = {};
          for (const id of ids) {
            const node = document.getElementById(id);
            if (!node) {
              sections[id] = {present: false};
              continue;
            }
            node.hidden = false;
            node.removeAttribute('aria-hidden');
            let current = node;
            while (current && current !== document.documentElement) {
              current.hidden = false;
              current.removeAttribute('aria-hidden');
              if (current.style) {
                current.style.display = 'block';
                current.style.visibility = 'visible';
                current.style.opacity = '1';
                current.style.maxHeight = 'none';
                current.style.maxWidth = '100%';
                current.style.minWidth = '0';
              }
              current = current.parentElement;
            }
            const rect = node.getBoundingClientRect();
            sections[id] = {
              present: true,
              width: rect.width,
              height: rect.height,
              textLength: (node.innerText || '').trim().length,
              tableRows: node.querySelectorAll('tr').length,
              svgCount: node.querySelectorAll('svg').length,
              imageCount: node.querySelectorAll(
                'img.project-graph-ui-snapshot, '
                + 'img[data-ankieterm-graph-snapshot]'
              ).length,
              loadedImageCount: Array.from(node.querySelectorAll(
                'img.project-graph-ui-snapshot, '
                + 'img[data-ankieterm-graph-snapshot]'
              )).filter((image) => (
                image.complete
                && image.naturalWidth > 0
                && image.naturalHeight > 0
              )).length,
              brokenImageCount: Array.from(node.querySelectorAll(
                'img.project-graph-ui-snapshot, '
                + 'img[data-ankieterm-graph-snapshot]'
              )).filter((image) => (
                image.complete
                && (image.naturalWidth <= 0 || image.naturalHeight <= 0)
              )).length,
            };
          }

          const visualSelector = [
            'img', 'canvas', 'svg', '.plotly-graph-div',
            '.js-plotly-plot', '.project-graph-svg',
            '.project-graph-ui-snapshot'
          ].join(',');
          const visuals = Array.from(document.querySelectorAll(visualSelector));
          const viewportLeft = body.getBoundingClientRect().left;
          const viewportRight = viewportLeft + Math.min(
            PRINTABLE_PX,
            body.getBoundingClientRect().width || PRINTABLE_PX
          );
          const requiredSelector = [
            '#ankieterm-report-quality',
            '#ankieterm-ai-disclosure',
            '#ankieterm-project-graph'
          ].join(',');
          const inspected = [];
          const ignored = [];
          visuals.forEach((node) => {
            const rect = node.getBoundingClientRect();
            const style = window.getComputedStyle(node);
            const opacity = Number.parseFloat(style.opacity || '1');
            const insideRequiredSection = Boolean(node.closest(requiredSelector));
            const fullyFarLeft = (
              rect.right < viewportLeft - PRINTABLE_PX
              && rect.left < viewportLeft - PRINTABLE_PX
            );
            const hidden = (
              node.hidden
              || node.getAttribute('aria-hidden') === 'true'
              || style.display === 'none'
              || style.visibility === 'hidden'
              || Number.isFinite(opacity) && opacity <= 0.001
              || rect.width <= 0
              || rect.height <= 0
            );
            const measurementHelper = !insideRequiredSection && fullyFarLeft;
            const item = {
              tag: node.tagName,
              className: String(node.getAttribute('class') || ''),
              width: rect.width,
              height: rect.height,
              left: rect.left,
              right: rect.right,
              overflowLeft: Math.max(0, viewportLeft - rect.left),
              overflowRight: Math.max(0, rect.right - viewportRight),
              insideRequiredSection,
              reason: hidden ? 'non-printing'
                : measurementHelper ? 'offscreen-measurement-helper' : '',
            };
            if (hidden || measurementHelper) {
              ignored.push(item);
            } else {
              inspected.push(item);
            }
          });
          const overflows = inspected.filter(
            (item) => item.overflowLeft > 1 || item.overflowRight > 1
          );

          return {
            sections,
            visualFit: {
              printableWidthPx: PRINTABLE_PX,
              visualCount: visuals.length,
              inspectedVisualCount: inspected.length,
              ignoredVisualCount: ignored.length,
              overflowCount: overflows.length,
              maxOverflowLeft: overflows.reduce(
                (value, item) => Math.max(value, item.overflowLeft), 0
              ),
              maxOverflowRight: overflows.reduce(
                (value, item) => Math.max(value, item.overflowRight), 0
              ),
              overflows: overflows.slice(0, 20),
              ignoredVisuals: ignored.slice(0, 20),
            },
          };
        }
        """
    )


def _wait_for_report_resources(
    page: Any,
    timeout_seconds: int,
) -> dict[str, Any]:
    """Wait for printable resources without hanging on one broken image.

    A historical/demo report can contain a stale optional image URL.  Waiting
    for ``naturalWidth > 0`` for *every* image makes all Playwright launchers
    consume the full timeout and prevents an otherwise valid report from
    producing a PDF.  We wait for loading to settle, preserve valid images,
    replace broken optional images with a visible diagnostic placeholder and
    continue.  The strict ProjectGraph visual is checked separately after the
    wait and still blocks the export if it is genuinely unavailable.
    """

    settle_timeout_ms = max(
        1000,
        min(timeout_seconds * 1000, 20000),
    )
    try:
        page.wait_for_function(
            """
            () => Array.from(document.images).every(
              (image) => image.complete
            )
            """,
            timeout=settle_timeout_ms,
        )
    except Exception:
        # The diagnostic pass below records images which are still pending.
        pass

    image_diagnostics = page.evaluate(
        """
        () => {
          const broken = [];
          const pending = [];
          const loaded = [];
          Array.from(document.images).forEach((image, index) => {
            const entry = {
              index,
              src: String(image.currentSrc || image.src || '').slice(0, 240),
              alt: String(image.alt || ''),
              className: String(image.className || ''),
              complete: Boolean(image.complete),
              naturalWidth: Number(image.naturalWidth || 0),
              naturalHeight: Number(image.naturalHeight || 0),
            };
            if (!image.complete) {
              pending.push(entry);
              return;
            }
            if (image.naturalWidth > 0 && image.naturalHeight > 0) {
              loaded.push(entry);
              return;
            }

            broken.push(entry);
            image.setAttribute('data-ankieterm-broken-image', 'true');
            image.style.display = 'none';
            const parent = image.parentElement;
            if (parent && !parent.querySelector(
              ':scope > .ankieterm-broken-image-note'
            )) {
              const note = document.createElement('div');
              note.className = 'ankieterm-broken-image-note';
              note.style.cssText = [
                'max-width:100%',
                'padding:8px 10px',
                'border:1px dashed #9ca3af',
                'font-size:11px',
                'color:#4b5563',
                'overflow-wrap:anywhere',
                'box-sizing:border-box'
              ].join(';');
              note.textContent = image.alt
                ? `Image unavailable during PDF export: ${image.alt}`
                : 'Optional image unavailable during PDF export.';
              image.insertAdjacentElement('afterend', note);
            }
          });
          return {
            imageCount: document.images.length,
            loadedCount: loaded.length,
            brokenCount: broken.length,
            pendingCount: pending.length,
            brokenImages: broken.slice(0, 20),
            pendingImages: pending.slice(0, 20),
          };
        }
        """
    )

    try:
        page.evaluate("() => document.fonts ? document.fonts.ready : true")
    except Exception:
        pass

    plotly_count = page.locator(".plotly-graph-div").count()
    plotly_ready = 0
    if plotly_count:
        try:
            page.wait_for_function(
                """
                () => Array.from(
                  document.querySelectorAll('.plotly-graph-div')
                ).every((node) => node.querySelector('svg.main-svg'))
                """,
                timeout=settle_timeout_ms,
            )
        except Exception:
            pass
        try:
            plotly_ready = int(
                page.locator(".plotly-graph-div svg.main-svg").count()
            )
        except Exception:
            plotly_ready = 0
        try:
            page.evaluate(
                """
                () => {
                  window.dispatchEvent(new Event('resize'));
                  if (window.Plotly && window.Plotly.Plots) {
                    document.querySelectorAll('.js-plotly-plot').forEach(
                      (node) => window.Plotly.Plots.resize(node)
                    );
                  }
                }
                """
            )
        except Exception:
            pass

    page.wait_for_timeout(900)
    return {
        "images": image_diagnostics,
        "plotly_count": plotly_count,
        "plotly_ready": plotly_ready,
    }


def _verify_pdf_semantic_parity(
    html_file: Path,
    pdf_file: Path,
    contract: dict[str, Any],
) -> dict[str, Any]:
    try:
        from pypdf import PdfReader
    except Exception as exc:
        return {
            "ok": False,
            "error": f"pypdf is required for PDF parity verification: {exc}",
        }

    try:
        reader = PdfReader(str(pdf_file))
        pdf_text = "\\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception as exc:
        return {
            "ok": False,
            "error": f"Could not extract PDF text for parity verification: {exc}",
        }

    normalised_pdf = _normalise_semantic_text(pdf_text)
    required_headings: list[str] = []
    for section_id in _REQUIRED_REPORT_SECTION_IDS:
        section = (contract.get("sections") or {}).get(section_id) or {}
        heading = str(section.get("heading") or "").strip()
        if heading:
            required_headings.append(heading)
    graph_section = (contract.get("sections") or {}).get(
        "ankieterm-project-graph"
    ) or {}
    for heading in list(graph_section.get("headings") or [])[1:]:
        if heading:
            required_headings.append(str(heading))

    missing_headings = [
        heading for heading in required_headings
        if _normalise_semantic_text(heading) not in normalised_pdf
    ]
    return {
        "ok": not missing_headings and len(reader.pages) > 0,
        "page_count": len(reader.pages),
        "required_headings": required_headings,
        "missing_headings": missing_headings,
        "pdf_text_length": len(pdf_text),
        "source_html_sha256": contract.get("source_html_sha256"),
        "pdf_sha256": _sha256(pdf_file),
    }


def _ready_result(renderer: str, pdf_file: Path) -> PdfExportResult:
    return PdfExportResult(
        status="READY",
        renderer=renderer,
        path=str(pdf_file),
        sha256=_sha256(pdf_file),
        size=pdf_file.stat().st_size,
    )


def _normalise_timeout(timeout_seconds: int | None) -> int:
    if timeout_seconds is None:
        try:
            timeout_seconds = int(os.getenv("ANKIETERM_PDF_TIMEOUT", "120"))
        except (TypeError, ValueError):
            timeout_seconds = 120
    return max(10, min(600, int(timeout_seconds)))


def _unique_paths(values: Iterable[str | Path]) -> list[Path]:
    result: list[Path] = []
    seen: set[str] = set()
    for value in values:
        if not value:
            continue
        path = Path(value).expanduser()
        try:
            key = str(path.resolve()).casefold()
        except OSError:
            key = str(path).casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(path)
    return result


def _browser_candidates() -> list[Path]:
    environment = os.environ
    candidates: list[str | Path] = []

    explicit = environment.get("ANKIETERM_CHROMIUM_BINARY")
    if explicit:
        candidates.append(explicit)

    for command in (
        "google-chrome",
        "google-chrome-stable",
        "chrome",
        "chromium",
        "chromium-browser",
        "msedge",
        "microsoft-edge",
    ):
        resolved = shutil.which(command)
        if resolved:
            candidates.append(resolved)

    if os.name == "nt":
        roots = (
            environment.get("PROGRAMFILES"),
            environment.get("PROGRAMFILES(X86)"),
            environment.get("LOCALAPPDATA"),
        )
        relatives = (
            Path("Google/Chrome/Application/chrome.exe"),
            Path("Chromium/Application/chromium.exe"),
            Path("Chromium/Application/chrome.exe"),
            Path("Microsoft/Edge/Application/msedge.exe"),
        )
        for root in roots:
            if not root:
                continue
            for relative in relatives:
                candidates.append(Path(root) / relative)

    return [path for path in _unique_paths(candidates) if path.is_file()]


def _local_asset_data_uri(path: Path) -> str:
    mime, _encoding = mimetypes.guess_type(path.name)
    mime = mime or "application/octet-stream"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _resolve_local_reference(base_dir: Path, raw: str) -> Path | None:
    value = raw.strip()
    if not value or value.startswith(
        ("data:", "http://", "https://", "//", "#", "javascript:", "mailto:")
    ):
        return None
    value = value.split("#", 1)[0].split("?", 1)[0]
    if not value:
        return None
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = base_dir / candidate
    try:
        candidate = candidate.resolve()
    except OSError:
        return None
    return candidate if candidate.is_file() else None


def _inline_local_assets(html_file: Path) -> str:
    """Inline common local assets before Playwright ``set_content``.

    Rich reports are normally self-contained already.  This pass protects
    relative images, stylesheets and scripts without navigating to file URLs.
    """

    html = html_file.read_text(encoding="utf-8", errors="replace")
    base_dir = html_file.parent

    link_pattern = re.compile(
        r"<link\b(?P<attrs>[^>]*?)href=[\"'](?P<href>[^\"']+)[\"']"
        r"(?P<tail>[^>]*)>",
        flags=re.IGNORECASE,
    )

    def replace_link(match: re.Match[str]) -> str:
        attrs = f"{match.group('attrs')} {match.group('tail')}"
        if "stylesheet" not in attrs.casefold():
            return match.group(0)
        path = _resolve_local_reference(base_dir, match.group("href"))
        if path is None:
            return match.group(0)
        try:
            css = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return match.group(0)
        return f"<style data-ankieterm-inline={json.dumps(path.name)}>{css}</style>"

    html = link_pattern.sub(replace_link, html)

    script_pattern = re.compile(
        r"<script\b(?P<attrs>[^>]*?)src=[\"'](?P<src>[^\"']+)[\"']"
        r"(?P<tail>[^>]*)>\s*</script>",
        flags=re.IGNORECASE,
    )

    def replace_script(match: re.Match[str]) -> str:
        path = _resolve_local_reference(base_dir, match.group("src"))
        if path is None:
            return match.group(0)
        try:
            source = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return match.group(0)
        return (
            f"<script data-ankieterm-inline={json.dumps(path.name)}>"
            f"{source}</script>"
        )

    html = script_pattern.sub(replace_script, html)

    attr_pattern = re.compile(
        r"(?P<prefix>\b(?:src|poster|data|href)\s*=\s*[\"'])"
        r"(?P<value>[^\"']+)(?P<suffix>[\"'])",
        flags=re.IGNORECASE,
    )

    def replace_attribute(match: re.Match[str]) -> str:
        path = _resolve_local_reference(base_dir, match.group("value"))
        if path is None:
            return match.group(0)
        try:
            uri = _local_asset_data_uri(path)
        except OSError:
            return match.group(0)
        return f"{match.group('prefix')}{uri}{match.group('suffix')}"

    html = attr_pattern.sub(replace_attribute, html)
    return html


def _playwright_launchers(playwright: Any) -> list[tuple[str, Callable[[], Any]]]:
    launchers: list[tuple[str, Callable[[], Any]]] = []

    # Bundled Chromium is the preferred backend. It is not tied to the user's
    # managed Chrome/Edge policies.
    launchers.append(
        (
            "bundled-chromium",
            lambda: playwright.chromium.launch(headless=True),
        )
    )

    # Branded channels can work without downloading a browser. They remain
    # secondary because enterprise policies may affect them.
    for channel in ("chrome", "msedge"):
        launchers.append(
            (
                f"channel-{channel}",
                lambda channel=channel: playwright.chromium.launch(
                    channel=channel,
                    headless=True,
                ),
            )
        )

    for executable in _browser_candidates():
        args: list[str] = []
        if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() == 0:
            args.append("--no-sandbox")
        launchers.append(
            (
                f"executable-{executable.name}",
                lambda executable=executable, args=args: playwright.chromium.launch(
                    executable_path=str(executable),
                    headless=True,
                    args=args,
                ),
            )
        )
    return launchers


def _render_with_playwright(
    html_file: Path,
    pdf_file: Path,
    timeout_seconds: int,
    *,
    require_final_report: bool = False,
) -> PdfExportResult:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        return PdfExportResult(
            status="FAILED",
            renderer="playwright",
            error=(
                f"Playwright is not available: {exc}. "
                "Install it with 'python -m pip install playwright' and "
                "'python -m playwright install --only-shell chromium'."
            ),
        )

    html = _inline_local_assets(html_file)
    errors: list[str] = []

    try:
        with sync_playwright() as playwright:
            for name, launch in _playwright_launchers(playwright):
                pdf_file.unlink(missing_ok=True)
                browser = None
                try:
                    browser = launch()
                    page = browser.new_page(
                        viewport={"width": 794, "height": 1123},
                        device_scale_factor=1,
                    )
                    page.set_default_timeout(timeout_seconds * 1000)
                    page.set_content(
                        html,
                        wait_until="load",
                        timeout=timeout_seconds * 1000,
                    )
                    if require_final_report:
                        dom_diagnostics = _prepare_playwright_report_dom(page)
                        missing_dom = [
                            section_id
                            for section_id in _REQUIRED_REPORT_SECTION_IDS
                            if not (
                                dom_diagnostics.get("sections", {}).get(section_id)
                                or {}
                            ).get("present")
                        ]
                        graph_dom = (
                            dom_diagnostics.get("sections", {}).get(
                                "ankieterm-project-graph"
                            )
                            or {}
                        )
                        graph_visual_count = int(
                            graph_dom.get("svgCount") or 0
                        ) + int(graph_dom.get("imageCount") or 0)
                        if missing_dom or graph_visual_count < 1:
                            raise RuntimeError(
                                "Final report DOM is incomplete before PDF "
                                "rendering: "
                                f"missing={missing_dom}, graph={graph_dom}"
                            )
                    resource_diagnostics = _wait_for_report_resources(
                        page,
                        timeout_seconds,
                    )
                    if require_final_report:
                        dom_diagnostics = _prepare_playwright_report_dom(page)
                        graph_dom = (
                            dom_diagnostics.get("sections", {}).get(
                                "ankieterm-project-graph"
                            )
                            or {}
                        )
                        graph_loaded_visuals = int(
                            graph_dom.get("svgCount") or 0
                        ) + int(graph_dom.get("loadedImageCount") or 0)
                        if graph_loaded_visuals < 1:
                            raise RuntimeError(
                                "The final ProjectGraph visual did not load "
                                "for PDF export: "
                                + json.dumps(
                                    {
                                        "graph": graph_dom,
                                        "resources": resource_diagnostics,
                                    },
                                    ensure_ascii=False,
                                    default=str,
                                )
                            )
                        visual_fit = dict(dom_diagnostics.get("visualFit") or {})
                        if int(visual_fit.get("overflowCount") or 0) > 0:
                            raise RuntimeError(
                                "Final report visuals exceed the A4 printable width: "
                                + json.dumps(visual_fit, ensure_ascii=False, default=str)
                            )
                    page.emulate_media(media="screen")
                    page.wait_for_timeout(350)

                    options: dict[str, Any] = {
                        "path": str(pdf_file),
                        "format": "A4",
                        "print_background": True,
                        "prefer_css_page_size": True,
                        "display_header_footer": False,
                    }
                    try:
                        page.pdf(**options, tagged=True, outline=True)
                    except TypeError:
                        page.pdf(**options)

                    if _valid_pdf(pdf_file):
                        ready = _ready_result(f"playwright:{name}", pdf_file)
                        if require_final_report:
                            ready.parity_details = {
                                "dom_diagnostics": dom_diagnostics,
                                "resource_diagnostics": resource_diagnostics,
                            }
                        return ready
                    errors.append(
                        f"{name}: page.pdf returned without a valid PDF."
                    )
                except Exception as exc:
                    errors.append(f"{name}: {exc.__class__.__name__}: {exc}")
                finally:
                    if browser is not None:
                        try:
                            browser.close()
                        except Exception:
                            pass
    except Exception as exc:
        errors.append(f"Playwright startup: {exc.__class__.__name__}: {exc}")

    pdf_file.unlink(missing_ok=True)
    return PdfExportResult(
        status="FAILED",
        renderer="playwright",
        error="\n".join(errors)[-12000:],
    )


def _windows_weasyprint_dll_dirs(environment: dict[str, str]) -> list[Path]:
    if os.name != "nt":
        return []

    explicit = environment.get("WEASYPRINT_DLL_DIRECTORIES", "")
    candidates: list[str | Path] = [
        item for item in explicit.split(os.pathsep) if item.strip()
    ]
    conda_prefix = environment.get("CONDA_PREFIX")
    if conda_prefix:
        candidates.append(Path(conda_prefix) / "Library" / "bin")
    candidates.append(Path(sys.prefix) / "Library" / "bin")
    candidates.append(Path(r"C:\msys64\mingw64\bin"))

    return [
        path
        for path in _unique_paths(candidates)
        if path.is_dir()
        and any(
            (path / name).is_file()
            for name in (
                "libgobject-2.0-0.dll",
                "libpango-1.0-0.dll",
                "libpangocairo-1.0-0.dll",
            )
        )
    ]


def _weasyprint_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment.setdefault("PYTHONUTF8", "1")
    environment.setdefault("PYTHONIOENCODING", "utf-8")

    dll_dirs = _windows_weasyprint_dll_dirs(environment)
    if dll_dirs:
        environment["WEASYPRINT_DLL_DIRECTORIES"] = os.pathsep.join(
            str(path) for path in dll_dirs
        )

    path_parts = [
        part
        for part in environment.get("PATH", "").split(os.pathsep)
        if part and "tesseract-ocr" not in part.casefold()
    ]
    environment["PATH"] = os.pathsep.join(
        [*(str(path) for path in dll_dirs), *path_parts]
    )
    return environment


def _render_with_weasyprint(
    html_file: Path,
    pdf_file: Path,
    timeout_seconds: int,
) -> PdfExportResult:
    script = (
        "import sys; "
        "from weasyprint import HTML; "
        "HTML(filename=sys.argv[1], base_url=sys.argv[3]).write_pdf(sys.argv[2])"
    )
    try:
        completed = subprocess.run(
            [
                sys.executable,
                "-c",
                script,
                str(html_file),
                str(pdf_file),
                str(html_file.parent),
            ],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            env=_weasyprint_environment(),
        )
    except subprocess.TimeoutExpired:
        pdf_file.unlink(missing_ok=True)
        return PdfExportResult(
            status="FAILED",
            renderer="weasyprint",
            error=f"PDF rendering exceeded {timeout_seconds} seconds.",
        )
    except OSError as exc:
        pdf_file.unlink(missing_ok=True)
        return PdfExportResult(
            status="FAILED",
            renderer="weasyprint",
            error=str(exc),
        )

    if completed.returncode != 0 or not _valid_pdf(pdf_file):
        error = "\n".join(
            part.strip()
            for part in (completed.stdout, completed.stderr)
            if part and part.strip()
        )
        pdf_file.unlink(missing_ok=True)
        return PdfExportResult(
            status="FAILED",
            renderer="weasyprint",
            error=error[:6000]
            or f"WeasyPrint exited with code {completed.returncode}.",
        )
    return _ready_result("weasyprint", pdf_file)


def _wait_for_pdf(
    candidates: Iterable[Path],
    *,
    timeout_seconds: float,
) -> Path | None:
    deadline = time.monotonic() + max(1.0, timeout_seconds)
    paths = _unique_paths(candidates)
    while time.monotonic() < deadline:
        for candidate in paths:
            if _valid_pdf(candidate):
                return candidate
        time.sleep(0.2)
    return next((path for path in paths if _valid_pdf(path)), None)


def _copy_rendered_pdf(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if source.resolve() == destination.resolve():
        return
    temporary = destination.with_suffix(destination.suffix + ".copying")
    temporary.unlink(missing_ok=True)
    shutil.copy2(source, temporary)
    os.replace(temporary, destination)


def _render_with_browser_cli(
    html_file: Path,
    pdf_file: Path,
    timeout_seconds: int,
) -> PdfExportResult:
    browsers = _browser_candidates()
    if not browsers:
        return PdfExportResult(
            status="FAILED",
            renderer="browser-cli",
            error="No Chrome, Chromium or Microsoft Edge executable was found.",
        )

    errors: list[str] = []
    for browser in browsers:
        with tempfile.TemporaryDirectory(
            prefix="ankieterm-pdf-cli-"
        ) as temporary_value:
            temporary = Path(temporary_value)
            render_dir = temporary / "render"
            profile_dir = temporary / "profile"
            render_dir.mkdir()
            profile_dir.mkdir()
            output = render_dir / "output.pdf"
            command = [
                str(browser),
                "--headless=new",
                "--disable-gpu",
                "--no-first-run",
                "--no-default-browser-check",
                f"--user-data-dir={profile_dir}",
                "--no-pdf-header-footer",
                "--print-to-pdf",
                html_file.as_uri(),
            ]
            try:
                completed = subprocess.run(
                    command,
                    cwd=render_dir,
                    check=False,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout_seconds + 20,
                )
            except Exception as exc:
                errors.append(f"{browser.name}: {exc}")
                continue

            rendered = _wait_for_pdf(
                [output, *render_dir.rglob("*.pdf")],
                timeout_seconds=min(15.0, timeout_seconds / 2),
            )
            if rendered is not None:
                _copy_rendered_pdf(rendered, pdf_file)
                if _valid_pdf(pdf_file):
                    return _ready_result(
                        f"browser-cli:{browser.name}",
                        pdf_file,
                    )
            errors.append(
                f"{browser.name}: exit {completed.returncode}; no valid PDF. "
                f"{completed.stdout[-500:]} {completed.stderr[-500:]}"
            )

    pdf_file.unlink(missing_ok=True)
    return PdfExportResult(
        status="FAILED",
        renderer="browser-cli",
        error="\n".join(errors)[-6000:],
    )


def _playwright_diagnostics() -> dict[str, Any]:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        return {
            "installed": False,
            "ready": False,
            "renderer": "",
            "error": str(exc),
        }

    errors: list[str] = []
    try:
        with sync_playwright() as playwright:
            for name, launch in _playwright_launchers(playwright):
                browser = None
                try:
                    browser = launch()
                    return {
                        "installed": True,
                        "ready": True,
                        "renderer": name,
                        "error": "",
                    }
                except Exception as exc:
                    errors.append(f"{name}: {exc}")
                finally:
                    if browser is not None:
                        try:
                            browser.close()
                        except Exception:
                            pass
    except Exception as exc:
        errors.append(str(exc))
    return {
        "installed": True,
        "ready": False,
        "renderer": "",
        "error": "\n".join(errors)[-6000:],
    }


def pdf_renderer_diagnostics() -> dict[str, Any]:
    weasy_environment = _weasyprint_environment()
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import weasyprint; print(weasyprint.__version__)",
            ],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            env=weasy_environment,
        )
        weasyprint = {
            "ready": result.returncode == 0,
            "version": result.stdout.strip() if result.returncode == 0 else "",
            "error": result.stderr.strip() if result.returncode != 0 else "",
            "dll_directories": weasy_environment.get(
                "WEASYPRINT_DLL_DIRECTORIES", ""
            ),
        }
    except Exception as exc:
        weasyprint = {
            "ready": False,
            "version": "",
            "error": str(exc),
            "dll_directories": weasy_environment.get(
                "WEASYPRINT_DLL_DIRECTORIES", ""
            ),
        }

    playwright = _playwright_diagnostics()
    browsers = [str(path) for path in _browser_candidates()]
    return {
        "preference": os.getenv("ANKIETERM_PDF_RENDERER", "auto"),
        "playwright": playwright,
        "weasyprint": weasyprint,
        "chromium_browsers": browsers,
        "ready": bool(
            playwright["ready"]
            or weasyprint["ready"]
            or browsers
        ),
    }


def render_final_html_pdf(
    html_path: str | Path,
    *,
    timeout_seconds: int | None = None,
    require_final_report: bool = False,
) -> PdfExportResult:
    """Render HTML to PDF.

    ``require_final_report=False`` is the generic renderer contract used by
    smoke tests and other valid HTML documents. ``True`` enables the strict
    Ankieterm final-report contract: quality, AI disclosure, ProjectGraph,
    lineage-related headings and semantic PDF parity must all be present.
    """

    html_file = Path(html_path).resolve()
    pdf_file = html_file.with_suffix(".pdf")
    try:
        pdf_file.unlink(missing_ok=True)
    except PermissionError as exc:
        return PdfExportResult(
            status="FAILED",
            renderer="none",
            error=(
                "The existing PDF is open or locked by another process: "
                f"{pdf_file}. Close the PDF preview and retry. ({exc})"
            ),
        )

    if not html_file.is_file():
        return PdfExportResult(
            status="FAILED",
            renderer="none",
            error=f"HTML report does not exist: {html_file}",
        )

    source_html_sha256 = _sha256(html_file)
    if require_final_report:
        contract = _final_html_contract(html_file)
        if not contract.get("ok"):
            pdf_file.unlink(missing_ok=True)
            return PdfExportResult(
                status="FAILED",
                renderer="none",
                error=(
                    "Final HTML is incomplete and cannot be exported with "
                    "parity: "
                    + ", ".join(
                        str(item)
                        for item in contract.get("problems") or []
                    )
                ),
                source_html_sha256=source_html_sha256,
                parity_status="FAILED",
                parity_details=contract,
            )
    else:
        contract = {
            "ok": True,
            "mode": "generic-html",
            "problems": [],
            "sections": {},
            "source_html_sha256": source_html_sha256,
        }

    timeout = _normalise_timeout(timeout_seconds)
    preference = os.getenv("ANKIETERM_PDF_RENDERER", "auto").strip().casefold()
    aliases = {
        "browser": "browser-cli",
        "chromium": "browser-cli",
    }
    preference = aliases.get(preference, preference)
    allowed = {"auto", "playwright", "weasyprint", "browser-cli"}
    if preference not in allowed:
        preference = "auto"

    if preference == "auto":
        attempts = (
            [
                _render_with_playwright,
                _render_with_weasyprint,
                _render_with_browser_cli,
            ]
            if os.name == "nt"
            else [
                _render_with_weasyprint,
                _render_with_playwright,
                _render_with_browser_cli,
            ]
        )
    else:
        attempts = {
            "playwright": [_render_with_playwright],
            "weasyprint": [_render_with_weasyprint],
            "browser-cli": [_render_with_browser_cli],
        }[preference]

    errors: list[str] = []
    for renderer in attempts:
        if renderer is _render_with_playwright:
            result = renderer(
                html_file,
                pdf_file,
                timeout,
                require_final_report=require_final_report,
            )
        else:
            result = renderer(html_file, pdf_file, timeout)

        if result.status != "READY":
            errors.append(f"[{result.renderer}]\n{result.error}")
            continue

        result.source_html_sha256 = source_html_sha256
        if not require_final_report:
            result.parity_status = "NOT_REQUIRED"
            result.parity_details = contract
            return result

        parity = _verify_pdf_semantic_parity(
            html_file,
            Path(str(result.path)),
            contract,
        )
        if parity.get("ok"):
            result.parity_status = "PASS"
            renderer_details = dict(result.parity_details or {})
            result.parity_details = {
                "html_contract": contract,
                "pdf_semantic_parity": parity,
                **renderer_details,
            }
            return result

        Path(str(result.path)).unlink(missing_ok=True)
        errors.append(
            f"[{result.renderer}] PDF semantic parity failed: "
            + json.dumps(parity, ensure_ascii=False, default=str)
        )

    return PdfExportResult(
        status="FAILED",
        renderer="none",
        source_html_sha256=source_html_sha256,
        parity_status="FAILED" if require_final_report else "NOT_REQUIRED",
        parity_details=contract,
        error=(
            "No rich PDF renderer succeeded.\n\n"
            + "\n\n".join(errors)
            + "\n\nRecommended Windows setup:\n"
            "python -m pip install playwright\n"
            "python -m playwright install --only-shell chromium"
        )[:20000],
    )


def _update_manifest(artifacts: Any, result: PdfExportResult) -> None:
    manifest_path = Path(artifacts.manifest)
    if not manifest_path.is_file():
        return
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return

    artifact_map = dict(payload.get("artifacts") or {})
    artifact_map["html"] = Path(artifacts.html).name
    artifact_map["pdf"] = Path(result.path).name if result.path else None
    payload["artifacts"] = artifact_map
    payload["final_export"] = {
        "html_sha256": _sha256(Path(artifacts.html)),
        "source_html_sha256": result.source_html_sha256,
        "parity_status": result.parity_status,
        "parity_details": result.parity_details,
        "pdf": result.as_dict(),
    }
    manifest_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _rebuild_bundle(artifacts: Any) -> None:
    report_dir = Path(artifacts.directory)
    bundle_path = Path(artifacts.bundle)
    bundle_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = bundle_path.with_suffix(bundle_path.suffix + ".tmp")
    temporary.unlink(missing_ok=True)
    with zipfile.ZipFile(
        temporary,
        "w",
        compression=zipfile.ZIP_DEFLATED,
    ) as archive:
        for path in sorted(report_dir.rglob("*")):
            if path.is_file():
                archive.write(path, arcname=path.relative_to(report_dir))
    os.replace(temporary, bundle_path)


def finalize_rich_report_exports(
    artifacts: Any,
    *,
    generate_pdf: bool = True,
) -> PdfExportResult:
    old_pdf = (
        Path(artifacts.pdf)
        if getattr(artifacts, "pdf", None)
        else Path(artifacts.html).with_suffix(".pdf")
    )
    if generate_pdf:
        result = render_final_html_pdf(
            artifacts.html,
            require_final_report=True,
        )
        artifacts.pdf = Path(result.path) if result.path else None
    else:
        old_pdf.unlink(missing_ok=True)
        artifacts.pdf = None
        result = PdfExportResult(status="DISABLED", renderer="none")

    _update_manifest(artifacts, result)
    _rebuild_bundle(artifacts)
    return result


__all__ = [
    "PdfExportResult",
    "finalize_rich_report_exports",
    "pdf_renderer_diagnostics",
    "render_final_html_pdf",
]
