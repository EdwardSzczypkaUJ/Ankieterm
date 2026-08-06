# Galeria przykładowych raportów PDF - Ankieterm Block Platform 3.3.56

> **Autor oprogramowania i dokumentacji:** Edward Szczypka  
> **Kontakt:** [edward@szczypka.guru](mailto:edward@szczypka.guru)  
> **Liczba raportów:** 19  
> **Tryb generowania:** deterministyczna narracja lokalna, bez zewnętrznych wywołań AI.

Galeria zawiera gotowe pliki PDF wygenerowane z wszystkich wzorców zwracanych przez 
`survey_studio.report_examples.sample_report_catalog()`. Każdy raport używa syntetycznych 
danych demonstracyjnych albo uniwersalnego kontraktu wejścia. Pliki służą do przeglądu 
wyglądu, struktury, motywów, filtrów, sekcji jakości danych i sposobu prezentowania wniosków.

## Jak korzystać

- Otwórz PDF bezpośrednio z tabeli poniżej.
- W aplikacji wejdź do `Report templates -> Example report gallery`, aby zainstalować edytowalny wzorzec.
- Aby odtworzyć całą galerię lokalnie, uruchom `python scripts/generate_sample_report_pdfs.py --repo . --force`.
- Suma SHA-256, rozmiar i liczba stron każdego pliku znajdują się w [`catalog.json`](catalog.json).

## Wszystkie przykładowe raporty

| Lp. | Raport | Kategoria | Motyw | Źródło | Strony | PDF |
|---:|---|---|---|---|---:|---|
| 1 | `employee_executive` - Puls pracowników — raport zarządczy | HR / zarząd | `executive` | `employee_pulse` | 7 | [Otwórz PDF](01_employee_executive.pdf) |
| 2 | `employee_retention` - Ryzyko odejść i retencja — raport ostrzegawczy | HR / ryzyko | `operational` | `employee_pulse` | 7 | [Otwórz PDF](02_employee_retention.pdf) |
| 3 | `employee_methodology` - Badanie pracowników — raport metodologiczny | Metodologia | `academic` | `employee_pulse` | 7 | [Otwórz PDF](03_employee_methodology.pdf) |
| 4 | `customer_executive` - Doświadczenie klienta — NPS i CSAT | CX / produkt | `executive` | `customer_experience` | 7 | [Otwórz PDF](04_customer_executive.pdf) |
| 5 | `customer_recovery` - Reklamacje i odzyskiwanie klienta | CX / operacje | `operational` | `customer_experience` | 6 | [Otwórz PDF](05_customer_recovery.pdf) |
| 6 | `training_effectiveness` - Efektywność szkoleń — raport L&D | Rozwój / szkolenia | `professional` | `training_evaluation` | 7 | [Otwórz PDF](06_training_effectiveness.pdf) |
| 7 | `training_followup` - Szkolenia — plan działań po badaniu | Rozwój / działania | `workshop` | `training_evaluation` | 6 | [Otwórz PDF](07_training_followup.pdf) |
| 8 | `employee_storytelling` - Głos pracowników — raport narracyjny | HR / komunikacja | `storytelling` | `employee_pulse` | 7 | [Otwórz PDF](08_employee_storytelling.pdf) |
| 9 | `employee_one_page` - Puls pracowników — jednostronicowy brief | HR / szybka decyzja | `one_page` | `employee_pulse` | 3 | [Otwórz PDF](09_employee_one_page.pdf) |
| 10 | `customer_public` - Doświadczenie klienta — raport dla szerokiego odbiorcy | CX / komunikacja publiczna | `public` | `customer_experience` | 6 | [Otwórz PDF](10_customer_public.pdf) |
| 11 | `customer_minimal` - CX — minimalistyczne podsumowanie | CX / szybki odczyt | `minimal` | `customer_experience` | 4 | [Otwórz PDF](11_customer_minimal.pdf) |
| 12 | `customer_operations` - Obsługa klienta — operacyjny przegląd kanałów i SLA | CX / operacje | `operational` | `customer_experience` | 7 | [Otwórz PDF](12_customer_operations.pdf) |
| 13 | `training_workshop` - Warsztat po szkoleniu — plan usprawnień | Rozwój / warsztat | `workshop` | `training_evaluation` | 7 | [Otwórz PDF](13_training_workshop.pdf) |
| 14 | `training_academic` - Ewaluacja szkolenia — raport badawczy | Rozwój / badanie | `academic` | `training_evaluation` | 6 | [Otwórz PDF](14_training_academic.pdf) |
| 15 | `clustering_segmentation` - Klasteryzacja i segmentacja — raport analityczny | Analiza danych / klasteryzacja | `technical` | `dowolny dataset` | 5 | [Otwórz PDF](15_clustering_segmentation.pdf) |
| 16 | `matching_similarity` - Podobieństwo i dopasowanie — raport rankingowy | Analiza danych / dopasowanie | `workshop` | `dowolny dataset` | 5 | [Otwórz PDF](16_matching_similarity.pdf) |
| 17 | `survey_form_results` - Wyniki ankiety lub formularza — raport pełny | Formularze / ankiety | `storytelling` | `dowolny dataset` | 5 | [Otwórz PDF](17_survey_form_results.pdf) |
| 18 | `universal_decision_brief` - Uniwersalny jednostronicowy brief decyzyjny | Uniwersalny / decyzja | `one_page` | `dowolny dataset` | 2 | [Otwórz PDF](18_universal_decision_brief.pdf) |
| 19 | `universal_quality` - Uniwersalny audyt jakości danych | Uniwersalny | `technical` | `dowolny dataset` | 5 | [Otwórz PDF](19_universal_quality.pdf) |

## Zakres galerii

Galeria obejmuje raporty HR, CX, L&D, raporty narracyjne i publiczne, raporty metodologiczne, 
operacyjne, techniczne, jednostronicowe, a także przykłady dla klasteryzacji, dopasowania, 
wyników formularza i uniwersalnego audytu jakości danych. Wszystkie 19 plików są częścią 
dokumentacji wydania i są sprawdzane przez test `test_sample_report_pdf_gallery_3_3_55.py`.

## Uwagi o AI i danych

Do wygenerowania tej galerii nie jest wymagany klucz API. Narracja pochodzi z lokalnego, 
deterministycznego fallbacku aplikacji. Oznaczenie `[PRZYKŁAD]` w nagłówku odróżnia materiały 
demonstracyjne od raportów użytkownika. Zbiory danych są syntetyczne i nie zawierają danych respondentów.
