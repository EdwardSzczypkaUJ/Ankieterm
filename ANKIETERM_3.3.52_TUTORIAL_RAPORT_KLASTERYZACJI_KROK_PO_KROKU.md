# Ankieterm Block Platform 3.3.52

## Tutorial krok po kroku: od pliku CSV do raportu klasteryzacji evidence-based

**Autor oprogramowania i dokumentacji:** Edward Szczypka  
**Kontakt:** edward@szczypka.guru  
**Poziom:** podstawowy / średniozaawansowany  
**Czas wykonania:** około 30–50 minut  

---

## Spis treści

1. Cel tutoriala i efekt końcowy
2. Dane używane w ćwiczeniu
3. Najważniejsze pojęcia
4. Utworzenie pustego projektu
5. Data Source - import CSV
6. Data Model - typy, role i nullability
7. Column Mapping - zmiana nazw kolumn
8. Data Transformation - uzupełnienie braków
9. Record Grouping Studio - KMeans i trzy miary jakości
10. Chart Design Studio - wykresy ręczne i wspomagane AI
11. Report - dataset, model, dashboard i opcjonalne AI
12. Osobne podłączanie inputów i outputów
13. Uruchomienie przez Run project
14. Wyniki, raport, dashboard i lineage
15. Zmiana parametrów i ponowne wykonanie STALE
16. Statusy, eventy, debug i lokalizacja interfejsu
17. Najczęstsze problemy
18. Report Quality Preflight i raport evidence-based
19. Używanie grafu: DRAG, Auto spread, Fit i Center
20. Panel administratora i walidacja dokumentacji
21. Lista kontrolna

---

# 1. Cel tutoriala i efekt końcowy

W tym ćwiczeniu zbudujesz od zera zwykły projekt Ankieterm, który:

- wczyta plik CSV;
- rozpozna pięć kolumn i 229 rekordów;
- zdefiniuje typy oraz role kolumn;
- zmieni dwie nazwy kolumn;
- uzupełni brakujące wartości;
- podzieli rekordy na pięć grup metodą KMeans;
- obliczy trzy miary jakości: Silhouette, Calinski-Harabasz i Davies-Bouldin;
- utworzy kilka kolorowych, edytowalnych wykresów;
- wygeneruje bogaty raport HTML zawierający wykresy, metodologię, graf projektu, lineage i informację o faktycznym użyciu AI.

Projekt nie jest specjalnym „projektem klasteryzacyjnym”. Jest zwykłym `ProjectGraph`, czyli grafem instancji niezależnych klocków:

```text
Data Source
→ Data Model
→ Column Mapping
→ Data Transformation
→ Record Grouping
├→ Chart
└→ Report

Chart.chart → Report.charts
Record Grouping.grouped_dataset → Report.datasets
Record Grouping.model → Report.models
```

![Przepływ projektu klasteryzacji](docs/images/clustering_3.3.52.png)

*Rysunek 1. Minimalny graf od CSV do evidence-based Report.*

W tym tutorialu AI jest **opcjonalne**. Każdy etap można wykonać ręcznie. Gdy korzystasz z pomocy AI, zawsze obowiązuje przepływ:

```text
Generate proposal
→ Review
→ Apply to the normal editor
→ Correct manually
→ Save parameters
→ Run
```

# 2. Dane używane w ćwiczeniu

Tutorial korzysta z pliku:

```text
examples/block_platform/data/DANE_PRZYKLADOWE_V2.csv
```

Parametry pliku:

| Parametr | Wartość |
|---|---:|
| Rekordy | 229 |
| Kolumny | 5 |
| Separator | `;` |
| Kodowanie | UTF-8 |
| Pierwszy wiersz | nazwy kolumn |

Kolumny:

| Kolumna | Znaczenie | Braki | Rola w tutorialu |
|---|---|---:|---|
| `age` | przedział wieku | 0 | feature |
| `edu_level` | poziom wykształcenia | 0 | feature |
| `fav_animals` | preferowane zwierzęta | 0 | feature |
| `fav_place` | preferowane miejsce | 29 | feature |
| `gender` | deklarowana kategoria płci | 2 | feature lub ignore |

Wartości `age` są przedziałami tekstowymi, np. `25-34`, a nie liczbami. Dlatego `age` należy traktować jako `category`, nie jako `integer`.

To są dane demonstracyjne. Klaster nie jest oceną człowieka. Wynik zależy od cech, kodowania, liczby grup i preprocessingu.

