from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

from core.i18n import _load_catalog, translate
from survey_studio.condition_tree import (
    add_group,
    add_rule,
    add_value_selection,
    build_component_config,
    empty_tree,
    ensure_tree,
    filter_group_to_tree,
    iter_groups,
    normalize_sql_identifiers,
    sql_to_tree,
    tree_counts,
    tree_signature,
    tree_to_component_wire,
    tree_to_filter_group,
    tree_to_mask,
    tree_to_natural,
    tree_to_sql,
)
from survey_studio.domain import FilterCondition, FilterGroup, FilterOperator
from survey_studio.filter_language import group_signature, group_to_natural, iter_condition_rows
from survey_studio.filter_sql import group_to_select, sql_to_group
from survey_studio.filter_tree import ensure_ui_tree, group_from_ui_tree, ui_tree_from_group
from survey_studio.filter_ui import build_preview, validate_filter
from survey_studio.filtering import FilterEngine
from survey_studio.sql_query import SafeSqlEngine

ROOT = Path(__file__).resolve().parents[1]


def _frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "age": [17, 25, 42, 55],
            "city": ["Warsaw", "Gdansk", "Warsaw", "Krakow"],
            "name": ["Anna", "Bob", "Caroline", "Adam"],
            "score": [1.2, 5.0, 7.5, 10.0],
            "active": [True, False, True, True],
        }
    )


def _nested_group() -> FilterGroup:
    return FilterGroup(
        combinator="and",
        conditions=[
            FilterCondition(column="age", operator=FilterOperator.GTE, value=18),
            FilterCondition(column="city", operator=FilterOperator.IN, value=["Warsaw", "Krakow"]),
        ],
        groups=[
            FilterGroup(
                combinator="or",
                conditions=[
                    FilterCondition(column="name", operator=FilterOperator.CONTAINS, value="a"),
                    FilterCondition(column="score", operator=FilterOperator.BETWEEN, value=4, value_to=8),
                ],
            )
        ],
    )


def _field_types() -> dict[str, str]:
    return {
        "age": "number",
        "city": "select",
        "name": "text",
        "score": "number",
        "active": "boolean",
    }


def test_component_wire_tree_with_children_array_is_normalized_losslessly() -> None:
    """The real React component removes IDs and emits ``children`` arrays."""

    wire_tree = {
        "type": "group",
        "properties": {"conjunction": "AND", "not": False},
        "children": [
            {
                "type": "rule",
                "properties": {
                    "field": "age",
                    "operator": "greater",
                    "value": [40],
                    "valueSrc": ["value"],
                    "valueType": ["number"],
                },
            },
            {
                "type": "group",
                "properties": {"conjunction": "OR", "not": True},
                "children": [
                    {
                        "type": "rule",
                        "properties": {
                            "field": "city",
                            "operator": "equal",
                            "value": ["Warsaw"],
                        },
                    }
                ],
            },
        ],
    }

    normalized = ensure_tree(wire_tree)

    assert tree_counts(normalized) == (2, 2, 2)
    condition_fields = {
        child["properties"]["field"]
        for child in normalized["children1"].values()
        if child["type"] == "rule"
    }
    assert condition_fields == {"age"}
    assert tree_to_mask(_frame(), normalized).tolist() == [False, False, False, True]

    browser_seed = tree_to_component_wire(normalized)
    assert "id" not in browser_seed
    assert "children1" not in browser_seed
    assert isinstance(browser_seed["children"], list)
    assert browser_seed["children"][0]["properties"]["field"] == "age"
    assert tree_signature(ensure_tree(browser_seed)) == tree_signature(normalized)


def test_nested_tree_sql_tree_round_trip_and_results_match() -> None:
    frame = _frame()
    group = _nested_group()
    sql = group_to_select(group)
    parsed = sql_to_group(sql, columns=frame.columns)

    assert parsed == group
    pandas_result = FilterEngine().apply(frame, group).reset_index(drop=True)
    sql_result = SafeSqlEngine().execute(frame, sql).frame.reset_index(drop=True)
    pd.testing.assert_frame_equal(sql_result, pandas_result, check_dtype=False)


def test_sql_to_tree_accepts_full_select_and_nested_boolean_groups() -> None:
    group = sql_to_group(
        "SELECT * FROM data WHERE city = 'Warsaw' OR (age >= 50 AND active = 1) ORDER BY age",
        columns=_frame().columns,
    )
    result = FilterEngine().apply(_frame(), group)
    assert result.index.tolist() == [0, 2, 3]
    assert group.combinator == "or"
    assert len(group.groups) == 1


