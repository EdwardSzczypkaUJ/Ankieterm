# Zmiany specyficzne dla wydania 3.3.56

Wydanie dodaje spójny branding panelu About i raportów, pełnoszerokościowy
układ tytułu oraz opisu, sześć osobnych wierszy metadanych i powiększony
monogram. Do dokumentacji włączono 11 raportów ProjectGraph w formatach HTML
i PDF, wygenerowanych przez OpenAI z modelem `gpt-4.1-mini`. Dwa przebiegi
formularzowe użyły danych oznaczonych `is_test=true`, a tymczasowe odpowiedzi
zostały usunięte po zakończeniu. Autorem oprogramowania jest Edward Szczypka, kontakt:
edward@szczypka.guru. Widoczne daty są prezentowane bez technicznego separatora T.

# Manifest zmian - Ankieterm Block Platform 3.3.56

**Autor:** Edward Szczypka  
**Kontakt:** edward@szczypka.guru

## Lokalizacja i panel About

- Wszystkie stabilne teksty panelu About są jawnie opakowane `_tr()` w miejscu użycia.
- Uzupełniono kanoniczny katalog `english.json` i wbudowany katalog `polski.json` dla nowych ekranów platformy i administratora.
- Dodano `config/i18n/critical_ui_keys.json` oraz bramę wydania kontrolującą About, Packages, System Integrity i Localization.
- Dodano administracyjny audyt pokrycia lokalizacji; brak krytycznej wartości lub angielska kopia w polskim katalogu nie może przejść jako poprawne tłumaczenie.

## Rozliczenie pakietów

- Każdy aktywny wiersz pliku wymagań jest klasyfikowany dokładnie raz.
- Nieprawidłowe wiersze i markery środowiskowe nie są już po cichu pomijane.
- Panel pokazuje równanie rozliczenia, źródłowy numer wiersza, wymaganie, wersję zainstalowaną i przyczynę statusu.
- Wariant starter zawiera gotową Bibliotekę klocków, sześć projektów oraz deklaratywny katalog przykładów.

## Administracja i integralność

- Dodano stronę administratora `System integrity and documentation`.
- Wprowadzono porównanie bieżących plików UI z `original_ui_manifest.json`.
- Celowe modyfikacje są oznaczane jako `APPROVED_CHANGE`, pliki identyczne jako `ORIGINAL`, a nieznane różnice jako `UNEXPECTED_CHANGE`.
- Dodano kontrolę bieżącego wydania względem `FILE_MANIFEST_SHA256.txt`.
- Dodano rejestr i walidację dokumentacji z klasyfikacją `CURRENT`, `INVALID`, `MISSING`, `OUTDATED`, `HISTORICAL` i `UNREGISTERED`.

## Raporty

- Dodano `Report Quality Preflight` z konkretną listą brakujących instrukcji.
- Preset evidence-based rozdziela fakty, interpretacje, ryzyka i rekomendacje.
- Dla klasteryzacji sprawdzane są wymagania dotyczące danych, preprocessingu, stabilności grup oraz miar Silhouette, Calinski-Harabasz i Davies-Bouldin.
- Wynik kontroli jakości trafia do metadanych i raportu HTML.

## Edytor grafu

- Dodano widoczny obszar chwytania klocka.
- Powiększono porty i obszary interakcji.
- Krawędzie wychodzą z rzeczywistych portów i są podświetlane dla zaznaczonego węzła.
- `Auto spread` wykorzystuje warstwy i deterministyczne porządkowanie ograniczające nakładanie oraz krzyżowanie połączeń.
- Ręczne położenia pozostają oddzielone od logiki `ProjectGraph`.

## Branding i dokumentacja

- Publiczną nazwą produktu jest `Ankieterm Block Platform 3.3.56`.
- Wersja 2.6.23 jest prezentowana wyłącznie jako informacja o bazowej powłoce.
- Usunięto aktywne odwołania do starego opisu aplikacji ankietowej.
- Przepisano dokument architektury, tutorial klasteryzacji, przewodniki klocków, specyfikację grafu, katalog portów i instrukcje projektów.
- Dodano maszynowy inwentarz systemu oraz manifest dokumentacji.


## Przykłady AI LIVE

- Dodano cztery projekty `AI LIVE` bez formularzy: segmentację klientów, audyt jakości danych, raport KPI i matching klienta.
- Projekty dziedziczą politykę `ai_required`; ich Report może używać zewnętrznego AI podczas `Run project`.
- Demonstracja jest blokowana do czasu skonfigurowania i przetestowania OpenAI/OpenAI-compatible albo Ollama w Project Overview.
- Wyłączono cichy lokalny fallback dla przykładów mających oceniać jakość AI.
- Wynik `100/100` jest jawnie opisany jako jakość szablonu raportu i reguł evidence-based, a nie jako ocena odpowiedzi modelu.
- Wszystkie 21 dodatkowych definicji AI dziedziczy politykę projektu zamiast przechowywać sprzeczne lokalne ustawienie providera.
