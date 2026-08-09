# Architektura Ankieterm Block Platform 3.3.57

Ten krótki plik jest punktem wejścia do pełnej dokumentacji `ANKIETERM_BLOCK_PLATFORM_V3.pdf`.

Jedynym modelem projektu jest `ProjectGraph`. Biblioteka przechowuje niezależne definicje klocków, a projekt przechowuje ich instancje, wersje, lokalne nadpisania i połączenia typowanych portów. Wykonanie tworzy artefakty z lineage. Interfejs graficzny, drzewo, formularzowy edytor połączeń i runtime korzystają z tego samego stanu.

Platforma wykorzystuje centralne i18n, AppState, SharedVar, EventBus i Status zachowane z bazowej powłoki Ankieterm 2.6.23. SharedVar przenosi bezpieczne deskryptory aktywnych artefaktów i wyborów interfejsu; nie jest drugą bazą danych ani kopią całych DataFrame.

Pełna dokumentacja opisuje Bibliotekę klocków, wersjonowanie, publikację, porty, DAG, formularze, grupowanie, matching, wykresy, raporty, AI, runtime, artefakty, lineage, bezpieczeństwo, panel administracyjny, `original_ui_manifest` oraz Documentation validation.

**Autor:** Edward Szczypka<br>
**Kontakt:** edward@szczypka.guru
