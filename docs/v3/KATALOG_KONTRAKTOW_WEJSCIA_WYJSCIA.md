# Katalog kontraktów wejścia/wyjścia - Ankieterm Block Platform 3.3.57

Katalog został wygenerowany z deklaratywnych definicji znajdujących się w `examples/block_platform/catalog/definitions`.

**Liczba reusable definitions:** 46<br>
**Autor oprogramowania i dokumentacji:** Edward Szczypka<br>
**Kontakt:** edward@szczypka.guru

## Zasady kontraktów

- Input i output są typowanymi portami artefaktów.
- `required=true` oznacza wejście wymagane przez preflight.
- `multiple=true` pozwala podłączyć kilka krawędzi.
- Zgodność portów i cykle są sprawdzane przed zapisem oraz przed uruchomieniem.
- Konfiguracja domyślna jest edytowana w natywnym edytorze; JSON jest narzędziem eksperckim.

## Indeks definicji

| ID | Nazwa | Typ | Kategoria | Wejścia | Wyjścia | Ready |
|---|---|---|---|---:|---:|:---:|
| `def_aggregation` | Liczba odpowiedzi i średnia ocena według działu | `aggregation` | `aggregations` | 1 | 1 | tak |
| `def_chart` | Liczba odpowiedzi według działu | `chart` | `charts` | 1 | 1 | tak |
| `def_chart_client_matching_welcome_v2` | Ranking dopasowanych rekordów — klient | `chart` | `charts` | 1 | 1 | tak |
| `def_chart_groups` | Liczebność grup KMeans | `chart` | `charts` | 1 | 1 | tak |
| `def_chart_pycaret` | Liczebność grup PyCaret | `chart` | `charts` | 1 | 1 | tak |
| `def_column_mapping` | Odpowiedzi szkoleniowe: satisfaction → score | `column_mapping` | `column_mappings` | 1 | 1 | tak |
| `def_column_mapping_clustering` | Standaryzacja pól klasteryzacji | `column_mapping` | `column_mappings` | 1 | 1 | tak |
| `def_data_model` | Model danych respondentów demonstracyjnych | `data_model` | `data_models` | 1 | 2 | tak |
| `def_data_model_client_matching_v2` | Model danych dopasowania klienta V2 | `data_model` | `data_models` | 1 | 2 | tak |
| `def_data_model_clustering` | Model cech klasteryzacji V2 | `data_model` | `data_models` | 1 | 2 | tak |
| `def_data_source_client_matching_v2` | Uczestnicy V2 z identyfikatorem — 229 rekordów | `data_source` | `data_sources` | 0 | 1 | tak |
| `def_data_source_crm` | CRM demonstracyjny — 12 klientów | `data_source` | `data_sources` | 0 | 1 | tak |
| `def_data_source_csv` | Respondenci demonstracyjni — 480 rekordów | `data_source` | `data_sources` | 0 | 1 | tak |
| `def_data_source_v1` | DANE_PRZYKŁADOWE_V1 — 140 rekordów | `data_source` | `data_sources` | 0 | 1 | tak |
| `def_data_source_v2` | DANE_PRZYKŁADOWE_V2 — 229 rekordów | `data_source` | `data_sources` | 0 | 1 | tak |
| `def_export` | Eksport odpowiedzi z oceną 3+ do CSV | `export` | `exports` | 1 | 1 | tak |
| `def_filter` | Ocena szkolenia co najmniej 3 | `filter` | `filters` | 1 | 1 | tak |
| `def_filter_active_customers` | Tylko aktywni klienci CRM | `filter` | `filters` | 1 | 1 | tak |
| `def_form_publisher` | Publikacja badania uczestników szkolenia | `form_publisher` | `form_publishers` | 2 | 2 | tak |
| `def_form_publisher_client_profile_no_consent` | Publikacja formularza profilu klienta | `form_publisher` | `form_publishers` | 2 | 2 | tak |
| `def_form_rules` | Walidacja oceny szkolenia 1–5 | `form_rules` | `form_rules` | 1 | 1 | tak |
| `def_form_rules_client_profile_no_consent` | Walidacja profilu klienta | `form_rules` | `form_rules` | 1 | 1 | tak |
| `def_form_schema` | Badanie i wstępna ocena pracy uczestnika | `form_schema` | `form_schemas` | 1 | 1 | tak |
| `def_form_schema_client_profile_no_consent` | Profil klienta do dopasowania — bez pola zgody | `form_schema` | `form_schemas` | 1 | 1 | tak |
| `def_grouping` | KMeans — 5 grup respondentów | `grouping` | `grouping` | 2 | 3 | tak |
| `def_grouping_crm` | Segmentacja odpowiedzi połączonych z CRM | `grouping` | `grouping` | 2 | 3 | tak |
| `def_grouping_pycaret` | PyCaret / KMeans fallback — 4 grupy | `grouping` | `grouping` | 2 | 3 | tak |
| `def_join` | LEFT JOIN odpowiedzi szkoleniowe + CRM | `join` | `joins` | 1 | 1 | tak |
| `def_matching` | Dopasowanie mixed w obrębie grup | `matching` | `matching` | 2 | 1 | tak |
| `def_matching_client_manual_welcome_v2` | Dopasowanie podanego klienta — wybór wartości | `matching` | `matching` | 1 | 1 | tak |
| `def_matching_client_welcome_v2` | Dopasowanie klienta do uczestników z CSV V2 | `matching` | `matching` | 2 | 1 | tak |
| `def_preliminary_assessment` | Wstępna ocena pracy uczestnika | `preliminary_assessment` | `assessments` | 1 | 3 | tak |
| `def_report` | Raport uczestników szkolenia | `report` | `reports` | 5 | 1 | tak |
| `def_report_client_manual_welcome_v2` | Raport podanego klienta — wybór wartości | `report` | `reports` | 5 | 1 | tak |
| `def_report_client_matching_welcome_v2` | Raport dopasowania klienta — CSV bez zgody | `report` | `reports` | 5 | 1 | tak |
| `def_report_clustering` | Raport klasteryzacji i podobieństwa | `report` | `reports` | 5 | 1 | tak |
| `def_report_crm` | Raport odpowiedzi połączonych z CRM | `report` | `reports` | 5 | 1 | tak |
| `def_report_pycaret` | Raport demonstracyjny PyCaret | `report` | `reports` | 5 | 1 | tak |
| `def_response_adapter` | Odpowiedzi szkoleniowe → dataset | `response_adapter` | `result_stores` | 1 | 1 | tak |
| `def_response_adapter_client_profile` | Profil klienta → dataset zapytań | `response_adapter` | `result_stores` | 1 | 1 | tak |
| `def_response_collector` | Kolektor odpowiedzi na żywo — szkolenie | `response_collector` | `response_collectors` | 1 | 2 | tak |
| `def_response_collector_client_profile_demo` | Bieżący profil klienta — formularz na żywo | `response_collector` | `response_collectors` | 1 | 2 | tak |
| `def_result_store` | Materializacja przetworzonego datasetu odpowiedzi | `result_store` | `result_stores` | 1 | 1 | tak |
| `def_transform` | Uzupełnienie braków w ulubionym miejscu | `transform` | `transformations` | 1 | 1 | tak |
| `def_value_mapping` | Rekomendacja szkolenia: Tak/Nie → YES/NO | `value_mapping` | `value_mappings` | 1 | 1 | tak |
| `def_value_mapping_client_matching_v2` | Braki odpowiedzi → jawna kategoria | `value_mapping` | `value_mappings` | 1 | 1 | tak |

