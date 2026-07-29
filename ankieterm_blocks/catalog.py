"""Declarative catalog loader for reusable block definitions and ProjectGraph examples.

Built-in and user-provided examples live in JSON/YAML files.  Python contains
only loading, validation and idempotent installation logic; no example graph or
block definition is constructed in code.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .graph import GraphExporter, GraphValidator
from .models import BlockDefinition, ProjectGraph, safe_slug
from .storage import LibraryRepository, ProjectRepository

_SUPPORTED_SUFFIXES = {".json", ".yaml", ".yml"}
_DEFAULT_RELATIVE_ROOT = Path("examples") / "block_platform" / "catalog"


class CatalogError(RuntimeError):
    """Raised when a catalog file is unsafe, malformed or internally invalid."""


@dataclass(frozen=True)
class DeclarativeCatalog:
    root: Path
    catalog_id: str
    name: str
    description: str
    schema_version: int
    definitions: tuple[BlockDefinition, ...]
    projects: tuple[ProjectGraph, ...]
    project_aliases: dict[str, str]
    source_files: tuple[Path, ...]
    fingerprint: str


def default_catalog_root(app_root: str | Path | None = None) -> Path:
    """Return the application catalog, falling back to the packaged catalog.

    Tests and embedders often use a temporary runtime root containing only
    state and sample data.  The catalog remains application code/data and is
    therefore read from the installed package when the runtime root does not
    contain an override.
    """

    package_base = Path(__file__).resolve().parent.parent
    base = Path(app_root or package_base).resolve()
    candidate = (base / _DEFAULT_RELATIVE_ROOT).resolve()
    if candidate.is_dir():
        return candidate
    return (package_base / _DEFAULT_RELATIVE_ROOT).resolve()


def _load_document(path: Path) -> Any:
    suffix = path.suffix.casefold()
    if suffix not in _SUPPORTED_SUFFIXES:
        raise CatalogError(f"Unsupported catalog file type: {path.name}")
    text = path.read_text(encoding="utf-8")
    if suffix == ".json":
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise CatalogError(f"Invalid JSON in {path}: {exc}") from exc
    try:
        import yaml  # type: ignore
    except Exception as exc:  # pragma: no cover - depends on optional PyYAML
        raise CatalogError(
            f"{path.name} requires PyYAML. Use JSON or install the optional dependency with 'pip install .[yaml]'."
        ) from exc
    try:
        return yaml.safe_load(text)
    except Exception as exc:
        raise CatalogError(f"Invalid YAML in {path}: {exc}") from exc


def _resolve_member(root: Path, relative: str) -> Path:
    raw = Path(str(relative or "").strip())
    if not str(raw):
        raise CatalogError("Catalog manifest contains an empty file reference.")
    if raw.is_absolute():
        raise CatalogError(f"Catalog file reference must be relative: {relative}")
    resolved = (root / raw).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise CatalogError(f"Catalog file escapes its root: {relative}") from exc
    if not resolved.is_file():
        raise CatalogError(f"Catalog file does not exist: {relative}")
    if resolved.suffix.casefold() not in _SUPPORTED_SUFFIXES:
        raise CatalogError(f"Unsupported catalog file type: {relative}")
    return resolved


def _expand_tokens(value: Any, *, app_root: Path, catalog_root: Path) -> Any:
    if isinstance(value, str):
        return value.replace("${APP_ROOT}", str(app_root)).replace("${CATALOG_ROOT}", str(catalog_root))
    if isinstance(value, list):
        return [_expand_tokens(item, app_root=app_root, catalog_root=catalog_root) for item in value]
    if isinstance(value, tuple):
        return tuple(_expand_tokens(item, app_root=app_root, catalog_root=catalog_root) for item in value)
    if isinstance(value, Mapping):
        return {
            str(key): _expand_tokens(item, app_root=app_root, catalog_root=catalog_root)
            for key, item in value.items()
        }
    return value


def _catalog_fingerprint(files: Sequence[Path], root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(files, key=lambda item: item.relative_to(root).as_posix()):
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _file_list(manifest: Mapping[str, Any], key: str, root: Path, fallback_dir: str) -> list[Path]:
    declared = manifest.get(key)
    if declared is None:
        directory = root / fallback_dir
        return sorted(
            path.resolve()
            for path in directory.iterdir()
            if path.is_file() and path.suffix.casefold() in _SUPPORTED_SUFFIXES
        ) if directory.is_dir() else []
    if not isinstance(declared, list):
        raise CatalogError(f"Catalog manifest field '{key}' must be a list.")
    return [_resolve_member(root, str(item)) for item in declared]


def load_catalog(
    catalog_root: str | Path | None = None,
    *,
    app_root: str | Path | None = None,
) -> DeclarativeCatalog:
    app = Path(app_root or Path(__file__).resolve().parent.parent).resolve()
    root = Path(catalog_root or default_catalog_root(app)).resolve()
    if not root.is_dir():
        raise CatalogError(f"Catalog directory does not exist: {root}")

    manifest_path = next(
        (root / name for name in ("catalog.json", "catalog.yaml", "catalog.yml") if (root / name).is_file()),
        None,
    )
    if manifest_path is None:
        raise CatalogError(f"Catalog manifest is missing in {root}")
    manifest_raw = _load_document(manifest_path)
    if not isinstance(manifest_raw, Mapping):
        raise CatalogError("Catalog manifest must be an object.")
    manifest = dict(manifest_raw)
    schema_version = int(manifest.get("schema_version") or 0)
    if schema_version != 1:
        raise CatalogError(f"Unsupported catalog schema_version: {schema_version}")

    definition_files = _file_list(manifest, "definition_files", root, "definitions")
    project_files = _file_list(manifest, "project_files", root, "projects")
    if not definition_files:
        raise CatalogError("Catalog contains no block definitions.")
    if not project_files:
        raise CatalogError("Catalog contains no projects.")

    definitions: list[BlockDefinition] = []
    for path in definition_files:
        raw = _load_document(path)
        if not isinstance(raw, Mapping) or raw.get("kind") != "block_definition":
            raise CatalogError(f"{path.name} is not a block_definition document.")
        if int(raw.get("schema_version") or 0) != schema_version:
            raise CatalogError(f"Schema version mismatch in {path.name}.")
        payload = _expand_tokens(raw.get("definition"), app_root=app, catalog_root=root)
        try:
            definition = BlockDefinition.model_validate(payload)
        except Exception as exc:
            raise CatalogError(f"Invalid block definition in {path.name}: {exc}") from exc
        definition.metadata = {
            **dict(definition.metadata or {}),
            "catalog_id": str(manifest.get("catalog_id") or "catalog"),
            "catalog_file": path.relative_to(root).as_posix(),
            "catalog_schema_version": schema_version,
        }
        definitions.append(definition)

    projects: list[ProjectGraph] = []
    for path in project_files:
        raw = _load_document(path)
        if not isinstance(raw, Mapping) or raw.get("kind") != "project_graph":
            raise CatalogError(f"{path.name} is not a project_graph document.")
        if int(raw.get("schema_version") or 0) != schema_version:
            raise CatalogError(f"Schema version mismatch in {path.name}.")
        payload = _expand_tokens(raw.get("project"), app_root=app, catalog_root=root)
        try:
            project = ProjectGraph.model_validate(payload)
        except Exception as exc:
            raise CatalogError(f"Invalid project graph in {path.name}: {exc}") from exc
        project.metadata = {
            **dict(project.metadata or {}),
            "catalog_id": str(manifest.get("catalog_id") or "catalog"),
            "catalog_file": path.relative_to(root).as_posix(),
            "catalog_schema_version": schema_version,
        }
        projects.append(project)

    definition_ids = [item.definition_id for item in definitions]
    project_ids = [item.project_id for item in projects]
    if len(definition_ids) != len(set(definition_ids)):
        raise CatalogError("Catalog contains duplicate definition_id values.")
    if len(project_ids) != len(set(project_ids)):
        raise CatalogError("Catalog contains duplicate project_id values.")
    available_definitions = set(definition_ids)
    for project in projects:
        missing = sorted(
            {
                instance.definition_id
                for instance in project.instances.values()
                if instance.definition_id not in available_definitions
            }
        )
        if missing:
            raise CatalogError(
                f"Project {project.project_id} references definitions absent from the catalog: {', '.join(missing)}"
            )

    aliases_raw = manifest.get("project_aliases") or {}
    if not isinstance(aliases_raw, Mapping):
        raise CatalogError("project_aliases must be an object.")
    aliases = {str(key): str(value) for key, value in aliases_raw.items()}
    missing_aliases = sorted(value for value in aliases.values() if value not in set(project_ids))
    if missing_aliases:
        raise CatalogError(f"Project aliases reference missing projects: {', '.join(missing_aliases)}")

    source_files = (manifest_path.resolve(), *definition_files, *project_files)
    return DeclarativeCatalog(
        root=root,
        catalog_id=str(manifest.get("catalog_id") or safe_slug(root.name, fallback="catalog")),
        name=str(manifest.get("name") or root.name),
        description=str(manifest.get("description") or ""),
        schema_version=schema_version,
        definitions=tuple(definitions),
        projects=tuple(projects),
        project_aliases=aliases,
        source_files=tuple(source_files),
        fingerprint=_catalog_fingerprint(source_files, root),
    )


def install_catalog(
    library: LibraryRepository,
    projects: ProjectRepository,
    *,
    catalog_root: str | Path | None = None,
    include_definitions: bool = True,
    include_projects: bool = True,
) -> dict[str, Any]:
    """Validate and install one catalog idempotently under one bootstrap lock."""

    requested_root = Path(catalog_root).resolve() if catalog_root is not None else (
        library.paths.base / _DEFAULT_RELATIVE_ROOT
    ).resolve()
    if not requested_root.is_dir() and catalog_root is None:
        requested_root = default_catalog_root()
    catalog = load_catalog(requested_root, app_root=library.paths.base)
    lock_path = library.paths.library / f".catalog-bootstrap-{safe_slug(catalog.catalog_id)}"
    installed_definitions: list[str] = []
    installed_projects: list[str] = []
    skipped_definitions: list[str] = []
    skipped_projects: list[str] = []

    with library.store.lock(lock_path):
        for source in catalog.definitions if include_definitions else ():
            if library.get(source.definition_id) or library.get_draft(source.definition_id):
                skipped_definitions.append(source.definition_id)
                continue
            definition = source.model_copy(deep=True)
            try:
                library.create(definition)
            except FileExistsError:
                if library.get(definition.definition_id) or library.get_draft(definition.definition_id):
                    skipped_definitions.append(definition.definition_id)
                    continue
                raise
            library.publish(
                definition.definition_id,
                change_note=f"Installed from declarative catalog {catalog.catalog_id}",
            )
            installed_definitions.append(definition.definition_id)

        validator = GraphValidator(library, projects)
        exporter = GraphExporter(library)
        for source in catalog.projects if include_projects else ():
            if projects.get(source.project_id):
                skipped_projects.append(source.project_id)
                continue
            project = source.model_copy(deep=True)
            result = validator.validate(project, require_inputs=True)
            if result.errors:
                details = "; ".join(issue.message for issue in result.errors)
                raise CatalogError(f"Project {project.project_id} is invalid: {details}")
            try:
                projects.create(project)
            except FileExistsError:
                if projects.get(project.project_id):
                    skipped_projects.append(project.project_id)
                    continue
                raise
            view = exporter.auto_layout(project)
            view.graph_revision = project.graph_revision
            projects.save_view(view)
            installed_projects.append(project.project_id)

    return {
        "catalog_id": catalog.catalog_id,
        "catalog_name": catalog.name,
        "catalog_root": str(catalog.root),
        "catalog_fingerprint": catalog.fingerprint,
        "definitions": installed_definitions,
        "projects": installed_projects,
        "skipped_definitions": skipped_definitions,
        "skipped_projects": skipped_projects,
        "project_aliases": dict(catalog.project_aliases),
    }


__all__ = [
    "CatalogError",
    "DeclarativeCatalog",
    "default_catalog_root",
    "install_catalog",
    "load_catalog",
]
