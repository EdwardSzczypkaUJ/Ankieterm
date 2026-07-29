from __future__ import annotations

from ankieterm_blocks.config_contracts import ReportConfig, validate_block_config


def test_report_config_accepts_visualizations_text_from_friendly_editor() -> None:
    payload = {
        "title": "Raport testowy",
        "visualizations": "Wprowadzenie do wykresów i interpretacji.",
    }

    validated = validate_block_config("report", payload)

    assert validated["title"] == "Raport testowy"
    assert validated["visualizations"] == "Wprowadzenie do wykresów i interpretacji."


def test_report_config_defaults_visualizations_to_empty_text() -> None:
    validated = ReportConfig.model_validate({}).model_dump(mode="python")

    assert validated["visualizations"] == ""


def test_report_editor_content_fields_share_one_strict_contract() -> None:
    payload = {
        "executive_summary": "Podsumowanie",
        "methodology": "Metodyka",
        "data_quality": "Jakość danych",
        "key_metrics": "Metryki",
        "visualizations": "Wizualizacje",
        "interpretation": "Interpretacja",
        "evaluator_assessment": "Ocena",
        "findings": ["Wniosek"],
        "evidence": ["Dowód"],
        "risks": ["Ryzyko"],
        "recommendations": ["Rekomendacja"],
        "caveats": ["Zastrzeżenie"],
        "follow_up_questions": ["Pytanie"],
    }

    validated = validate_block_config("report", payload)

    assert validated["visualizations"] == "Wizualizacje"
    assert validated["follow_up_questions"] == ["Pytanie"]


def test_duplicate_column_aliases_are_deterministic_and_do_not_mutate_source() -> None:
    import pandas as pd

    from ankieterm_blocks.editor_support import dataframe_for_display, unique_column_names

    names = ["age_band", "age_band", "age_band__2", "age_band", "education_level", "education_level"]
    assert unique_column_names(names) == [
        "age_band",
        "age_band__2",
        "age_band__2__2",
        "age_band__3",
        "education_level",
        "education_level__2",
    ]

    frame = pd.DataFrame([[1, 2, 3, 4]], columns=["age_band", "age_band", "education_level", "education_level"])
    display, aliases = dataframe_for_display(frame)

    assert list(frame.columns) == ["age_band", "age_band", "education_level", "education_level"]
    assert list(display.columns) == ["age_band", "age_band__2", "education_level", "education_level__2"]
    assert aliases == [
        {"position": 1, "original": "age_band", "display": "age_band__2"},
        {"position": 3, "original": "education_level", "display": "education_level__2"},
    ]


def test_final_editor_validation_is_inside_a_panel_error_boundary() -> None:
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")

    assert "Validation belongs to the same panel boundary as rendering" in source
    assert "return validate_block_config(implementation, result)" in source