# 3. Najważniejsze pojęcia

## 3.1. Definicja klocka

Niezależny, wersjonowany element w Bibliotece klocków. Może być używany w wielu projektach.

## 3.2. Instancja klocka

Konkretne użycie definicji w jednym projekcie. Instancja może mieć lokalne nadpisania parametrów.

## 3.3. Port

Typowane wejście lub wyjście, np.:

```text
dataset
grouped_dataset
model
chart
report
```

## 3.4. Artefakt

Rzeczywisty wynik wykonania klocka: dataset, model, dashboard albo raport HTML.

## 3.5. PINNED i LATEST

- `PINNED` - instancja pozostaje przy konkretnej wersji definicji;
- `LATEST` - instancja śledzi najnowszą opublikowaną wersję i może otrzymać status `STALE` po jej zmianie.

W tutorialu używamy `PINNED`, aby wynik był powtarzalny.

# 4. Utworzenie pustego projektu

1. W lewym menu rozwiń **Projects / Projekty**.
2. Wybierz **Create new project / Utwórz nowy projekt**.
3. W polu **Start from / Zacznij od** wybierz **Empty ProjectGraph / Pusty ProjectGraph**.
4. Ustaw:

```text
Project name: Tutorial - klasteryzacja i raport
Description: Grupowanie KMeans danych z CSV, dashboard i raport HTML.
Tags: tutorial, csv, kmeans, raport
Icon: 🧠
```

5. Naciśnij **Create working project / Utwórz projekt roboczy**.
6. W lewym menu wybierz nowy projekt.
7. Otwórz **Edit graph and blocks / Edytuj graf i klocki**.

W tym widoku znajduje się edytor struktury projektu. Operacje są rozdzielone:

```text
Add
Edit
Connect an input
Connect an output
Copy
Remove
```

`Run project` służy do wykonania, a nie do zmieniania grafu. Po wybraniu klocka jego inspektor udostępnia trzy podstawowe obszary: **Friendly configuration**, **Ports and connections** oraz **Run, results and actions**.

# 5. Data Source - import CSV

## 5.1. Dodanie klocka

1. Naciśnij **Add / Dodaj**.
2. Wybierz **Create a new block from scratch / Utwórz nowy klocek od zera**.
3. Wybierz typ **Data Source**.
4. Nazwij instancję `Tutorial - Data Source`.
5. Wybierz `PINNED`.
6. Wybierz **Add without a connection / Dodaj bez połączenia**.
7. Zatwierdź.

System utworzy w tle reusable definition oraz instancję w projekcie. Nie musisz wcześniej tworzyć źródła w Bibliotece klocków.

## 5.2. Konfiguracja pliku

1. Kliknij węzeł `Tutorial - Data Source`.
2. Naciśnij **Edit / Edytuj**.
3. W dedykowanym edytorze prześlij `DANE_PRZYKLADOWE_V2.csv`.
4. Sprawdź:

```text
Format: CSV
Separator: ;
Encoding: UTF-8
First row contains column names: ON
```

5. Podgląd powinien pokazać kolumny:

```text
age, edu_level, fav_animals, fav_place, gender
```

6. Oczekiwane metryki:

```text
Records: 229
Columns: 5
Missing cells: 31
```

7. Naciśnij **Save parameters / Zapisz parametry**.

Ważne: po zmianie pliku zawsze zapisz parametry źródła. Sam podgląd nie oznacza, że nowa ścieżka i ustawienia importu zostały zapisane w projekcie.

# 6. Data Model - typy, role i nullability

## 6.1. Dodanie i połączenie

1. Zaznacz `Tutorial - Data Source`.
2. Naciśnij **Add / Dodaj**.
3. Wybierz typ **Data Model**.
4. Nazwij instancję `Tutorial - Data Model`.
5. Wybierz **Add after selected block / Dodaj za zaznaczonym klockiem**.
6. Połącz:

```text
Tutorial - Data Source.dataset
→ Tutorial - Data Model.dataset
```

Jeżeli dodałeś klocek bez połączenia:

```text
Tutorial - Data Model
→ Ports and connections
→ Input connections
→ dataset
→ Compatible source output
→ Tutorial - Data Source.dataset
→ Add connection
```

## 6.2. Parametry modelu

Ustaw:

| Kolumna | Target type | Role | Nullable |
|---|---|---|---|
| `age` | `category` | `feature` | nie |
| `edu_level` | `category` | `feature` | nie |
| `fav_animals` | `category` | `feature` | nie |
| `fav_place` | `category` | `feature` | tak |
| `gender` | `category` | `feature` | tak |

