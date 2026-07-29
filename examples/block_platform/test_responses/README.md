# Syntetyczna baza odpowiedzi testowych — Ankieterm 3.3.16

> **Autor:** Edward Szczypka  
> **Kontakt:** [edward@szczypka.guru](mailto:edward@szczypka.guru)

Katalog zawiera wyłącznie dane syntetyczne. Nie zawiera prawdziwych nazwisk, adresów e-mail ani danych kontaktowych.

## Zestawy

| Plik | Rekordy | Przeznaczenie |
|---|---:|---|
| `ankieter_training_test_responses_40.csv` | 40 | pełny przepływ Ankieter / ocena pracy |
| `ankieter_training_test_responses_10.jsonl` | 10 | mniejszy test importu JSONL |
| `client_matching_test_profiles_24.csv` | 24 | formularz profilu klienta i dopasowanie |
| `client_matching_test_profiles_10.jsonl` | 10 | mniejszy test dopasowania JSONL |

## Import

W projekcie otwórz `Uruchom projekt` albo `Opublikowane formularze i odpowiedzi`, rozwiń formularz i wybierz `Baza odpowiedzi testowych i import`.

Zaimportowane rekordy mają `is_test=true`. Są liczone osobno i nie odblokowują produkcyjnego Kolektora, dopóki użytkownik jawnie nie włączy opcji `Uwzględniaj zaimportowane odpowiedzi testowe w uruchomieniach kolektora`.
