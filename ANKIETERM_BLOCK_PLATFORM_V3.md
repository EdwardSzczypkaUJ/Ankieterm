# Ankieterm Block Platform 3.3.57

## Architektura niezależnych klocków, grafów projektowych i kontrolowanego runtime

**Autor oprogramowania i dokumentacji:** Edward Szczypka<br>
**Kontakt:** edward@szczypka.guru<br>
**Wydanie platformy:** 3.3.57<br>
**Bazowa powłoka aplikacji:** Ankieterm 2.6.23<br>
**Data dokumentu:** 7 sierpnia 2026

---

## 1. Cel dokumentu

Ankieterm Block Platform 3.3.57 rozwija istniejącą aplikację Ankieterm bez przepisywania jej od zera. Zachowuje powłokę Streamlit, centralne i18n, layouty, wrappery paneli, `AppState`, `SharedVar`, `EventBus`, `Status`, źródła danych, Data Modeler, mapowania, filtry, formularze, odpowiedzi, wykresy i bogaty generator raportów. Nowa warstwa porządkuje te możliwości w jeden model architektoniczny:

> **Projekt jest wyłącznie grafem instancji niezależnych, wersjonowanych klocków o typowanych wejściach i wyjściach.**

Nie istnieje osobny `SurveyProject`, drugi rejestr projektów ankietowych ani obowiązkowy typ domenowy „Ankieta”. „Ankieter - pełny przepływ” jest gotowym projektem złożonym z generycznych klocków formularza, reguł, publikacji, kolektora, adaptera odpowiedzi, danych, wykresów i raportu. Projekt klasteryzacyjny korzysta z tej samej infrastruktury, lecz łączy źródło, model, transformacje, grouping, matching, Chart i Report.

Dokument opisuje strukturę systemu, lifecycle definicji i projektów, runtime, artefakty, lineage, AI, graficzny edytor, publikację, bezpieczeństwo oraz administracyjną kontrolę oryginalności i aktualności dokumentacji.

## 2. Tożsamość produktu i relacja do bazowego Ankietera

Publiczną nazwą produktu jest **Ankieterm Block Platform**, a bieżącą wersją 3.3.57. Wersja 2.6.23 oznacza bazową powłokę, z której zachowano mechanizmy interfejsu i infrastruktury. Te numery nie mogą być używane zamiennie. Panel About, raporty, metadane pakietu, dokumentacja i panel administratora pokazują wersję platformy, natomiast wersja bazowa jest informacją techniczną.

Historyczny opis aplikacji jako środowiska przeznaczonego głównie do budowy ankiet nie reprezentuje już zakresu produktu. Ankieterm nie ogranicza się do projektowania kwestionariuszy. Obsługuje procesy wieloźródłowe, przygotowanie danych, formularze, klasteryzację, matching, dashboardy, raportowanie evidence-based, eksporty oraz integrację artefaktów między projektami.

![](docs/images/arch_layers_3.3.56.png "Dwuwarstwowa architektura platformy")

*Rysunek 1. Biblioteka definicji, ProjectGraph, runtime, artefakty oraz wspólny interfejs.*

## 3. Dwie warstwy systemu

### 3.1. Biblioteka klocków

`BlockLibrary` przechowuje definicje niezależnie od projektów. Definicja deklaruje:

- `definition_id`, kategorię, nazwę i opis;
- autora, datę utworzenia i historię zmian;
- status `DRAFT`, `PUBLISHED` albo `ARCHIVED`;
- wersję i kompatybilność;
- porty wejściowe i wyjściowe;
- schemat konfiguracji oraz wartości domyślne;
- walidację, zależności pakietowe i wykonawcę;
- edytor przyjazny dla danego typu klocka;
- testowe wejście, ostatni test i miejsca użycia.

Definicję można utworzyć i testować bez aktywnego projektu. Dotyczy to Data Source, Data Model, Column Mapping, Value Mapping, Transformation, Filter, Aggregation, Data Join, Form Schema, Form Rules, Publisher, Collector, Grouping, Matching, Chart, Report i Export.