def test_advanced_sql_repairs_unquoted_multiword_business_columns() -> None:
    frame = pd.DataFrame(
        {
            "Favourite Animals": ["Dogs", "Cats", "Dogs"],
            "Respondent Age": [22, 41, 57],
        }
    )
    raw_sql = (
        "SELECT Favourite Animals, Respondent Age FROM data "
        "WHERE Favourite Animals = 'Dogs' AND Respondent Age > 40 "
        "ORDER BY Respondent Age"
    )
    normalized = normalize_sql_identifiers(raw_sql, frame.columns)

    assert '"Favourite Animals"' in normalized
    assert '"Respondent Age"' in normalized
    assert "'Dogs'" in normalized

    tree = sql_to_tree(
        raw_sql,
        columns=frame.columns,
        field_types={"Favourite Animals": "select", "Respondent Age": "number"},
    )
    assert tree_to_mask(frame, tree).tolist() == [False, False, True]


def test_identifier_repair_does_not_modify_literals_comments_or_existing_quotes() -> None:
    columns = ["Favourite Animals"]
    raw_sql = (
        "SELECT \"Favourite Animals\" FROM data "
        "WHERE Favourite Animals = 'Favourite Animals' "
        "-- Favourite Animals must remain a comment\n"
    )
    normalized = normalize_sql_identifiers(raw_sql, columns)

    assert normalized.count('"Favourite Animals"') == 2
    assert "'Favourite Animals'" in normalized
    assert "-- Favourite Animals must remain a comment" in normalized


def test_legacy_visual_tree_ids_survive_streamlit_reruns() -> None:
    """Old saved FilterGroup sessions remain migratable to the owner tree."""

    tree = ui_tree_from_group(_nested_group())
    expected = (tree["_id"], tree["conditions"][0]["_id"], tree["groups"][0]["_id"])
    for _ in range(5):
        tree = ensure_ui_tree(tree)
    assert expected == (tree["_id"], tree["conditions"][0]["_id"], tree["groups"][0]["_id"])
    assert group_from_ui_tree(tree) == _nested_group()


def test_owner_condition_tree_example_round_trips_and_matches_dataframe() -> None:
    frame = pd.DataFrame(
        {
            "Age": [10, 20, 50, 80],
            "First Name": ["Bob", "Mia", "Adam", "Mona"],
            "Sex": ["Male", "Male", "Female", "Male"],
            "Likes tomatoes": [False, False, True, True],
        }
    )
    tree = json.loads((ROOT / "examples" / "condition_tree_example.json").read_text(encoding="utf-8"))
    source_sql = (ROOT / "examples" / "condition_tree_example.sql").read_text(encoding="utf-8")
    parsed = sql_to_tree(
        source_sql,
        columns=frame.columns,
        field_types={
            "Age": "number",
            "First Name": "text",
            "Sex": "select",
            "Likes tomatoes": "boolean",
        },
    )

    assert tree_counts(tree) == (4, 3, 2)
    assert tree_to_mask(frame, tree).tolist() == [False, True, True, False]
    assert tree_to_mask(frame, parsed).tolist() == [False, True, True, False]
    assert tree_to_sql(parsed) == tree_to_sql(tree)
    assert "First Name contains" in tree_to_natural(tree)


def test_owner_tree_preserves_nested_group_negation_and_value_explorer_mutations() -> None:
    tree = empty_tree()
    tree = add_group(tree, conjunction="OR", negated=True)
    nested_group_id = list(iter_groups(tree))[1][0]
    tree = add_rule(
        tree,
        field="age",
        operator="between",
        value=[18, 30],
        target_group_id=nested_group_id,
    )
    tree = add_value_selection(
        tree,
        field="city",
        values=["Warsaw", "Krakow"],
        target_group_id=nested_group_id,
        field_type="select",
    )

    assert tree_counts(tree) == (2, 2, 2)
    where = tree_to_sql(tree)
    assert "NOT" in where and "BETWEEN 18 AND 30" in where and " IN (" in where
    expected = tree_to_mask(_frame(), tree)
    parsed = sql_to_tree(where, columns=_frame().columns, field_types=_field_types())
    assert tree_to_mask(_frame(), parsed).tolist() == expected.tolist()



