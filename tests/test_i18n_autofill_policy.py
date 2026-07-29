from __future__ import annotations

import json
from pathlib import Path

from core import i18n, i18n_autofill
from core.i18n_quality import is_meaningful_translation, is_untranslated_copy


def _write_catalog(path: Path, values: dict[str, str]) -> None:
    path.write_text(json.dumps(values, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _prepare_catalogs(tmp_path: Path, monkeypatch, *, english=None, polish=None) -> Path:
    directory = tmp_path / "i18n"
    directory.mkdir()
    _write_catalog(directory / "english.json", english or {})
    _write_catalog(directory / "polski.json", polish or {})
    monkeypatch.setattr(i18n, "CONFIG_I18N_DIR", directory)
    monkeypatch.setattr(i18n_autofill, "I18N_DIR", directory)
    i18n._load_catalog.cache_clear()
    i18n_autofill._INFLIGHT.clear()
    i18n_autofill.clear_translation_cooldowns()
    return directory


def test_environment_variables_are_available_without_a_dotenv_file(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(i18n_autofill, "_ENV_PATH", tmp_path / "missing.env")
    monkeypatch.setenv("MML_PROVIDER", "OpenAI")
    monkeypatch.setenv("MML_OPENAI_API_KEY", "test-secret")

    values = i18n_autofill._load_env()

    assert values["MML_PROVIDER"] == "OpenAI"
    assert values["MML_OPENAI_API_KEY"] == "test-secret"


def test_no_ai_registers_only_source_and_never_writes_english_to_target(tmp_path: Path, monkeypatch) -> None:
    directory = _prepare_catalogs(tmp_path, monkeypatch)
    monkeypatch.setattr(i18n_autofill, "_get_active_translator", lambda: None)

    changed = i18n_autofill.ensure_key_translated(
        key="Additional instructions for AI",
        target_language="polski",
    )

    english = json.loads((directory / "english.json").read_text(encoding="utf-8"))
    polish = json.loads((directory / "polski.json").read_text(encoding="utf-8"))
    assert changed is False
    assert "Additional instructions for AI" not in english
    assert "Additional instructions for AI" not in polish


def test_no_ai_ignores_legacy_key_equals_key_without_writing_catalogs(
    tmp_path: Path,
    monkeypatch,
) -> None:
    key = "1. Source and template compatibility"
    directory = _prepare_catalogs(
        tmp_path,
        monkeypatch,
        english={key: key},
        polish={key: key},
    )
    monkeypatch.setattr(i18n_autofill, "_get_active_translator", lambda: None)
    english_before = (directory / "english.json").read_bytes()
    polish_before = (directory / "polski.json").read_bytes()

    changed = i18n_autofill.ensure_key_translated(key=key, target_language="polski")

    assert changed is False
    assert (directory / "english.json").read_bytes() == english_before
    assert (directory / "polski.json").read_bytes() == polish_before


def test_available_ai_translates_unknown_source_while_polish_ui_is_active(tmp_path: Path, monkeypatch) -> None:
    directory = _prepare_catalogs(tmp_path, monkeypatch)

    class DummyTranslator:
        def translate(self, text: str, *, target_language: str) -> str:
            assert text == "Additional instructions for AI"
            assert target_language == "Polish"
            return "Dodatkowe instrukcje dla AI"

    monkeypatch.setattr(i18n, "_auto_translate_enabled", lambda: True)
    monkeypatch.setattr(i18n_autofill, "_get_active_translator", lambda: DummyTranslator())

    rendered = i18n.translate("Additional instructions for AI", lang="polski")

    assert rendered == "Dodatkowe instrukcje dla AI"
    english = json.loads((directory / "english.json").read_text(encoding="utf-8"))
    polish = json.loads((directory / "polski.json").read_text(encoding="utf-8"))
    assert english["Additional instructions for AI"] == "Additional instructions for AI"
    assert polish["Additional instructions for AI"] == "Dodatkowe instrukcje dla AI"


def test_valid_ai_translation_overwrites_legacy_copied_english_value(
    tmp_path: Path,
    monkeypatch,
) -> None:
    key = "1. Source and template compatibility"
    directory = _prepare_catalogs(
        tmp_path,
        monkeypatch,
        english={key: key},
        polish={key: key},
    )

    class DummyTranslator:
        def translate(self, text: str, *, target_language: str) -> str:
            assert text == key
            assert target_language == "Polish"
            return "1. Zgodność źródła i wzorca"

    monkeypatch.setattr(i18n_autofill, "_get_active_translator", lambda: DummyTranslator())

    changed = i18n_autofill.ensure_key_translated(key=key, target_language="polski")

    assert changed is True
    polish = json.loads((directory / "polski.json").read_text(encoding="utf-8"))
    assert polish[key] == "1. Zgodność źródła i wzorca"


def test_unavailable_ai_keeps_english_in_memory_without_target_entry(tmp_path: Path, monkeypatch) -> None:
    key = "4. Editable report text and conclusions"
    directory = _prepare_catalogs(tmp_path, monkeypatch, english={key: key})
    monkeypatch.setattr(i18n, "_auto_translate_enabled", lambda: True)
    monkeypatch.setattr(i18n_autofill, "_get_active_translator", lambda: None)

    assert i18n.translate(key, lang="polski") == key
    polish = json.loads((directory / "polski.json").read_text(encoding="utf-8"))
    assert key not in polish


def test_ai_copying_english_sentence_is_rejected_and_not_persisted(tmp_path: Path, monkeypatch) -> None:
    key = "5. Generation and reusable template"
    directory = _prepare_catalogs(tmp_path, monkeypatch, english={key: key})

    class CopyingTranslator:
        def translate(self, text: str, *, target_language: str) -> str:
            return text

    monkeypatch.setattr(i18n_autofill, "_get_active_translator", lambda: CopyingTranslator())
    changed = i18n_autofill.ensure_key_translated(key=key, target_language="polski")

    assert changed is False
    polish = json.loads((directory / "polski.json").read_text(encoding="utf-8"))
    assert key not in polish


def test_translation_failure_does_not_create_fake_target_value(tmp_path: Path, monkeypatch) -> None:
    key = "2. Report structure and visual elements"
    directory = _prepare_catalogs(tmp_path, monkeypatch, english={key: key})

    class FailingTranslator:
        def translate(self, text: str, *, target_language: str) -> str:
            raise ConnectionError("provider unavailable")

    monkeypatch.setattr(i18n_autofill, "_get_active_translator", lambda: FailingTranslator())
    changed = i18n_autofill.ensure_key_translated(key=key, target_language="polski")

    assert changed is False
    polish = json.loads((directory / "polski.json").read_text(encoding="utf-8"))
    assert key not in polish


def test_identical_international_terms_can_be_valid_but_sentences_cannot() -> None:
    assert is_meaningful_translation("SQL", "SQL", target_language="polski")
    assert not is_untranslated_copy("Status", "Status", target_language="polski")
    assert not is_meaningful_translation(
        "Source and template compatibility",
        "Source and template compatibility",
        target_language="polski",
    )
    assert not is_meaningful_translation(
        "Reports",
        "Reports",
        target_language="polski",
    )


def test_seeded_report_designer_labels_are_real_polish_translations() -> None:
    root = Path(__file__).resolve().parents[1]
    english = json.loads((root / "config" / "i18n" / "english.json").read_text(encoding="utf-8"))
    polish = json.loads((root / "config" / "i18n" / "polski.json").read_text(encoding="utf-8"))
    keys = (
        "Additional instructions for AI / local interpretation",
        "1. Source and template compatibility",
        "2. Report structure and visual elements",
        "3. Evaluator profile and analytical perspective",
        "4. Editable report text and conclusions",
        "5. Generation and reusable template",
    )
    for key in keys:
        assert english[key] == key
        assert polish[key]
        assert polish[key] != key