Na pierwszym uruchomieniu możesz pozostawić ścisłą walidację wyłączoną. Gdy potok działa stabilnie, włącz zatrzymywanie wykonania przy błędzie schematu.

Naciśnij **Save parameters**.

Data Model opisuje jeden już złożony dataset. Nie łączy wielu źródeł. Do łączenia 2..N datasetów służy osobny klocek **Data Join**.

## 6.3. Opcjonalna pomoc AI

Rozwiń **Assistance and AI settings**. Wybierz jeden tryb:

- `Manual`;
- `Local deterministic`;
- `AI preferred`;
- `AI required`.

Po **Generate a configuration proposal** zobacz propozycję w przyjaznym edytorze, nie w surowym JSON-ie. Użyj **Apply**, popraw pola i dopiero potem **Save parameters**.

# 7. Column Mapping - zmiana nazw kolumn

## 7.1. Dodanie

1. Zaznacz `Tutorial - Data Model`.
2. Dodaj typ **Column Mapping**.
3. Nazwij instancję `Tutorial - Column Mapping`.
4. Połącz:

```text
Tutorial - Data Model.dataset
→ Tutorial - Column Mapping.dataset
```

## 7.2. Mapowanie

W przyjaznej tabeli ustaw:

| Kolumna wejściowa | Kolumna wynikowa |
|---|---|
| `age` | `age_band` |
| `edu_level` | `education_level` |

Pozostałe kolumny zachowują nazwy:

```text
fav_animals
fav_place
gender
```

Naciśnij **Save parameters**.

Po zapisie downstream powinien od razu widzieć nowe nazwy. Jeżeli podgląd bazuje jeszcze na starym artefakcie, uruchom `Column Mapping` wraz z prerekwizytami.

## 7.3. AI dla mapowania kolumn

W sekcji pomocy AI propozycje są pokazywane jako tabela:

| Zastosuj | Nazwa obecna | Propozycja AI |
|---|---|---|
| tak | `age` | `age_band` |
| tak | `edu_level` | `education_level` |

Nie stosuj propozycji bez przeglądu. Po **Apply** sprawdź zwykłą tabelę mapowania i zapisz parametry.

# 8. Data Transformation - uzupełnienie braków

## 8.1. Dodanie

1. Zaznacz `Tutorial - Column Mapping`.
2. Dodaj typ **Data Transformation**.
3. Nazwij instancję `Tutorial - Data Transformation`.
4. Połącz:

```text
Tutorial - Column Mapping.dataset
→ Tutorial - Data Transformation.dataset
```

## 8.2. Konfiguracja ręczna - zalecana w tutorialu

Dodaj operację 1:

```text
Type: Fill missing values
Columns: fav_place
Strategy: Constant value
Value: Brak danych
```

Dodaj operację 2:

```text
Type: Fill missing values
Columns: gender
Strategy: Constant value
Value: Brak danych
```

Podgląd `After` powinien pokazać:

```text
Output records: 229
Output columns: 5
Missing cells after: 0
Enabled operations: 2
```

Naciśnij **Save parameters**.

Kolumny kategoryczne są obsługiwane bezpiecznie: nowa etykieta jest dodawana do domeny kategorii przed wykonaniem `fillna`.

## 8.3. Alternatywa - usunięcie rekordów

Gdy naprawdę chcesz usunąć rekordy, wybierz:

```text
Remove rows with missing values
```

Nie używaj do tego `Fill missing values`.

## 8.4. Pomoc AI

Przykładowy cel:

```text
Uzupełnij braki w fav_place i gender etykietą „Brak danych”.
Nie usuwaj rekordów.
```

AI może zwrócić nazwy typu `impute_categorical` lub strategię `most_frequent`. Ankieterm normalizuje je do kanonicznego kontraktu, np.:

```text
impute_categorical → fillna
most_frequent → mode
```

Propozycja musi przejść pełną walidację przed aktywowaniem `Apply`. Jeżeli AI się nie powiedzie, zdarzenie jest zapisane w historii pomocy dla klocka.

# 9. Record Grouping Studio - KMeans i trzy miary jakości

## 9.1. Dodanie

1. Zaznacz `Tutorial - Data Transformation`.
2. Dodaj typ **Record Grouping**.
3. Nazwij instancję `Tutorial - Record Grouping`.
4. Połącz:

