# Składanie projektu - Ankieterm 3.3.57

1. Rozwiń **Projects** i wybierz **Create new project**.
2. Utwórz pusty `ProjectGraph` albo skopiuj szablon.
3. Wejdź do **Edit graph and blocks**.
4. Użyj **Add** i wybierz istniejącą reusable definition albo **Create a new block from scratch**.
5. Nowy Data Source może zostać dodany bez wcześniejszej definicji; definicja powstaje w tle i jest od razu edytowalna.
6. Inputy i outputy łącz osobno. Dla `Data Join.datasets` wybierz wiele źródeł; jeden output może zasilać wiele downstream inputs.
7. Ustaw `PINNED` dla powtarzalności albo `LATEST` dla śledzenia nowej opublikowanej wersji.
8. Edytuj instancję w natywnym formularzu i zapisuj lokalne overrides tylko tam, gdzie projekt ma różnić się od reusable definition.
9. Użyj `Auto spread`, `Fit` i centrowania albo ustaw pozycje ręcznie. Położenie nie zmienia logiki ani statusu `STALE`.
10. Sprawdź **Ports and connections** i preflight.
11. Otwórz **Run project**, przejrzyj plan topologiczny i uruchom cały projekt albo wybrany cel z prerekwizytami.
12. Sprawdź wyniki, raport, eventy, status i lineage.
13. Opublikuj jawnie rewizję projektu lub wybrane publiczne wyjście, jeżeli ma zasilać inny projekt.

Przykład wieloźródłowy:

```text
Source A -> Data Model A --\
                            -> Data Join -> Data Model wyniku -> analiza
Source B -> Data Model B --/
```

Przykład raportu klasteryzacji:

```text
Grouping.grouped_dataset -> Report.datasets
Grouping.model           -> Report.models
Chart.chart               -> Report.charts
```

---

**Autor oprogramowania i dokumentacji:** Edward Szczypka<br>
**Kontakt:** edward@szczypka.guru
