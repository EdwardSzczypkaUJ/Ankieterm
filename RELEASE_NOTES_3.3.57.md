# Informacje o wydaniu Ankieterm Block Platform 3.3.57

**Autor:** Edward Szczypka

**Kontakt:** [edward@szczypka.guru](mailto:edward@szczypka.guru)

**Data wydania:** 2026-08-07

## Charakter wydania

Ankieterm Block Platform 3.3.57 jest małym wydaniem naprawczym
przygotowanym po publikacji wersji 3.3.56. Nie wprowadza nowego modelu
projektu, zmian w runtime, nowych bloków ani zmian formatu danych. Pełny
zakres funkcjonalny produktu pozostaje opisany w
[RELEASE_NOTES_3.3.56.md](RELEASE_NOTES_3.3.56.md).

## Poprawka ciągłej integracji

Bazowe wydanie 3.3.56 przeszło pełny zestaw 632 testów regresyjnych, lecz
workflow CI zakończył się niepowodzeniem w późniejszym kroku Ruff. Przyczyną
był pojedynczy błąd `I001` w
`tests/test_graph_frontend_packaging_3_3_55.py`: nadmiarowa pusta linia
oddzielała blok importów od stałej `ROOT`.

Wersja 3.3.57 usuwa wyłącznie tę linię. Poprawkę zweryfikowano lokalnie za
pomocą Ruff 0.16.1 oraz w GitHub Actions dla Pythonów 3.11, 3.12 i 3.13.
Kontrole wykonane dla pushu, Pull Requestu oraz commita scalającego do
gałęzi `main` zakończyły się sukcesem.

## Integralność i zgodność

Wydanie nie modyfikuje bazowego `original_ui_manifest` ani zatwierdzonych
reguł zgodności interfejsu. Panel Admin nadal rozdziela pliki oryginalne,
zatwierdzone zmiany i nieoczekiwane różnice. Mechanizmy integralności,
lokalnej weryfikacji SHA-256 oraz walidacji documentation zachowują swoje
dotychczasowe znaczenie.

Publiczna galeria 11 raportów ProjectGraph pozostaje pod stabilną ścieżką
`docs/examples/projectgraph_ai_reports_3.3.56`. Nie zmieniono jej raportów
HTML i PDF, katalogu, snapshotów, materiałów dowodowych ani sum kontrolnych.
Dzięki temu wcześniej opublikowane linki zachowują ważność.

## Instalacja i aktualizacja

Aktualizacja z 3.3.56 do 3.3.57 nie wymaga migracji danych, zmiany
konfiguracji providera AI ani przebudowy projektów użytkownika. Należy użyć
kodu oznaczonego wersją 3.3.57 i wykonać standardową instalację zależności.
Po uruchomieniu administrator może ponownie otworzyć panel Admin i sprawdzić
integralność instalacji oraz aktualność dokumentacji.