def test_sql_operator_matrix_preserves_not_between_not_in_not_like_and_null_checks() -> None:
    frame = _frame().assign(note=[None, None, "present", None])
    sql = (
        "SELECT * FROM data WHERE "
        "age NOT BETWEEN 18 AND 50 "
        "AND city NOT IN ('Gdansk') "
        "AND name NOT LIKE 'C%' "
        "AND note IS NULL "
        "AND active IS NOT NULL"
    )
    field_types = {**_field_types(), "note": "text"}
    tree = sql_to_tree(sql, columns=frame.columns, field_types=field_types)

    assert tree_to_mask(frame, tree).tolist() == [True, False, False, True]
    generated = tree_to_sql(tree)
    reparsed = sql_to_tree(generated, columns=frame.columns, field_types=field_types)
    assert tree_to_mask(frame, reparsed).tolist() == [True, False, False, True]
    natural = tree_to_natural(tree)
    assert "not" in natural.casefold()
    assert "empty" in natural.casefold()


def test_component_config_preserves_owner_text_operators_by_default() -> None:
    frame = pd.DataFrame(
        {
            "free_text": ["alpha", "beta", "alpha"],
            "category": pd.Series(["A", "B", "A"], dtype="category"),
        }
    )

    default_config = build_component_config(frame)
    promoted_config = build_component_config(frame, promote_low_cardinality=True)

    assert default_config["fields"]["free_text"]["type"] == "text"
    assert default_config["fields"]["category"]["type"] == "select"
    assert promoted_config["fields"]["free_text"]["type"] == "select"


def test_select_fields_use_native_component_operators_for_single_values_and_sql() -> None:
    tree = add_value_selection(
        empty_tree(),
        field="city",
        values=["Warsaw"],
        field_type="select",
    )
    rule = next(iter(tree["children1"].values()))
    assert rule["properties"]["operator"] == "select_equals"

    excluded = add_value_selection(
        empty_tree(),
        field="city",
        values=["Warsaw"],
        negated=True,
        field_type="select",
    )
    excluded_rule = next(iter(excluded["children1"].values()))
    assert excluded_rule["properties"]["operator"] == "select_not_equals"

    parsed = sql_to_tree(
        "city = 'Warsaw'",
        columns=_frame().columns,
        field_types=_field_types(),
    )
    parsed_rule = next(iter(parsed["children1"].values()))
    assert parsed_rule["properties"]["operator"] == "select_equals"
    assert tree_to_mask(_frame(), parsed).tolist() == [True, False, True, False]


def test_empty_owner_tree_sql_round_trip_remains_an_empty_filter() -> None:
    tree = empty_tree()
    sql = f"SELECT * FROM data WHERE {tree_to_sql(tree)}"
    parsed = sql_to_tree(sql, columns=_frame().columns, field_types=_field_types())
    assert tree_counts(parsed)[0] == 0
    assert tree_to_mask(_frame(), parsed).all()

def test_filtergroup_bridge_is_bidirectional_for_saved_legacy_filters() -> None:
    group = _nested_group()
    rich_tree = filter_group_to_tree(group, field_types=_field_types())
    recovered = tree_to_filter_group(rich_tree)
    assert group_signature(recovered) == group_signature(group)
    assert tree_to_mask(_frame(), rich_tree).tolist() == FilterEngine().mask(_frame(), group).tolist()


def test_filter_sql_natural_and_value_rows_are_views_of_one_group() -> None:
    group = _nested_group()
    sql = group_to_select(group)
    parsed = sql_to_group(sql, columns=_frame().columns)
    description = group_to_natural(group, column_labels={"city": "Miasto", "age": "Wiek"})
    rows = list(iter_condition_rows(group, column_labels={"city": "Miasto", "age": "Wiek"}))

    assert group_signature(parsed) == group_signature(group)
    assert "Wiek" in description and "Miasto" in description
    assert len(rows) == 4
    assert {row["Column"] for row in rows} >= {"Wiek", "Miasto"}
    assert all(row["Natural-language description"] for row in rows)