## Liczba odpowiedzi i średnia ocena według działu (`def_aggregation`)

Gotowa agregacja odpowiedzi szkoleniowych po kolumnie department.

- Typ: `aggregation`
- Kategoria: `aggregations`
- Implementacja: `aggregation`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_aggregation.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `dataset` | `dataset` |

### Główne parametry

`aggregations`, `count_name`, `group_by`, `output_aliases`

## Liczba odpowiedzi według działu (`def_chart`)

Gotowy wykres słupkowy odpowiedzi szkoleniowych według department. Definicja generuje wielowykresowy, kolorowy panel HTML.

- Typ: `chart`
- Kategoria: `charts`
- Implementacja: `chart`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_chart.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | `grouped_dataset`, `grouping_result`, `matching_result` |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `chart` | `chart` |

### Główne parametry

`ai_goal`, `auto_recommend`, `dashboard_columns`, `dashboard_title`, `maximum_chart_count`, `minimum_chart_count`, `spec`, `specs`, `visual_style`

## Ranking dopasowanych rekordów — klient (`def_chart_client_matching_welcome_v2`)

Poziomy wykres Top 10 wyników final_score dla bieżącego klienta. Definicja generuje wielowykresowy, kolorowy panel HTML.

- Typ: `chart`
- Kategoria: `charts`
- Implementacja: `chart`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_chart_client_matching_welcome_v2.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | `matching_result` |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `chart` | `chart` |

### Główne parametry

`ai_goal`, `auto_recommend`, `dashboard_columns`, `dashboard_title`, `maximum_chart_count`, `minimum_chart_count`, `spec`, `specs`, `visual_style`

## Liczebność grup KMeans (`def_chart_groups`)

Gotowy wykres słupkowy liczebności rekordów według _group_id. Definicja generuje wielowykresowy, kolorowy panel HTML.

- Typ: `chart`
- Kategoria: `charts`
- Implementacja: `chart`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_chart_groups.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | `grouped_dataset`, `grouping_result`, `matching_result` |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `chart` | `chart` |

### Główne parametry

`ai_goal`, `auto_recommend`, `dashboard_columns`, `dashboard_title`, `maximum_chart_count`, `minimum_chart_count`, `spec`, `specs`, `visual_style`

## Liczebność grup PyCaret (`def_chart_pycaret`)

Gotowy wykres grup z projektu demonstracyjnego PyCaret. Definicja generuje wielowykresowy, kolorowy panel HTML.

- Typ: `chart`
- Kategoria: `charts`
- Implementacja: `chart`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_chart_pycaret.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | `grouped_dataset`, `grouping_result`, `matching_result` |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `chart` | `chart` |

### Główne parametry

`ai_goal`, `auto_recommend`, `dashboard_columns`, `dashboard_title`, `maximum_chart_count`, `minimum_chart_count`, `spec`, `specs`, `visual_style`

