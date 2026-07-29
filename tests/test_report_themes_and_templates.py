from __future__ import annotations

from pathlib import Path

from survey_studio.report_examples import (
    generate_sample_reports,
    install_sample_report_pack,
    sample_report_catalog,
    sample_template_id,
)
from survey_studio.report_themes import (
    REPORT_THEME_KEYS,
    get_report_theme,
    normalize_report_theme,
    report_theme_catalog,
)
from survey_studio.studio import SurveyAnalyticsStudio


def _studio(tmp_path: Path) -> SurveyAnalyticsStudio:
    analysis = tmp_path / "analysis"
    analysis.mkdir(parents=True, exist_ok=True)
    return SurveyAnalyticsStudio(analysis)


def test_theme_registry_has_distinct_supported_styles() -> None:
    assert REPORT_THEME_KEYS == (
        "professional",
        "executive",
        "minimal",
        "academic",
        "storytelling",
        "operational",
        "public",
        "workshop",
        "technical",
        "one_page",
    )
    catalog = report_theme_catalog()
    assert len(catalog) == len(REPORT_THEME_KEYS)
    assert len({theme.accent for theme in catalog}) >= 8
    assert all(theme.description and theme.best_for for theme in catalog)
    assert normalize_report_theme("one-page") == "one_page"
    assert normalize_report_theme("research") == "academic"
    assert normalize_report_theme("unknown") == "professional"
    assert get_report_theme("public").docx_font == "Arial"


def test_example_catalog_covers_every_report_theme() -> None:
    catalog = sample_report_catalog()
    assert len(catalog) == 19
    keys = {item.key for item in catalog}
    assert {
        "clustering_segmentation",
        "matching_similarity",
        "survey_form_results",
    }.issubset(keys)
    assert {item.theme for item in catalog} == set(REPORT_THEME_KEYS)
    assert {item.key for item in catalog} >= {
        "employee_storytelling",
        "employee_one_page",
        "customer_public",
        "customer_minimal",
        "customer_operations",
        "training_workshop",
        "training_academic",
        "universal_decision_brief",
    }


def test_installed_templates_preserve_blueprint_theme(tmp_path: Path) -> None:
    studio = _studio(tmp_path)
    owner_id = "theme-tester"
    selected = [
        "employee_storytelling",
        "customer_public",
        "customer_operations",
        "training_academic",
        "universal_decision_brief",
    ]
    install_sample_report_pack(studio, owner_id=owner_id, selected_keys=selected)
    blueprints = {item.key: item for item in sample_report_catalog()}
    for key in selected:
        template = studio.repository.get_template(sample_template_id(key, owner_id))
        assert template is not None
        assert template.theme == blueprints[key].theme
        assert template.text_defaults.executive_summary


def test_public_sample_report_renders_theme_class_and_accessible_css(tmp_path: Path) -> None:
    studio = _studio(tmp_path)
    owner_id = "theme-tester"
    install_sample_report_pack(studio, owner_id=owner_id, selected_keys=["customer_public"])
    generated = generate_sample_reports(
        studio,
        owner_id=owner_id,
        selected_keys=["customer_public"],
        prefer_ai=False,
    )
    assert not generated.errors
    html_path = Path(generated.reports_generated[0]["html"])
    html = html_path.read_text(encoding="utf-8")
    assert 'body class="theme-public"' in html
    assert "font-size:17px" in html
    assert "--accent:#005ea8" in html


def test_one_page_template_reduces_enabled_sections(tmp_path: Path) -> None:
    studio = _studio(tmp_path)
    owner_id = "theme-tester"
    install_sample_report_pack(studio, owner_id=owner_id, selected_keys=["employee_one_page"])
    template = studio.repository.get_template(sample_template_id("employee_one_page", owner_id))
    assert template is not None
    enabled = {section.key for section in template.sections if section.enabled}
    assert enabled == {
        "executive_summary",
        "data_quality",
        "visualizations",
        "findings",
        "risks",
        "recommendations",
    }