def test_value_explorer_sql_and_natural_input_synchronize_every_filter_view() -> None:
    app = ROOT / "tests" / "_filter_ui_apptest_app.py"
    at = AppTest.from_file(str(app), default_timeout=30).run()

    next(widget for widget in at.toggle if widget.label == "Use real value lists for low-cardinality text columns").set_value(True).run()
    next(widget for widget in at.selectbox if widget.label == "Column to explore").set_value("city").run()
    next(widget for widget in at.multiselect if widget.label == "Values").set_value(["Warsaw", "Krakow"]).run()
    next(button for button in at.button if button.label == "Add Value Explorer condition to tree").click().run()

    assert not at.exception
    assert at.session_state["test.builder.origin"] == "value_explorer"
    assert "`city` IN ('Warsaw', 'Krakow')" in at.session_state["test.builder.sql"]
    assert "city is one of" in at.session_state["test.builder.natural_description"]
    first_rule = next(iter(at.session_state["test.builder.tree"]["children1"].values()))
    assert first_rule["properties"]["field"] == "city"
    assert first_rule["properties"]["operator"] == "select_any_in"

    sql_widget = next(widget for widget in at.text_area if widget.label == "SQL query")
    assert sql_widget.key.startswith("test.builder.sql_editor.")
    assert sql_widget.key != "test.builder.sql"
    sql_widget.set_value("SELECT * FROM data WHERE age >= 42 AND city = 'Warsaw'").run()
    next(button for button in at.button if button.label == "SQL → tree + natural language").click().run()

    assert not at.exception
    assert at.session_state["test.builder.origin"] == "sql"
    assert at.session_state["test.builder.sql"] == "SELECT * FROM data WHERE age >= 42 AND city = 'Warsaw'"
    assert "age is greater than or equal to 42" in at.session_state["test.builder.natural_description"]
    assert tree_counts(at.session_state["test.builder.tree"])[0] == 2
    seed = at.session_state["test.builder.value_explorer_seed"]
    assert seed["column"] == "city"
    assert seed["selected"] == ["Warsaw"]

    next(widget for widget in at.text_area if widget.label == "Filtering command").set_value("age powyżej 25").run()
    next(button for button in at.button if button.label == "Natural language → tree + SQL").click().run()

    assert not at.exception
    assert at.session_state["test.builder.origin"] == "natural_language"
    assert "`age` > 25" in at.session_state["test.builder.sql"]
    assert "age is greater than 25" in at.session_state["test.builder.natural_description"]
    assert at.session_state["result_count"] == 2
    rule = next(iter(at.session_state["test.builder.tree"]["children1"].values()))
    assert rule["properties"]["operator"] == "greater"

    # A normal Streamlit rerun must not restore the selection that was active
    # before the natural-language filter was generated.
    at = at.run()
    assert not at.exception
    assert at.session_state["result_count"] == 2
    assert at.session_state["test.builder.origin"] == "natural_language"
    assert "`age` > 25" in at.session_state["test.builder.sql"]


def test_filter_result_preview_restores_accepted_rejected_and_combined_modes() -> None:
    app = ROOT / "tests" / "_filter_ui_apptest_app.py"
    at = AppTest.from_file(str(app), default_timeout=30).run()

    result_mode = next(widget for widget in at.radio if widget.label == "Display mode")
    assert result_mode.options == [
        "Accepted records only",
        "Rejected records only",
        "Accepted and rejected records with status",
    ]

    next(widget for widget in at.text_area if widget.label == "Filtering command").set_value(
        "age above 25"
    ).run()
    next(button for button in at.button if button.label == "Natural language → tree + SQL").click().run()
    next(widget for widget in at.radio if widget.label == "Display mode").set_value("all").run()

    assert not at.exception
    combined = at.dataframe[0].value
    assert combined.columns[0] == "Filter result"
    assert combined["Filter result"].tolist().count("✓ Accepted") == 2
    assert combined["Filter result"].tolist().count("✕ Rejected") == 2

    next(widget for widget in at.radio if widget.label == "Display mode").set_value("rejected").run()
    rejected = at.dataframe[0].value
    assert rejected["age"].tolist() == [17, 25]


def test_advanced_natural_language_sql_quotes_multiword_columns_before_tree_conversion() -> None:
    app = ROOT / "tests" / "_filter_advanced_sql_apptest_app.py"
    at = AppTest.from_file(str(app), default_timeout=30).run()

    next(widget for widget in at.text_area if widget.label == "Filtering command").set_value(
        "show dog owners above 40"
    ).run()
    next(button for button in at.button if button.label == "Natural language → advanced SQL").click().run()

    assert not at.exception
    assert at.session_state["advanced_result_count"] == 1
    normalized_sql = at.session_state["advanced.builder.sql"]
    assert '"Favourite Animals"' in normalized_sql
    assert '"Respondent Age" > 40' in normalized_sql
    assert "'Dogs'" in normalized_sql