### 3.2. Projekty

Jedynym modelem projektu jest `ProjectGraph`. Projekt przechowuje:

- identyfikator, nazwę, opis, tagi, ikonę i status;
- instancje klocków wskazujące definicje i wersje;
- lokalne nadpisania parametrów;
- typowane połączenia portów;
- publiczne wyjścia;
- historię uruchomień;
- artefakty końcowe i zależności międzyprojektowe;
- `graph_revision` logiki biznesowej.

Położenia węzłów, zoom, viewport, minimapa i stan zwinięcia zapisuje `GraphViewState` w osobnym `view.json`. Przesunięcie klocka nie zmienia konfiguracji biznesowej, nie tworzy nowej wersji definicji i nie oznacza wyniku jako `STALE`.

## 4. Cztery rozróżniane byty

### 4.1. BlockDefinition

Niezależny, wielokrotnie używalny kontrakt oraz implementacja klocka. Definicja jest globalna względem projektów.

### 4.2. BlockInstance

Konkretne użycie definicji w projekcie. Instancja wskazuje `definition_id`, wersję albo tryb `LATEST`, posiada nazwę prezentacyjną, stan, wejścia i lokalne nadpisania.

### 4.3. Execution

Uruchomienie projektu lub jego zakresu. `ProjectExecution` przechowuje plan topologiczny, zakres, status i końcowe wyniki. `StepExecution` opisuje próbę wykonania konkretnej instancji, czas, postęp, wejścia, outputy, błędy i log.

### 4.4. Artifact

Wersjonowany wynik wykonania: dataset, schema, model, statystyki grupowania, formularz, publikacja, odpowiedzi, chart, raport, plik albo tekst. Artefakt jest właściwym nośnikiem danych między klockami. Projekt nie przekazuje przypadkowych obiektów z `session_state`.

## 5. Lifecycle, publikacja i wersjonowanie

### 5.1. Definicje klocków

Cykl życia definicji obejmuje:

- `DRAFT` - edytowalny szkic;
- `PUBLISHED` - niezmienną wersję możliwą do użycia w projektach;
- `ARCHIVED` - wersję historyczną, niewybieraną domyślnie;
- duplikowanie, fork, porównanie wersji, import i eksport;
- publikację kolejnej rewizji.

Nowa wersja definicji nie może po cichu zmienić istniejących projektów.

### 5.2. PINNED i LATEST

`PINNED` wiąże instancję z konkretną wersją. Publikacja v2 nie zmienia projektu przypiętego do v1. `LATEST` rozwiązuje najnowszą opublikowaną wersję, ale wykryta zmiana oznacza instancję i downstream jako `STALE`. Użytkownik jawnie uruchamia przeliczenie.

### 5.3. Projekty i artefakty

Projekt może mieć status roboczy, opublikowany lub archiwalny. Publikacja projektu zapisuje wersję grafu, definicji, publiczne wyjścia oraz wymagane metadane. Konkretne wyniki również mogą zostać opublikowane i użyte przez inne projekty jako `PINNED` artifact_id albo `LATEST` public output.

## 6. Typowane porty i DAG

Każdy port ma nazwę, typ, krotność, wymaganie i opcjonalne aliasy. Przykładowe typy:

- `dataset`, `grouped_dataset`, `data_schema`;
- `field_mapping`, `value_mapping`;
- `form_schema`, `form_publication`, `responses`;
- `model`, `grouping_statistics`, `matching`;
- `chart`, `report`, `file`, `text`, `configuration`.

Walidator sprawdza istnienie instancji i definicji, porty, zgodność typów, krotność wejścia, wymagane wejścia, cykle lokalne i międzyprojektowe, publiczność artefaktów oraz opcjonalne biblioteki. Połączenie niezgodne typowo lub tworzące cykl jest odrzucane przed zapisem.

Inputy i outputy są edytowane oddzielnie. Użytkownik może wskazać port wejściowy i wybrać kompatybilne źródła albo wskazać output i rozprowadzić go do wielu downstream. Port `single` pozwala na jedno źródło i wymaga jawnego zastąpienia. Port `multiple` przyjmuje kilka połączeń.

