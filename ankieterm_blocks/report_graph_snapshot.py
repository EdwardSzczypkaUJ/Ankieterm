"""Render the exact staged ProjectGraph frontend as a static report image.

The graphical editor and the report use the same canonical ``ProjectGraph`` and
``GraphViewState``.  This module additionally reuses the *same compiled frontend*
that is displayed inside Streamlit, so the report no longer substitutes a
visually different backend-only diagram.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class GraphSnapshotResult:
    status: str
    renderer: str
    path: str | None = None
    sha256: str | None = None
    size: int = 0
    width: int = 0
    height: int = 0
    node_count: int = 0
    edge_count: int = 0
    source_width: int = 0
    source_height: int = 0
    crop_margin: int = 0
    cropped: bool = False
    error: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _valid_png(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size < 1024:
        return False
    try:
        with path.open("rb") as handle:
            return handle.read(8) == b"\x89PNG\r\n\x1a\n"
    except OSError:
        return False


def _unique_paths(values: Iterable[str | Path]) -> list[Path]:
    result: list[Path] = []
    seen: set[str] = set()
    for value in values:
        if not value:
            continue
        path = Path(value).expanduser()
        try:
            key = str(path.resolve()).casefold()
        except OSError:
            key = str(path).casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(path)
    return result


def _browser_candidates() -> list[Path]:
    environment = os.environ
    candidates: list[str | Path] = []
    explicit = environment.get("ANKIETERM_CHROMIUM_BINARY")
    if explicit:
        candidates.append(explicit)

    for command in (
        "google-chrome",
        "google-chrome-stable",
        "chrome",
        "chromium",
        "chromium-browser",
        "msedge",
        "microsoft-edge",
    ):
        resolved = shutil.which(command)
        if resolved:
            candidates.append(resolved)

    if os.name == "nt":
        roots = (
            environment.get("PROGRAMFILES"),
            environment.get("PROGRAMFILES(X86)"),
            environment.get("LOCALAPPDATA"),
        )
        relatives = (
            Path("Google/Chrome/Application/chrome.exe"),
            Path("Chromium/Application/chromium.exe"),
            Path("Chromium/Application/chrome.exe"),
            Path("Microsoft/Edge/Application/msedge.exe"),
        )
        for root in roots:
            if not root:
                continue
            for relative in relatives:
                candidates.append(Path(root) / relative)

    return [path for path in _unique_paths(candidates) if path.is_file()]


def _playwright_launchers(playwright: Any) -> list[tuple[str, Callable[[], Any]]]:
    launchers: list[tuple[str, Callable[[], Any]]] = [
        ("bundled-chromium", lambda: playwright.chromium.launch(headless=True))
    ]
    for channel in ("chrome", "msedge"):
        launchers.append(
            (
                f"channel-{channel}",
                lambda channel=channel: playwright.chromium.launch(
                    channel=channel,
                    headless=True,
                ),
            )
        )
    for executable in _browser_candidates():
        args: list[str] = []
        if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() == 0:
            args.append("--no-sandbox")
        launchers.append(
            (
                f"executable-{executable.name}",
                lambda executable=executable, args=args: playwright.chromium.launch(
                    executable_path=str(executable),
                    headless=True,
                    args=args,
                ),
            )
        )
    return launchers


def _discover_app_root(project_dir: Path) -> Path | None:
    candidates = [project_dir, *project_dir.parents]
    for candidate in candidates:
        if (candidate / "BlockLibrary").is_dir() and (
            candidate / "Projects_Graph"
        ).is_dir():
            return candidate
    return None


def _minimal_projection(
    project: Any,
    view: Any,
    execution: Any | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    positions = dict(getattr(view, "nodes", {}) or {})
    nodes: list[dict[str, Any]] = []
    for instance_id, instance in dict(getattr(project, "instances", {}) or {}).items():
        position = positions.get(instance_id)
        step = None
        steps = getattr(execution, "steps", {}) if execution is not None else {}
        if isinstance(steps, dict):
            step = steps.get(instance_id)
        status = getattr(step, "status", None) or getattr(instance, "status", "PENDING")
        message = getattr(step, "error", "") or getattr(step, "message", "") if step else ""
        nodes.append(
            {
                "id": instance_id,
                "kind": "instance",
                "x": float(getattr(position, "x", 0.0)),
                "y": float(getattr(position, "y", 0.0)),
                "name": str(getattr(instance, "name", instance_id)),
                "definition_id": str(getattr(instance, "definition_id", "")),
                "definition_name": str(getattr(instance, "definition_id", "")),
                "type": "block",
                "category": "block",
                "version": getattr(instance, "definition_version", None)
                or getattr(instance, "resolved_version", None),
                "version_mode": str(getattr(instance, "version_mode", "PINNED")),
                "status": str(status),
                "input_count": 0,
                "output_count": 0,
                "input_port_count": 0,
                "connected_input_port_count": 0,
                "output_port_count": 0,
                "materialized_output_count": 0,
                "outgoing_connection_count": 0,
                "consumer_count": 0,
                "definition_usage_count": 0,
                "cross_project_consumer_project_count": 0,
                "local_override": bool(getattr(instance, "local_overrides", {})),
                "public_output": bool(
                    getattr(instance, "public_output_ports", set())
                ),
                "ai_mode_label": "",
                "message": str(message or "")[:180],
                "progress": getattr(step, "progress", None) if step else None,
                "inputs": [],
                "outputs": [],
            }
        )

    edges: list[dict[str, Any]] = []
    for connection in list(getattr(project, "connections", []) or []):
        source_project_id = getattr(connection, "source_project_id", None)
        if source_project_id:
            continue
        source_port = str(getattr(connection, "source_port", ""))
        target_port = str(getattr(connection, "target_port", ""))
        version_mode = str(getattr(connection, "version_mode", "LATEST"))
        edges.append(
            {
                "id": str(getattr(connection, "connection_id", "")),
                "source": str(getattr(connection, "source_instance_id", "")),
                "target": str(getattr(connection, "target_instance_id", "")),
                "source_port": source_port,
                "target_port": target_port,
                "type": "artifact",
                "label": f"{source_port} → {target_port} · {version_mode}",
                "version_mode": version_mode,
                "status": str(getattr(connection, "status", "PENDING")),
                "stale": str(getattr(connection, "status", "")) == "STALE",
                "external": False,
            }
        )
    return nodes, edges


def _build_projection(
    *,
    project_dir: Path,
    project: Any,
    view: Any,
    execution: Any | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    app_root = _discover_app_root(project_dir)
    if app_root is None:
        nodes, edges = _minimal_projection(project, view, execution)
        return nodes, edges, "minimal_fallback"

    try:
        from .storage import (
            ArtifactRepository,
            LibraryRepository,
            PlatformPaths,
            ProjectRepository,
        )
        from .ui_projection import GraphProjectionBuilder

        paths = PlatformPaths(app_root)
        library = LibraryRepository(paths)
        projects = ProjectRepository(paths)
        artifacts = ArtifactRepository(projects)
        projection = GraphProjectionBuilder(library, projects, artifacts)
        nodes, edges = projection.build(project, view, execution)
        return nodes, edges, "graph_projection_builder"
    except Exception:
        nodes, edges = _minimal_projection(project, view, execution)
        return nodes, edges, "minimal_fallback"


def render_graph_component_payload(
    *,
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    output_path: str | Path,
    project_id: str = "report",
    graph_revision: int = 0,
    view_revision: int = 0,
    mode: str = "EXECUTION",
    labels: dict[str, str] | None = None,
    width: int = 1600,
    height: int = 980,
    timeout_seconds: int = 90,
) -> GraphSnapshotResult:
    output = Path(output_path).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.unlink(missing_ok=True)

    frontend = (
        Path(__file__).resolve().parent
        / "graph_component"
        / "frontend"
        / "build"
        / "index.html"
    )
    if not frontend.is_file():
        return GraphSnapshotResult(
            status="FAILED",
            renderer="none",
            node_count=len(nodes),
            edge_count=len(edges),
            error=f"Missing staged ProjectGraph frontend: {frontend}",
        )

    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        return GraphSnapshotResult(
            status="FAILED",
            renderer="playwright",
            node_count=len(nodes),
            edge_count=len(edges),
            error=f"Playwright is unavailable: {exc}",
        )

    payload = {
        "project_id": project_id,
        "graph_revision": int(graph_revision),
        "selection_epoch": 0,
        "view_revision": int(view_revision),
        "mode": str(mode),
        "nodes": nodes,
        "edges": edges,
        "selected_node_id": None,
        "selected_edge_id": None,
        "viewport": {"x": 0.0, "y": 0.0, "zoom": 1.0},
        "labels": labels or {},
        "editable": False,
        "height": int(height),
    }
    errors: list[str] = []
    html = frontend.read_text(encoding="utf-8", errors="replace")

    try:
        with sync_playwright() as playwright:
            for renderer, launch in _playwright_launchers(playwright):
                browser = None
                try:
                    browser = launch()
                    page = browser.new_page(
                        viewport={"width": int(width), "height": int(height)},
                        color_scheme="light",
                        device_scale_factor=1,
                    )
                    page.set_default_timeout(timeout_seconds * 1000)
                    page.set_content(
                        html,
                        wait_until="load",
                        timeout=timeout_seconds * 1000,
                    )
                    page.evaluate(
                        """
                        (args) => window.dispatchEvent(
                          new MessageEvent('message', {
                            data: {type: 'streamlit:render', args}
                          })
                        )
                        """,
                        payload,
                    )
                    page.wait_for_function(
                        "(count) => document.querySelectorAll('#world .node').length === count",
                        arg=len(nodes),
                    )
                    page.locator("#fit").click()
                    page.wait_for_timeout(700)
                    page.add_style_tag(
                        content="""
                        .stage { cursor: default !important; }
                        .node { cursor: default !important; }
                        .drag-handle { display: none !important; }
                        #minimap { display: none !important; }
                        """
                    )
                    stage = page.locator(".stage")
                    world = page.locator("#world")
                    stage_box = stage.bounding_box()
                    world_box = world.bounding_box()
                    crop_margin = 28
                    clip = None
                    if stage_box and world_box:
                        stage_left = float(stage_box.get("x") or 0.0)
                        stage_top = float(stage_box.get("y") or 0.0)
                        stage_right = stage_left + float(stage_box.get("width") or 0.0)
                        stage_bottom = stage_top + float(stage_box.get("height") or 0.0)
                        content_left = float(world_box.get("x") or 0.0)
                        content_top = float(world_box.get("y") or 0.0)
                        content_right = content_left + float(world_box.get("width") or 0.0)
                        content_bottom = content_top + float(world_box.get("height") or 0.0)
                        clip_left = max(stage_left, content_left - crop_margin)
                        clip_top = max(stage_top, content_top - crop_margin)
                        clip_right = min(stage_right, content_right + crop_margin)
                        clip_bottom = min(stage_bottom, content_bottom + crop_margin)
                        clip_width = max(1.0, clip_right - clip_left)
                        clip_height = max(1.0, clip_bottom - clip_top)
                        if clip_width > 1.0 and clip_height > 1.0:
                            clip = {
                                "x": clip_left,
                                "y": clip_top,
                                "width": clip_width,
                                "height": clip_height,
                            }
                    temporary = output.with_suffix(output.suffix + ".tmp.png")
                    temporary.unlink(missing_ok=True)
                    if clip is not None:
                        page.screenshot(
                            path=str(temporary),
                            type="png",
                            clip=clip,
                            animations="disabled",
                        )
                    else:
                        stage.screenshot(
                            path=str(temporary),
                            type="png",
                            animations="disabled",
                        )
                    if not _valid_png(temporary):
                        raise RuntimeError("The graph frontend did not produce a valid PNG.")
                    temporary.replace(output)
                    output_width = int(
                        (clip or stage_box or {}).get("width") or width
                    )
                    output_height = int(
                        (clip or stage_box or {}).get("height") or height
                    )
                    return GraphSnapshotResult(
                        status="READY",
                        renderer=(
                            f"playwright:{renderer}:project-graph-frontend"
                            + (":content-crop" if clip is not None else ":stage-fallback")
                        ),
                        path=str(output),
                        sha256=_sha256(output),
                        size=output.stat().st_size,
                        width=output_width,
                        height=output_height,
                        node_count=len(nodes),
                        edge_count=len(edges),
                        source_width=int((stage_box or {}).get("width") or width),
                        source_height=int((stage_box or {}).get("height") or height),
                        crop_margin=crop_margin if clip is not None else 0,
                        cropped=clip is not None,
                    )
                except Exception as exc:
                    errors.append(f"{renderer}: {exc.__class__.__name__}: {exc}")
                finally:
                    if browser is not None:
                        try:
                            browser.close()
                        except Exception:
                            pass
    except Exception as exc:
        errors.append(f"Playwright startup: {exc.__class__.__name__}: {exc}")

    output.unlink(missing_ok=True)
    return GraphSnapshotResult(
        status="FAILED",
        renderer="playwright",
        node_count=len(nodes),
        edge_count=len(edges),
        error="\n".join(errors)[-12000:],
    )


def render_project_graph_snapshot(
    *,
    project_dir: str | Path,
    project: Any,
    execution: Any | None,
    view: Any,
    output_path: str | Path,
    language: str = "pl",
) -> GraphSnapshotResult:
    project_path = Path(project_dir).resolve()
    nodes, edges, projection_source = _build_projection(
        project_dir=project_path,
        project=project,
        view=view,
        execution=execution,
    )
    english = str(language).casefold().startswith("en")
    labels = {
        "inputs": "inputs" if english else "wejścia",
        "outputs": "outputs" if english else "wyjścia",
        "artifacts": "artifacts" if english else "artefakty",
        "connections": "connections" if english else "połączenia",
        "definition_usages": (
            "definition usages" if english else "użycia definicji"
        ),
        "external_projects": (
            "external projects" if english else "projekty zewnętrzne"
        ),
        "read_only_hint": (
            "Read-only report snapshot"
            if english
            else "Migawka grafu do raportu — tylko odczyt"
        ),
        "drag": "DRAG",
    }
    result = render_graph_component_payload(
        nodes=nodes,
        edges=edges,
        output_path=output_path,
        project_id=str(getattr(project, "project_id", "report")),
        graph_revision=int(getattr(project, "graph_revision", 0) or 0),
        view_revision=int(getattr(view, "view_revision", 0) or 0),
        mode="EXECUTION" if execution is not None else "DESIGN",
        labels=labels,
    )
    if result.status == "READY":
        result.renderer = f"{result.renderer}:{projection_source}"
    elif result.error:
        result.error = f"projection={projection_source}\n{result.error}"
    return result


__all__ = [
    "GraphSnapshotResult",
    "render_graph_component_payload",
    "render_project_graph_snapshot",
]