def test_advanced_sql_uses_validated_filter_fallback_when_where_is_not_tree_representable() -> None:
    app = ROOT / "tests" / "_filter_advanced_sql_fallback_apptest_app.py"
    at = AppTest.from_file(str(app), default_timeout=30).run()

    next(widget for widget in at.text_area if widget.label == "Filtering command").set_value(
        "respondents above 40"
    ).run()
    next(button for button in at.button if button.label == "Natural language → advanced SQL").click().run()

    assert not at.exception
    assert at.session_state["fallback_result_count"] == 2
    assert "`Respondent Age` > 40" in at.session_state["fallback.builder.sql"]
    assert at.session_state["fallback.builder.origin"] == "natural_language"


def test_late_filter_synchronization_does_not_mutate_instantiated_widget_state() -> None:
    app = ROOT / "tests" / "_filter_state_lifecycle_apptest_app.py"
    at = AppTest.from_file(str(app), default_timeout=30).run()
    next(button for button in at.button if button.label == "Late synchronize").click().run()

    prefix = (
        "projects.analytics.7bf499b103.filters."
        "selection_selection_selection_selection_dataset_source_6db37c8d00_673aaf_c8c2ba"
    )
    assert not at.exception
    assert at.session_state[f"{prefix}.builder.origin"] == "natural_language"
    assert "`age` > 25" in at.session_state[f"{prefix}.builder.sql"]
    sql_widget = next(widget for widget in at.text_area if widget.label == "SQL query")
    assert sql_widget.key.startswith(f"{prefix}.builder.sql_editor.")
    assert sql_widget.key != f"{prefix}.builder.sql"


def test_filter_validation_and_preview_use_same_canonical_definition() -> None:
    frame = _frame()
    group = FilterGroup(conditions=[FilterCondition(column="age", operator=FilterOperator.GTE, value="wrong")])
    assert "valid number" in " ".join(validate_filter(group, frame))

    class Studio:
        filters = FilterEngine()

    preview = build_preview(Studio(), frame, filter_group_to_tree(_nested_group(), field_types=_field_types()))
    assert not preview.errors
    assert preview.frame.index.tolist() == [2, 3]
    assert "WHERE" in preview.sql


def test_saved_filters_can_store_native_owner_tree_and_legacy_projection(tmp_path: Path) -> None:
    engine = FilterEngine(tmp_path)
    tree = filter_group_to_tree(_nested_group(), field_types=_field_types())
    path = engine.save(
        "Respondenci 18+",
        _nested_group(),
        dataset_id="answers",
        description="test",
        condition_tree=tree,
        sql=f"SELECT * FROM `data` WHERE {tree_to_sql(tree)}",
        natural_language=tree_to_natural(tree),
    )
    filter_id = path.stem.removeprefix("filter_")
    loaded = engine.load(filter_id)
    assert loaded["dataset_id"] == "answers"
    assert FilterGroup.model_validate(loaded["definition"]) == _nested_group()
    assert tree_signature(loaded["condition_tree"]) == tree_signature(tree)
    assert loaded["format"] == "raqb_condition_tree_v2"
    assert engine.delete(filter_id) is True
    assert engine.delete(filter_id) is False


def test_compatibility_component_stale_callback_cannot_restore_previous_filter() -> None:
    app = ROOT / "tests" / "_filter_stale_component_apptest_app.py"
    at = AppTest.from_file(str(app), default_timeout=30).run()

    next(button for button in at.button if button.label == "Generate adult with stale callback").click().run()

    assert not at.exception
    assert at.session_state["sim.result_count"] == 3
    assert at.session_state["sim.builder.origin"] == "natural_language"
    assert "`age` >= 18" in at.session_state["sim.builder.sql"]

    # A further normal rerun must still retain the generated filter.
    at = at.run()
    assert not at.exception
    assert at.session_state["sim.result_count"] == 3
    assert at.session_state["sim.builder.origin"] == "natural_language"

    # The upstream compatibility path still recognizes a genuine visual
    # callback, while the bundled staged frontend avoids such callbacks until
    # its Apply button is pressed.
    next(button for button in at.button if button.label == "Simulate visual tree edit").click().run()
    assert not at.exception
    assert at.session_state["sim.result_count"] == 1
    assert at.session_state["sim.builder.origin"] == "tree"
    assert "`age` > 30" in at.session_state["sim.builder.sql"]