## 7. Kontrakty głównych klocków

### 7.1. Data Source

Pozyskuje dane z pliku, bazy, API, URL lub artefaktu. Wyjściem jest `dataset`. Edytor obsługuje upload, kodowanie, separator, nagłówek, arkusz i typy kolumn. Podgląd i runtime korzystają z jednego mechanizmu odczytu.

### 7.2. Data Model

Przyjmuje jeden, już złożony dataset. Nadaje typy, role semantyczne, nullability i reguły schematu. Publikuje dataset i `data_schema`. Nie łączy wielu źródeł.

### 7.3. Data Join

Przyjmuje 2..N datasetów i tworzy jeden wynik. Obsługuje LEFT, INNER, RIGHT, OUTER i CROSS, klucze, relacje one-to-one/one-to-many/many-to-one/many-to-many oraz wieloetapowe łączenie.

### 7.4. Column Mapping i Value Mapping

Column Mapping zmienia schemat nazw. Value Mapping zmienia wartości. Oba zachowują lineage i propagują nową strukturę downstream. Podgląd i executor używają tej samej logiki. Kolumny kategoryczne są bezpiecznie rozszerzane o nowe etykiety.

### 7.5. Data Transformation

Studio transformacji tworzy uporządkowany pipeline: fillna, usuwanie wierszy lub kolumn z brakami, konwersje typów, tekst, daty, działania liczbowe, wyliczenia, sortowanie, deduplikacja, select i drop. Operacje AI są przed walidacją tłumaczone do kanonicznego kontraktu, np. `impute_categorical` -> `fillna`, `most_frequent` -> `mode`.

### 7.6. Filter

Filtr ma trzy wymienne widoki: Condition Tree, SQL i język naturalny. Wszystkie opisują tę samą kanoniczną logikę, nie trzy osobne definicje.

## 8. Formularze jako generyczne adaptery

Bogaty projektant ankiet został zachowany jako zestaw klocków:

1. `form_schema` - sekcje, pola, typy, opcje i metadane;
2. `form_rules` - walidacja, widoczność i logika warunkowa;
3. `form_publisher` - wersja publikacji i formularz;
4. `response_collector` - odpowiedzi oraz statusy;
5. `response_adapter` - wersjonowany dataset odpowiedzi.

Te same elementy budują ankietę, rejestrację, quiz, onboarding, formularz oceny lub audyt. Runtime zatrzymuje projekt na kolektorze jako `WAITING_FOR_INPUT`, pokazuje formularz, zapisuje odpowiedź i kontynuuje od właściwego miejsca bez uruchamiania wszystkiego od początku.

## 9. Grouping i matching

### 9.1. Record Grouping

Grouping działa na dowolnym datasetcie i deklarowanych cechach. Studio obsługuje KMeans, MiniBatch KMeans, Agglomerative, DBSCAN, BIRCH oraz opcjonalny PyCaret. Można konfigurować preprocessing, kodowanie, skalowanie, brakujące wartości, liczbę klastrów i miary odległości.

Artefakty:

- `grouped_dataset` z kolumną grupy, domyślnie `_group_id`;
- `model`;
- `grouping_statistics`.

Miary jakości obejmują Silhouette, Calinski-Harabasz i Davies-Bouldin. Jeżeli metryka nie może zostać obliczona, raport powinien jawnie wskazać przyczynę.

### 9.2. Matching

Matching jest osobnym klockiem. Strategie:

- `similar`;
- `complementary`;
- `mixed`.

Wynik zawiera źródło, kandydata, ranking, podobieństwo, komplementarność, wynik końcowy, cechy wspólne, cechy uzupełniające oraz wyjaśnienie. Kontakt lub zaproszenie jest kolejnym niezależnym klockiem i wymaga prawidłowej podstawy oraz danych kontaktowych.

## 10. Chart Design Studio

