# Przewodnik: Ankieter - pełny przepływ (3.3.57)

`project_ankieter_full` jest zwykłym `ProjectGraph`:

```text
Schema formularza -> Reguły -> Publikator -> Kolektor [WAITING_FOR_INPUT]
                                         -> Adapter odpowiedzi -> dataset
Źródło respondentów ---------------------> Publikator (opcjonalnie)
dataset -> Mapowanie kolumn -> Mapowanie wartości -> Filtr
        -> Wstępna ocena -> Chart -> Report HTML
```

## Uruchomienie

1. Otwórz projekt z lewego menu.
2. Wejdź do **Run project** i wybierz **Run whole project**.
3. Runtime wykona Schemat, Reguły i Publikator, a następnie zatrzyma się na Kolektorze.
4. Wypełnij formularz i wyślij odpowiedź.
5. Odpowiedź zostanie atomowo zapisana, licznik zaktualizowany, a plan wznowiony od Kolektora.
6. Otwórz w galerii dataset odpowiedzi, ocenę wstępną, dashboard oraz raport.

Kolektor rozróżnia odpowiedzi rzeczywiste i testowe. Zaimportowana baza testowa nie odblokowuje produkcyjnej bramki bez jawnego włączenia trybu testowego.

Każda instancja pozostaje edytowalna. Formularz, publikacja i odpowiedzi są generycznymi klockami, nie specjalnym subsystemem ankietowym.

## Edycja i kontrola jakości

Schemat formularza, reguły, mapowania, filtr, wykresy i raport otwierają własne natywne edytory. AI jest opcjonalne; wynik propozycji trafia do zwykłych pól i wymaga jawnego `Apply` oraz `Save parameters`. W historii zapisywane są także błędy i fallback. Raport pokazuje źródło narracji, diagram tego samego ProjectGraph, lineage oraz oddzielone fakty, interpretacje, ryzyka i rekomendacje.

---

**Autor oprogramowania i dokumentacji:** Edward Szczypka<br>
**Kontakt:** edward@szczypka.guru