def test_staged_visual_tree_keeps_browser_draft_until_explicit_apply() -> None:
    app = ROOT / "tests" / "_filter_staged_apply_apptest_app.py"
    at = AppTest.from_file(str(app), default_timeout=30).run()

    assert not at.exception
    assert at.session_state["stage.result_count"] == 3
    assert at.session_state["stage.builder.origin"] == "tree"
    assert "`age` >= 18" in at.session_state["stage.builder.sql"]

    # Creating/editing a draft inside the browser component must not change the
    # canonical tree, SQL or active selection.
    next(button for button in at.button if button.label == "Create browser-only draft").click().run()
    assert not at.exception
    assert at.session_state["stage.browser_draft_exists"] is True
    assert at.session_state["stage.result_count"] == 3
    assert "`age` >= 18" in at.session_state["stage.builder.sql"]

    # Only the explicit Apply action commits the draft to Python and downstream
    # modules.
    next(button for button in at.button if button.label == "Apply browser draft").click().run()
    assert not at.exception
    assert at.session_state["stage.result_count"] == 1
    assert at.session_state["stage.builder.origin"] == "tree"
    assert "`age` > 30" in at.session_state["stage.builder.sql"]


def test_staged_component_rejects_a_commit_from_an_obsolete_seed_revision() -> None:
    app = ROOT / "tests" / "_condition_tree_revision_apptest_app.py"
    at = AppTest.from_file(str(app), default_timeout=30).run()

    assert not at.exception
    assert at.session_state["revision.result_count"] == 3

    next(button for button in at.button if button.label == "Emit a valid applied commit").click().run()
    assert not at.exception
    assert at.session_state["revision.result_count"] == 1

    # The component's last emitted value belongs to the previous seed.  An
    # external SQL/NL/Value-Explorer replacement must win immediately and must
    # not be overwritten by that stale value on the same rerun.
    next(
        button for button in at.button if button.label == "Replace canonical filter externally"
    ).click().run()
    assert not at.exception
    assert at.session_state["revision.result_count"] == 2

    at = at.run()
    assert not at.exception
    assert at.session_state["revision.result_count"] == 2


def test_natural_language_click_wins_over_a_component_value_returned_earlier_in_the_pass() -> None:
    """A tree component result must not abort the later NL button handler."""

    app = ROOT / "tests" / "_filter_staged_nl_priority_apptest_app.py"
    at = AppTest.from_file(str(app), default_timeout=30).run()

    natural_button = next(
        button for button in at.button if button.label == "Natural language → tree + SQL"
    )
    advanced_button = next(
        button for button in at.button if button.label == "Natural language → advanced SQL"
    )
    assert natural_button.disabled is False
    assert advanced_button.disabled is False

    next(widget for widget in at.text_area if widget.label == "Filtering command").set_value(
        "age above 40"
    ).run()
    next(
        button for button in at.button if button.label == "Natural language → tree + SQL"
    ).click().run()

    assert not at.exception
    assert at.session_state["prio.builder.origin"] == "natural_language"
    assert "`age` > 40" in at.session_state["prio.builder.sql"]
    assert at.session_state["prio.result_count"] == 2


def test_polish_natural_language_filter_survives_real_component_wire_callbacks() -> None:
    """Regression for the browser callback that used to clear a fresh NL filter."""

    app = ROOT / "tests" / "_filter_stale_component_apptest_app.py"
    at = AppTest.from_file(str(app), default_timeout=30).run()

    next(widget for widget in at.text_area if widget.label == "Filtering command").set_value(
        "chce tylko osoby powyzej 40 roku zycia"
    ).run()
    next(button for button in at.button if button.label == "Natural language → tree + SQL").click().run()

    assert not at.exception
    assert at.session_state["sim.result_count"] == 1
    assert at.session_state["sim.builder.origin"] == "natural_language"
    assert "`age` > 40" in at.session_state["sim.builder.sql"]

    # The real component immediately emits its ID-less ``children`` payload.
    # Multiple ordinary reruns must keep the same canonical tree and result.
    at = at.run().run()
    assert not at.exception
    assert at.session_state["sim.result_count"] == 1
    assert at.session_state["sim.builder.origin"] == "natural_language"
    assert "`age` > 40" in at.session_state["sim.builder.sql"]


