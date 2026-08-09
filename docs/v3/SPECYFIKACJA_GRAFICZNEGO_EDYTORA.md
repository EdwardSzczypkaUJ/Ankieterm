# Specyfikacja graficznego edytora projektu - 3.3.57

## Źródło stanu

Frontend otrzymuje projekcję kanonicznego `ProjectGraph`, `GraphViewState`,
rejestru artefaktów i opcjonalnego `ProjectExecution`. Nie utrzymuje drugiego
grafu biznesowego. Zdarzenia przeglądarki są intencjami walidowanymi i zapisywanymi
przez serwer.

## Obszary robocze

- **Płótno** - węzły, porty, krawędzie, zoom, pan, fit, minimapa, wyszukiwanie i `Auto spread`;
- **Project Tree** - węższa, tekstowa reprezentacja tego samego grafu;
- **Edytor klocka** - natywny formularz wybranego typu;
- **Ports and connections** - formularzowe zarządzanie inputami i outputami;
- **Run project** - widok tylko do wykonania, bez kontrolek modyfikujących graf.

## Przesuwanie węzłów

Każda karta ma widoczny uchwyt przeciągania. Próg rozpoczęcia drag jest niski,
ale kliknięcie nadal wybiera węzeł. Podczas przesuwania aktualizowany jest tylko
węzeł, jego krawędzie i minimapa; pełne SVG nie jest przebudowywane. Zapis obsługuje
`pointerup`, `pointercancel` i `lostpointercapture` oraz atomowo scala współrzędne
z najnowszym `view.json`.

## Automatyczny layout

`Auto spread` układa DAG warstwami od źródeł do odbiorców. Uwzględnia rzeczywisty
rozmiar kart, większe odstępy, barycentrum poprzedników i deterministyczne
porządkowanie ograniczające krzyżowanie krawędzi. Nie jest uruchamiany po zwykłym
odświeżeniu i nie nadpisuje ręcznych pozycji bez jawnej decyzji użytkownika.

## Tryby

### Projektowanie

Dodawanie, kopiowanie, usuwanie, wyłączanie, wersje `PINNED/LATEST`, lokalne
overrides i osobne edytory wejść/wyjść. Kliknięcie lub podwójne kliknięcie węzła
otwiera właściwy natywny edytor.

### Wykonanie

Statusy `PENDING`, `RUNNING`, `READY`, `STALE`, `WAITING_FOR_INPUT`, `BLOCKED`
i `FAILED`, postęp, attempt, czas, liczby rekordów, log i artefakty. Callback UI
nie może zatrzymać runtime.

### Lineage

Artefakty wejściowe, wersje, fingerprinty, publiczne wyjścia, zależności
międzyprojektowe i propagacja `STALE`.

## Porty i krawędzie

Inputy i outputy są obsługiwane oddzielnie. Port `single` przyjmuje jedno źródło
i wymaga jawnego zastąpienia; port `multiple` przyjmuje wiele krawędzi atomowo.
Krawędź pokazuje porty, typ artefaktu, tryb wersji i status zgodności. Zgodne porty
są podświetlane, niezgodne mają wyjaśnienie.

## Synchronizacja

Każdy callback zawiera `project_id`, `node_id` i revision/token. Kliknięcie w
grafie wybiera tę samą instancję w drzewie, a wybór w drzewie centruje graf.
Spóźnione zdarzenia nie mogą zmienić projektu, języka, motywu ani nowszego wyboru.

## Dostępność i fallback

Kolor nie jest jedynym nośnikiem statusu. Dostępne są ikony, tekst i badge.
Jeżeli komponent graficzny nie działa, pełna edycja pozostaje dostępna przez
drzewo, tabelę, klawiaturę i formularzowy edytor połączeń.

## Widoczność połączeń

Po zaznaczeniu węzła jego krawędzie otrzymują wyższy kontrast i większą grubość, a pozostałe mogą zostać przygaszone. Etykiety portów są odsuwane od kart i nie mogą zasłaniać uchwytu przeciągania. Dla dużych grafów minimapa, wyszukiwanie oraz centrowanie na aktywnej instancji ograniczają konieczność ręcznego przewijania.

---

**Autor oprogramowania i dokumentacji:** Edward Szczypka<br>
**Kontakt:** edward@szczypka.guru
