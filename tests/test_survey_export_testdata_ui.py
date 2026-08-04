from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

from survey_studio.repository import StudioRepository

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "tests/_survey_export_testdata_apptest_app.py"
ANALYSIS = Path("/tmp/stage_a_survey_export_testdata_apptest")


def test_response_workspace_exposes_column_names_csv_and_test_data_tools() -> None:
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not app.exception
    assert not app.error
    assert any(item.label == "Column name generator" for item in app.expander)
    assert any(item.label == "CSV export" for item in app.expander)
    assert any(item.label == "Synthetic test data generator" for item in app.expander)
    assert any(item.label == "Download responses CSV" for item in app.get("download_button"))
    assert any(item.label == "Download column dictionary CSV" for item in app.get("download_button"))


def test_ui_can_generate_and_save_column_names() -> None:
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    generate = next(item for item in app.button if item.label == "Generate suggestions")
    app = generate.click().run()
    assert not app.exception
    save = next(item for item in app.button if item.label == "Save column names")
    app = save.click().run()
    assert not app.exception
    survey = StudioRepository(ANALYSIS).list_surveys()[0]
    assert survey.column_names["q_age"] in {"wiek", "age"}
    assert survey.column_names["q_rating"]
    assert survey.column_names["q_rating"] not in {"q_rating", "q_age"}


def test_ui_can_generate_marked_test_responses() -> None:
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    count = next(item for item in app.number_input if item.label == "Number of test responses")
    app = count.set_value(3).run()
    generate = next(item for item in app.button if item.label == "Generate and save test responses")
    app = generate.click().run()
    assert not app.exception
    repository = StudioRepository(ANALYSIS)
    assert repository.response_count(scope="real") == 1
    assert repository.response_count(scope="test") == 3
