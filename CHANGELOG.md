# Changelog

## 3.3.57 - 2026-08-07

- Fixed the sole CI failure: Ruff `I001` import-block formatting in `tests/test_graph_frontend_packaging_3_3_55.py`.
- Confirmed GitHub Actions success for Python 3.11, 3.12 and 3.13 on the hotfix push, pull request and merged `main`.
- Updated public release metadata and current documentation to 3.3.57 while retaining base shell version 2.6.23.
- Rebuilt the clustering tutorial DOCX/PDF from the current Markdown, removed inherited stale 3.3.55 metadata and fixed duplicate captions and page splits.
- Preserved the stable OpenAI ProjectGraph report gallery under `docs/examples/projectgraph_ai_reports_3.3.56`.
- Author: Edward Szczypka; contact: edward@szczypka.guru.

## 3.3.56 - 2026-08-05

- Added 11 documented ProjectGraph reports generated through OpenAI (gpt-4.1-mini).
- Added final report branding, stacked canonical metadata and enlarged monogram.
- Added canonical author/contact in every report.
- Added human-readable visible timestamps without the ISO T separator.
- Updated public package, container and documentation metadata to 3.3.56.
- Author: Edward Szczypka; contact: edward@szczypka.guru.

## 3.3.56 - 2026-07-29

- Added administrator System integrity and documentation panel.
- Added original UI baseline audit using original_ui_manifest and approved-change registry.
- Added current release SHA-256 audit and Documentation validation with CURRENT/OUTDATED/HISTORICAL classification.
- Added administrator-controlled local fingerprint verification for `.env` and other reviewed local files without storing secret contents.
- Added `VERIFIED_LOCAL`, `VERIFIED_LOCAL_OVERRIDE`, `VERIFICATION_STALE` and revocation workflow in the Admin integrity screen.
- Added Report Quality Preflight and evidence-based section instructions.
- Improved graph drag handles, port targeting, edge highlighting and Auto spread layout.
- Replaced stale Stage A branding with Ankieterm Block Platform while retaining base version 2.6.23.
- Added new architecture and step-by-step tutorial documentation.
- Added release-critical localization inventory: explicit About `_tr()` calls, complete EN/PL catalogs and an Admin localization audit.
- Rebuilt package accounting so every active requirement line is classified exactly once and the Total/OK difference is fully explained.
- Preserved the starter BlockLibrary, six base sample ProjectGraphs, four AI LIVE ProjectGraphs and declarative examples in the distribution intended for hands-on testing.
- Corrected AI example semantics: actual provider required, inline provider setup/test, no silent local fallback, and report-template quality explicitly separated from live-model quality.

# 3.3.50 - 2026-07-28

- Dodano deterministyczny wybór głównego datasetu dla Report i AI Report Studio.
- Zsynchronizowano wybór przez istniejący SharedVar bez kopiowania surowych DataFrame.
- Raport klasteryzacji preferuje Grouping.grouped_dataset i zachowuje _group_id.
- Dodano jawny selektor Primary dataset for report and AI.
- Ujednolicono wybór datasetu w podglądzie, AI, wykresach automatycznych i runtime.
- Generate complete report design działa także jako jawnie wywołany lokalny generator w trybie Manual.
- Dodano regresje 3.3.50 dla SharedVar, _group_id i kompletnego projektu raportu.
- Przygotowano czystą dostawę oraz aktualny tutorial bez historycznych instrukcji hotfixów w katalogu głównym paczki.

## 3.3.48 — 2026-07-28

- Canonicalise external AI transformation vocabulary before strict validation and friendly preview.
- Convert `impute_categorical` to `fillna` and `most_frequent` to `mode`.
- Respect explicit requests to remove missing rows by generating `drop_missing_rows`.
- Validate the complete AI proposal before enabling Apply, preventing empty transformation pipelines.
- Support new constant values in Pandas categorical columns.
- Persist generation, validation and Apply failures in block assistance history and EventBus.

## 3.3.47

- usunięto blokujące przepisywanie wejściowych artefaktów na etapie lineage;
- dodano wyliczanie reverse lineage na żądanie;
- callback postępu Streamlit nie może przerwać runtime;
- dodano bezpieczne odzyskanie starszego wykonania przerwanego po zapisaniu outputów;
- dodano testy ciągłości DAG-u i odzyskiwania.

## 3.3.46 — 2026-07-28

- restored direct editing in the multi-chart table;
- added executable AI chart-plan repair and supplementation;
- added per-chart advanced WYSIWYG editors and previews;
- added secret-safe validation for non-ASCII OpenAI header values;
- preserved Unicode support for prompts and generated content.

## 3.3.42 — 2026-07-27

- zastąpiono JSON jako główny podgląd propozycji AI przyjaznymi tabelami dla Column Mapping, Value Mapping i Data Model;
- dodano edycję, selektywne zastosowanie, uzasadnienie, confidence i walidację kolizji przed Apply;
- pełna odpowiedź JSON pozostaje wyłącznie w zwiniętych narzędziach eksperckich;
- Project Workspace obsługuje pojedyncze PermissionError bez wyłączania całego panelu;
- listowanie wydań jest operacją tylko do odczytu i nie tworzy katalogu releases;
- atomowe zapisy JSON ponawiają krótkotrwałe blokady os.replace na Windows;
- zablokowane artefakty i ZIP-y publikacji pokazują diagnostykę oraz możliwość ponowienia.

## 3.3.38 — Responsive artifact persistence and publication lifecycle

- added visible per-output persistence stages and heartbeat updates for multi-output blocks;
- removed durable project fsync from high-frequency percentage ticks while retaining durable state transitions;
- made artifact payload writes atomic and recorded payload size plus persistence duration;
- rejected concurrent duplicate executions of the same project in one application process;
- retained project revisions, reusable-definition publication and exact output publication from 3.3.37.

## 3.3.40 — 2026-07-27

### Pewne wyłączanie debugowania

- usunięto wymuszanie debugowania na początku każdego rerunu Streamlit;
- trwałe `debug.active` jest stosowane przed renderowaniem menu i paneli;
- wyłączenie zatrzymuje bufor UI, logger `app.debug`, notatki debug oraz `widget_audit.jsonl`;
- dodano jawne wymuszenie administracyjne `ANKIETERM_DEBUG_FORCE=1`;
- statusy, eventy, lineage i historia uruchomień pozostają niezależne.

## 3.3.37 — Project, block and output publication

- added explicit DRAFT/PUBLISHED/ARCHIVED lifecycle and PRIVATE/INTERNAL/PUBLIC visibility for ProjectGraph releases;
- added immutable project revision snapshots with release labels, notes, authors, saved graph layout and artifact manifests;
- added publication history, portable release ZIP downloads and restore-as-draft including the saved view;
- exposed reusable-definition publication and exact output-artifact publication from the project block editor;
- fixed PINNED output publication so later runs cannot silently advance its artifact; LATEST outputs continue to track new runs.

## 3.3.36 — Record Grouping Studio, AI compatibility and persistent graph positions

- restored a native user-friendly Record Grouping Studio with algorithms, distances, preprocessing and quality metrics;
- added one grouping engine shared by preview and runtime;
- retried OpenAI structured requests without `temperature` when the selected model explicitly rejects it;
- fixed graph dragging so the SVG element keeps pointer capture and the final position is committed;
- atomically merged moved node positions into `view.json` and marked deliberate positions as manual.

# Changelog

## 3.3.39 — 2026-07-27

- dodano jawny wybór metody wsparcia do każdego natywnego klocka: ręcznie, lokalnie deterministycznie, AI preferowane albo AI wymagane;
- dodano domyślną politykę AI projektu i możliwość jawnego nadpisania jej przez każdą instancję;
- AI generuje wyłącznie przeglądalną propozycję zmian, która wymaga zastosowania do szkicu i zwykłego zapisu parametrów;
- dodano poziomy prywatności kontekstu: schemat, kompaktowy profil oraz jawny opt-in dla pięciu przykładowych rekordów;
- ujednolicono tryby dla filtrów NL, formularzy, wykresów i Report Design Studio;
- tryb AI required nie wykonuje cichego fallbacku, a AI preferred zapisuje jego przyczynę;
- raport może jawnie dopuścić AI podczas runtime; pozostałe algorytmy wykonują się deterministycznie;
- graf i przyjazne podglądy pokazują efektywny tryb oraz ostatnie źródło wsparcia;
- uzupełniono i18n PL/EN, testy oraz dokumentację.

## 3.3.36 — 2026-07-27

### Record Grouping Studio

- przywrócono pełny, natywny edytor grupowania zamiast konfiguracji dostępnej wyłącznie przez JSON;
- dodano KMeans, MiniBatch KMeans, Agglomerative, DBSCAN, BIRCH i opcjonalny PyCaret;
- dodano parametry algorytmów, odległości, preprocessing, wybór cech, skalowanie i miary jakości;
- dodano automatyczny wybór liczby grup oraz rzeczywisty podgląd przed zapisem;
- preview i runtime korzystają z jednego silnika grupowania.

### Zgodność AI

- model OpenAI odrzucający `temperature` jest automatycznie ponawiany bez tego parametru;
- poprawka obejmuje strukturalne projektowanie wykresów i automatyczną lokalizację interfejsu;
- niepowiązane błędy API nadal są raportowane bez ukrywania.


## 3.3.35 — 2026-07-27

