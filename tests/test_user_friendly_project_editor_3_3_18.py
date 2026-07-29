from __future__ import annotations

import json
from pathlib import Path

from ankieterm_blocks.friendly_preview import build_block_preview
from core.i18n import set_lang

ROOT = Path(__file__).resolve().parents[1]


def _definition_payloads():
    for path in sorted((ROOT / "examples" / "block_platform" / "catalog" / "definitions").glob("*.json")):
        wrapper = json.loads(path.read_text(encoding="utf-8"))
        yield wrapper.get("definition", wrapper)


def test_every_builtin_definition_has_a_human_readable_preview() -> None:
    implementations: set[str] = set()
    for definition in _definition_payloads():
        implementation = str(definition.get("implementation") or "passthrough")
        implementations.add(implementation)
        preview = build_block_preview(implementation, definition.get("default_config") or {})
        assert preview["summary"], implementation
        assert preview["sections"], implementation
        assert all(section.get("kind") in {"table", "text", "code", "list"} for section in preview["sections"])

    assert {
        "data_source",
        "data_model",
        "column_mapping",
        "value_mapping",
        "filter",
        "join",
        "form_schema",
        "grouping",
        "matching",
        "chart",
        "report",
    }.issubset(implementations)


def test_column_mapping_and_form_schema_preview_show_business_rows() -> None:
    set_lang("english")
    mapping = build_block_preview(
        "column_mapping",
        {"mapping": {"satisfaction": "score", "department_name": "department"}, "strict": True},
    )
    rows = mapping["sections"][0]["rows"]
    assert rows == [
        {"Input column": "satisfaction", "Output column": "score"},
        {"Input column": "department_name", "Output column": "department"},
    ]

    form = build_block_preview(
        "form_schema",
        {
            "form_schema": {
                "name": "Test",
                "sections": [
                    {
                        "section_id": "main",
                        "title": "Dane",
                        "fields": [
                            {
                                "field_id": "score",
                                "label": "Ocena",
                                "field_type": "rating",
                                "required": True,
                                "options": ["1", "2", "3"],
                            }
                        ],
                    }
                ],
            }
        },
    )
    question_rows = next(section["rows"] for section in form["sections"] if section["kind"] == "table")
    assert question_rows[0]["Question"] == "Ocena"
    assert question_rows[0]["Type"] == "rating"
    assert question_rows[0]["Required"] is True


def test_filter_preview_keeps_nl_sql_and_tree_interchange_visible() -> None:
    set_lang("english")
    preview = build_block_preview(
        "filter",
        {
            "natural_language": "Ocena jest co najmniej równa 3",
            "sql": "SELECT * FROM data WHERE score >= 3",
            "condition_tree": {
                "type": "group",
                "properties": {"conjunction": "AND"},
                "children1": {
                    "r1": {
                        "type": "rule",
                        "properties": {"field": "score", "operator": "greater_or_equal", "value": 3},
                    }
                },
            },
        },
    )
    kinds = [section["kind"] for section in preview["sections"]]
    assert kinds == ["text", "code", "table"]
    assert preview["sections"][-1]["rows"][0]["Field"] == "score"
    assert preview["sections"][-1]["rows"][0]["Value"] == 3


def test_preview_masks_credentials_in_generic_configuration() -> None:
    set_lang("english")
    preview = build_block_preview(
        "custom_plugin",
        {"endpoint": "https://example.invalid", "api_key": "top-secret", "password": "secret"},
    )
    values = {row["Setting"]: row["Value"] for row in preview["sections"][0]["rows"]}
    assert "top-secret" not in values.values()
    assert "secret" not in values.values()
    assert "••••••••" in values.values()


def test_project_graph_ui_uses_dialog_and_friendly_read_only_details() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    frontend = (
        ROOT / "ankieterm_blocks" / "graph_component" / "frontend" / "build" / "index.html"
    ).read_text(encoding="utf-8")

    assert "def _render_read_only_instance_detail" in source
    assert "self._render_read_only_instance_detail(project, instance)" in source
    read_only = source[source.index("    def _render_read_only_graph(") : source.index("    def _render_exports(")]
    assert "st.json(" not in read_only

    assert "def _render_requested_instance_dialog" in source
    assert "@dialog_factory(" in source
    assert 'width="large"' in source
    assert "self._request_instance_dialog(project.project_id, selected_node)" in source
    assert 'editor_presentation="dialog"' in source
    assert "Enable raw JSON editing for this instance" in source

    tree = source[source.index("    def _render_tree(") : source.index("    def _render_palette(")]
    assert "row_action" not in tree
    assert "open_dialog_on_select" in tree
    assert "↙ {len(incoming)} · ↗ {len(outgoing)}" in tree

    assert "white-space:nowrap;min-height:34px" in frontend
    assert "value('select',{node_id:n.id" in frontend


def test_project_toolbar_places_selector_above_readable_actions() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    structure = source[
        source.index("    def _render_project_structure_editor(") : source.index("    def _latest_form_publications(")
    ]
    selector_position = structure.index("selected_from_list = st.selectbox")
    toolbar_position = structure.index("add_col, edit_col, duplicate_col, remove_col = st.columns(4)")
    connection_toolbar_position = structure.index("input_connect_col, output_connect_col = st.columns(2)")
    assert selector_position < toolbar_position < connection_toolbar_position
    assert 'f"⧉ {_tr(\'Copy\')}"' in structure
    assert "selector_col, add_col" not in structure
