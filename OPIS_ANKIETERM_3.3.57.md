# Ankieterm Block Platform 3.3.57 - opis projektu

**Autor:** Edward Szczypka<br>
**Kontakt:** edward@szczypka.guru

Ankieterm jest platformą no-code / low-code do składania kontrolowanych procesów z niezależnych klocków. Biblioteka przechowuje wersjonowane definicje, a projekt jest wyłącznie grafem ich instancji. Dzięki temu formularz, klasteryzacja, matching, raport sprzedażowy i audyt danych nie wymagają osobnych aplikacji ani osobnych modeli projektu.

Interfejs może różnić się zależnie od roli: respondent widzi formularz, operator wykonanie i statusy, analityk graf, dane i edytory, menedżer dashboardy i raporty, a administrator dodatkowo integralność, dokumentację, eventy i debug. Centralne i18n umożliwia lokalizację interfejsu, ale graf nie zmienia samoczynnie języka ani motywu.

Statusy, EventBus, AppState i SharedVar pochodzą z jednej architektury aplikacji. SharedVar synchronizuje aktywny projekt, wybrany klocek i deskryptory artefaktów, lecz nie zastępuje repozytorium danych. System zapisuje lineage, wersje, fingerprinty, liczbę rekordów i miejsca użycia.

Panel administratora porównuje oryginalny UI, bieżące wydanie i dokumentację. Dzięki temu można odróżnić zachowane oryginalne elementy, świadome modyfikacje platformy, nieoczekiwane zmiany i instrukcje, które nie odpowiadają już bieżącej wersji.

Kanonicznym modelem projektu jest `ProjectGraph`. Ten sam graf jest używany przez drzewo projektu, graficzne płótno, formularzowy edytor połączeń, ekran wykonania i lineage. Typowane porty ograniczają błędne połączenia, runtime wykonuje prerekwizyty w kolejności topologicznej, a zmiana konfiguracji oznacza zależne elementy jako `STALE` zamiast po cichu wykorzystywać nieaktualne wyniki.

Platforma wspiera ręczne projektowanie oraz opcjonalną pomoc AI. Propozycja AI jest najpierw pokazywana w edytorze właściwym dla klocka, następnie może zostać poprawiona i dopiero jawnie zapisana. Raporty rozdzielają fakty, interpretacje, ryzyka i rekomendacje, a panel jakości wskazuje brakujące instrukcje oraz dowody. Lokalizacja, motywy i zakres widocznych funkcji mogą być dopasowane do profilu użytkownika bez tworzenia drugiego systemu stanu.