## Odpowiedzi szkoleniowe: satisfaction → score (`def_column_mapping`)

Gotowe mapowanie nazwy kolumny oceny formularza na neutralne pole score.

- Typ: `column_mapping`
- Kategoria: `column_mappings`
- Implementacja: `column_mapping`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_column_mapping.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `dataset` | `dataset` |

### Główne parametry

`mapping`, `strict`

## Standaryzacja pól klasteryzacji (`def_column_mapping_clustering`)

Gotowe mapowanie age → age_band oraz edu_level → education_level.

- Typ: `column_mapping`
- Kategoria: `column_mappings`
- Implementacja: `column_mapping`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_column_mapping_clustering.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `dataset` | `dataset` |

### Główne parametry

`mapping`, `strict`

## Model danych respondentów demonstracyjnych (`def_data_model`)

Gotowy model 13 pól respondentów, z rolami identyfikatora, cech, statusu aktywności i zgody.

- Typ: `data_model`
- Kategoria: `data_models`
- Implementacja: `data_model`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_data_model.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `dataset` | `dataset` |
| `schema` | `data_schema` |

### Główne parametry

`nullable`, `roles`, `strict`, `types`

## Model danych dopasowania klienta V2 (`def_data_model_client_matching_v2`)

Typy i role dla anonimowych cech uczestników. participant_id jest identyfikatorem, gender domyślnie nie uczestniczy w rankingu.

- Typ: `data_model`
- Kategoria: `data_models`
- Implementacja: `data_model`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_data_model_client_matching_v2.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `dataset` | `dataset` |
| `schema` | `data_schema` |

### Główne parametry

`nullable`, `roles`, `strict`, `types`

## Model cech klasteryzacji V2 (`def_data_model_clustering`)

Gotowy model pięciu cech kategorycznych używanych przez projekt klasteryzacji.

- Typ: `data_model`
- Kategoria: `data_models`
- Implementacja: `data_model`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_data_model_clustering.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `dataset` | `dataset` |
| `schema` | `data_schema` |

### Główne parametry

`nullable`, `roles`, `strict`, `types`

## Uczestnicy V2 z identyfikatorem — 229 rekordów (`def_data_source_client_matching_v2`)

Rzeczywisty zestaw welcome_survey_simple_v2 z dodanym technicznym participant_id; bez e-maila i bez zgody kontaktowej.

- Typ: `data_source`
- Kategoria: `data_sources`
- Implementacja: `data_source`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_data_source_client_matching_v2.json`

### Inputy

Brak wymaganych portów wejściowych.

### Outputy

| Port | Typ artefaktu |
|---|---|
| `dataset` | `dataset` |

### Główne parametry

`column_types`, `content_sha256`, `decimal`, `detected_schema`, `encoding`, `format`, `header`, `lines`, `managed_upload`, `name`, `original_filename`, `path`, `quotechar`, `records`, `separator`, `sheet_name`, `source_mode`, `url`

## CRM demonstracyjny — 12 klientów (`def_data_source_crm`)

Gotowe źródło CRM z segmentem, wartością klienta, opiekunem i statusem aktywności.

- Typ: `data_source`
- Kategoria: `data_sources`
- Implementacja: `data_source`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_data_source_crm.json`

### Inputy

Brak wymaganych portów wejściowych.

### Outputy

| Port | Typ artefaktu |
|---|---|
| `dataset` | `dataset` |

### Główne parametry

`column_types`, `content_sha256`, `decimal`, `detected_schema`, `encoding`, `format`, `header`, `lines`, `managed_upload`, `name`, `original_filename`, `path`, `quotechar`, `records`, `separator`, `sheet_name`, `source_mode`, `url`

## Respondenci demonstracyjni — 480 rekordów (`def_data_source_csv`)

Gotowe źródło respondentów z identyfikatorami, segmentami, zgodami i cechami do publikacji formularza.

- Typ: `data_source`
- Kategoria: `data_sources`
- Implementacja: `data_source`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_data_source_csv.json`

### Inputy

Brak wymaganych portów wejściowych.

### Outputy

| Port | Typ artefaktu |
|---|---|
| `dataset` | `dataset` |

### Główne parametry

`column_types`, `content_sha256`, `decimal`, `detected_schema`, `encoding`, `format`, `header`, `lines`, `managed_upload`, `name`, `original_filename`, `path`, `quotechar`, `records`, `separator`, `sheet_name`, `source_mode`, `url`

## DANE_PRZYKŁADOWE_V1 — 140 rekordów (`def_data_source_v1`)

Pierwszy rzeczywisty zestaw przykładowy użytkownika: wiek, wykształcenie, ulubione zwierzęta, miejsce i płeć.

- Typ: `data_source`
- Kategoria: `data_sources`
- Implementacja: `data_source`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_data_source_v1.json`

### Inputy

Brak wymaganych portów wejściowych.

### Outputy

| Port | Typ artefaktu |
|---|---|
| `dataset` | `dataset` |

### Główne parametry

`column_types`, `content_sha256`, `decimal`, `detected_schema`, `encoding`, `format`, `header`, `lines`, `managed_upload`, `name`, `original_filename`, `path`, `quotechar`, `records`, `separator`, `sheet_name`, `source_mode`, `url`

## DANE_PRZYKŁADOWE_V2 — 229 rekordów (`def_data_source_v2`)

