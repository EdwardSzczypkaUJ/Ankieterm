# Ankieterm Block Platform 3.3.57

**Autor oprogramowania i dokumentacji:** Edward Szczypka<br>
**Kontakt:** edward@szczypka.guru<br>
**Bazowa powłoka aplikacji:** Ankieterm 2.6.23

Ankieterm Block Platform jest generycznym środowiskiem no-code / low-code do budowania procesów danych, formularzy, analiz i AI z niezależnych, wersjonowanych klocków. Jedynym modelem projektu jest `ProjectGraph`: skierowany graf instancji definicji z typowanymi wejściami i wyjściami. Ankieta, klasteryzacja, matching klientów, wzbogacanie CRM, dashboard i raport HTML nie są odrębnymi typami projektów - są różnymi grafami zbudowanymi z tej samej Biblioteki klocków.

## Najważniejsze możliwości

- Biblioteka reusable definitions: Data Source, Data Model, mapowania, transformacje, filtry, agregacje, Data Join, formularze, grouping, matching, Chart, Report i eksporty.
- Cykl życia `DRAFT`, `PUBLISHED`, `ARCHIVED`, tryby `PINNED` i `LATEST` oraz propagacja `STALE`.
- Graficzny edytor DAG, drzewo projektu, tabela kroków i formularzowy edytor połączeń korzystające z jednego stanu projektu.
- Dependency-aware runtime z planem topologicznym, automatycznymi prerekwizytami, `WAITING_FOR_INPUT`, wznowieniem i ponawianiem błędów.
- Artefakty z fingerprintem, lineage, wersją, statystykami wejścia/wyjścia i miejscami użycia.
- Opcjonalna pomoc AI w schemacie `Generate -> Review -> Apply -> Save`, z jawnym oznaczeniem rzeczywistego użycia AI lub lokalnego fallbacku.
- Interaktywne wykresy Plotly oraz bogate raporty HTML z `Report Quality Preflight`, który rozdziela fakty, interpretacje, ryzyka i rekomendacje.
- Centralne i18n, Status, EventBus, AppState, SharedVar, debug i role-specific layouts.
- Panel administracyjny **System integrity and documentation**, który porównuje pliki UI z `original_ui_manifest`, sprawdza integralność bieżącego wydania i wykonuje **Documentation validation**.
- Panel **Localization**, który sprawdza `_tr()`, katalog źródłowy EN, pokrycie PL i krytyczne tłumaczenia About/Packages/Admin.
- Panel **Packages** z pełnym równaniem rozliczenia każdej pozycji `requirements.txt`, bez znikających pakietów pomiędzy `Total` i `OK`.
- Starter zawierający 46 bazowych i 21 dodatkowych definicji AI LIVE w `BlockLibrary`, sześć bazowych oraz cztery AI LIVE projekty w `Projects_Graph`, a także katalog `examples`.
- Cztery projekty **AI LIVE** nie udają jakości zewnętrznego modelu: wymagają skonfigurowanego OpenAI/OpenAI-compatible albo Ollama, udostępniają konfigurację i test providera w Project Overview oraz blokują demonstrację zamiast cicho przechodzić na lokalny fallback.

## Przykładowy projekt klasteryzacji

```text
Data Source
-> Data Model
-> Column Mapping
-> Data Transformation
-> Record Grouping
├-> Chart
└-> Report

Record Grouping.grouped_dataset -> Report.datasets
Record Grouping.model           -> Report.models
Chart.chart                     -> Report.charts
```

## Instalacja

```bash
python -m venv .venv
. .venv/bin/activate                # Ubuntu / Linux / macOS
# .\.venv\Scripts\Activate.ps1    # Windows PowerShell
python -m pip install -r requirements.txt
cp .env.example .env                # Windows: Copy-Item .env.example .env
streamlit run app.py
```

Aplikacja jest dostępna domyślnie pod `http://localhost:8501`.

## Dokumentacja startowa

- `README_DOSTAWA_3.3.57.md` - mapa wydania.
- `INSTALLATION_3.3.57.md` - instalacja Windows i Ubuntu.
- `SYSTEM_REQUIREMENTS_3.3.57.md` - zależności systemowe dla runtime i budowania dokumentacji.
- `ANKIETERM_BLOCK_PLATFORM_V3.pdf` - architektura całej platformy.
- `ANKIETERM_3.3.57_TUTORIAL_RAPORT_KLASTERYZACJI_KROK_PO_KROKU.pdf` - pełny tutorial.
- `ADMIN_INTEGRITY_AND_DOCUMENTATION_VALIDATION_3.3.57.md` - kontrola oryginalności, integralności i dokumentacji.
- `REPORT_QUALITY_AND_GRAPH_USABILITY_3.3.57.md` - jakość raportów i wygodniejszy graf.
- `AI_LIVE_EXAMPLES_3.3.57.md` - konfiguracja i uczciwa ocena przykładów wymagających prawdziwego AI.
- [Galeria 19 przykładowych raportów PDF](docs/examples/sample_reports/README.md) - komplet wzorców raportowych, stabilne linki, liczba stron i sumy SHA-256.

## Weryfikacja

```bash
python scripts/audit_system_integrity.py
python scripts/validate_documentation.py
python scripts/run_block_platform_v3_tests.py --core-only
python scripts/verify_block_platform_v3.py
```

System integrity rozróżnia pliki byte-identical z oryginalnego UI, zaakceptowane modyfikacje platformy, zmiany nieoczekiwane i braki. Documentation validation pokazuje dokumenty bieżące, nieaktualne, historyczne, niezgodne i brakujące. Dzięki temu administrator nie musi zgadywać, czy instalacja nadal odpowiada certyfikowanemu wydaniu.

## Local file integrity verification

The administrator integrity panel distinguishes immutable release files from local configuration. A file such as `.env` is initially reported as untracked and can be explicitly verified by pinning its current SHA-256 fingerprint. Only the path, fingerprint, reason and audit metadata are stored; API keys and file contents are never copied into the verification registry. Any later change produces `VERIFICATION_STALE` until the administrator reviews the file again. See `LOCAL_FILE_INTEGRITY_VERIFICATION_3.3.57.md`.

## Raporty ProjectGraph z OpenAI - stabilna galeria wydania 3.3.56

- [11 raportów HTML/PDF](docs/examples/projectgraph_ai_reports_3.3.56/README.md)
- Autor: Edward Szczypka
- Kontakt: edward@szczypka.guru
