"""Human-readable previews for block configurations.

The canonical persisted contract remains JSON, but normal users should never be
forced to read that representation just to understand a project.  This module
converts the strict block configuration into small, presentation-neutral
sections that the Streamlit UI can render as metrics, tables, text and code.

The functions are deliberately pure and dependency-light so they can be tested
without Streamlit and reused by other frontends.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from copy import deepcopy
from typing import Any

from core.i18n import _tr

from .data_transformations import (
    TRANSFORM_OPERATION_CATEGORIES,
    normalise_transform_operations,
    transform_operation_label,
)


_PRESENTATION_LABELS: dict[str, str] = {
    "Ustawienie": "Setting",
    "Wartość": "Value",
    "Poziom": "Depth",
    "Grupa": "Group",
    "Pole": "Field",
    "Operator": "Operator",
    "Negacja": "Negation",
    "Format": "Format",
    "Rekordy": "Records",
    "Kolumny": "Columns",
    "Tryb": "Mode",
    "Źródło": "Source",
    "Wykryte kolumny": "Detected columns",
    "Kolumna": "Column",
    "Typ": "Type",
    "Pola": "Fields",
    "Tryb ścisły": "Strict mode",
    "Pola modelu danych": "Data-model fields",
    "Rola": "Role",
    "Dopuszcza brak": "Nullable",
    "Mapowania": "Mappings",
    "Mapowanie kolumn": "Column mapping",
    "Kolumna wejściowa": "Input column",
    "Kolumna wynikowa": "Output column",
    "Reguły": "Rules",
    "Mapowanie wartości": "Value mapping",
    "Wartość wejściowa": "Input value",
    "Wartość wynikowa": "Output value",
    "Kolejność transformacji": "Transformation order",
    "Wartość / wyrażenie": "Value / expression",
    "Opis w języku naturalnym": "Natural-language description",
    "Grupowanie": "Group by",
    "Agregacje": "Aggregations",
    "Nazwy wynikowe": "Output names",
    "Wynik": "Result",
    "Nazwa": "Name",
    "Etapy łączenia": "Join steps",
    "Lewe źródło": "Left source",
    "Plan łączenia danych": "Data-join plan",
    "Prawe źródło": "Right source",
    "Klucz wspólny": "Common key",
    "Lewy klucz": "Left key",
    "Prawy klucz": "Right key",
    "Relacja": "Relationship",
    "Sekcje": "Sections",
    "Pytania": "Questions",
    "Cel formularza": "Form purpose",
    "Pytania formularza": "Form questions",
    "Sekcja": "Section",
    "ID pola": "Field ID",
    "Pytanie": "Question",
    "Wymagane": "Required",
    "Opcje": "Options",
    "Aktywne": "Enabled",
    "Reguły formularza": "Form rules",
    "Akcja": "Action",
    "Komunikat": "Message",
    "Aktywna": "Enabled",
    "Anonimowy": "Anonymous",
    "Jedna odpowiedź": "Single response",
    "Token": "Token",
    "Ustawienia publikacji": "Publication settings",
    "Czeka na odpowiedź": "Waits for response",
    "Odpowiedzi w konfiguracji": "Configured responses",
    "Ustawienia kolektora": "Collector settings",
    "Spłaszcza odpowiedzi": "Flatten responses",
    "Metadane": "Metadata",
    "Prefiks": "Prefix",
    "Ustawienia adaptera": "Adapter settings",
    "Kryteria": "Criteria",
    "Tytuł": "Title",
    "Kryteria wstępnej oceny": "Preliminary-assessment criteria",
    "Kryterium": "Criterion",
    "Waga": "Weight",
    "Próg": "Threshold",
    "Algorytm": "Algorithm",
    "Cechy": "Features",
    "Skalowanie": "Scaling",
    "Cechy używane do grupowania": "Features used for grouping",
    "Pozostałe ustawienia": "Other settings",
    "Strategia": "Strategy",
    "Top N": "Top N",
    "Minimalny wynik": "Minimum score",
    "Cechy dopasowania": "Matching features",
    "Cechy komplementarne": "Complementary features",
    "Cechy kotwiczące": "Anchor features",
    "Ustawienia rankingu": "Ranking settings",
    "Wykresy": "Charts",
    "Pierwszy typ": "First type",
    "Wizualizacje": "Visualizations",
    "Oś X": "X axis",
    "Oś Y": "Y axis",
    "Agregacja": "Aggregation",
    "Motyw": "Theme",
    "Język": "Language",
    "AI": "AI",
    "Tryb asysty": "Assistance mode",
    "Ostatnia asysta": "Last assistance",
    "Opis raportu": "Report description",
    "Cel AI / analizy": "AI / analysis goal",
    "Sekcje raportu": "Report sections",
    "Kolejność": "Order",
    "Instrukcja": "Instructions",
    "Wnioski": "Findings",
    "Rekomendacje": "Recommendations",
    "Ryzyka": "Risks",
    "Plik": "File",
    "Indeks": "Index",
    "Ustawienia eksportu": "Export settings",
    "Konfiguracja": "Configuration",
}

_PRESENTATION_VALUES: dict[str, str] = {
    "Brak danych do pokazania.": "No data to display.",
    "brak": "none",
    "domyślnie": "default",
    "z portu projektu": "from a project port",
    "port wejściowy": "input port",
}


def _presentation_label(value: str) -> str:
    source = _PRESENTATION_LABELS.get(str(value), str(value))
    return _tr(source)


def _presentation_value(value: Any) -> Any:
    if isinstance(value, str) and value in _PRESENTATION_VALUES:
        return _tr(_PRESENTATION_VALUES[value])
    return value


def _localize_preview(value: Any, *, field: str = "") -> Any:
    """Translate presentation labels without touching user/business data."""

    if isinstance(value, list):
        return [_localize_preview(item) for item in value]
    if not isinstance(value, Mapping):
        if field in {"title", "empty_message", "label", "caption"} and isinstance(value, str):
            if value in _PRESENTATION_VALUES:
                return _tr(_PRESENTATION_VALUES[value])
            return _presentation_label(value)
        return _presentation_value(value)
    localized: dict[str, Any] = {}
    for key, item in value.items():
        key_text = str(key)
        localized_key = _presentation_label(key_text) if key_text in _PRESENTATION_LABELS else key_text
        localized[localized_key] = _localize_preview(item, field=key_text)
    return localized

_SENSITIVE_TOKENS = ("password", "passwd", "secret", "token", "api_key", "apikey", "credential")
_MAX_TEXT = 800


def _as_mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return [value]


def _mask(label: str, value: Any) -> Any:
    folded = str(label or "").casefold()
    if any(token in folded for token in _SENSITIVE_TOKENS) and value not in (None, "", False):
        return "••••••••"
    return value


def _text(value: Any, *, empty: str = "—") -> str:
    if value is None:
        return empty
    if isinstance(value, bool):
        return _tr("Yes") if value else _tr("No")
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return empty
        return stripped if len(stripped) <= _MAX_TEXT else stripped[: _MAX_TEXT - 1] + "…"
    if isinstance(value, Mapping):
        return _tr("{count} items", count=len(value))
    if isinstance(value, (list, tuple, set)):
        return _tr("{count} items", count=len(value))
    return str(value)


def _label(key: str) -> str:
    aliases = {
        "source_mode": "Data source method",
        "format": "Format",
        "path": "File / path",
        "url": "URL",
        "separator": "Separator",
        "encoding": "Encoding",
        "header": "Header",
        "record_count": "Record count",
        "column_count": "Column count",
        "strict": "Strict mode",
        "algorithm": "Algorithm",
        "n_clusters": "Number of groups",
        "strategy": "Strategy",
        "top_n_per_record": "Top N per record",
        "same_group_only": "Same group only",
        "title": "Title",
        "description": "Description",
        "language": "Language",
        "theme": "Theme",
        "style": "Style",
        "file_name": "File name",
        "include_index": "Include index",
        "collection_mode": "Collection mode",
        "minimum_submitted_responses": "Minimum submitted responses",
        "wait_for_submitted_responses": "Wait for responses",
        "include_test_responses": "Include test responses",
        "allow_anonymous": "Anonymous responses",
        "single_response": "One response per token",
        "expires_after_days": "Expires after days",
        "token_mode": "Token mode",
        "flatten_answers": "Flatten responses",
        "include_metadata": "Include metadata",
        "column_prefix": "Column prefix",
        "group_column": "Group column",
        "seed": "Random seed",
        "max_iter": "Maximum iterations",
        "scale": "Scaling",
        "fallback_to_kmeans": "Fall back to KMeans",
        "query_mode": "Query mode",
        "minimum_score": "Minimum score",
        "mixed_similarity_weight": "Similarity weight",
        "exclude_self": "Exclude source record",
        "max_records": "Maximum records",
        "target_audience": "Report audience",
        "decision_context": "Decision context",
        "use_ai": "Use AI",
        "ai_focus": "AI goal",
    }
    source = aliases.get(key, str(key).replace("_", " ").strip().capitalize())
    return _tr(source)


def _summary(*pairs: tuple[str, Any]) -> list[dict[str, str]]:
    return [{"label": label, "value": _text(value)} for label, value in pairs if value is not None]


def _table(title: str, rows: Iterable[Mapping[str, Any]], *, empty_message: str | None = None) -> dict[str, Any]:
    normalized = [
        {str(key): _mask(str(key), value) for key, value in dict(row).items()}
        for row in rows
    ]
    return {
        "title": title,
        "kind": "table",
        "rows": normalized,
        "empty_message": empty_message or "Brak danych do pokazania.",
    }


def _text_section(title: str, value: Any, *, caption: str = "") -> dict[str, Any]:
    return {"title": title, "kind": "text", "value": _text(value), "caption": caption}


def _code_section(title: str, value: Any, *, language: str = "text") -> dict[str, Any]:
    return {"title": title, "kind": "code", "value": _text(value), "language": language}


def _list_section(title: str, values: Iterable[Any]) -> dict[str, Any]:
    return {"title": title, "kind": "list", "values": [_text(value) for value in values if _text(value) != "—"]}


def _key_value_rows(config: Mapping[str, Any], *, skip: set[str] | None = None) -> list[dict[str, Any]]:
    skipped = skip or set()
    rows: list[dict[str, Any]] = []
    for key, value in config.items():
        if key in skipped:
            continue
        if isinstance(value, Mapping):
            rendered: Any = _tr("{count} items", count=len(value))
        elif isinstance(value, (list, tuple, set)):
            rendered = _tr("{count} items", count=len(value))
        else:
            rendered = _text(_mask(key, value))
        rows.append({"Ustawienie": _label(str(key)), "Wartość": rendered})
    return rows


def _condition_rows(node: Any, *, group: str = "AND", depth: int = 0) -> list[dict[str, Any]]:
    if not isinstance(node, Mapping):
        return []
    node_type = str(node.get("type") or "").casefold()
    properties = _as_mapping(node.get("properties"))
    if node_type == "rule":
        return [
            {
                "Poziom": depth,
                "Grupa": group,
                "Pole": properties.get("field") or "—",
                "Operator": properties.get("operator") or "—",
                "Wartość": properties.get("value", "—"),
                "Negacja": bool(properties.get("not", False)),
            }
        ]
    conjunction = str(properties.get("conjunction") or group or "AND").upper()
    children = node.get("children1") or node.get("children") or {}
    iterable = children.values() if isinstance(children, Mapping) else _as_list(children)
    rows: list[dict[str, Any]] = []
    for child in iterable:
        rows.extend(_condition_rows(child, group=conjunction, depth=depth + 1))
    return rows


def build_block_preview(implementation: str, config: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return a safe, human-readable preview for one block implementation."""

    impl = str(implementation or "passthrough").strip().casefold()
    cfg = deepcopy(_as_mapping(config))
    preview: dict[str, Any] = {"implementation": impl, "summary": [], "sections": []}
    sections: list[dict[str, Any]] = preview["sections"]

    if impl == "data_source":
        schema = _as_mapping(cfg.get("detected_schema"))
        preview["summary"] = _summary(
            ("Format", cfg.get("format") or "auto"),
            ("Rekordy", schema.get("record_count")),
            ("Kolumny", schema.get("column_count") or len(schema.get("columns") or [])),
            ("Tryb", cfg.get("source_mode") or "—"),
        )
        sections.append(
            _table(
                "Źródło",
                [
                    {"Ustawienie": _label(key), "Wartość": _text(_mask(key, cfg.get(key)))}
                    for key in ("name", "source_mode", "format", "path", "url", "separator", "encoding", "header")
                    if cfg.get(key) not in (None, "")
                ],
            )
        )
        columns = _as_list(schema.get("columns"))
        types = _as_mapping(cfg.get("column_types"))
        sections.append(
            _table(
                "Wykryte kolumny",
                [
                    {"Kolumna": column, "Typ": types.get(str(column), "auto")}
                    for column in columns or types.keys()
                ],
            )
        )
    elif impl == "data_model":
        types = _as_mapping(cfg.get("types"))
        roles = _as_mapping(cfg.get("roles"))
        nullable = _as_mapping(cfg.get("nullable"))
        columns = list(dict.fromkeys([*types.keys(), *roles.keys(), *nullable.keys()]))
        preview["summary"] = _summary(
            ("Pola", len(columns)),
            ("Tryb ścisły", cfg.get("strict", False)),
        )
        sections.append(
            _table(
                "Pola modelu danych",
                [
                    {
                        "Pole": column,
                        "Typ": types.get(column, "auto"),
                        "Rola": roles.get(column, "—"),
                        "Dopuszcza brak": nullable.get(column, "domyślnie"),
                    }
                    for column in columns
                ],
            )
        )
    elif impl == "column_mapping":
        mapping = _as_mapping(cfg.get("mapping"))
        preview["summary"] = _summary(("Mapowania", len(mapping)), ("Tryb ścisły", cfg.get("strict", False)))
        sections.append(
            _table(
                "Mapowanie kolumn",
                [{"Kolumna wejściowa": source, "Kolumna wynikowa": target} for source, target in mapping.items()],
            )
        )
    elif impl == "value_mapping":
        mappings = _as_mapping(cfg.get("mappings"))
        rows: list[dict[str, Any]] = []
        for column, values in mappings.items():
            for source, target in _as_mapping(values).items():
                rows.append({"Kolumna": column, "Wartość wejściowa": source, "Wartość wynikowa": target})
        preview["summary"] = _summary(("Kolumny", len(mappings)), ("Reguły", len(rows)), ("Tryb ścisły", cfg.get("strict", False)))
        sections.append(_table("Mapowanie wartości", rows))
    elif impl == "transform":
        operations = normalise_transform_operations(_as_list(cfg.get("operations")))
        preview["summary"] = _summary(
            ("Operacje", len(operations)),
            ("Aktywne", sum(1 for item in operations if bool(item.get("enabled", True)))),
            ("Tryb ścisły", cfg.get("strict", True)),
            ("Błąd operacji", cfg.get("on_error", "stop")),
        )
        sections.append(
            _table(
                "Kolejność transformacji",
                [
                    {
                        "#": index,
                        "Aktywna": bool(item.get("enabled", True)),
                        "Kategoria": TRANSFORM_OPERATION_CATEGORIES.get(str(item.get("type") or ""), "Other"),
                        "Operacja": transform_operation_label(item.get("type")),
                        "Kolumny": ", ".join(str(value) for value in _as_list(item.get("columns"))) or "wszystkie / nie dotyczy",
                        "Strategia": item.get("strategy") or item.get("dtype") or item.get("method") or item.get("part") or "—",
                        "Cel": item.get("target") or item.get("target_suffix") or "nadpisanie",
                        "Wartość / wyrażenie": (
                            item.get("value")
                            if item.get("value") is not None
                            else item.get("expression") or item.get("replacement") or "—"
                        ),
                    }
                    for index, item in enumerate(operations, start=1)
                ],
            )
        )
    elif impl == "filter":
        rows = _condition_rows(cfg.get("condition_tree"))
        preview["summary"] = _summary(("Warunki", len(rows)), ("Reprezentacja", "Tree / SQL / NL"))
        if cfg.get("natural_language"):
            sections.append(_text_section("Opis w języku naturalnym", cfg.get("natural_language")))
        if cfg.get("sql"):
            sections.append(_code_section("SQL", cfg.get("sql"), language="sql"))
        sections.append(_table("Warunki filtra", rows))
    elif impl == "aggregation":
        aggregations = _as_mapping(cfg.get("aggregations"))
        rows = [
            {"Kolumna": column, "Agregacje": ", ".join(map(str, _as_list(functions)))}
            for column, functions in aggregations.items()
        ]
        preview["summary"] = _summary(("Grupowanie", ", ".join(map(str, _as_list(cfg.get("group_by")))) or "brak"), ("Agregacje", len(rows)))
        sections.append(_table("Agregacje", rows))
        aliases = _as_mapping(cfg.get("output_aliases"))
        if aliases:
            sections.append(_table("Nazwy wynikowe", [{"Wynik": key, "Nazwa": value} for key, value in aliases.items()]))
    elif impl == "join":
        steps = [_as_mapping(item) for item in _as_list(cfg.get("join_steps"))]
        preview["summary"] = _summary(("Etapy łączenia", len(steps)), ("Lewe źródło", cfg.get("left_dataset") or "z portu projektu"))
        sections.append(
            _table(
                "Plan łączenia danych",
                [
                    {
                        "#": index,
                        "Prawe źródło": item.get("right_dataset") or "port wejściowy",
                        "Typ": str(item.get("how") or "left").upper(),
                        "Klucz wspólny": item.get("on") or "—",
                        "Lewy klucz": item.get("left_on") or "—",
                        "Prawy klucz": item.get("right_on") or "—",
                        "Relacja": item.get("relationship") or "—",
                    }
                    for index, item in enumerate(steps, start=1)
                ],
            )
        )
    elif impl == "form_schema":
        schema = _as_mapping(cfg.get("form_schema"))
        sections_cfg = [_as_mapping(item) for item in _as_list(schema.get("sections"))]
        questions: list[dict[str, Any]] = []
        for section in sections_cfg:
            for field in _as_list(section.get("fields")):
                item = _as_mapping(field)
                questions.append(
                    {
                        "Sekcja": section.get("title") or section.get("section_id") or "—",
                        "ID pola": item.get("field_id") or "—",
                        "Pytanie": item.get("label") or "—",
                        "Typ": item.get("field_type") or "text",
                        "Wymagane": bool(item.get("required", False)),
                        "Opcje": ", ".join(map(str, _as_list(item.get("options")))) or "—",
                    }
                )
        preview["summary"] = _summary(("Sekcje", len(sections_cfg)), ("Pytania", len(questions)), ("Nazwa", schema.get("name")))
        sections.append(_text_section("Cel formularza", schema.get("purpose") or schema.get("description")))
        sections.append(_table("Pytania formularza", questions))
    elif impl == "form_rules":
        rules = [_as_mapping(item) for item in _as_list(cfg.get("rules"))]
        preview["summary"] = _summary(("Reguły", len(rules)), ("Aktywne", sum(bool(item.get("enabled", True)) for item in rules)))
        sections.append(
            _table(
                "Reguły formularza",
                [
                    {
                        "ID": item.get("rule_id") or "—",
                        "Typ": item.get("rule_type") or "—",
                        "Pole": item.get("source_field") or "—",
                        "Operator": item.get("operator") or "—",
                        "Wartość": item.get("value", "—"),
                        "Akcja": item.get("action") or "—",
                        "Komunikat": item.get("message") or "—",
                        "Aktywna": bool(item.get("enabled", True)),
                    }
                    for item in rules
                ],
            )
        )
    elif impl == "form_publisher":
        preview["summary"] = _summary(("Anonimowy", cfg.get("allow_anonymous", False)), ("Jedna odpowiedź", cfg.get("single_response", False)), ("Token", cfg.get("token_mode") or "—"))
        sections.append(_table("Ustawienia publikacji", _key_value_rows(cfg)))
    elif impl == "response_collector":
        configured = _as_list(cfg.get("responses"))
        preview["summary"] = _summary(("Tryb", cfg.get("collection_mode") or "—"), ("Czeka na odpowiedź", cfg.get("wait_for_submitted_responses", False)), ("Odpowiedzi w konfiguracji", len(configured)))
        sections.append(_table("Ustawienia kolektora", _key_value_rows(cfg, skip={"responses"})))
    elif impl == "response_adapter":
        preview["summary"] = _summary(("Spłaszcza odpowiedzi", cfg.get("flatten_answers", True)), ("Metadane", cfg.get("include_metadata", False)), ("Prefiks", cfg.get("column_prefix") or "brak"))
        sections.append(_table("Ustawienia adaptera", _key_value_rows(cfg)))
    elif impl == "preliminary_assessment":
        criteria = [_as_mapping(item) for item in _as_list(cfg.get("criteria"))]
        preview["summary"] = _summary(("Kryteria", len(criteria)), ("Tytuł", cfg.get("title")))
        sections.append(
            _table(
                "Kryteria wstępnej oceny",
                [
                    {
                        "Kryterium": item.get("label") or item.get("criterion_id") or "—",
                        "Kolumna": item.get("source_column") or "—",
                        "Typ": item.get("criterion_type") or "—",
                        "Waga": item.get("weight", "—"),
                        "Wymagane": bool(item.get("required", False)),
                        "Próg": item.get("pass_score", "—"),
                    }
                    for item in criteria
                ],
            )
        )
    elif impl == "grouping":
        features = _as_list(cfg.get("feature_columns"))
        preview["summary"] = _summary(("Algorytm", cfg.get("algorithm") or "—"), ("Grupy", cfg.get("n_clusters")), ("Cechy", len(features)), ("Skalowanie", cfg.get("scale", False)))
        sections.append(_list_section("Cechy używane do grupowania", features))
        sections.append(_table("Pozostałe ustawienia", _key_value_rows(cfg, skip={"feature_columns", "exclude_columns"})))
    elif impl == "matching":
        features = _as_list(cfg.get("feature_columns"))
        preview["summary"] = _summary(("Strategia", cfg.get("strategy") or "—"), ("Cechy", len(features)), ("Top N", cfg.get("top_n_per_record")), ("Minimalny wynik", cfg.get("minimum_score", 0)))
        sections.append(_list_section("Cechy dopasowania", features))
        complementary = _as_list(cfg.get("complementary_features"))
        anchors = _as_list(cfg.get("anchor_features"))
        if complementary:
            sections.append(_list_section("Cechy komplementarne", complementary))
        if anchors:
            sections.append(_list_section("Cechy kotwiczące", anchors))
        sections.append(_table("Ustawienia rankingu", _key_value_rows(cfg, skip={"feature_columns", "complementary_features", "anchor_features", "similar_features", "manual_profile"})))
    elif impl == "chart":
        specs = [_as_mapping(item) for item in _as_list(cfg.get("specs"))]
        if not specs and isinstance(cfg.get("spec"), Mapping):
            specs = [_as_mapping(cfg.get("spec"))]
        preview["summary"] = _summary(("Wykresy", len(specs)), ("Pierwszy typ", specs[0].get("chart_type") if specs else "—"))
        sections.append(
            _table(
                "Wizualizacje",
                [
                    {
                        "#": index,
                        "Tytuł": item.get("title") or "—",
                        "Typ": item.get("chart_type") or "—",
                        "Oś X": item.get("x") or "—",
                        "Oś Y": item.get("y") or "—",
                        "Agregacja": item.get("aggregation") or "none",
                        "Top N": item.get("top_n") or "—",
                    }
                    for index, item in enumerate(specs, start=1)
                ],
            )
        )
    elif impl == "report":
        configured_sections = [_as_mapping(item) for item in _as_list(cfg.get("sections"))]
        preview["summary"] = _summary(("Tytuł", cfg.get("title") or cfg.get("template_name")), ("Motyw", cfg.get("theme") or "—"), ("Język", cfg.get("language") or "—"), ("AI", cfg.get("use_ai", False)))
        if cfg.get("description"):
            sections.append(_text_section("Opis raportu", cfg.get("description")))
        if cfg.get("ai_focus"):
            sections.append(_text_section("Cel AI / analizy", cfg.get("ai_focus")))
        if configured_sections:
            sections.append(
                _table(
                    "Sekcje raportu",
                    [
                        {
                            "Kolejność": item.get("order", "—"),
                            "Sekcja": item.get("title") or item.get("key") or "—",
                            "Aktywna": bool(item.get("enabled", True)),
                            "Instrukcja": item.get("instructions") or "—",
                        }
                        for item in configured_sections
                    ],
                )
            )
        for key, title in (("findings", "Wnioski"), ("recommendations", "Rekomendacje"), ("risks", "Ryzyka")):
            values = _as_list(cfg.get(key))
            if values:
                sections.append(_list_section(title, values))
    elif impl == "export":
        preview["summary"] = _summary(("Format", cfg.get("format") or "—"), ("Plik", cfg.get("file_name") or "—"), ("Indeks", cfg.get("include_index", False)))
        sections.append(_table("Ustawienia eksportu", _key_value_rows(cfg)))
    else:
        preview["summary"] = _summary(("Ustawienia", len(cfg)))
        sections.append(_table("Konfiguracja", _key_value_rows(cfg)))

    assistance = _as_mapping(cfg.get("ai_assistance"))
    if assistance:
        mode = str(assistance.get("mode") or "inherit")
        source = str(assistance.get("last_source") or "none")
        preview["summary"].extend(
            _summary(
                ("Tryb asysty", mode),
                ("Ostatnia asysta", source if source != "none" else None),
            )
        )
    if not preview["summary"]:
        preview["summary"] = _summary(("Ustawienia", len(cfg)))
    if not sections:
        sections.append(_table("Konfiguracja", _key_value_rows(cfg)))
    return _localize_preview(preview)


__all__ = ["build_block_preview"]