def test_dynamic_i18n_values_do_not_leak_bracket_placeholders() -> None:
    _load_catalog.cache_clear()
    assert translate("Showing [1] / [1] • scope=[status]", lang="polski") == (
        "Wyświetlanie 1 / 1 • zakres=status"
    )
    assert translate("Showing [7] / [8] • scope=[global]", lang="polski") == (
        "Wyświetlanie 7 / 8 • zakres=global"
    )
    assert translate("Columns: [12]", lang="english") == "Columns: 12"


def test_rich_owner_tree_ui_uses_staged_component_without_external_apply_button() -> None:
    app = ROOT / "tests" / "_rich_tree_apply_apptest_app.py"
    at = AppTest.from_file(str(app), default_timeout=30).run()
    assert not at.exception
    assert [tab.label for tab in at.tabs] == [
        "Condition tree",
        "Value explorer",
        "SQL ↔ Tree ↔ NL",
        "Natural language / speech",
        "Saved filters",
    ]
    assert len(at.get("component_instance")) == 1
    assert not any(button.label == "Apply condition tree" for button in at.button)
    assert any(button.label == "Reload visual editor from the applied filter" for button in at.button)
    assert any(
        "Visual tree edits stay inside the editor" in message.value
        for message in at.info
    )


def test_filter_ui_uses_owner_component_and_has_all_bidirectional_routes() -> None:
    workspace = (ROOT / "survey_studio" / "streamlit_workspace.py").read_text(encoding="utf-8")
    rich_ui = (ROOT / "survey_studio" / "filter_ui.py").read_text(encoding="utf-8")
    component = (ROOT / "survey_studio" / "condition_tree" / "component.py").read_text(encoding="utf-8")
    assert "from survey_studio.filter_ui import RichFilterWorkspace" in workspace
    assert "ConditionTreeComponent" in rich_ui
    assert "streamlit_condition_tree" in component
    assert "Natural language → tree + SQL" in rich_ui
    assert "SQL → tree + natural language" in rich_ui
    assert "Tree → SQL + natural language" not in rich_ui
    assert "Visual tree edits stay inside the editor" in rich_ui
    assert "Add Value Explorer condition to tree" in rich_ui
    assert "_render_rule_filter" not in workspace
    assert "_render_filter_tree" not in workspace


def test_bundled_condition_tree_commits_only_from_apply_button() -> None:
    component = (ROOT / "survey_studio" / "condition_tree" / "component.py").read_text(
        encoding="utf-8"
    )
    bundle = next(
        (ROOT / "survey_studio" / "condition_tree" / "frontend" / "build" / "static" / "js").glob(
            "main.*.js"
        )
    ).read_text(encoding="utf-8")

    assert "stage_a_condition_tree" in component
    assert 'onChange=function(e){r.setState({tree:e,dirty:!0})}' in bundle
    assert 'applyChanges=function(){' in bundle
    assert 'r.setStreamlitValue(e)' in bundle
    assert 'seed_revision:r.state.seedRevision' in bundle
    assert 'config_revision:r.state.configRevision' in bundle
    assert 'debouncedSetStreamlitValue' not in bundle
    assert 'r.setStreamlitValue(a)' not in bundle
    assert "stagea-condition-tree-actions" in bundle

    frontend = ROOT / "survey_studio" / "condition_tree" / "frontend"
    assert (frontend / "UPSTREAM_NOTICE.md").is_file()
    assert (frontend / "UPSTREAM_LICENSE.txt").is_file()
    assert not list((frontend / "build").rglob("*.woff"))
    assert not list((frontend / "build").rglob("*.woff2"))
    assert not list((frontend / "build").rglob("*.map"))


def test_new_owner_tree_labels_are_seeded_for_autofill_and_polish_ui() -> None:
    english = json.loads((ROOT / "config" / "i18n" / "english.json").read_text(encoding="utf-8"))
    polish = json.loads((ROOT / "config" / "i18n" / "polski.json").read_text(encoding="utf-8"))
    for key in (
        "Condition tree",
        "Value explorer",
        "SQL ↔ Tree ↔ NL",
        "Natural language → tree + SQL",
        "SQL → tree + natural language",
        "Tree → SQL + natural language",
        "Add Value Explorer condition to tree",
        "Saved filters",
    ):
        assert english[key] == key
        assert polish[key] != key
