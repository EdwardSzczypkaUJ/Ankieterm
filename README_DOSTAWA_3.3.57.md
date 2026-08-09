# Dostawa Ankieterm Block Platform 3.3.57

**Autor:** Edward Szczypka<br>
**Kontakt:** [edward@szczypka.guru](mailto:edward@szczypka.guru)<br>
**Data wydania:** 2026-08-07

## Charakter wydania

Ankieterm Block Platform 3.3.57 jest wydaniem naprawczym opartym na pełnym
wydaniu funkcjonalnym 3.3.56. Nie zmienia modelu `ProjectGraph`, formatu
projektów, bloków, danych użytkownika ani konfiguracji providera AI. Pełny
opis funkcji wprowadzonych w poprzednim wydaniu pozostaje dostępny w
[README_DOSTAWA_3.3.56.md](README_DOSTAWA_3.3.56.md) oraz
[RELEASE_NOTES_3.3.56.md](RELEASE_NOTES_3.3.56.md).

## Zakres poprawki 3.3.57

Wersja 3.3.57 usuwa pojedynczy błąd Ruff `I001` w teście pakowania frontendu
grafu. Nadmiarowa pusta linia w bloku importów powodowała czerwony wynik CI,
mimo że pełna brama regresyjna wersji 3.3.56 zaliczyła wszystkie testy.
Poprawkę zweryfikowano lokalnie przy użyciu Ruff 0.16.1 oraz w GitHub Actions
dla Pythonów 3.11, 3.12 i 3.13. Kontrole dla pushu, Pull Requestu i commita
scalającego do `main` zakończyły się sukcesem.

## Najważniejsze pliki bieżącej dostawy

- `RELEASE_NOTES_3.3.57.md` — zakres i uzasadnienie wydania naprawczego;
- `INSTALLATION_3.3.57.md` — instalacja na Windows i Ubuntu;
- `SYSTEM_REQUIREMENTS_3.3.57.md` — zależności systemowe dla runtime i budowania dokumentacji;
- `SOURCE_MANIFEST_3.3.57.json` — maszynowy manifest źródeł wydania;
- `FILE_MANIFEST_SHA256.txt` — sumy SHA-256 plików bieżącej instalacji;
- `docs/MANIFEST_DOKUMENTACJI.md` — indeks wymaganej dokumentacji;
- `docs/examples/sample_reports/README.md` — galeria 19 przykładowych raportów PDF.

Publiczna galeria 11 raportów ProjectGraph pozostaje pod trwałym adresem
[projectgraph_ai_reports_3.3.56](docs/examples/projectgraph_ai_reports_3.3.56/README.md).
Jej pliki HTML, PDF, obrazy grafów, snapshoty i sumy kontrolne nie są
regenerowane ani przenoszone, dzięki czemu wcześniej opublikowane linki
zachowują ważność.

## Pierwsze uruchomienie i kontrola administratora

Po instalacji zgodnej z `INSTALLATION_3.3.57.md` uruchom:

```text
streamlit run app.py
```

Następnie przejdź do `Configuration -> System integrity and documentation`.
W panelu Admin uruchom ponowny audyt i sprawdź osobno:

1. **System integrity** — zgodność bieżących plików z manifestem SHA-256;
2. **Original UI baseline** — zgodność z bazą i zatwierdzonymi wyjątkami;
3. **Documentation validation** — kompletność oraz aktualność dokumentacji.

Dla niezmodyfikowanej, kompletnej instalacji końcowe kontrole powinny mieć
status PASS. Lokalne sekrety, w tym `.env`, nie należą do publicznego
manifestu wydania i nie powinny być dodawane do repozytorium.

## Zgodność aktualizacji

Aktualizacja z 3.3.56 do 3.3.57 nie wymaga migracji projektów, baz odpowiedzi,
artefaktów ani ustawień. Zalecana jest instalacja w nowym katalogu, a następnie
przeniesienie wyłącznie świadomie wybranej konfiguracji lokalnej. Nie należy
nadpisywać działającego katalogu aplikacji podczas aktywnego procesu
Streamlit.
