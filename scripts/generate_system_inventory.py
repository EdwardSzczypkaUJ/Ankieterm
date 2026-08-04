from __future__ import annotations

# ruff: noqa: E402, I001

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.version import (  # noqa: E402
    APP_AUTHOR,
    APP_AUTHOR_EMAIL,
    APP_NAME,
    APP_RELEASE_DATE,
    APP_VERSION,
)
from survey_studio.domain import ChartType, QuestionType
from survey_studio.report_examples import sample_report_catalog
from survey_studio.report_themes import report_theme_catalog
from survey_studio.survey_designer import QUESTION_TEMPLATES

OUTPUT_DIR = ROOT / "docs" / "generated"

ANALYSIS_STEPS = [
    ("analysis_home", "Ankiety i odpowiedzi / ekran analizy"),
    ("sources", "Sources"),
    ("data_modeler", "Data Modeler"),
    ("schema", "Schema mapping"),
    ("value_mapping", "Value mapping"),
    ("profiling", "Profiling"),
    ("filters", "Filters"),
    ("charts", "Charts"),
    ("reports", "Reports"),
    ("templates", "Report templates"),
]

SOURCE_TYPES = [
    "csv",
    "txt/tsv",
    "excel/xlsx/xls",
    "json/jsonl/ndjson",
    "parquet/pq",
    "sql/database",
    "survey",
    "modeled/materialized",
]

FILTER_OPERATORS = [
    "eq",
    "ne",
    "gt",
    "gte",
    "lt",
    "lte",
    "contains",
    "not_contains",
    "starts_with",
    "ends_with",
    "in",
    "not_in",
    "between",
    "not_between",
    "like",
    "not_like",
    "is_null",
    "not_null",
]

REPORT_FORMATS = ["HTML", "Markdown", "DOCX", "XLSX", "PDF", "ZIP bundle", "manifest.json"]

CANONICAL_PATHS = {
    "analysis_root": "Projects/<projekt>/<analiza>/",
    "workflow": ".workflow/",
    "studio": ".workflow/studio/",
    "database": ".workflow/studio/studio.sqlite3",
    "analytical_data": ".workflow/studio/data/",
    "survey_exports": ".workflow/studio/exports/",
    "filters": ".workflow/filters/",
    "profiling": ".workflow/profiling/",
    "charts": ".workflow/charts/",
    "reports": ".workflow/reports/",
    "llm_traces": ".workflow/llm_traces/",
    "uploads": ".workflow/uploads/",
}


def _menu_items() -> list[dict[str, Any]]:
    layout = json.loads((ROOT / "config" / "layouts" / "admin.json").read_text(encoding="utf-8"))

    def simplify(item: dict[str, Any]) -> dict[str, Any]:
        result = {"key": str(item.get("key") or ""), "label": str(item.get("label") or item.get("title") or "")}
        children = [simplify(child) for child in item.get("children") or [] if isinstance(child, dict)]
        if children:
            result["children"] = children
        return result

    return [simplify(item) for item in layout.get("menu") or [] if isinstance(item, dict)]


def build_inventory() -> dict[str, Any]:
    themes = report_theme_catalog()
    reports = sample_report_catalog()
    return {
        "application": {
            "name": APP_NAME,
            "version": APP_VERSION,
            "release_date": APP_RELEASE_DATE,
            "author": APP_AUTHOR,
            "author_email": APP_AUTHOR_EMAIL,
        },
        "menu": _menu_items(),
        "analysis_steps": [{"key": key, "label": label} for key, label in ANALYSIS_STEPS],
        "question_types": [item.value for item in QuestionType],
        "question_templates": [
            {
                "key": key,
                "name": str(value.get("name") or key),
                "question_type": str(value.get("question_type") or ""),
            }
            for key, value in QUESTION_TEMPLATES.items()
        ],
        "source_types": SOURCE_TYPES,
        "filter_operators": FILTER_OPERATORS,
        "chart_types": [item.value for item in ChartType],
        "report_themes": [
            {
                "key": item.key,
                "label": item.label,
                "description": item.description,
                "best_for": item.best_for,
            }
            for item in themes
        ],
        "sample_report_templates": [
            {
                "key": item.key,
                "name": item.name,
                "category": item.category,
                "theme": item.theme,
                "dataset_key": item.dataset_key,
                "evaluator_key": item.evaluator_key,
            }
            for item in reports
        ],
        "report_formats": REPORT_FORMATS,
        "canonical_paths": CANONICAL_PATHS,
    }


