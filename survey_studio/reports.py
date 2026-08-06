from __future__ import annotations

import base64
import html
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from uuid import uuid4

import pandas as pd
from jinja2 import BaseLoader, Environment, select_autoescape

from core.telemetry import operation, set_object_status
from core.version import (
    APP_AUTHOR,
    APP_AUTHOR_EMAIL,
    APP_NAME,
    APP_RELEASE_DATE,
    APP_VERSION,
)

from .charts import REPORT_PALETTE, ChartService, style_plotly_traces
from .domain import (
    DEFAULT_REPORT_SECTIONS,
    EvaluatorProfile,
    NarrativePlan,
    ReportSection,
    ReportSpec,
    ReportTemplate,
    ReportTextContent,
    UserProfile,
)
from .report_design import content_from_narrative, resolve_content_tokens
from .report_themes import get_report_theme, normalize_report_theme
from .repository import StudioRepository
from .storage import AtomicJsonStore, WorkspacePaths, utc_now

_KALEIDO_EXPORT_LOCK = threading.Lock()
_KALEIDO_EXPORT_AVAILABLE: bool | None = None

REPORTS_ROOT = Path(__file__).resolve().parents[1]
REPORT_MONOGRAM_FILENAME = "ankieterm_monogram.png"
REPORT_MONOGRAM_PATH = (
    REPORTS_ROOT / "assets" / "branding" / REPORT_MONOGRAM_FILENAME
)


@cache
def _report_monogram_data_uri() -> str:
    try:
        raw = REPORT_MONOGRAM_PATH.read_bytes()
    except OSError:
        return ""
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


def _copy_report_monogram(report_dir: Path) -> Path | None:
    if not REPORT_MONOGRAM_PATH.is_file():
        return None
    target = report_dir / "images" / REPORT_MONOGRAM_FILENAME
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPORT_MONOGRAM_PATH, target)
    return target


def _display_datetime(value: Any) -> str:
    """Return a human-friendly report timestamp without the ISO ``T``."""

    raw = str(value or "").strip()
    if not raw:
        return ""

    normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return re.sub(r"(?<=\d)T(?=\d)", " ", raw).removesuffix("Z")

    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC)
    return parsed.strftime("%Y-%m-%d %H:%M:%S")


_ISO_T_TIMESTAMP_RE = re.compile(
    r"(?<!\d)"
    r"(?P<date>\d{4}-\d{2}-\d{2})"
    r"[Tt]"
    r"(?P<time>\d{2}:\d{2}:\d{2})"
    r"(?:\.\d+)?"
    r"(?:Z|[+-]\d{2}:?\d{2})?"
    r"(?!\d)"
)
_HIDDEN_TIMESTAMP_TAGS = frozenset(
    {"script", "style", "template", "noscript"}
)


def _humanize_iso_timestamp_match(match: re.Match[str]) -> str:
    return f"{match.group('date')} {match.group('time')}"


