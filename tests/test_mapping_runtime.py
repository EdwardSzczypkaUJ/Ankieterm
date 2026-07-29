from __future__ import annotations

import time
from pathlib import Path

import pandas as pd

from core.data_model_executor import DataModelExecutor
from core.schema_mapping_registry import SchemaMappingRegistry
from core.value_mapping_registry import ValueMappingRegistry
from survey_studio.condition_tree import add_rule, condition_fields, empty_tree, remap_tree_fields
from survey_studio.datasets import DatasetLoader


def _register(loader: DatasetLoader, dataset_id: str, source_id: str, frame: pd.DataFrame) -> None:
    loader.register_dataframe(
        frame,
        dataset_id=dataset_id,
        source_id=source_id,
        label=dataset_id,
        dataset_kind="studio",
        source_type="studio",
    )


def _schema(
    analysis_dir: Path,
    *,
    dataset_id: str,
    source_id: str,
    columns: list[dict[str, object]],
) -> dict[str, object]:
    return SchemaMappingRegistry(analysis_dir).create_mapping(
        mapping_name=f"schema-{dataset_id}",
        dataset_id=dataset_id,
        source_id=source_id,
        columns=columns,
        status="ready",
    )


def _values(
    analysis_dir: Path,
    *,
    dataset_id: str,
    source_id: str,
    mappings: dict[str, object],
) -> dict[str, object]:
    return ValueMappingRegistry(analysis_dir).create_mapping(
        mapping_name=f"values-{dataset_id}",
        dataset_id=dataset_id,
        source_id=source_id,
        column_mappings=mappings,
        status="ready",
    )


def test_schema_and_value_mappings_define_the_logical_dataset_view(tmp_path: Path) -> None:
    loader = DatasetLoader(tmp_path)
    _register(
        loader,
        "dataset_people",
        "source_people",
        pd.DataFrame(
            {
                "old_age": [20, 30, 40],
                "status_code": [0, 1, 1],
                "unused": ["x", "y", "z"],
            }
        ),
    )
    _schema(
        tmp_path,
        dataset_id="dataset_people",
        source_id="source_people",
        columns=[
            {
                "raw_name": "old_age",
                "dtype": "int64",
                "use": True,
                "display_label": "Wiek",
                "semantic_name": "Wiek respondenta",
            },
            {
                "raw_name": "status_code",
                "dtype": "int64",
                "use": True,
                "display_label": "Status",
                "semantic_name": "Status aktywności",
            },
            {
                "raw_name": "unused",
                "dtype": "object",
                "use": False,
                "display_label": "Pole techniczne",
                "semantic_name": "Pole techniczne",
            },
        ],
    )
    _values(
        tmp_path,
        dataset_id="dataset_people",
        source_id="source_people",
        mappings={
            "status_code": [
                {"from": "0", "to": "Nieaktywny"},
                {"from": "1", "to": "Aktywny"},
            ]
        },
    )

    raw = DatasetLoader(tmp_path).load_raw("dataset_people")
    logical_loader = DatasetLoader(tmp_path)
    logical = logical_loader.load("dataset_people")
    report = logical_loader.last_mapping_report("dataset_people")

    assert list(raw.columns) == ["old_age", "status_code", "unused"]
    assert raw["status_code"].tolist() == [0, 1, 1]
    assert list(logical.columns) == ["Wiek", "Status"]
    assert logical.to_dict(orient="list") == {
        "Wiek": [20, 30, 40],
        "Status": ["Nieaktywny", "Aktywny", "Aktywny"],
    }
    assert report["renamed_columns"] == {"old_age": "Wiek", "status_code": "Status"}
    assert report["excluded_columns"] == ["unused"]
    assert report["value_replacements"] == {"Status": 3}
    assert report["column_aliases"]["old_age"] == "Wiek"
    assert report["column_aliases"]["Wiek respondenta"] == "Wiek"
    assert logical.attrs["survey_studio_mapping_report"]["value_mapping_name"] == "values-dataset_people"


