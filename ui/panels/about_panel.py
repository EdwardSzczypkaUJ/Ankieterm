from __future__ import annotations

import base64
import textwrap
from html import escape as _xml_escape

import streamlit as st

from core.i18n import _tr
from core.version import (
    APP_AUTHOR,
    APP_AUTHOR_EMAIL,
    APP_COPYRIGHT,
    APP_NAME,
    APP_RELEASE_DATE,
    APP_VERSION,
)

from .base_panel import BasePanel


class AboutPanel(BasePanel):
    """Localized product overview.

    Every stable, user-facing phrase in this panel is routed through ``_tr`` at
    the call site.  This is deliberate: the About page is one of the first
    screens users inspect when checking language support, so it must not rely on
    implicit wrapper translation or on runtime-only auto-fill.
    """

    key = "about"

    @staticmethod
    def _hero_svg_data_uri() -> str:
        hero_title = _xml_escape(_tr("Composable data and AI workflows"))
        hero_subtitle = _xml_escape(
            _tr("Reusable blocks → typed ProjectGraph → governed artifacts")
        )
        svg = f"""
        <svg xmlns="http://www.w3.org/2000/svg" width="1200" height="520" viewBox="0 0 1200 520" fill="none">
          <defs>
            <linearGradient id="bg" x1="0" y1="0" x2="1200" y2="520" gradientUnits="userSpaceOnUse">
              <stop stop-color="#0F172A"/>
              <stop offset="1" stop-color="#1D4ED8"/>
            </linearGradient>
            <linearGradient id="card" x1="0" y1="0" x2="1" y2="1">
              <stop stop-color="#FFFFFF" stop-opacity="0.22"/>
              <stop offset="1" stop-color="#FFFFFF" stop-opacity="0.08"/>
            </linearGradient>
            <filter id="blur" x="0" y="0" width="1200" height="520" filterUnits="userSpaceOnUse">
              <feGaussianBlur stdDeviation="20"/>
            </filter>
          </defs>

          <rect width="1200" height="520" rx="28" fill="url(#bg)"/>
          <circle cx="180" cy="96" r="84" fill="#60A5FA" fill-opacity="0.18" filter="url(#blur)"/>
          <circle cx="1030" cy="92" r="100" fill="#22C55E" fill-opacity="0.14" filter="url(#blur)"/>
          <circle cx="980" cy="420" r="86" fill="#A78BFA" fill-opacity="0.16" filter="url(#blur)"/>

          <rect x="58" y="58" width="1084" height="404" rx="26" fill="url(#card)" stroke="rgba(255,255,255,0.26)"/>

          <rect x="96" y="118" width="338" height="224" rx="22" fill="#0B1220" fill-opacity="0.85" stroke="#93C5FD" stroke-opacity="0.35"/>
          <rect x="118" y="144" width="118" height="18" rx="9" fill="#60A5FA" fill-opacity="0.92"/>
          <rect x="118" y="182" width="274" height="14" rx="7" fill="#E2E8F0" fill-opacity="0.85"/>
          <rect x="118" y="208" width="252" height="14" rx="7" fill="#CBD5E1" fill-opacity="0.65"/>
          <rect x="118" y="234" width="232" height="14" rx="7" fill="#CBD5E1" fill-opacity="0.55"/>
          <rect x="118" y="278" width="90" height="34" rx="12" fill="#22C55E"/>
          <rect x="220" y="278" width="114" height="34" rx="12" fill="#1D4ED8"/>

          <rect x="470" y="96" width="296" height="144" rx="22" fill="#FFFFFF" fill-opacity="0.10" stroke="#FFFFFF" stroke-opacity="0.20"/>
          <rect x="494" y="122" width="180" height="16" rx="8" fill="#F8FAFC" fill-opacity="0.90"/>
          <rect x="494" y="156" width="228" height="12" rx="6" fill="#E2E8F0" fill-opacity="0.72"/>
          <rect x="494" y="180" width="208" height="12" rx="6" fill="#E2E8F0" fill-opacity="0.56"/>
          <circle cx="716" cy="190" r="20" fill="#22C55E" fill-opacity="0.85"/>
          <path d="M707 190.5l7 7 12-15" stroke="white" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>

          <rect x="796" y="96" width="284" height="144" rx="22" fill="#FFFFFF" fill-opacity="0.10" stroke="#FFFFFF" stroke-opacity="0.20"/>
          <rect x="820" y="122" width="120" height="16" rx="8" fill="#F8FAFC" fill-opacity="0.90"/>
          <rect x="820" y="158" width="212" height="14" rx="7" fill="#93C5FD" fill-opacity="0.85"/>
          <rect x="820" y="186" width="164" height="14" rx="7" fill="#A7F3D0" fill-opacity="0.82"/>
          <rect x="820" y="214" width="188" height="14" rx="7" fill="#C4B5FD" fill-opacity="0.82"/>

          <rect x="470" y="268" width="610" height="150" rx="22" fill="#FFFFFF" fill-opacity="0.10" stroke="#FFFFFF" stroke-opacity="0.20"/>
          <path d="M512 367c58-28 88-76 134-76 48 0 58 52 106 52 41 0 58-36 95-36 41 0 72 54 121 54 36 0 64-22 84-38" stroke="#93C5FD" stroke-width="8" stroke-linecap="round"/>
          <path d="M512 384c52 0 78-38 124-38 42 0 60 28 108 28 46 0 66-30 110-30 39 0 58 22 90 22 42 0 70-26 108-54" stroke="#22C55E" stroke-width="8" stroke-linecap="round" opacity="0.9"/>
          <circle cx="650" cy="291" r="8" fill="#93C5FD"/>
          <circle cx="824" cy="343" r="8" fill="#22C55E"/>
          <circle cx="1018" cy="309" r="8" fill="#C4B5FD"/>

          <text x="104" y="384" fill="#F8FAFC" font-size="34" font-family="Arial, sans-serif" font-weight="700">{hero_title}</text>
          <text x="104" y="420" fill="#CBD5E1" font-size="20" font-family="Arial, sans-serif">{hero_subtitle}</text>
        </svg>
        """
        raw = textwrap.dedent(svg).strip().encode("utf-8")
        return "data:image/svg+xml;base64," + base64.b64encode(raw).decode("ascii")

    @staticmethod
    def _translated_bullet(source_text: str) -> None:
        """Render a bullet whose source has already been routed through ``_tr``."""

        st.write(f"• {source_text}")

    def render(self, **kwargs) -> None:
        image_uri = self._hero_svg_data_uri()

        st.markdown(
            f"""
            <div style="
                border:1px solid rgba(148,163,184,.20);
                border-radius:24px;
                overflow:hidden;
                background:linear-gradient(180deg, rgba(15,23,42,.03), rgba(15,23,42,.01));
                margin-bottom:1rem;
            ">
                <img src="{image_uri}" alt="{_tr('Analytics assistant overview')}"
                     style="display:block;width:100%;height:auto;max-height:360px;object-fit:cover;" />
            </div>
            """,
            unsafe_allow_html=True,
        )

        st.markdown(f"## 🧩 {_tr('Reusable blocks, ProjectGraphs and evidence-based reports')}")
        st.markdown(
            f"""
            <div style="
                display:flex;
                flex-wrap:wrap;
                align-items:center;
                gap:.55rem;
                margin:-.35rem 0 .65rem 0;
            ">
                <span style="font-weight:700;">{APP_NAME}</span>
                <span style="
                    display:inline-flex;
                    align-items:center;
                    border:1px solid rgba(96,165,250,.42);
                    border-radius:999px;
                    padding:.18rem .62rem;
                    background:rgba(59,130,246,.12);
                    font-weight:700;
                    white-space:nowrap;
                ">{_tr('Software version')}: v{APP_VERSION}</span>
                <span style="opacity:.72;white-space:nowrap;">
                    {_tr('Release date')}: {APP_RELEASE_DATE}
                </span>
            </div>
            <div style="
                border:1px solid rgba(148,163,184,.24);
                border-radius:14px;
                padding:.75rem .9rem;
                margin:0 0 1rem 0;
                background:rgba(15,23,42,.035);
            ">
                <strong>{_tr('Software author')}:</strong> {APP_AUTHOR}<br>
                <strong>{_tr('Contact')}:</strong>
                <a href="mailto:{APP_AUTHOR_EMAIL}">{APP_AUTHOR_EMAIL}</a><br>
                <span style="opacity:.72;">{APP_COPYRIGHT}</span>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.write(
            _tr(
                "Ankieterm Block Platform is a complete environment for building data, form, AI and reporting workflows from reusable, versioned blocks connected in a typed ProjectGraph."
            )
        )

        col1, col2 = st.columns([1, 1])
        with col1:
            st.markdown(f"### {_tr('Block library and project design')}")
            self._translated_bullet(
                _tr(
                    "Reusable Data Source, Data Model, mapping, transformation, filter, JOIN, form, grouping, matching, chart and report blocks"
                )
            )
            self._translated_bullet(
                _tr(
                    "DRAFT, PUBLISHED and ARCHIVED definition lifecycle with PINNED and LATEST project instances"
                )
            )
            self._translated_bullet(
                _tr(
                    "Graphical canvas plus tree, table and form-based editing using one canonical ProjectGraph"
                )
            )
            self._translated_bullet(
                _tr(
                    "Typed ports, cycle prevention, explicit input/output connection editors and impact analysis"
                )
            )
            self._translated_bullet(
                _tr(
                    "Project, block and artifact publication with revisions, lineage and places of use"
                )
            )
        with col2:
            st.markdown(f"### {_tr('Execution, AI and governance')}")
            self._translated_bullet(
                _tr(
                    "Dependency-aware runtime, WAITING_FOR_INPUT continuation, retry and PENDING/STALE execution"
                )
            )
            self._translated_bullet(
                _tr(
                    "Optional AI assistance with Generate → Review → Apply → Save and explicit local fallback disclosure"
                )
            )
            self._translated_bullet(
                _tr(
                    "Interactive Plotly dashboards and evidence-based reports separating facts, interpretations, risks and recommendations"
                )
            )
            self._translated_bullet(
                _tr(
                    "Central i18n, role-specific layouts, Status, EventBus, AppState, SharedVar, debug control and telemetry"
                )
            )
            self._translated_bullet(
                _tr(
                    "Administrator integrity checks for the original UI baseline, current release files and documentation freshness"
                )
            )

        st.markdown(f"### {_tr('Recommended end-to-end workflow')}")
        with st.expander(_tr("From reusable definitions to a governed result"), expanded=True):
            self._translated_bullet(
                _tr("Create or reuse block definitions in the Block library.")
            )
            self._translated_bullet(
                _tr("Create a blank ProjectGraph and connect compatible inputs and outputs.")
            )
            self._translated_bullet(
                _tr(
                    "Configure each block in its native friendly editor; raw JSON remains an expert-only option."
                )
            )
            self._translated_bullet(
                _tr(
                    "Run preflight, review the topological plan and execute the whole project or a selected target with prerequisites."
                )
            )
            self._translated_bullet(
                _tr("Inspect artifacts, dashboards, reports, status, events and lineage.")
            )
            self._translated_bullet(
                _tr(
                    "Publish a selected definition, project revision or result only after validation."
                )
            )

        with st.expander(_tr("Operational safeguards and inherited shell"), expanded=False):
            self._translated_bullet(
                _tr(
                    "The public platform version is separate from the retained legacy shell version."
                )
            )
            self._translated_bullet(
                _tr(
                    "Events preserve operation history; Status presents the latest object state; SharedVar synchronises UI context without duplicating datasets."
                )
            )
            self._translated_bullet(
                _tr(
                    "The application does not require AI: deterministic local methods remain available and are disclosed in outputs."
                )
            )
            self._translated_bullet(
                _tr(
                    "The graphical editor is optional; tree and form-based fallback editing remains available."
                )
            )
            self._translated_bullet(
                _tr(
                    "The administrator can compare tracked UI files with original_ui_manifest.json and identify approved or unexpected changes."
                )
            )

        st.caption(
            f"{APP_NAME} v{APP_VERSION} · {_tr('Software author')}: "
            f"{APP_AUTHOR} · {APP_AUTHOR_EMAIL}"
        )
