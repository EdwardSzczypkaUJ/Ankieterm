"""Friendly editor support for reusable block definitions and instances.

The helpers in this module intentionally contain no Streamlit code.  They keep
configuration conversion, default contracts and diffing testable while the UI
can offer both form-based and advanced JSON editing of the same models.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from copy import deepcopy
from typing import Any

import pandas as pd

from .models import PortSpec



def unique_column_names(columns: Iterable[Any], *, separator: str = "__") -> list[str]:
    """Return deterministic, Arrow-safe column names without losing position.

    Pandas permits duplicate labels while PyArrow/Streamlit does not.  The first
    occurrence keeps its original name and later occurrences receive ``__2``,
    ``__3`` and so on. Existing suffixed names are respected, so aliases never
    collide with another real column.
    """

    used: set[str] = set()
    counters: dict[str, int] = {}
    output: list[str] = []
    for raw in columns:
        base = str(raw)
        count = counters.get(base, 0) + 1
        counters[base] = count
        candidate = base if count == 1 else f"{base}{separator}{count}"
        while candidate in used:
            count += 1
            counters[base] = count
            candidate = f"{base}{separator}{count}"
        used.add(candidate)
        output.append(candidate)
    return output


def dataframe_for_display(frame: pd.DataFrame) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    """Create a shallow display copy with unique labels and an alias report.

    The source dataframe is never mutated.  Returned aliases describe only the
    columns that had to be renamed for Streamlit/PyArrow rendering.
    """

    original = [str(column) for column in frame.columns]
    unique = unique_column_names(original)
    aliases = [
        {"position": index, "original": old, "display": new}
        for index, (old, new) in enumerate(zip(original, unique, strict=True))
        if old != new
    ]
    if not aliases:
        return frame, []
    rendered = frame.copy(deep=False)
    rendered.columns = unique
    return rendered, aliases

ARTIFACT_TYPES = [
    "dataset",
    "grouped_dataset",
    "data_schema",
    "field_mapping",
    "value_mapping",
    "form_schema",
    "validated_form_definition",
    "form_publication",
    "responses",
    "response_statuses",
    "model",
    "statistics",
    "grouping_result",
    "matching_result",
    "preliminary_assessment",
    "chart",
    "report",
    "file",
    "text",
    "configuration",
    "*",
]

# Profiles are also used when a user creates a block from the friendly editor.
# JSON import remains available for custom implementations and unusual ports.
IMPLEMENTATION_PROFILES: dict[str, dict[str, Any]] = {
    "data_source": {
        "category": "data_sources",
        "block_type": "data_source",
        "label": "Źródło danych",
        "description": "Wczytuje CSV, JSON, Excel lub rekordy wprowadzone ręcznie.",
        "input_ports": [],
        "output_ports": [PortSpec(name="dataset", artifact_type="dataset")],
        "default_config": {"source_mode": "upload", "path": "", "format": "auto", "encoding": "utf-8", "separator": "auto"},
    },
    "data_model": {
        "category": "data_models",
        "block_type": "data_model",
        "label": "Model danych",
        "description": "Opisuje jeden gotowy dataset: nadaje typy, role semantyczne i reguły nullable. Nie łączy wielu źródeł — do tego służy Data Join.",
        "input_ports": [PortSpec(name="dataset", artifact_type="dataset")],
        "output_ports": [
            PortSpec(name="dataset", artifact_type="dataset"),
            PortSpec(name="schema", artifact_type="data_schema"),
        ],
        "default_config": {"types": {}, "roles": {}, "nullable": {}, "strict": True},
    },
    "column_mapping": {
        "category": "column_mappings",
        "block_type": "column_mapping",
        "label": "Mapowanie kolumn",
        "description": "Przyjazne mapowanie nazw kolumn bez narzucania nazw domenowych.",
        "input_ports": [PortSpec(name="dataset", artifact_type="dataset")],
        "output_ports": [PortSpec(name="dataset", artifact_type="dataset")],
        "default_config": {"mapping": {}, "strict": True},
    },
    "value_mapping": {
        "category": "value_mappings",
        "block_type": "value_mapping",
        "label": "Mapowanie wartości",
        "description": "Mapuje wartości w wybranych kolumnach bez używania mechanizmu tłumaczeń.",
        "input_ports": [PortSpec(name="dataset", artifact_type="dataset")],
        "output_ports": [PortSpec(name="dataset", artifact_type="dataset")],
        "default_config": {"mappings": {}, "strict": False},
    },
    "transform": {
        "category": "transformations",
        "block_type": "transform",
        "label": "Transformacja danych",
        "description": "Łańcuch bezpiecznych operacji czyszczenia, typowania i wyliczeń.",
        "input_ports": [PortSpec(name="dataset", artifact_type="dataset")],
        "output_ports": [PortSpec(name="dataset", artifact_type="dataset")],
        "default_config": {"operations": [], "strict": True, "on_error": "stop", "reset_index": True},
    },
    "filter": {
        "category": "filters",
        "block_type": "filter",
        "label": "Filtr",
        "description": "Kanoniczny filtr Ankietera synchronizowany między Condition Tree, Value Explorer, SQL, językiem naturalnym i mową.",
        "input_ports": [PortSpec(name="dataset", artifact_type="dataset")],
        "output_ports": [PortSpec(name="dataset", artifact_type="dataset")],
        "default_config": {"condition_tree": {"type": "group", "id": "g-root", "children1": {}, "properties": {"conjunction": "AND", "not": False}}, "sql": "SELECT * FROM data", "natural_language": ""},
    },
    "aggregation": {
        "category": "aggregations",
        "block_type": "aggregation",
        "label": "Agregacja",
        "description": "Grupuje rekordy i wylicza agregaty dla wskazanych kolumn.",
        "input_ports": [PortSpec(name="dataset", artifact_type="dataset")],
        "output_ports": [PortSpec(name="dataset", artifact_type="dataset")],
        "default_config": {"group_by": [], "aggregations": {}, "count_name": "record_count"},
    },
    "join": {
        "category": "joins",
        "block_type": "join",
        "label": "Łączenie danych",
        "description": "Łączy 2..N datasetów za pomocą kontrolowanego JOIN.",
        "input_ports": [PortSpec(name="datasets", artifact_type="dataset", multiple=True)],
        "output_ports": [PortSpec(name="dataset", artifact_type="dataset")],
        "default_config": {"left_dataset": "", "join_steps": []},
    },
    "form_schema": {
        "category": "form_schemas",
        "block_type": "form_schema",
        "label": "Schemat formularza",
        "description": "Schemat ankiety, rejestracji, quizu, onboardingu lub formularza audytowego.",
        "input_ports": [PortSpec(name="source_schema", artifact_type="data_schema", required=False)],
        "output_ports": [PortSpec(name="form_schema", artifact_type="form_schema")],
        "default_config": {"form_schema": {"schema_id": "", "name": "Nowy formularz", "description": "", "purpose": "", "sections": [], "anonymous": True, "consent_text": "", "version": 1, "metadata": {}}, "ai_goal": ""},
    },
    "form_rules": {
        "category": "form_rules",
        "block_type": "form_rules",
        "label": "Reguły formularza",
        "description": "Walidacja, widoczność, zależności i logika przejść formularza.",
        "input_ports": [PortSpec(name="form_schema", artifact_type="form_schema")],
        "output_ports": [PortSpec(name="validated_form", artifact_type="validated_form_definition")],
        "default_config": {"rules": []},
    },
    "form_publisher": {
        "category": "form_publishers",
        "block_type": "form_publisher",
        "label": "Publikator formularza",
        "description": "Tworzy wersję publikacji, URL/tokeny oraz kontrolowany formularz HTML.",
        "input_ports": [
            PortSpec(name="form", artifact_type="validated_form_definition"),
            PortSpec(name="recipients", artifact_type="dataset", required=False),
        ],
        "output_ports": [
            PortSpec(name="publication", artifact_type="form_publication"),
            PortSpec(name="form_html", artifact_type="file"),
        ],
        "default_config": {"token_mode": "optional", "base_url": "", "expires_after_days": 0},
    },
    "response_collector": {
        "category": "response_collectors",
        "block_type": "response_collector",
        "label": "Kolektor odpowiedzi",
        "description": "Zapisuje odpowiedzi i status realizacji publikacji formularza.",
        "input_ports": [PortSpec(name="publication", artifact_type="form_publication")],
        "output_ports": [
            PortSpec(name="responses", artifact_type="responses"),
            PortSpec(name="statuses", artifact_type="response_statuses"),
        ],
        "default_config": {
            "collection_mode": "submitted_preferred",
            "generate_demo_responses": False,
            "demo_response_count": 10,
            "deduplicate_by_token": True,
            "wait_for_submitted_responses": True,
            "minimum_submitted_responses": 1,
            "require_new_submission": False,
            "use_latest_submitted_response_only": False,
            "responses": [],
        },
    },
    "response_adapter": {
        "category": "result_stores",
        "block_type": "response_adapter",
        "label": "Odpowiedzi → dataset",
        "description": "Materializuje wersjonowany dataset odpowiedzi.",
        "input_ports": [PortSpec(name="responses", artifact_type="responses")],
        "output_ports": [PortSpec(name="dataset", artifact_type="dataset")],
        "default_config": {"include_metadata": False},
    },
    "passthrough": {
        "category": "result_stores",
        "block_type": "result_store",
        "label": "Magazyn wyników",
        "description": "Jawny punkt materializacji artefaktu i lineage.",
        "input_ports": [PortSpec(name="dataset", artifact_type="dataset")],
        "output_ports": [PortSpec(name="dataset", artifact_type="dataset")],
        "default_config": {},
    },

    "preliminary_assessment": {
        "category": "assessments",
        "block_type": "preliminary_assessment",
        "label": "Wstępna ocena pracy",
        "description": "Wystawia przejrzystą, rubriczną ocenę wstępną i wskazuje mocne strony oraz elementy do poprawy.",
        "input_ports": [PortSpec(name="dataset", artifact_type="dataset", accepts=["responses_dataset"])],
        "output_ports": [
            PortSpec(name="assessment", artifact_type="preliminary_assessment"),
            PortSpec(name="dataset", artifact_type="dataset"),
            PortSpec(name="feedback", artifact_type="text"),
        ],
        "default_config": {
            "title": "Wstępna ocena pracy",
            "rubric_version": "1",
            "subject_id_column": "response_id",
            "subject_name_column": "",
            "criteria": [],
            "score_min": 0.0,
            "score_max": 100.0,
            "thresholds": [
                {"min_score": 0, "label": "Wymaga uzupełnienia", "summary": "Brakuje części wymaganych elementów lub dowodów."},
                {"min_score": 50, "label": "Do dalszej weryfikacji", "summary": "Materiał zawiera podstawowe elementy, ale wymaga sprawdzenia lub rozwinięcia."},
                {"min_score": 75, "label": "Wstępnie spełnia kryteria", "summary": "Na podstawie dostępnych dowodów materiał wstępnie spełnia większość kryteriów."},
                {"min_score": 90, "label": "Wstępnie bardzo dobra", "summary": "Dostępne dowody wskazują na bardzo dobre wstępne spełnienie rubryki."},
            ],
            "missing_value_policy": "zero",
            "strict_columns": False,
            "include_source_values": False,
            "max_strengths": 3,
            "max_improvements": 3,
            "publish_to_respondent": True,
            "human_review_required": True,
            "disclaimer": "To automatyczna ocena wstępna oparta wyłącznie na zdefiniowanej rubryce i danych z formularza. Nie zastępuje merytorycznej oceny prowadzącego ani decyzji końcowej.",
        },
    },
    "grouping": {
        "category": "grouping",
        "block_type": "grouping",
        "label": "Grupowanie rekordów",
        "description": "Pełne grupowanie rekordów: KMeans, MiniBatch KMeans, hierarchiczne, DBSCAN, BIRCH albo opcjonalny PyCaret; preprocessing i miary jakości.",
        "input_ports": [
            PortSpec(name="dataset", artifact_type="dataset"),
            PortSpec(name="model", artifact_type="model", required=False),
        ],
        "output_ports": [
            PortSpec(name="grouped_dataset", artifact_type="grouped_dataset"),
            PortSpec(name="model", artifact_type="model"),
            PortSpec(name="statistics", artifact_type="statistics"),
        ],
        "default_config": {
            "algorithm": "kmeans",
            "n_clusters": 3,
            "auto_select_clusters": False,
            "min_clusters": 2,
            "max_clusters": 10,
            "selection_metric": "silhouette",
            "feature_columns": [],
            "exclude_columns": [],
            "numeric_missing_strategy": "median",
            "categorical_missing_strategy": "constant",
            "categorical_missing_value": "<missing>",
            "categorical_encoding": "one_hot",
            "scale": True,
            "scaling_method": "standard",
            "distance_metric": "euclidean",
            "evaluation_distance_metric": "euclidean",
            "evaluation_metrics": ["silhouette", "calinski_harabasz", "davies_bouldin"],
            "seed": 42,
            "max_iter": 200,
            "initialization": "k-means++",
            "n_init": 10,
            "tolerance": 0.0001,
            "batch_size": 256,
            "linkage": "ward",
            "eps": 0.5,
            "min_samples": 5,
            "minkowski_p": 2.0,
            "birch_threshold": 0.5,
            "birch_branching_factor": 50,
            "pycaret_estimator": "kmeans",
            "fallback_to_kmeans": True,
            "group_column": "_group_id",
        },
    },
    "matching": {
        "category": "matching",
        "block_type": "matching",
        "label": "Dopasowanie rekordów",
        "description": "Ranking klienta lub rekordów: similar, complementary albo mixed wraz z wyjaśnieniem.",
        "input_ports": [
            PortSpec(name="dataset", artifact_type="dataset", accepts=["grouped_dataset", "grouping_result"]),
            PortSpec(
                name="queries",
                artifact_type="dataset",
                required=False,
                accepts=["grouped_dataset", "grouping_result"],
            ),
        ],
        "output_ports": [PortSpec(name="matching", artifact_type="matching_result")],
        "default_config": {
            "query_mode": "all_records",
            "strategy": "similar",
            "feature_columns": [],
            "similar_features": [],
            "complementary_features": [],
            "anchor_features": [],
            "mixed_similarity_weight": 0.65,
            "top_n_per_record": 5,
            "same_group_only": False,
            "group_column": "_group_id",
            "id_column": "",
            "name_column": "",
            "selected_record_value": "",
            "query_id_column": "",
            "query_name_column": "",
            "manual_profile_id": "CLIENT",
            "manual_profile_name": "Klient",
            "manual_profile": {},
            "exclude_self": True,
            "minimum_score": 0.0,
            "carry_columns": [],
            "max_records": 1000,
            "max_queries": 1000,
        },
    },
    "chart": {
        "category": "charts",
        "block_type": "chart",
        "label": "Szablon wykresu",
        "description": "Edytowalny wykres Plotly z rekomendacjami lokalnymi i planowaniem AI.",
        "input_ports": [PortSpec(name="dataset", artifact_type="dataset", accepts=["grouped_dataset", "grouping_result", "matching_result"])],
        "output_ports": [PortSpec(name="chart", artifact_type="chart")],
        "default_config": {"spec": {"title": "Wykres", "chart_type": "bar", "aggregation": "count", "top_n": 20}, "ai_goal": ""},
    },
    "report": {
        "category": "reports",
        "block_type": "report",
        "label": "Szablon raportu",
        "description": "Bogaty raport Ankieterm z wykresami, profilami oceniającego i opcjonalnym AI.",
        "input_ports": [
            PortSpec(name="datasets", artifact_type="dataset", multiple=True, accepts=["grouped_dataset", "grouping_result", "matching_result"]),
            PortSpec(name="charts", artifact_type="chart", required=False, multiple=True),
            PortSpec(name="forms", artifact_type="form_publication", required=False, multiple=True),
            PortSpec(name="models", artifact_type="model", required=False, multiple=True),
            PortSpec(name="texts", artifact_type="text", required=False, multiple=True),
        ],
        "output_ports": [PortSpec(name="report", artifact_type="report")],
        "default_config": {
            "report_type": "general",
            "title": "Raport",
            "description": "",
            "template_name": "Raport Ankieterm",
            "theme": "professional",
            "include_raw_table": False,
            "use_ai": False,
            "ai_focus": "Zbuduj raport oparty wyłącznie na dostępnych agregatach i metadanych wykresów.",
            "target_audience": "Osoby podejmujące decyzje",
            "decision_context": "Wsparcie decyzji i planowania dalszych działań",
            "evaluator_tone": "neutral",
            "findings": [],
            "recommendations": [],
            "caveats": [],
            "evidence": [],
            "risks": [],
            "follow_up_questions": [],
            "custom_blocks": [],
            "sections": [
                {"key": "executive_summary", "title": "Podsumowanie zarządcze", "enabled": True, "instructions": "", "order": 10},
                {"key": "methodology", "title": "Metodyka i zakres", "enabled": True, "instructions": "", "order": 20},
                {"key": "data_quality", "title": "Jakość danych", "enabled": True, "instructions": "", "order": 30},
                {"key": "key_metrics", "title": "Kluczowe statystyki", "enabled": True, "instructions": "", "order": 40},
                {"key": "visualizations", "title": "Wizualizacje", "enabled": True, "instructions": "", "order": 50},
                {"key": "ai_interpretation", "title": "Interpretacja analityczna", "enabled": True, "instructions": "", "order": 60},
                {"key": "evaluator_assessment", "title": "Ocena z perspektywy profilu", "enabled": True, "instructions": "", "order": 70},
                {"key": "findings", "title": "Najważniejsze wnioski", "enabled": True, "instructions": "", "order": 80},
                {"key": "risks", "title": "Ryzyka i kontrargumenty", "enabled": True, "instructions": "", "order": 90},
                {"key": "recommendations", "title": "Rekomendacje", "enabled": True, "instructions": "", "order": 100},
                {"key": "follow_up_questions", "title": "Pytania do dalszej analizy", "enabled": True, "instructions": "", "order": 110},
                {"key": "appendix", "title": "Aneks techniczny", "enabled": False, "instructions": "", "order": 120},
            ],
            "evaluator_profile": {
                "name": "Analityk neutralny",
                "role": "Analityk danych i badań",
                "perspective": "Oddzielaj fakty od hipotez.",
                "target_audience": "Osoby podejmujące decyzje",
                "decision_context": "Wsparcie decyzji i planowania",
                "priorities": [],
                "tone": "neutral",
                "evidence_standard": "balanced",
                "risk_attitude": "balanced",
                "require_counterarguments": True,
                "require_confidence": True,
                "minimum_evidence_points": 2,
                "custom_instructions": "",
            },
            "narrative_source": "manual",
            "narrative_provider": "",
            "narrative_model": "",
        },
    },
    "export": {
        "category": "exports",
        "block_type": "export",
        "label": "Eksport",
        "description": "Eksportuje artefakt do kontrolowanego formatu pliku.",
        "input_ports": [PortSpec(name="artifact", artifact_type="*", accepts=["dataset", "report", "chart", "text", "configuration"])],
        "output_ports": [PortSpec(name="file", artifact_type="file")],
        "default_config": {"format": "csv", "file_name": ""},
    },
}

# Presentation strings use English as the canonical UI source.  The original
# profile payloads are intentionally kept unchanged because they are part of
# the business defaults and old saved definitions; ``profile_for`` overlays
# only user-interface labels and descriptions.
_PROFILE_DISPLAY_EN: dict[str, tuple[str, str]] = {
    "data_source": ("Data source", "Loads CSV, JSON, Excel or records entered manually."),
    "data_model": ("Data model / schema", "Describes one assembled dataset by assigning types, semantic roles and nullable rules. Use Data Join to combine multiple sources first."),
    "column_mapping": ("Column mapping", "Maps column names without imposing domain-specific names."),
    "value_mapping": ("Value mapping", "Maps values in selected columns without using the translation subsystem."),
    "transform": ("Data transformation", "A chain of safe cleaning, type-conversion and calculation operations."),
    "filter": ("Filter", "The canonical Ankieterm filter synchronized between Condition Tree, Value Explorer, SQL, natural language and speech."),
    "aggregation": ("Aggregation", "Groups records and calculates aggregates for selected columns."),
    "join": ("Data join", "Joins 2..N datasets with a controlled JOIN workflow."),
    "form_schema": ("Form schema", "A schema for a survey, registration, quiz, onboarding or audit form."),
    "form_rules": ("Form rules", "Validation, visibility, dependencies and transition logic for a form."),
    "form_publisher": ("Form publisher", "Creates a publication version, URL or tokens and a controlled HTML form."),
    "response_collector": ("Response collector", "Stores responses and publication-completion status."),
    "response_adapter": ("Responses → dataset", "Materializes a versioned response dataset."),
    "passthrough": ("Result store", "An explicit materialization point for an artifact and its lineage."),
    "preliminary_assessment": ("Preliminary work assessment", "Creates a transparent rubric-based preliminary assessment with strengths and items to improve."),
    "grouping": ("Record grouping", "Groups arbitrary records with a dedicated algorithm, distance, preprocessing and quality editor."),
    "matching": ("Record matching", "Ranks similar, complementary or mixed record pairs."),
    "chart": ("Chart template", "Builds one or more reusable Plotly visualizations from a dataset."),
    "report": ("Report template", "Builds an editable rich HTML report with charts, narrative and optional AI assistance."),
    "export": ("Export", "Exports an artifact to a controlled file format."),
}

CATEGORY_IMPLEMENTATIONS: dict[str, list[str]] = {}
for _implementation, _profile in IMPLEMENTATION_PROFILES.items():
    CATEGORY_IMPLEMENTATIONS.setdefault(str(_profile["category"]), []).append(_implementation)


# Sidebar navigation is explicit for every reusable block category.  Keeping it
# next to implementation profiles prevents the menu and the creation editor
# from drifting apart.  A category with more than one native implementation
# (currently result_stores) deliberately leaves ``implementation`` empty so the
# dedicated create route presents the subtype selector.
CATEGORY_NAVIGATION: dict[str, dict[str, str | None]] = {
    "data_sources": {
        "implementation": "data_source",
        "create_label": "Create new data source",
        "edit_label": "Edit existing data sources",
    },
    "data_models": {
        "implementation": "data_model",
        "create_label": "Create new data model",
        "edit_label": "Edit existing data models",
    },
    "column_mappings": {
        "implementation": "column_mapping",
        "create_label": "Create new column mapping",
        "edit_label": "Edit existing column mappings",
    },
    "value_mappings": {
        "implementation": "value_mapping",
        "create_label": "Create new value mapping",
        "edit_label": "Edit existing value mappings",
    },
    "transformations": {
        "implementation": "transform",
        "create_label": "Create new data transformation",
        "edit_label": "Edit existing data transformations",
    },
    "filters": {
        "implementation": "filter",
        "create_label": "Create new filter",
        "edit_label": "Edit existing filters",
    },
    "aggregations": {
        "implementation": "aggregation",
        "create_label": "Create new aggregation",
        "edit_label": "Edit existing aggregations",
    },
    "joins": {
        "implementation": "join",
        "create_label": "Create new data join",
        "edit_label": "Edit existing data joins",
    },
    "form_schemas": {
        "implementation": "form_schema",
        "create_label": "Create new form schema",
        "edit_label": "Edit existing form schemas",
    },
    "form_rules": {
        "implementation": "form_rules",
        "create_label": "Create new form rules",
        "edit_label": "Edit existing form rules",
    },
    "form_publishers": {
        "implementation": "form_publisher",
        "create_label": "Create new form publisher",
        "edit_label": "Edit existing form publishers",
    },
    "response_collectors": {
        "implementation": "response_collector",
        "create_label": "Create new response collector",
        "edit_label": "Edit existing response collectors",
    },
    "result_stores": {
        "implementation": None,
        "create_label": "Create new result store",
        "edit_label": "Edit existing result stores",
    },

    "assessments": {
        "implementation": "preliminary_assessment",
        "create_label": "Create new preliminary assessment",
        "edit_label": "Edit existing preliminary assessments",
    },
    "grouping": {
        "implementation": "grouping",
        "create_label": "Create new grouping configuration",
        "edit_label": "Edit existing grouping configurations",
    },
    "matching": {
        "implementation": "matching",
        "create_label": "Create new matching configuration",
        "edit_label": "Edit existing matching configurations",
    },
    "charts": {
        "implementation": "chart",
        "create_label": "Create new chart template",
        "edit_label": "Edit existing chart templates",
    },
    "reports": {
        "implementation": "report",
        "create_label": "Create new report template",
        "edit_label": "Edit existing report templates",
    },
    "exports": {
        "implementation": "export",
        "create_label": "Create new export",
        "edit_label": "Edit existing exports",
    },
}


def navigation_for_category(category: str) -> dict[str, str | None]:
    """Return one defensive navigation contract for a library category."""

    key = str(category or "").strip()
    raw = CATEGORY_NAVIGATION.get(key)
    if raw is not None:
        output = dict(raw)
    else:
        implementations = implementations_for_category(key)
        output = {
            "implementation": implementations[0] if len(implementations) == 1 else None,
            "create_label": "Create new reusable block",
            "edit_label": "Edit existing reusable blocks",
        }
    output["create_title"] = output["create_label"]
    return output


def profile_for(implementation: str) -> dict[str, Any]:
    """Return a defensive copy of the friendly profile for an implementation."""

    key = str(implementation or "passthrough").strip().casefold()
    profile = deepcopy(IMPLEMENTATION_PROFILES.get(key) or IMPLEMENTATION_PROFILES["passthrough"])
    display = _PROFILE_DISPLAY_EN.get(key) or _PROFILE_DISPLAY_EN["passthrough"]
    profile["label"] = display[0]
    profile["description"] = display[1]
    return profile


def implementations_for_category(category: str) -> list[str]:
    values = CATEGORY_IMPLEMENTATIONS.get(str(category or ""), [])
    return list(values) if values else sorted(IMPLEMENTATION_PROFILES)


def ports_to_rows(ports: Iterable[PortSpec]) -> list[dict[str, Any]]:
    return [
        {
            "name": port.name,
            "artifact_type": port.artifact_type,
            "required": bool(port.required),
            "multiple": bool(port.multiple),
            "accepts": ", ".join(port.accepts),
            "description": port.description,
        }
        for port in ports
    ]


def ports_from_rows(rows: Iterable[Mapping[str, Any]]) -> list[PortSpec]:
    output: list[PortSpec] = []
    for raw in rows:
        name = clean_text(raw.get("name"))
        artifact_type = clean_text(raw.get("artifact_type"))
        if not name and not artifact_type:
            continue
        accepts = split_text(raw.get("accepts"))
        output.append(
            PortSpec(
                name=name,
                artifact_type=artifact_type or "dataset",
                required=bool(raw.get("required", True)),
                multiple=bool(raw.get("multiple", False)),
                accepts=accepts,
                description=clean_text(raw.get("description")),
            )
        )
    return output


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except Exception:
        pass
    return str(value).strip()


def split_text(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        values = value
    else:
        values = str(value).replace("\r", "").replace(";", "\n").replace(",", "\n").split("\n")
    output: list[str] = []
    for item in values:
        text = clean_text(item)
        if text and text not in output:
            output.append(text)
    return output


def mapping_to_rows(mapping: Mapping[str, Any], *, source_key: str = "source", target_key: str = "target") -> list[dict[str, Any]]:
    return [{source_key: str(source), target_key: value} for source, value in mapping.items()]


def rows_to_mapping(rows: Iterable[Mapping[str, Any]], *, source_key: str = "source", target_key: str = "target") -> dict[str, Any]:
    output: dict[str, Any] = {}
    for row in rows:
        source = clean_text(row.get(source_key))
        target = row.get(target_key)
        if source and target is not None and clean_text(target):
            output[source] = target
    return output


def value_mappings_to_rows(mappings: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for column, values in mappings.items():
        if not isinstance(values, Mapping):
            continue
        for source, target in values.items():
            rows.append({"column": str(column), "source_value": source, "target_value": target})
    return rows


def value_mappings_from_rows(rows: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    output: dict[str, dict[str, Any]] = {}
    for row in rows:
        column = clean_text(row.get("column"))
        source = row.get("source_value")
        target = row.get("target_value")
        if not column or source is None or target is None:
            continue
        source_key = clean_text(source)
        if source_key:
            output.setdefault(column, {})[source_key] = target
    return output


def deep_merge(base: Mapping[str, Any] | None, override: Mapping[str, Any] | None) -> dict[str, Any]:
    result = deepcopy(dict(base or {}))
    for key, value in dict(override or {}).items():
        if isinstance(value, Mapping) and isinstance(result.get(key), Mapping):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def deep_diff(base: Mapping[str, Any] | None, effective: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return only values that differ from ``base``.

    For nested mappings, unchanged leaves are removed. Lists are treated as
    atomic values because their order is meaningful in transformations, rules,
    chart collections and report sections.
    """

    left = dict(base or {})
    right = dict(effective or {})
    output: dict[str, Any] = {}
    for key, value in right.items():
        if key not in left:
            output[key] = deepcopy(value)
            continue
        base_value = left[key]
        if isinstance(value, Mapping) and isinstance(base_value, Mapping):
            nested = deep_diff(base_value, value)
            if nested:
                output[key] = nested
        elif value != base_value:
            output[key] = deepcopy(value)
    return output