Chart przyjmuje dataset i tworzy jeden artefakt zawierający wiele wizualizacji. Każdy wykres ma typ, X, Y, serię, agregację, orientację, Top N, legendę, paletę, wysokość, opis i interpretację.

AI lub lokalny asystent może zaproponować zestaw wykresów, lecz obowiązuje `Generate -> Review -> Apply -> Save`. Propozycja jest prezentowana w edytowalnej tabeli i kartach WYSIWYG, a nie jako surowy JSON. Parametry są edytowalne zarówno w tabeli szybkiej, jak i w rozwijanym edytorze konkretnego wykresu.

Podgląd, galeria projektu i przenośny HTML używają tych samych `figures_json`. Wykresy mają sensowne wysokości, legendy kategorii lub podpisane skale ciągłe i nie są wciskane w zagnieżdżone iframe'y z własnymi scrollbarami.

## 11. Raporty evidence-based

Report może przyjąć 0..N datasetów, chartów, modeli, formularzy i tekstów. Główny dataset dla podglądu, AI i runtime jest wybierany deterministycznie. Dla raportu klasteryzacji preferowany jest `grouped_dataset` z metadanym `group_column`, np. `_group_id`.

`SharedVar` przechowuje `primary_dataset_ref` oraz bezpieczny deskryptor artefaktu. Surowy DataFrame pozostaje w repozytorium artefaktów. Dzięki temu AI Studio, podgląd i executor nie analizują różnych datasetów.

### 11.1. Report Quality Preflight

Kontrola jakości ocenia, czy sekcje raportu mają jawne instrukcje rozdzielające:

- fakty potwierdzone danymi;
- interpretacje i hipotezy;
- ryzyka, ograniczenia i kontrargumenty;
- rekomendacje powiązane z dowodem.

Preflight wskazuje dokładną sekcję, poziom problemu, przyczynę i zalecenie. Może uzupełnić wyłącznie braki albo zastosować pełny preset evidence-based. Wynik audytu jest zapisany w metadanych i może zostać pokazany w finalnym HTML.

### 11.2. AI disclosure

Raport zapisuje, czy AI zostało zażądane i czy rzeczywiście zadziałało. Rozróżnia sukces zewnętrznego modelu, lokalną metodę wybraną świadomie, fallback z powodu braku konfiguracji, fallback po błędzie, pracę ręczną i brak użycia. Klucze API i pełne prompty nie są zapisywane.

## 12. AI assistance

Każdy natywny edytor może udostępniać zwijaną sekcję AI. Tryby:

- `Manual`;
- `Local deterministic`;
- `AI preferred`;
- `AI required`.

Model nie zapisuje konfiguracji bezpośrednio. Odpowiedź jest normalizowana do kontraktu danego klocka, walidowana na kopii bieżącego draftu, prezentowana w przyjaznym podglądzie i dopiero po `Apply` przenoszona do normalnych pól edytora. Użytkownik może poprawić parametry przed `Save parameters`.

Błędy AI i fallbacki są zapisywane w historii pomocy. Problemy diagnostycznego `llm_trace` nie unieważniają prawidłowej odpowiedzi modelu. Provider nie może wysyłać nieobsługiwanych parametrów, a wartości nagłówków HTTP są walidowane bez blokowania Unicode w promptach.

![](docs/images/runtime_3.3.56.png "Przepływ runtime")

*Rysunek 2. Preflight, plan topologiczny, wykonanie, WAITING, zapis i kontynuacja.*

## 13. Silnik wykonawczy

Przed wykonaniem runtime:

1. waliduje DAG i porty;
2. sprawdza wymagane wejścia i źródła;
3. rozwiązuje wersje definicji;
4. sprawdza pakiety opcjonalne;
5. buduje plan topologiczny;
6. porównuje fingerprint konfiguracji i wejść z istniejącymi artefaktami.

Akcje:

- Run whole project;
- Run PENDING and STALE;
- Run selected block with prerequisites;
- Run from selected step;
- Retry failures.

