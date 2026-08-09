# Manifest zmian - Ankieterm Block Platform 3.3.57

**Autor:** Edward Szczypka<br>
**Kontakt:** [edward@szczypka.guru](mailto:edward@szczypka.guru)<br>
**Data wydania:** 2026-08-07

## Charakter wydania

Ankieterm Block Platform 3.3.57 jest wydaniem naprawczym opartym na pełnym
wydaniu funkcjonalnym 3.3.56. Nie dodaje nowego modelu projektu, nowych
klocków, migracji danych ani zmian formatu `ProjectGraph`. Pełny wykaz funkcji
wprowadzonych wcześniej pozostaje w
[MANIFEST_ZMIAN_3.3.56.md](MANIFEST_ZMIAN_3.3.56.md).

## Poprawka CI

Jedyna zmiana kodu usuwa nadmiarową pustą linię w
`tests/test_graph_frontend_packaging_3_3_55.py`. Linia powodowała błąd Ruff
`I001` dotyczący formatowania bloku importów, mimo że pełny zestaw 632 testów
regresyjnych wersji 3.3.56 zakończył się powodzeniem. Po poprawce ten sam Ruff
0.16.1 przechodzi lokalnie, a GitHub Actions kończy się sukcesem dla Pythonów
3.11, 3.12 i 3.13.

## Funkcje zachowane bez zmian

- Panel `System integrity and documentation` zachowuje dotychczasowe kontrole
  Original UI baseline, integralności bieżącego wydania i dokumentacji.
- `Report Quality Preflight` nadal oddziela fakty, interpretacje, ryzyka i
  rekomendacje oraz zapisuje wynik jakości w artefakcie raportu.
- `Auto spread` nadal porządkuje warstwy grafu, ogranicza nakładanie i nie
  nadpisuje ręcznych pozycji zapisanych w `view.json`.
- Projekty AI LIVE zachowują wymaganie rzeczywistego zewnętrznego providera i
  nie przedstawiają deterministycznego fallbacku jako oceny jakości AI.
- Mechanizmy SharedVar, EventBus, AppState, lineage i statusy `STALE` pozostają
  zgodne z wydaniem 3.3.56.

## Dokumentacja i stabilne adresy

Bieżące metadane, instrukcje instalacji, Release Notes i dokumenty
administracyjne zostały oznaczone numerem 3.3.57. Historyczne dokumenty 3.3.56
pozostają w repozytorium jako jawna dokumentacja poprzedniego wydania.

Publiczna galeria 11 raportów ProjectGraph pozostaje pod stabilną ścieżką
[projectgraph_ai_reports_3.3.56](docs/examples/projectgraph_ai_reports_3.3.56/README.md).
Nie zmieniono jej raportów HTML i PDF, snapshotów, obrazów grafów, katalogu ani
sum SHA-256, dzięki czemu wcześniejsze odsyłacze pozostają prawidłowe.

## Zgodność aktualizacji

Aktualizacja z 3.3.56 do 3.3.57 nie wymaga migracji projektów, odpowiedzi,
artefaktów, konfiguracji AI ani lokalnego rejestru integralności. Zalecana jest
instalacja w nowym katalogu zgodnie z `INSTALLATION_3.3.57.md`, a następnie
uruchomienie audytu administratora i walidacji dokumentacji.
