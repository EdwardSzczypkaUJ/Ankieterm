# Zmiany specyficzne dla wydania 3.3.56

Wydanie dodaje spójny branding panelu About i raportów, pełnoszerokościowy
układ tytułu oraz opisu, sześć osobnych wierszy metadanych i powiększony
monogram. Do dokumentacji włączono 11 raportów ProjectGraph w formatach HTML
i PDF, wygenerowanych przez OpenAI z modelem `gpt-4.1-mini`. Dwa przebiegi
formularzowe użyły danych oznaczonych `is_test=true`, a tymczasowe odpowiedzi
zostały usunięte po zakończeniu. Autorem oprogramowania jest Edward Szczypka, kontakt:
edward@szczypka.guru. Widoczne daty są prezentowane bez technicznego separatora T.

# Dostawa Ankieterm Block Platform 3.3.56

**Autor:** Edward Szczypka  
**Kontakt:** edward@szczypka.guru

Wydanie 3.3.56 porządkuje produkt, dokumentację i administracyjną kontrolę instalacji. Zachowuje tylko jeden model projektu - `ProjectGraph` - oraz istniejące mechanizmy i18n, Status, EventBus, AppState i SharedVar.

## Najważniejsze elementy wydania

- **Lokalizacja bez cofania rozwoju:** jawne `_tr()` w About, pełny katalog EN/PL, krytyczna brama lokalizacji i osobna zakładka Admin -> Localization.
- **Rozliczenie wszystkich pakietów:** `Total = OK + Missing + Version mismatch + Unknown + Not applicable + Invalid`, wraz z listą każdej pozycji niezaliczonej do `OK`.
- **Starter do natychmiastowej pracy:** gotowe `BlockLibrary`, `Projects_Graph` i katalog `examples` są zachowane w dostarczanej paczce.


1. **System integrity** w panelu administratora:
   - Original UI baseline z `config/original_ui_manifest.json`;
   - approved platform changes z `config/original_ui_exceptions.json`;
   - Current release integrity względem `FILE_MANIFEST_SHA256.txt`;
   - Documentation validation względem `config/documentation_registry.json`.
2. **Report Quality Preflight**, który pokazuje dokładnie, w których sekcjach brakuje instrukcji oddzielających fakty, interpretacje, ryzyka i rekomendacje.
3. Ulepszony graf projektu: widoczny uchwyt przeciągania, większe porty, `Auto spread`, czytelniejsze krawędzie i podświetlanie ścieżek wybranego węzła.
4. Spójny branding Ankieterm Block Platform 3.3.56 z informacją o bazowej powłoce 2.6.23.
5. Aktualna dokumentacja architektury i tutorial klasteryzacji zgodny z faktycznym interfejsem.
6. **Pełne rozliczenie pakietów**: każda linia wymagań jest widoczna i zaklasyfikowana; suma kategorii zawsze wyjaśnia `Total`.
7. **Ochrona lokalizacji**: wszystkie stabilne teksty panelu About i nowych ekranów przechodzą przez `_tr()`, a panel administratora oraz release gate wykrywają braki katalogów i teksty omijające i18n.
8. **Starter**: paczka zachowuje 46 bazowych i 21 AI LIVE reusable definitions, sześć bazowych i cztery AI LIVE `Projects_Graph` oraz deklaratywne przykłady.

## Najważniejsze pliki

- `ANKIETERM_BLOCK_PLATFORM_V3.pdf` - pełna architektura;
- `ANKIETERM_3.3.56_TUTORIAL_RAPORT_KLASTERYZACJI_KROK_PO_KROKU.pdf` - instrukcja praktyczna;
- `ADMIN_INTEGRITY_AND_DOCUMENTATION_VALIDATION_3.3.56.md` - panel administracyjny;
- `REPORT_QUALITY_AND_GRAPH_USABILITY_3.3.56.md` - jakość raportów i graf;
- `RELEASE_VALIDATION_REPORT_3.3.56.md` - końcowa walidacja;
- `AI_LIVE_EXAMPLES_3.3.56.md` - konfiguracja prawdziwego providera i rozróżnienie jakości szablonu od jakości odpowiedzi modelu;
- `docs/examples/sample_reports/README.md` - galeria wszystkich 19 przykładowych raportów PDF wraz z katalogiem SHA-256;
- `RELEASE_MANIFEST_3.3.56.json` i `SHA256SUMS.txt` - integralność dostawy.

## Pierwsze uruchomienie

Po rozpakowaniu do nowego katalogu wykonaj kroki z `INSTALLATION_3.3.56.md`, a następnie uruchom `streamlit run app.py`. Administrator powinien wejść do `Configuration -> System integrity and documentation`, wykonać ponowny audyt i sprawdzić, czy wszystkie trzy kontrole mają status PASS.

## Zawartość startera

Paczka zawiera edytowalny `BlockLibrary` z 67 definicjami, dziesięć katalogów w `Projects_Graph` (6 bazowych + 4 AI LIVE) oraz pełny deklaratywny katalog `examples`. Szczegółowy wykaz znajduje się w `STARTER_CONTENT_3.3.56.json`. Starter jest celowo traktowany jako zmienny stan roboczy: można go modyfikować, a audyt integralności kodu nie zgłasza tych świadomych zmian jako uszkodzenia aplikacji.

## AI LIVE examples

Wydanie 3.3.56 koryguje semantykę przykładów AI. Cztery projekty **AI LIVE** wymagają rzeczywiście skonfigurowanego OpenAI/OpenAI-compatible albo Ollama i nie przedstawiają deterministycznego fallbacku jako dowodu jakości modelu. Wynik Report Quality 100/100 oznacza jakość szablonu raportu i reguł dowodowych. Jakość zewnętrznego AI można ocenić dopiero po rzeczywistym wykonaniu z działającym providerem.

Konfiguracja jest dostępna bezpośrednio w `Overview and management -> Live AI demonstration readiness`. Ekran `Run project` pozostaje zablokowany dla tych projektów, dopóki zewnętrzny provider nie jest skonfigurowany.