def test_empty_legacy_mapping_targets_keep_original_values(tmp_path: Path) -> None:
    loader = DatasetLoader(tmp_path)
    _register(
        loader,
        "dataset_status",
        "source_status",
        pd.DataFrame({"status": ["new", "closed"]}),
    )
    _values(
        tmp_path,
        dataset_id="dataset_status",
        source_id="source_status",
        mappings={
            "status": [
                {"from": "new", "to": ""},
                {"from": "closed", "to": "Zamknięty"},
            ]
        },
    )

    logical = DatasetLoader(tmp_path).load("dataset_status")
    assert logical["status"].tolist() == ["new", "Zamknięty"]


def test_mapping_and_file_changes_invalidate_the_logical_view_fingerprint(tmp_path: Path) -> None:
    loader = DatasetLoader(tmp_path)
    _register(loader, "dataset_demo", "source_demo", pd.DataFrame({"old": [1, 2]}))
    mapping = _schema(
        tmp_path,
        dataset_id="dataset_demo",
        source_id="source_demo",
        columns=[
            {
                "raw_name": "old",
                "dtype": "int64",
                "use": True,
                "display_label": "Pierwsza nazwa",
                "semantic_name": "Pierwsza nazwa",
            }
        ],
    )
    first = DatasetLoader(tmp_path).view_fingerprint("dataset_demo")

    SchemaMappingRegistry(tmp_path).update_mapping(
        str(mapping["mapping_id"]),
        {
            "columns": [
                {
                    "raw_name": "old",
                    "dtype": "int64",
                    "use": True,
                    "display_label": "Druga nazwa",
                    "semantic_name": "Druga nazwa",
                }
            ]
        },
    )
    second = DatasetLoader(tmp_path).view_fingerprint("dataset_demo")
    assert second != first
    assert list(DatasetLoader(tmp_path).load("dataset_demo").columns) == ["Druga nazwa"]

    # Re-materializing the same dataset id replaces the physical file and its
    # registry fingerprint.  The logical cache identity must change as well.
    time.sleep(0.002)
    _register(loader, "dataset_demo", "source_demo", pd.DataFrame({"old": [1, 2, 3]}))
    third = DatasetLoader(tmp_path).view_fingerprint("dataset_demo")
    assert third != second
    assert len(DatasetLoader(tmp_path).load("dataset_demo")) == 3


def test_data_modeler_uses_current_names_and_values_with_legacy_model_fields(tmp_path: Path) -> None:
    loader = DatasetLoader(tmp_path)
    _register(
        loader,
        "dataset_people",
        "source_people",
        pd.DataFrame({"person_id": [1, 2], "age_old": [27, 44]}),
    )
    _register(
        loader,
        "dataset_places",
        "source_places",
        pd.DataFrame({"person_key": [1, 2], "city_code": ["WAW", "KRK"]}),
    )
    _schema(
        tmp_path,
        dataset_id="dataset_people",
        source_id="source_people",
        columns=[
            {
                "raw_name": "person_id",
                "dtype": "int64",
                "use": True,
                "display_label": "Id osoby",
                "semantic_name": "Id osoby",
            },
            {
                "raw_name": "age_old",
                "dtype": "int64",
                "use": True,
                "display_label": "Wiek",
                "semantic_name": "Wiek respondenta",
            },
        ],
    )
    _schema(
        tmp_path,
        dataset_id="dataset_places",
        source_id="source_places",
        columns=[
            {
                "raw_name": "person_key",
                "dtype": "int64",
                "use": True,
                "display_label": "Klucz osoby",
                "semantic_name": "Id osoby",
            },
            {
                "raw_name": "city_code",
                "dtype": "object",
                "use": True,
                "display_label": "Miasto",
                "semantic_name": "Miejscowość",
            },
        ],
    )
    _values(
        tmp_path,
        dataset_id="dataset_places",
        source_id="source_places",
        mappings={
            "city_code": [
                {"from": "WAW", "to": "Warszawa"},
                {"from": "KRK", "to": "Kraków"},
            ]
        },
    )

    # This is an old model definition saved before mappings were introduced.
    model = {
        "model_id": "dm_people_places",
        "model_name": "Osoby i miasta",
        "base_dataset_id": "dataset_people",
        "input_dataset_ids": ["dataset_people", "dataset_places"],
        "joins": [
            {
                "left_dataset_id": "dataset_people",
                "right_dataset_id": "dataset_places",
                "join_type": "left",
                "conditions": [
                    {"left_field": "person_id", "right_field": "person_key", "op": "="}
                ],
            }
        ],
        "projection": [
            {
                "source": "dataset_people.age_old",
                "output_name": "age_old",
                "include": True,
            },
            {
                "source": "dataset_places.city_code",
                "output_name": "city_code",
                "include": True,
            },
        ],
        "filters": [],
    }

    executor = DataModelExecutor(tmp_path)
    frame = executor.execute(model)
    preview = executor.preview(model, rows=10)

    assert frame.to_dict(orient="list") == {
        "Wiek": [27, 44],
        "Miasto": ["Warszawa", "Kraków"],
    }
    assert preview["status"] == "ok"
    assert preview["columns"] == ["Wiek", "Miasto"]
    assert preview["rows_preview"] == [
        {"Wiek": 27, "Miasto": "Warszawa"},
        {"Wiek": 44, "Miasto": "Kraków"},
    ]
    assert preview["input_mappings"]["dataset_people"]["schema_mapping_name"] == "schema-dataset_people"
    assert preview["input_mappings"]["dataset_places"]["value_mapping_name"] == "values-dataset_places"


