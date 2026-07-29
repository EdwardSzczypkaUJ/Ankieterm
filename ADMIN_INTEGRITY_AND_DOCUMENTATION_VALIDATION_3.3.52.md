# System integrity i walidacja dokumentacji - Ankieterm 3.3.52

**Autor:** Edward Szczypka  
**Kontakt:** edward@szczypka.guru

Panel administratora **System integrity and documentation** służy do wykrywania niekontrolowanych zmian instalacji i nieaktualnych instrukcji. Nie zastępuje kontroli wersji ani backupu, ale daje operatorowi jedno miejsce, w którym może porównać bieżący katalog programu z certyfikowanymi manifestami.

## Dostęp

Panel jest umieszczony wyłącznie w układzie Admin:

```text
Configuration
-> System integrity and documentation
```

Nie pojawia się w layoutach użytkownika końcowego. Kontrola może zostać uruchomiona ponownie przyciskiem `Run audit again`. Wynik jest również zapisywany do `validation/ADMIN_SYSTEM_AUDIT_3.3.52.json`.

## Original UI baseline

Źródłem prawdy jest `config/original_ui_manifest.json`. Manifest zawiera ścieżki i SHA-256 plików pochodzących z oryginalnej powłoki Ankietera. Każdy plik otrzymuje jeden z czterech statusów:

- **ORIGINAL** - aktualny plik jest byte-identical względem bazy;
- **APPROVED_CHANGE** - plik różni się, lecz jego ścieżka i powód zostały jawnie zapisane w `config/original_ui_exceptions.json`;
- **UNEXPECTED_CHANGE** - plik różni się bez zatwierdzonego powodu;
- **MISSING** - pliku nie ma w instalacji.

Wskaźnik `Original UI compatibility` liczy ORIGINAL i APPROVED_CHANGE jako zgodne z kontrolowanym wydaniem. Nie nazywa zaakceptowanych modyfikacji plikami oryginalnymi. Pozwala więc uczciwie odróżnić zachowaną bazę od zmian wymaganych przez Block Platform.

## Current release integrity

Druga zakładka porównuje pliki instalacji z `FILE_MANIFEST_SHA256.txt`. Pomijane są katalogi zmienne: `Projects_Graph`, `BlockLibrary`, cache, logi, odpowiedzi, walidacja i tymczasowe workspace'y edytorów. Statusy:

- **EXACT** - zgodność z certyfikowanym wydaniem;
- **MODIFIED** - inna suma kontrolna;
- **MISSING** - plik wydania został usunięty;
- **UNTRACKED** - plik nie należy do manifestu i nie jest dozwolonym stanem użytkownika.

Jeżeli administrator celowo zmienia kod, panel pokaże MODIFIED. Nie należy dopisywać takiej zmiany do manifestu ręcznie; manifest musi być generowany ponownie podczas kontrolowanego procesu wydawniczego.

## Documentation validation

## Localization coverage

Czwarta kontrola administratora inwentaryzuje statyczne frazy interfejsu i sprawdza trzy warstwy: użycie `_tr()` lub wrappera świadomego tłumaczeń, obecność kanonicznego klucza w `english.json` oraz możliwość rozwiązania klucza w zainstalowanych katalogach językowych. Dla ekranów About, Packages i System Integrity obowiązuje krytyczny baseline EN/PL. Brak wartości, pusta wartość albo skopiowany angielski tekst w katalogu polskim jest zgłaszany jako problem, a nie ukrywany przez fallback.

Panel pokazuje osobno liczbę fraz źródłowych, pokrycie katalogu, znaczące tłumaczenia, kopie nieprzetłumaczone i błędy placeholderów. Automatyczny translator pozostaje opcjonalny; wydanie dostarcza wbudowane polskie wartości dla nowych krytycznych ekranów i nie wymaga klucza AI, aby About był po polsku.

## Package accounting

Panel Packages korzysta z tej samej zasady kompletności co audyt dokumentacji: każda aktywna linia `requirements.txt` musi trafić do dokładnie jednej klasy. Administrator widzi równanie `Total = OK + Missing + Version mismatch + Unknown + Not applicable + Invalid` oraz tabelę wszystkich elementów poza `OK`. Jeżeli suma klas nie zgadza się z `Total`, panel zgłasza niespójność zamiast pokazywać pozornie poprawne liczniki.


Trzecia zakładka korzysta z `config/documentation_registry.json`. Rejestr definiuje:

- dokumenty wymagane dla wersji 3.3.52;
- minimalną liczbę słów lub rozmiar pliku;
- wymagane frazy, np. `ProjectGraph`, `SharedVar`, `original_ui_manifest`;
- politykę wersji;
- dokument źródłowy dla PDF/DOCX;
- wzorce historycznych i ignorowanych plików;
- nieaktualne nazwy produktu, których nie wolno używać w bieżących dokumentach.

Statusy dokumentacji:

- **CURRENT** - dokument spełnia reguły;
- **INVALID** - istnieje, lecz ma nieaktualną wersję, brakujące frazy, zbyt małą treść, uszkodzone linki lub niespójne metadane;
- **MISSING** - wymagany dokument nie istnieje;
- **OUTDATED** - dodatkowy dokument wygląda na bieżący, ale opisuje starsze wydanie lub starą nazwę produktu;
- **HISTORICAL** - jawnie przeniesiony do katalogu historii;
- **UNREGISTERED** - dokument nie jest częścią bieżącego rejestru.

Lista problemów zawiera nie tylko nazwę pliku, lecz również przyczynę i proponowany kierunek poprawy. Dokumenty historyczne nie blokują wydania. Dokument OUTDATED w katalogu głównym jest ostrzeżeniem, ponieważ użytkownik mógłby potraktować go jako aktualny manual.

## Walidacja metadanych

Kontrola sprawdza zgodność publicznej nazwy, wersji, autora i kontaktu pomiędzy `core/version.py`, `ankieterm_blocks/version.py`, `config/app_metadata.json`, `config/config.json`, `pyproject.toml` oraz `CITATION.cff`. Wersja bazowej powłoki 2.6.23 może występować jako `base_version`, ale nie może zastępować publicznej wersji platformy.

## Użycie w procesie wydania

Ta sama logika jest dostępna poza Streamlit:

```bash
python scripts/audit_system_integrity.py
python scripts/validate_documentation.py
```

Skrypty używają `core.system_integrity`, więc panel Admin i brama CI nie mają dwóch różnych implementacji. Po wygenerowaniu dokumentów należy uruchomić walidację, następnie odtworzyć `FILE_MANIFEST_SHA256.txt`, zbudować ZIP, rozpakować go do pustego katalogu i powtórzyć audyt na dokładnym artefakcie dostawy.

## Reakcja na problemy

- UNEXPECTED_CHANGE: porównaj plik z wersją wydania; nie akceptuj automatycznie.
- MISSING: odtwórz plik z pełnego ZIP-a.
- MODIFIED: sprawdź, czy działa inna kopia programu albo narzędzie synchronizujące katalog.
- INVALID documentation: otwórz wskazane problemy i popraw bieżący dokument.
- OUTDATED: przenieś dokument do `docs/legacy/<version>` albo przygotuj nową wersję.
- UNTRACKED: usuń przypadkowy plik lub jawnie dodaj go do kontrolowanego procesu wydania.

Panel nie odczytuje sekretów ani danych odpowiedzi. Pokazuje wyłącznie metadane pliku, status i skrócone sumy SHA-256.
