# Wygenerowany inwentarz systemu — 3.3.57

> Dokument jest generowany z kodu, modeli domenowych i konfiguracji layoutu. Służy do kontroli zgodności dokumentacji z implementacją jednego kanonicznego ProjectGraph oraz panelu System integrity and documentation.

- Aplikacja: **Ankieterm Block Platform**
- Wersja: **3.3.57**
- Data wydania: **2026-08-07**
- Autor oprogramowania: **Edward Szczypka**
- Kontakt: **edward@szczypka.guru**

## Menu główne

- `about` — About
- `block-library` — Block library
  - `blocks.data_sources` — Data sources
  - `blocks.data_models` — Data models and schemas
  - `blocks.column_mappings` — Column mappings
  - `blocks.value_mappings` — Value mappings
  - `blocks.transformations` — Data transformations
  - `blocks.filters` — Filters
  - `blocks.aggregations` — Aggregations
  - `blocks.joins` — Data joins
  - `blocks.form_schemas` — Form schemas
  - `blocks.form_rules` — Validation and logic rules
  - `blocks.form_publishers` — Form publishers
  - `blocks.response_collectors` — Response collectors
  - `blocks.result_stores` — Result stores
  - `blocks.assessments` — Preliminary assessments
  - `blocks.grouping` — Grouping configurations
  - `blocks.matching` — Matching configurations
  - `blocks.charts` — Chart templates
  - `blocks.reports` — Report templates
  - `blocks.exports` — Exports
- `projects` — Projects
  - `projects.workspace` — Project workspace
  - `projects.map` — Project map
- `tests` — Tests
  - `test-status` — Statuses
  - `test-events` — Events
  - `test-shared` — Shared Variables
  - `playground` — Playground
- `setup` — Configuration
  - `packages` — Packages / Setup
  - `settings-mml` — MML defaults (.env)
  - `system-integrity` — System integrity and documentation

## Kroki analizy

- `analysis_home` — Ankiety i odpowiedzi / ekran analizy
- `sources` — Sources
- `data_modeler` — Data Modeler
- `schema` — Schema mapping
- `value_mapping` — Value mapping
- `profiling` — Profiling
- `filters` — Filters
- `charts` — Charts
- `reports` — Reports
- `templates` — Report templates

## Typy pytań

- `text`
- `textarea`
- `number`
- `single_choice`
- `multiple_choice`
- `boolean`
- `date`
- `rating`

## Gotowe szablony pytań

- `text` — Short text question (`text`)
- `textarea` — Long text question (`textarea`)
- `number` — Number question (`number`)
- `single_choice` — Single-choice question (`single_choice`)
- `multiple_choice` — Multiple-choice question (`multiple_choice`)
- `boolean` — Yes / no question (`boolean`)
- `date` — Date question (`date`)
- `rating` — Rating 1–5 (`rating`)
- `nps` — NPS 0–10 (`rating`)
- `satisfaction` — Satisfaction 1–5 (`rating`)
- `age` — Respondent age (`number`)
- `email` — E-mail address (`text`)

## Typy źródeł

- `csv`
- `txt/tsv`
- `excel/xlsx/xls`
- `json/jsonl/ndjson`
- `parquet/pq`
- `sql/database`
- `survey`
- `modeled/materialized`

## Operatory filtrów

- `eq`
- `ne`
- `gt`
- `gte`
- `lt`
- `lte`
- `contains`
- `not_contains`
- `starts_with`
- `ends_with`
- `in`
- `not_in`
- `between`
- `not_between`
- `like`
- `not_like`
- `is_null`
- `not_null`

## Typy wykresów

- `bar`
- `horizontal_bar`
- `line`
- `area`
- `scatter`
- `histogram`
- `box`
- `pie`
- `heatmap`

## Style raportów

Liczba dostępnych stylów: **10**.