def _menu_markdown(items: list[dict[str, Any]], *, depth: int = 0) -> list[str]:
    lines: list[str] = []
    for item in items:
        indent = "  " * depth
        lines.append(f"{indent}- `{item['key']}` — {item['label']}")
        lines.extend(_menu_markdown(item.get("children") or [], depth=depth + 1))
    return lines


def markdown(inventory: dict[str, Any]) -> str:
    app = inventory["application"]
    lines = [
        f"# Wygenerowany inwentarz systemu — {app['version']}",
        "",
        "> Dokument jest generowany z kodu, modeli domenowych i konfiguracji layoutu. Służy do kontroli zgodności dokumentacji z implementacją jednego kanonicznego ProjectGraph oraz panelu System integrity and documentation.",
        "",
        f"- Aplikacja: **{app['name']}**",
        f"- Wersja: **{app['version']}**",
        f"- Data wydania: **{app['release_date']}**",
        f"- Autor oprogramowania: **{app['author']}**",
        f"- Kontakt: **{app['author_email']}**",
        "",
        "## Menu główne",
        "",
        *_menu_markdown(inventory["menu"]),
        "",
        "## Kroki analizy",
        "",
        *[f"- `{item['key']}` — {item['label']}" for item in inventory["analysis_steps"]],
        "",
        "## Typy pytań",
        "",
        *[f"- `{value}`" for value in inventory["question_types"]],
        "",
        "## Gotowe szablony pytań",
        "",
        *[
            f"- `{item['key']}` — {item['name']} (`{item['question_type']}`)"
            for item in inventory["question_templates"]
        ],
        "",
        "## Typy źródeł",
        "",
        *[f"- `{value}`" for value in inventory["source_types"]],
        "",
        "## Operatory filtrów",
        "",
        *[f"- `{value}`" for value in inventory["filter_operators"]],
        "",
        "## Typy wykresów",
        "",
        *[f"- `{value}`" for value in inventory["chart_types"]],
        "",
        "## Style raportów",
        "",
        f"Liczba dostępnych stylów: **{len(inventory['report_themes'])}**.",
        "",
        *[
            f"- `{item['key']}` — **{item['label']}**: {item['description']}"
            for item in inventory["report_themes"]
        ],
        "",
        "## Przykładowe wzorce raportów",
        "",
        f"Liczba przykładowych wzorców: **{len(inventory['sample_report_templates'])}**.",
        "",
        *[
            f"- **{item['name']}** — `{item['category']}`, styl `{item['theme']}`, profil `{item['evaluator_key']}`"
            for item in inventory["sample_report_templates"]
        ],
        "",
        "## Formaty raportów",
        "",
        *[f"- {value}" for value in inventory["report_formats"]],
        "",
        "## Kanoniczne ścieżki zapisu",
        "",
        *[f"- `{key}` → `{value}`" for key, value in inventory["canonical_paths"].items()],
        "",
        "## Źródło danych",
        "",
        f"Pełny inwentarz maszynowy: [`SYSTEM_INVENTORY_{APP_VERSION}.json`](SYSTEM_INVENTORY_{APP_VERSION}.json).",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    inventory = build_inventory()
    (OUTPUT_DIR / f"SYSTEM_INVENTORY_{APP_VERSION}.json").write_text(
        json.dumps(inventory, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (OUTPUT_DIR / f"SYSTEM_INVENTORY_{APP_VERSION}.md").write_text(
        markdown(inventory),
        encoding="utf-8",
        newline="\n",
    )
    print(
        f"Generated inventory: {len(inventory['report_themes'])} report themes, "
        f"{len(inventory['sample_report_templates'])} sample templates."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
