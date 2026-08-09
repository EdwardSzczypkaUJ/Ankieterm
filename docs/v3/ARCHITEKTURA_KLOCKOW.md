# Architektura niezależnych klocków - Ankieterm Block Platform 3.3.57

## Reguła nadrzędna

W pakiecie `ankieterm_blocks` istnieje jedna abstrakcja projektu: `ProjectGraph`.
Domena procesu wynika wyłącznie z definicji, instancji i połączeń portów. Ankieta,
klasteryzacja, CRM, matching, dashboard i raport nie są typami projektu.

## Cztery podstawowe byty

### `BlockDefinition`

Globalna, reusable i wersjonowana definicja zapisywana w `BlockLibrary`. Deklaruje
typ, porty, kontrakt parametrów, walidację, implementację, autora, historię wersji i
miejsca użycia. Obsługuje `DRAFT`, `PUBLISHED` i `ARCHIVED`.

### `BlockInstance`

Konkretne użycie definicji w `ProjectGraph`. Wskazuje `definition_id`, tryb
`PINNED` albo `LATEST`, wersję rozwiązaną, lokalne nadpisania, status i publiczne
wyjścia. Usunięcie instancji nie usuwa definicji bibliotecznej.

### `ProjectExecution` / `StepExecution`

Niezmienna historia uruchomienia z planem topologicznym, attempt, statusem,
postępem, czasem, wejściowymi i wyjściowymi artefaktami, liczbami rekordów,
logiem i błędem. Runtime wykonuje prerekwizyty, obsługuje `WAITING_FOR_INPUT`,
wznowienie, retry i `PENDING/STALE`.

### `Artifact`

Wersjonowany wynik portu: dataset, schema, model, statystyki, formularz,
odpowiedzi, chart, report, plik albo tekst. Payload jest oddzielony od metadanych.
Artefakt przechowuje fingerprint, lineage, liczbę rekordów, kolumny, konfigurację
i miejsca użycia.

## Połączenia i typowane porty

`Connection` opisuje `source_instance.source_port -> target_instance.target_port`.
Walidator blokuje cykle, brak portu, niezgodny typ, przekroczenie krotności i użycie
prywatnego artefaktu innego projektu. Inputy i outputy są edytowane osobno, z
obsługą portów `single` oraz `multiple`.

## `GraphViewState`

Położenia węzłów, viewport, zoom i zwinięcie są zapisane oddzielnie od logiki
projektu. Ręczne przesunięcie nie tworzy nowej wersji biznesowej i nie oznacza
wyników jako `STALE`. `Auto spread` jest jawną operacją użytkownika, a zwykłe
otwarcie grafu zachowuje pozycje oznaczone `manual=true`.

## SharedVar i stan interfejsu

`SharedVar`, `AppState`, `Status` i `EventBus` są współdzielonymi mechanizmami
bazowej powłoki. SharedVar przenosi bezpieczne deskryptory aktywnego artefaktu,
wyboru węzła i głównego datasetu raportu. Nie przechowuje drugiej kopii DataFrame
ani drugiego grafu. Dzięki temu graf, drzewo, natywny edytor, AI i runtime używają
tego samego wyboru, np. `Grouping.grouped_dataset` z `_group_id`.

## Natywne edytory

Każdy typ klocka ma własny edytor dziedziczący po wspólnej klasie bazowej.
Wspólne dekoratory zapewniają ochronę błędów, kontrakty wejść i integrację AI,
ale nie zastępują logiki domenowej. JSON jest dostępny wyłącznie w opcjonalnych
narzędziach eksperckich.

## AI i lokalny fallback

Pomoc AI działa w schemacie `Generate -> Review -> Apply -> Save`. Propozycja
jest prezentowana przez edytor właściwy dla klocka: tabelę mapowania, listę
transformacji, Record Grouping Studio, karty wykresów albo sekcje raportu.
Raport i historia wskazują, czy użyto zewnętrznego AI, metody lokalnej, fallbacku
czy edycji ręcznej. Brak API key lub błąd providera nie jest ukrywany.

## Report Quality Preflight

Raport jest reusable klockiem z wielokrotnymi wejściami `datasets`, `charts`,
`models`, `forms` i `texts`. Preflight sprawdza jawne rozdzielenie faktów,
interpretacji, ryzyk i rekomendacji, powiązanie wniosków z dowodami,
kontrargumenty i ocenę pewności. Dla klasteryzacji sprawdza także preprocessing,
stabilność grup i trzy miary jakości.

## Administracja i integralność

Panel `System integrity and documentation` porównuje pliki UI z
`config/original_ui_manifest.json`, rozróżnia `ORIGINAL`, `APPROVED_CHANGE`,
`UNEXPECTED_CHANGE` i `MISSING`, kontroluje manifest SHA-256 wydania oraz
waliduje aktualność dokumentacji. Kontrola jest dostępna tylko w layoucie admina.

---

**Autor oprogramowania i dokumentacji:** Edward Szczypka<br>
**Kontakt:** edward@szczypka.guru