Aktualny artefakt `READY` może zostać użyty ponownie. Zmiana konfiguracji lub wejścia oznacza właściwy fragment jako `STALE`. Przy uruchomieniu celu wszystkie wymagane upstream są automatycznie dołączane do planu.

Zapis outputów i lineage jest atomowy. Postęp nie może blokować runtime. Awaria callbacku UI odłącza podgląd postępu, ale wykonanie trwa dalej. Po zapisaniu artefaktów krok przechodzi do `READY`, a downstream jest kontynuowany bez ręcznego odświeżania.

## 14. Artefakty, lineage i SharedVar

Każdy artefakt zapisuje:

- projekt, instancję, definicję i wersję;
- wykonanie i port wyjściowy;
- input artifact IDs;
- fingerprint SHA-256;
- liczbę rekordów, kolumny i schemat;
- zamaskowaną konfigurację;
- widoczność, publikację i miejsca użycia;
- czas utworzenia i czas zapisu.

Lineage jest kierunkowe i nie wymaga przepisywania wszystkich artefaktów upstream przy każdym kroku. Miejsca użycia mogą być obliczane na żądanie.

`SharedVar` synchronizuje aktywny projekt, wybraną instancję, wybór głównego datasetu i bezpieczne deskryptory. Nie jest drugim repozytorium artefaktów. `AppState` utrzymuje trwałe ustawienia aplikacji, a `session_state` przechowuje wyłącznie stan bieżącej sesji i widgetów.

## 15. Graficzny edytor projektu

Graf, drzewo, inspektor i formularzowy edytor połączeń pokazują ten sam `ProjectGraph`. Kliknięcie węzła synchronizuje wybór w drzewie. Callback zawiera project_id, instance_id i token rewizji, dzięki czemu opóźnione zdarzenie nie nadpisuje nowszego wyboru.

Węzeł pokazuje nazwę instancji, reusable definition, wersję, PINNED/LATEST, status, wejścia, outputy, artefakty, użycia, ostrzeżenie i lokalne nadpisanie. Kolor nie jest jedynym nośnikiem znaczenia; używane są ikony i etykiety.

### 15.1. Przesuwanie i Auto spread

Karta ma widoczny uchwyt `DRAG`, niższy próg rozpoczęcia przeciągania i niezależny zapis pozycji. `Auto spread` układa węzły warstwowo z większym odstępem i wielokrotnymi przejściami barycentrycznymi, aby ograniczyć krzyżowanie połączeń. Krawędzie wychodzą z rzeczywistych portów, a ścieżki zaznaczonego węzła są podświetlane.

Usunięcie `view.json` nie uszkadza projektu. Automatyczny layout może odtworzyć diagram. Ręczne położenia są zachowywane po rerunie i restarcie.

### 15.2. Tryb awaryjny

Graficzny komponent nie jest jedyną metodą obsługi. Projekt pozostaje edytowalny przez:

- drzewo;
- tabelę kroków;
- formularze instancji;
- oddzielne Input connections i Output connections;
- tekstowe statusy i diagnostykę.

## 16. Nawigacja, i18n, statusy, eventy i debug

### 16.1. Localization coverage

Platforma wykorzystuje centralne i18n. Każda stabilna fraza interfejsu musi być przekazana przez `_tr()` albo wrapper `Widgets`, który jawnie wywołuje tłumaczenie. `english.json` jest kanonicznym katalogiem źródłowym; nowe krytyczne ekrany mają dostarczone wartości polskie i nie mogą polegać wyłącznie na automatycznym translatorze. Panel administratora inwentaryzuje klucze, pokazuje pokrycie katalogów i blokuje certyfikację, jeżeli About, Packages albo System Integrity zawierają brakujące lub pozornie nieprzetłumaczone wartości.

Interfejs może być automatycznie lokalizowany zgodnie z profilem, organizacją albo przeglądarką, ale użytkownik może wybrać język ręcznie. Automatyczne tłumaczenie jest jawnie włączaną pomocą dla braków, a nie zamiennikiem kompletnego katalogu wydania. Graf nie zmienia języka ani motywu.