- uzgodniono `view.json` z kanonicznym `ProjectGraph` przy każdym otwarciu projektu;
- przywracane są węzły obecne w drzewie, ale brakujące na płótnie;
- naprawiono historyczne i nowo powstałe nakładanie się węzłów;
- automatyczny układ korzysta ze stabilnej kolejności dodawania instancji;
- dodawanie i duplikowanie zapisuje od razu kompletny, bezkolizyjny widok;
- gest przeciągnięcia nie jest już nadpisywany przez następujące zdarzenie `click`;
- opóźniony zapis viewportu nie może nadpisać nowszych ręcznych pozycji;
- istniejące niekolidujące współrzędne użytkownika pozostają bez zmian;
- podniesiono format prezentacji grafu do `layout_version = 3`.

## 3.3.34 - 2026-07-26

- dodano jawne informacje o użyciu AI, fallbackach i metodach lokalnych;
- raport wskazuje brak API key/modelu i błąd dostawcy bez zapisywania sekretów;
- diagram w raporcie korzysta z zapisanego widoku edytora graficznego;
- dodano aktualny tutorial klasteryzacji z uruchamianiem przez Run project i prerekwizyty.

## 3.3.33 — 2026-07-26

- Replaced embedded chart iframes in the project Results gallery with native full-width Plotly rendering.
- Added one-chart and vertical-stack display modes for multi-chart artifacts.
- Added an explicit chart height setting and readable margins for legends and axis labels.
- Removed nested card scrollbars from portable HTML dashboards and added responsive one-column fallback.
- Made chart artifact labels business-friendly and moved technical metadata into an optional details section.
- Changed the Chart editor preview to one full-width visualization per row.

## 3.3.32 — 2026-07-26

- Split project connection editing into independent **Connect an input** and **Connect an output** workflows.
- Added per-port input and output editors for every selected block.
- Added atomic multi-source binding for `multiple` input ports such as `Data Join.datasets`.
- Added output fan-out so one result can feed several downstream inputs in one operation.
- Added explicit confirmation before replacing an occupied single input.
- Allowed unconfigured Data Sources to be wired while designing the graph; runtime still enforces saved configuration.
- Reworked the add-block wizard to choose source output and target input in separate controls.
- Rewrote and visually verified the clustering-report manual against the 3.3.32 interface.

## 3.3.31 — 2026-07-26

- Added semantic legends for categorical colours and series.
- Numeric group identifiers such as `_group_id` are rendered as discrete named categories.
- Added titled continuous colour bars for numeric scales.
- Added legend visibility, position and colour-interpretation controls.
- Preserved legend settings in multi-chart dashboards and report exports.

## 3.3.30 — 2026-07-26

- Added one visible Guided Report Setup for datasets, charts, models, forms and texts.
- Added safe report-type presets with a preserve-manual-text mode.
- Added deterministic connection recommendations for clustering, matching, survey, data-quality and operational reports.
- Added atomic multi-connection updates and a normal reusable Chart creation shortcut.
- Kept the complete manual Ports and connections editor for advanced wiring.
- Rewrote and visually verified the step-by-step clustering-report manual against the current interface.

## 3.3.29 — 2026-07-26

- Added an editable connection manager directly in every block's **Ports and connections** tab.
- Added explicit Report input binding for datasets, charts, models, forms and text artifacts.
- Added high-level report types, including clustering, matching, survey, data-quality and operational reports.
- Reworked Data Transformation quick actions into a readable responsive grid.
- Narrowed the Project Tree column and enlarged the dedicated block editor area.
- Rewrote the simple clustering-report tutorial to match the current interface.

## 3.3.28 — 2026-07-26

- Rozbudowano `Data Transformation` do natywnego, operacyjnego Data Transformation Studio.
- Dodano pełne `fillna`: stała, zero, pusty tekst, średnia, mediana, moda, min/max, forward/backward fill i interpolacja.
- Dodano grupowane statystyki, limity wypełnienia i kolumny `*_was_missing`.
- Dodano czyszczenie tekstu, konwersje typów i dat, operacje numeryczne, kolumny wyliczane, sortowanie, deduplikację oraz wybór/usuwanie kolumn.
- Podgląd i runtime korzystają z tego samego silnika i zapisują audyt każdego kroku.
- Dodano szybkie akcje, automatyczny plan braków oraz podgląd Before/After i profil jakości danych.

## 3.3.27 — 2026-07-25

### Value Mapping na kolumnach kategorycznych

- naprawiono błąd `Cannot setitem on a Categorical with a new category`;
- podgląd edytora i runtime rozszerzają domenę kategorii przed przypisaniem nowej etykiety;
- dla niezgodnych typów rozszerzeniowych wynik jest bezpiecznie poszerzany do `object`;
- mapowanie działa od razu po otwarciu edytora, bez wcześniejszego uruchamiania projektu i ponownego wejścia do panelu;
- dodano diagnostykę zmian dtype oraz testy regresyjne kategorii, wartości pustych i nullable integers.

# Changelog

## 3.3.26 — 2026-07-25

- Naprawiono natychmiastowe przekazywanie nazw kolumn z Column Mapping do Value Mapping.
- Dodano trwały szkic mapowań podczas rerunów Streamlit.
- Zmiana wartości docelowej automatycznie tworzy mapowanie.
- Dodano migrację mapowań wartości po zmianie nazwy kolumny.
- Plan wykonania pokazuje i uruchamia wymagane poprzedniki na podstawie konfiguracji i artefaktów wejściowych.
- Rozdzielono konfigurację efektywną od lokalnego override w narzędziach eksperckich.


## 3.3.25 — 2026-07-25

- Naprawiono respektowanie opcji nagłówka CSV w podglądzie Data Source.
- Ujednolicono import plików w podglądzie, Data Modelerze i runtime.
- Dodano podgląd rzeczywistych danych w Data Modelerze przed pierwszym uruchomieniem.
- Dodano diagnostykę ścieżki/importu i awaryjne odtworzenie kolumn z `detected_schema`.
- Dodano testy na dokładnych plikach przykładowych V1 i V2.

## 3.3.24 — 2026-07-25

- pinned block-removal requests to the exact instance id and reviewed graph revision;
- rejected delayed confirmations after any intervening structural change;
- verified durable removal and incident-edge cleanup before reporting success;
- reconciled graph view positions with the canonical ProjectGraph on every project open;
- cleared stale Streamlit selector state after structural mutations;
- retained direct Data Source creation without a pre-existing reusable definition;
- retained the explicit Data Join (2..N datasets) → Data Model (one assembled dataset) workflow.


## 3.3.23 — 2026-07-25

- rozdzielono odpowiedzialność Data Model (jeden dataset: typy, role, schema) od Data Join (2..N datasetów);
- dodano atomowe wstawienie Data Join przed Data Model z zachowaniem istniejącego wejścia;
- dodano tworzenie i podłączanie nowego Data Source bezpośrednio z edytora JOIN;
- dodano czytelne diagramy i komunikaty w edytorach Data Model oraz JOIN;
- dodano regresje przepływu wieloźródłowego.

## 3.3.22 — 2026-07-25

- dodano tworzenie nowego klocka bez wcześniejszej reusable definition; definicja v1 powstaje automatycznie;
- kreator Add domyślnie oferuje nowy typ klocka oraz dodanie bez połączenia, przed lub za zaznaczonym węzłem;
- uproszczono potwierdzenie Remove do jawnych przycisków Usuń/Anuluj;
- usunięcie czyści krawędzie i oznacza wyłącznie rzeczywisty downstream jako STALE;
- dodano regresje 3.3.22 dla Data Source, tworzenia połączonego węzła, rollbacku oraz usuwania.

## 3.3.21 — 2026-07-25

- naprawiono natychmiastowy powrót edytora do pierwszego klocka po wybraniu innej instancji w grafie, drzewie albo selektorze;
- kanoniczny wybór `SelectionCoordinator` jest synchronizowany do stanu widżetu Streamlit przed renderowaniem selektora, zamiast pozwalać starej wartości widżetu nadpisać nowszy wybór;
- zmiana selektora używa callbacka `on_change`, który aktualizuje wybór przed właściwym rerunem i nie wywołuje dodatkowego, konkurencyjnego rerunu;
- ostatni jawnie wybrany klocek jest pamiętany osobno dla każdego projektu, więc chwilowe wyczyszczenie zaznaczenia płótna nie przełącza edytora na pierwszy krok;
- modalny edytor jest przypięty do konkretnego `instance_id` i nie może zostać podmieniony przez spóźniony callback tła;
- frontend grafu traktuje `selected_node_id` z backendu jako dokładny stan, także gdy zaznaczenie ma zostać wyczyszczone;
- dodano regresję 3.3.21 dla synchronizacji graf ↔ drzewo ↔ selektor ↔ dedykowany edytor.

## 3.3.20 — 2026-07-25

- gotowe projekty przykładowe są bezpośrednio edytowalne w widokach grafu oraz tabeli/drzewa, bez obowiązkowego tworzenia kopii roboczej;
- przyciski `Dodaj` i `Edytuj` zawsze otwierają rzeczywisty kreator lub dedykowany formularz w głównym obszarze, więc nie zależą od opóźnionego callbacka okna modalnego;
- kliknięcie węzła grafu nadal może otworzyć duży, właściwy dla typu klocka edytor;
- graf nie może już zmieniać języka aplikacji ani odtwarzać starego języka po spóźnionym callbacku;
- w interfejsie angielskim wbudowane projekty, instancje i definicje otrzymują angielskie etykiety prezentacyjne, bez modyfikowania kanonicznych danych JSON;
- angielski interfejs korzysta bezpośrednio z angielskiego tekstu źródłowego, więc uszkodzony lub automatycznie uzupełniony katalog nie może podmienić go na polski;
- poprawiono angielskie etykiety profili edytorów, podglądów konfiguracji, menu biblioteki i projekcji grafu;
- dodano regresję 3.3.20 dla bezpośredniej edycji przykładów, trwałego `Add/Edit` i izolacji języka.

