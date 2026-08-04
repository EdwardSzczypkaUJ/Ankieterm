from __future__ import annotations

import json
from pathlib import Path

from ankieterm_blocks.catalog import load_catalog
from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS

ROOT = Path(__file__).resolve().parents[1]

REQUIRED_I18N = {'Download PDF': 'Pobierz PDF', 'Engine / algorithm: {value}': 'Silnik / algorytm: {value}', 'Evaluated records': 'Ocenione rekordy', 'Evaluation status': 'Status oceny', 'Generate or refresh PDF from current HTML': 'Wygeneruj lub odśwież PDF z bieżącego HTML', 'Higher is better': 'Wyższa wartość jest lepsza', 'Interpretation direction': 'Kierunek interpretacji', 'Lower is better': 'Niższa wartość jest lepsza', 'Metric': 'Miara', 'PDF generation failed': 'Generowanie PDF nie powiodło się', 'PDF has not been generated for this final HTML yet.': 'PDF nie został jeszcze wygenerowany dla tego końcowego HTML.', 'PDF was regenerated from the exact current HTML.': 'PDF został ponownie wygenerowany dokładnie z bieżącego HTML.', 'Rendering the exact final HTML to PDF...': 'Renderowanie dokładnego końcowego HTML do PDF...', 'The exact final report HTML file could not be resolved, so PDF cannot be generated.': 'Nie udało się ustalić dokładnego końcowego pliku HTML raportu, dlatego nie można wygenerować PDF.', 'The PDF file is temporarily locked or inaccessible: {error}': 'Plik PDF jest tymczasowo zablokowany lub niedostępny: {error}', 'Unavailability reason': 'Przyczyna niedostępności'}


def test_v15_2_catalog_project_count_follows_manifest_and_registry() -> None:
    catalog = load_catalog(app_root=ROOT)
    manifest = json.loads(
        (
            ROOT
            / "examples"
            / "block_platform"
            / "catalog"
            / "catalog.json"
        ).read_text(encoding="utf-8")
    )
    assert len(catalog.projects) == len(manifest["project_files"])
    assert {item.project_id for item in catalog.projects} == set(
        SAMPLE_PROJECT_IDS.values()
    )


def test_v15_2_pdf_and_grouping_keys_exist_in_english_and_polish() -> None:
    english = json.loads(
        (ROOT / "config/i18n/english.json").read_text(encoding="utf-8")
    )
    polish = json.loads(
        (ROOT / "config/i18n/polski.json").read_text(encoding="utf-8")
    )
    for key, expected_polish in REQUIRED_I18N.items():
        assert english.get(key) == key
        assert polish.get(key) == expected_polish


def test_v15_2_restoration_tests_use_the_canonical_approval_registry() -> None:
    source = (ROOT / "tests/test_restoration_contract.py").read_text(
        encoding="utf-8"
    )
    assert "def _approved_original_ui_paths" in source
    assert "intentional_exceptions = _approved_original_ui_paths()" in source
