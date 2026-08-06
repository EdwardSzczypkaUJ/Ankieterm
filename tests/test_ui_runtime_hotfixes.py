from __future__ import annotations

import json
from pathlib import Path

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]


def _run(relative_path: str) -> AppTest:
    return AppTest.from_file(str(ROOT / relative_path), default_timeout=30).run()


def test_debug_console_global_panel_has_a_working_log_renderer() -> None:
    app = _run("tests/_debug_console_hotfix_apptest_app.py")
    assert not app.exception
    assert not app.error
    assert len(app.text_area) == 1
    assert app.text_area[0].disabled is True


def test_integrated_value_mapping_step_renders_with_real_data() -> None:
    app = _run("tests/_value_mapping_hotfix_apptest_app.py")
    assert not app.exception
    assert not app.error
    assert any("Value mapping" in str(item.value) for item in app.markdown)
    assert len(app.selectbox) >= 3
    assert len(app.number_input) >= 1


def test_analysis_node_opens_survey_and_response_tabs_without_duplicate_tree_nodes() -> None:
    app = _run("tests/_analysis_home_apptest_app.py")
    assert not app.exception
    assert not app.error
    labels = [str(tab.label) for tab in app.tabs]
    assert labels == ["Overview", "Survey designer", "Collect responses", "Responses"]


def test_analysis_node_opens_one_survey_and_response_workspace() -> None:
    app = _run("tests/_analysis_home_apptest_app.py")
    assert not app.exception
    assert not app.error
    assert not app.warning
    assert [tab.label for tab in app.tabs] == [
        "Overview",
        "Survey designer",
        "Collect responses",
        "Responses",
    ]


def test_report_designer_and_template_manager_render_without_runtime_errors() -> None:
    app = _run("tests/_report_designer_apptest_app.py")
    assert not app.exception
    assert not app.error
    assert any("Source and template compatibility" in str(item.value) for item in app.subheader)
    assert any("Evaluator profiles" in str(item.value) for item in app.subheader)
    assert len(app.text_area) >= 12
    assert len(app.selectbox) >= 8
    assert any("Example report gallery" in str(item.label) for item in app.expander)

    install_examples = next(button for button in app.button if button.label == "Install selected examples")
    app = install_examples.click().run()
    assert not app.exception
    assert not app.error
    assert any("Examples are ready" in str(item.value) for item in app.success)

    generate_conclusions = next(
        button
        for button in app.button
        if button.label == "Generate or refine conclusions for this evaluator profile"
    )
    app = generate_conclusions.click().run()
    assert not app.exception
    assert not app.error
    text_by_label = {item.label: str(item.value or "") for item in app.text_area}
    assert text_by_label["Analytical interpretation"]
    assessment = text_by_label["Assessment from the evaluator profile"]
    assert "Komitet" in assessment and "jakości" in assessment
    assert text_by_label["Evidence supporting the conclusions — one per line"]
    assert text_by_label["Risks and counterarguments — one per line"]

    generate_report = next(button for button in app.button if button.label == "Generate rich editable report")
    # Building the complete HTML/Markdown/DOCX/XLSX/PDF bundle can
    # legitimately exceed the general 30-second widget interaction timeout.
    # A 180-second bound still detects a real hang while exercising the full
    # production report path instead of disabling PDF or other artifacts.
    app = generate_report.click().run(timeout=180)
    assert not app.exception
    assert not app.error
    assert any("report was created successfully" in str(item.value).casefold() for item in app.success)
    assert any("Latest report" in str(item.value) for item in app.subheader)


def test_data_modeler_preview_loads_rows_from_the_active_analysis() -> None:
    app = _run("tests/_data_modeler_preview_apptest_app.py")
    assert not app.exception
    assert not app.error

    preview = next(button for button in app.button if button.label == "Preview")
    app = preview.click().run()

    assert not app.exception
    assert not app.error
    assert not any("metadata only" in str(item.value).casefold() for item in app.info)
    assert not any("no active analysis directory" in str(item.value).casefold() for item in app.warning)
    assert len(app.dataframe) == 1
    assert app.dataframe[0].value.to_dict(orient="records") == [
        {"respondent_id": 1, "city": "Warszawa", "score": 5},
        {"respondent_id": 2, "city": "Kraków", "score": 4},
        {"respondent_id": 3, "city": "Gdańsk", "score": 3},
    ]
    metadata = json.loads(app.json[0].value)
    assert metadata["status"] == "ok"
    assert metadata["row_count"] == 3
    assert metadata["columns"] == ["respondent_id", "city", "score"]


def test_schema_and_value_mappings_are_visible_in_picker_and_profile() -> None:
    app = _run("tests/_mapped_dataset_apptest_app.py")
    assert not app.exception
    assert not app.error
    assert len(app.dataframe) == 1
    frame = app.dataframe[0].value
    assert frame.to_dict(orient="list") == {
        "Ocena": [1, 2, 3],
        "Status": ["Nieaktywny", "Aktywny", "Aktywny"],
    }
    payload = json.loads(app.json[0].value)
    assert payload["columns"] == ["Ocena", "Status"]
    assert payload["mapping"]["schema_mapping_name"] == "Nazwy biznesowe"
    assert payload["mapping"]["value_mapping_name"] == "Etykiety statusu"
    assert payload["mapping"]["column_aliases"]["old_score"] == "Ocena"
    chart_payload = json.loads(app.json[1].value)
    assert chart_payload[0]["x"] == "Ocena"
    assert chart_payload[0]["color"] == "Status"


def test_active_schema_and_value_mappings_reach_data_modeler_preview() -> None:
    app = _run("tests/_data_mapping_propagation_apptest_app.py")
    assert not app.exception
    assert not app.error

    preview = next(button for button in app.button if button.label == "Preview")
    app = preview.click().run()

    assert not app.exception
    assert not app.error
    assert len(app.dataframe) == 1
    assert app.dataframe[0].value.to_dict(orient="records") == [
        {"Respondent": 1, "Status odpowiedzi": "Niekompletna", "Miasto": "Warszawa"},
        {"Respondent": 2, "Status odpowiedzi": "Kompletna", "Miasto": "Kraków"},
        {"Respondent": 3, "Status odpowiedzi": "Kompletna", "Miasto": "Gdańsk"},
    ]
    metadata = json.loads(app.json[0].value)
    assert metadata["columns"] == ["Respondent", "Status odpowiedzi", "Miasto"]
    active = metadata["input_mappings"]["survey_answers"]
    assert active["schema_mapping_name"] == "Nazwy raportowe"
    assert active["value_mapping_name"] == "Etykiety odpowiedzi"


def test_source_preview_uses_analysis_relative_workflow_path() -> None:
    app = _run("tests/_relative_source_path_apptest_app.py")
    assert not app.exception
    assert not app.error
    assert not any("Path does not exist" in str(item.value) for item in app.error)

    preview = next(button for button in app.button if button.label == "Preview logical data")
    app = preview.click().run()

    assert not app.exception
    assert not app.error
    assert len(app.dataframe) == 1
    assert app.dataframe[0].value.to_dict(orient="records") == [
        {"name": "Ada", "age": 31},
        {"name": "Jan", "age": 17},
    ]