Layout może różnić się dla respondenta, operatora, analityka, menedżera i administratora. Role mają inny zakres paneli, lecz pracują na tym samym projekcie i artefaktach.

Statusy obejmują `DRAFT`, `PENDING`, `RUNNING`, `READY`, `STALE`, `WAITING_FOR_INPUT`, `BLOCKED`, `FAILED` i `ARCHIVED`. EventBus zapisuje zdarzenia biznesowe, a debug jest mechanizmem diagnostycznym. Wyłączenie debug zatrzymuje kolekcję nowych wpisów, ale nie wyłącza statusów, eventów, historii ani błędów biznesowych.

![](docs/images/admin_3.3.57.png "Panel administratora")

*Rysunek 3. Trzy niezależne audyty oraz wspólny raport administracyjny.*

## Localization / lokalizacja interfejsu

Każdy stabilny tekst interfejsu jest kierowany przez `_tr()` albo przez wrapper `Widgets`, który wywołuje centralny mechanizm i18n. `english.json` jest kanonicznym katalogiem źródłowym, a wydanie zawiera kompletne wartości polskie dla bieżących ekranów. Panel administratora porównuje statyczny inwentarz fraz z katalogami, wskazuje braki i chroni przed regresją polegającą na dodaniu tekstu bez tłumaczenia. Automatyczne tłumaczenie brakujących fraz może zostać włączone jawnie, ale nie tłumaczy danych użytkownika, SQL, ścieżek, identyfikatorów ani sekretów.

## 17. Panel administratora i oryginalność instalacji

W układzie Admin znajduje się panel **System integrity and documentation**.

### 17.1. original_ui_manifest

`config/original_ui_manifest.json` zawiera SHA-256 plików bazowego UI. Audyt rozróżnia:

- ORIGINAL - byte-identical;
- APPROVED_CHANGE - celowa modyfikacja zapisana w `original_ui_exceptions.json`;
- UNEXPECTED_CHANGE - różnica bez zatwierdzenia;
- MISSING - brak pliku.

Administrator widzi, co jest nadal oryginalne, co świadomie zmieniono i co wymaga analizy.

### 17.2. Integralność bieżącego wydania

`FILE_MANIFEST_SHA256.txt` opisuje certyfikowane pliki wydania. Katalogi użytkownika, logi, cache i odpowiedzi są wykluczone. Statusy EXACT, MODIFIED, MISSING i UNTRACKED pozwalają odróżnić zmianę kodu od normalnego stanu aplikacji.

### 17.3. Documentation validation

`config/documentation_registry.json` definiuje bieżące dokumenty, minimalną treść, wymagane frazy, politykę wersji, źródła sidecar PDF/DOCX, dokumenty historyczne i starą terminologię. Walidacja pokazuje CURRENT, INVALID, MISSING, OUTDATED, HISTORICAL i UNREGISTERED. Sprawdza również spójność nazwy produktu, wersji, autora i kontaktu w metadanych.

Ta sama implementacja `core.system_integrity` jest używana w panelu, skryptach i testach. Nie istnieją dwie różne definicje poprawnej instalacji.

## 18. Bezpieczeństwo

Sekrety nie są zapisywane w definicjach, projektach, raportach ani eksportach. Ustawienia providera AI przechowują tylko bezpieczne metadane, a klucz pochodzi z `.env` albo magazynu globalnego. Konfiguracje i logi są maskowane.

Formularze, odpowiedzi i dataset mogą zawierać dane osobowe, dlatego publikacja oraz eksport wymagają jawnej decyzji. Diagram projektu pokazuje nazwy i metadane artefaktów, a nie próbki danych. Operacje kontaktowe są oddzielnymi klockami i muszą weryfikować zgodę lub podstawę prawną.

## 19. Gotowe projekty

Wydanie dostarcza między innymi:

1. „Ankieter - pełny przepływ”;
2. „Klasteryzacja i podobieństwo”;
3. „Połączenie odpowiedzi z CRM”;
4. „PyCaret z lekcji”;
5. „Dopasowanie klienta do uczestników”;
6. „Dopasowanie podanego klienta”.

