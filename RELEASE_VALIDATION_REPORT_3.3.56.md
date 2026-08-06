# Zmiany specyficzne dla wydania 3.3.56

Wydanie dodaje spójny branding panelu About i raportów, pełnoszerokościowy
układ tytułu oraz opisu, sześć osobnych wierszy metadanych i powiększony
monogram. Do dokumentacji włączono 11 raportów ProjectGraph w formatach HTML
i PDF, wygenerowanych przez OpenAI z modelem `gpt-4.1-mini`. Dwa przebiegi
formularzowe użyły danych oznaczonych `is_test=true`, a tymczasowe odpowiedzi
zostały usunięte po zakończeniu. Autorem oprogramowania jest Edward Szczypka, kontakt:
edward@szczypka.guru. Widoczne daty są prezentowane bez technicznego separatora T.

# Raport walidacji Ankieterm Block Platform 3.3.56

**Autor oprogramowania i dokumentacji:** Edward Szczypka  
**Kontakt:** edward@szczypka.guru  
**Data wydania:** 2026-07-29

## Zakres

Walidacja obejmuje jeden kanoniczny `ProjectGraph`, Bibliotekę reusable klocków, typowane porty, zależnościowy runtime, formularze interaktywne, Data Source, Data Model, mapowania, transformacje, filtry, JOIN, Record Grouping, matching, Chart, raporty evidence-based, `SharedVar`, `AppState`, `EventBus`, `Status`, centralne i18n, panel administratora, dokumentację oraz cztery projekty **AI LIVE** wymagające rzeczywistego providera.

## Wyniki drzewa źródłowego

| Kontrola | Wynik |
|---|---:|
| Izolowane partie testów | **8/8 PASS** |
| Testy zaliczone | **548 PASS** |
| Testy pominięte | **3 SKIP** |
| Testy nieudane | **0 FAIL** |
| Bramy weryfikatora platformy | **56/56 PASS** |
| Bazowe reusable definitions | **46** |
| Dodatkowe definicje AI LIVE | **21** |
| Razem definicje w starterze | **67** |
| Bazowe projekty przykładowe | **6/6 READY** |
| Projekty AI LIVE | **4; CONFIGURATION REQUIRED bez providera** |
| Wszystkie projekty w starterze | **10** |
| Bogate raporty HTML bazowych przykładów | **6/6 utworzone** |
| Dokumenty wymagane i aktualne | **38/38** |
| Dokumenty invalid / missing / outdated | **0 / 0 / 0** |
| Audyt i18n UI | **PASS** |
| Statyczne klucze EN/PL | **2251/2251 obecnych; 0 brakujących** |
| Krytyczne tłumaczenia About/Packages/Admin | **166 kluczy × 2 locale = 332/332 PASS** |
| Rozliczenie każdej linii requirements | **PASS; 0 nieuwzględnionych** |

Trzy pominięte testy nie zostały potraktowane jako zaliczone. Dwa wymagają pełnej zależności Streamlit do interaktywnych testów przeglądarkowych, a jeden opcjonalnego OpenAI SDK.

## Uczciwa walidacja przykładów AI LIVE

Kontrola rozróżnia dwa niezależne pojęcia:

- `Report template quality = 100/100` — deterministyczny wynik kontroli sekcji, dowodów, kontrargumentów, ryzyk i pewności;
- jakość odpowiedzi OpenAI/Ollama — możliwa do oceny dopiero po rzeczywistym wywołaniu skonfigurowanego modelu.

Cztery projekty AI LIVE mają `ai_required`, wyłączony cichy fallback i aktywne runtime AI w klocku Report. Bez providera ekran Run jest zablokowany. Project Overview zawiera globalną konfigurację, zapis i rzeczywisty test odpowiedzi strukturalnej. Paczka nie zawiera API key.

Weryfikator potwierdził:

- 4/4 projekty oznaczone jako AI LIVE;
- 21/21 definicji dziedziczy politykę projektu;
- 4/4 Report ma runtime AI;
- 4/4 projekty są blokowane bez providera;
- 4/4 stają się gotowe konfiguracyjnie po wskazaniu providera;
- jakość szablonu nie jest prezentowana jako jakość modelu.

## Integralność oryginalnego UI

Panel administratora korzysta z `config/original_ui_manifest.json` oraz rejestru świadomie zatwierdzonych zmian. Ostatni audyt źródłowy wykazał zero `UNEXPECTED_CHANGE` i zero brakujących plików; wszystkie śledzone pliki są `ORIGINAL` albo `APPROVED_CHANGE`.

## Documentation validation

Rejestr `config/documentation_registry.json` kontroluje obecność, minimalną treść, bieżącą wersję, wymagane terminy architektoniczne i lokalne odwołania. Administrator widzi klasy `CURRENT`, `INVALID`, `MISSING`, `OUTDATED`, `HISTORICAL` i `UNREGISTERED`. Wszystkie 38 wymaganych dokumentów są aktualne.

## Nowe bramy 3.3.56

- panel **System integrity and documentation** wyłącznie w układzie administratora;
- audyt `original_ui_manifest` i zatwierdzonych zmian;
- audyt wydania względem `FILE_MANIFEST_SHA256.txt`;
- walidacja aktualności dokumentacji;
- `Report Quality Preflight`;
- wygodniejszy graf i `Auto spread`;
- pełne rozliczenie pakietów i pełna lokalizacja EN/PL;
- cztery projekty AI LIVE z jawnym providerem, testem i bez fałszywego fallbacku.

## Finalny ZIP

Finalny ZIP zawiera gotowy `BlockLibrary`, dziesięć projektów w `Projects_Graph` i deklaratywny katalog `examples`. Sekrety, odpowiedzi użytkowników, logi, cache i `.editor_workspaces` są wykluczone. Dokładna walidacja świeżo rozpakowanego finalnego ZIP-a jest dołączana do zewnętrznego pakietu dowodów, aby sam zapis wyników nie zmieniał ponownie kontrolowanego archiwum.