def dataframe_context(frame: pd.DataFrame, *, max_top_values: int = 8) -> dict[str, Any]:
    """Create the same privacy-conscious context used by the original AI layer."""

    from survey_studio.profiling import ProfilingService

    profile = ProfilingService().profile(frame, dataset_id="block_editor_preview")
    return ProfilingService.compact_context(profile, max_top_values=max_top_values)


def report_template_to_config(template: Any) -> dict[str, Any]:
    """Convert an existing rich report template to a block configuration."""

    data = template.model_dump(mode="json") if hasattr(template, "model_dump") else dict(template or {})
    text = dict(data.get("text_defaults") or {})
    return {
        "template_id": data.get("template_id"),
        "template_name": data.get("name") or "Raport Ankieterm",
        "description": data.get("default_description") or data.get("description") or "",
        "title": data.get("default_title") or data.get("name") or "Raport",
        "theme": data.get("theme") or "professional",
        "include_raw_table": bool(data.get("include_raw_table", False)),
        "include_filters": bool(data.get("include_filters", True)),
        "include_methodology": bool(data.get("include_methodology", True)),
        "charts": list(data.get("chart_specs") or []),
        "sections": list(data.get("sections") or []),
        "executive_summary": text.get("executive_summary") or "",
        "methodology": text.get("methodology") or "",
        "data_quality": text.get("data_quality") or "",
        "key_metrics": text.get("key_metrics") or "",
        "visualizations": text.get("visualizations") or "",
        "findings": list(text.get("findings") or []),
        "recommendations": list(text.get("recommendations") or []),
        "caveats": list(text.get("caveats") or []),
        "footer": text.get("footer") or "",
        "evaluator_profile_id": data.get("evaluator_profile_id"),
        "evaluator_profile": dict(data.get("evaluator_profile_snapshot") or {}),
    }


__all__ = [
    "ARTIFACT_TYPES",
    "CATEGORY_IMPLEMENTATIONS",
    "CATEGORY_NAVIGATION",
    "IMPLEMENTATION_PROFILES",
    "clean_text",
    "dataframe_context",
    "dataframe_for_display",
    "deep_diff",
    "deep_merge",
    "implementations_for_category",
    "mapping_to_rows",
    "navigation_for_category",
    "ports_from_rows",
    "ports_to_rows",
    "profile_for",
    "report_template_to_config",
    "rows_to_mapping",
    "split_text",
    "unique_column_names",
    "value_mappings_from_rows",
    "value_mappings_to_rows",
]