```text
Tutorial - Data Transformation.dataset
→ Tutorial - Record Grouping.dataset
```

## 9.2. Ustawienia

Otwórz **Record Grouping Studio** i ustaw:

```text
Algorithm: KMeans
Number of clusters: 5
Seed: 42
Maximum iterations: 200
Categorical encoding: One-hot
Scaling: Standard
Group column: _group_id
```

Cechy:

```text
age_band
education_level
fav_animals
fav_place
gender
```

Opcjonalnie ustaw `gender` jako `ignore`, gdy nie chcesz, aby wpływało na podział.

## 9.3. Miary jakości

Wersja 3.3.52 oblicza zawsze trzy podstawowe miary, nawet jeżeli starsza konfiguracja miała zaznaczone tylko Silhouette:

| Miara | Interpretacja |
|---|---|
| Silhouette | wyżej lepiej |
| Calinski-Harabasz | wyżej lepiej |
| Davies-Bouldin | niżej lepiej |

Miary mogą być niedostępne, gdy algorytm utworzy tylko jedną grupę, zbyt wiele grup albo wynik zawiera wyłącznie szum.

## 9.4. AI dla grupowania

Przykładowy cel:

```text
Podziel rekordy na pięć grup metodą KMeans. Użyj cech age_band,
education_level, fav_animals, fav_place i gender. Zastosuj one-hot
oraz standardowe skalowanie. Oceń wynik trzema miarami jakości.
```

Jeżeli model zwróci pojedyncze wartości jako tekst, np.:

```text
KMeans
L2
silhouette_score
one-hot
standard_scaler
```

Ankieterm 3.3.52 tłumaczy je do kanonicznej konfiguracji:

```text
kmeans
euclidean
silhouette
one_hot
standard
```

Po **Apply** wszystkie parametry są widoczne w normalnym Record Grouping Studio. Naciśnij **Save parameters**.

# 10. Chart Design Studio - wykresy ręczne i wspomagane AI

## 10.1. Dodanie i input

1. Zaznacz `Tutorial - Record Grouping`.
2. Dodaj typ **Chart**.
3. Nazwij instancję `Tutorial - Chart`.
4. Połącz:

```text
Tutorial - Record Grouping.grouped_dataset
→ Tutorial - Chart.dataset
```

## 10.2. Zalecany zestaw wykresów

W Chart Design Studio utwórz co najmniej cztery wykresy:

### Wykres 1 - liczebność klastrów

```text
Title: Liczebność grup KMeans
Chart type: bar
X: _group_id
Y: brak
Aggregation: count
Orientation: vertical
Legend title: Grupa KMeans
```

### Wykres 2 - wiek w grupach

```text
Title: Grupy według przedziału wieku
Chart type: bar
X: age_band
Color / series: _group_id
Aggregation: count
```

### Wykres 3 - edukacja w grupach

```text
Title: Grupy według poziomu wykształcenia
Chart type: bar
X: education_level
Color / series: _group_id
Aggregation: count
```

### Wykres 4 - preferowane miejsca

```text
Title: Preferowane miejsca w grupach
Chart type: bar
X: fav_place
Color / series: _group_id
Aggregation: count
```

## 10.3. Dwa równorzędne miejsca edycji

Parametry wspólne można zmieniać:

1. w tabeli **Charts produced by this block**;
2. w rozwijanej karcie pod każdym wykresem.

W obu miejscach edytujesz:

```text
Enabled
Title
Chart type
X
Y
Color / series
Aggregation
Orientation
Top N
```

W karcie szczegółowej dodatkowo zmieniasz tytuły osi, legendę, interpretację koloru i opis do raportu.

Po szczegółowych zmianach naciśnij:

```text
Synchronize these detailed parameters with the quick table
```

Dzięki temu tabela powyżej zostanie odświeżona aktualnymi parametrami.

Wartość orientacji `null`, pusta lub `auto` jest normalizowana do `v` albo `h`; nie powinna już blokować podglądu.

## 10.4. Projektowanie z AI

Rozwiń **Chart design proposals - local or AI** albo **Assistance and AI settings**.

Przykładowy cel:

```text
Zaproponuj cztery czytelne wykresy opisujące liczebność klastrów,
strukturę wieku, edukację i preferowane miejsca. Każdy wykres ma mieć
konkretne osie, agregację, legendę i krótki opis interpretacyjny.
```

Przebieg:

