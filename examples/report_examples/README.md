# Przykładowe raporty

Przykłady są instalowane z poziomu `Report templates -> Example report gallery`. Ten katalog nie zawiera danych respondentów; opisuje scenariusze dostarczane przez `survey_studio.report_examples`.

Gotowe podglądy wszystkich wzorców znajdują się w [galerii 19 przykładowych raportów PDF](../../docs/examples/sample_reports/README.md).

## Dostępne źródła syntetyczne

- `employee_pulse`;
- `customer_experience`;
- `training_evaluation`.

Wzorce uniwersalne można również zastosować do własnego datasetu, ponieważ nie wymagają sztywnego kontraktu konkretnego źródła.

## Dostępne wzorce

1. `employee_executive`;
2. `employee_retention`;
3. `employee_methodology`;
4. `customer_executive`;
5. `customer_recovery`;
6. `training_effectiveness`;
7. `training_followup`;
8. `employee_storytelling`;
9. `employee_one_page`;
10. `customer_public`;
11. `customer_minimal`;
12. `customer_operations`;
13. `training_workshop`;
14. `training_academic`;
15. `clustering_segmentation`;
16. `matching_similarity`;
17. `survey_form_results`;
18. `universal_decision_brief`;
19. `universal_quality`.

## Generowanie kompletnej galerii PDF z CLI

Polecenie korzysta z lokalnej, deterministycznej narracji i nie wykonuje zewnętrznych wywołań AI:

```powershell
python scripts/generate_sample_report_pdfs.py --repo . --force
```

Weryfikacja istniejącej galerii bez generowania nowych plików:

```powershell
python scripts/generate_sample_report_pdfs.py --repo . --verify-only
```

Generator tworzy stabilne nazwy PDF, `catalog.json` z sumami SHA-256 oraz dokument `docs/examples/sample_reports/README.md` z linkami do wszystkich raportów.

Instalator przykładów w aplikacji jest idempotentny. Opcja odświeżenia aktualizuje stabilny wzorzec demonstracyjny, ale nie nadpisuje kopii zapisanej przez użytkownika pod nowym identyfikatorem.
