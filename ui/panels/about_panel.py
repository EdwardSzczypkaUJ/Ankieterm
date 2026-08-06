from __future__ import annotations

import base64
from functools import cache
from html import escape as _html_escape
from pathlib import Path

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

ROOT = Path(__file__).resolve().parents[2]
ABOUT_HERO_PATH = ROOT / "assets" / "branding" / "ankieterm_about_hero.jpg"
ABOUT_COLUMN_WIDTHS = (1.0, 1.0)


@cache
def _about_hero_data_uri() -> str:
    raw = ABOUT_HERO_PATH.read_bytes()
    return "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")


class AboutPanel(BasePanel):
    """Localized product overview.

    Every stable, user-facing phrase in this panel is routed through ``_tr`` at
    the call site.  This is deliberate: the About page is one of the first
    screens users inspect when checking language support, so it must not rely on
    implicit wrapper translation or on runtime-only auto-fill.
    """

    key = "about"

    @staticmethod
    def _translated_bullet(source_text: str) -> None:
        """Render a bullet whose source has already been routed through ``_tr``."""

        st.write(f"• {source_text}")

    def render(self, **kwargs) -> None:
        image_uri = _about_hero_data_uri()
        overview_label = _html_escape(_tr("Analytics assistant overview"))
        headline = _html_escape(
            _tr("Reusable blocks, ProjectGraphs and evidence-based reports")
        )
        workflow_label = _html_escape(_tr("Composable data and AI workflows"))
        governance_flow = _html_escape(
            _tr("Reusable blocks → typed ProjectGraph → governed artifacts")
        )
        st.markdown(
            f"""
            <section data-about-section="headline" style="
                border:1px solid rgba(148,163,184,.20);
                border-radius:18px;
                padding:1rem 1.15rem;
                margin:0 0 1rem 0;
                background:rgba(15,23,42,.025);
            ">
                <div data-about-copy="overview-label" style="
                    font-size:.72rem;
                    font-weight:700;
                    letter-spacing:.09em;
                    text-transform:uppercase;
                    opacity:.64;
                    margin:0 0 .42rem 0;
                ">{overview_label}</div>
                <h2 style="margin:0;line-height:1.2;">🧩 {headline}</h2>
                <div data-about-copy="workflow-label" style="
                    margin:.55rem 0 .18rem 0;
                    font-size:1rem;
                    font-weight:650;
                    line-height:1.35;
                ">{workflow_label}</div>
                <div data-about-copy="governance-flow" style="
                    font-size:.86rem;
                    line-height:1.4;
                    opacity:.72;
                ">{governance_flow}</div>
            </section>
            """,
            unsafe_allow_html=True,
        )

        content_col, visual_col = st.columns(ABOUT_COLUMN_WIDTHS, gap="large")

        with content_col:
            app_name = _html_escape(APP_NAME)
            version_label = _html_escape(_tr("Software version"))
            version_value = _html_escape(f"v{APP_VERSION}")
            release_label = _html_escape(_tr("Release date"))
            release_value = _html_escape(APP_RELEASE_DATE)
            author_label = _html_escape(_tr("Software author"))
            author_value = _html_escape(APP_AUTHOR)
            contact_label = _html_escape(_tr("Contact"))
            contact_value = _html_escape(APP_AUTHOR_EMAIL)
            copyright_value = _html_escape(APP_COPYRIGHT)
            st.markdown(
                f"""
                <section data-about-column="content" style="
                    height:100%;
                    border:1px solid rgba(148,163,184,.20);
                    border-radius:18px;
                    padding:1rem 1.15rem;
                    background:rgba(15,23,42,.025);
                ">
                    <div data-about-row="app-name" style="
                        font-size:1.35rem;
                        font-weight:700;
                        line-height:1.25;
                        margin:0 0 1rem 0;
                    ">{app_name}</div>
                    <div data-about-row="software-version" style="
                        border-bottom:1px solid rgba(148,163,184,.18);
                        padding:0 0 .75rem 0;
                        margin:0 0 .75rem 0;
                    ">
                        <strong>{version_label}:</strong> {version_value}
                    </div>
                    <div data-about-row="release-date" style="
                        border-bottom:1px solid rgba(148,163,184,.18);
                        padding:0 0 .75rem 0;
                        margin:0 0 .75rem 0;
                    ">
                        <strong>{release_label}:</strong> {release_value}
                    </div>
                    <div data-about-row="author-card" style="
                        border:1px solid rgba(148,163,184,.24);
                        border-radius:14px;
                        padding:.85rem .95rem;
                        background:rgba(15,23,42,.035);
                        line-height:1.7;
                    ">
                        <strong>{author_label}:</strong> {author_value}<br>
                        <strong>{contact_label}:</strong>
                        <a href="mailto:{contact_value}">{contact_value}</a><br>
                        <span style="opacity:.72;">{copyright_value}</span>
                    </div>
                </section>
                """,
                unsafe_allow_html=True,
            )

        with visual_col:
            image_alt = _html_escape(APP_NAME)
            st.markdown(
                f"""
                <section data-about-column="visual"
                         data-branding-asset="ankieterm_about_hero"
                         style="
                            border:1px solid rgba(148,163,184,.24);
                            border-radius:18px;
                            overflow:hidden;
                            background:rgba(15,23,42,.035);
                            box-shadow:0 16px 34px rgba(15,23,42,.14);
                            width:100%;
                            margin:0 0 1rem 0;
                         ">
                    <img src="{image_uri}" alt="{image_alt}"
                         style="display:block;width:100%;height:auto;" />
                </section>
                """,
                unsafe_allow_html=True,
            )

        description = _html_escape(
            _tr(
                "Ankieterm Block Platform is a complete environment for building data, form, AI and reporting workflows from reusable, versioned blocks connected in a typed ProjectGraph."
            )
        )
        st.markdown(
            f"""
            <section data-about-section="description" style="
                border:1px solid rgba(148,163,184,.20);
                border-radius:18px;
                padding:.9rem 1.1rem;
                margin:.15rem 0 1.25rem 0;
                background:rgba(15,23,42,.025);
                line-height:1.65;
            ">{description}</section>
            """,
            unsafe_allow_html=True,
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
