from __future__ import annotations

import pandas as pd

from ankieterm_blocks.data_mapping import apply_value_mapping_frame


def test_value_mapping_adds_new_categories_before_editor_preview_assignment() -> None:
    frame = pd.DataFrame(
        {
            "favourite_place": pd.Series(
                ["W górach", "Nad wodą", "W lesie", "W górach"],
                dtype="category",
            )
        }
    )

    result, metadata = apply_value_mapping_frame(
        frame,
        {
            "favourite_place": {
                "W górach": "mountains",
                "Nad wodą": "water",
                "W lesie": "forest",
            }
        },
    )

    assert result["favourite_place"].tolist() == [
        "mountains",
        "water",
        "forest",
        "mountains",
    ]
    assert isinstance(result["favourite_place"].dtype, pd.CategoricalDtype)
    assert {"mountains", "water", "forest"}.issubset(
        set(result["favourite_place"].cat.categories)
    )
    assert metadata["mapped_values"] == {"favourite_place": 4}
    assert metadata["dtype_changes"] == {}


def test_value_mapping_preserves_unmatched_categorical_values() -> None:
    frame = pd.DataFrame(
        {
            "segment": pd.Series(
                pd.Categorical(
                    ["A", "B", "C"],
                    categories=["A", "B", "C"],
                    ordered=True,
                )
            )
        }
    )

    result, _metadata = apply_value_mapping_frame(frame, {"segment": {"A": "Alpha"}})

    assert result["segment"].tolist() == ["Alpha", "B", "C"]
    assert isinstance(result["segment"].dtype, pd.CategoricalDtype)
    assert result["segment"].cat.ordered is True
    assert "Alpha" in result["segment"].cat.categories


def test_value_mapping_widens_nullable_numeric_dtype_for_text_target() -> None:
    frame = pd.DataFrame({"code": pd.Series([1, 2, pd.NA], dtype="Int64")})

    result, metadata = apply_value_mapping_frame(frame, {"code": {"1": "one"}})

    assert result["code"].tolist()[0] == "one"
    assert result["code"].tolist()[1] == 2
    assert pd.isna(result["code"].tolist()[2])
    assert str(result["code"].dtype) == "object"
    assert metadata["dtype_changes"] == {
        "code": {"input": "Int64", "output": "object"}
    }


def test_value_mapping_handles_null_category_replacement() -> None:
    frame = pd.DataFrame(
        {"answer": pd.Series(["yes", None, "no"], dtype="category")}
    )

    result, metadata = apply_value_mapping_frame(
        frame,
        {"answer": {"<NULL>": "missing", "yes": "YES"}},
    )

    assert result["answer"].tolist() == ["YES", "missing", "no"]
    assert metadata["mapped_values"] == {"answer": 2}