- `professional` — **Professional**: Balanced business report with a polished cover, metric cards and full analytical sections.
- `executive` — **Executive**: Strong board-ready visual hierarchy with dark navy, concise decision blocks and high-contrast metrics.
- `minimal` — **Minimal**: Quiet and restrained layout with flat surfaces, generous whitespace and reduced decoration.
- `academic` — **Academic / research**: Publication-oriented typography with serif headings, restrained colour and emphasis on methodology and limitations.
- `storytelling` — **Storytelling**: Editorial report with warm colours, narrative callouts and stronger emphasis on respondent voice and context.
- `operational` — **Operational dashboard**: Compact, high-information layout designed for recurring reviews, service levels and operational actions.
- `public` — **Public / accessible**: Accessible, plain-language style with larger text, visible contrast and clear explanations for non-technical audiences.
- `workshop` — **Workshop / action plan**: Facilitation-oriented layout with action blocks, prompts and highlighted decisions for group workshops.
- `technical` — **Technical / audit**: Data-contract and audit style with dense tables, monospace accents and explicit provenance information.
- `one_page` — **One-page brief**: Very compact decision brief that keeps the most important findings, evidence and actions close together.

## Przykładowe wzorce raportów

Liczba przykładowych wzorców: **19**.

- **Puls pracowników — raport zarządczy** — `HR / zarząd`, styl `executive`, profil `executive`
- **Ryzyko odejść i retencja — raport ostrzegawczy** — `HR / ryzyko`, styl `operational`, profil `risk`
- **Badanie pracowników — raport metodologiczny** — `Metodologia`, styl `academic`, profil `research`
- **Doświadczenie klienta — NPS i CSAT** — `CX / produkt`, styl `executive`, profil `product`
- **Reklamacje i odzyskiwanie klienta** — `CX / operacje`, styl `operational`, profil `risk`
- **Efektywność szkoleń — raport L&D** — `Rozwój / szkolenia`, styl `professional`, profil `learning`
- **Szkolenia — plan działań po badaniu** — `Rozwój / działania`, styl `workshop`, profil `learning`
- **Głos pracowników — raport narracyjny** — `HR / komunikacja`, styl `storytelling`, profil `communications`
- **Puls pracowników — jednostronicowy brief** — `HR / szybka decyzja`, styl `one_page`, profil `executive`
- **Doświadczenie klienta — raport dla szerokiego odbiorcy** — `CX / komunikacja publiczna`, styl `public`, profil `communications`
- **CX — minimalistyczne podsumowanie** — `CX / szybki odczyt`, styl `minimal`, profil `product`
- **Obsługa klienta — operacyjny przegląd kanałów i SLA** — `CX / operacje`, styl `operational`, profil `operations`
- **Warsztat po szkoleniu — plan usprawnień** — `Rozwój / warsztat`, styl `workshop`, profil `facilitator`
- **Ewaluacja szkolenia — raport badawczy** — `Rozwój / badanie`, styl `academic`, profil `research`
- **Klasteryzacja i segmentacja — raport analityczny** — `Analiza danych / klasteryzacja`, styl `technical`, profil `research`
- **Podobieństwo i dopasowanie — raport rankingowy** — `Analiza danych / dopasowanie`, styl `workshop`, profil `research`
- **Wyniki ankiety lub formularza — raport pełny** — `Formularze / ankiety`, styl `storytelling`, profil `research`
- **Uniwersalny jednostronicowy brief decyzyjny** — `Uniwersalny / decyzja`, styl `one_page`, profil `executive`
- **Uniwersalny audyt jakości danych** — `Uniwersalny`, styl `technical`, profil `data_steward`

## Formaty raportów

- HTML
- Markdown
- DOCX
- XLSX
- PDF
- ZIP bundle
- manifest.json

## Kanoniczne ścieżki zapisu

- `analysis_root` → `Projects/<projekt>/<analiza>/`
- `workflow` → `.workflow/`
- `studio` → `.workflow/studio/`
- `database` → `.workflow/studio/studio.sqlite3`
- `analytical_data` → `.workflow/studio/data/`
- `survey_exports` → `.workflow/studio/exports/`
- `filters` → `.workflow/filters/`
- `profiling` → `.workflow/profiling/`
- `charts` → `.workflow/charts/`
- `reports` → `.workflow/reports/`
- `llm_traces` → `.workflow/llm_traces/`
- `uploads` → `.workflow/uploads/`

## Źródło danych

Pełny inwentarz maszynowy: [`SYSTEM_INVENTORY_3.3.57.json`](SYSTEM_INVENTORY_3.3.57.json).
