# Lokalna weryfikacja plików instalacji - Ankieterm 3.3.57

**Autor:** Edward Szczypka<br>
**Kontakt:** edward@szczypka.guru

## Cel

Kontrola integralności wydania porównuje pliki programu z `FILE_MANIFEST_SHA256.txt`. Pliki tworzone lokalnie - na przykład `.env` zawierający konfigurację dostawcy AI - nie należą do niezmiennego wydania i dlatego początkowo są oznaczane jako `UNTRACKED`.

Administrator może jawnie zweryfikować aktualny odcisk SHA-256 takiego pliku. Weryfikacja nie ukrywa zmian i nie wyłącza audytu. Dodaje osobną, czytelną klasyfikację:

- `EXACT` - zgodny z manifestem wydania;
- `VERIFIED_LOCAL` - dodatkowy plik lokalny zgodny z odciskiem zatwierdzonym przez administratora;
- `VERIFIED_LOCAL_OVERRIDE` - plik wydania został lokalnie zmieniony, a jego bieżący odcisk został jawnie zatwierdzony;
- `VERIFICATION_STALE` - zweryfikowany plik zmienił się po zatwierdzeniu;
- `VERIFICATION_ORPHANED` - wpis w rejestrze istnieje, lecz pliku już nie ma;
- `UNTRACKED`, `MODIFIED`, `MISSING` - odchylenia bez aktualnego zatwierdzenia.

## Bezpieczeństwo

Lokalny rejestr znajduje się w:

```text
config/local_integrity_trust.json
```

Rejestr przechowuje wyłącznie:

- ścieżkę względną;
- SHA-256;
- uzasadnienie;
- datę i osobę zatwierdzającą;
- kategorię pliku;
- rozmiar.

Nie zapisuje zawartości `.env`, kluczy API, haseł, tokenów ani innych sekretów. Sam rejestr jest lokalnym stanem administratora, nie jest dodawany do manifestu wydania ani do paczki dystrybucyjnej.

Weryfikacja jest przypięta do konkretnego odcisku. Po zmianie klucza API lub innej zawartości plik otrzymuje `VERIFICATION_STALE` i musi zostać ponownie sprawdzony.

Nie można zatwierdzić:

- `FILE_MANIFEST_SHA256.txt`;
- `config/original_ui_manifest.json`;
- `config/original_ui_exceptions.json`;
- samego rejestru lokalnych zatwierdzeń;
- ścieżki wychodzącej poza katalog aplikacji;
- dowiązania symbolicznego.

## Obsługa w panelu administratora

1. Otwórz:

   ```text
   Configuration
   -> System integrity and documentation
   -> Current release
   ```

2. Uruchom audyt.
3. Rozwiń `Verify a local file or local override`.
4. Wybierz `.env` albo inny plik oznaczony jako `UNTRACKED`, `MODIFIED` lub `VERIFICATION_STALE`.
5. Wpisz uzasadnienie.
6. Potwierdź, że sprawdziłeś plik.
7. Naciśnij `Verify current file fingerprint`.

Po ponownym audycie `.env` będzie pokazany jako `VERIFIED_LOCAL`. Jeżeli jego treść się zmieni, status automatycznie przejdzie na `VERIFICATION_STALE`.

## Cofnięcie zatwierdzenia

W sekcji `Manage local verifications` wybierz plik i naciśnij `Revoke local verification`. Plik wróci do zwykłej klasyfikacji wynikającej z manifestu wydania.

## Ważne rozróżnienie

Lokalna weryfikacja wydania nie zmienia wyniku osobnego audytu `Original UI baseline`. Jeżeli plik należący do oryginalnego interfejsu został zmieniony bez wpisu w `original_ui_exceptions.json`, nadal będzie oznaczony jako `UNEXPECTED_CHANGE` w kontroli oryginalności UI.
