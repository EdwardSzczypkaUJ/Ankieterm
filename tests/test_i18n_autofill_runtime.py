from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from core import i18n, i18n_autofill


def _read(path: Path) -> dict[str, str]:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def isolated_catalogs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "i18n"
    root.mkdir()
    for language in ("english", "polski", "deutsch"):
        (root / f"{language}.json").write_text("{}\n", encoding="utf-8")

    monkeypatch.setattr(i18n, "CONFIG_I18N_DIR", root)
    monkeypatch.setattr(i18n_autofill, "I18N_DIR", root)
    i18n._load_catalog.cache_clear()
    i18n_autofill._INFLIGHT.clear()
    i18n_autofill.clear_translation_cooldowns()
    yield root
    i18n._load_catalog.cache_clear()
    i18n_autofill._INFLIGHT.clear()
    i18n_autofill.clear_translation_cooldowns()


def _enable_runtime_autofill(
    monkeypatch: pytest.MonkeyPatch,
    translator_factory: Callable[[], object | None],
) -> None:
    monkeypatch.setattr(i18n, "_auto_translate_enabled", lambda: True)
    monkeypatch.setattr(i18n_autofill, "_get_active_translator", translator_factory)


def test_disabled_runtime_autofill_does_not_resolve_provider_or_write(
    isolated_catalogs: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(i18n, "_auto_translate_enabled", lambda: False)

    def unexpected_provider_lookup() -> object:
        raise AssertionError("provider lookup must not run while Active translator is disabled")

    monkeypatch.setattr(i18n_autofill, "_get_active_translator", unexpected_provider_lookup)

    result = i18n.translate("A completely new report label", lang="polski")

    assert result == "A completely new report label"
    assert _read(isolated_catalogs / "english.json") == {}
    assert _read(isolated_catalogs / "polski.json") == {}


def test_missing_label_without_ai_is_rendered_in_english_without_catalog_writes(
    isolated_catalogs: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_runtime_autofill(monkeypatch, lambda: None)

    result = i18n.translate("Additional instructions for AI", lang="polski")

    assert result == "Additional instructions for AI"
    assert _read(isolated_catalogs / "english.json") == {}
    assert _read(isolated_catalogs / "polski.json") == {}
    assert _read(isolated_catalogs / "deutsch.json") == {}


def test_runtime_translates_only_the_current_language_and_commits_source_with_result(
    isolated_catalogs: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str]] = []

    class DummyTranslator:
        def translate(self, text: str, *, target_language: str) -> str:
            calls.append((text, target_language))
            return "Dodatkowe instrukcje dla AI"

    _enable_runtime_autofill(monkeypatch, lambda: DummyTranslator())
    monkeypatch.setattr(i18n, "get_lang", lambda: "polski")

    result = i18n.translate("Additional instructions for AI")

    assert result == "Dodatkowe instrukcje dla AI"
    assert calls == [("Additional instructions for AI", "Polish")]
    assert _read(isolated_catalogs / "english.json") == {
        "Additional instructions for AI": "Additional instructions for AI"
    }
    assert _read(isolated_catalogs / "polski.json") == {
        "Additional instructions for AI": "Dodatkowe instrukcje dla AI"
    }
    assert _read(isolated_catalogs / "deutsch.json") == {}


def test_unchanged_model_output_is_not_saved_as_translation(
    isolated_catalogs: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class CopyingTranslator:
        def is_available(self) -> bool:
            return True

        def translate(self, text: str, *, target_language: str) -> str:
            return text

    _enable_runtime_autofill(monkeypatch, lambda: CopyingTranslator())
    key = "1. Source and template compatibility"

    result = i18n.translate(key, lang="polski")

    assert result == key
    assert _read(isolated_catalogs / "english.json") == {}
    assert _read(isolated_catalogs / "polski.json") == {}


def test_legacy_copied_english_value_is_ignored_without_any_catalog_write(
    isolated_catalogs: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = "2. Report structure and visual elements"
    polish_path = isolated_catalogs / "polski.json"
    polish_path.write_text(
        json.dumps({key: key}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    i18n._load_catalog.cache_clear()
    _enable_runtime_autofill(monkeypatch, lambda: None)
    english_before = (isolated_catalogs / "english.json").read_bytes()
    polish_before = polish_path.read_bytes()

    result = i18n.translate(key, lang="polski")

    assert result == key
    assert (isolated_catalogs / "english.json").read_bytes() == english_before
    assert polish_path.read_bytes() == polish_before


def test_unavailable_provider_is_checked_once_during_failure_cooldown(
    isolated_catalogs: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checks = 0

    class UnavailableTranslator:
        def is_available(self) -> bool:
            nonlocal checks
            checks += 1
            return False

        def translate(self, text: str, *, target_language: str) -> str:
            raise AssertionError("translation must not run when provider is unavailable")

    _enable_runtime_autofill(monkeypatch, lambda: UnavailableTranslator())

    assert i18n.translate("First missing report label", lang="polski") == (
        "First missing report label"
    )
    assert i18n.translate("Second missing report label", lang="polski") == (
        "Second missing report label"
    )

    assert checks == 1
    assert _read(isolated_catalogs / "english.json") == {}
    assert _read(isolated_catalogs / "polski.json") == {}


def test_failed_provider_does_not_leave_partial_source_or_target_entries(
    isolated_catalogs: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class BrokenTranslator:
        def is_available(self) -> bool:
            return True

        def translate(self, text: str, *, target_language: str) -> str:
            raise RuntimeError("provider unavailable")

    _enable_runtime_autofill(monkeypatch, lambda: BrokenTranslator())

    result = i18n.translate(
        "3. Evaluator profile and analytical perspective",
        lang="polski",
    )

    assert result == "3. Evaluator profile and analytical perspective"
    assert _read(isolated_catalogs / "english.json") == {}
    assert _read(isolated_catalogs / "polski.json") == {}


def test_known_report_designer_labels_are_seeded_in_polish_catalog() -> None:
    root = Path(__file__).resolve().parents[1] / "config" / "i18n"
    english = _read(root / "english.json")
    polish = _read(root / "polski.json")
    expected = {
        "Additional instructions for AI / local interpretation": (
            "Dodatkowe instrukcje dla AI / interpretacji lokalnej"
        ),
        "1. Source and template compatibility": "1. Zgodność źródła i wzorca",
        "2. Report structure and visual elements": "2. Struktura raportu i elementy wizualne",
        "3. Evaluator profile and analytical perspective": (
            "3. Profil oceniającego i perspektywa analityczna"
        ),
        "4. Editable report text and conclusions": "4. Edytowalna treść raportu i wnioski",
        "5. Generation and reusable template": (
            "5. Generowanie i wzorzec wielokrotnego użytku"
        ),
    }
    for key, translated in expected.items():
        assert english[key] == key
        assert polish[key] == translated
        assert polish[key] != key