class _VisibleTimestampRewriter(HTMLParser):
    """Rewrite visible ISO timestamps without touching JS/CSS payloads."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.parts: list[str] = []
        self.visible_matches: list[str] = []
        self._hidden_depth = 0

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        self.parts.append(self.get_starttag_text())
        if tag.casefold() in _HIDDEN_TIMESTAMP_TAGS:
            self._hidden_depth += 1

    def handle_startendtag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        self.parts.append(self.get_starttag_text())

    def handle_endtag(self, tag: str) -> None:
        self.parts.append(f"</{tag}>")
        if tag.casefold() in _HIDDEN_TIMESTAMP_TAGS and self._hidden_depth:
            self._hidden_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._hidden_depth:
            self.parts.append(data)
            return
        self.visible_matches.extend(
            match.group(0) for match in _ISO_T_TIMESTAMP_RE.finditer(data)
        )
        self.parts.append(
            _ISO_T_TIMESTAMP_RE.sub(_humanize_iso_timestamp_match, data)
        )

    def handle_entityref(self, name: str) -> None:
        self.parts.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self.parts.append(f"&#{name};")

    def handle_comment(self, data: str) -> None:
        self.parts.append(f"<!--{data}-->")

    def handle_decl(self, decl: str) -> None:
        self.parts.append(f"<!{decl}>")

    def handle_pi(self, data: str) -> None:
        self.parts.append(f"<?{data}>")

    def unknown_decl(self, data: str) -> None:
        self.parts.append(f"<![{data}]>")


def _humanize_visible_html_timestamps(
    source: str,
) -> tuple[str, tuple[str, ...]]:
    parser = _VisibleTimestampRewriter()
    parser.feed(source)
    parser.close()
    return "".join(parser.parts), tuple(parser.visible_matches)


@dataclass(slots=True)
class ReportArtifacts:
    report_id: str
    directory: Path
    html: Path
    markdown: Path
    docx: Path | None
    xlsx: Path | None
    pdf: Path | None
    manifest: Path
    bundle: Path

    def as_dict(self) -> dict[str, str | None]:
        return {
            "report_id": self.report_id,
            "directory": str(self.directory),
            "html": str(self.html),
            "markdown": str(self.markdown),
            "docx": str(self.docx) if self.docx else None,
            "xlsx": str(self.xlsx) if self.xlsx else None,
            "pdf": str(self.pdf) if self.pdf else None,
            "manifest": str(self.manifest),
            "bundle": str(self.bundle),
        }


_HTML_TEMPLATE = r"""<!doctype html>
<html lang="{{ language }}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{ title }}</title>
<style>
:root {
  --ink:#172033; --muted:#5b677a; --line:#d9e2ee; --paper:#fff; --wash:#eef4fb;
  --accent:#2563eb; --accent-2:#0d9488; --accent-3:#f59e0b; --accent-4:#e11d48;
  --violet:#7c3aed; --green:#16a34a;
}
* { box-sizing:border-box; }
body { margin:0; font-family:Inter,Segoe UI,Arial,sans-serif; color:var(--ink); background:linear-gradient(145deg,#eef4fb 0%,#f8fafc 52%,#eefbf8 100%); line-height:1.55; }
.report { max-width:1180px; margin:32px auto; background:var(--paper); padding:52px 64px 72px; box-shadow:0 12px 42px rgba(20,35,55,.12); border-radius:18px; overflow:hidden; }
.cover { position:relative; overflow:hidden; margin:-52px -64px 36px; padding:48px 64px 42px; color:#fff; background:linear-gradient(110deg,#1d4ed8 0%,#2563eb 45%,#0d9488 100%); }
.cover::before { content:""; position:absolute; right:18px; top:8px; width:230px; height:150px; opacity:.20; background-image:radial-gradient(rgba(255,255,255,.58) 1.2px,transparent 1.2px); background-size:16px 16px; }
.cover::after { content:""; position:absolute; right:-108px; top:-125px; width:410px; height:410px; border-radius:50%; background:rgba(104,225,227,.18); }
.cover-title { position:relative; z-index:2; }
.cover-title h1 { max-width:none; font-size:3.05rem; letter-spacing:-.03em; margin:.35rem 0 0; }
.cover-grid { position:relative; z-index:2; display:grid; grid-template-columns:minmax(0,1fr) 360px; gap:52px; align-items:center; margin-top:34px; }
.cover-grid.no-brand { grid-template-columns:1fr; }
.cover-text { min-width:0; }
.cover-description { position:relative; z-index:2; max-width:none; margin:30px 0 0; font-size:1.22rem; line-height:1.55; color:rgba(255,255,255,.92); }
.cover-rule { width:150px; height:4px; margin:0 0 24px; border-radius:999px; background:linear-gradient(90deg,#2f8cff,#45d0d9); }
.cover-brand { position:relative; z-index:3; width:340px; height:340px; display:flex; align-items:center; justify-content:center; padding:0; margin:0 auto; background:transparent; border:0; border-radius:0; box-shadow:none; overflow:visible; }
.cover-brand::before { content:""; position:absolute; inset:-18px; border-radius:50%; background:radial-gradient(circle at center,rgba(126,238,240,.10) 0%,rgba(126,238,240,.18) 56%,rgba(126,238,240,0) 78%); }
.cover-brand img { position:relative; display:block; width:100%; height:100%; max-width:none; max-height:none; object-fit:contain; padding:0; margin:0; background:transparent; border:0; border-radius:0; box-shadow:none; filter:drop-shadow(0 12px 18px rgba(4,16,42,.30)); }
.cover .muted,.cover .meta { color:rgba(255,255,255,.88); }
.cover .meta strong { color:#fff; }
/* ankieterm-stacked-cover-metadata-v2 */
.cover-metadata { display:grid; grid-template-columns:1fr; gap:7px; color:rgba(255,255,255,.90); font-size:.90rem; line-height:1.32; }
.cover-metadata-row { display:grid; grid-template-columns:126px minmax(0,1fr); gap:10px; align-items:baseline; }
.cover-metadata-label { color:#fff; font-weight:700; white-space:nowrap; }
.cover-metadata-value { min-width:0; overflow-wrap:anywhere; }
h1 { font-size:2.35rem; margin:.2rem 0 .5rem; line-height:1.16; }
h2 { margin-top:2.1rem; padding-bottom:.42rem; border-bottom:2px solid #dce8fb; color:#173b76; }
h3 { margin-top:1.4rem; }
.meta,.muted { color:var(--muted); }
.cards { display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:14px; margin:20px 0; }
.card { border:1px solid var(--line); border-radius:14px; padding:16px 18px; background:#fff; box-shadow:0 4px 14px rgba(30,64,120,.06); border-top:5px solid var(--accent); }
.card:nth-child(2) { border-top-color:var(--accent-2); background:#f0fdfa; }
.card:nth-child(3) { border-top-color:var(--accent-3); background:#fffbeb; }
.card:nth-child(4) { border-top-color:var(--accent-4); background:#fff1f2; }
.card:nth-child(5) { border-top-color:var(--violet); background:#f5f3ff; }
.card .value { display:block; font-size:1.55rem; font-weight:700; }
.card .label { color:var(--muted); font-size:.88rem; }
table { width:100%; border-collapse:collapse; margin:16px 0 26px; font-size:.92rem; }
th,td { border-bottom:1px solid var(--line); text-align:left; padding:8px 9px; vertical-align:top; }
th { background:#eaf2ff; color:#173b76; position:sticky; top:0; }
tbody tr:nth-child(even) { background:#f8fbff; }
.figure { margin:28px 0 38px; padding:18px; border:1px solid #dce8f5; border-radius:16px; background:linear-gradient(180deg,#ffffff 0%,#f8fbff 100%); page-break-inside:avoid; }
.interactive-chart { display:block; }
.static-chart { display:none; width:100%; max-width:1100px; height:auto; margin:10px auto; }
.figure-note { margin-top:8px; color:var(--muted); font-size:.9rem; }
.callout { padding:16px 18px; border-left:5px solid var(--accent); background:linear-gradient(110deg,#eff6ff,#f0fdfa); margin:16px 0; border-radius:0 12px 12px 0; }
.interpretation { padding:20px 22px; border:1px solid #c4b5fd; border-left:6px solid var(--violet); border-radius:14px; background:linear-gradient(120deg,#f5f3ff,#eef8ff); }
.interpretation h2 { margin-top:0; color:#5b21b6; border-bottom-color:#ddd6fe; }
.evaluator { padding:20px 22px; border:1px solid #99f6e4; border-left:6px solid var(--accent-2); border-radius:14px; background:linear-gradient(120deg,#ecfeff,#f0fdfa); }
.evaluator-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:10px; margin:12px 0; }
.evaluator-meta { padding:10px 12px; border-radius:10px; background:rgba(255,255,255,.72); border:1px solid #ccfbf1; }
.risk { padding:14px 18px; border-left:5px solid var(--accent-3); background:#fffbeb; border-radius:0 12px 12px 0; }
.editable-text,.callout,.custom-plain,.custom-callout,.custom-warning,.custom-quote,footer { white-space:pre-wrap; }
.custom-callout { padding:16px 18px; border-left:5px solid var(--accent-2); background:#f0fdfa; border-radius:0 12px 12px 0; }
.custom-warning { padding:16px 18px; border-left:5px solid var(--accent-3); background:#fffbeb; border-radius:0 12px 12px 0; }
.custom-quote { padding:16px 18px; border-left:5px solid var(--violet); background:#f5f3ff; font-style:italic; border-radius:0 12px 12px 0; }
.badge { display:inline-block; margin-left:8px; padding:3px 9px; border-radius:999px; font-size:.72rem; font-weight:700; letter-spacing:.03em; vertical-align:middle; color:#fff; background:linear-gradient(90deg,#7c3aed,#2563eb); }
ul { padding-left:1.3rem; }
footer { margin-top:50px; padding-top:18px; border-top:1px solid var(--line); color:var(--muted); font-size:.82rem; }
.software-credit { margin-top:.55rem; font-size:.76rem; opacity:.82; }

/* Theme variants. The semantic structure of a report stays identical; only
   presentation density, typography and emphasis change. */
body.theme-executive { --accent:#0f3d78; --accent-2:#0f766e; --ink:#102033; --wash:#e8eef6; background:linear-gradient(145deg,#dfe7f1,#f4f7fb); }
body.theme-executive .cover { background:linear-gradient(125deg,#081f3d 0%,#0f3d78 55%,#0f766e 100%); padding-top:58px; }
body.theme-executive h1 { font-size:2.65rem; letter-spacing:-.025em; }
body.theme-executive h2 { color:#0f3d78; border-bottom:3px solid #b9cbe0; text-transform:none; }
body.theme-executive .card { border-radius:8px; box-shadow:none; border-top-width:7px; }
body.theme-executive .callout { border-left-width:8px; background:#edf3fa; }

body.theme-minimal { --accent:#334155; --accent-2:#475569; --ink:#111827; --muted:#64748b; --line:#e5e7eb; background:#f8fafc; }
body.theme-minimal .report { box-shadow:none; border:1px solid #e5e7eb; border-radius:4px; padding:48px 58px 64px; }
body.theme-minimal .cover { color:#111827; background:#fff; border-bottom:3px solid #334155; margin:-48px -58px 32px; padding:36px 58px 28px; }
body.theme-minimal .cover .muted,body.theme-minimal .cover .meta { color:#64748b; }
body.theme-minimal .cover::after { display:none; }
body.theme-minimal h2 { color:#111827; border-bottom:1px solid #d1d5db; }
body.theme-minimal .card,body.theme-minimal .figure { box-shadow:none; background:#fff; border-radius:4px; }
body.theme-minimal .card { border-top:1px solid #d1d5db; }
body.theme-minimal .callout,body.theme-minimal .interpretation,body.theme-minimal .evaluator { background:#f8fafc; border-radius:3px; }

body.theme-academic { --accent:#5b3a29; --accent-2:#6b7280; --ink:#241a14; --muted:#6b625d; --line:#d8d0c7; --paper:#fffdf8; --wash:#f4f1eb; background:#f4f1eb; font-family:Georgia,'Times New Roman',serif; }
body.theme-academic .report { max-width:980px; background:#fffdf8; box-shadow:0 6px 24px rgba(70,50,35,.10); border-radius:2px; }
body.theme-academic .cover { color:#241a14; background:#fffdf8; border-top:10px solid #5b3a29; border-bottom:1px solid #cfc3b7; }
body.theme-academic .cover .muted,body.theme-academic .cover .meta { color:#6b625d; }
body.theme-academic .cover::after { display:none; }
body.theme-academic h1,body.theme-academic h2,body.theme-academic h3 { font-family:Georgia,'Times New Roman',serif; }
body.theme-academic h1 { font-size:2.15rem; }
body.theme-academic h2 { color:#352116; border-bottom:1px solid #b8a89b; }
body.theme-academic .cards { grid-template-columns:repeat(auto-fit,minmax(180px,1fr)); }
body.theme-academic .card { box-shadow:none; border-radius:0; border-top:3px double #5b3a29; background:#fffdf8 !important; }
body.theme-academic th { background:#ece5dc; color:#352116; }
body.theme-academic tbody tr:nth-child(even) { background:#faf6ef; }
body.theme-academic .figure { border-radius:0; background:#fffdf8; }

body.theme-storytelling { --accent:#c2410c; --accent-2:#a16207; --accent-3:#d97706; --violet:#9a3412; --ink:#3b2418; --muted:#80604f; --line:#ead8c8; background:linear-gradient(145deg,#fff7ed,#fffbeb); }
body.theme-storytelling .report { background:#fffcf7; }
body.theme-storytelling .cover { background:linear-gradient(120deg,#7c2d12,#c2410c 58%,#a16207); }
body.theme-storytelling h1,body.theme-storytelling h2,body.theme-storytelling h3 { font-family:Georgia,'Times New Roman',serif; }
body.theme-storytelling h2 { color:#7c2d12; border-bottom-color:#fed7aa; }
body.theme-storytelling .callout { background:linear-gradient(110deg,#fff7ed,#fef3c7); }
body.theme-storytelling .figure { background:linear-gradient(180deg,#fff,#fff7ed); border-color:#fed7aa; }
body.theme-storytelling .custom-quote { font-size:1.08rem; line-height:1.7; }

body.theme-operational { --accent:#0369a1; --accent-2:#0f766e; --ink:#0f2533; --muted:#526b78; --line:#cbdde6; background:#eaf4f8; font-size:14px; }
body.theme-operational .report { max-width:1320px; padding:38px 46px 54px; border-radius:8px; }
body.theme-operational .cover { margin:-38px -46px 24px; padding:34px 46px 24px; background:linear-gradient(110deg,#0c4a6e,#0369a1,#0f766e); }
body.theme-operational h1 { font-size:2rem; }
body.theme-operational h2 { margin-top:1.45rem; font-size:1.28rem; color:#0c4a6e; }
body.theme-operational .cards { gap:8px; margin:12px 0; }
body.theme-operational .card { border-radius:6px; padding:11px 13px; box-shadow:none; }
body.theme-operational table { font-size:.82rem; margin:10px 0 18px; }
body.theme-operational th,body.theme-operational td { padding:6px 7px; }
body.theme-operational .figure { margin:18px 0 24px; padding:12px; border-radius:8px; }

body.theme-public { --accent:#005ea8; --accent-2:#00703c; --ink:#0b0c0c; --muted:#505a5f; --line:#b1b4b6; background:#f3f7fa; font-family:Arial,Helvetica,sans-serif; font-size:17px; line-height:1.65; }
body.theme-public .report { max-width:1040px; padding:52px 68px 72px; border-radius:0; box-shadow:none; border:1px solid #b1b4b6; }
body.theme-public .cover { background:#005ea8; }
body.theme-public h1 { font-size:2.55rem; }
body.theme-public h2 { color:#003a6b; border-bottom:4px solid #005ea8; }
body.theme-public .card { border-radius:0; box-shadow:none; border:2px solid #b1b4b6; border-top:7px solid #005ea8; }
body.theme-public .callout { background:#e8f1f8; border-left-width:8px; border-radius:0; }
body.theme-public th { background:#005ea8; color:#fff; }
body.theme-public a { color:#003a6b; text-decoration-thickness:2px; }

body.theme-workshop { --accent:#7c3aed; --accent-2:#ea580c; --accent-3:#f59e0b; --ink:#2e1065; --muted:#6b5b7c; --line:#ddd6fe; background:linear-gradient(145deg,#f5f3ff,#fff7ed); }
body.theme-workshop .cover { background:linear-gradient(120deg,#4c1d95,#7c3aed 55%,#ea580c); }
body.theme-workshop h2 { color:#4c1d95; border-bottom:3px dashed #c4b5fd; }
body.theme-workshop .card { transform:rotate(-.15deg); border-radius:4px; box-shadow:3px 4px 0 rgba(76,29,149,.10); }
body.theme-workshop .callout,body.theme-workshop .custom-callout { background:#f5f3ff; border-left-color:#7c3aed; }
body.theme-workshop .custom-warning,body.theme-workshop .risk { background:#fff7ed; border-left-color:#ea580c; }
body.theme-workshop .evaluator { background:#faf5ff; border-color:#d8b4fe; border-left-color:#7c3aed; }

body.theme-technical { --accent:#0f766e; --accent-2:#475569; --ink:#0f172a; --muted:#526072; --line:#cbd5e1; background:#ecfdf5; }
body.theme-technical .report { max-width:1280px; border-radius:4px; box-shadow:0 4px 16px rgba(15,118,110,.09); }
body.theme-technical .cover { background:linear-gradient(110deg,#134e4a,#0f766e,#334155); }
body.theme-technical h1,body.theme-technical h2,body.theme-technical h3 { font-family:ui-monospace,SFMono-Regular,Consolas,monospace; }
body.theme-technical h2 { color:#134e4a; border-bottom:2px solid #99f6e4; }
body.theme-technical table { font-family:ui-monospace,SFMono-Regular,Consolas,monospace; font-size:.78rem; }
body.theme-technical th { background:#134e4a; color:#fff; }
body.theme-technical .card { border-radius:3px; box-shadow:none; }
body.theme-technical .figure { border-radius:4px; }

body.theme-one_page { --accent:#1d4ed8; --accent-2:#0f766e; --ink:#172033; --muted:#5b677a; --line:#d9e2ee; background:#f8fafc; font-size:13px; line-height:1.42; }
body.theme-one_page .report { max-width:1160px; margin:14px auto; padding:28px 36px 38px; border-radius:8px; }
body.theme-one_page .cover { margin:-28px -36px 18px; padding:24px 36px 18px; }
body.theme-one_page h1 { font-size:1.85rem; }
body.theme-one_page h2 { margin-top:1rem; padding-bottom:.22rem; font-size:1.12rem; }
body.theme-one_page h3 { margin-top:.8rem; }
body.theme-one_page .cards { gap:6px; margin:8px 0; grid-template-columns:repeat(5,minmax(110px,1fr)); }
body.theme-one_page .card { padding:8px 10px; border-radius:5px; box-shadow:none; border-top-width:4px; }
body.theme-one_page .card .value { font-size:1.2rem; }
body.theme-one_page .figure { margin:10px 0 14px; padding:8px; border-radius:6px; }
body.theme-one_page table { margin:8px 0 12px; font-size:.75rem; }
body.theme-one_page th,body.theme-one_page td { padding:4px 5px; }
body.theme-one_page .callout,body.theme-one_page .interpretation,body.theme-one_page .evaluator,body.theme-one_page .risk { padding:9px 11px; margin:8px 0; }
body.theme-one_page footer { margin-top:18px; }
body.theme-one_page .cover-title h1 { font-size:1.85rem; }
body.theme-one_page .cover-grid { grid-template-columns:minmax(0,1fr) 150px; gap:22px; margin-top:16px; }
body.theme-one_page .cover-description { margin-top:14px; font-size:.9rem; }
body.theme-one_page .cover-rule { width:92px; height:3px; margin:0 0 12px; }
body.theme-one_page .cover-brand { width:142px; height:142px; }

@media print { * { -webkit-print-color-adjust:exact !important; print-color-adjust:exact !important; } body { background:#fff; } .report { margin:0; max-width:none; box-shadow:none; border-radius:0; padding:24mm 18mm; } .cover { margin:-24mm -18mm 12mm; padding:18mm; } .cover-title h1 { font-size:2.55rem; } .cover-description { margin-top:7mm; font-size:1rem; } .cover-grid { grid-template-columns:minmax(0,1fr) 62mm; gap:7mm; margin-top:7mm; } .cover-rule { margin-top:0; } .cover-brand { width:58mm; height:58mm; } th { position:static; } .interactive-chart { display:none; } .static-chart { display:block; } }
@media (max-width:720px) { .report { margin:0; padding:28px 20px; } h1 { font-size:1.8rem; } .cover-title h1 { font-size:2.15rem; } .cover-description { margin-top:22px; } .cover-grid { grid-template-columns:1fr; gap:24px; margin-top:28px; } .cover-brand { width:240px; height:240px; } .cover-metadata-row { grid-template-columns:1fr; gap:1px; } .cover-metadata-label { white-space:normal; } }
</style>
</head>
<body class="theme-{{ theme }}"><main class="report">
<header class="cover" data-report-cover-layout="full-width-description-metadata-brand">
  <div class="cover-title">
    <div class="muted">{{ software_name|upper }}</div>
    <h1>{{ title }}</h1>
  </div>
  {% if description %}<p class="editable-text cover-description" data-report-cover-section="description">{{ description }}</p>{% endif %}
  <div class="cover-grid{% if not branding_monogram_data_uri %} no-brand{% endif %}" data-report-cover-section="metadata-brand">
    <div class="cover-text">
      <div class="cover-rule" aria-hidden="true"></div>
      <div class="cover-metadata" data-report-metadata="stacked" data-report-author-source="software">
        <div class="cover-metadata-row" data-report-meta="release-number"><span class="cover-metadata-label">Numer wydania:</span><span class="cover-metadata-value">{{ release_number }}</span></div>
        <div class="cover-metadata-row" data-report-meta="release-date"><span class="cover-metadata-label">Data wydania:</span><span class="cover-metadata-value">{{ release_date }}</span></div>
        <div class="cover-metadata-row" data-report-meta="author"><span class="cover-metadata-label">Autor:</span><span class="cover-metadata-value">{{ software_author }}</span></div>
        <div class="cover-metadata-row" data-report-meta="contact"><span class="cover-metadata-label">Kontakt:</span><span class="cover-metadata-value">{{ software_author_email }}</span></div>
        <div class="cover-metadata-row" data-report-meta="generated-at"><span class="cover-metadata-label">Wygenerowano:</span><span class="cover-metadata-value">{{ generated_at_display }}</span></div>
        <div class="cover-metadata-row" data-report-meta="dataset"><span class="cover-metadata-label">Zbiór:</span><span class="cover-metadata-value">{{ dataset_label }}</span></div>
      </div>
    </div>
    {% if branding_monogram_data_uri %}
    <div class="cover-brand" data-branding-asset="ankieterm_monogram">
      <img src="{{ branding_monogram_data_uri }}" alt="{{ software_name }} monogram">
    </div>
    {% endif %}
  </div>
</header>

{% for item in layout_items %}
{% if item.kind == 'custom' %}
<section class="custom-{{ item.block.style }}"><h2>{{ item.block.title }}</h2><div>{{ item.block.content }}</div></section>
{% elif item.key == 'executive_summary' %}
<section><h2>{{ item.title }}</h2><div class="callout">{{ content.executive_summary }}</div></section>
{% elif item.key == 'methodology' %}
<section><h2>{{ item.title }}</h2>
{% if content.methodology %}<p class="editable-text">{{ content.methodology }}</p>{% else %}<p>Raport utworzono na podstawie {{ overview.row_count }} rekordów i {{ overview.column_count }} zmiennych. {% if filter_description %}Zastosowany wybór danych: {{ filter_description }}.{% endif %}</p>{% endif %}
<p class="muted">Wnioski opisowe bazują na agregatach i profilu danych. Wyniki należy interpretować z uwzględnieniem sposobu doboru respondentów i konstrukcji ankiety.</p>
</section>
{% elif item.key == 'data_quality' %}
<section><h2>{{ item.title }}</h2>
{% if content.data_quality %}<p class="editable-text">{{ content.data_quality }}</p>{% endif %}
<div class="cards">
  <div class="card"><span class="value">{{ overview.row_count }}</span><span class="label">rekordów</span></div>
  <div class="card"><span class="value">{{ overview.column_count }}</span><span class="label">zmiennych</span></div>
  <div class="card"><span class="value">{{ '%.1f%%'|format((overview.missing_share or 0)*100) }}</span><span class="label">braków danych</span></div>
  <div class="card"><span class="value">{{ overview.duplicate_rows }}</span><span class="label">duplikatów</span></div>
  <div class="card"><span class="value">{{ overview.quality_score }}</span><span class="label">ocena jakości / 100</span></div>
</div>
{% if warnings %}<ul>{% for warning in warnings %}<li>{{ warning.message }}</li>{% endfor %}</ul>{% endif %}
</section>
{% elif item.key == 'key_metrics' %}
<section><h2>{{ item.title }}</h2>
{% if content.key_metrics %}<p class="editable-text">{{ content.key_metrics }}</p>{% endif %}
<table><thead><tr><th>Zmienna</th><th>Typ</th><th>Braki</th><th>Unikalne</th><th>Statystyki / najczęstsze wartości</th></tr></thead><tbody>
{% for column in columns %}<tr>
<td><strong>{{ column.name }}</strong></td><td>{{ column.semantic_type }}<br><span class="muted">{{ column.dtype }}</span></td>
<td>{{ '%.1f%%'|format((column.missing_share or 0)*100) }}</td><td>{{ column.unique_count }}</td>
<td>{% if column.statistics %}{{ column.statistics }}{% else %}{% for value in column.top_values[:5] %}{{ value.value }} ({{ value.count }}){% if not loop.last %}, {% endif %}{% endfor %}{% endif %}</td>
</tr>{% endfor %}
</tbody></table></section>
{% elif item.key == 'visualizations' and figures %}
<section><h2>{{ item.title }}</h2>
{% if content.visualizations %}<p class="editable-text">{{ content.visualizations }}</p>{% endif %}
{% for figure in figures %}<article class="figure"><h3>{{ figure.title }}</h3><div class="interactive-chart">{{ figure.html|safe }}</div>{% if figure.image %}<img class="static-chart" src="{{ figure.image }}" alt="{{ figure.title }}">{% endif %}{% if figure.explanation %}<div class="figure-note">{{ figure.explanation }}</div>{% endif %}</article>{% endfor %}
</section>
{% elif item.key == 'ai_interpretation' and content.interpretation %}
<section class="interpretation"><h2>{{ item.title }}{% if narrative_source == 'ai' %}<span class="badge">AI{% if narrative_model %} · {{ narrative_model }}{% endif %}</span>{% elif narrative_source == 'manual' %}<span class="badge">edytowana</span>{% else %}<span class="badge">lokalna</span>{% endif %}</h2>
<p class="editable-text">{{ content.interpretation }}</p>
{% if narrative_source == 'ai' %}<p class="muted">Interpretacja została wygenerowana na podstawie agregatów i profilu danych; nie przekazano pełnej tabeli odpowiedzi.</p>{% endif %}
</section>
{% elif item.key == 'evaluator_assessment' and content.evaluator_assessment %}
<section class="evaluator"><h2>{{ item.title }}</h2>
{% if evaluator %}<div class="evaluator-grid"><div class="evaluator-meta"><strong>Profil</strong><br>{{ evaluator.name }}</div><div class="evaluator-meta"><strong>Rola</strong><br>{{ evaluator.role }}</div><div class="evaluator-meta"><strong>Odbiorca</strong><br>{{ evaluator.target_audience }}</div><div class="evaluator-meta"><strong>Standard dowodów</strong><br>{{ evaluator.evidence_standard }}</div></div>{% endif %}
<p class="editable-text">{{ content.evaluator_assessment }}</p>
{% if content.evidence %}<h3>Podstawa oceny</h3><ul>{% for evidence_item in content.evidence %}<li>{{ evidence_item }}</li>{% endfor %}</ul>{% endif %}
</section>
{% elif item.key == 'findings' and content.findings %}
<section><h2>{{ item.title }}</h2><ul>{% for finding in content.findings %}<li>{{ finding }}</li>{% endfor %}</ul></section>
{% elif item.key == 'risks' and content.risks %}
<section><h2>{{ item.title }}</h2><div class="risk"><ul>{% for risk_item in content.risks %}<li>{{ risk_item }}</li>{% endfor %}</ul></div></section>
{% elif item.key == 'recommendations' and content.recommendations %}
<section><h2>{{ item.title }}</h2><ul>{% for recommendation in content.recommendations %}<li>{{ recommendation }}</li>{% endfor %}</ul>
{% if content.caveats %}<h3>Ograniczenia</h3><ul>{% for caveat in content.caveats %}<li>{{ caveat }}</li>{% endfor %}</ul>{% endif %}</section>
{% elif item.key == 'follow_up_questions' and content.follow_up_questions %}
<section><h2>{{ item.title }}</h2><ul>{% for question in content.follow_up_questions %}<li>{{ question }}</li>{% endfor %}</ul></section>
{% elif item.key == 'appendix' %}
<section><h2>{{ item.title }}</h2><p>Identyfikator raportu: {{ report_id }}. Specyfikacja oraz dane eksportowe znajdują się w paczce raportu.</p>{% if compatibility_issues %}<h3>Zgodność szablonu ze źródłem</h3><ul>{% for issue in compatibility_issues %}<li><strong>{{ issue.severity }}</strong>: {{ issue.message }}</li>{% endfor %}</ul>{% endif %}</section>
{% endif %}
{% endfor %}

{% if raw_table_html %}<section><h2>Próbka danych</h2>{{ raw_table_html|safe }}</section>{% endif %}
<footer><div>{{ content.footer or 'Raport wygenerowany automatycznie. Nie należy traktować korelacji jako dowodu związku przyczynowego.' }}</div><div class="software-credit">{{ software_name }} v{{ software_version }} · Autor oprogramowania: {{ software_author }} · {{ software_author_email }}</div></footer>
</main></body></html>"""


class ReportBuilder:
    """Generate rich, reusable report bundles (HTML, Markdown, DOCX, XLSX, PDF when available)."""

    def __init__(self, analysis_dir: str | Path) -> None:
        self.analysis_dir = Path(analysis_dir).resolve()
        self.paths = WorkspacePaths(self.analysis_dir).ensure()
        self.repository = StudioRepository(self.analysis_dir)
        self.charts = ChartService(self.analysis_dir)
        self.store = AtomicJsonStore()
        self.environment = Environment(loader=BaseLoader(), autoescape=select_autoescape(["html", "xml"]))

    def default_template(self, owner_id: str = "default") -> ReportTemplate:
        existing = self.repository.list_templates(owner_id)
        if existing:
            return existing[0]
        template = ReportTemplate(owner_id=owner_id, name="Raport profesjonalny")
        return self.repository.save_template(template)

    def default_evaluator_profile(self, owner_id: str = "default") -> EvaluatorProfile:
        existing = self.repository.list_evaluator_profiles(owner_id)
        if existing:
            return existing[0]
        profile = EvaluatorProfile(
            owner_id=owner_id,
            name="Analityk neutralny",
            priorities=["rzetelność wniosków", "jakość danych", "użyteczność decyzji"],
        )
        return self.repository.save_evaluator_profile(profile)

    def save_personalized_template(
        self,
        *,
        owner_id: str,
        name: str,
        source: ReportTemplate | None = None,
        preferences: dict[str, Any] | None = None,
    ) -> ReportTemplate:
        template = (source or ReportTemplate(owner_id=owner_id)).model_copy(deep=True)
        now = utc_now()
        template.template_id = f"tpl_{uuid4().hex[:12]}"
        template.owner_id = owner_id
        template.name = name
        template.created_at = now
        template.updated_at = now
        if preferences:
            if "language" in preferences:
                template.language = str(preferences["language"])
            if "theme" in preferences:
                template.theme = str(preferences["theme"])
            if "include_raw_table" in preferences:
                template.include_raw_table = bool(preferences["include_raw_table"])
        return self.repository.save_template(template)

    @staticmethod
    def _section_enabled(template: ReportTemplate, key: str) -> bool:
        for section in template.sections:
            if section.key == key:
                return bool(section.enabled)
        # Older templates do not contain the newer narrative sections.  Keep
        # them visible when content exists so migration never drops conclusions.
        return key in {"ai_interpretation", "evaluator_assessment", "risks", "follow_up_questions"}

    @staticmethod
    def _section_title(template: ReportTemplate, key: str, fallback: str) -> str:
        for section in template.sections:
            if section.key == key and str(section.title or "").strip():
                return str(section.title).strip()
        return fallback

    @staticmethod
    def _effective_sections(template: ReportTemplate) -> list[ReportSection]:
        """Return renderable sections with stable migration and ordering rules.

        ``order`` was added after the first template format.  A legacy section
        therefore commonly has ``order=0``.  For those rows we reuse the
        canonical default order (or, for an unknown legacy key, its original
        list position) instead of alphabetically reshuffling an old report.

        The four narrative sections which were introduced later keep the same
        backwards-compatible behaviour as ``_section_enabled``: they are added
        to older templates so generated conclusions are not silently omitted.
        Other missing sections are *not* added, because a short historical
        template may have intentionally excluded them.
        """

        defaults = {section.key: section for section in DEFAULT_REPORT_SECTIONS}
        supported = set(defaults)
        migration_keys = {
            "ai_interpretation",
            "evaluator_assessment",
            "risks",
            "follow_up_questions",
        }
        output: list[tuple[int, int, ReportSection]] = []
        seen: set[str] = set()
        for index, configured in enumerate(template.sections):
            key = str(configured.key or "").strip()
            if not key or key in seen or key not in supported:
                continue
            section = configured.model_copy(deep=True)
            if int(section.order or 0) == 0:
                section.order = int(defaults.get(key).order if key in defaults else (index + 1) * 10)
            output.append((int(section.order), index, section))
            seen.add(key)

        for default in DEFAULT_REPORT_SECTIONS:
            if default.key in migration_keys and default.key not in seen:
                output.append((int(default.order), len(output), default.model_copy(deep=True)))
                seen.add(default.key)

        return [section for _, _, section in sorted(output, key=lambda item: (item[0], item[1], item[2].key))]

    @staticmethod
    def _layout_items(template: ReportTemplate, content: ReportTextContent) -> list[dict[str, Any]]:
        """Build one ordered layout shared by HTML, Markdown and DOCX.

        Standard sections and user-authored blocks are deliberately merged in
        the same sequence.  This makes changing an ``order`` value in the
        designer deterministic in every export format, not only in HTML.
        """

        items: list[dict[str, Any]] = []
        for index, section in enumerate(ReportBuilder._effective_sections(template)):
            if not section.enabled:
                continue
            items.append(
                {
                    "kind": "section",
                    "key": section.key,
                    "title": section.title,
                    "order": int(section.order),
                    "stable_index": index,
                }
            )
        offset = len(items)
        for index, block in enumerate(content.custom_blocks):
            if not block.enabled:
                continue
            items.append(
                {
                    "kind": "custom",
                    "key": f"custom:{block.block_id}",
                    "title": block.title,
                    "order": int(block.order),
                    "stable_index": offset + index,
                    "block": block.model_dump(mode="json"),
                }
            )
        return sorted(
            items,
            key=lambda item: (
                int(item.get("order") or 0),
                int(item.get("stable_index") or 0),
                str(item.get("key") or ""),
            ),
        )

    @staticmethod
    def _content_has_values(content: ReportTextContent) -> bool:
        payload = content.model_dump(mode="json")
        return any(
            bool(value)
            for key, value in payload.items()
            if key not in {"custom_blocks"}
        ) or any(block.enabled and (block.title or block.content) for block in content.custom_blocks)

    @staticmethod
    def _write_static_figure(figure: Any, target: Path) -> Path | None:
        """Persist a chart image with a Matplotlib fallback.

        Plotly's preferred Kaleido renderer requires a compatible Chrome
        installation and can still fail in restricted servers or containers.
        Reports must not silently lose their visual layer in that situation,
        so a second renderer consumes the already-built Plotly traces.  The
        fallback supports every chart family produced by ``ChartService``.
        """

        global _KALEIDO_EXPORT_AVAILABLE

        target.parent.mkdir(parents=True, exist_ok=True)
        # Matplotlib is the deterministic default for server, CI and repeated
        # batch generation.  Kaleido remains opt-in (``auto``/``kaleido``)
        # because some Chrome/Kaleido combinations keep a process alive or
        # block on the second export in the same Python process.  HTML still
        # embeds the full interactive Plotly figure.
        renderer = os.getenv("SURVEY_STUDIO_STATIC_RENDERER", "matplotlib").strip().casefold()
        try_kaleido = renderer in {"auto", "kaleido", "plotly"} and (
            renderer in {"kaleido", "plotly"} or _KALEIDO_EXPORT_AVAILABLE is not False
        )
        if try_kaleido:
            # Serialize the initial capability probe. A broken Chrome/Kaleido
            # setup can be slow to fail; one failure disables further probes
            # for this process while Matplotlib continues without delay.
            with _KALEIDO_EXPORT_LOCK:
                if renderer in {"kaleido", "plotly"} or _KALEIDO_EXPORT_AVAILABLE is not False:
                    try:
                        figure.write_image(str(target), width=1200, height=700, scale=1.5)
                        if target.is_file() and target.stat().st_size > 0:
                            _KALEIDO_EXPORT_AVAILABLE = True
                            return target
                    except Exception:
                        if renderer == "auto":
                            _KALEIDO_EXPORT_AVAILABLE = False
                        target.unlink(missing_ok=True)

        try:
            import matplotlib

            # A GUI backend can block indefinitely on Windows when a report is
            # generated from inside Streamlit.  Agg is deterministic and never
            # opens a desktop window or event loop.
            matplotlib.use("Agg", force=True)
            import matplotlib.pyplot as plt
            import numpy as np
            from matplotlib.colors import to_rgba
        except ImportError:
            return None

        try:

            def values_of(trace: Any, attribute: str) -> list[Any]:
                value = getattr(trace, attribute, None)
                if value is None:
                    return []
                try:
                    return list(value)
                except TypeError:
                    return [value]

            static_figure, axis = plt.subplots(figsize=(12, 7), dpi=120, facecolor="#FFFFFF")
            axis.set_facecolor("#F8FAFC")
            axis.spines["top"].set_visible(False)
            axis.spines["right"].set_visible(False)
            axis.spines["left"].set_color("#CBD5E1")
            axis.spines["bottom"].set_color("#CBD5E1")
            axis.tick_params(colors="#475569")
            traces = list(getattr(figure, "data", ()) or ())
            trace_types = {str(getattr(trace, "type", "")) for trace in traces}
            legend_used = False

            def visible_color(candidate: Any) -> str | None:
                if not isinstance(candidate, str) or not candidate.strip():
                    return None
                try:
                    red, green, blue, alpha = to_rgba(candidate)
                except (ValueError, TypeError):
                    return None
                # Reject black/near-black theme defaults on the report's light
                # paper.  They are technically valid but produced the flat black
                # charts reported by users.
                luminance = 0.2126 * red + 0.7152 * green + 0.0722 * blue
                return candidate if alpha > 0.05 and luminance >= 0.14 else None

            def trace_color(trace: Any, index: int) -> str:
                marker = getattr(trace, "marker", None)
                line = getattr(trace, "line", None)
                candidates = [
                    getattr(marker, "color", None),
                    getattr(line, "color", None),
                ]
                for candidate in candidates:
                    direct = visible_color(candidate)
                    if direct:
                        return direct
                    if candidate is not None and not isinstance(candidate, str):
                        try:
                            first = next(iter(candidate))
                        except (TypeError, StopIteration):
                            continue
                        first_color = visible_color(first)
                        if first_color:
                            return first_color
                return REPORT_PALETTE[index % len(REPORT_PALETTE)]

            if trace_types == {"pie"} and traces:
                trace = traces[0]
                labels = values_of(trace, "labels")
                values = values_of(trace, "values")
                axis.pie(
                    values,
                    labels=labels,
                    autopct="%1.1f%%",
                    startangle=90,
                    colors=[REPORT_PALETTE[index % len(REPORT_PALETTE)] for index in range(len(values))],
                    wedgeprops={"edgecolor": "#FFFFFF", "linewidth": 1.2},
                )
                axis.axis("equal")
            elif trace_types == {"heatmap"} and traces:
                trace = traces[0]
                matrix = np.asarray(values_of(trace, "z"), dtype=float)
                finite = matrix[np.isfinite(matrix)] if matrix.size else np.asarray([])
                correlation_scale = bool(finite.size and finite.min() >= -1.0001 and finite.max() <= 1.0001)
                image = axis.imshow(
                    matrix,
                    aspect="auto",
                    cmap="RdBu_r",
                    vmin=-1 if correlation_scale else None,
                    vmax=1 if correlation_scale else None,
                )
                x_labels = values_of(trace, "x")
                y_labels = values_of(trace, "y")
                if x_labels:
                    axis.set_xticks(
                        range(len(x_labels)), labels=[str(value) for value in x_labels], rotation=45, ha="right"
                    )
                if y_labels:
                    axis.set_yticks(range(len(y_labels)), labels=[str(value) for value in y_labels])
                if matrix.size and matrix.shape[0] <= 20 and matrix.shape[1] <= 20:
                    for row in range(matrix.shape[0]):
                        for column in range(matrix.shape[1]):
                            value = matrix[row, column]
                            if np.isfinite(value):
                                axis.text(column, row, f"{value:.2f}", ha="center", va="center", fontsize=8)
                static_figure.colorbar(image, ax=axis, fraction=0.046, pad=0.04)
            elif trace_types == {"box"} and traces:
                values: list[list[Any]] = []
                labels: list[str] = []
                for index, trace in enumerate(traces, start=1):
                    x_values = values_of(trace, "x")
                    y_values = values_of(trace, "y")
                    trace_name = str(getattr(trace, "name", "") or "")
                    if x_values and y_values and len(x_values) == len(y_values):
                        grouped = pd.DataFrame({"category": x_values, "value": y_values})
                        grouped["value"] = pd.to_numeric(grouped["value"], errors="coerce")
                        for category, group in grouped.dropna(subset=["value"]).groupby("category", dropna=False):
                            numeric = group["value"].tolist()
                            if numeric:
                                values.append(numeric)
                                label = str(category)
                                labels.append(f"{trace_name} — {label}" if trace_name else label)
                    else:
                        raw = y_values or x_values
                        numeric = pd.to_numeric(pd.Series(raw), errors="coerce").dropna().tolist()
                        if numeric:
                            values.append(numeric)
                            labels.append(trace_name or f"Seria {index}")
                if values:
                    box = axis.boxplot(values, tick_labels=labels, showfliers=True, patch_artist=True)
                    for index, patch in enumerate(box.get("boxes", [])):
                        patch.set_facecolor(REPORT_PALETTE[index % len(REPORT_PALETTE)])
                        patch.set_alpha(0.72)
                    for median in box.get("medians", []):
                        median.set_color("#172033")
                        median.set_linewidth(1.6)
            else:
                bar_traces = [trace for trace in traces if str(getattr(trace, "type", "")) == "bar"]
                if bar_traces:
                    horizontal = any(str(getattr(trace, "orientation", "v") or "v") == "h" for trace in bar_traces)
                    category_values: list[str] = []
                    for trace in bar_traces:
                        raw_categories = values_of(trace, "y" if horizontal else "x")
                        for value in raw_categories:
                            label = str(value)
                            if label not in category_values:
                                category_values.append(label)
                    positions = np.arange(len(category_values), dtype=float)
                    width = 0.8 / max(len(bar_traces), 1)
                    for index, trace in enumerate(bar_traces):
                        raw_categories = values_of(trace, "y" if horizontal else "x")
                        raw_values = values_of(trace, "x" if horizontal else "y")
                        lookup = {
                            str(category): float(value)
                            for category, value in zip(raw_categories, raw_values, strict=False)
                            if pd.notna(value)
                        }
                        values = [lookup.get(category, 0.0) for category in category_values]
                        offset = (index - (len(bar_traces) - 1) / 2) * width
                        label = str(getattr(trace, "name", "") or "")
                        color: Any = trace_color(trace, index)
                        if len(bar_traces) == 1 and len(category_values) > 1:
                            color = [
                                REPORT_PALETTE[item % len(REPORT_PALETTE)]
                                for item in range(len(category_values))
                            ]
                        if horizontal:
                            axis.barh(
                                positions + offset,
                                values,
                                height=width,
                                label=label or None,
                                color=color,
                                edgecolor="#FFFFFF",
                                linewidth=0.7,
                            )
                        else:
                            axis.bar(
                                positions + offset,
                                values,
                                width=width,
                                label=label or None,
                                color=color,
                                edgecolor="#FFFFFF",
                                linewidth=0.7,
                            )
                        legend_used = legend_used or bool(label)
                    if horizontal:
                        axis.set_yticks(positions, labels=category_values)
                    else:
                        axis.set_xticks(positions, labels=category_values)

                for index, trace in enumerate(traces):
                    trace_type = str(getattr(trace, "type", ""))
                    color = trace_color(trace, index)
                    if trace_type == "histogram":
                        values = pd.to_numeric(pd.Series(values_of(trace, "x")), errors="coerce").dropna()
                        if not values.empty:
                            axis.hist(
                                values,
                                bins="auto",
                                label=str(getattr(trace, "name", "") or "") or None,
                                color=color,
                                alpha=0.82,
                                edgecolor="#FFFFFF",
                            )
                    elif trace_type == "scatter":
                        x_values = values_of(trace, "x")
                        y_values = values_of(trace, "y")
                        mode = str(getattr(trace, "mode", "") or "")
                        name = str(getattr(trace, "name", "") or "")
                        if "lines" in mode:
                            axis.plot(
                                x_values,
                                y_values,
                                marker="o" if "markers" in mode else None,
                                label=name or None,
                                color=color,
                                linewidth=2.2,
                            )
                            if str(getattr(trace, "fill", "") or "") in {"tozeroy", "tonexty"}:
                                try:
                                    axis.fill_between(x_values, y_values, alpha=0.2, color=color)
                                except (TypeError, ValueError):
                                    pass
                        else:
                            axis.scatter(x_values, y_values, label=name or None, color=color, alpha=0.82)
                        legend_used = legend_used or bool(name)

            layout = getattr(figure, "layout", None)
            title = getattr(getattr(layout, "title", None), "text", None)
            x_title = getattr(getattr(getattr(layout, "xaxis", None), "title", None), "text", None)
            y_title = getattr(getattr(getattr(layout, "yaxis", None), "title", None), "text", None)
            legend_title = getattr(getattr(getattr(layout, "legend", None), "title", None), "text", None)
            if title:
                axis.set_title(str(title))
            if x_title:
                axis.set_xlabel(str(x_title))
            if y_title:
                axis.set_ylabel(str(y_title))
            if legend_used and len(traces) > 1:
                axis.legend(title=str(legend_title) if legend_title else None)
            if trace_types != {"pie"}:
                axis.grid(axis="y", color="#DCE5F0", alpha=0.8)
            if len(axis.get_xticklabels()) > 8 or any(len(label.get_text()) > 12 for label in axis.get_xticklabels()):
                plt.setp(axis.get_xticklabels(), rotation=35, ha="right")
            static_figure.tight_layout()
            static_figure.savefig(target, bbox_inches="tight", facecolor="#FFFFFF")
            plt.close(static_figure)
            return target if target.is_file() and target.stat().st_size > 0 else None
        except Exception:
            try:
                plt.close("all")
            except Exception:
                pass
            target.unlink(missing_ok=True)
            return None

    def build(
        self,
        frame: pd.DataFrame,
        *,
        spec: ReportSpec,
        profile: dict[str, Any],
        template: ReportTemplate | None = None,
        narrative: NarrativePlan | dict[str, Any] | None = None,
        content: ReportTextContent | dict[str, Any] | None = None,
        evaluator_profile: EvaluatorProfile | dict[str, Any] | None = None,
        author: UserProfile | None = None,
        save_as_template_name: str | None = None,
    ) -> ReportArtifacts:
        effective_template = template or self.default_template(spec.owner_id)
        with operation(
            "report.generate",
            object_type="report_generation",
            object_id=spec.dataset_id,
            source="survey_studio.reports",
            started_message="Report generation started.",
            success_message="Report generation completed.",
            failure_message="Report generation failed",
            tag="report-generation",
            metadata={
                "dataset_id": spec.dataset_id,
                "dataset_label": spec.dataset_label or spec.dataset_id,
                "owner_id": spec.owner_id,
                "template_id": effective_template.template_id,
                "evaluator_profile_id": spec.evaluator_profile_id,
                "input_rows": int(len(frame)),
                "input_columns": int(len(frame.columns)),
                "chart_count": len(spec.chart_specs),
                "compatibility_issue_count": len(spec.compatibility_issues),
                "narrative_source": spec.narrative_source,
            },
        ) as span:
            artifacts = self._build_artifacts(
                frame,
                spec=spec,
                profile=profile,
                template=effective_template,
                narrative=narrative,
                content=content,
                evaluator_profile=evaluator_profile,
                author=author,
                save_as_template_name=save_as_template_name,
            )
            availability = {
                "html": artifacts.html.is_file(),
                "markdown": artifacts.markdown.is_file(),
                "docx": bool(artifacts.docx and artifacts.docx.is_file()),
                "xlsx": bool(artifacts.xlsx and artifacts.xlsx.is_file()),
                "pdf": bool(artifacts.pdf and artifacts.pdf.is_file()),
                "bundle": artifacts.bundle.is_file(),
            }
            span.add(report_id=artifacts.report_id, artifacts=availability)
            set_object_status(
                object_type="report",
                object_id=artifacts.report_id,
                level="SUCCESS",
                message="Report artifacts are ready.",
                source="survey_studio.reports",
                tag="report-ready",
                extra={
                    "dataset_id": spec.dataset_id,
                    "template_id": effective_template.template_id,
                    "artifacts": availability,
                },
            )
            return artifacts

    def _build_artifacts(
        self,
        frame: pd.DataFrame,
        *,
        spec: ReportSpec,
        profile: dict[str, Any],
        template: ReportTemplate | None = None,
        narrative: NarrativePlan | dict[str, Any] | None = None,
        content: ReportTextContent | dict[str, Any] | None = None,
        evaluator_profile: EvaluatorProfile | dict[str, Any] | None = None,
        author: UserProfile | None = None,
        save_as_template_name: str | None = None,
    ) -> ReportArtifacts:
        template = template or self.default_template(spec.owner_id)
        author = author or self.repository.get_user(spec.owner_id) or UserProfile(user_id=spec.owner_id)
        narrative = narrative if isinstance(narrative, NarrativePlan) else NarrativePlan.model_validate(narrative or {})
        evaluator = (
            evaluator_profile
            if isinstance(evaluator_profile, EvaluatorProfile)
            else EvaluatorProfile.model_validate(evaluator_profile)
            if evaluator_profile
            else self.repository.get_evaluator_profile(spec.evaluator_profile_id or "")
        )
        if evaluator is None and template.evaluator_profile_snapshot:
            try:
                evaluator = EvaluatorProfile.model_validate(template.evaluator_profile_snapshot)
            except Exception:
                evaluator = None
        supplied_content = (
            content
            if isinstance(content, ReportTextContent)
            else ReportTextContent.model_validate(content)
            if content is not None
            else spec.text_content
        )
        editable_content = (
            supplied_content.model_copy(deep=True)
            if self._content_has_values(supplied_content)
            else content_from_narrative(narrative, defaults=template.text_defaults)
        )
        editable_content = resolve_content_tokens(editable_content, spec.source_bindings)
        report_id = f"report_{uuid4().hex[:12]}"
        report_dir = self.paths.reports / report_id
        report_dir.mkdir(parents=True, exist_ok=False)

        images_dir = report_dir / "images"
        images_dir.mkdir(parents=True, exist_ok=True)
        branding_monogram_path = _copy_report_monogram(report_dir)

        chart_entries: list[dict[str, Any]] = []
        plotly_js_included = False
        for index, chart_spec in enumerate(spec.chart_specs):
            try:
                figure = self.charts.build(frame, chart_spec)
                # A report often contains several one-trace charts.  Without a
                # per-figure offset every chart starts with the same first
                # colour and the whole report looks monochrome (or can inherit
                # a dark browser default in older saved specs).  Rotate the
                # explicit accessible palette for each figure, then restyle all
                # traces so even single-category charts remain deterministic.
                offset = index % len(REPORT_PALETTE)
                figure_palette = REPORT_PALETTE[offset:] + REPORT_PALETTE[:offset]
                style_plotly_traces(figure, figure_palette, dark=False)
                figure.update_layout(colorway=figure_palette)
            except Exception as exc:
                chart_entries.append(
                    {
                        "title": chart_spec.title,
                        "html": f"<p>Nie udało się utworzyć wykresu: {html.escape(str(exc))}</p>",
                        "explanation": chart_spec.explanation,
                        "image": None,
                        "error": str(exc),
                    }
                )
                continue
            image_path = self._write_static_figure(figure, images_dir / f"chart_{index + 1}.png")
            chart_entries.append(
                {
                    "title": chart_spec.title,
                    "html": figure.to_html(
                        full_html=False,
                        include_plotlyjs="inline" if not plotly_js_included else False,
                        config={"responsive": True, "displaylogo": False},
                    ),
                    "explanation": chart_spec.explanation,
                    "image": image_path.relative_to(report_dir).as_posix() if image_path else None,
                    "error": None,
                }
            )
            plotly_js_included = True

        generated_at = utc_now()
        context = {
            "report_id": report_id,
            "title": spec.title,
            "description": spec.description,
            "language": template.language,
            "theme": normalize_report_theme(template.theme),
            "generated_at": generated_at,
            "generated_at_display": _display_datetime(generated_at),
            "dataset_id": spec.dataset_id,
            "dataset_label": spec.dataset_label or spec.dataset_id,
            "author": str(author.display_name or APP_AUTHOR).strip() or APP_AUTHOR,
            "software_name": APP_NAME,
            "software_version": APP_VERSION,
            "release_number": f"v{APP_VERSION}",
            "release_date": APP_RELEASE_DATE,
            "software_author": APP_AUTHOR,
            "software_author_email": APP_AUTHOR_EMAIL,
            "branding_monogram_data_uri": _report_monogram_data_uri(),
            "branding_monogram_path": (
                str(branding_monogram_path) if branding_monogram_path else ""
            ),
            "branding_monogram_relative": (
                branding_monogram_path.relative_to(report_dir).as_posix()
                if branding_monogram_path
                else ""
            ),
            "filter_description": spec.filter_description,
            "overview": profile.get("overview", {}),
            "columns": profile.get("columns", []),
            "warnings": profile.get("warnings", []),
            "figures": chart_entries,
            "narrative": narrative.model_dump(mode="json"),
            "content": editable_content.model_dump(mode="json"),
            "layout_items": self._layout_items(template, editable_content),
            "custom_blocks": sorted(
                [block.model_dump(mode="json") for block in editable_content.custom_blocks],
                key=lambda item: (int(item.get("order") or 0), str(item.get("title") or "")),
            ),
            "evaluator": evaluator.model_dump(mode="json") if evaluator else None,
            "narrative_source": spec.narrative_source,
            "narrative_provider": spec.narrative_provider,
            "narrative_model": spec.narrative_model,
            "compatibility_issues": spec.compatibility_issues,
            "raw_table_html": frame.head(200).to_html(index=False, border=0, classes="raw-table")
            if template.include_raw_table
            else "",
            "section_enabled": lambda key: self._section_enabled(template, key),
            "section_title": lambda key, fallback: self._section_title(template, key, fallback),
        }
        html_path = report_dir / "report.html"
        rendered_html = self.environment.from_string(_HTML_TEMPLATE).render(**context)
        rendered_html, _ = _humanize_visible_html_timestamps(rendered_html)
        html_path.write_text(rendered_html, encoding="utf-8")

        markdown_path = report_dir / "report.md"
        markdown_path.write_text(self._markdown(context, template), encoding="utf-8")

        docx_path = self._write_docx(report_dir, context, template, chart_entries)
        xlsx_path = self._write_xlsx(report_dir, frame, profile)
        pdf_path = self._write_pdf(report_dir, rendered_html)

        manifest_payload = {
            "report_id": report_id,
            "created_at": context["generated_at"],
            "created_at_display": context["generated_at_display"],
            "spec": spec.model_dump(mode="json"),
            "template": template.model_dump(mode="json"),
            "author": author.model_dump(mode="json"),
            "software": {
                "name": APP_NAME,
                "version": APP_VERSION,
                "release_date": APP_RELEASE_DATE,
                "author": APP_AUTHOR,
                "author_email": APP_AUTHOR_EMAIL,
            },
            "cover_metadata": {
                "layout": "full_width_description_stacked_metadata_brand",
                "release_number": context["release_number"],
                "release_date": context["release_date"],
                "author": context["software_author"],
                "contact": context["software_author_email"],
                "generated_at_display": context["generated_at_display"],
                "dataset_label": context["dataset_label"],
            },
            "branding": {
                "monogram": {
                    "asset": "assets/branding/ankieterm_monogram.png",
                    "report_copy": context["branding_monogram_relative"] or None,
                    "embedded_in_html": bool(
                        context["branding_monogram_data_uri"]
                    ),
                }
            },
            "profile_summary": profile.get("overview", {}),
            "narrative_provenance": {
                "source": spec.narrative_source,
                "provider": spec.narrative_provider,
                "model": spec.narrative_model,
            },
            "evaluator_provenance": {
                "evaluator_profile_id": evaluator.evaluator_id if evaluator else None,
                "evaluator_profile_name": evaluator.name if evaluator else "",
            },
            "editable_content": editable_content.model_dump(mode="json"),
            "source_bindings": spec.source_bindings,
            "compatibility_issues": spec.compatibility_issues,
            "selection_definition": spec.selection_definition,
            "evaluator_profile": evaluator.model_dump(mode="json") if evaluator else None,
            "artifacts": {
                "html": html_path.name,
                "markdown": markdown_path.name,
                "docx": docx_path.name if docx_path else None,
                "xlsx": xlsx_path.name if xlsx_path else None,
                "pdf": pdf_path.name if pdf_path else None,
                "chart_images": [entry["image"] for entry in chart_entries if entry.get("image")],
                "branding_monogram": context["branding_monogram_relative"] or None,
            },
        }
        manifest_path = report_dir / "manifest.json"
        self.store.write(manifest_path, manifest_payload)

        bundle_path = self.paths.reports / f"{report_id}.zip"
        with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(report_dir.rglob("*")):
                if path.is_file():
                    archive.write(path, arcname=path.relative_to(report_dir))

        self.repository.save_report_manifest(
            report_id=report_id,
            owner_id=spec.owner_id,
            dataset_id=spec.dataset_id,
            title=spec.title,
            spec=spec.model_dump(mode="json"),
            artifact_dir=str(report_dir.relative_to(self.analysis_dir)),
        )
        self.repository.mark_template_used(template.template_id)
        if evaluator:
            try:
                self.repository.mark_evaluator_profile_used(evaluator.evaluator_id)
            except Exception:
                pass
        if save_as_template_name:
            self.save_personalized_template(owner_id=spec.owner_id, name=save_as_template_name, source=template)

        return ReportArtifacts(
            report_id=report_id,
            directory=report_dir,
            html=html_path,
            markdown=markdown_path,
            docx=docx_path,
            xlsx=xlsx_path,
            pdf=pdf_path,
            manifest=manifest_path,
            bundle=bundle_path,
        )

    @staticmethod
    def _markdown(context: dict[str, Any], template: ReportTemplate) -> str:
        overview = context["overview"]
        content = context["content"]
        layout_items = context.get("layout_items") or ReportBuilder._layout_items(
            template,
            ReportTextContent.model_validate(content),
        )
        lines = [
            f"# {context['title']}",
            "",
            context.get("description") or "",
            "",
            f"**Numer wydania:** {context['release_number']}  ",
            f"**Data wydania:** {context['release_date']}  ",
            f"**Autor:** {context['software_author']}  ",
            f"**Kontakt:** {context['software_author_email']}  ",
            f"**Wygenerowano:** {context['generated_at_display']}  ",
            f"**Zbiór:** {context['dataset_label']}  ",
            "",
        ]

        def md_cell(value: Any) -> str:
            return str(value if value is not None else "").replace("|", "\\|").replace("\n", " ")

        for item in layout_items:
            if item.get("kind") == "custom":
                block = item.get("block") or {}
                lines += [f"## {block.get('title') or 'Sekcja własna'}", ""]
                block_content = str(block.get("content") or "")
                if block.get("style") == "quote":
                    lines += [*[f"> {line}" for line in block_content.splitlines() or [""]], ""]
                else:
                    lines += [block_content, ""]
                continue

            key = str(item.get("key") or "")
            heading = str(item.get("title") or key)
            if key == "executive_summary":
                lines += [f"## {heading}", "", content.get("executive_summary", ""), ""]
            elif key == "methodology":
                methodology = content.get("methodology") or (
                    f"Raport utworzono na podstawie {overview.get('row_count', 0)} rekordów i "
                    f"{overview.get('column_count', 0)} zmiennych."
                )
                if context.get("filter_description"):
                    methodology += f" Zastosowany wybór danych: {context['filter_description']}."
                lines += [f"## {heading}", "", methodology, ""]
            elif key == "data_quality":
                lines += [f"## {heading}", ""]
                if content.get("data_quality"):
                    lines += [content["data_quality"], ""]
                lines += [
                    f"- Rekordy: {overview.get('row_count', 0)}",
                    f"- Zmienne: {overview.get('column_count', 0)}",
                    f"- Braki: {float(overview.get('missing_share') or 0):.1%}",
                    f"- Duplikaty: {overview.get('duplicate_rows', 0)}",
                    f"- Ocena jakości: {overview.get('quality_score', '—')}/100",
                    "",
                ]
                for warning in context.get("warnings", []):
                    message = warning.get("message", "") if isinstance(warning, dict) else str(warning)
                    if message:
                        lines.append(f"- Ostrzeżenie: {message}")
                if context.get("warnings"):
                    lines.append("")
            elif key == "key_metrics":
                lines += [f"## {heading}", ""]
                if content.get("key_metrics"):
                    lines += [content["key_metrics"], ""]
                lines += [
                    "| Zmienna | Typ | Braki | Unikalne | Statystyki / najczęstsze wartości |",
                    "|---|---|---:|---:|---|",
                ]
                for column in context.get("columns", []):
                    details = column.get("statistics") or {
                        row.get("value"): row.get("count") for row in (column.get("top_values") or [])[:5]
                    }
                    lines.append(
                        "| "
                        + " | ".join(
                            [
                                md_cell(column.get("name", "")),
                                md_cell(f"{column.get('semantic_type', '')} ({column.get('dtype', '')})"),
                                md_cell(f"{float(column.get('missing_share') or 0):.1%}"),
                                md_cell(column.get("unique_count", "")),
                                md_cell(json.dumps(details, ensure_ascii=False, default=str)),
                            ]
                        )
                        + " |"
                    )
                lines.append("")
            elif key == "visualizations" and context.get("figures"):
                lines += [f"## {heading}", ""]
                if content.get("visualizations"):
                    lines += [content["visualizations"], ""]
                for figure in context["figures"]:
                    lines.append(f"### {figure.get('title', 'Wykres')}")
                    if figure.get("image"):
                        lines.append(f"![{figure.get('title', 'Wykres')}]({figure['image']})")
                    if figure.get("explanation"):
                        lines.append(str(figure["explanation"]))
                    if figure.get("error"):
                        lines.append(f"Nie udało się utworzyć wykresu: {figure['error']}")
                    lines.append("")
            elif key == "ai_interpretation" and content.get("interpretation"):
                source = (
                    "AI"
                    if context.get("narrative_source") == "ai"
                    else "edytowana"
                    if context.get("narrative_source") == "manual"
                    else "lokalna"
                )
                model = str(context.get("narrative_model") or "").strip()
                suffix = f" · {model}" if source == "AI" and model else ""
                lines += [f"## {heading} ({source}{suffix})", "", content.get("interpretation", ""), ""]
            elif key == "evaluator_assessment" and content.get("evaluator_assessment"):
                evaluator = context.get("evaluator") or {}
                lines += [f"## {heading}", ""]
                if evaluator:
                    lines += [
                        f"**Profil:** {evaluator.get('name', '')}  ",
                        f"**Rola:** {evaluator.get('role', '')}  ",
                        f"**Odbiorca:** {evaluator.get('target_audience', '')}  ",
                        f"**Standard dowodów:** {evaluator.get('evidence_standard', '')}",
                        "",
                    ]
                lines += [content.get("evaluator_assessment", ""), ""]
                if content.get("evidence"):
                    lines += ["### Podstawa oceny", "", *[f"- {value}" for value in content["evidence"]], ""]
            elif key == "findings" and content.get("findings"):
                lines += [f"## {heading}", "", *[f"- {value}" for value in content["findings"]], ""]
            elif key == "risks" and content.get("risks"):
                lines += [f"## {heading}", "", *[f"- {value}" for value in content["risks"]], ""]
            elif key == "recommendations" and content.get("recommendations"):
                lines += [f"## {heading}", "", *[f"- {value}" for value in content["recommendations"]], ""]
                if content.get("caveats"):
                    lines += ["### Ograniczenia", "", *[f"- {value}" for value in content["caveats"]], ""]
            elif key == "follow_up_questions" and content.get("follow_up_questions"):
                lines += [
                    f"## {heading}",
                    "",
                    *[f"- {value}" for value in content["follow_up_questions"]],
                    "",
                ]
            elif key == "appendix":
                lines += [f"## {heading}", "", f"Identyfikator raportu: {context['report_id']}.", ""]
                if context.get("compatibility_issues"):
                    lines += ["### Zgodność szablonu ze źródłem", ""]
                    for issue in context["compatibility_issues"]:
                        lines.append(
                            f"- **{str(issue.get('severity', '')).upper()}**: {issue.get('message', '')}"
                        )
                    lines.append("")

        lines += ["---", ""]
        if content.get("footer"):
            lines += [content["footer"], ""]
        lines += [
            f"Wygenerowano w {context['software_name']} v{context['software_version']}. ",
            f"Autor oprogramowania: {context['software_author']} <{context['software_author_email']}>",
            "",
        ]
        return "\n".join(lines).strip() + "\n"

    @staticmethod
    def _write_docx(
        report_dir: Path,
        context: dict[str, Any],
        template: ReportTemplate,
        chart_entries: list[dict[str, Any]],
    ) -> Path | None:
        try:
            from docx import Document
            from docx.enum.text import WD_ALIGN_PARAGRAPH
            from docx.shared import Inches, Pt, RGBColor
        except ImportError:
            return None

        document = Document()
        document.core_properties.author = str(context.get("author") or APP_AUTHOR)
        document.core_properties.last_modified_by = APP_AUTHOR
        document.core_properties.comments = (
            f"Generated by {APP_NAME} v{APP_VERSION}; software author: {APP_AUTHOR} <{APP_AUTHOR_EMAIL}>"
        )
        section = document.sections[0]
        section.top_margin = Inches(0.7)
        section.bottom_margin = Inches(0.7)
        section.left_margin = Inches(0.75)
        section.right_margin = Inches(0.75)
        styles = document.styles
        theme_definition = get_report_theme(template.theme)
        styles["Normal"].font.name = theme_definition.docx_font
        styles["Normal"].font.size = Pt(9.5 if theme_definition.key in {"operational", "one_page", "technical"} else 10.5)
        for style_name in ("Title", "Heading 1", "Heading 2", "Heading 3"):
            if style_name in styles:
                styles[style_name].font.name = theme_definition.docx_font

        branding_monogram_raw = str(
            context.get("branding_monogram_path") or ""
        ).strip()
        branding_monogram_path = (
            Path(branding_monogram_raw) if branding_monogram_raw else None
        )

        title_paragraph = document.add_heading(context["title"], level=0)
        title_paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
        try:
            accent_rgb = RGBColor.from_string(theme_definition.accent.lstrip("#"))
            for run in title_paragraph.runs:
                run.font.color.rgb = accent_rgb
        except Exception:
            pass

        description_paragraph = document.add_paragraph(
            context.get("description") or ""
        )
        description_paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT

        cover_table = document.add_table(rows=1, cols=2)
        cover_table.autofit = False
        left_cell, right_cell = cover_table.rows[0].cells
        left_cell.width = Inches(4.20)
        right_cell.width = Inches(2.30)

        left_cell.paragraphs[0].add_run(
            f"Numer wydania: {context['release_number']}"
        )
        left_cell.add_paragraph(f"Data wydania: {context['release_date']}")
        left_cell.add_paragraph(f"Autor: {context['software_author']}")
        left_cell.add_paragraph(f"Kontakt: {context['software_author_email']}")
        left_cell.add_paragraph(f"Wygenerowano: {context['generated_at_display']}")
        left_cell.add_paragraph(f"Zbiór: {context['dataset_label']}")

        if branding_monogram_path and branding_monogram_path.is_file():
            brand_paragraph = right_cell.paragraphs[0]
            brand_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            brand_paragraph.add_run().add_picture(
                str(branding_monogram_path),
                width=Inches(2.20),
            )

        content = context["content"]
        overview = context["overview"]
        layout_items = context.get("layout_items") or ReportBuilder._layout_items(
            template,
            ReportTextContent.model_validate(content),
        )

        def add_bullets(values: list[Any]) -> None:
            for value in values:
                document.add_paragraph(str(value), style="List Bullet")

        for item in layout_items:
            if item.get("kind") == "custom":
                block = item.get("block") or {}
                document.add_heading(str(block.get("title") or "Sekcja własna"), level=1)
                paragraph = document.add_paragraph(str(block.get("content") or ""))
                if block.get("style") == "quote":
                    for run in paragraph.runs:
                        run.italic = True
                continue

            key = str(item.get("key") or "")
            heading = str(item.get("title") or key)
            if key == "executive_summary":
                document.add_heading(heading, level=1)
                document.add_paragraph(content.get("executive_summary", ""))
            elif key == "methodology":
                document.add_heading(heading, level=1)
                methodology = content.get("methodology") or (
                    f"Analiza obejmuje {overview.get('row_count', 0)} rekordów i "
                    f"{overview.get('column_count', 0)} zmiennych."
                )
                if context.get("filter_description"):
                    methodology += f" Zastosowany wybór danych: {context['filter_description']}."
                document.add_paragraph(methodology)
            elif key == "data_quality":
                document.add_heading(heading, level=1)
                if content.get("data_quality"):
                    document.add_paragraph(content["data_quality"])
                table = document.add_table(rows=1, cols=2)
                table.style = theme_definition.docx_table_style
                table.rows[0].cells[0].text = "Miara"
                table.rows[0].cells[1].text = "Wartość"
                metrics = [
                    ("Liczba rekordów", overview.get("row_count", 0)),
                    ("Liczba zmiennych", overview.get("column_count", 0)),
                    ("Udział braków", f"{float(overview.get('missing_share') or 0):.1%}"),
                    ("Duplikaty", overview.get("duplicate_rows", 0)),
                    ("Ocena jakości", f"{overview.get('quality_score', '—')}/100"),
                ]
                for label, value in metrics:
                    cells = table.add_row().cells
                    cells[0].text = str(label)
                    cells[1].text = str(value)
                for warning in context.get("warnings", []):
                    message = warning.get("message", "") if isinstance(warning, dict) else str(warning)
                    if message:
                        document.add_paragraph(f"Ostrzeżenie: {message}", style="List Bullet")
            elif key == "key_metrics":
                document.add_heading(heading, level=1)
                if content.get("key_metrics"):
                    document.add_paragraph(content["key_metrics"])
                table = document.add_table(rows=1, cols=5)
                table.style = theme_definition.docx_table_style
                for cell, label in zip(
                    table.rows[0].cells,
                    ["Zmienna", "Typ", "Braki", "Unikalne", "Najczęstsze / statystyki"],
                    strict=True,
                ):
                    cell.text = label
                for column in context.get("columns", [])[:40]:
                    cells = table.add_row().cells
                    cells[0].text = str(column.get("name", ""))
                    cells[1].text = f"{column.get('semantic_type', '')} ({column.get('dtype', '')})"
                    cells[2].text = f"{float(column.get('missing_share') or 0):.1%}"
                    cells[3].text = str(column.get("unique_count", ""))
                    detail = column.get("statistics") or {
                        row.get("value"): row.get("count") for row in (column.get("top_values") or [])[:5]
                    }
                    cells[4].text = json.dumps(detail, ensure_ascii=False, default=str)
            elif key == "visualizations" and chart_entries:
                document.add_heading(heading, level=1)
                if content.get("visualizations"):
                    document.add_paragraph(content["visualizations"])
                for entry in chart_entries:
                    document.add_heading(str(entry.get("title") or "Wykres"), level=2)
                    image_relative = entry.get("image")
                    image_path = report_dir / str(image_relative) if image_relative else None
                    if image_path and image_path.is_file():
                        document.add_picture(str(image_path), width=Inches(6.8))
                    elif entry.get("error"):
                        document.add_paragraph(f"Nie udało się utworzyć wykresu: {entry['error']}")
                    else:
                        document.add_paragraph("Interaktywny wykres jest dostępny w wersji HTML raportu.")
                    if entry.get("explanation"):
                        document.add_paragraph(str(entry["explanation"]))
            elif key == "ai_interpretation" and content.get("interpretation"):
                if context.get("narrative_source") == "ai":
                    model = str(context.get("narrative_model") or "").strip()
                    heading += f" — AI{f' ({model})' if model else ''}"
                elif context.get("narrative_source") == "manual":
                    heading += " — edytowana"
                else:
                    heading += " — lokalna"
                document.add_heading(heading, level=1)
                document.add_paragraph(str(content.get("interpretation") or ""))
            elif key == "evaluator_assessment" and content.get("evaluator_assessment"):
                document.add_heading(heading, level=1)
                evaluator = context.get("evaluator") or {}
                if evaluator:
                    document.add_paragraph(
                        f"Profil: {evaluator.get('name', '')} | Rola: {evaluator.get('role', '')} | "
                        f"Odbiorca: {evaluator.get('target_audience', '')} | "
                        f"Standard dowodów: {evaluator.get('evidence_standard', '')}"
                    )
                document.add_paragraph(str(content.get("evaluator_assessment") or ""))
                if content.get("evidence"):
                    document.add_heading("Podstawa oceny", level=2)
                    add_bullets(content["evidence"])
            elif key == "findings" and content.get("findings"):
                document.add_heading(heading, level=1)
                add_bullets(content["findings"])
            elif key == "risks" and content.get("risks"):
                document.add_heading(heading, level=1)
                add_bullets(content["risks"])
            elif key == "recommendations" and content.get("recommendations"):
                document.add_heading(heading, level=1)
                add_bullets(content["recommendations"])
                if content.get("caveats"):
                    document.add_heading("Ograniczenia", level=2)
                    add_bullets(content["caveats"])
            elif key == "follow_up_questions" and content.get("follow_up_questions"):
                document.add_heading(heading, level=1)
                add_bullets(content["follow_up_questions"])
            elif key == "appendix":
                document.add_heading(heading, level=1)
                document.add_paragraph(f"Identyfikator raportu: {context['report_id']}.")
                for issue in context.get("compatibility_issues", []):
                    document.add_paragraph(
                        f"{issue.get('severity', '').upper()}: {issue.get('message', '')}",
                        style="List Bullet",
                    )

        footer = section.footer.paragraphs[0]
        footer_text = str(content.get("footer") or f"{APP_NAME} | {context['report_id']}")
        footer.text = (
            f"{footer_text}\n{APP_NAME} v{APP_VERSION} · Autor oprogramowania: {APP_AUTHOR} · {APP_AUTHOR_EMAIL}"
        )
        footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
        path = report_dir / "report.docx"
        document.save(path)
        return path

    @staticmethod
    def _write_xlsx(report_dir: Path, frame: pd.DataFrame, profile: dict[str, Any]) -> Path | None:
        try:
            path = report_dir / "data_and_profile.xlsx"
            with pd.ExcelWriter(path, engine="openpyxl") as writer:
                writer.book.properties.creator = APP_AUTHOR
                writer.book.properties.lastModifiedBy = APP_AUTHOR
                writer.book.properties.title = f"{APP_NAME} report data"
                writer.book.properties.description = (
                    f"Generated by {APP_NAME} v{APP_VERSION}; software author: {APP_AUTHOR} <{APP_AUTHOR_EMAIL}>"
                )
                frame.to_excel(writer, sheet_name="Dane", index=False)
                pd.DataFrame(profile.get("columns", [])).to_excel(writer, sheet_name="Profil kolumn", index=False)
                pd.DataFrame([profile.get("overview", {})]).to_excel(writer, sheet_name="Podsumowanie", index=False)
            return path
        except Exception:
            return None

    @staticmethod
    def _reportlab_font_names() -> tuple[str, str]:
        """Register a Unicode font when one is available on the host."""

        try:
            from reportlab.pdfbase import pdfmetrics
            from reportlab.pdfbase.ttfonts import TTFont
        except Exception:
            return "Helvetica", "Helvetica-Bold"

        candidates = [
            (
                Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
                Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
            ),
            (
                Path("/usr/share/fonts/dejavu/DejaVuSans.ttf"),
                Path("/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf"),
            ),
            (
                Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "arial.ttf",
                Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "arialbd.ttf",
            ),
        ]
        for regular, bold in candidates:
            if not regular.is_file():
                continue
            try:
                if "SurveyStudioSans" not in pdfmetrics.getRegisteredFontNames():
                    pdfmetrics.registerFont(TTFont("SurveyStudioSans", str(regular)))
                if bold.is_file() and "SurveyStudioSans-Bold" not in pdfmetrics.getRegisteredFontNames():
                    pdfmetrics.registerFont(TTFont("SurveyStudioSans-Bold", str(bold)))
                bold_name = "SurveyStudioSans-Bold" if bold.is_file() else "SurveyStudioSans"
                return "SurveyStudioSans", bold_name
            except Exception:
                continue
        return "Helvetica", "Helvetica-Bold"

    @staticmethod
    def _write_pdf_reportlab(report_dir: Path) -> Path | None:
        """Create a colored, repeatable PDF from the already-generated Markdown.

        This renderer intentionally avoids browser and Pango state.  It is safe
        to call many times in one Streamlit process and includes the same static
        chart images that are embedded in DOCX and the report bundle.
        """

        try:
            from reportlab.lib import colors
            from reportlab.lib.enums import TA_CENTER, TA_LEFT
            from reportlab.lib.pagesizes import A4
            from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
            from reportlab.lib.units import mm
            from reportlab.lib.utils import ImageReader
            from reportlab.platypus import (
                HRFlowable,
                Image,
                PageBreak,
                Paragraph,
                SimpleDocTemplate,
                Spacer,
                Table,
                TableStyle,
            )
        except Exception:
            return None

        markdown_path = report_dir / "report.md"
        if not markdown_path.is_file():
            return None
        pdf_path = report_dir / "report.pdf"
        pdf_path.unlink(missing_ok=True)
        regular_font, bold_font = ReportBuilder._reportlab_font_names()

        styles = getSampleStyleSheet()
        accent = colors.HexColor("#2563EB")
        accent_dark = colors.HexColor("#173B76")
        teal = colors.HexColor("#0D9488")
        ink = colors.HexColor("#172033")
        muted = colors.HexColor("#5B677A")
        line = colors.HexColor("#D9E2EE")
        wash = colors.HexColor("#EEF4FB")

        title_style = ParagraphStyle(
            "SurveyTitle",
            parent=styles["Title"],
            fontName=bold_font,
            fontSize=24,
            leading=29,
            textColor=colors.white,
            alignment=TA_LEFT,
            spaceAfter=6 * mm,
        )
        cover_body_style = ParagraphStyle(
            "SurveyCoverBody",
            parent=styles["BodyText"],
            fontName=regular_font,
            fontSize=10,
            leading=14,
            textColor=colors.white,
            spaceAfter=2.2 * mm,
        )
        cover_meta_style = ParagraphStyle(
            "SurveyCoverMeta",
            parent=cover_body_style,
            fontSize=8.2,
            leading=11,
            textColor=colors.HexColor("#EAF2FF"),
            spaceAfter=1.2 * mm,
        )
        h2_style = ParagraphStyle(
            "SurveyH2",
            parent=styles["Heading2"],
            fontName=bold_font,
            fontSize=15,
            leading=19,
            textColor=accent_dark,
            spaceBefore=7 * mm,
            spaceAfter=3 * mm,
        )
        h3_style = ParagraphStyle(
            "SurveyH3",
            parent=styles["Heading3"],
            fontName=bold_font,
            fontSize=11.5,
            leading=15,
            textColor=teal,
            spaceBefore=4 * mm,
            spaceAfter=2 * mm,
        )
        body_style = ParagraphStyle(
            "SurveyBody",
            parent=styles["BodyText"],
            fontName=regular_font,
            fontSize=9.4,
            leading=13.2,
            textColor=ink,
            spaceAfter=2.2 * mm,
        )
        bullet_style = ParagraphStyle(
            "SurveyBullet",
            parent=body_style,
            leftIndent=5 * mm,
            firstLineIndent=-3.3 * mm,
            bulletIndent=1.5 * mm,
            spaceAfter=1.2 * mm,
        )
        quote_style = ParagraphStyle(
            "SurveyQuote",
            parent=body_style,
            leftIndent=7 * mm,
            rightIndent=5 * mm,
            textColor=muted,
            borderColor=accent,
            borderWidth=1.5,
            borderPadding=5,
            backColor=wash,
        )
        table_header_style = ParagraphStyle(
            "SurveyTableHeader",
            parent=body_style,
            fontName=bold_font,
            fontSize=8,
            leading=10,
            textColor=colors.white,
            alignment=TA_LEFT,
        )
        table_cell_style = ParagraphStyle(
            "SurveyTableCell",
            parent=body_style,
            fontSize=7.4,
            leading=9.2,
            spaceAfter=0,
        )
        footer_style = ParagraphStyle(
            "SurveyFooter",
            parent=body_style,
            fontSize=7.5,
            leading=9,
            textColor=muted,
            alignment=TA_CENTER,
        )

        def inline_markup(value: object) -> str:
            text = html.escape(str(value or ""), quote=False)
            text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
            text = re.sub(r"`(.+?)`", r"<font color='#173B76'>\1</font>", text)
            return text.replace("  ", "&nbsp;&nbsp;")

        def image_flowable(relative_path: str, alt: str) -> list[Any]:
            image_path = (report_dir / relative_path).resolve()
            try:
                image_path.relative_to(report_dir.resolve())
            except ValueError:
                return []
            if not image_path.is_file():
                return []
            try:
                width, height = ImageReader(str(image_path)).getSize()
                max_width = 174 * mm
                max_height = 105 * mm
                scale = min(max_width / max(width, 1), max_height / max(height, 1), 1.0)
                image = Image(str(image_path), width=width * scale, height=height * scale)
                image.hAlign = "CENTER"
                return [
                    Spacer(1, 1.5 * mm),
                    image,
                    Paragraph(inline_markup(alt), footer_style),
                    Spacer(1, 2.5 * mm),
                ]
            except Exception:
                return []

        def report_brand_image() -> Any | None:
            image_path = report_dir / "images" / REPORT_MONOGRAM_FILENAME
            if not image_path.is_file():
                return None
            try:
                width, height = ImageReader(str(image_path)).getSize()
                max_side = 55 * mm
                scale = min(
                    max_side / max(width, 1),
                    max_side / max(height, 1),
                    1.0,
                )
                image = Image(
                    str(image_path),
                    width=width * scale,
                    height=height * scale,
                )
                image.hAlign = "RIGHT"
                return image
            except Exception:
                return None

        def markdown_table(block: list[str]) -> Table | None:
            rows: list[list[str]] = []
            for line_value in block:
                cells = [cell.strip() for cell in line_value.strip().strip("|").split("|")]
                if cells and all(re.fullmatch(r":?-{3,}:?", cell.replace(" ", "")) for cell in cells):
                    continue
                rows.append(cells)
            if not rows:
                return None
            column_count = max(len(row) for row in rows)
            normalized = [row + [""] * (column_count - len(row)) for row in rows]
            data: list[list[Any]] = []
            for row_index, row in enumerate(normalized):
                style = table_header_style if row_index == 0 else table_cell_style
                data.append([Paragraph(inline_markup(cell), style) for cell in row])
            available_width = 174 * mm
            widths = [available_width / column_count] * column_count
            table = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
            table.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), accent),
                        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                        ("FONTNAME", (0, 0), (-1, 0), bold_font),
                        ("BACKGROUND", (0, 1), (-1, -1), colors.white),
                        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, wash]),
                        ("GRID", (0, 0), (-1, -1), 0.35, line),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 4),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                        ("TOPPADDING", (0, 0), (-1, -1), 4),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                    ]
                )
            )
            return table

        lines = markdown_path.read_text(encoding="utf-8").splitlines()
        story: list[Any] = []
        index = 0
        first_title = True
        while index < len(lines):
            raw = lines[index].rstrip()
            stripped = raw.strip()
            if not stripped:
                story.append(Spacer(1, 1.2 * mm))
                index += 1
                continue
            if stripped.startswith("|:") or stripped.startswith("|-") or stripped.startswith("|"):
                table_lines: list[str] = []
                while index < len(lines) and lines[index].strip().startswith("|"):
                    table_lines.append(lines[index].strip())
                    index += 1
                table = markdown_table(table_lines)
                if table is not None:
                    story.extend([Spacer(1, 1.5 * mm), table, Spacer(1, 2.5 * mm)])
                continue
            image_match = re.fullmatch(r"!\[(.*?)\]\((.*?)\)", stripped)
            if image_match:
                story.extend(image_flowable(image_match.group(2), image_match.group(1)))
                index += 1
                continue
            if stripped.startswith("# "):
                title = stripped[2:].strip()
                cover_description_lines: list[Any] = []
                cover_metadata_lines: list[Any] = []
                lookahead = index + 1
                while lookahead < len(lines):
                    candidate = lines[lookahead].strip()
                    if candidate.startswith("## "):
                        break
                    if candidate and candidate != "---":
                        target = (
                            cover_metadata_lines
                            if candidate.startswith("**")
                            else cover_description_lines
                        )
                        style = (
                            cover_meta_style
                            if candidate.startswith("**")
                            else cover_body_style
                        )
                        target.append(
                            Paragraph(inline_markup(candidate), style)
                        )
                    lookahead += 1

                brand_image = report_brand_image()
                description_cell = cover_description_lines or [
                    Spacer(1, 1 * mm)
                ]
                metadata_cell = cover_metadata_lines or [Spacer(1, 1 * mm)]
                if brand_image is None:
                    cover_data = [
                        [Paragraph(inline_markup(title), title_style)],
                        [description_cell],
                        [metadata_cell],
                    ]
                    cover_widths = [174 * mm]
                else:
                    cover_data = [
                        [Paragraph(inline_markup(title), title_style), ""],
                        [description_cell, ""],
                        [metadata_cell, brand_image],
                    ]
                    cover_widths = [116 * mm, 58 * mm]
                cover = Table(
                    cover_data,
                    colWidths=cover_widths,
                    hAlign="LEFT",
                )
                cover_style = [
                    ("BACKGROUND", (0, 0), (-1, -1), accent),
                    ("BOX", (0, 0), (-1, -1), 0, accent),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 10 * mm),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8 * mm),
                    ("TOPPADDING", (0, 0), (-1, -1), 7 * mm),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6 * mm),
                ]
                if brand_image is not None:
                    cover_style.extend(
                        [
                            ("SPAN", (0, 0), (1, 0)),
                            ("SPAN", (0, 1), (1, 1)),
                            ("LEFTPADDING", (1, 2), (1, 2), 1 * mm),
                            ("RIGHTPADDING", (1, 2), (1, 2), 1 * mm),
                            ("TOPPADDING", (1, 2), (1, 2), 1 * mm),
                            ("BOTTOMPADDING", (1, 2), (1, 2), 1 * mm),
                            ("ALIGN", (1, 2), (1, 2), "CENTER"),
                        ]
                    )
                cover.setStyle(TableStyle(cover_style))
                if not first_title:
                    story.append(PageBreak())
                story.extend([cover, Spacer(1, 5 * mm)])
                first_title = False
                index = lookahead
                continue
            elif stripped.startswith("## "):
                story.extend(
                    [
                        Paragraph(inline_markup(stripped[3:].strip()), h2_style),
                        HRFlowable(width="100%", thickness=1.1, color=line, spaceAfter=2 * mm),
                    ]
                )
            elif stripped.startswith("### "):
                story.append(Paragraph(inline_markup(stripped[4:].strip()), h3_style))
            elif stripped.startswith("- "):
                story.append(Paragraph(inline_markup(stripped[2:].strip()), bullet_style, bulletText="•"))
            elif stripped.startswith("> "):
                story.append(Paragraph(inline_markup(stripped[2:].strip()), quote_style))
            elif stripped == "---":
                story.append(HRFlowable(width="100%", thickness=0.8, color=line, spaceBefore=2 * mm, spaceAfter=2 * mm))
            else:
                story.append(Paragraph(inline_markup(stripped), body_style))
            index += 1

        def page_decor(canvas: Any, document: Any) -> None:
            canvas.saveState()
            canvas.setStrokeColor(line)
            canvas.setLineWidth(0.45)
            canvas.line(18 * mm, 13 * mm, A4[0] - 18 * mm, 13 * mm)
            try:
                canvas.setFont(regular_font, 7.5)
            except Exception:
                canvas.setFont("Helvetica", 7.5)
            canvas.setFillColor(muted)
            canvas.drawString(18 * mm, 8 * mm, f"{APP_NAME} v{APP_VERSION} · {APP_AUTHOR}")
            canvas.drawRightString(A4[0] - 18 * mm, 8 * mm, f"Strona {document.page}")
            canvas.restoreState()

        document = SimpleDocTemplate(
            str(pdf_path),
            pagesize=A4,
            rightMargin=18 * mm,
            leftMargin=18 * mm,
            topMargin=17 * mm,
            bottomMargin=18 * mm,
            title=f"{APP_NAME} report",
            author=APP_AUTHOR,
        )
        try:
            document.build(story, onFirstPage=page_decor, onLaterPages=page_decor)
        except Exception:
            pdf_path.unlink(missing_ok=True)
            return None
        return pdf_path if pdf_path.is_file() and pdf_path.stat().st_size > 0 else None

    @staticmethod
    def _write_pdf_weasyprint(report_dir: Path, rendered_html: str) -> Path | None:
        """Optional isolated WeasyPrint renderer with a hard timeout."""

        html_path = report_dir / "report.html"
        if not html_path.is_file():
            html_path.write_text(rendered_html, encoding="utf-8")
        pdf_path = report_dir / "report.pdf"
        pdf_path.unlink(missing_ok=True)
        try:
            timeout_seconds = max(10, min(300, int(os.getenv("SURVEY_STUDIO_PDF_TIMEOUT", "90"))))
        except (TypeError, ValueError):
            timeout_seconds = 90
        script = (
            "import sys; "
            "from weasyprint import HTML; "
            "HTML(filename=sys.argv[1], base_url=sys.argv[3]).write_pdf(sys.argv[2])"
        )
        try:
            completed = subprocess.run(
                [sys.executable, "-c", script, str(html_path), str(pdf_path), str(report_dir)],
                check=False,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
            )
        except (OSError, subprocess.TimeoutExpired):
            pdf_path.unlink(missing_ok=True)
            return None
        if completed.returncode == 0 and pdf_path.is_file() and pdf_path.stat().st_size > 0:
            return pdf_path
        pdf_path.unlink(missing_ok=True)
        return None

    @staticmethod
    def _write_pdf(report_dir: Path, rendered_html: str) -> Path | None:
        renderer = os.getenv("SURVEY_STUDIO_PDF_RENDERER", "reportlab").strip().casefold()
        if renderer in {"", "none", "off", "disabled"}:
            return None
        if renderer in {"reportlab", "auto"}:
            rendered = ReportBuilder._write_pdf_reportlab(report_dir)
            if rendered is not None or renderer == "reportlab":
                return rendered
        if renderer in {"weasyprint", "weasy", "html", "auto"}:
            return ReportBuilder._write_pdf_weasyprint(report_dir, rendered_html)
        return None