```text
Generate proposal
→ popraw parametry w tabeli propozycji
→ Preview
→ Replace chart set albo Append
→ popraw każdy wykres w jego karcie
→ Synchronize with quick table
→ Save parameters
```

Nie akceptuj propozycji typu `bar` bez wskazanego X/Y. Ankieterm naprawia niepełne specyfikacje na podstawie rzeczywistych kolumn, ale użytkownik nadal powinien je zweryfikować.

# 11. Report - dataset, model, dashboard i opcjonalne AI

## 11.1. Dodanie

1. Dodaj typ **Report** bez automatycznego połączenia.
2. Nazwij instancję `Tutorial - Report`.

## 11.2. Połączenia

Podłącz:

```text
Tutorial - Record Grouping.grouped_dataset
→ Tutorial - Report.datasets

Tutorial - Record Grouping.model
→ Tutorial - Report.models

Tutorial - Chart.chart
→ Tutorial - Report.charts
```

`datasets`, `models` i `charts` są portami wielokrotnymi. Raport może przyjmować kilka artefaktów.

## 11.3. Wybierz główny dataset raportu

Otwórz **Friendly configuration** i znajdź:

```text
Primary dataset for report and AI
```

Dla tego tutoriala wybierz:

```text
Tutorial - Record Grouping · grouped_dataset
Group column: _group_id
```

Raport może mieć kilka wejść `datasets`, np. wynik grupowania i ranking matchingu. Wybrany tutaj dataset jest używany równocześnie przez:

- podgląd raportu;
- `Generate complete report design`;
- automatyczne wykresy raportu;
- narrację AI lub lokalną;
- właściwe wykonanie runtime.

Wybór jest synchronizowany przez istniejący `SharedVar`. SharedVar przechowuje stabilną referencję artefaktu, listę kolumn i metadane, ale nie kopiuje całego DataFrame.

Jeżeli wybrany dataset nie zawiera `_group_id`, interfejs pokaże dostępne kolumny. Wtedy wybierz `Grouping.grouped_dataset` albo uruchom Grouping z prerekwizytami.

## 11.4. Konfiguracja

Ustaw:

```text
Report type: Clustering and segmentation
Title: Raport klasteryzacji - tutorial
Language: pl
Theme: operational albo technical
Include project graph: yes
Include lineage: yes
```

Zastosuj preset raportu klasteryzacyjnego, a potem ręcznie sprawdź każdą sekcję.

## 11.5. AI Report Studio

Przykładowy cel:

```text
Opisz liczebność klastrów, najważniejsze różnice pomiędzy grupami,
trzy miary jakości, ograniczenia danych i ryzyka interpretacji.
Nie przedstawiaj klastrów jako oceny osób. Zaproponuj praktyczne
zastosowania segmentacji.
```

Raport zapisuje jawnie:

- czy AI było żądane;
- czy zewnętrzne AI zostało rzeczywiście użyte;
- dostawcę i model;
- czy użyto lokalnego fallbacku;
- przyczynę fallbacku, np. brak klucza API lub błąd providera.

Po **Apply** treść trafia do zwykłych pól raportu. Popraw ją ręcznie i naciśnij **Save parameters**.

Przycisk **Generate complete report design** działa również w trybie `Manual`: jawne kliknięcie uruchamia wtedy lokalny generator deterministyczny bez zewnętrznego API. Tryby `AI preferred` i `AI required` korzystają ze skonfigurowanego providera zgodnie z ich polityką fallbacku.

# 12. Osobne podłączanie inputów i outputów

Połączenia można tworzyć od dwóch stron. Te same operacje są dostępne również w inspektorze klocka: **Ports and connections → Input connections** oraz **Ports and connections → Output connections**.

## 12.1. Connect an input

Użyj, gdy wiesz, który klocek ma otrzymać dane:

```text
wybierz klocek docelowy
→ Connect an input
→ wybierz konkretny input
→ wybierz kompatybilny output
→ Save connection
```

## 12.2. Connect an output

Użyj, gdy chcesz rozprowadzić jeden wynik do kilku odbiorców:

```text
wybierz klocek źródłowy
→ Connect an output
→ wybierz konkretny output
→ zaznacz jeden lub wiele kompatybilnych inputów
→ Save connections
```

Przykład fan-out:

```text
Record Grouping.grouped_dataset
├→ Chart.dataset
├→ Report.datasets
└→ Matching.candidates
```

Dla portu `single` istniejące połączenie trzeba jawnie zastąpić. Dla `multiple` można dodać kilka źródeł.

