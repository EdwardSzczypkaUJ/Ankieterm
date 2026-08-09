# Macierz kryteriów akceptacji - Ankieterm Block Platform 3.3.57

> **Autor:** Edward Szczypka<br>
> **Kontakt:** edward@szczypka.guru

Legenda:

- `PASS` - kryterium ma test automatyczny, bramę weryfikatora albo rzeczywisty artefakt wykonania;
- `PASS / UI NOT_RUN` - model, kontrakt i frontend statyczny są sprawdzone, ale pełny klikalny `streamlit.testing.v1.AppTest` nie został wykonany w środowisku budowania;

| # | Kryterium | Status | Dowód |
|---:|---|:---:|---|
| 1 | Nie istnieje specjalny typ SurveyProject. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 2 | Nie istnieje osobne menu domenowe Ankiety wymagane do budowy projektu. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 3 | Projekt Ankieter jest grafem generycznych klocków. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 4 | Źródło można utworzyć bez projektu. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 5 | Model danych można utworzyć na dowolnym źródle. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 6 | Mapowanie można utworzyć bez projektu. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 7 | Filtr można utworzyć i przetestować bez projektu. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 8 | Schemat formularza można utworzyć bez projektu. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 9 | Publikator i kolektor są generycznymi klockami. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 10 | Grupowanie można zdefiniować bez projektu. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 11 | Dopasowanie można zdefiniować bez projektu. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 12 | Wykres i raport są reusable. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 13 | Każdy klocek pokazuje miejsca użycia. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 14 | Projekt korzysta z referencji do klocków. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 15 | Działa PINNED i LATEST. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 16 | Wynik klocka może zasilać kolejny klocek. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 17 | Publiczny wynik projektu może zasilać inny projekt. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 18 | Można łączyć wiele projektów. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 19 | Drzewo pokazuje tylko aktywny projekt. | PASS / UI NOT_RUN | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 20 | Projekt można uruchomić w całości. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 21 | Projekt Ankieter generuje pełny formularz, odpowiedzi i bogaty raport HTML. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 22 | Projekt klasteryzacji działa na dowolnym datasetcie. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 23 | Działa similar, complementary i mixed. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 24 | PyCaret jest opcjonalny. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 25 | Golden master nie traci funkcji. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 26 | Gotowe projekty działają po instalacji. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 27 | Każdy klocek przykładu jest edytowalny. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 28 | Testy regresji przechodzą. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 29 | Pełny ZIP i instalacja state-safe są weryfikowane. | PASS | testy rdzenia, deklaratywny katalog i wykonanie projektów przykładowych |
| 30 | Aktywny projekt ma interaktywną reprezentację jako DAG. | PASS / UI NOT_RUN | GraphProjection, GraphViewState, frontend grafu i testy synchronizacji/portów |
| 31 | Graf i drzewo korzystają z jednego modelu stanu i są zsynchronizowane. | PASS / UI NOT_RUN | GraphProjection, GraphViewState, frontend grafu i testy synchronizacji/portów |
| 32 | Węzły pokazują definicję, wersję, status, wejścia i aktualne wyjścia. | PASS / UI NOT_RUN | GraphProjection, GraphViewState, frontend grafu i testy synchronizacji/portów |
| 33 | Krawędzie pokazują typ artefaktu, wersję i tryb PINNED/LATEST. | PASS / UI NOT_RUN | GraphProjection, GraphViewState, frontend grafu i testy synchronizacji/portów |
| 34 | Nie można połączyć niezgodnych portów ani utworzyć cyklu. | PASS | GraphProjection, GraphViewState, frontend grafu i testy synchronizacji/portów |
| 35 | Widok ma tryby Projektowanie, Wykonanie i Lineage. | PASS / UI NOT_RUN | GraphProjection, GraphViewState, frontend grafu i testy synchronizacji/portów |
| 36 | Podczas uruchamiania graf pokazuje rzeczywisty postęp i błędy. | PASS / UI NOT_RUN | GraphProjection, GraphViewState, frontend grafu i testy synchronizacji/portów |
| 37 | Kliknięcie węzła otwiera właściwy edytor bez niekontrolowanego przełączania menu. | PASS / UI NOT_RUN | GraphProjection, GraphViewState, frontend grafu i testy synchronizacji/portów |
| 38 | Położenie węzłów nie zmienia logiki projektu ani statusu STALE. | PASS | GraphProjection, GraphViewState, frontend grafu i testy synchronizacji/portów |
| 39 | Graf można wyeksportować co najmniej do JSON, Mermaid, DOT i SVG. | PASS | GraphProjection, GraphViewState, frontend grafu i testy synchronizacji/portów |
| 40 | Bogaty raport HTML może zawierać diagram projektu i lineage. | PASS | GraphProjection, GraphViewState, frontend grafu i testy synchronizacji/portów |
| 41 | Aplikacja ma tekstowy tryb awaryjny, gdy graf nie jest dostępny. | PASS / UI NOT_RUN | GraphProjection, GraphViewState, frontend grafu i testy synchronizacji/portów |
| 42 | SharedVar synchronizuje główny dataset raportu, graf, edytor, AI i runtime bez kopiowania DataFrame. | PASS | dataset_context.py oraz testy shared dataset context z `_group_id` |
| 43 | Report Quality Preflight rozdziela fakty, interpretacje, ryzyka i rekomendacje. | PASS | report_quality.py, natywny edytor Report i test preflight |
| 44 | Record Grouping oblicza Silhouette, Calinski-Harabasz i Davies-Bouldin. | PASS | Record Grouping Studio i artefakt statistics |
| 45 | Chart ma semantyczne legendy oraz edycję tabelaryczną i szczegółową. | PASS | Chart Design Studio, semantic legend tests i galeria Plotly |
| 46 | AI działa w schemacie Generate-Review-Apply-Save i jawnie raportuje fallback. | PASS | AI assistance history, provider disclosure i kontrakty Apply |
| 47 | Administrator może zweryfikować oryginalność UI względem original_ui_manifest. | PASS | SystemIntegrityPanel, core/system_integrity.py i dokumentacja registry |
| 48 | Administrator może zweryfikować integralność bieżącego wydania SHA-256. | PASS | SystemIntegrityPanel, core/system_integrity.py i dokumentacja registry |
| 49 | Administrator może wykryć brakującą, nieaktualną i historyczną dokumentację. | PASS | SystemIntegrityPanel, core/system_integrity.py i dokumentacja registry |
| 50 | Graf ma łatwiejszy drag handle, trwałe pozycje i Auto spread ograniczający nakładanie oraz krzyżowanie krawędzi. | PASS / UI NOT_RUN | GraphExporter auto_layout, drag handle i test overlap/crossing |

## Uwagi do certyfikacji

Pełna certyfikacja wydania jest wykonywana na świeżo rozpakowanym ZIP-ie. Testy interaktywne wymagające kompletnego środowiska Streamlit są raportowane jako `SKIP`, a nie zaliczane bez wykonania.

---

**Autor:** Edward Szczypka<br>
**Kontakt:** edward@szczypka.guru