Drugi rzeczywisty zestaw przykładowy użytkownika do klasteryzacji i wyszukiwania podobieństwa.

- Typ: `data_source`
- Kategoria: `data_sources`
- Implementacja: `data_source`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_data_source_v2.json`

### Inputy

Brak wymaganych portów wejściowych.

### Outputy

| Port | Typ artefaktu |
|---|---|
| `dataset` | `dataset` |

### Główne parametry

`column_types`, `content_sha256`, `decimal`, `detected_schema`, `encoding`, `format`, `header`, `lines`, `managed_upload`, `name`, `original_filename`, `path`, `quotechar`, `records`, `separator`, `sheet_name`, `source_mode`, `url`

## Eksport odpowiedzi z oceną 3+ do CSV (`def_export`)

Gotowa konfiguracja eksportu filtrowanego datasetu odpowiedzi.

- Typ: `export`
- Kategoria: `exports`
- Implementacja: `export`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_export.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `artifact` | `*` | tak | nie | `dataset`, `report`, `chart`, `text`, `configuration` |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `file` | `file` |

### Główne parametry

`file_name`, `format`, `include_index`

## Ocena szkolenia co najmniej 3 (`def_filter`)

Gotowy filtr Condition Tree / SQL / NL wybierający odpowiedzi z score ≥ 3.

- Typ: `filter`
- Kategoria: `filters`
- Implementacja: `filter`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_filter.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `dataset` | `dataset` |

### Główne parametry

`condition_tree`, `natural_language`, `sql`

## Tylko aktywni klienci CRM (`def_filter_active_customers`)

Gotowy filtr Condition Tree / SQL / NL wybierający active_customer = TRUE.

- Typ: `filter`
- Kategoria: `filters`
- Implementacja: `filter`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_filter_active_customers.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `dataset` | `dataset` |

### Główne parametry

`condition_tree`, `natural_language`, `sql`

## Publikacja badania uczestników szkolenia (`def_form_publisher`)

Gotowy publikator formularza z opcjonalnymi tokenami i pojedynczą odpowiedzią.

- Typ: `form_publisher`
- Kategoria: `form_publishers`
- Implementacja: `form_publisher`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_form_publisher.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `form` | `validated_form_definition` | tak | nie | - |
| `recipients` | `dataset` | nie | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `publication` | `form_publication` |
| `form_html` | `file` |

### Główne parametry

`allow_anonymous`, `base_url`, `expires_after_days`, `single_response`, `success_message`, `token_mode`

## Publikacja formularza profilu klienta (`def_form_publisher_client_profile_no_consent`)

Anonimowa publikacja jednorazowego formularza profilu. Nie zbiera e-maila ani zgody na kontakt.

- Typ: `form_publisher`
- Kategoria: `form_publishers`
- Implementacja: `form_publisher`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_form_publisher_client_profile_no_consent.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `form` | `validated_form_definition` | tak | nie | - |
| `recipients` | `dataset` | nie | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `publication` | `form_publication` |
| `form_html` | `file` |

### Główne parametry

`allow_anonymous`, `base_url`, `expires_after_days`, `single_response`, `success_message`, `token_mode`

## Walidacja oceny szkolenia 1–5 (`def_form_rules`)

Gotowe reguły minimalnej i maksymalnej oceny formularza.

- Typ: `form_rules`
- Kategoria: `form_rules`
- Implementacja: `form_rules`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_form_rules.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `form_schema` | `form_schema` | tak | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `validated_form` | `validated_form_definition` |

### Główne parametry

`metadata`, `rules`

## Walidacja profilu klienta (`def_form_rules_client_profile_no_consent`)

Wymaga czterech cech dopasowania i nie dodaje pola zgody, ponieważ projekt nie wysyła wiadomości.

- Typ: `form_rules`
- Kategoria: `form_rules`
- Implementacja: `form_rules`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_form_rules_client_profile_no_consent.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `form_schema` | `form_schema` | tak | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `validated_form` | `validated_form_definition` |

### Główne parametry

`metadata`, `rules`

## Badanie i wstępna ocena pracy uczestnika (`def_form_schema`)

Gotowy formularz szkoleniowy z oceną szkolenia oraz polami dowodowymi do automatycznej oceny wstępnej pracy.

- Typ: `form_schema`
- Kategoria: `form_schemas`
- Implementacja: `form_schema`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_form_schema.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `source_schema` | `data_schema` | nie | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `form_schema` | `form_schema` |

### Główne parametry

`ai_goal`, `form_schema`

## Profil klienta do dopasowania — bez pola zgody (`def_form_schema_client_profile_no_consent`)

Krótki formularz, w którym klient wybiera cechy obecne w przekazanym CSV. Nie zbiera danych kontaktowych ani zgody marketingowej.

- Typ: `form_schema`
- Kategoria: `form_schemas`
- Implementacja: `form_schema`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_form_schema_client_profile_no_consent.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `source_schema` | `data_schema` | nie | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `form_schema` | `form_schema` |

### Główne parametry

`ai_goal`, `form_schema`

## KMeans — 5 grup respondentów (`def_grouping`)

Gotowa konfiguracja KMeans dla pięciu cech po standaryzacji kolumn. Parametry algorytmu, odległości, preprocessingu i jakości są edytowane w Record Grouping Studio.

- Typ: `grouping`
- Kategoria: `grouping`
- Implementacja: `grouping`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_grouping.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | - |
| `model` | `model` | nie | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `grouped_dataset` | `grouped_dataset` |
| `model` | `model` |
| `statistics` | `statistics` |

### Główne parametry

`algorithm`, `auto_select_clusters`, `batch_size`, `birch_branching_factor`, `birch_threshold`, `categorical_encoding`, `categorical_missing_strategy`, `categorical_missing_value`, `distance_metric`, `eps`, `evaluation_distance_metric`, `evaluation_metrics`, `exclude_columns`, `fallback_to_kmeans`, `feature_columns`, `group_column`, `initialization`, `linkage`, `max_clusters`, `max_iter`, `min_clusters`, `min_samples`, `minkowski_p`, `n_clusters`, `n_init`, `numeric_missing_strategy`, `pycaret_estimator`, `scale`, `scaling_method`, `seed`, `selection_metric`, `tolerance`

## Segmentacja odpowiedzi połączonych z CRM (`def_grouping_crm`)

Gotowa konfiguracja trzech grup na score, customer_value, department i crm_segment. Parametry algorytmu, odległości, preprocessingu i jakości są edytowane w Record Grouping Studio.

- Typ: `grouping`
- Kategoria: `grouping`
- Implementacja: `grouping`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_grouping_crm.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | - |
| `model` | `model` | nie | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `grouped_dataset` | `grouped_dataset` |
| `model` | `model` |
| `statistics` | `statistics` |

### Główne parametry

`algorithm`, `auto_select_clusters`, `batch_size`, `birch_branching_factor`, `birch_threshold`, `categorical_encoding`, `categorical_missing_strategy`, `categorical_missing_value`, `distance_metric`, `eps`, `evaluation_distance_metric`, `evaluation_metrics`, `exclude_columns`, `fallback_to_kmeans`, `feature_columns`, `group_column`, `initialization`, `linkage`, `max_clusters`, `max_iter`, `min_clusters`, `min_samples`, `minkowski_p`, `n_clusters`, `n_init`, `numeric_missing_strategy`, `pycaret_estimator`, `scale`, `scaling_method`, `seed`, `selection_metric`, `tolerance`

## PyCaret / KMeans fallback — 4 grupy (`def_grouping_pycaret`)

Gotowa konfiguracja demonstracyjna PyCaret z jawnym fallbackiem do KMeans. Parametry algorytmu, odległości, preprocessingu i jakości są edytowane w Record Grouping Studio.

- Typ: `grouping`
- Kategoria: `grouping`
- Implementacja: `grouping`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_grouping_pycaret.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | - |
| `model` | `model` | nie | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `grouped_dataset` | `grouped_dataset` |
| `model` | `model` |
| `statistics` | `statistics` |

### Główne parametry

`algorithm`, `auto_select_clusters`, `batch_size`, `birch_branching_factor`, `birch_threshold`, `categorical_encoding`, `categorical_missing_strategy`, `categorical_missing_value`, `distance_metric`, `eps`, `evaluation_distance_metric`, `evaluation_metrics`, `exclude_columns`, `fallback_to_kmeans`, `feature_columns`, `group_column`, `initialization`, `linkage`, `max_clusters`, `max_iter`, `min_clusters`, `min_samples`, `minkowski_p`, `n_clusters`, `n_init`, `numeric_missing_strategy`, `pycaret_estimator`, `scale`, `scaling_method`, `seed`, `selection_metric`, `tolerance`

## LEFT JOIN odpowiedzi szkoleniowe + CRM (`def_join`)

Gotowe połączenie publicznego datasetu odpowiedzi z CRM po respondent_id.

- Typ: `join`
- Kategoria: `joins`
- Implementacja: `join`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_join.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `datasets` | `dataset` | tak | tak | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `dataset` | `dataset` |

### Główne parametry

`join_steps`, `left_dataset`

## Dopasowanie mixed w obrębie grup (`def_matching`)

Gotowe wyszukiwanie podobnych i uzupełniających się rekordów w tej samej grupie.

- Typ: `matching`
- Kategoria: `matching`
- Implementacja: `matching`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_matching.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | `grouped_dataset`, `grouping_result` |
| `queries` | `dataset` | nie | nie | `grouped_dataset`, `grouping_result` |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `matching` | `matching_result` |

### Główne parametry

`anchor_features`, `carry_columns`, `complementary_features`, `exclude_self`, `feature_columns`, `group_column`, `id_column`, `manual_profile`, `manual_profile_id`, `manual_profile_name`, `max_queries`, `max_records`, `minimum_score`, `mixed_similarity_weight`, `name_column`, `query_id_column`, `query_mode`, `query_name_column`, `same_group_only`, `selected_record_value`, `similar_features`, `strategy`, `top_n_per_record`

## Dopasowanie podanego klienta — wybór wartości (`def_matching_client_manual_welcome_v2`)

Klient lub operator wybiera wartości bezpośrednio w dedykowanym edytorze Matching; system zwraca podobne anonimowe rekordy z CSV V2.

- Typ: `matching`
- Kategoria: `matching`
- Implementacja: `matching`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_matching_client_manual_welcome_v2.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | `grouped_dataset`, `grouping_result` |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `matching` | `matching_result` |

### Główne parametry

`anchor_features`, `carry_columns`, `complementary_features`, `exclude_self`, `feature_columns`, `group_column`, `id_column`, `manual_profile`, `manual_profile_id`, `manual_profile_name`, `max_queries`, `max_records`, `minimum_score`, `mixed_similarity_weight`, `name_column`, `query_id_column`, `query_mode`, `query_name_column`, `same_group_only`, `selected_record_value`, `similar_features`, `strategy`, `top_n_per_record`

## Dopasowanie klienta do uczestników z CSV V2 (`def_matching_client_welcome_v2`)

Porównuje profil wybrany przez klienta z 229 anonimowymi rekordami. Nie wymaga kolumny zgody i nie wykonuje kontaktu.

- Typ: `matching`
- Kategoria: `matching`
- Implementacja: `matching`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_matching_client_welcome_v2.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | `grouped_dataset`, `grouping_result` |
| `queries` | `dataset` | tak | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `matching` | `matching_result` |

### Główne parametry

`anchor_features`, `carry_columns`, `complementary_features`, `exclude_self`, `feature_columns`, `group_column`, `id_column`, `manual_profile`, `manual_profile_id`, `manual_profile_name`, `max_queries`, `max_records`, `minimum_score`, `mixed_similarity_weight`, `name_column`, `query_id_column`, `query_mode`, `query_name_column`, `same_group_only`, `selected_record_value`, `similar_features`, `strategy`, `top_n_per_record`

## Wstępna ocena pracy uczestnika (`def_preliminary_assessment`)

Deterministyczna ocena wstępna według jawnej rubryki. Pokazuje wynik, mocne strony, braki dowodów i wymaga oceny człowieka.

- Typ: `preliminary_assessment`
- Kategoria: `assessments`
- Implementacja: `preliminary_assessment`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_preliminary_assessment.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `assessment` | `preliminary_assessment` |
| `dataset` | `dataset` |
| `feedback` | `text` |

### Główne parametry

`criteria`, `disclaimer`, `human_review_required`, `include_source_values`, `max_improvements`, `max_strengths`, `missing_value_policy`, `publish_to_respondent`, `rubric_version`, `score_max`, `score_min`, `strict_columns`, `subject_id_column`, `subject_name_column`, `thresholds`, `title`

## Raport uczestników szkolenia (`def_report`)

Gotowy bogaty raport HTML dla projektu Ankieter.

- Typ: `report`
- Kategoria: `reports`
- Implementacja: `report`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_report.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `datasets` | `dataset` | tak | tak | `grouped_dataset`, `grouping_result`, `matching_result` |
| `charts` | `chart` | nie | tak | - |
| `forms` | `form_publication` | nie | tak | - |
| `models` | `model` | nie | tak | - |
| `texts` | `text` | nie | tak | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `report` | `report` |

### Główne parametry

`ai_focus`, `author`, `auto_visualizations`, `caveats`, `charts`, `custom_blocks`, `dashboard_columns`, `data_quality`, `decision_context`, `description`, `evaluator_assessment`, `evaluator_profile`, `evaluator_tone`, `evidence`, `executive_summary`, `findings`, `follow_up_questions`, `footer`, `include_filters`, `include_methodology`, `include_raw_table`, `input_text_blocks`, `interpretation`, `key_metrics`, `language`, `maximum_chart_count`, `methodology`, `minimum_chart_count`, `narrative_model`, `narrative_provider`, `narrative_source`, `project_graph_description`, `project_graph_title`, `recommendations`, `report_type`, `risks`, `sections`, `style`, `target_audience`, `template_id`, `template_name`, `theme`, `title`, `use_ai`, `visualizations`

## Raport podanego klienta — wybór wartości (`def_report_client_manual_welcome_v2`)

Bogaty raport HTML z profilem wybranym w edytorze Matching, rankingiem i ograniczeniami anonimowego CSV.

- Typ: `report`
- Kategoria: `reports`
- Implementacja: `report`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_report_client_manual_welcome_v2.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `datasets` | `dataset` | tak | tak | `matching_result` |
| `charts` | `chart` | nie | tak | - |
| `forms` | `form_publication` | nie | tak | - |
| `models` | `model` | nie | tak | - |
| `texts` | `text` | nie | tak | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `report` | `report` |

### Główne parametry

`ai_focus`, `author`, `auto_visualizations`, `caveats`, `charts`, `custom_blocks`, `dashboard_columns`, `data_quality`, `decision_context`, `description`, `evaluator_assessment`, `evaluator_profile`, `evaluator_tone`, `evidence`, `executive_summary`, `findings`, `follow_up_questions`, `footer`, `include_filters`, `include_methodology`, `include_raw_table`, `input_text_blocks`, `interpretation`, `key_metrics`, `language`, `maximum_chart_count`, `methodology`, `minimum_chart_count`, `narrative_model`, `narrative_provider`, `narrative_source`, `project_graph_description`, `project_graph_title`, `recommendations`, `report_type`, `risks`, `sections`, `style`, `target_audience`, `template_id`, `template_name`, `theme`, `title`, `use_ai`, `visualizations`

## Raport dopasowania klienta — CSV bez zgody (`def_report_client_matching_welcome_v2`)

Bogaty raport HTML z profilem klienta, rankingiem, metodologią i ograniczeniami wynikającymi z anonimowego CSV.

- Typ: `report`
- Kategoria: `reports`
- Implementacja: `report`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_report_client_matching_welcome_v2.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `datasets` | `dataset` | tak | tak | `matching_result` |
| `charts` | `chart` | nie | tak | - |
| `forms` | `form_publication` | nie | tak | - |
| `models` | `model` | nie | tak | - |
| `texts` | `text` | nie | tak | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `report` | `report` |

### Główne parametry

`ai_focus`, `author`, `auto_visualizations`, `caveats`, `charts`, `custom_blocks`, `dashboard_columns`, `data_quality`, `decision_context`, `description`, `evaluator_assessment`, `evaluator_profile`, `evaluator_tone`, `evidence`, `executive_summary`, `findings`, `follow_up_questions`, `footer`, `include_filters`, `include_methodology`, `include_raw_table`, `input_text_blocks`, `interpretation`, `key_metrics`, `language`, `maximum_chart_count`, `methodology`, `minimum_chart_count`, `narrative_model`, `narrative_provider`, `narrative_source`, `project_graph_description`, `project_graph_title`, `recommendations`, `report_type`, `risks`, `sections`, `style`, `target_audience`, `template_id`, `template_name`, `theme`, `title`, `use_ai`, `visualizations`

## Raport klasteryzacji i podobieństwa (`def_report_clustering`)

Gotowy bogaty raport HTML dla wyników grupowania i dopasowania.

- Typ: `report`
- Kategoria: `reports`
- Implementacja: `report`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_report_clustering.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `datasets` | `dataset` | tak | tak | `grouped_dataset`, `grouping_result`, `matching_result` |
| `charts` | `chart` | nie | tak | - |
| `forms` | `form_publication` | nie | tak | - |
| `models` | `model` | nie | tak | - |
| `texts` | `text` | nie | tak | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `report` | `report` |

### Główne parametry

`ai_focus`, `author`, `auto_visualizations`, `caveats`, `charts`, `custom_blocks`, `dashboard_columns`, `data_quality`, `decision_context`, `description`, `evaluator_assessment`, `evaluator_profile`, `evaluator_tone`, `evidence`, `executive_summary`, `findings`, `follow_up_questions`, `footer`, `include_filters`, `include_methodology`, `include_raw_table`, `input_text_blocks`, `interpretation`, `key_metrics`, `language`, `maximum_chart_count`, `methodology`, `minimum_chart_count`, `narrative_model`, `narrative_provider`, `narrative_source`, `project_graph_description`, `project_graph_title`, `recommendations`, `report_type`, `risks`, `sections`, `style`, `target_audience`, `template_id`, `template_name`, `theme`, `title`, `use_ai`

## Raport odpowiedzi połączonych z CRM (`def_report_crm`)

Gotowy raport wieloprojektowy dla JOIN, filtra aktywnych klientów i segmentacji.

- Typ: `report`
- Kategoria: `reports`
- Implementacja: `report`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_report_crm.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `datasets` | `dataset` | tak | tak | `grouped_dataset`, `grouping_result`, `matching_result` |
| `charts` | `chart` | nie | tak | - |
| `forms` | `form_publication` | nie | tak | - |
| `models` | `model` | nie | tak | - |
| `texts` | `text` | nie | tak | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `report` | `report` |

### Główne parametry

`ai_focus`, `author`, `auto_visualizations`, `caveats`, `charts`, `custom_blocks`, `dashboard_columns`, `data_quality`, `decision_context`, `description`, `evaluator_assessment`, `evaluator_profile`, `evaluator_tone`, `evidence`, `executive_summary`, `findings`, `follow_up_questions`, `footer`, `include_filters`, `include_methodology`, `include_raw_table`, `input_text_blocks`, `interpretation`, `key_metrics`, `language`, `maximum_chart_count`, `methodology`, `minimum_chart_count`, `narrative_model`, `narrative_provider`, `narrative_source`, `project_graph_description`, `project_graph_title`, `recommendations`, `report_type`, `risks`, `sections`, `style`, `target_audience`, `template_id`, `template_name`, `theme`, `title`, `use_ai`

## Raport demonstracyjny PyCaret (`def_report_pycaret`)

Gotowy raport z informacją o lazy import i fallbacku KMeans.

- Typ: `report`
- Kategoria: `reports`
- Implementacja: `report`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_report_pycaret.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `datasets` | `dataset` | tak | tak | `grouped_dataset`, `grouping_result`, `matching_result` |
| `charts` | `chart` | nie | tak | - |
| `forms` | `form_publication` | nie | tak | - |
| `models` | `model` | nie | tak | - |
| `texts` | `text` | nie | tak | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `report` | `report` |

### Główne parametry

`ai_focus`, `author`, `auto_visualizations`, `caveats`, `charts`, `custom_blocks`, `dashboard_columns`, `data_quality`, `decision_context`, `description`, `evaluator_assessment`, `evaluator_profile`, `evaluator_tone`, `evidence`, `executive_summary`, `findings`, `follow_up_questions`, `footer`, `include_filters`, `include_methodology`, `include_raw_table`, `input_text_blocks`, `interpretation`, `key_metrics`, `language`, `maximum_chart_count`, `methodology`, `minimum_chart_count`, `narrative_model`, `narrative_provider`, `narrative_source`, `project_graph_description`, `project_graph_title`, `recommendations`, `report_type`, `risks`, `sections`, `style`, `target_audience`, `template_id`, `template_name`, `theme`, `title`, `use_ai`

## Odpowiedzi szkoleniowe → dataset (`def_response_adapter`)

Gotowy adapter materializujący odpowiedzi formularza jako wersjonowany dataset.

- Typ: `response_adapter`
- Kategoria: `result_stores`
- Implementacja: `response_adapter`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_response_adapter.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `responses` | `responses` | tak | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `dataset` | `dataset` |

### Główne parametry

`column_prefix`, `flatten_answers`, `include_metadata`

## Profil klienta → dataset zapytań (`def_response_adapter_client_profile`)

Materializuje odpowiedź formularza jako jeden lub wiele rekordów wejściowych portu queries.

- Typ: `response_adapter`
- Kategoria: `result_stores`
- Implementacja: `response_adapter`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_response_adapter_client_profile.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `responses` | `responses` | tak | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `dataset` | `dataset` |

### Główne parametry

`column_prefix`, `flatten_answers`, `include_metadata`

## Kolektor odpowiedzi na żywo — szkolenie (`def_response_collector`)

Kolektor interaktywny: po publikacji formularza zatrzymuje przepływ do czasu zapisania co najmniej jednej rzeczywistej odpowiedzi.

- Typ: `response_collector`
- Kategoria: `response_collectors`
- Implementacja: `response_collector`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_response_collector.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `publication` | `form_publication` | tak | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `responses` | `responses` |
| `statuses` | `response_statuses` |

### Główne parametry

`collection_mode`, `deduplicate_by_token`, `demo_response_count`, `generate_demo_responses`, `include_test_responses`, `minimum_submitted_responses`, `require_new_submission`, `responses`, `use_latest_submitted_response_only`, `wait_for_submitted_responses`

## Bieżący profil klienta — formularz na żywo (`def_response_collector_client_profile_demo`)

Interaktywny kolektor profilu klienta. Zatrzymuje wykonanie projektu po publikacji formularza i czeka na rzeczywiście wpisaną odpowiedź przed dopasowaniem.

- Typ: `response_collector`
- Kategoria: `response_collectors`
- Implementacja: `response_collector`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_response_collector_client_profile_demo.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `publication` | `form_publication` | tak | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `responses` | `responses` |
| `statuses` | `response_statuses` |

### Główne parametry

`collection_mode`, `deduplicate_by_token`, `demo_response_count`, `generate_demo_responses`, `include_test_responses`, `minimum_submitted_responses`, `require_new_submission`, `responses`, `use_latest_submitted_response_only`, `wait_for_submitted_responses`

## Materializacja przetworzonego datasetu odpowiedzi (`def_result_store`)

Gotowy punkt trwałego wyniku i lineage dla datasetu odpowiedzi.

- Typ: `result_store`
- Kategoria: `result_stores`
- Implementacja: `passthrough`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_result_store.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `dataset` | `dataset` |

### Główne parametry

`include_metadata`, `name`

## Uzupełnienie braków w ulubionym miejscu (`def_transform`)

Gotowa transformacja uzupełniająca brakujące wartości w fav_place i zapisująca wskaźnik braków. Data Transformation Studio obsługuje również statystyki, forward/back fill, interpolację, czyszczenie tekstu, typy i daty, skalowanie, wyliczenia oraz operacje na wierszach i kolumnach.

- Typ: `transform`
- Kategoria: `transformations`
- Implementacja: `transform`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_transform.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `dataset` | `dataset` |

### Główne parametry

`on_error`, `operations`, `reset_index`, `strict`

## Rekomendacja szkolenia: Tak/Nie → YES/NO (`def_value_mapping`)

Gotowe mapowanie rzeczywistych wartości odpowiedzi w kolumnie recommend.

- Typ: `value_mapping`
- Kategoria: `value_mappings`
- Implementacja: `value_mapping`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_value_mapping.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `dataset` | `dataset` |

### Główne parametry

`mappings`, `strict`

## Braki odpowiedzi → jawna kategoria (`def_value_mapping_client_matching_v2`)

Zamienia braki w fav_place i gender na czytelną kategorię Brak odpowiedzi bez dopisywania zgód ani danych kontaktowych.

- Typ: `value_mapping`
- Kategoria: `value_mappings`
- Implementacja: `value_mapping`
- Wersja katalogowa: `1`
- Status katalogowy: `DRAFT`
- Plik źródłowy: `examples/block_platform/catalog/definitions/def_value_mapping_client_matching_v2.json`

### Inputy

| Port | Typ artefaktu | Wymagany | Wiele | Akceptowane aliasy |
|---|---|:---:|:---:|---|
| `dataset` | `dataset` | tak | nie | - |

### Outputy

| Port | Typ artefaktu |
|---|---|
| `dataset` | `dataset` |

### Główne parametry

`mappings`, `strict`

---

**Autor:** Edward Szczypka<br>
**Kontakt:** edward@szczypka.guru