## 3.3.19 — 2026-07-25

- naprawiono działanie `Dodaj` przez modalny kreator i automatyczne otwieranie edytora nowej instancji;
- chronione szablony nie pokazują już pozornie aktywnych operacji modyfikujących graf;
- dodano bezpośrednie akcje tworzenia kopii roboczej do edycji lub dodawania klocka;
- przywrócono możliwość zmiany parametrów bez zmaterializowanego wejścia;
- dodano konfigurację ręczną Value Mapping, Filter i JOIN;
- dodano widoczne przyciski zapisu nad i pod dedykowanym formularzem klocka;
- dodano regresję 3.3.19 dla zapisu parametrów, dodawania klocka i trybu konfiguracji bez danych.

# 3.3.18 — user-friendly project block editing

- clicking a project node opens the dedicated editor for that block type;
- the project tree no longer exposes a narrow vertical `Edit` button;
- read-only block details use business tables and summaries instead of raw JSON;
- raw instance JSON is hidden behind an explicit expert-mode checkbox;
- project-structure actions are presented in a readable full-width toolbar;
- credentials are masked in generic configuration previews.

# 3.3.17 — visible project-structure editing

- Added an always-visible Project structure editor above the large graph canvas.
- Added direct Add, Edit, Connect, Duplicate and Remove actions in both graphical and non-graphical project editing.
- Added atomic insertion of a reusable block before or after the selected block with typed port validation.
- Added dependency-depth project outline, validation reasons and removal impact preview.
- Added Add/Connections/Edit/Duplicate/Remove controls and Insert/Delete keyboard shortcuts to the graph component.
- Added Polish translations and a step-by-step project editing manual.

# 3.3.16 — immediate response receipt and test-response database

- The Saved responses metric updates immediately after the durable response write, before downstream processing.
- Added a self-healing per-publication response count index.
- Added real/test response counters, bulk CSV/JSON/JSONL import and packaged synthetic datasets.
- Added explicit collector option include_test_responses; test records remain opt-in.
- Added visible Add block / Duplicate actions and an empty-project onboarding action in the graph editor.

# Changelog

## 3.3.15 — 2026-07-24

- Naprawiono przypadek, w którym po wysłaniu formularza formularz znikał, ale projekt nadal pozostawał w `WAITING`.
- Wysłana odpowiedź jest jawnie wiązana z dokładnym wykonaniem oczekującym i przekazywana do kontynuacji.
- Powtórne kliknięcia `Uruchom` współdzielą jedną aktywną bramkę formularza zamiast tworzyć kilka oczekujących wykonań.
- Starsze zduplikowane bramki dla tego samego Kolektora są zamykane po udanym wznowieniu i nie wracają po rerunie Streamlit.
- Wznowienie jest idempotentne dla podwójnego callbacka submit.

## 3.3.14 — 2026-07-24

- Bezpośrednia edycja zaznaczonego węzła z grafu i jawne obszary Graf / Edytor / Połączenia.
- Wymagany formularz jest renderowany bezpośrednio przy `WAITING_FOR_INPUT` z trwałej publikacji lub migawki wykonania.
- Wektorowe dopasowanie, jedno skanowanie wersji artefaktów i szczegółowy postęp fazy zapisu.
- Szybsza budowa lewego menu dzięki diagnostyce zbiorczej i cache repozytorium.
- Kolorowe style wykresów oraz bezpieczny statyczny rendering raportów przez Matplotlib Agg.

## 3.3.13 — 2026-07-24

- Interaktywna pauza i wznowienie projektów przy formularzu.
- Pierwsza wstępna ocena pracy z obowiązkową weryfikacją człowieka.
- Widoczne raporty HTML, galerie wykresów i AI Report Studio.
- Wielowykresowe, stylowane dashboardy w przykładach.
- Przyczyny i działania naprawcze dla statusu wymagającego uwagi.
- Poprawiona serializacja raportów i diagnostyki wykresów.

## 3.3.9 — 2026-07-23

- uruchomienie pojedynczego klocka oraz fragmentu przepływu automatycznie dołącza wymagane zależności upstream;
- zależności `READY` z istniejącymi artefaktami są ponownie używane, a elementy `STALE`, `PENDING`, `FAILED`, `BLOCKED` lub bez artefaktu wykonywane przed celem;
- przeliczenie wcześniejszego klocka propaguje wykonanie przez wymagane klocki pośrednie;
- brak publicznego albo przypiętego artefaktu z innego projektu jest pokazywany jako czytelna blokada zamiast niejawnego uruchamiania obcego projektu;
- ekran `Uruchom projekt` jest wykonawczy i tylko do odczytu;
- edycja grafu oraz edycja tabelaryczna/formularzowa są osobnymi sąsiednimi pozycjami w lewym menu projektu;
- dodano podgląd dokładnego planu, rozróżnienie celu, wykonywanych zależności i ponownie używanych artefaktów;
- częściowe wykonanie zwraca artefakty wybranego końca planu, nie nadpisując kanonicznego wyniku pełnego projektu.

## 3.3.8 — 2026-07-23

- dodano natywny formularz na żywo dla artefaktów `form_publication`;
- formularz jest widoczny po uruchomieniu projektu oraz w podmenu wybranego projektu;
- dodano atomowy, projektowy magazyn odpowiedzi i integrację z Kolektorem odpowiedzi;
- przywrócono pełne funkcje projektu w lewym menu: przegląd, graf, formularze, run, wyniki, lineage i mapa;
- dane demonstracyjne Kolektora są fallbackiem, a prawdziwe odpowiedzi mają pierwszeństwo;
- poprawiono obsługę publikacji formularza używanej między projektami.


## 3.3.7 — 2026-07-23

- corrected graph-node output counts to use declared output ports rather than existing artifacts;
- added separate materialized-artifact, consumer, reusable-definition usage and cross-project usage metrics;
- localized the new node counters and enlarged cards without changing the canonical ProjectGraph;
- retained project selection in the existing left application menu and the full-width project body.

## 3.3.6 — 2026-07-23

- faktycznie zapisane projekty są dynamicznymi pozycjami istniejącego lewego menu;
- `ProjectWorkspacePanel` nie renderuje drugiego katalogu projektów w body;
- cała szerokość body jest przeznaczona dla wybranego `ProjectGraph`;
- osobne trasy menu służą do tworzenia i importu projektu;
- po utworzeniu, imporcie lub duplikowaniu nowy projekt jest automatycznie wybierany w menu;
- usunięto osobną statyczną pozycję „Uruchom aktywny projekt”;
- dodano testy odświeżania dynamicznego menu i braku powielonych liczników.

## 3.3.5 — 2026-07-23

- Jeden Project workspace zamiast osobnych ekranów All/Ready/Templates/Constructor.
- Faktyczne zapisane projekty widoczne w katalogu wraz ze statusem zdrowia.
- Tworzenie pustego projektu albo kopii roboczej z gotowego wzorca.
- Edycja metadanych bez zmiany rewizji grafu.
- Duplikowanie, import, eksport, archiwizacja, przywracanie i kontrolowane usuwanie.
- Blokada usuwania projektów wykorzystywanych przez inne projekty.
- Chroniony tryb uruchamiania gotowych projektów.
- Historia uruchomień, artefakty, wyjścia publiczne i zależności w jednym widoku.
- Dwa gotowe projekty dopasowania klienta na danych CSV bez kolumny zgody.
- Zachowane poprawki ReportConfig.visualizations i powtarzających się nazw kolumn.

# 3.3.2 — 2026-07-22

- rozdzielono w menu bocznym tworzenie i edycję istniejących elementów dla wszystkich 18 kategorii Biblioteki klocków;
- zwinięta etykieta kategorii pokazuje liczbę faktycznych zapisanych definicji oraz liczbę elementów wymagających uwagi;
- gałąź `Edytuj istniejące` jest pierwsza i zawiera gotowe elementy odczytane z `LibraryRepository`;
- kliknięcie konkretnej pozycji przekazuje `selected_definition_id` i otwiera dedykowany edytor bez uniwersalnego formularza pośredniego;
- katalog startowy zawiera 32 gotowe definicje obejmujące wszystkie kategorie i cztery projekty kończące się statusem READY;
- dodano `PotentialInputCatalog`: realne źródła, artefakty projektowe, zgodne wyjścia klocków oraz kontraktowe fixtures dla niezależnych testów;
- wszystkie 32 definicje przeszły niezależny smoke test; wszystkie 48 portów wejściowych mają wybieralne wejście;
- szkice użytkownika są uwzględniane w dynamicznym menu bez restartu aplikacji;
- bramka rdzenia: 174 testy zaliczone, 1 opcjonalny test AI pominięty; weryfikator architektury: PASS.

# 3.3.1 — 2026-07-22