# 13. Uruchomienie przez Run project

1. W lewym menu projektu wybierz **Run project / Uruchom projekt**.
2. Sprawdź tabelę błędów i ostrzeżeń.
3. Sprawdź **Topological plan**.

Minimalny plan:

```text
1. Tutorial - Data Source
2. Tutorial - Data Model
3. Tutorial - Column Mapping
4. Tutorial - Data Transformation
5. Tutorial - Record Grouping
6. Tutorial - Chart
7. Tutorial - Report
```

## 13.1. Cały projekt

Naciśnij:

```text
Run whole project
```

## 13.2. Tylko raport wraz z prerekwizytami

W sekcji **Run a selected block or flow** wybierz:

```text
Execution target: Tutorial - Report
Execution scope: Selected block only (with prerequisites)
```

Następnie:

```text
Run selected block with prerequisites
```

Ekran pokazuje osobno:

- wymagane prerekwizyty;
- element docelowy;
- aktualne artefakty `READY`, które zostaną ponownie wykorzystane;
- elementy `STALE`, `FAILED` albo bez artefaktów, które zostaną wykonane.

Projekt klasteryzacji nie ma formularza, dlatego nie powinien przejść do `WAITING_FOR_INPUT`.

# 14. Wyniki, raport, dashboard i lineage

Po powodzeniu status projektu powinien wynosić `READY`.

Oczekiwane wyniki:

| Wynik | Oczekiwana wartość |
|---|---:|
| rekordy wejściowe | 229 |
| kolumny po przygotowaniu | 5 |
| braki po transformacji | 0 |
| nowa kolumna | `_group_id` |
| liczba grup | 5 |
| miary jakości | 3 |
| dashboard | co najmniej 4 wykresy |
| raport | bogaty HTML |

Otwórz:

```text
Results, history and dependencies
```

Następnie:

- **Reports** - raport HTML;
- **Charts** - dashboard Plotly;
- **Data** - `grouped_dataset`;
- **Other artifacts / Models** - model grupowania i statystyki;
- **Lineage** - wejścia, wersje, fingerprinty i zależności.

Diagram w raporcie powinien odpowiadać zapisanemu układowi grafu z interfejsu, o ile istnieje poprawny `view.json`.

# 15. Zmiana parametrów i ponowne wykonanie STALE

Przykład: zmiana liczby klastrów z 5 na 4.

1. Wróć do **Edit graph and blocks**.
2. Otwórz `Tutorial - Record Grouping`.
3. Zmień `Number of clusters: 5 → 4`.
4. Naciśnij **Save parameters**.
5. Grouping, Chart i Report powinny otrzymać `STALE`.
6. Przejdź do **Run project**.
7. Naciśnij **Run PENDING and STALE**.

Data Source, Data Model i wcześniejsze aktualne artefakty mogą zostać ponownie wykorzystane.

# 16. Report Quality Preflight i raport evidence-based

Po podłączeniu `grouped_dataset`, `model` i `chart` otwórz klocek Report i przejdź do **Friendly configuration**. Na początku edytora znajduje się sekcja **Report Quality Preflight**. Nie jest to błąd runtime, lecz kontrola jakości konfiguracji raportu.

Preflight sprawdza, czy kluczowe sekcje mają jawne instrukcje rozdzielające:

- **facts / fakty** - wartości możliwe do potwierdzenia w datasecie, modelu, metrykach lub wykresach;
- **interpretations / interpretacje** - możliwe wyjaśnienia, które należy oznaczyć jako hipotezę;
- **risks / ryzyka i ograniczenia** - wpływ danych, preprocessingu, liczby klastrów i stabilności rozwiązania;
- **recommendations / rekomendacje** - działania powiązane z konkretnym dowodem.

Jeżeli tabela wskazuje braki, użyj jednej z dwóch akcji:

```text
Fill missing evidence-based instructions
Replace all instructions with evidence-based preset
```

Pierwsza zachowuje istniejące instrukcje i uzupełnia tylko brakujące sekcje. Druga zastępuje wszystkie instrukcje kompletnym presetem. W normalnej pracy wybierz pierwszą opcję, a potem przejrzyj pola **Sections and titles**, **Editable content** oraz **Evaluator and AI**.

Dla raportu klasteryzacji sprawdź, czy metodologia opisuje:

