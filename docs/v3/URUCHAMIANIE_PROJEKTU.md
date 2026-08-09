# Uruchamianie projektu - Ankieterm 3.3.57

Ekran **Run project** jest wykonawczy i nie zawiera kontrolek zmieniających graf.

## Preflight

Przed startem system sprawdza:

1. cykle DAG;
2. zgodność typów portów;
3. brakujące wymagane wejścia;
4. źródła plikowe i import settings;
5. wersje definicji `PINNED/LATEST`;
6. zależności pakietowe;
7. stan artefaktów i plan topologiczny;
8. dla Report - główny dataset, `_group_id`, chart/model inputs i Report Quality Preflight.

## Akcje

- **Run whole project**;
- **Run PENDING and STALE**;
- **Run selected block with prerequisites**;
- **Run from selected block**;
- **Retry failures**.

Runtime wykonuje wymagane prerekwizyty, a aktualne artefakty `READY` może ponownie wykorzystać. Gdy projekt napotka interaktywny Kolektor, przechodzi do `WAITING_FOR_INPUT`, pokazuje formularz i po odpowiedzi wznawia zapisany plan.

## Postęp i wyniki

Dla każdego kroku widoczne są: status, procent, etap, attempt, czas, liczba rekordów, log i output artifacts. Zapis artefaktów, lineage i metadanych mają osobne etapy; callback UI nie może zatrzymać wykonania.

Po zakończeniu otwórz **Results, history and dependencies**. Dla raportu dostępne są podgląd HTML i pobranie, dla Chart - natywna galeria Plotly, a dla datasetu - tabela i metadane.

CLI do instalacji i demonstracyjnego wykonania:

```bash
python scripts/bootstrap_block_platform.py --run-samples
```

Bootstrap jest idempotentny i nie nadpisuje projektów użytkownika.

---

**Autor oprogramowania i dokumentacji:** Edward Szczypka<br>
**Kontakt:** edward@szczypka.guru