- przykłady przeniesione z kodu do bezpiecznego katalogu JSON/YAML;
- zwinięta nawigacja kategorii z definicjami i prawym edytorem;
- status `DO POPRAWY` propagowany z rzeczywistych użyć projektu;
- jawne selektory datasetów dla filtrów i pozostałych klocków danych;
- niekonfigurowalne szablony źródeł wyłączone z selektorów wykonawczych;
- JOIN i kreator połączeń pokazują wyłącznie poprawne wejścia;
- jawny kreator pytań w Form schemas;
- płynne przewijanie, centrowanie i zoom pionowego grafu.

# Historia zmian

## Block Platform 3.3.1 — 2026-07-22

- Przeniesiono 19 przykładowych definicji i 4 przykładowe projekty z kodu Pythona do deklaratywnego katalogu JSON/YAML.
- Biblioteka klocków działa jako domyślnie zwinięte menu master–detail z dynamiczną listą zapisanych definicji.
- Dodano widoczne oznaczenia `DO POPRAWY` na podstawie rzeczywistych użyć `STALE`, `FAILED` i `BLOCKED`.
- Dodano wybór prawdziwego wejściowego datasetu dla filtrów i innych klocków danych oraz atomową operację zastępowania wejścia.
- Przebudowano formularzowy edytor połączeń tak, aby pokazywał wyłącznie zgodne, niecykliczne połączenia i jeden komunikat błędu.
- Rozszerzono Form Schema o karty pytań, szablony i edycję zbiorczą.
- Dodano płynne przewijanie, przeciąganie, zoom i skróty klawiaturowe w pionowym edytorze grafu.

## Block Platform 3.3.0 — 2026-07-22

- usunięto warstwę zgodności Block Platform 3.0–3.2, mosty do starych paneli, `BlockDefinition.adapter`, `full_tools` i `legacy_*`;
- wprowadzono ścisłe kanoniczne kontrakty Pydantic dla każdej wbudowanej implementacji;
- każdy klocek ma osobną natywną klasę edytora; wspólna klasa nie zawiera logiki biznesowej;
- zachowano bezpośrednie użycie sprawdzonych usług: detekcji źródeł, Condition Tree, SQL/NL, Value Explorer, AI, wykresów i raportu HTML;
- filtr wykonuje wyłącznie kanoniczne drzewo, JOIN wymaga jawnych datasetów i kluczy, a formularz używa jednego schematu pól;
- dodano narzędzie czystego resetu z backupem, bez migracji starego stanu;
- utrzymano duży pionowy graf i pełną edycję niegraficzną.

## Block Platform 3.2.4 — 2026-07-22

- wprowadzono jawny Bridge między klasą konkretnego klocka a implementacją jego edytora;
- dodano adaptery dla oryginalnych narzędzi Ankieterma oraz osobne adaptery dla nowych domen platformy;
- dodano dekoratory izolacji konfiguracji, kontraktu wejść, wymaganych danych i granicy błędu;
- każdy wbudowany typ klocka zachowuje osobną klasę edytora i własne funkcje domenowe;
- oryginalne przepływy Ankieterma są głównym edytorem źródeł, mapowania schematu, mapowania wartości i formularzy;
- filtr nadal korzysta bezpośrednio z `RichFilterWorkspace` (Tree, SQL, NL i Value Explorer);
- edytory definicji i instancji korzystają z tego samego kontraktu i zapisują stan wyłącznie do definicji lub `ProjectGraph`;
- skrócono katalogi robocze natywnych edytorów przez stabilne identyfikatory SHA-256 i dodano bezpieczny fallback katalogu tymczasowego;
- zachowano poprawki 3.2.3: widoczne źródła danych, dedykowany JOIN, poprawkę filtra i pionowy graf.

## Block Platform 3.2.3 — 2026-07-22

- zastąpiono funkcjonalnie uniwersalny dispatcher 19 konkretnymi klasami edytorów dziedziczącymi po wspólnym `BaseBlockEditor`;
- przy „No data source” pokazano wszystkie reusable źródła i dodano bezpośrednie akcje użycia oraz podłączenia;
- Value Mapping pokazuje pochodzenie wejścia, realne wartości i liczebności oraz obsługuje mapowanie `<NULL>`;
- JOIN ma osobny edytor krokowy i respektuje wybrany bazowy dataset podczas wykonania;
- naprawiono `FilterPreview.selected` → `FilterPreview.frame`;
- skrócono katalogi robocze edytorów, usuwając `WinError 3` powodowany długością ścieżki;
- przełączono automatyczny layout, Mermaid, DOT, SVG i porty przeglądarkowe na przepływ pionowy;
- dodano jednorazową migrację poziomych widoków bez zmiany logiki projektu;
- dodano 11 testów regresyjnych; deklarowana pełna bramka wydania obejmuje 267 testów.

## Block Platform 3.2.2 — 2026-07-22

- usunięto podwójne renderowanie drzewa projektu powodujące `StreamlitDuplicateElementKey` na ekranie „Run project”;
- przeniesiono preflight, plan topologiczny i przyciski uruchamiania nad duże płótno;
- ustabilizowano wybór trybu grafu przez zwykłe wartości tekstowe i kontrolkę odporną na rerun;
- dodano test interfejsu klikający „Run whole project” i sprawdzający status READY, zapis uruchomienia, artefakty oraz raport HTML;
- pełna bramka wydania obejmuje 256 testów w pięciu izolowanych procesach.

## Block Platform 3.2.1 — 2026-07-22

- usunięto współbieżny `FileExistsError` podczas inicjalizacji przykładów w Bibliotece klocków;
- źródło danych jest tworzone domyślnie przez upload z autodetekcją CSV, podglądem i inferencją typów;
- przywrócono rzeczywiste pełne narzędzia Ankieterma dla źródeł danych i mapowania wartości;
- ukryto puste karty „Full Ankieterm tools” dla typów bez kompletnego adaptera;
- rozdzielono pamięć wyboru definicji według kategorii Biblioteki klocków;
- zabezpieczono menu przed opóźnionymi callbackami przełączającymi „Gotowe projekty” i „Szablony”;
- dodano testy regresyjne, a pełna bramka wydania obejmuje 254 testy.

## Block Platform 3.2.0 — 2026-07-22

- zachowano jeden generyczny model projektu `ProjectGraph` oraz globalną bibliotekę wersjonowanych klocków;
- dodano duże płótno projektu (domyślnie 1040 px) i równorzędny tryb bez grafiki: tabela, drzewo, formularze oraz edycja połączeń;
- dodano przyjazne edytory wszystkich wbudowanych klocków; JSON pozostaje opcjonalnym trybem eksperckim;
- przywrócono pełny filtr Ankieterma: Condition Tree, Value Explorer, SQL, język naturalny i ich dwukierunkową synchronizację;
- rozszerzono JOIN o 2..N datasetów, różne klucze lewe/prawe, sufiksy, walidację relacji i podgląd;
- ponownie podłączono AI Ankieterma do formularzy, rekomendacji wykresów, planowania raportów i narracji z fallbackiem lokalnym;
- przywrócono jawne, edytowalne tytuły sekcji raportu oraz bogaty generator HTML z wykresami, grafem i lineage;
- poprawiono kolejność języków i ochronę przed zmianą języka przez spóźniony callback komponentu grafu;
- dostarczono cztery gotowe projekty, dwa zestawy danych, eksporty i bogate raporty HTML;
- wynik walidacji źródeł: 248/248 testów PASS w czterech izolowanych partiach.

## 2.6.23 — 2026-07-16

- naprawiono regresję, przez którą wynik komponentu drzewa mógł przerwać przebieg przed obsługą przycisku NL lub SQL;
- commit wizualnego drzewa jest odraczany do końca renderowania wszystkich metod tworzenia filtra;
- operacje NL, SQL, Value Explorer i zapisane filtry mają pierwszeństwo przed oczekującą wartością komponentu;
- przyciski NL i SQL są zawsze klikalne, a puste pole jest walidowane po kliknięciu;
- jedno kliknięcie po wpisaniu tekstu ponownie generuje Tree, SQL i aktywną selekcję;
- zachowano etapową edycję drzewa bez rerun aż do `Zastosuj zmiany`;
- dodano test odtwarzający konflikt wyniku komponentu z kliknięciem NL w tym samym przebiegu;
- zachowano autorstwo: Edward Szczypka, edward@szczypka.guru.

## 2.6.22 — 2026-07-15

- przebudowano frontend bogatego drzewa warunków na model szkic → jawne zastosowanie;
- edycja pola, operatora, wartości i grupy nie wywołuje już automatycznego rerun Streamlit;
- dodano `Zastosuj zmiany`, `Odrzuć zmiany szkicu` i `Wyczyść szkic`;
- SQL, opis naturalny, Value Explorer i aktywna selekcja aktualizują się dopiero po zatwierdzeniu;
- dodano wersjonowanie seeda i konfiguracji komponentu;
- zachowano awaryjny tryb zgodności i ochronę przed starymi callbackami;
- dodano tłumaczenia oraz audyt nowych tekstów przez `_tr()`;
- dodano testy kontraktu skompilowanego frontendu i Streamlit AppTest trybu etapowego;
- zachowano autorstwo: Edward Szczypka, edward@szczypka.guru.

## 2.6.21 — 2026-07-15