```text
- źródło i liczbę rekordów;
- mapowania i transformacje;
- cechy grupowania;
- algorytm i liczbę klastrów;
- Silhouette;
- Calinski-Harabasz;
- Davies-Bouldin;
- ograniczenia i ryzyko nadinterpretacji.
```

Każdy wniosek powinien wskazywać dowód. Przykład:

```text
FAKT: Klaster 2 zawiera 47 rekordów.
DOWÓD: grouped_dataset oraz wykres liczebności grup.
INTERPRETACJA: Może to być najczęstszy profil w badanej próbie.
RYZYKO: Wynik zależy od one-hot encoding i liczby klastrów.
REKOMENDACJA: Porównać rozwiązania dla 4, 5 i 6 klastrów.
```

Po poprawie konfiguracji naciśnij **Save parameters** i uruchom sam Report z prerekwizytami. Grouping i Chart zostaną ponownie wykorzystane, jeżeli ich fingerprinty są aktualne.

# 17. Używanie grafu: DRAG, Auto spread, Fit i Center

Węzeł ma wyraźny uchwyt `DRAG` w górnej części karty. Chwyć właśnie ten obszar, aby przesunąć blok. Pozycja jest zapisywana osobno od logiki projektu.

Najważniejsze akcje grafu:

- **Auto spread** - rozkłada warstwy projektu i ogranicza krzyżowanie połączeń;
- **Fit** - dopasowuje cały graf do widoku;
- **Center** - centruje aktualnie wybrany klocek;
- **Connections** - otwiera formularzowy edytor połączeń;
- **Edit selected** - otwiera dedykowany edytor instancji.

`Auto spread` świadomie zmienia położenia. Zwykły rerun lub przejście do `Run project` nie powinno przestawiać ręcznie ułożonych węzłów. Krawędzie zaznaczonego klocka są podświetlane, aby łatwiej zobaczyć upstream i downstream.

# 18. Panel administratora i walidacja dokumentacji

W układzie administratora otwórz:

```text
Configuration
-> System integrity and documentation
```

Panel pokazuje trzy kontrole:

1. **Original UI baseline** - pliki ORIGINAL, APPROVED_CHANGE, UNEXPECTED_CHANGE i MISSING względem `original_ui_manifest`;
2. **Current release integrity** - pliki EXACT, MODIFIED, MISSING i UNTRACKED względem manifestu wydania;
3. **Documentation validation** - dokumenty CURRENT, INVALID, MISSING, OUTDATED, HISTORICAL i UNREGISTERED.

Po ukończeniu tutoriala panel może pokazać zmienne katalogi projektu i odpowiedzi jako stan użytkownika, ale nie powinien traktować ich jako modyfikacji kodu. Jeżeli dokumentacja lub publiczna wersja produktu jest niespójna, administrator zobaczy dokładny plik i przyczynę.

# 19. Statusy, eventy, debug i lokalizacja interfejsu

Najważniejsze statusy:

| Status | Znaczenie |
|---|---|
| `DRAFT` | konfiguracja robocza |
| `PENDING` | oczekuje na wykonanie |
| `RUNNING` | aktualnie wykonywany |
| `READY` | wynik jest aktualny |
| `STALE` | wynik wymaga przeliczenia |
| `WAITING_FOR_INPUT` | oczekiwanie na formularz lub dane użytkownika |
| `BLOCKED` | brak wymaganego wejścia lub błąd prerekwizytu |
| `FAILED` | wykonanie zakończone błędem |
| `ARCHIVED` | element archiwalny |

Eventy i historia wykonania zapisują kluczowe operacje. Nieudane wywołania i walidacje pomocy AI są zapisywane w historii danego klocka.

Wyłączenie debugowania nie wyłącza statusów, eventów, lineage ani komunikatów biznesowych. Wyłącza jedynie zbieranie technicznych wpisów debug.

Interfejs korzysta z centralnego i18n. Język, layout i zakres funkcji mogą zależeć od profilu użytkownika, ale wszyscy pracują na tym samym `ProjectGraph`.

# 20. Najczęstsze problemy

## 20.1. AI dla Grouping: `Invalid JSON value for /algorithm`

Wersja 3.3.52 akceptuje również prosty tekst, np. `KMeans`, i normalizuje go do `kmeans`. Niepoprawne tablice lub obiekty JSON nadal są odrzucane.

## 20.2. `Cannot setitem on a Categorical with a new category (<BRAK>)`

Profilowanie AI, matching i transformacje obsługują teraz brakującą etykietę bez modyfikowania oryginalnej kategorii w miejscu. Gdy błąd wróci, sprawdź, czy używasz dokładnie 3.3.52 i czy nie działa stary proces Streamlit.

