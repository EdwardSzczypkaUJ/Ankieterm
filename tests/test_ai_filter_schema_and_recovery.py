from __future__ import annotations

from typing import Any

import pytest

from survey_studio.ai import (
    AIConfiguration,
    AIService,
    AIServiceError,
    StructuredFilterCondition,
    StructuredFilterGroup,
    StructuredFilterPlan,
)
from survey_studio.domain import FilterOperator, SqlPlan


def _assert_no_untyped_nodes(value: Any) -> None:
    if isinstance(value, dict):
        assert value != {}, "Structured-output schema contains an untyped empty node"
        for child in value.values():
            _assert_no_untyped_nodes(child)
    elif isinstance(value, list):
        for child in value:
            _assert_no_untyped_nodes(child)


def test_filter_response_schema_contains_no_empty_any_nodes() -> None:
    schema = StructuredFilterPlan.model_json_schema()
    _assert_no_untyped_nodes(schema)
    condition = schema["$defs"]["StructuredFilterCondition"]["properties"]
    assert condition["value_text"]["type"] == "string"
    assert condition["value_to_text"]["type"] == "string"
    assert condition["values"]["type"] == "array"


def test_openai_strict_filter_schema_has_a_type_or_reference_for_every_property() -> None:
    pytest.importorskip("openai", reason="OpenAI SDK is an optional provider dependency")
    from openai.lib._pydantic import to_strict_json_schema

    schema = to_strict_json_schema(StructuredFilterPlan)

    def check(node: Any, path: tuple[str, ...] = ()) -> None:
        if isinstance(node, dict):
            if len(path) >= 2 and path[-2] == "properties":
                supported = {"type", "$ref", "anyOf", "oneOf", "allOf", "enum", "const"}
                assert supported.intersection(node), f"Untyped property at {'.'.join(path)}: {node}"
            for key, child in node.items():
                check(child, path + (str(key),))
        elif isinstance(node, list):
            for index, child in enumerate(node):
                check(child, path + (str(index),))

    check(schema)
    condition = schema["$defs"]["StructuredFilterCondition"]
    assert set(condition["required"]) == set(condition["properties"])


def test_structured_filter_values_are_typed_from_dataset_context() -> None:
    structured = StructuredFilterPlan(
        explanation="test",
        filter=StructuredFilterGroup(
            combinator="and",
            conditions=[
                StructuredFilterCondition(
                    column="Wiek",
                    operator=FilterOperator.GTE,
                    value_text="25",
                    value_to_text="",
                    values=[],
                    case_sensitive=False,
                ),
                StructuredFilterCondition(
                    column="Miasto",
                    operator=FilterOperator.IN,
                    value_text="",
                    value_to_text="",
                    values=["Warszawa", "Kraków"],
                    case_sensitive=False,
                ),
            ],
            groups=[],
            negated=False,
        ),
    )
    context = {
        "columns": [
            {"name": "Wiek", "semantic_type": "numeric", "dtype": "int64"},
            {"name": "Miasto", "semantic_type": "categorical", "dtype": "object"},
        ]
    }
    result = AIService._structured_filter_to_domain(structured, context)
    assert result.filter.conditions[0].value == 25
    assert result.filter.conditions[1].value == ["Warszawa", "Kraków"]


def test_filter_recovers_through_sql_when_primary_structured_call_fails(monkeypatch) -> None:
    service = AIService(config=AIConfiguration(provider="openai", model="test", api_key="test-key"))
    calls: list[str] = []

    def fake_structured(schema, *, system: str, user: str, operation: str):
        calls.append(operation)
        if schema is StructuredFilterPlan:
            raise AIServiceError("invalid_json_schema")
        if schema is SqlPlan:
            return SqlPlan(
                explanation="recovered",
                sql='SELECT * FROM data WHERE "Miasto" = \'Warszawa\' AND "Wiek" >= 25',
            )
        raise AssertionError(schema)

    monkeypatch.setattr(service, "_structured", fake_structured)
    context = {
        "columns": [
            {"name": "Miasto", "semantic_type": "categorical", "dtype": "object"},
            {"name": "Wiek", "semantic_type": "numeric", "dtype": "int64"},
        ]
    }
    result = service.plan_filter("Warszawa, wiek co najmniej 25", context)

    assert calls == ["filter", "filter_sql_recovery"]
    assert not result.filter.is_empty()
    assert {condition.column for condition in result.filter.conditions} == {"Miasto", "Wiek"}


def test_plan_sql_quotes_unquoted_business_column_names(monkeypatch) -> None:
    service = AIService(config=AIConfiguration(provider="openai", model="test", api_key="test-key"))

    def fake_structured(schema, *, system: str, user: str, operation: str):
        assert schema is SqlPlan
        assert operation == "sql"
        return SqlPlan(
            explanation="generated",
            sql=(
                "SELECT Favourite Animals FROM data "
                "WHERE Favourite Animals = 'Favourite Animals' AND Respondent Age > 40"
            ),
        )

    monkeypatch.setattr(service, "_structured", fake_structured)
    context = {
        "columns": [
            {"name": "Favourite Animals", "semantic_type": "categorical", "dtype": "object"},
            {"name": "Respondent Age", "semantic_type": "numeric", "dtype": "int64"},
        ]
    }

    result = service.plan_sql("animals for respondents above 40", context)

    assert result.sql.count('"Favourite Animals"') == 2
    assert '"Respondent Age" > 40' in result.sql
    assert "'Favourite Animals'" in result.sql


def test_local_filter_understands_adult_people_without_explicit_age_column_name() -> None:
    service = AIService(config=AIConfiguration(provider="disabled"))
    context = {
        "columns": [
            {
                "name": "age",
                "semantic_type": "numeric",
                "dtype": "int64",
                "top_values": [],
            },
            {"name": "city", "semantic_type": "categorical", "dtype": "object"},
        ]
    }

    result = service.plan_filter("show only adult person", context)

    assert len(result.filter.conditions) == 1
    condition = result.filter.conditions[0]
    assert condition.column == "age"
    assert condition.operator == FilterOperator.GTE
    assert condition.value == 18


def test_local_filter_understands_polish_age_phrase_without_column_name() -> None:
    service = AIService(config=AIConfiguration(provider="disabled"))
    context = {
        "columns": [
            {
                "name": "Wiek respondenta",
                "semantic_type": "numeric",
                "dtype": "int64",
                "top_values": [],
            },
            {"name": "Miasto", "semantic_type": "categorical", "dtype": "object"},
        ]
    }

    result = service.plan_filter("chce tylko osoby powyzej 40 roku zycia", context)

    assert len(result.filter.conditions) == 1
    condition = result.filter.conditions[0]
    assert condition.column == "Wiek respondenta"
    assert condition.operator == FilterOperator.GT
    assert condition.value == 40
