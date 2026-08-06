# Ankieterm Block Platform 3.3.56 - raporty ProjectGraph generowane przez OpenAI

Ten katalog zawiera jedenaście testowo wygenerowanych raportów ProjectGraph dołączonych do dokumentacji wydania.

- Data wydania: **2026-08-05**
- Provider narracji: **OpenAI**
- Model: **gpt-4.1-mini**
- Liczba raportów: **11**
- Projekty katalogowe: **7**
- Projekty AI LIVE: **4**
- Raporty z fikcyjnym wejściem formularza: **2**
- Autor: **Edward Szczypka**
- Kontakt: **edward@szczypka.guru**

## Bezpieczeństwo i pochodzenie danych

Raporty powstały przez rzeczywisty mechanizm ProjectGraph i zewnętrzny provider OpenAI. Dwa projekty interaktywne otrzymały tymczasowe odpowiedzi oznaczone `is_test=true`. Odpowiedzi zostały usunięte po przebiegu, a liczniki testowe i rzeczywiste pozostają rozdzielone.

Dokumentacja nie zawiera `.env`, klucza API ani danych uwierzytelniających. Katalog zawiera SHA-256 dla HTML i PDF.

Interaktywny indeks: [`index.html`](index.html).

| ProjectGraph | Grupa | Wynik | Test input | HTML | PDF |
|---|---|---|---:|---|---|
| `project_ai_customer_matching_no_form` | `ai_live` | READY | 0 | [HTML](reports/project_ai_customer_matching_no_form/report.html) | [PDF](reports/project_ai_customer_matching_no_form/report.pdf) |
| `project_ai_customer_segmentation` | `ai_live` | READY | 0 | [HTML](reports/project_ai_customer_segmentation/report.html) | [PDF](reports/project_ai_customer_segmentation/report.pdf) |
| `project_ai_data_quality_audit` | `ai_live` | READY | 0 | [HTML](reports/project_ai_data_quality_audit/report.html) | [PDF](reports/project_ai_data_quality_audit/report.pdf) |
| `project_ai_operational_kpi` | `ai_live` | READY | 0 | [HTML](reports/project_ai_operational_kpi/report.html) | [PDF](reports/project_ai_operational_kpi/report.pdf) |
| `project_ankieter_full` | `canonical_catalog` | READY_WITH_TEST_INPUT | 1 | [HTML](reports/project_ankieter_full/report.html) | [PDF](reports/project_ankieter_full/report.pdf) |
| `project_client_matching_manual_welcome_v2` | `canonical_catalog` | READY | 0 | [HTML](reports/project_client_matching_manual_welcome_v2/report.html) | [PDF](reports/project_client_matching_manual_welcome_v2/report.pdf) |
| `project_client_matching_welcome_v2` | `canonical_catalog` | READY_WITH_TEST_INPUT | 1 | [HTML](reports/project_client_matching_welcome_v2/report.html) | [PDF](reports/project_client_matching_welcome_v2/report.pdf) |
| `project_clustering_similarity` | `canonical_catalog` | READY | 0 | [HTML](reports/project_clustering_similarity/report.html) | [PDF](reports/project_clustering_similarity/report.pdf) |
| `project_filter_tree_analysis` | `canonical_catalog` | READY | 0 | [HTML](reports/project_filter_tree_analysis/report.html) | [PDF](reports/project_filter_tree_analysis/report.pdf) |
| `project_pycaret_lesson` | `canonical_catalog` | READY | 0 | [HTML](reports/project_pycaret_lesson/report.html) | [PDF](reports/project_pycaret_lesson/report.pdf) |
| `project_responses_crm` | `canonical_catalog` | READY | 0 | [HTML](reports/project_responses_crm/report.html) | [PDF](reports/project_responses_crm/report.pdf) |

## Dowody przebiegu

Katalog `evidence/` zawiera podsumowanie batcha AI i metadane finalnego odzyskania bez ponawiania wywołań OpenAI.

Autor: Edward Szczypka, edward@szczypka.guru

## Diagramy przetwarzania

Każdy raport HTML zawiera sekcję schematu przetwarzania ProjectGraph i odpowiadający jej plik `project_graph_ui.png`. Diagramy pochodzą z tego samego zweryfikowanego przebiegu co raporty; nie zmieniono konfiguracji projektów ani silnika AI.