## 20.3. Calinski-Harabasz jest pusty

Sprawdź, czy utworzono co najmniej dwie grupy i czy liczba grup jest mniejsza od liczby rekordów. W 3.3.52 wszystkie trzy miary są liczone niezależnie od starego wyboru tylko Silhouette.

## 20.4. `orientation = null`

`null`, pusta wartość i `auto` są normalizowane do `v` albo `h`. Po aktualizacji zapisz parametry Chart i wykonaj go ponownie.

## 20.5. Tabela wykresów i karta szczegółowa pokazują inne dane

Po zmianie w karcie szczegółowej użyj:

```text
Synchronize these detailed parameters with the quick table
```

Następnie zapisz parametry.

## 20.6. Dataset nie jest widoczny w downstream

Sprawdź:

1. czy upstream ma połączenie do właściwego inputu;
2. czy parametry upstream zostały zapisane;
3. czy istnieje aktualny artefakt;
4. czy klocek ma status `BLOCKED` lub `STALE`;
5. użyj **Run selected block with prerequisites**.

## 20.7. Raport twierdzi, że brakuje `_group_id`

Sprawdź selektor **Primary dataset for report and AI**. Raport klasteryzacji powinien wskazywać `Record Grouping.grouped_dataset`, a nie surowy dataset ani `matching_result`. Wersja 3.3.52 zapisuje wybór przez SharedVar i stosuje go identycznie w edytorze, AI oraz runtime.

## 20.8. Projekt zatrzymuje się na zapisie artefaktów lub lineage

Nie uruchamiaj równolegle kilku procesów na tym samym katalogu. Po aktualizacji uruchom jeden Streamlit. Runtime zapisuje wyniki atomowo i powinien kontynuować downstream bez ręcznego odświeżania.

# 21. Lista kontrolna

- [ ] Projekt jest pustym `ProjectGraph`, nie specjalnym typem projektu.
- [ ] Data Source pokazuje 229 rekordów i 5 kolumn.
- [ ] Nagłówek CSV nie jest traktowany jako rekord.
- [ ] Data Model ma poprawne typy, role i nullable.
- [ ] Column Mapping tworzy `age_band` i `education_level`.
- [ ] Data Transformation ma 2 aktywne operacje.
- [ ] Po transformacji liczba braków wynosi 0.
- [ ] Record Grouping używa KMeans i 5 grup.
- [ ] Grouping oblicza Silhouette, Calinski-Harabasz i Davies-Bouldin.
- [ ] Chart otrzymuje `grouped_dataset`.
- [ ] Każdy wykres ma konkretny typ, X/Y, agregację i legendę.
- [ ] Parametry wykresu można zmieniać w tabeli i w karcie szczegółowej.
- [ ] Report otrzymuje `datasets`, `models` i `charts`.
- [ ] `Primary dataset for report and AI` wskazuje `Grouping.grouped_dataset`.
- [ ] Preflight nie pokazuje błędów blokujących.
- [ ] Topological plan zawiera wszystkie 7 kroków.
- [ ] Projekt kończy się statusem `READY`.
- [ ] W `grouped_dataset` istnieje `_group_id`.
- [ ] Raport pokazuje faktyczne użycie AI albo jawny fallback.
- [ ] Diagram raportu odpowiada grafowi projektu.
- [ ] Report Quality Preflight ma status PASS albo wszystkie ostrzeżenia zostały świadomie opisane.
- [ ] Fakty, interpretacje, ryzyka i rekomendacje są oddzielone.
- [ ] Graf jest czytelny po Auto spread, a ręczne pozycje pozostają zapisane.
- [ ] Administrator uruchomił System integrity i Documentation validation.

---

## Dalsza rozbudowa

Po opanowaniu podstaw można rozszerzyć graf:

```text
CSV
→ Data Model
→ Column Mapping
→ Value Mapping
→ Filter
→ Data Transformation
→ Record Grouping
→ Matching
→ Data Join z CRM
→ kilka dashboardów
→ raport AI
→ eksport
```

Najważniejsza zasada pozostaje niezmienna:

> Definicje klocków są niezależne i reusable, a projekt jest wyłącznie grafem ich instancji połączonych typowanymi portami.



---

Dokument przygotowano dla Ankieterm Block Platform 3.3.52. Autor: Edward Szczypka, edward@szczypka.guru.