Każdy jest zwykłym `ProjectGraph`. Instalacja przykładów jest idempotentna. Definicje pozostają edytowalne i reusable.

## 20. Testowanie i brama wydania

Brama wydania obejmuje:

- testy jednostkowe i regresyjne;
- wykonanie przykładowych projektów;
- wygenerowanie bogatych raportów HTML;
- kontrolę typowanych portów i cykli;
- synchronizację grafu, drzewa i edytora;
- i18n, compileall i JavaScript;
- admin System integrity;
- Documentation validation;
- manifest plików i SHA-256;
- test dokładnie świeżo rozpakowanego finalnego ZIP-a.

Pominięty test jest jawnie oznaczany jako SKIP, a nie zaliczany. Wydanie nie jest uznawane za gotowe wyłącznie na podstawie kompilacji źródeł.

## 21. Uruchomienie

```bash
python -m venv .venv
source .venv/bin/activate             # Ubuntu / Linux / macOS
# .\\.venv\\Scripts\\Activate.ps1   # Windows PowerShell
python -m pip install -r requirements.txt
cp .env.example .env
streamlit run app.py
```

Po uruchomieniu administrator powinien wykonać System integrity, otworzyć projekt demonstracyjny, sprawdzić `Run project`, wygenerować wynik i zweryfikować lineage.

## 22. Podsumowanie

Ankieterm Block Platform 3.3.57 jest biblioteką niezależnych, wersjonowanych klocków z typowanymi portami. Projekt jest wyłącznie grafem ich instancji. Interfejs, runtime, artefakty, AI i administracja korzystają z jednego modelu oraz zachowanych mechanizmów `SharedVar`, AppState, Status i EventBus. Oryginalność powłoki jest mierzalna przez `original_ui_manifest`, a **Documentation validation** zapewnia, że instrukcje odpowiadają rzeczywistemu wydaniu.

## 23. Zasady rozszerzania platformy

Nowy typ klocka powinien być dodawany jako niezależna definicja z własnym kontraktem portów, walidacją, wykonawcą i przyjaznym edytorem. Nie należy tworzyć specjalnego typu projektu, drugiego routera ani osobnego magazynu stanu tylko dlatego, że nowy przypadek biznesowy ma inną nazwę. Jeżeli nowy element potrzebuje informacji o aktywnym artefakcie, powinien korzystać z repozytorium artefaktów oraz bezpiecznego deskryptora w SharedVar. Jeżeli potrzebuje komunikacji z interfejsem, powinien używać istniejącego EventBus, Status i centralnego i18n.

Każde rozszerzenie musi określić: kompatybilne wejścia, wyjścia, krotność portów, strategię fingerprintu, sposób maskowania sekretów, zachowanie przy braku pakietu opcjonalnego, historię AI i fallbacku oraz testy regresyjne. Edytor powinien umożliwiać pracę bez surowego JSON-a; JSON pozostaje narzędziem eksperckim. Dokumentację nowego typu należy dopisać do rejestru dokumentacji albo świadomie sklasyfikować jako historyczną. Dzięki temu panel Admin może wykryć sytuację, w której kod został rozszerzony, lecz instrukcja lub manifest nadal opisuje starszy produkt.

## AI LIVE examples and honest quality measurement

Projects marked as `ai_example` may declare `requires_external_provider=true`. Such a project is evaluated by the shared project policy `ai_required`; its Report block may call AI during `Run project`, and the execution view blocks the demonstration until a provider is configured. A deterministic fallback is useful for offline functional testing, but it is never presented as evidence of external-model quality.

The platform distinguishes two measurements:

- **Report template quality** - deterministic preflight of sections, evidence rules, counterarguments and confidence requirements;
- **Live AI quality** - observable only after an actual provider call, with provider/model/outcome recorded in AI disclosure and assistance history.

Credentials remain global and are never stored in `ProjectGraph`, block definitions or reports.
