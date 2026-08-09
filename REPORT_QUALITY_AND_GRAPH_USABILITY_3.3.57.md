# Jakość raportu i użyteczność grafu - Ankieterm 3.3.57

**Autor:** Edward Szczypka<br>
**Kontakt:** edward@szczypka.guru

## Report Quality Preflight

Raport evidence-based powinien oddzielać **facts**, **interpretations**, **risks** i **recommendations**. Wcześniejszy ogólny komunikat nie wskazywał, których sekcji dotyczy problem. Od wersji 3.3.56 preflight tworzy tabelę z sekcją, poziomem, brakiem i rekomendacją. Sprawdza między innymi executive summary, methodology, findings, analytical interpretation, risks, recommendations i caveats.

Dla klasteryzacji kontrolowane są również: preprocessing, liczba grup, cechy, stabilność, Silhouette, Calinski-Harabasz i Davies-Bouldin. Brak metryki może być dopuszczalny, ale raport powinien jawnie podać, dlaczego nie została obliczona.

Dostępne akcje:

- `Fill missing evidence-based instructions` - uzupełnia tylko brakujące instrukcje;
- `Replace all instructions with evidence-based preset` - zastępuje instrukcje kompletnym presetem.

Wynik jakości trafia do artefaktu i HTML, dzięki czemu raport nie ukrywa jakości własnej konfiguracji.

## Graf projektu

Węzeł ma widoczny uchwyt przeciągania, a porty mają większy obszar trafienia. Krawędzie wychodzą z rzeczywistych portów i są podświetlane dla wybranego klocka. `Auto spread` układa warstwy z większym odstępem i ogranicza krzyżowanie połączeń za pomocą wielokrotnych przejść barycentrycznych.

Ręczne położenia są zapisywane w `view.json` i nie zmieniają parametrów biznesowych. `Auto spread` jest jawnie wykonywaną operacją; zwykłe odświeżenie nie powinno przestawiać ręcznie ustawionych węzłów. Gdy graf jest niedostępny, projekt pozostaje edytowalny przez drzewo, tabelę i formularzowy edytor połączeń.

## Praktyczna procedura

Po zmianie instrukcji raportu zapisz parametry, uruchom tylko klocek Report z prerekwizytami i otwórz nowy artefakt HTML. Sprawdź, czy podsumowanie nie miesza obserwacji z zaleceniami, każda rekomendacja wskazuje dowód, a sekcja ryzyk opisuje ograniczenia danych i metody. W grafie najpierw użyj `Auto spread`, potem ręcznie dopracuj położenia przez uchwyt `DRAG`. Na końcu przejdź do innego panelu i wróć, aby upewnić się, że pozycje zapisano. W razie problemu formularzowy edytor połączeń pozostaje równorzędnym trybem pracy.
