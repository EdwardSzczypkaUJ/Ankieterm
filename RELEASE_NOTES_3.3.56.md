# Zmiany specyficzne dla wydania 3.3.56

Wydanie dodaje spójny branding panelu About i raportów, pełnoszerokościowy
układ tytułu oraz opisu, sześć osobnych wierszy metadanych i powiększony
monogram. Do dokumentacji włączono 11 raportów ProjectGraph w formatach HTML
i PDF, wygenerowanych przez OpenAI z modelem `gpt-4.1-mini`. Dwa przebiegi
formularzowe użyły danych oznaczonych `is_test=true`, a tymczasowe odpowiedzi
zostały usunięte po zakończeniu. Autorem oprogramowania jest Edward Szczypka, kontakt:
edward@szczypka.guru. Widoczne daty są prezentowane bez technicznego separatora T.

# Informacje o wydaniu Ankieterm Block Platform 3.3.56

**Autor:** Edward Szczypka  
**Kontakt:** edward@szczypka.guru

## Lokalizacja bez regresji

Panel About został przebudowany tak, aby każda stabilna fraza użytkowa była jawnie przekazywana przez `_tr()` w miejscu użycia. Wydanie nie polega na tym, że wrapper może kiedyś przetłumaczyć tekst ani na automatycznym tłumaczeniu wymagającym klucza API. `english.json` zawiera pełny katalog źródłowy, a nowe ekrany About, Packages i System Integrity mają wbudowane polskie wartości. Panel administratora ma zakładkę **Localization**, która pokazuje brakujące klucze, kopie angielskich tekstów i błędy jakości. Brak krytycznego tłumaczenia blokuje certyfikację wydania.

## Pełne rozliczenie pakietów

Panel Packages klasyfikuje każdy niekomentarzowy wiersz `requirements.txt` dokładnie raz jako `OK`, `MISSING`, `VERSION MISMATCH`, `UNKNOWN`, `NOT APPLICABLE` albo `INVALID REQUIREMENT`. Pokazuje równanie sumujące wszystkie klasy oraz tabelę dokładnie tych pakietów, które tworzą różnicę pomiędzy `Total` i `OK`. Dzięki temu wynik w rodzaju `22 total / 17 OK` zawsze wyjaśnia pozostałe pięć pozycji zamiast je ukrywać.

## Panel administratora

W układzie Admin dodano panel **System integrity and documentation**. Sprawdza on trzy odrębne rzeczy:

- zgodność bieżących plików UI z `original_ui_manifest`;
- zgodność plików instalacji z manifestem bieżącego wydania;
- kompletność i aktualność dokumentacji.

Plik zgodny bajt w bajt z bazą otrzymuje status ORIGINAL. Celowo zmodyfikowany plik zapisany w `config/original_ui_exceptions.json` otrzymuje APPROVED_CHANGE. Pozostałe różnice są UNEXPECTED_CHANGE i blokują pozytywny audyt. Dzięki temu administrator widzi, co nadal jest oryginalne, co zostało świadomie zmienione przez platformę i co mogło zostać nadpisane poza kontrolowanym wydaniem.


## Lokalna weryfikacja plików instalacji

Zakładka **Current release** pozwala teraz jawnie zweryfikować aktualny odcisk SHA-256 pliku lokalnego, np. `.env` zawierającego konfigurację dostawcy AI. Plik otrzymuje status `VERIFIED_LOCAL`; świadomie zmodyfikowany plik wydania może otrzymać `VERIFIED_LOCAL_OVERRIDE`. Po każdej zmianie zawartości status przechodzi na `VERIFICATION_STALE` i wymaga ponownego zatwierdzenia.

Rejestr `config/local_integrity_trust.json` przechowuje wyłącznie ścieżkę, odcisk, uzasadnienie i metadane audytu. Nie przechowuje treści `.env`, kluczy API ani innych sekretów. Administrator może zatwierdzenie cofnąć z poziomu tego samego panelu. Lokalna weryfikacja nie zmienia odrębnego wyniku `Original UI baseline`.

## Documentation validation

Rejestr `config/documentation_registry.json` definiuje wymagane dokumenty, minimalną treść, frazy architektoniczne, politykę wersji i katalog dokumentów historycznych. Panel pokazuje CURRENT, INVALID, MISSING, OUTDATED, HISTORICAL i UNREGISTERED. Historyczne materiały są widoczne, ale nie udają bieżącej instrukcji.

## Jakość raportu

Edytor Report ma `Report Quality Preflight`. Kontrola wskazuje konkretne sekcje bez instrukcji rozdzielających fakty, interpretacje, ryzyka i rekomendacje. Można uzupełnić wyłącznie braki albo zastosować cały preset evidence-based. Wynik preflight trafia do metadanych artefaktu i raportu HTML.

## Galeria przykładowych raportów PDF

Do dokumentacji wydania dodano [galerię wszystkich 19 przykładowych raportów PDF](docs/examples/sample_reports/README.md). Galeria obejmuje każdy wzorzec z `sample_report_catalog()`, używa danych syntetycznych i lokalnej deterministycznej narracji bez zewnętrznych wywołań AI. `catalog.json` zapisuje liczbę stron, rozmiar i sumę SHA-256 każdego pliku, a test wydania weryfikuje kompletność, czytelność oraz wszystkie linki dokumentacji.

## Graf projektu

Dodano wyraźny uchwyt przeciągania, większe porty, lepsze prowadzenie krawędzi i `Auto spread`. Automatyczny układ używa warstw i wielokrotnych przejść barycentrycznych, aby ograniczyć krzyżowanie połączeń. Ręczne położenia pozostają w osobnym pliku widoku i nie zmieniają graph_revision ani statusu STALE.

## Branding i dokumentacja

Usunięto bieżące odwołania do dawnej nazwy aplikacji ankietowej. Publiczna nazwa to Ankieterm Block Platform 3.3.56, a 2.6.23 jest wyłącznie wersją bazowej powłoki. Dodano nową dokumentację architektury, aktualny tutorial, instrukcję admina oraz raport walidacji.

## AI LIVE project correction

- AI example projects inherit `ai_required` from the project policy.
- The Report block may call external AI during runtime.
- Silent deterministic fallback is rejected in AI LIVE projects.
- Project Overview contains provider setup and a real structured-response test.
- `Run project` is disabled until an external provider is configured.
- `MML_PROVIDER=auto` activates OpenAI automatically when a key is present.
- Report-template quality and live model quality are shown as separate concepts.
