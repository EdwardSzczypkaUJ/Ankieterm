# Tworzenie niezależnego klocka - Ankieterm 3.3.57

1. Otwórz **Biblioteka klocków** i rozwiń kategorię.
2. Wybierz **Utwórz nowy...**. Istniejące definicje są widoczne bezpośrednio pod kategorią.
3. Uzupełnij nazwę, opis, autora i kategorię.
4. Zdefiniuj inputy i outputy: nazwę, typ artefaktu, wymagalność, krotność `single/multiple` i aliasy zgodności.
5. Uzupełnij schemat parametrów, konfigurację domyślną, walidację i opcjonalne zależności pakietowe.
6. Użyj natywnego edytora typu klocka; JSON pozostaje w narzędziach eksperckich.
7. Opcjonalnie rozwiń **Assistance and AI settings**, wygeneruj propozycję, przejrzyj ją i zastosuj do zwykłych pól.
8. Zapisz `DRAFT`.
9. W zakładce testowej wybierz potencjalne wejście zgodne z kontraktem; test nie wymaga projektu.
10. Sprawdź wynik, ostrzeżenia, zdarzenia i status.
11. Opublikuj wersję `PUBLISHED`; opublikowana wersja jest niezmienna.
12. Przy kolejnej zmianie utwórz nowy szkic i użyj **Pokaż wpływ zmiany** przed publikacją.

Minimalny executor:

```python
from ankieterm_blocks.executors import ArtifactValue, ExecutionContext


def my_executor(ctx: ExecutionContext) -> dict[str, ArtifactValue]:
    source = ctx.first("dataset")
    frame = source.data.copy()
    return {
        "dataset": ArtifactValue(
            artifact_type="dataset",
            data=frame,
            name=ctx.instance.name,
            mime_type="text/csv",
            extension=".csv",
        )
    }
```

Definicja nie zna typu projektu. Ten sam klocek może być użyty w ankiecie,
klasteryzacji, CRM, audycie albo raporcie operacyjnym.

---

**Autor oprogramowania i dokumentacji:** Edward Szczypka<br>
**Kontakt:** edward@szczypka.guru
