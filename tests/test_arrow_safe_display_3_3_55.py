from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from ankieterm_blocks.arrow_display import (
    arrow_safe_display_frame,
    arrow_safe_display_value,
    prepare_arrow_safe_frame,
)
from ankieterm_blocks.editor_support import dataframe_for_display
from ui.dataframe_display import install_streamlit_dataframe_guard


def test_mixed_value_column_is_arrow_safe_without_mutating_business_data() -> None:
    source = pd.DataFrame(
        {
            "Property": [
                "Instance ID",
                "Graph revision",
                "Binary",
                "Mapping",
                "Sequence",
                "Missing",
            ],
            "Value": [
                "source",
                7,
                b"bytes",
                {"a": 2},
                [3, 4],
                None,
            ],
        }
    )
    source_types = [type(value) for value in source["Value"]]
    source_copy = deepcopy(source.to_dict(orient="records"))

    rendered, diagnostics = prepare_arrow_safe_frame(source)

    assert diagnostics["changed"] is True
    assert diagnostics["normalised_columns"][0]["column"] == "Value"
    assert pd.api.types.is_string_dtype(rendered["Value"].dtype)
    assert rendered["Value"].tolist()[:5] == [
        "source",
        "7",
        "bytes",
        '{"a": 2}',
        "[3, 4]",
    ]
    assert pd.isna(rendered["Value"].iloc[5])

    # The business dataframe and nested Python values stay untouched.
    assert source.to_dict(orient="records") == source_copy
    assert [type(value) for value in source["Value"]] == source_types
    assert isinstance(source["Value"].iloc[3], dict)
    assert isinstance(source["Value"].iloc[4], list)


def test_known_project_graph_rows_are_normalised_before_streamlit() -> None:
    rows = [
        {"Property": "Instance ID", "Value": "src"},
        {"Property": "Definition ID", "Value": "def_source"},
        {"Property": "Resolved version", "Value": "1"},
        {"Property": "Graph revision", "Value": 12},
    ]
    original = deepcopy(rows)

    rendered = arrow_safe_display_value(rows)

    assert isinstance(rendered, pd.DataFrame)
    assert rendered["Value"].tolist() == ["src", "def_source", "1", "12"]
    assert pd.api.types.is_string_dtype(rendered["Value"].dtype)
    assert rows == original


def test_safe_dataframes_are_not_copied_or_retyped() -> None:
    source = pd.DataFrame(
        {
            "id": pd.Series([1, 2], dtype="int64"),
            "name": pd.Series(["A", "B"], dtype="object"),
        }
    )

    rendered = arrow_safe_display_frame(source)

    assert rendered is source
    assert rendered.dtypes.equals(source.dtypes)


def test_duplicate_column_aliases_stay_deterministic() -> None:
    source = pd.DataFrame(
        [[1, 2, 3, 4]],
        columns=["age_band", "age_band", "education_level", "education_level"],
    )

    rendered, aliases = dataframe_for_display(source)

    assert list(source.columns) == [
        "age_band",
        "age_band",
        "education_level",
        "education_level",
    ]
    assert list(rendered.columns) == [
        "age_band",
        "age_band__2",
        "education_level",
        "education_level__2",
    ]
    assert aliases == [
        {"position": 1, "original": "age_band", "display": "age_band__2"},
        {
            "position": 3,
            "original": "education_level",
            "display": "education_level__2",
        },
    ]


class _FakeStreamlit:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    def dataframe(self, data: Any = None, *_args: Any, **_kwargs: Any) -> Any:
        self.calls.append(("dataframe", data))
        return data

    def table(self, data: Any = None, *_args: Any, **_kwargs: Any) -> Any:
        self.calls.append(("table", data))
        return data


def test_streamlit_guard_is_idempotent_and_covers_list_of_dicts() -> None:
    fake = _FakeStreamlit()
    first = install_streamlit_dataframe_guard(
        fake,
        delta_generator_class=False,
    )
    second = install_streamlit_dataframe_guard(
        fake,
        delta_generator_class=False,
    )

    rows = [{"Value": "text"}, {"Value": 1}]
    output = fake.dataframe(rows)

    assert first["dataframe"] is True
    assert second["dataframe"] is False
    assert isinstance(output, pd.DataFrame)
    assert output["Value"].tolist() == ["text", "1"]
    assert rows == [{"Value": "text"}, {"Value": 1}]


def test_arrow_serialisation_accepts_the_normalised_frame() -> None:
    pyarrow = pytest.importorskip("pyarrow")
    source = pd.DataFrame(
        {
            "Value": ["text", 1, b"bytes", {"a": 2}, [3, 4], None],
        }
    )
    rendered = arrow_safe_display_frame(source)
    table = pyarrow.Table.from_pandas(rendered, preserve_index=True)
    assert table.num_rows == len(source)


def test_streamlit_arrow_converter_does_not_need_automatic_repair() -> None:
    dataframe_util = pytest.importorskip("streamlit.dataframe_util")
    source = pd.DataFrame(
        {
            "Value": ["text", 1, b"bytes", {"a": 2}, [3, 4], None],
        }
    )
    rendered = arrow_safe_display_frame(source)
    result = dataframe_util.convert_pandas_df_to_arrow_bytes(rendered)
    assert isinstance(result, bytes)
    assert result



def test_ui_guard_is_installed_explicitly_without_package_import_side_effects() -> None:
    root = Path(__file__).resolve().parents[1]
    init_source = (root / "ui" / "__init__.py").read_text(encoding="utf-8")
    kernel_source = (root / "core" / "kernel.py").read_text(encoding="utf-8")

    assert "install_streamlit_dataframe_guard" not in init_source
    assert "from ui.dataframe_display import install_streamlit_dataframe_guard" in kernel_source

    page_config = kernel_source.index("st.set_page_config(")
    install = kernel_source.index("install_streamlit_dataframe_guard(st_module=st)")
    theme = kernel_source.index("self._apply_theme()", install)
    render = kernel_source.index("self.binder.render()", theme)
    assert page_config < install < theme < render
