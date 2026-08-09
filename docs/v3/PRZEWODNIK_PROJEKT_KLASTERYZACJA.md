# Przewodnik: Klasteryzacja i podobieństwo (3.3.57)

`project_clustering_similarity` korzysta z `DANE_PRZYKLADOWE_V2.csv`:

```text
Data Source -> Data Model -> Column Mapping -> Data Transformation
-> Record Grouping
   ├-> grouped_dataset -> Chart
   ├-> grouped_dataset -> Matching
   ├-> grouped_dataset -> Report.datasets
   ├-> model           -> Report.models
   └-> statistics      -> Report
Chart.chart             -> Report.charts
```

## Dane i przygotowanie

Plik ma 229 rekordów i pięć kolumn kategorycznych. Column Mapping tworzy `age_band` i `education_level`. Data Transformation uzupełnia albo usuwa braki zgodnie z jawnym pipeline. Ręczne ustawienie i propozycja AI trafiają do tego samego natywnego edytora.

## Record Grouping Studio

Ustaw algorytm, liczbę klastrów, cechy, kodowanie, skalowanie i miarę. Dla KMeans dostępne są trzy metryki oceny: Silhouette, Calinski-Harabasz i Davies-Bouldin. Klocek publikuje `grouped_dataset`, `model` i `statistics`; wynikowy dataset zawiera `_group_id`.

## Raport

Raport typu **Clustering and segmentation** wybiera `Grouping.grouped_dataset` jako primary dataset przez SharedVar. Ten sam wybór jest używany przez podgląd, AI Report Studio i runtime. Report Quality Preflight sprawdza fakty, interpretacje, ryzyka, rekomendacje, dowody, preprocessing i miary jakości.

## Matching

Osobny klocek obsługuje `similar`, `complementary` i `mixed`. Wynik zawiera ranking, podobieństwo, komplementarność, wspólne cechy, cechy uzupełniające i wyjaśnienie.

## Uruchomienie i diagnostyka

W `Run project` wybierz cały projekt albo Report jako cel z prerekwizytami. Plan powinien obejmować źródło, model, mapowanie, transformację, grouping, Chart i Report. Po wykonaniu sprawdź artefakty `grouped_dataset`, `model`, `statistics`, `chart` i `report`. Jeżeli raport nie widzi `_group_id`, wybierz w Report główny dataset `Grouping.grouped_dataset`; wybór jest synchronizowany przez SharedVar. Status `STALE` po zmianie parametrów jest prawidłowy i wymaga ponownego wykonania downstream.

---

**Autor oprogramowania i dokumentacji:** Edward Szczypka<br>
**Kontakt:** edward@szczypka.guru
