from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_transformation_quick_actions_use_readable_two_column_grid() -> None:
    source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    start = source.index("def _transform_editor")
    end = source.index("def _seed_filter_state", start)
    editor = source[start:end]

    assert "for row_start in range(0, len(quick_specs), 2)" in editor
    assert 'quick_columns = st.columns(2, gap="medium")' in editor
    assert "st.columns(len(quick_specs))" not in editor
    assert "add_columns = st.columns([4, 1])" not in editor
    assert "f\"＋ {_tr('Add operation')}\"" in editor


def test_project_tree_uses_a_compact_column_next_to_the_editor() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")

    assert "tree_ratio = [0.58, 2.42] if use_dialog else [0.52, 2.48]" in source
    assert 'tree_col, detail_col = st.columns([0.52, 2.28], gap="large")' in source
