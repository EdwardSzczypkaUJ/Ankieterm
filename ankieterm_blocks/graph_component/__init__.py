"""Controlled Streamlit component for the synchronized project graph.

The browser receives a projection of ``ProjectGraph`` plus ``GraphViewState``
and emits tokened intents. It never owns a second business graph.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

_COMPONENT = None
_COMPONENT_ERROR: str | None = None

try:  # Optional at import time; textual project editing remains available.
    import streamlit.components.v1 as components

    _BUILD = Path(__file__).resolve().parent / "frontend" / "build"
    if (_BUILD / "index.html").is_file():
        _COMPONENT = components.declare_component("ankieterm_project_graph", path=str(_BUILD))
    else:
        _COMPONENT_ERROR = f"Missing graph frontend: {_BUILD / 'index.html'}"
except Exception as exc:  # pragma: no cover - minimal environment
    _COMPONENT_ERROR = f"Graph component unavailable: {exc}"


def available() -> bool:
    return _COMPONENT is not None


def diagnostic() -> str:
    return _COMPONENT_ERROR or "Graph component is available."


def project_graph(
    *,
    project_id: str,
    graph_revision: int,
    selection_epoch: int,
    view_revision: int,
    mode: str,
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    selected_node_id: str | None = None,
    selected_edge_id: str | None = None,
    viewport: dict[str, float] | None = None,
    labels: dict[str, str] | None = None,
    editable: bool = True,
    height: int = 660,
    key: str | None = None,
) -> dict[str, Any] | None:
    if _COMPONENT is None:
        return None
    return _COMPONENT(
        project_id=project_id,
        graph_revision=int(graph_revision),
        selection_epoch=int(selection_epoch),
        view_revision=int(view_revision),
        mode=str(mode),
        nodes=nodes,
        edges=edges,
        selected_node_id=selected_node_id,
        selected_edge_id=selected_edge_id,
        viewport=viewport or {"x": 0.0, "y": 0.0, "zoom": 1.0},
        labels=labels or {},
        editable=bool(editable),
        height=max(360, int(height)),
        key=key,
        default=None,
    )


__all__ = ["available", "diagnostic", "project_graph"]
