from __future__ import annotations

from pathlib import Path
from typing import Any

from ankieterm_blocks.graph import SelectionCoordinator

ROOT = Path(__file__).resolve().parents[1]


class DictState:
    def __init__(self) -> None:
        self.values: dict[str, Any] = {}

    def get(self, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self.values[key] = value


def test_selection_coordinator_remembers_last_explicit_node_per_project() -> None:
    state = DictState()
    selection = SelectionCoordinator(state)

    selection.select(
        project_id="project-a",
        node_id="node-second",
        graph_revision=4,
        view_revision=2,
        source="tree",
    )
    assert selection.remembered_node("project-a") == "node-second"

    # Clearing the visual canvas selection must not make the structure editor
    # silently fall back to the first project block.
    selection.select(
        project_id="project-a",
        node_id=None,
        graph_revision=4,
        view_revision=2,
        source="graph-clear",
    )
    assert selection.token() is not None
    assert selection.token().node_id is None
    assert selection.remembered_node("project-a") == "node-second"

    selection.select(
        project_id="project-b",
        node_id="node-b",
        graph_revision=1,
        view_revision=1,
        source="tree",
    )
    assert selection.remembered_node("project-a") == "node-second"
    assert selection.remembered_node("project-b") == "node-b"


def test_project_selector_is_synchronised_from_canonical_selection_before_render() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    structure = source[
        source.index("    def _render_project_structure_editor(") : source.index("    def _latest_form_publications(")
    ]

    assert "canonical_selection = selected_id if selected_id in ordered else ordered[0]" in structure
    assert "self._set_widget_state(selector_key, canonical_selection)" in structure
    assert "on_change=_on_structure_selector_change" in structure
    assert 'source="structure-selector"' in structure
    assert "if selected_from_list != selected_id" not in structure
    assert "self._rerun()\n\n            add_col" not in structure


def test_dialog_editor_is_pinned_to_requested_instance() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    dialog = source[
        source.index("    def _render_requested_instance_dialog(") : source.index("    def _render_read_only_graph(")
    ]
    inspector = source[
        source.index("    def _render_inspector(") : source.index("    @staticmethod\n    def _execution_rows")
    ]

    assert dialog.count("self._render_inspector(project, view, instance_id=instance_id)") == 2
    assert "instance_id: str | None = None" in inspector
    assert "if instance_id in project.instances" in inspector


def test_graph_frontend_uses_backend_selection_as_exact_state() -> None:
    frontend = (
        ROOT / "ankieterm_blocks" / "graph_component" / "frontend" / "build" / "index.html"
    ).read_text(encoding="utf-8")
    assert "Object.prototype.hasOwnProperty.call(args,'selected_node_id')" in frontend
    assert "selectedNode=args.selected_node_id??selectedNode" not in frontend
