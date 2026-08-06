from __future__ import annotations

import json
from pathlib import Path

from core import event_bus, status
from core.version import (
    APP_AUTHOR,
    APP_AUTHOR_EMAIL,
    APP_NAME,
    APP_RELEASE_DATE,
    APP_VERSION,
)
from survey_studio.report_examples import (
    generate_sample_reports,
    install_sample_report_pack,
    installed_sample_state,
    sample_dataset_catalog,
    sample_report_catalog,
    sample_template_id,
)
from survey_studio.studio import SurveyAnalyticsStudio


def _studio(tmp_path: Path) -> SurveyAnalyticsStudio:
    analysis = tmp_path / "analysis"
    analysis.mkdir(parents=True, exist_ok=True)
    return SurveyAnalyticsStudio(analysis)


def test_sample_catalog_covers_multiple_report_perspectives() -> None:
    catalog = sample_report_catalog()
    assert len(catalog) >= 8
    assert {item.category for item in catalog} >= {
        "HR / zarząd",
        "HR / ryzyko",
        "Metodologia",
        "CX / produkt",
        "Rozwój / szkolenia",
        "Uniwersalny",
    }
    assert all(item.test_focus for item in catalog)
    assert len(sample_dataset_catalog()) == 3


def test_install_sample_pack_creates_real_datasets_profiles_and_templates_idempotently(tmp_path: Path) -> None:
    studio = _studio(tmp_path)
    owner_id = "tester"

    first = install_sample_report_pack(studio, owner_id=owner_id)
    assert len(first.datasets_created) == 3
    assert len(first.templates_saved) == len(sample_report_catalog())
    assert len(first.profiles_saved) >= 5
    assert not first.errors

    state = installed_sample_state(studio, owner_id)
    assert state["datasets"] == 3
    assert state["templates"] == len(sample_report_catalog())
    assert state["profiles"] >= 5

    templates = {template.template_id: template for template in studio.repository.list_templates(owner_id)}
    for blueprint in sample_report_catalog():
        template = templates[sample_template_id(blueprint.key, owner_id)]
        assert template.text_defaults.executive_summary
        assert template.evaluator_profile_snapshot
        if blueprint.dataset_key is None:
            assert template.source_contract is None
        else:
            assert template.source_contract is not None
            assert template.source_contract.dataset_id.startswith("demo_report_")
            assert template.chart_specs
            assert any(column.required for column in template.source_contract.columns)

    second = install_sample_report_pack(studio, owner_id=owner_id)
    assert not second.datasets_created
    assert not second.templates_saved
    assert len(second.datasets_reused) == 3
    assert len(second.templates_reused) == len(sample_report_catalog())


def test_refresh_restores_only_stable_demo_template_not_user_copy(tmp_path: Path) -> None:
    studio = _studio(tmp_path)
    owner_id = "tester"
    install_sample_report_pack(studio, owner_id=owner_id, selected_keys=["employee_executive"])
    template_id = sample_template_id("employee_executive", owner_id)
    template = studio.repository.get_template(template_id)
    assert template is not None
    template.name = "Zmieniony przykład"
    studio.repository.save_template(template)

    copied = template.model_copy(deep=True)
    copied.template_id = "tpl_user_copy"
    copied.name = "Moja kopia"
    studio.repository.save_template(copied)

    install_sample_report_pack(
        studio,
        owner_id=owner_id,
        selected_keys=["employee_executive"],
        refresh_existing=True,
    )
    assert studio.repository.get_template(template_id).name.startswith("Przykład —")
    assert studio.repository.get_template("tpl_user_copy").name == "Moja kopia"


def test_generate_ready_sample_report_uses_normal_report_engine_and_telemetry(tmp_path: Path) -> None:
    studio = _studio(tmp_path)
    owner_id = "tester"
    event_bus.clear_history()
    status.clear()
    status.set_active(True)

    install_sample_report_pack(
        studio,
        owner_id=owner_id,
        selected_keys=["employee_executive"],
    )
    result = generate_sample_reports(
        studio,
        owner_id=owner_id,
        selected_keys=["employee_executive"],
        prefer_ai=False,
    )

    assert len(result.reports_generated) == 1
    artifact = result.reports_generated[0]
    for key in ("html", "markdown", "docx", "xlsx", "pdf", "bundle"):
        assert Path(artifact[key]).is_file()
    html = Path(artifact["html"]).read_text(encoding="utf-8")
    assert "[PRZYKŁAD]" in html
    assert "#2563EB" in html or "37, 99, 235" in html
    assert APP_AUTHOR in html
    assert APP_AUTHOR_EMAIL in html
    assert f"{APP_NAME} v{APP_VERSION}" in html

    markdown = Path(artifact["markdown"]).read_text(encoding="utf-8")
    assert APP_AUTHOR in markdown
    assert APP_AUTHOR_EMAIL in markdown

    manifest = json.loads(Path(artifact["manifest"]).read_text(encoding="utf-8"))
    assert manifest["software"] == {
        "name": APP_NAME,
        "version": APP_VERSION,
        "release_date": APP_RELEASE_DATE,
        "author": APP_AUTHOR,
        "author_email": APP_AUTHOR_EMAIL,
    }

    from docx import Document
    from openpyxl import load_workbook

    document = Document(artifact["docx"])
    assert document.core_properties.author == "Użytkownik"
    assert document.core_properties.last_modified_by == APP_AUTHOR
    assert APP_AUTHOR in str(document.core_properties.comments or "")
    assert APP_AUTHOR_EMAIL in str(document.core_properties.comments or "")
    workbook = load_workbook(artifact["xlsx"], read_only=True)
    try:
        assert workbook.properties.creator == APP_AUTHOR
        assert workbook.properties.lastModifiedBy == APP_AUTHOR
    finally:
        workbook.close()

    assert studio.repository.list_reports(owner_id)

    topics = [item.topic for item in event_bus.history()]
    assert "sample_reports.install.completed" in topics
    assert "sample_reports.generate.completed" in topics
    assert "report.generate.completed" in topics
    assert any(item.object_type == "report" for item in status.latest())


def test_universal_example_can_generate_without_selecting_another_sample(tmp_path: Path) -> None:
    studio = _studio(tmp_path)
    owner_id = "tester"
    installed = install_sample_report_pack(
        studio,
        owner_id=owner_id,
        selected_keys=["universal_quality"],
    )
    assert installed.datasets_created == ["demo_report_employee_pulse"]
    generated = generate_sample_reports(
        studio,
        owner_id=owner_id,
        selected_keys=["universal_quality"],
        prefer_ai=False,
    )
    assert len(generated.reports_generated) == 1
    assert not generated.errors
