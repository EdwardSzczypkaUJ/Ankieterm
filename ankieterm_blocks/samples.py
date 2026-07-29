"""Compatibility-free entry point for declarative built-in examples.

The example block definitions and ProjectGraph documents are stored under
``examples/block_platform/catalog``.  This module deliberately contains no
hard-coded example graph or block configuration.
"""

from __future__ import annotations

from pathlib import Path
from threading import Lock
from typing import Any

from .catalog import install_catalog, load_catalog
from .storage import LibraryRepository, ProjectRepository


def _catalog_for(library: LibraryRepository | None = None):
    app_root = library.paths.base if library is not None else Path(__file__).resolve().parent.parent
    return load_catalog(app_root=app_root)


SAMPLE_PROJECT_IDS = dict(_catalog_for().project_aliases)

_BOOTSTRAP_LOCK = Lock()
_BOOTSTRAPPED_HOMES: set[str] = set()


def install_sample_definitions(library: LibraryRepository) -> list[str]:
    projects = ProjectRepository(library.paths)
    return list(install_catalog(library, projects, include_projects=False)["definitions"])


def install_sample_projects(library: LibraryRepository, projects: ProjectRepository) -> list[str]:
    return list(install_catalog(library, projects, include_definitions=False)["projects"])


def install_samples(library: LibraryRepository, projects: ProjectRepository) -> dict[str, list[str]]:
    result = install_catalog(library, projects)
    # Keep the stable bootstrap contract used throughout the application.
    # Detailed catalog provenance is attached to definitions/projects and can
    # be obtained through ``load_catalog`` when needed.
    return {
        "definitions": list(result["definitions"]),
        "projects": list(result["projects"]),
    }


def ensure_samples_installed(
    library: LibraryRepository,
    projects: ProjectRepository,
) -> dict[str, list[str]]:
    """Install the built-in declarative catalog once per application home.

    Streamlit reconstructs panels on every rerun. Calling the full idempotent
    catalog installer from every panel constructor repeatedly scans and locks
    hundreds of files and was a major source of delayed menu reactions.  Tests
    and explicit bootstrap commands still call :func:`install_samples` directly;
    interactive panels use this process-safe fast path.
    """

    key = str(library.paths.base.resolve())
    with _BOOTSTRAP_LOCK:
        # The process cache is only a speed hint.  Verify two tiny sentinel
        # files before returning so a reset/deleted runtime directory in the
        # same Python process is repaired instead of leaving an empty menu.
        definition_id = "def_data_source_csv"
        definition_sentinel = library.definition_dir(definition_id) / "index.json"
        project_sentinel = projects.project_path(SAMPLE_PROJECT_IDS.get("ankieter", "project_ankieter_full"))
        if key in _BOOTSTRAPPED_HOMES:
            if not definition_sentinel.is_file():
                library.rebuild_index(definition_id)
            if definition_sentinel.is_file() and project_sentinel.is_file():
                return {"definitions": [], "projects": []}
        result = install_samples(library, projects)
        _BOOTSTRAPPED_HOMES.add(key)
        return result


__all__ = [
    "SAMPLE_PROJECT_IDS",
    "ensure_samples_installed",
    "install_sample_definitions",
    "install_sample_projects",
    "install_samples",
]
