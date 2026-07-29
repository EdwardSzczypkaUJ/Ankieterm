# Deklaratywny katalog przykładów Ankieterm

Przykładowe definicje klocków i projekty nie są budowane w kodzie Pythona. Loader `ankieterm_blocks.catalog` odczytuje dokumenty z tego katalogu, waliduje je modelami Pydantic i instaluje idempotentnie w `BlockLibrary` oraz `Projects_Graph`.

## Struktura

```text
catalog/
├── catalog.json
├── definitions/
│   └── def_*.json|yaml|yml
└── projects/
    └── project_*.json|yaml|yml
```

`catalog.json` jest manifestem. Zawiera `schema_version`, listę dokumentów definicji, listę projektów oraz przyjazne aliasy projektów.

## Formaty

Wydanie dostarcza przykłady w JSON, aby nie wymagać dodatkowej biblioteki. Loader obsługuje również `.yaml` i `.yml`; dla tych formatów należy zainstalować `PyYAML`.

## Dokument definicji

```json
{
  "kind": "block_definition",
  "schema_version": 1,
  "definition": {
    "definition_id": "def_example",
    "block_type": "example",
    "category": "transformations",
    "name": "Example",
    "implementation": "transform",
    "input_ports": [],
    "output_ports": [],
    "default_config": {}
  }
}
```

## Dokument projektu

```json
{
  "kind": "project_graph",
  "schema_version": 1,
  "alias": "example",
  "project": {
    "project_id": "project_example",
    "name": "Example project",
    "instances": {},
    "connections": []
  }
}
```

Projekt jest zwykłym `ProjectGraph`. Dokument nie wprowadza specjalnego typu projektu ani logiki wykonawczej.

## Tokeny ścieżek

W wartościach tekstowych można użyć:

- `${APP_ROOT}` — katalog aplikacji lub jawny runtime root;
- `${CATALOG_ROOT}` — katalog zawierający manifest.

Referencje do plików w manifeście muszą być względne i nie mogą wychodzić poza katalog katalogu.

## Instalacja

```python
from ankieterm_blocks.catalog import install_catalog
from ankieterm_blocks.storage import LibraryRepository, ProjectRepository

result = install_catalog(LibraryRepository(), ProjectRepository())
```

Drugie wywołanie pomija już istniejące definicje i projekty. Zmiana pliku katalogu nie nadpisuje po cichu elementu utworzonego lub zmodyfikowanego przez użytkownika.
