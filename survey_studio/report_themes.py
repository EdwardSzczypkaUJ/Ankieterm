from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ReportThemeDefinition:
    key: str
    label: str
    description: str
    best_for: str
    accent: str
    accent_dark: str
    secondary: str
    page_background: str
    paper_background: str
    body_font: str
    heading_font: str
    docx_font: str
    docx_table_style: str = "Light Shading Accent 1"


_REPORT_THEMES: tuple[ReportThemeDefinition, ...] = (
    ReportThemeDefinition(
        key="professional",
        label="Professional",
        description="Balanced business report with a polished cover, metric cards and full analytical sections.",
        best_for="standard survey reports, management and external recipients",
        accent="#2563EB",
        accent_dark="#173B76",
        secondary="#0D9488",
        page_background="#EEF4FB",
        paper_background="#FFFFFF",
        body_font="Inter,Segoe UI,Arial,sans-serif",
        heading_font="Inter,Segoe UI,Arial,sans-serif",
        docx_font="Aptos",
    ),
    ReportThemeDefinition(
        key="executive",
        label="Executive",
        description="Strong board-ready visual hierarchy with dark navy, concise decision blocks and high-contrast metrics.",
        best_for="board meetings, directors and decision briefs",
        accent="#0F3D78",
        accent_dark="#081F3D",
        secondary="#0F766E",
        page_background="#E9EEF5",
        paper_background="#FFFFFF",
        body_font="Inter,Segoe UI,Arial,sans-serif",
        heading_font="Inter,Segoe UI,Arial,sans-serif",
        docx_font="Aptos Display",
        docx_table_style="Medium Shading 1 Accent 1",
    ),
    ReportThemeDefinition(
        key="minimal",
        label="Minimal",
        description="Quiet and restrained layout with flat surfaces, generous whitespace and reduced decoration.",
        best_for="short internal reports and recipients who prefer simple documents",
        accent="#334155",
        accent_dark="#0F172A",
        secondary="#475569",
        page_background="#F8FAFC",
        paper_background="#FFFFFF",
        body_font="Inter,Segoe UI,Arial,sans-serif",
        heading_font="Inter,Segoe UI,Arial,sans-serif",
        docx_font="Aptos",
        docx_table_style="Light Grid Accent 1",
    ),
    ReportThemeDefinition(
        key="academic",
        label="Academic / research",
        description="Publication-oriented typography with serif headings, restrained colour and emphasis on methodology and limitations.",
        best_for="research papers, methodology reviews and academic appendices",
        accent="#5B3A29",
        accent_dark="#352116",
        secondary="#6B7280",
        page_background="#F4F1EB",
        paper_background="#FFFDF8",
        body_font="Georgia,Times New Roman,serif",
        heading_font="Georgia,Times New Roman,serif",
        docx_font="Cambria",
        docx_table_style="Light Shading Accent 3",
    ),
    ReportThemeDefinition(
        key="storytelling",
        label="Storytelling",
        description="Editorial report with warm colours, narrative callouts and stronger emphasis on respondent voice and context.",
        best_for="communication reports, stakeholder stories and change narratives",
        accent="#C2410C",
        accent_dark="#7C2D12",
        secondary="#A16207",
        page_background="#FFF7ED",
        paper_background="#FFFCF7",
        body_font="Inter,Segoe UI,Arial,sans-serif",
        heading_font="Georgia,Times New Roman,serif",
        docx_font="Aptos",
        docx_table_style="Light Shading Accent 2",
    ),
    ReportThemeDefinition(
        key="operational",
        label="Operational dashboard",
        description="Compact, high-information layout designed for recurring reviews, service levels and operational actions.",
        best_for="weekly operations, service reviews, incident and SLA reporting",
        accent="#0369A1",
        accent_dark="#0C4A6E",
        secondary="#0F766E",
        page_background="#EAF4F8",
        paper_background="#FFFFFF",
        body_font="Inter,Segoe UI,Arial,sans-serif",
        heading_font="Inter,Segoe UI,Arial,sans-serif",
        docx_font="Aptos Narrow",
        docx_table_style="Medium Grid 1 Accent 1",
    ),
    ReportThemeDefinition(
        key="public",
        label="Public / accessible",
        description="Accessible, plain-language style with larger text, visible contrast and clear explanations for non-technical audiences.",
        best_for="public summaries, residents, employees and broad audiences",
        accent="#005EA8",
        accent_dark="#003A6B",
        secondary="#00703C",
        page_background="#F3F7FA",
        paper_background="#FFFFFF",
        body_font="Arial,Helvetica,sans-serif",
        heading_font="Arial,Helvetica,sans-serif",
        docx_font="Arial",
        docx_table_style="Colorful List Accent 1",
    ),
    ReportThemeDefinition(
        key="workshop",
        label="Workshop / action plan",
        description="Facilitation-oriented layout with action blocks, prompts and highlighted decisions for group workshops.",
        best_for="retrospectives, workshops, action planning and team discussions",
        accent="#7C3AED",
        accent_dark="#4C1D95",
        secondary="#EA580C",
        page_background="#F5F3FF",
        paper_background="#FFFEFF",
        body_font="Inter,Segoe UI,Arial,sans-serif",
        heading_font="Inter,Segoe UI,Arial,sans-serif",
        docx_font="Aptos",
        docx_table_style="Colorful Grid Accent 4",
    ),
    ReportThemeDefinition(
        key="technical",
        label="Technical / audit",
        description="Data-contract and audit style with dense tables, monospace accents and explicit provenance information.",
        best_for="data quality, engineering, compliance and reproducibility reviews",
        accent="#0F766E",
        accent_dark="#134E4A",
        secondary="#475569",
        page_background="#ECFDF5",
        paper_background="#FFFFFF",
        body_font="Inter,Segoe UI,Arial,sans-serif",
        heading_font="ui-monospace,SFMono-Regular,Consolas,monospace",
        docx_font="Consolas",
        docx_table_style="Medium Grid 2 Accent 3",
    ),
    ReportThemeDefinition(
        key="one_page",
        label="One-page brief",
        description="Very compact decision brief that keeps the most important findings, evidence and actions close together.",
        best_for="one-page summaries, email attachments and rapid decision meetings",
        accent="#1D4ED8",
        accent_dark="#1E3A8A",
        secondary="#0F766E",
        page_background="#F8FAFC",
        paper_background="#FFFFFF",
        body_font="Inter,Segoe UI,Arial,sans-serif",
        heading_font="Inter,Segoe UI,Arial,sans-serif",
        docx_font="Aptos Narrow",
        docx_table_style="Light Shading Accent 1",
    ),
)

REPORT_THEME_KEYS: tuple[str, ...] = tuple(item.key for item in _REPORT_THEMES)
REPORT_THEME_BY_KEY: dict[str, ReportThemeDefinition] = {item.key: item for item in _REPORT_THEMES}


def normalize_report_theme(value: str | None) -> str:
    key = str(value or "professional").strip().casefold().replace("-", "_").replace(" ", "_")
    aliases = {
        "business": "professional",
        "board": "executive",
        "research": "academic",
        "academic_research": "academic",
        "narrative": "storytelling",
        "operations": "operational",
        "accessible": "public",
        "public_accessible": "public",
        "action": "workshop",
        "action_plan": "workshop",
        "audit": "technical",
        "onepage": "one_page",
        "brief": "one_page",
    }
    key = aliases.get(key, key)
    return key if key in REPORT_THEME_BY_KEY else "professional"


def get_report_theme(value: str | None) -> ReportThemeDefinition:
    return REPORT_THEME_BY_KEY[normalize_report_theme(value)]


def report_theme_catalog() -> list[ReportThemeDefinition]:
    return list(_REPORT_THEMES)