def test_saved_condition_tree_fields_follow_schema_aliases_without_losing_structure() -> None:
    tree = empty_tree(conjunction="OR")
    root_id = tree["id"]
    tree = add_rule(
        tree,
        field="old_age",
        operator="greater_or_equal",
        value=18,
        target_group_id=root_id,
    )
    rule_id = next(iter(tree["children1"]))

    remapped, changes = remap_tree_fields(
        tree,
        {"old_age": "Wiek", "Wiek respondenta": "Wiek"},
        valid_fields={"Wiek"},
    )

    assert remapped["id"] == root_id
    assert next(iter(remapped["children1"])) == rule_id
    assert remapped["properties"]["conjunction"] == "OR"
    assert condition_fields(remapped) == {"Wiek"}
    assert changes == [{"old": "old_age", "new": "Wiek"}]


def test_mapping_selection_is_scoped_to_each_dataset(tmp_path: Path) -> None:
    schemas = SchemaMappingRegistry(tmp_path)
    first = schemas.create_mapping(
        mapping_name="Pierwszy",
        dataset_id="dataset_a",
        source_id="source_a",
        columns=[],
        status="ready",
    )
    second = schemas.create_mapping(
        mapping_name="Drugi",
        dataset_id="dataset_b",
        source_id="source_b",
        columns=[],
        status="ready",
    )

    assert schemas.resolve_mapping("dataset_a", "source_a")["mapping_id"] == first["mapping_id"]
    assert schemas.resolve_mapping("dataset_b", "source_b")["mapping_id"] == second["mapping_id"]


def test_report_contract_uses_logical_columns_but_preserves_raw_aliases_and_value_rules(tmp_path: Path) -> None:
    from survey_studio.report_design import build_source_contract

    loader = DatasetLoader(tmp_path)
    _register(
        loader,
        "dataset_report",
        "source_report",
        pd.DataFrame({"status_code": [0, 1, 1]}),
    )
    _schema(
        tmp_path,
        dataset_id="dataset_report",
        source_id="source_report",
        columns=[
            {
                "raw_name": "status_code",
                "dtype": "int64",
                "use": True,
                "display_label": "Status",
                "semantic_name": "Status aktywności",
            }
        ],
    )
    _values(
        tmp_path,
        dataset_id="dataset_report",
        source_id="source_report",
        mappings={
            "status_code": [
                {"from": "0", "to": "Nieaktywny"},
                {"from": "1", "to": "Aktywny"},
            ]
        },
    )
    logical = DatasetLoader(tmp_path).load("dataset_report")
    contract = build_source_contract(
        tmp_path,
        dataset_id="dataset_report",
        dataset_label="Raport statusów",
        frame=logical,
        metadata=loader.get_metadata("dataset_report"),
        value_mappings_applied=True,
    )

    assert [column.source_column for column in contract.columns] == ["Status"]
    column = contract.columns[0]
    assert column.display_label == "Status"
    assert column.semantic_name == "Status aktywności"
    assert "status_code" in column.aliases
    assert column.value_mapping_name == "values-dataset_report"
    assert column.value_mapping_rules == [
        {"from": "0", "to": "Nieaktywny"},
        {"from": "1", "to": "Aktywny"},
    ]