- przywrócono pełne pokrycie stabilnych tekstów interfejsu przez `_tr()`;
- dodano tłumaczone etykiety opcji bez zmiany surowych wartości technicznych;
- rozszerzono audyt i18n o zakładki, Markdown, opcje wrapperów i kolumny edytorów;
- zsynchronizowano angielski katalog źródłowy z kodem i layoutami;
- brak działającego AI pozostawia angielski fallback i nie zapisuje fałszywego tłumaczenia;
- odrzucono skopiowane angielskie odpowiedzi modelu i wyniki uszkadzające placeholdery;
- dodano dokumentację i testy regresyjne mechanizmu automatycznej translacji;
- zachowano autorstwo: Edward Szczypka, edward@szczypka.guru.

## 2.6.20 — 2026-07-15

### Style i wzorce raportów

- dodano centralny rejestr dziesięciu stylów raportów;
- HTML i DOCX rzeczywiście wykorzystują wybrany styl;
- dodano styl publiczny, warsztatowy, techniczny, narracyjny, operacyjny, akademicki i one-page;
- galeria zawiera 16 edytowalnych wzorców raportów;
- dodano profile komunikacji, operacji i moderatora warsztatu;
- selektory stylu korzystają z jednego rejestru i pokazują opis zastosowania;
- zachowano zgodność starszych wzorców przez normalizację stylu do `professional`.

### Autorstwo i metadane wydania

- dodano centralne dane autora: Edward Szczypka, `edward@szczypka.guru`;
- panel `About` pokazuje autora, kontakt, wersję i datę wydania;
- metadane autora zapisano w `pyproject.toml`, `CITATION.cff`, `config/app_metadata.json`, Dockerfile i Docker Compose;
- raporty rozróżniają autora raportu od autora oprogramowania;
- HTML, Markdown, DOCX, XLSX, PDF i `manifest.json` otrzymują informację o oprogramowaniu i autorze.

### Dokumentacja

- dodano kompletny manual 2.6.20;
- dodano katalog możliwości systemu i przewodnik po interfejsie;
- dodano dokumentację stylów, galerii i scenariuszy end-to-end;
- rozszerzono dokumentację ankiet, źródeł, Data Modelera i raportów;
- dodano automatyczną kontrolę objętości, wymaganych tematów i linków Markdown.

## 2.6.19 — 2026-07-15

### Jednolity kontrakt danych

- ankiety i importowane CSV korzystają z tego samego płaskiego kontraktu tabeli źródłowej;
- kopia odpowiedzi ankietowych ma nazwy biznesowe/źródłowe zamiast domyślnych `q_*`;
- Schema mapping pokazuje realne pytania, typy i przykładowe wartości;
- pola techniczne są oddzielone i domyślnie ukryte;
- definicja ankiety nie jest traktowana jako tabela odpowiedzi;
- Value mapping, Data Modeler, Profiling, Filters, Charts i Reports korzystają z jednego loadera;
- stare `question_id` pozostają aliasami zgodności;
- starsze kopie `q_*` i błędne powiązania są automatycznie odtwarzane z SQLite;
- dodano testy kontraktu, migracji oraz Streamlit AppTest Schema mapping.


## 2.6.18 — 2026-07-15

### Nazwy kolumn ankietowych

- dodano lokalny generator krótkich nazw biznesowych i pełnego `snake_case`;
- dodano opcjonalne dopracowanie przez OpenAI/Ollama z lokalnym fallbackiem;
- dodano edytowalny, walidowany słownik `question_id → column_name`;
- zapisane nazwy są propagowane do datasetu, Data Modelera, filtrów, wykresów, raportów i eksportu;
- fizyczne identyfikatory pytań pozostają stabilnymi aliasami.

### Eksport CSV

- dodano zakres all/real/test;
- dodano tryby nagłówków business/question/physical;
- dodano separator przecinek/średnik/tabulator i UTF-8/UTF-8-BOM;
- dodano opcjonalne metadane i one-hot;
- dodano pobieranie słownika kolumn;
- dodano atomowy zapis kopii w `.workflow/studio/exports/<survey_id>/`;
- pusty eksport zachowuje nagłówek.

### Syntetyczne dane testowe

- dodano generator zgodny z typami i walidacją pytań;
- dodano seed, profile, udział braków i zakres dat;
- dodano podgląd bez zapisu;
- dodano pola `is_test` oraz `metadata_json`;
- dodano bezpieczne zastępowanie i usuwanie wyłącznie rekordów testowych;
- historyczne odpowiedzi migrują z `is_test = 0`.

### Testy i dokumentacja

- dodano testy generatora nazw, CSV, danych testowych i migracji SQLite;
- dodano Streamlit AppTest nowych narzędzi;
- rozszerzono manual, katalog funkcjonalności, dokumentację ankiet, źródeł i Data Modelera.

## 2.6.17 — 2026-07-15

### Źródła i datasety

- rozdzielono interfejs zarejestrowanych źródeł od kreatora dodawania źródła;
- źródło ankietowe pokazuje faktyczne odpowiedzi, a nie definicję ankiety;
- brakująca kopia analityczna odpowiedzi jest odtwarzana z SQLite;
- aktywacja źródła synchronizuje aktywny dataset;
- Data Modeler przełącza wejście po zmianie aktywnego źródła;
- walidacja synchronizuje wszystkie aliasy ścieżek źródła i datasetu;
- nowa, błędna konfiguracja zewnętrzna nie cofa się po cichu do poprzedniego pliku;
- import pliku zewnętrznego tworzy przenośną kopię w `.workflow/uploads`;
- dodawanie źródła jest atomowe, a źródła zarządzane są chronione przed usunięciem.

### Testy

- dodano regresje dla źródeł ankietowych, odbudowy `csv.gz`, ścieżek, aktywacji, atomowej rejestracji, ochrony źródeł zarządzanych i synchronizacji Data Modelera.

## 2.6.16 — 2026-07-15

### Stabilność ustawień paneli

- pierwszy montaż dynamicznego widgetu nie zapisuje już wartości bezpośrednio do jego natywnego klucza `st.session_state`;
- `value`, `index` i `default` przekazują prawidłową wartość SharedVar bezpośrednio do widgetu;
- dodano krótkotrwały strażnik odrzucający późny callback zawierający frameworkowy default zamiast wartości użytkownika;
- odrzucona próba emituje `ui.widget.bootstrap_default_rejected`;
- prawdziwe zmiany użytkownika po pierwszym montowaniu nadal są zapisywane;
- naprawiono zgodność typów `number_input` dla konfiguracji całkowitych i zmiennoprzecinkowych;
- migracja widoku Status nie nadpisuje już istniejących preferencji.

### Generator ankiet

- `Generate draft` jest formularzowym przyciskiem submit i nie jest blokowany przez niezatwierdzony jeszcze stan textarea w przeglądarce;
- puste żądanie daje komunikat zamiast pozornie martwego przycisku;
- generowanie odbywa się po kontrolowanym rerun, przed ponownym utworzeniem formularza;
- nowy szkic jest automatycznie wybierany, a tryb `append` aktualizuje bieżący szkic;
- błąd dostawcy AI uruchamia lokalny generator awaryjny i zdarzenie `survey.generate.fallback`;
- surowy opis celu nie jest zapisywany w Events ani Status.

### Walidacja

- dodano regresję dokładnego ciągu zmian z debug logu: tytuł, ikona, obszar, kontener i widoczność;
- dodano test działania `Generate draft` przed zatwierdzeniem wartości textarea i pełnego utworzenia szkicu;
- dodano test zachowania istniejących preferencji Status.

## 2.6.15 — 2026-07-15

### Ankiety jako dane analityczne

- dataset odpowiedzi powstaje i odświeża się także dla ręcznie utworzonej ankiety bez odpowiedzi;
- treść pytania jest domyślną nazwą logiczną kolumny, a `question_id` pozostaje stabilnym aliasem fizycznym;
- Data Modeler wybiera pola odpowiedzi przed identyfikatorami, czasem wysłania i zgodą;
- eksport definicji ankiety jest oznaczany jako konfiguracja bez odpowiedzi i sortowany za datasetami analitycznymi;
- zapisany w starszej wersji wybór definicji jest jednorazowo migrowany na odpowiadający mu dataset odpowiedzi;
- stare automatyczne projekcje zawierające wyłącznie pola techniczne są jednorazowo zastępowane pytaniami, bez nadpisywania późniejszej świadomej konfiguracji użytkownika;
- selektory projekcji i joinów pokazują role pól ankietowych oraz czytelne nazwy pytań;
- ekran odpowiedzi ma widok samych odpowiedzi, odpowiedzi z metadanymi i fizyczny widok diagnostyczny.

### Przechowywanie danych

- projektant ankiety, ekran odpowiedzi i Data Modeler pokazują rzeczywiste ścieżki bazy SQLite, kopii analitycznej oraz metadanych;
- dokumentacja rozróżnia definicję ankiety, odpowiedzi respondentów i odtwarzalny dataset analityczny;
- dodano instrukcję pełnej i minimalnej kopii zapasowej.

### Walidacja

- dodano testy pustego datasetu ankietowego, domyślnej projekcji pytań, migracji starego wyboru definicji, rzeczywistego podglądu odpowiedzi oraz manifestu przechowywania.

## 2.6.14 — 2026-07-15

### Projektant ankiet

