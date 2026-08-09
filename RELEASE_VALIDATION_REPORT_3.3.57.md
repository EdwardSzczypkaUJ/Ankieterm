# Raport walidacji Ankieterm Block Platform 3.3.57

**Autor oprogramowania i dokumentacji:** Edward Szczypka<br>
**Kontakt:** edward@szczypka.guru<br>
**Data wydania:** 2026-08-07<br>
**Charakter wydania:** hotfix CI i domknięcie kontraktu wydawniczego

## Zakres wydania

Wydanie 3.3.57 zachowuje funkcjonalną bazę Ankieterm Block Platform 3.3.56 i usuwa blokujący publikację błąd formatowania importów Ruff `I001`. Hotfix nie tworzy drugiego modelu projektu ani alternatywnego runtime. Kanonicznym modelem pozostaje `ProjectGraph`, a współdzielone mechanizmy `SharedVar`, `AppState`, `EventBus`, `Status`, centralne i18n oraz Biblioteka klocków pozostają częścią tej samej architektury.

Zakres wydawniczy obejmuje również ujednolicenie metadanych produktu, aktualizację dokumentacji bieżącej do 3.3.57, przebudowę sidecarów DOCX/PDF oraz zachowanie materiałów historycznych i stabilnej galerii raportów ProjectGraph z wydania 3.3.56. Numery wersji historycznych nie są globalnie zamieniane, jeżeli opisują moment wprowadzenia funkcji albo stabilny, kontrolowany artefakt.

## Walidacja dokumentacji

Każdy dokument bieżący jest rejestrowany w `config/documentation_registry.json` i sprawdzany przez `scripts/validate_documentation.py`. Kontrola obejmuje obecność pliku, minimalną treść, wymagane frazy, aktualną wersję, relację źródło-sidecar oraz klasyfikację materiałów historycznych. Dokumenty historyczne pozostają dostępne, ale nie udają instrukcji bieżącego wydania.

Główny dokument architektury oraz tutorial klasteryzacji mają aktualne źródła Markdown, sidecary DOCX i PDF oraz kontrolę wizualną. PDF architektury w katalogu głównym i `docs/v3` jest identyczny bajtowo. Galeria 19 przykładowych raportów zachowuje pliki PDF, liczbę stron, rozmiary i sumy SHA-256; zmieniana jest wyłącznie deklaracja wersji katalogu dokumentacji.

## Integralność i administracja

Audyt `Original UI baseline` korzysta z `config/original_ui_manifest.json` oraz zatwierdzonych wyjątków. Plik identyczny z bazą otrzymuje status `ORIGINAL`, świadoma zmiana platformy `APPROVED_CHANGE`, a nieznana różnica `UNEXPECTED_CHANGE`. Oddzielny audyt bieżącego wydania porównuje pliki z manifestem SHA-256 i nie zastępuje kontroli oryginalności interfejsu.

Lokalne pliki konfiguracyjne, na przykład `.env`, mogą zostać jawnie zweryfikowane przez administratora bez zapisywania ich treści lub sekretów. Zmiana zweryfikowanego pliku powoduje `VERIFICATION_STALE` i wymaga ponownej decyzji administratora.

## Jakość raportów i AI

`Report Quality Preflight` rozdziela fakty, interpretacje, ryzyka i rekomendacje oraz wskazuje brakujące instrukcje evidence-based. Jakość szablonu raportu nie jest utożsamiana z jakością odpowiedzi zewnętrznego modelu. Projekty AI LIVE wymagają rzeczywiście skonfigurowanego providera, a niejawny fallback lokalny nie może być przedstawiany jako dowód jakości AI.

## Końcowa brama wydania

Liczbowym źródłem prawdy dla końcowej bramy jest raport generowany w katalogu `validation`, a nie ręcznie wpisana liczba w tym dokumencie. Brama obejmuje izolowane partie testów, kompilację, walidację dokumentacji, integralność instalacji, zgodność UI, lokalizację, pakiety, runtime, przykłady, raporty i artefakty. Pominięty test jest oznaczany jako `SKIP`; nie jest liczony jako zaliczony.

Po uzyskaniu pozytywnego wyniku pełnej bramy generowane są końcowe manifesty plików. Następnie budowany jest ZIP, rozpakowywany do pustego katalogu i sprawdzany ponownie jako dokładny artefakt dostawy. Dopiero pozytywny audyt świeżo rozpakowanego finalnego ZIP-a kończy certyfikację wydania.

## Finalny ZIP

Finalny ZIP nie może zawierać kluczy API, lokalnych odpowiedzi użytkowników, cache, logów, tymczasowych workspace'ów ani innych sekretów. Powinien zawierać aktualną dokumentację, edytowalny `BlockLibrary`, projekty demonstracyjne, katalog `examples`, manifesty integralności oraz raporty walidacyjne. Sumy SHA-256 artefaktu są obliczane dopiero po zakończeniu wszystkich zmian, aby sam zapis późniejszego raportu nie unieważnił archiwum.

## Wniosek

Wydanie 3.3.57 jest przygotowywane jako kontrolowany hotfix bez cofania funkcjonalności 3.3.56. Dokumentacja, system integrity, `original_ui_manifest`, `Report Quality Preflight`, AI LIVE i procedura finalnego ZIP-a pozostają częścią jednego kontraktu wydawniczego. Publikacja jest dopuszczalna wyłącznie po pozytywnym wyniku pełnej bramy i kontroli dokładnie tego archiwum, które zostanie przekazane użytkownikom.
