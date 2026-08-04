from __future__ import annotations

import importlib
import json
import sys
import types
from copy import deepcopy
from pathlib import Path

from ankieterm_blocks.project_management import ProjectManager
from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)

ROOT = Path(__file__).resolve().parents[1]


def _isolated_paths(tmp_path: Path) -> PlatformPaths:
    paths = PlatformPaths(tmp_path)
    paths.base = ROOT
    paths.library = tmp_path / "BlockLibrary"
    paths.projects = tmp_path / "Projects_Graph"
    paths.library.mkdir(parents=True, exist_ok=True)
    paths.projects.mkdir(parents=True, exist_ok=True)
    return paths


def _menu_module(monkeypatch, paths: PlatformPaths):
    fake_streamlit = types.ModuleType("streamlit")
    fake_streamlit.session_state = {}
    fake_sac = types.ModuleType("streamlit_antd_components")
    fake_sac.MenuItem = lambda *args, **kwargs: (args, kwargs)
    fake_sac.menu = lambda *args, **kwargs: 0
    monkeypatch.setitem(sys.modules, "streamlit", fake_streamlit)
    monkeypatch.setitem(sys.modules, "streamlit_antd_components", fake_sac)

    import ankieterm_blocks.storage as storage_module

    monkeypatch.setattr(storage_module, "PlatformPaths", lambda: paths)
    sys.modules.pop("core.sac_menu", None)
    return importlib.import_module("core.sac_menu")


def _projects_menu() -> list[dict]:
    layout = json.loads((ROOT / "config" / "layouts" / "admin.json").read_text(encoding="utf-8"))
    top = next(item for item in layout["menu"] if item.get("key") == "projects")
    return [deepcopy(top)]


def test_actual_projects_are_sidebar_items_and_body_has_no_project_catalog(tmp_path: Path, monkeypatch) -> None:
    paths = _isolated_paths(tmp_path)
    menu_module = _menu_module(monkeypatch, paths)
    menu_cfg = _projects_menu()

    menu = menu_module.SacMenu(open_all=False)
    menu._augment_projects(menu_cfg)

    projects = ProjectRepository(paths)
    stored = projects.list_projects(include_archived=True)
    assert len(stored) == len(set(SAMPLE_PROJECT_IDS.values()))

    top = menu_cfg[0]
    assert f"· {len(stored)}" in top["label"]
    assert [item["key"] for item in top["children"]] == [
        "projects.existing",
        "projects.create",
        "projects.import",
        "projects.map",
    ]

    existing, create, project_import, project_map = top["children"]
    assert len(existing["children"]) == len(stored)
    assert project_map["key"] == "projects.map"

    expected_ids = {project.project_id for project in stored}
    actual_ids = {
        child["key"].removeprefix("projects.project.")
        for child in existing["children"]
    }
    assert actual_ids == expected_ids
    expected_views = ["overview", "publication", "graph", "forms", "run", "published_forms", "results", "lineage", "map"]
    for child in existing["children"]:
        project_id = child["key"].removeprefix("projects.project.")
        assert "panel" not in child
        assert [item["key"] for item in child["children"]] == [
            f"projects.project.{project_id}.{view}" for view in expected_views
        ]
        for view, action in zip(expected_views, child["children"], strict=True):
            args = action["panel"]["args"]
            assert args["route_mode"] == "project"
            assert args["workspace_view"] == view
            assert args["selected_project_id"] == project_id
            assert action["panel"]["class"] == "ui.panels.project_workspace_panel.ProjectWorkspacePanel"
            assert action["panel"]["id"] == f"projects.project.{project_id}.{view}.body"

    assert create["panel"]["args"]["route_mode"] == "create"
    assert "selected_project_id" not in create["panel"]["args"]
    assert project_import["panel"]["args"]["route_mode"] == "import"
    assert "selected_project_id" not in project_import["panel"]["args"]

    workspace_source = (ROOT / "ui" / "panels" / "project_workspace_panel.py").read_text(encoding="utf-8")
    assert "def _render_catalog" not in workspace_source
    assert "catalog_col" not in workspace_source
    assert "st.columns([1.05, 2.35]" not in workspace_source
    assert 'workspace_view: str | None = None' in workspace_source
    assert 'Choose another project function from the expanded project in the left menu.' in workspace_source
    assert 'st.radio(\n            _tr("Project workspace view")' not in workspace_source


def test_sidebar_project_branch_refreshes_after_project_creation_without_duplicate_counts(
    tmp_path: Path,
    monkeypatch,
) -> None:
    paths = _isolated_paths(tmp_path)
    menu_module = _menu_module(monkeypatch, paths)
    menu_cfg = _projects_menu()
    menu = menu_module.SacMenu(open_all=False)
    menu._augment_projects(menu_cfg)

    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    manager = ProjectManager(
        library,
        projects,
        ArtifactRepository(projects),
        ExecutionRepository(projects),
    )
    created = manager.create_blank(name="Mój projekt roboczy")

    menu._augment_projects(menu_cfg)
    top = menu_cfg[0]
    stored = projects.list_projects(include_archived=True)
    expected_count = len(set(SAMPLE_PROJECT_IDS.values())) + 1
    assert len(stored) == expected_count
    assert top["label"].count(f"· {expected_count}") == 1
    existing = top["children"][0]
    assert len(existing["children"]) == expected_count
    assert any(
        child["key"] == f"projects.project.{created.project_id}"
        and "Mój projekt roboczy" in child["label"]
        and all(
            action["panel"]["args"]["selected_project_id"] == created.project_id
            for action in child["children"]
        )
        for child in existing["children"]
    )
    assert len({child["key"] for child in existing["children"]}) == expected_count