- pusty szkic jest zapisywalnym i edytowalnym stanem;
- dodano widoczną akcję `Dodaj pierwsze pytanie`;
- dynamiczny edytor tabelaryczny działa także przy zerowej liczbie pytań;
- dodano prowadzony projektant kart pytań;
- oba tryby korzystają z jednego kanonicznego szkicu;
- dodano szablony NPS, satysfakcji, wieku, e-maila i podstawowych typów;
- dodano przesuwanie, duplikowanie, usuwanie, aktywowanie i konfigurację pytań;
- dodano podgląd formularza respondenta;
- rozszerzono walidację szkicu i publikacji;
- dodano wskaźnik niezapisanych zmian oraz przywracanie zapisanej wersji;
- `Zapisz i opublikuj` zapisuje aktualny szkic przed zmianą statusu;
- przy istniejących odpowiedziach zmiana struktury wymaga świadomego potwierdzenia;
- generator może utworzyć nową ankietę albo dopisać pytania do aktualnego szkicu;
- dodano import JSON jako nowy szkic i eksport aktualnej poprawnej definicji.

### Jakość

- wydzielono `survey_studio/survey_designer.py`;
- dodano testy pustego szkicu, pierwszego pytania, publikacji i pustej tabeli;
- zachowano pełny zestaw regresji pozostałych modułów.

## 2.6.13 — 2026-07-14

### Shared Values

- Zastąpiono dwa niejednoznaczne PlaygroundPanel dedykowanymi panelami testowymi A/B.
- Przywrócono czytelne nazwy widgetów i pokazano stabilne klucze SharedVar.
- Dodano unikalne identyfikatory instancji oraz podgląd zsynchronizowanego stanu.
- Dodano test dwukierunkowej synchronizacji.

### Dokumentacja

- Dodano pełne centrum dokumentacji Markdown.
- Rozbudowano manual użytkownika i administratora.
- Dodano szczegółowy katalog funkcjonalności, checklisty, słownik, diagnostykę i przewodnik developerski.

## 2.6.12 — 2026-07-14

### Wynik filtrowania

- przywrócono trzy tryby podglądu: tylko zaakceptowane, tylko odrzucone oraz wszystkie rekordy z jawnym statusem;
- wybór trybu jest prezentowany pionowo i pozostaje dostępny niezależnie od aktywnej zakładki Tree/SQL/NL;
- wspólny widok dodaje kolumnę wyniku oraz odrębne oznaczenie kolorystyczne dla obu klas rekordów;
- zachowano metryki liczby rekordów zaakceptowanych, odrzuconych i udziału selekcji.

### Natural language → Advanced SQL → Tree

- dodano konserwatywną normalizację znanych nazw kolumn poza literałami, komentarzami i istniejącymi cytowaniami;
- niecytowane wielowyrazowe nazwy biznesowe oraz humanizowane nazwy z podkreśleniami są automatycznie zamieniane na poprawne identyfikatory SQLite;
- ten sam naprawiony SQL trafia do edytora, wykonania oraz parsera drzewa;
- w przypadku SQL nieprzedstawialnego w drzewie uruchamiany jest zweryfikowany plan filtra jako bezpieczny fallback;
- wzmocniono instrukcję dla modelu, aby używał dokładnych nazw ze schematu i cytował nietypowe identyfikatory.

### Wersjonowanie

- `core.version`, `survey_studio.__version__` i `pyproject.toml` wskazują wersję 2.6.12.

## 2.6.11 — 2026-07-14

### Nawigacja

- usunięto oscylację między dwiema pozycjami menu wywołaną rozbieżnością `index` i `stValue` komponentu SAC;
- stan widgetu, stabilny klucz routingu i ostatni zsynchronizowany indeks są uzgadniane przed utworzeniem komponentu;
- kliknięcie użytkownika ma pierwszeństwo, gdy zmienił się stan widgetu, a programowa nawigacja działa, gdy zmienił się klucz logiczny;
- spóźniony wynik komponentu jest ignorowany, jeżeli nie zgadza się z wartością już zatwierdzoną w `session_state`;
- zmiana języka nie resetuje indeksu menu.

### About i wersjonowanie

- dodano centralne `core/version.py`;
- `survey_studio.__version__` korzysta z tego samego źródła;
- panel `About` pokazuje nazwę aplikacji, wersję i datę wydania;
- dodano polskie etykiety `Wersja oprogramowania` i `Data wydania`.

### Walidacja

- 143 testy automatyczne;
- testy kliknięcia użytkownika, programowej nawigacji, spóźnionej odpowiedzi komponentu i zmiany języka;
- pełny `AppTest` aplikacji bez wyjątków i błędów;
- rzeczywisty serwer Streamlit: health `ok`, HTTP `200`.

## 2.6.10 — 2026-07-14

### Automatyczne tłumaczenia

- naprawiono brak wywołania tłumacza dla nowych angielskich etykiet przy aktywnym języku polskim;
- `_tr` tłumaczy brakujący tekst wyłącznie do aktualnego języka;
- bez skonfigurowanego lub dostępnego AI angielski tekst jest pokazywany tylko w pamięci i nie powstaje wpis `key: key`;
- klucz źródłowy i tłumaczenie są zapisywane dopiero razem po walidacji wyniku;
- odrzucane są puste odpowiedzi, uszkodzone placeholdery oraz wielowyrazowe odpowiedzi identyczne z angielskim źródłem;
- starsze skopiowane angielskie wartości są traktowane jako brak tłumaczenia i nie blokują ponownej próby;
- dodano obsługę `MML_OPENAI_API_KEY`, `MML_OPENAI_BASE_URL` i `MML_OLLAMA_HOST` z dostarczonego `.env.example`;
- niedostępny provider uruchamia cooldown, zamiast blokować każdy kolejny rerun Streamlit;
- uzupełniono rzeczywiste polskie tłumaczenia nagłówków projektanta raportów.

### Walidacja

- 136 testów automatycznych;
- testy braku AI, awarii providera, niezmienionej odpowiedzi, aktualnego języka i placeholderów;
- zachowane testy filtrów, mapowań, wykresów, raportów, ankiet, Events i Status.

## 2.6.9 — 2026-07-14

### Trwałość filtra

- naprawiono cofanie filtra do wszystkich rekordów po wygenerowaniu warunku z języka naturalnego;
- dodano dwukierunkową serializację między kanonicznym RAQB (`children1`, identyfikatory, stabilne wartości) a formatem transportowym `streamlit-condition-tree` (`children`, brak ID, tablice operandów);
- wynik prawdziwego komponentu React jest normalizowany bez utraty reguł, grup, operatorów i typów wartości;
- pierwszy callback komponentu nie może już zamienić filtra NL/SQL/Value Explorera na pustą grupę;
- dodano lokalną obsługę poleceń wieku bez jawnej nazwy kolumny, w tym `chce tylko osoby powyzej 40 roku zycia`.

### Walidacja

- 118 testów automatycznych;
- testy regresji dla rzeczywistego formatu wyjściowego komponentu (`children` i tablice wartości);
- test przeglądarkowy Chromium/Playwright z prawdziwym komponentem: wynik `age > 40` pozostał równy 2 rekordom przez 15 kolejnych obserwacji po callbackach i rerunach;
- Ruff dla zmienionych modułów bez błędów.

## 2.6.8 — 2026-07-14

- naprawiono rozwiązywanie względnych ścieżek `.workflow/uploads/...` w panelu źródeł;
- podgląd, walidacja i autodetekcja CSV działają po przeniesieniu projektu;
- dodano odzyskiwanie starych ścieżek bezwzględnych po identyfikatorze źródła i nazwie pliku;
- nowe uploady oraz odzyskane pliki zapisują przenośne ścieżki względne;
- usunięto pozostający po udanym podglądzie stary komunikat `Path does not exist`;
- dodano testy regresji dla dokładnej ścieżki `.workflow/uploads/source_6db37c8d00/welcome.csv`.

## 2.6.7 — 2026-07-14

### Źródła i czytelność UI

- karty źródeł zajmują pełną szerokość, a wszystkie działania są ułożone pionowo;
- kliknięcie źródła w lewym drzewie projektu natychmiast ustawia je jako wybrane i aktywne;
- `Open source` również aktywuje źródło, więc nie trzeba wybierać go drugi raz po prawej stronie.

### Trwałość filtrów

- NL, SQL, Value Explorer, import i zapisany filtr automatycznie ustawiają bieżącą selekcję danych;
- dodano kolejkę synchronizacji, wersjonowane klucze komponentu i ochronę przed spóźnionym callbackiem starego drzewa;
- bezpośrednie zmiany bogatego drzewa są automatycznie stosowane do kanonicznego RAQB, SQL, opisu NL i bieżącej selekcji;
- filtr utworzony z NL pozostaje aktywny po kolejnych rerunach Streamlit;
- lokalny parser rozpoznaje `show only adult person`, `pełnoletni`, `dorośli` i `18+`.

### Wykresy i Status

- wartości podziałki obu osi mają jawne kontrastowe kolory, widoczne ticki i automatyczne marginesy;
- pełny widok Status jest ponownie domyślny i pokazuje czas, źródło, typ/ID obiektu, tag oraz komentarz;
- dodano migrację wcześniejszych ustawień kompaktowych i pełniejszy eksport statusów.

### Walidacja

- 112 testów automatycznych;
- test rzeczywistego cyklu NL → RAQB → SQL → aktywna selekcja → zwykły rerun;
- test źródła wybieranego z lewego drzewa;
- test kontrastu wartości osi i pełnych pól Status.

## 2.6.6 — 2026-07-13

### Filtry NL/AI

- zastąpiono nieprzenośny schemat wartości filtra ścisłym kontraktem odpowiedzi z jawnymi typami JSON;
- usunięto błąd `Invalid schema for response_format ... schema must have a type key`;
- dodano automatyczne odzyskiwanie `NL → bezpieczny SQL → RAQB Tree`, a następnie fallback lokalny;
- zdarzenia AI pokazują bezpieczny skrót przyczyny i sposób odzyskania;
- niejednoznaczne polecenie daje ostrzeżenie zamiast fałszywego komunikatu sukcesu.

### Wykresy i raporty

- każdy wykres ma jawne, semantyczne tytuły osi X/Y;
- agregacje nie pokazują już technicznego pola `__value__`;
- wykres poziomy poprawnie zamienia znaczenie osi;
- dodano edycję tytułów osi, legendy, tytułu wykresu i opisu;
- te same tytuły są zachowane w HTML, PDF i DOCX;
- automatyczne etykiety korzystają z aktywnego Schema mapping.

### Walidacja

- 105 testów automatycznych;
- test odpowiedzi strukturalnej, odzyskiwania przez SQL, mapowań i wszystkich głównych wariantów osi;
- Ruff i kompilacja zmienionych modułów bez błędów.

## 2.6.2 — 2026-07-13

### Spójny logiczny widok danych

- `Schema mapping` faktycznie zmienia nazwy i zestaw kolumn używanych przez moduły analityczne;
- `Value mapping` faktycznie zmienia wartości przed zmianą nazw kolumn;
- mapowania są wybierane osobno dla datasetu i źródła, zamiast przez jeden globalny identyfikator;
- puste cele starszych reguł wartości nie czyszczą już danych;
- nowe lub brakujące kolumny źródła są raportowane jako drift schematu;
- `load_raw()` zachowuje fizyczne dane do diagnostyki, a `load()` zwraca logiczny widok projektu.

### Synchronizacja Data Modelera i analityki

- rzeczywisty Preview Data Modelera korzysta z aktywnej analizy oraz bieżących mapowań;
- starsze joiny i projekcje korzystające z nazw surowych są rozwiązywane przez aliasy;
- Profiling, Filters, Charts i Reports otrzymują te same nazwy i wartości;
- drzewa RAQB oraz zapisane wykresy są dostosowywane do zmian nazw;
- kontrakty raportów przechowują nazwę logiczną wraz z aliasem surowym, semantycznym i regułami wartości.

### Cache i diagnostyka

- cache datasetu zależy od pliku źródłowego oraz pełnych definicji aktywnych mapowań;
- cache profilu i bieżąca selekcja są unieważniane po zmianie widoku;
- panele mapowań pokazują rzeczywistą tabelę wynikową oraz ostrzeżenia zgodności;
- dodano testy zmian mapowań, podmiany pliku, zgodności starszych modeli, filtrów, wykresów i raportów.

### Stabilność seryjnych raportów

- kolorowy PDF domyślnie korzysta z ReportLab i statycznych wykresów Matplotlib;
- usunięto możliwość zawieszenia procesu Streamlit przy drugim lub kolejnym eksporcie przez współdzielony stan WeasyPrint/Pango;
- WeasyPrint pozostaje opcjonalny, jest uruchamiany w izolowanym procesie i objęty limitem czasu;
- dodano `reportlab` do pełnych zależności oraz ustawienia rendererów do `.env.example`.

## 2.6.1 — 2026-07-13

### Data Modeler — rzeczywisty podgląd danych

- panel przekazuje teraz katalog aktywnej analizy do `DataModelExecutor`, zamiast uruchamiać executor w trybie bez dostępu do datasetów;
- usunięto regresję powodującą `status: metadata_only` i pusty `rows_preview` dla poprawnie skonfigurowanego modelu;
- podgląd wykonuje realne joiny i projekcje oraz pokazuje wynik jako tabelę;
- dodano wybór liczby wyświetlanych rekordów od 1 do 1000;
- rozdzielono komunikaty dla pustego wyniku, błędu wykonania i faktycznego trybu metadata-only;
- metadane wykonania są dostępne w osobnym rozwijanym panelu;
- dodano test AppTest klikający prawdziwy przycisk `Preview` oraz test wykonania preview dla modelu z joinem;
- zdarzenia `data_model.preview.started/completed/failed` i bieżący Status działają na rzeczywistym wykonaniu modelu.

## 2.6.0 — 2026-07-13

### Ankiety i stabilność Streamlit

- naprawiono `StreamlitAPIException` pojawiający się po tworzeniu, generowaniu z języka naturalnego, duplikowaniu albo usuwaniu ankiety;
- wybór ankiety jest przechowywany jako stan kanoniczny i aktualizowany przez kolejkę oczekującego wyboru przed utworzeniem wersjonowanego `selectboxa`;
- wszystkie akcje projektanta ankiety korzystają z jednego mechanizmu, zamiast doraźnej poprawki jednego przycisku;
- dodano test AppTest wykonujący cykl utworzenie → duplikacja → usunięcie bez modyfikowania aktywnego klucza widgetu.
- wybór bieżącego wzorca raportu pozostaje stabilny po doinstalowaniu przykładów; zmiana listy opcji nie przełącza raportu na przypadkowy nowy wzorzec.

### Events i Status

- dodano bezpieczną fasadę `core.telemetry` wykorzystującą istniejące `core.event_bus` i `core.status`;
- główne operacje aplikacji publikują zdarzenia `started/completed/failed` oraz aktualizują najnowszy status obiektu;
- instrumentacja obejmuje ankiety, odpowiedzi, źródła, datasety, mapowania, modele, workflow, profiling, filtry, SQL, wykresy, mowę, AI, raporty i przykłady raportowe;
- błędy ładowania i renderowania paneli trafiają do `Events` i `Status` wraz z klasą panelu i kontekstem;
- telemetria maskuje sekrety i pomija surowe odpowiedzi, pełne prompty oraz ramki danych;
- awaria warstwy diagnostycznej pozostaje niekrytyczna dla operacji biznesowej.

### Przykładowe raporty

- dodano galerię ośmiu edytowalnych wzorców raportów;
- dodano trzy deterministyczne, syntetyczne datasety demonstracyjne;
- dodano sześć profili oceniającego dla zarządu, ryzyka, metodologii, produktu/CX, L&D i jakości danych;
- przykłady można instalować pojedynczo albo generować jako gotowe HTML, Markdown, DOCX, XLSX, PDF i ZIP;
- przykłady przechodzą przez normalny silnik zgodności źródeł, filtrów, wykresów, treści i raportów;
- odświeżenie przywraca wyłącznie stabilny przykład systemowy i nie nadpisuje kopii użytkownika;
- AI podczas generowania przykładów jest opcjonalne, a domyślną ścieżką pozostaje lokalna interpretacja.

### Walidacja

- 86 testów automatycznych;
- testy cyklu życia widgetów ankiety, maskowania telemetrii i przejść statusów;
- testy idempotentnej instalacji galerii, ochrony kopii użytkownika oraz generowania wszystkich artefaktów;
- Ruff i kompilacja zmienionych modułów bez błędów;
- rzeczywisty start Streamlit i kontrola endpointu zdrowia.

# Changelog

## 2.5.0 — 2026-07-13

### Edytowalne i przenośne wzorce raportów

- rozszerzono `ReportTemplate` do wersji formatu 2: źródło bazowe, kontrakt kolumn, aliasy, typy, wymagane pola, zależności, Schema mapping, Value mapping, filtr, wykresy, edytowalne teksty i profil oceniającego;
- dodano import oraz eksport kompletnego wzorca JSON bez danych respondentów;
- po zmianie datasetu aplikacja wykonuje analizę zgodności i proponuje mapowanie pól na podstawie nazw, aliasów, etykiet pytań, typów i podobieństwa;
- wymagane pola wykorzystywane przez filtr, wykresy lub tokeny tekstowe są dopasowywane przed polami opcjonalnymi;
- wykrywane i pokazywane są: brak pola, niezgodność typu, niejednoznaczność, konflikt dwóch pól do jednej kolumny, drift domeny wartości oraz brak/zmiana mapowań schematu i wartości;
- użytkownik może ręcznie poprawić każde powiązanie i świadomie zaakceptować nierozwiązane elementy;
- filtr RAQB/SQL, wykresy i tokeny `{{column:...}}` są przepisywane zgodnie z zatwierdzonym mapowaniem;
- mapowania wartości zapisane we wzorcu mogą zostać zastosowane tylko do roboczej kopii raportu, bez zmiany datasetu źródłowego;
- projektant pozwala edytować tytuł, cel, motyw, język, próbkę danych, sekcje, kolejność, nagłówki, instrukcje, wszystkie parametry wykresów i dowolne bloki własne;
- dodano pełną edycję podsumowania, metodyki, jakości danych, metryk, opisu wykresów, interpretacji, oceny profilu, wniosków, dowodów, ryzyk, rekomendacji, ograniczeń, pytań i stopki;
- kolejność sekcji standardowych oraz własnych jest wspólna dla HTML, Markdown i DOCX;
- dodano profile oceniającego per użytkownik i per raport: rola, perspektywa, odbiorca, kontekst decyzji, priorytety, ton, standard dowodów, podejście do ryzyka, kontrargumenty, pewność i instrukcje;
- AI tworzy edytowalny szkic oparty wyłącznie na agregatach i profilu danych, z dowodami, ryzykami, kontrargumentami, pytaniami dalszymi i oceną pewności;
- brak lub błąd AI uruchamia profilowaną interpretację lokalną zamiast zatrzymać raport;
- manifest zapisuje pełną treść, mapowania, raport zgodności, filtr, profil oceniającego i pochodzenie narracji `ai`/`local`/`manual`;
- dodano repozytorium profili oceniającego oraz migrację SQLite do wersji 2;
- pełny zestaw: 76 testów automatycznych, w tym interaktywny przebieg Streamlit od wzorca do wygenerowanego raportu.

## 2.4.0 — 2026-07-13

### Integracja drzewa warunków z paczki użytkownika

- zastąpiono uproszczony edytor pełnym komponentem `streamlit-condition-tree` i dokumentem RAQB z paczki `25.12.28-02`;
- wbudowano przekazane AST, tokenizer, parser SQL, generator RAQB, generator SQL i evaluator DataFrame;
- RAQB JSON jest jedynym kanonicznym modelem filtra, a `FilterGroup` pozostaje projekcją zgodności wstecznej;
- zachowano dowolne zagnieżdżenia `AND`/`OR`, negację grup, operatory typowane, `BETWEEN`, `IN`, `LIKE`, porównania i sprawdzanie wartości pustych;
- dodano pełne przejścia Tree ⇄ SQL ⇄ język naturalny oraz Value Explorer → dowolna grupa Tree;
- dodano odwrotny, deterministyczny opis Tree/SQL → język naturalny bez konieczności używania AI;
- język naturalny i mowa tworzą to samo drzewo oraz SQL, z AI albo lokalnym fallbackiem;
- przywrócono podgląd wybranych, odrzuconych oraz wszystkich rekordów z czerwonym wyróżnieniem odrzuconych;
- zapis filtrów przechowuje pełne RAQB, SQL, opis naturalny i definicję legacy;
- zachowano bezpieczne, wersjonowane klucze widgetów oraz hotfix `session_state`;
- dodano `streamlit-condition-tree==0.3.0` do pełnych zależności, bez rozszerzania dwupakietowego minimum;
- dodano przykładowe JSON/SQL z przekazanej paczki i testy ich semantycznego round-trip;
- pełny zestaw: 63 testy automatyczne.

## 2.3.5 — 2026-07-13

### Hotfix stanu filtrów

- rozdzielono kanoniczny SQL filtra od klucza widgetu `st.text_area`;
- edytor SQL używa wersjonowanego klucza i może być bezpiecznie odświeżany z drzewa, Value Explorera oraz języka naturalnego;
- Value Explorer również używa wersjonowanej przestrzeni kluczy, więc synchronizacja nie nadpisuje już utworzonych widgetów;
- SQL wpisany ręcznie pozostaje zachowany po `SQL → all views`, a jego klauzula `WHERE` synchronizuje pozostałe reprezentacje;
- dodano test wykonujący synchronizację po utworzeniu wszystkich widgetów, czyli dokładnie w punkcie, w którym wcześniejsza wersja zgłaszała wyjątek;
- pełny zestaw: 56 testów automatycznych, 0 wyjątków w teście startu całej aplikacji, lint zmienionych plików bez błędów.

## 2.3.4 — 2026-07-13

### Filtry

- wszystkie sposoby budowania filtra używają jednego kanonicznego `FilterGroup`;
- Value Explorer automatycznie generuje drzewo, SQL i opis naturalny;
- SQL odtwarza drzewo, opis i stan eksploratora;
- język naturalny oraz mowa generują wszystkie pozostałe reprezentacje;
- edycja drzewa, wczytanie filtra i import JSON synchronizują każdy widok;
- dodano czytelny opis deterministyczny także bez AI.

### Nazwy danych

- `Profiling`, `Filters`, `Charts` i `Reports` pokazują etykiety nadane źródłom i modelom;
- identyfikatory techniczne pozostają wyłącznie w szczegółach diagnostycznych.

### Raporty

- dodano wspólną kolorową paletę HTML, Plotly i Matplotlib;
- dodano automatyczną interpretację AI na podstawie agregatów i profilu;
- pełne rekordy respondentów nie są przekazywane do AI;
- błąd lub brak modelu uruchamia lokalną interpretację zamiast przerywać raport;
- manifest raportu zapisuje pochodzenie narracji.

### Walidacja

- 55 testów automatycznych;
- pełne testy round-trip wszystkich wejść filtra;
- test ludzkich nazw danych, kolorowego HTML oraz fallbacku AI;
- lint zmienionych plików bez błędów.

## 2.3.3 — 2026-07-13

### Nawigacja ankiet

- widoczny moduł `Projects` otrzymał nazwę `Surveys & responses` / `Ankiety i odpowiedzi`, przy zachowaniu klucza `projects` i katalogu `Projects/`;
- usunięto z drzewa sztuczne pozycje `Dashboard/Pulpit` oraz `Surveys & responses`;
- kliknięcie analizy otwiera podsumowanie, projektant ankiety, zbieranie odpowiedzi i listę odpowiedzi;
- dodano automatyczne przekierowanie starego stanu `dashboard`/`surveys` na ekran analizy;
- stary domyślny nagłówek `Projects` jest aktualizowany, natomiast własne tytuły panelu pozostają nietknięte;
- zachowano bogaty filtr Tree ↔ SQL, oryginalne kroki projektu, wygląd, ustawienia i automatyczne tłumaczenia.

### Zachowane hotfixy

- `Value mapping` nie używa niezdefiniowanego `self`;
- `DebugConsolePanel` ma działający renderer logów;
- dynamiczne placeholdery są renderowane bez nawiasów kwadratowych.

## 2.3.1 — 2026-07-13

### Hotfix renderowania

- naprawiono `NameError("name 'self' is not defined")` w kroku `Projects → analiza → Value mapping`;
- dodano brakujący, tylko-do-odczytu renderer `Widgets.log_output`, używany przez globalny `DebugConsolePanel`;
- nie zmieniono układu `Projects`, filtra Tree ↔ SQL, motywów, CSS, ustawień ani automatycznego tłumaczenia;
- dodano testy Streamlit odtwarzające oba zgłoszone błędy.

## 2.3.0 — 2026-07-13

### Naprawiono regresje interfejsu

- usunięto osobny wpis `Survey Analytics Studio` i drugi selektor analizy;
- wszystkie nowe funkcje umieszczono pod istniejącą analizą w `Projects`;
- przywrócono oryginalne `Setup`, ustawienia MML, panel bibliotek, widgety, motywy, CSS i stan domyślny;
- pozostawiono niezmienione implementacje `Sources`, `Data Modeler`, `Schema mapping` i `Value mapping`;
- naprawiono wyświetlanie tokenów `[1]`, `[2]`, `[status]` w dynamicznych tłumaczeniach.

### Filtry

- wprowadzono jeden kanoniczny model drzewa dla wszystkich sposobów wyboru danych;
- dodano dowolne zagnieżdżenia `AND` / `OR`;
- dodano dwukierunkowe `Tree → SQL` i `SQL → Tree`;
- dodano eksplorator wartości, język naturalny/mowę, zapisane filtry, import/eksport JSON i materializację wyników;
- usunięto uproszczony, płaski edytor jako konkurencyjny mechanizm.

### Zgodność

- zachowano minimalny bootstrap z dwoma pakietami i pytaniem M/A/N;
- pełna instalacja oraz Docker przypinają oryginalne wersje Streamlit/SAC/tree-select, aby nie zmieniać wyglądu;
- zachowano oryginalny `core/i18n_autofill.py` i automatyczne tłumaczenie nieznanych komunikatów;
- opcjonalna analityka pozostaje ładowana leniwie.

### Walidacja

- 38 testów automatycznych;
- test rzeczywistego kroku `Projects → analiza → Filters` na dołączonym projekcie;
- test zagnieżdżonego round-trip Tree → SQL → Tree i zgodności wyniku;
- test oryginalnych plików Setup/motywu przez SHA-256;
- test braku wyjątków w Streamlit AppTest.

## 3.3.37 — 2026-07-27

### Rewizje i publikowanie

- dodano jawne statusy publikacji projektu `DRAFT`, `PUBLISHED` i `ARCHIVED`;
- dodano widoczność `PRIVATE`, `INTERNAL` i `PUBLIC`;
- publikacja projektu tworzy niezmienną rewizję `rN` z migawką grafu, widoku, publicznych wyjść i artefaktów;
- dodano historię rewizji, pobieranie manifestów i zasobów oraz przywracanie rewizji jako nowego szkicu;
- zmiana biznesowa po publikacji oznacza projekt jako `DRAFT`, natomiast przesunięcie węzła nie zmienia cyklu publikacji;
- dodano publikowanie wersji reusable definitions z zachowaniem semantyki `PINNED` / `LATEST`;
- dodano publikowanie i cofanie publikacji raportów oraz dowolnych portów wyjściowych.

### Grupowanie, AI i graf

- przywrócono pełny Record Grouping Studio;
- dodano retry bez `temperature` dla modeli AI odrzucających ten parametr;
- poprawiono trwały zapis końcowej pozycji przeciąganego węzła.

## 3.3.56 - 2026-07-29

- Corrected the four AI examples so they require a live external provider instead of silently falling back to deterministic local generation.
- Added project-level AI readiness, provider setup and a structured provider test.
- Added execution blocking for AI LIVE projects until OpenAI/OpenAI-compatible or Ollama is configured.
- Clarified that Report Quality 100/100 measures the report template, not model-response quality.
- Added automatic OpenAI activation when `MML_PROVIDER=auto` and a key is present.
