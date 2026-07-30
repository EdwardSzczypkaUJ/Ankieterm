"""State-safe persistent repositories for definitions, projects and artifacts."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import tempfile
import threading
import time
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .models import (
    Artifact,
    BlockDefinition,
    DefinitionStatus,
    GraphViewState,
    NodeViewState,
    ProjectExecution,
    ProjectGraph,
    ProjectRelease,
    RuntimeStatus,
    safe_slug,
    utc_now,
)

try:  # Full installations use cross-process locks; minimal mode keeps working.
    from filelock import FileLock
except Exception:  # pragma: no cover - exercised only in minimal installations
    FileLock = None  # type: ignore[assignment]


_PROCESS_LOCKS: dict[str, threading.RLock] = {}
_PROCESS_LOCKS_GUARD = threading.RLock()


def _process_lock(path: Path) -> threading.RLock:
    key = str(path.resolve())
    with _PROCESS_LOCKS_GUARD:
        return _PROCESS_LOCKS.setdefault(key, threading.RLock())


class AtomicJsonStore:
    """Atomic JSON reads/writes with an optional cross-process file lock."""

    @contextmanager
    def lock(self, path: str | Path) -> Iterator[None]:
        target = Path(path).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        local = _process_lock(target)
        with local:
            if FileLock is None:
                yield
            else:
                with FileLock(str(target) + ".lock", timeout=30):
                    yield

    def read(self, path: str | Path, default: Any = None) -> Any:
        target = Path(path)
        if not target.is_file():
            return default
        try:
            return json.loads(target.read_text(encoding="utf-8"))
        except Exception:
            return default

    def _write_unlocked(self, target: Path, payload: Any, *, durable: bool = True) -> Path:
        """Atomically replace one JSON document.

        ``durable=True`` performs an ``fsync`` before the final replace and is
        used for business state, published revisions and completed execution
        checkpoints.  Rapid runtime progress updates use ``durable=False``: the
        temporary file is still atomically replaced, but Windows is not forced
        to flush the whole volume for every percentage tick.  This distinction
        prevents multi-output blocks from appearing frozen while preserving a
        durable checkpoint at every meaningful state transition.
        """

        target = target.resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        encoded = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n"
        fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
        temp = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(encoded)
                handle.flush()
                if durable:
                    os.fsync(handle.fileno())
            # On Windows an antivirus scanner, Explorer preview or another
            # short-lived reader may hold the destination just long enough for
            # ``os.replace`` to raise ``PermissionError``.  Retrying the atomic
            # replace is safe because the temporary file is complete and the
            # destination has not been modified by this writer yet.
            delay = 0.04
            for attempt in range(7):
                try:
                    os.replace(temp, target)
                    break
                except PermissionError:
                    if attempt >= 6:
                        raise
                    time.sleep(delay)
                    delay = min(delay * 2.0, 0.64)
        finally:
            temp.unlink(missing_ok=True)
        return target

    def write(self, path: str | Path, payload: Any, *, durable: bool = True) -> Path:
        target = Path(path).resolve()
        with self.lock(target):
            return self._write_unlocked(target, payload, durable=durable)

    def update(self, path: str | Path, updater, *, durable: bool = True) -> Any:
        """Read, transform and atomically write one document under one lock."""

        target = Path(path).resolve()
        with self.lock(target):
            current = self.read(target, None)
            updated = updater(current)
            self._write_unlocked(target, updated, durable=durable)
            return updated


class PlatformPaths:
    def __init__(self, base_dir: str | Path | None = None) -> None:
        default_base = Path(__file__).resolve().parent.parent
        if base_dir is not None:
            # Explicit workspaces are authoritative. Stale process-wide
            # environment variables must not redirect their state.
            self.base = Path(base_dir).resolve()
            self.library = (self.base / "BlockLibrary").resolve()
            self.projects = (self.base / "Projects_Graph").resolve()
        else:
            self.base = Path(os.environ.get("ANKIETERM_HOME") or default_base).resolve()
            self.library = Path(
                os.environ.get("ANKIETERM_BLOCK_LIBRARY") or self.base / "BlockLibrary"
            ).resolve()
            self.projects = Path(
                os.environ.get("ANKIETERM_GRAPH_PROJECTS") or self.base / "Projects_Graph"
            ).resolve()
        self.initialization_errors: list[dict[str, str]] = []
        for label, path in (("BlockLibrary", self.library), ("Projects_Graph", self.projects)):
            try:
                path.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                # Merely constructing a read-only workspace must not crash the
                # complete Streamlit panel.  Keep the intended paths so reads
                # can still succeed, record the exact storage problem, and let
                # mutating actions report it when the user actually requests a
                # write.
                self.initialization_errors.append(
                    {
                        "operation": "initialise platform storage",
                        "path": str(path),
                        "label": label,
                        "error_type": exc.__class__.__name__,
                        "message": str(exc) or repr(exc),
                    }
                )

    def project_dir(self, project_id: str) -> Path:
        return self.projects / safe_slug(project_id, fallback="project")


class LibraryRepository:
    def __init__(self, paths: PlatformPaths | None = None, store: AtomicJsonStore | None = None) -> None:
        self.paths = paths or PlatformPaths()
        self.store = store or AtomicJsonStore()
        self.initialization_errors: list[dict[str, str]] = []
        definitions = self.paths.library / "definitions"
        try:
            definitions.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.initialization_errors.append(
                {
                    "operation": "initialise definition storage",
                    "path": str(definitions),
                    "error_type": exc.__class__.__name__,
                    "message": str(exc) or repr(exc),
                }
            )

    def definition_dir(self, definition_id: str) -> Path:
        return self.paths.library / "definitions" / safe_slug(definition_id, fallback="definition")

    def _index_path(self, definition_id: str) -> Path:
        return self.definition_dir(definition_id) / "index.json"

    def _version_path(self, definition_id: str, version: int) -> Path:
        return self.definition_dir(definition_id) / "versions" / f"v{int(version):04d}.json"

    def _draft_path(self, definition_id: str) -> Path:
        return self.definition_dir(definition_id) / "draft.json"

    def _versions(self, definition_id: str) -> list[int]:
        versions_dir = self.definition_dir(definition_id) / "versions"
        output: list[int] = []
        for path in versions_dir.glob("v*.json") if versions_dir.exists() else []:
            try:
                output.append(int(path.stem.lstrip("v")))
            except ValueError:
                continue
        return sorted(set(output))

    def create(self, definition: BlockDefinition) -> BlockDefinition:
        if self.definition_dir(definition.definition_id).exists():
            raise FileExistsError(f"Definition already exists: {definition.definition_id}")
        draft = definition.model_copy(deep=True)
        draft.status = DefinitionStatus.DRAFT
        draft.version = 1
        draft.created_at = utc_now()
        draft.modified_at = draft.created_at
        self.save_draft(draft, create=True)
        return draft

    def delete_definition(self, definition_id: str) -> bool:
        """Delete one definition directory.

        This low-level operation is intentionally narrow and is used only to
        roll back an automatically created definition when adding its first
        project instance fails before any project can reference it. Normal
        user-facing lifecycle operations remain archive/fork/version based.
        """

        target = self.definition_dir(definition_id)
        if not target.exists():
            return False
        shutil.rmtree(target)
        return True

    def save_draft(self, definition: BlockDefinition, *, create: bool = False) -> BlockDefinition:
        target_dir = self.definition_dir(definition.definition_id)
        if not create and not target_dir.exists():
            raise FileNotFoundError(f"Unknown definition: {definition.definition_id}")
        target_dir.mkdir(parents=True, exist_ok=True)
        draft = definition.model_copy(deep=True)
        draft.status = DefinitionStatus.DRAFT
        expected_version = (max(self._versions(draft.definition_id), default=0) + 1)
        draft.version = expected_version
        draft.modified_at = utc_now()
        draft = BlockDefinition.model_validate(draft.model_dump(mode="python"))
        self.store.write(self._draft_path(draft.definition_id), draft.model_dump(mode="json"))
        self._write_index(draft.definition_id)
        return draft

    def publish(self, definition_id: str, *, change_note: str = "") -> BlockDefinition:
        draft = self.get_draft(definition_id)
        if draft is None:
            raise FileNotFoundError(f"No draft for definition: {definition_id}")
        published = draft.model_copy(deep=True)
        published.status = DefinitionStatus.PUBLISHED
        published.change_note = str(change_note or draft.change_note)
        published.modified_at = utc_now()
        published = BlockDefinition.model_validate(published.model_dump(mode="python"))
        self.store.write(self._version_path(definition_id, published.version), published.model_dump(mode="json"))
        next_draft = published.model_copy(deep=True)
        next_draft.status = DefinitionStatus.DRAFT
        next_draft.parent_definition_id = published.definition_id
        next_draft.parent_version = published.version
        next_draft.version = published.version + 1
        next_draft.change_note = ""
        next_draft.modified_at = utc_now()
        next_draft = BlockDefinition.model_validate(next_draft.model_dump(mode="python"))
        self.store.write(self._draft_path(definition_id), next_draft.model_dump(mode="json"))
        self._write_index(definition_id)
        return published

    def archive(self, definition_id: str, version: int | None = None) -> BlockDefinition:
        definition = self.get(definition_id, version=version, prefer_draft=version is None)
        if definition is None:
            raise FileNotFoundError(definition_id)
        archived = definition.model_copy(deep=True)
        archived.status = DefinitionStatus.ARCHIVED
        archived.modified_at = utc_now()
        if version is None or definition.status == DefinitionStatus.DRAFT:
            self.store.write(self._draft_path(definition_id), archived.model_dump(mode="json"))
        else:
            self.store.write(self._version_path(definition_id, int(version)), archived.model_dump(mode="json"))
        self._write_index(definition_id)
        return archived

    def get_draft(self, definition_id: str) -> BlockDefinition | None:
        payload = self.store.read(self._draft_path(definition_id))
        try:
            return BlockDefinition.model_validate(payload) if isinstance(payload, dict) else None
        except Exception:
            return None

    def get(
        self,
        definition_id: str,
        *,
        version: int | None = None,
        prefer_draft: bool = False,
    ) -> BlockDefinition | None:
        if prefer_draft and version is None:
            draft = self.get_draft(definition_id)
            if draft is not None:
                return draft
        selected_version = int(version) if version else self.latest_published_version(definition_id)
        if selected_version:
            payload = self.store.read(self._version_path(definition_id, selected_version))
            try:
                return BlockDefinition.model_validate(payload) if isinstance(payload, dict) else None
            except Exception:
                return None
        return self.get_draft(definition_id) if version is None else None

    def latest_published_version(self, definition_id: str) -> int | None:
        versions = self._versions(definition_id)
        for version in reversed(versions):
            definition = self.get(definition_id, version=version)
            if definition and definition.status == DefinitionStatus.PUBLISHED:
                return version
        return None

    @staticmethod
    def _definition_business_payload(definition: BlockDefinition) -> dict[str, Any]:
        """Return version-independent content used to detect real draft changes."""

        payload = definition.model_dump(mode="json")
        for key in (
            "version",
            "status",
            "created_at",
            "modified_at",
            "parent_definition_id",
            "parent_version",
            "change_note",
            "latest_test",
        ):
            payload.pop(key, None)
        return payload

    def has_unpublished_changes(self, definition_id: str) -> bool:
        """Distinguish a real edited draft from the automatic post-publish draft."""

        draft = self.get_draft(definition_id)
        if draft is None:
            return False
        latest_version = self.latest_published_version(definition_id)
        if latest_version is None:
            return True
        published = self.get(definition_id, version=latest_version)
        if published is None:
            return True
        return self._definition_business_payload(draft) != self._definition_business_payload(published)

    def history(self, definition_id: str, *, include_draft: bool = True) -> list[BlockDefinition]:
        result = [
            definition
            for version in self._versions(definition_id)
            if (definition := self.get(definition_id, version=version)) is not None
        ]
        if include_draft and (draft := self.get_draft(definition_id)) is not None:
            result.append(draft)
        return result

    def list_definitions(
        self,
        *,
        category: str | None = None,
        include_archived: bool = False,
        include_drafts: bool = True,
    ) -> list[BlockDefinition]:
        result: list[BlockDefinition] = []
        root = self.paths.library / "definitions"
        for directory in sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.name.casefold()):
            definition: BlockDefinition | None = None
            if include_drafts:
                definition = self.get_draft(directory.name)
            definition = definition or self.get(directory.name)
            if definition is None:
                continue
            if category and definition.category != category:
                continue
            if not include_archived and definition.status == DefinitionStatus.ARCHIVED:
                continue
            result.append(definition)
        return sorted(result, key=lambda item: (item.category.casefold(), item.name.casefold(), item.definition_id))

    def duplicate(self, definition_id: str, *, name: str | None = None, author: str | None = None) -> BlockDefinition:
        source = self.get(definition_id, prefer_draft=True)
        if source is None:
            raise FileNotFoundError(definition_id)
        payload = source.model_dump(mode="json")
        payload.update(
            definition_id=f"definition_{hashlib.sha256(os.urandom(32)).hexdigest()[:12]}",
            name=name or f"{source.name} — copy",
            version=1,
            status=DefinitionStatus.DRAFT,
            parent_definition_id=source.definition_id,
            parent_version=source.version,
            author=author or source.author,
            created_at=utc_now(),
            modified_at=utc_now(),
            latest_test=None,
        )
        return self.create(BlockDefinition.model_validate(payload))

    def fork(self, definition_id: str, *, version: int | None = None, name: str | None = None) -> BlockDefinition:
        source = self.get(definition_id, version=version, prefer_draft=version is None)
        if source is None:
            raise FileNotFoundError(definition_id)
        return self.duplicate(definition_id, name=name or f"{source.name} — fork")

    def export_json(self, definition_id: str, *, version: int | None = None) -> str:
        definition = self.get(definition_id, version=version, prefer_draft=version is None)
        if definition is None:
            raise FileNotFoundError(definition_id)
        return definition.model_dump_json(indent=2)

    def import_json(self, payload: str | bytes | dict[str, Any], *, as_new: bool = True) -> BlockDefinition:
        raw = json.loads(payload) if isinstance(payload, (str, bytes)) else dict(payload)
        definition = BlockDefinition.model_validate(raw)
        if as_new or self.definition_dir(definition.definition_id).exists():
            definition.definition_id = f"definition_{hashlib.sha256(os.urandom(32)).hexdigest()[:12]}"
            definition.parent_definition_id = raw.get("definition_id")
            definition.parent_version = int(raw.get("version") or 1)
        definition.status = DefinitionStatus.DRAFT
        definition.version = 1
        definition.created_at = utc_now()
        definition.modified_at = definition.created_at
        return self.create(definition)

    def rebuild_index(self, definition_id: str) -> bool:
        """Recreate ``index.json`` from durable draft/version documents.

        The index is a navigation cache, not the source of truth.  A process or
        antivirus interruption may remove it while the published definition and
        draft remain intact.  Rebuilding the small projection is safer and much
        faster than reinstalling the entire declarative catalog.
        """

        if self.get_draft(definition_id) is None and self.get(definition_id) is None:
            return False
        self._write_index(definition_id)
        return self._index_path(definition_id).is_file()

    def _write_index(self, definition_id: str) -> None:
        history = self.history(definition_id, include_draft=True)
        if not history:
            return
        current = self.get_draft(definition_id) or history[-1]
        payload = {
            "definition_id": definition_id,
            "name": current.name,
            "category": current.category,
            "block_type": current.block_type,
            "latest_published_version": self.latest_published_version(definition_id),
            "draft_version": self.get_draft(definition_id).version if self.get_draft(definition_id) else None,
            "versions": [
                {"version": item.version, "status": str(item.status), "modified_at": item.modified_at}
                for item in history
            ],
            "modified_at": utc_now(),
        }
        self.store.write(self._index_path(definition_id), payload)


class ProjectRepository:
    def __init__(self, paths: PlatformPaths | None = None, store: AtomicJsonStore | None = None) -> None:
        self.paths = paths or PlatformPaths()
        self.store = store or AtomicJsonStore()
        self._access_errors: list[dict[str, str]] = []

    def _record_access_error(self, operation: str, path: str | Path, exc: BaseException) -> None:
        issue = {
            "operation": str(operation),
            "path": str(path),
            "error_type": exc.__class__.__name__,
            "message": str(exc) or repr(exc),
        }
        if issue not in self._access_errors:
            self._access_errors.append(issue)

    def access_errors(self, *, clear: bool = False) -> tuple[dict[str, str], ...]:
        """Return non-fatal repository access problems collected during scans.

        A single locked or inaccessible project directory must not make the
        complete project workspace disappear.  Read-only scans record the
        problem and continue with the remaining projects.
        """

        output = tuple(dict(item) for item in self._access_errors)
        if clear:
            self._access_errors.clear()
        return output

    def project_dir(self, project_id: str) -> Path:
        return self.paths.project_dir(project_id)

    def project_path(self, project_id: str) -> Path:
        return self.project_dir(project_id) / "project.json"

    def view_path(self, project_id: str) -> Path:
        return self.project_dir(project_id) / "view.json"

    def releases_dir(self, project_id: str, *, create: bool = True) -> Path:
        path = self.project_dir(project_id) / "releases"
        if create:
            path.mkdir(parents=True, exist_ok=True)
        return path

    def release_path(self, project_id: str, revision: int, *, create_parent: bool = True) -> Path:
        return self.releases_dir(project_id, create=create_parent) / f"r{int(revision):04d}.json"

    def release_assets_dir(self, project_id: str, revision: int) -> Path:
        path = self.releases_dir(project_id) / f"r{int(revision):04d}_assets"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def create(self, project: ProjectGraph) -> ProjectGraph:
        target = self.project_dir(project.project_id)
        if target.exists():
            raise FileExistsError(project.project_id)
        target.mkdir(parents=True, exist_ok=False)
        (target / "artifacts" / "payloads").mkdir(parents=True, exist_ok=True)
        (target / "runs").mkdir(parents=True, exist_ok=True)
        project.created_at = utc_now()
        project.modified_at = project.created_at
        self.store.write(self.project_path(project.project_id), project.model_dump(mode="json"))
        self.save_view(GraphViewState(project_id=project.project_id, graph_revision=project.graph_revision))
        return project

    def get(self, project_id: str) -> ProjectGraph | None:
        payload = self.store.read(self.project_path(project_id))
        try:
            return ProjectGraph.model_validate(payload) if isinstance(payload, dict) else None
        except Exception:
            return None

    def save(
        self,
        project: ProjectGraph,
        *,
        expected_revision: int | None = None,
        increment_revision: bool = True,
    ) -> ProjectGraph:
        path = self.project_path(project.project_id)
        holder: dict[str, ProjectGraph] = {}

        def mutate(existing_payload: Any) -> dict[str, Any]:
            existing = ProjectGraph.model_validate(existing_payload) if isinstance(existing_payload, dict) else None
            if expected_revision is not None and existing and existing.graph_revision != expected_revision:
                raise RuntimeError(
                    f"Stale project write: expected revision {expected_revision}, current {existing.graph_revision}."
                )
            saved = project.model_copy(deep=True)
            if increment_revision:
                base = existing.graph_revision if existing else saved.graph_revision
                saved.graph_revision = int(base) + 1
            saved.modified_at = utc_now()
            holder["saved"] = saved
            return saved.model_dump(mode="json")

        self.store.update(path, mutate)
        return holder["saved"]

    def list_projects(self, *, include_archived: bool = False) -> list[ProjectGraph]:
        output: list[ProjectGraph] = []
        root = self.paths.projects
        try:
            directories = list(root.iterdir()) if root.exists() else []
        except OSError as exc:
            self._record_access_error("list projects", root, exc)
            return []
        for directory in directories:
            try:
                if not directory.is_dir():
                    continue
            except OSError as exc:
                self._record_access_error("inspect project directory", directory, exc)
                continue
            project = self.get(directory.name)
            if project is None:
                # ``AtomicJsonStore.read`` deliberately returns the default for
                # malformed or temporarily inaccessible JSON.  Keep scanning
                # other projects instead of failing the complete workspace.
                continue
            if not include_archived and project.status == RuntimeStatus.ARCHIVED:
                continue
            output.append(project)
        return sorted(output, key=lambda item: (item.name.casefold(), item.project_id))

    def delete(self, project_id: str) -> None:
        shutil.rmtree(self.project_dir(project_id), ignore_errors=True)

    def save_release(self, release: ProjectRelease) -> ProjectRelease:
        target = self.release_path(release.project_id, release.revision, create_parent=True)
        if target.exists():
            raise FileExistsError(
                f"Project release already exists: {release.project_id} r{release.revision}."
            )
        self.store.write(target, release.model_dump(mode="json"))
        return release

    def get_release(self, project_id: str, revision: int) -> ProjectRelease | None:
        payload = self.store.read(self.release_path(project_id, revision, create_parent=False))
        try:
            return ProjectRelease.model_validate(payload) if isinstance(payload, dict) else None
        except Exception:
            return None

    def list_releases(self, project_id: str) -> list[ProjectRelease]:
        """List releases without creating directories during a read-only view.

        Earlier versions called ``mkdir`` merely to display the project
        overview.  On a read-only copy, a locked network share or a directory
        protected by Windows permissions this raised ``PermissionError`` and
        took down the whole ``ProjectWorkspacePanel``.
        """

        output: list[ProjectRelease] = []
        root = self.releases_dir(project_id, create=False)
        if not root.exists():
            return []
        try:
            paths = sorted(root.glob("r[0-9][0-9][0-9][0-9].json"))
        except OSError as exc:
            self._record_access_error("list project releases", root, exc)
            return []
        for path in paths:
            payload = self.store.read(path)
            try:
                output.append(ProjectRelease.model_validate(payload))
            except Exception:
                continue
        return sorted(output, key=lambda item: item.revision, reverse=True)

    def build_release_bundle(self, project_id: str, revision: int) -> bytes:
        """Return a portable ZIP for one immutable project publication.

        The bundle contains the exact project and graph-view snapshots together
        with the publication manifest and every artifact copied into the
        release assets directory.  Runtime state, secrets, logs and unrelated
        project files are intentionally excluded.
        """

        release = self.get_release(project_id, revision)
        if release is None:
            raise FileNotFoundError(f"Unknown project revision r{revision}.")
        project_root = self.project_dir(project_id).resolve()
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(
                "release.json",
                release.model_dump_json(indent=2),
            )
            archive.writestr(
                "project.json",
                json.dumps(release.project_snapshot, ensure_ascii=False, indent=2) + "\n",
            )
            archive.writestr(
                "view.json",
                json.dumps(release.view_snapshot, ensure_ascii=False, indent=2) + "\n",
            )
            archive.writestr(
                "artifacts.json",
                json.dumps(release.artifact_manifest, ensure_ascii=False, indent=2) + "\n",
            )
            for item in release.artifact_manifest:
                relative = str(item.get("published_path") or "").strip()
                if not relative:
                    continue
                source = (project_root / relative).resolve()
                if not source.is_file() or not source.is_relative_to(project_root):
                    continue
                archive.write(source, arcname=f"assets/{source.name}")
        return buffer.getvalue()

    def save_view(self, view: GraphViewState, *, increment_revision: bool = True) -> GraphViewState:
        """Persist presentation-only graph state.

        Structural canvas changes (node positions and automatic layout) increment
        ``view_revision`` so delayed callbacks can be rejected.  A viewport-only
        pan/zoom update may be persisted without rotating the callback token; the
        browser already shows that change locally and forcing a Streamlit rerun
        after every wheel gesture makes the whole application feel unresponsive.
        """

        current = self.get_view(view.project_id)
        if not increment_revision and current is not None:
            # A viewport callback can arrive after a node-move callback from an
            # older browser frame.  It is presentation-only and must never
            # overwrite newer node positions, layout metadata or graph revision.
            # Merge only pan/zoom into the latest persisted view.
            saved = current.model_copy(deep=True)
            saved.viewport = view.viewport.model_copy(deep=True)
        else:
            saved = view.model_copy(deep=True)
        current_revision = current.view_revision if current else int(view.view_revision or 0)
        saved.view_revision = current_revision + 1 if increment_revision else current_revision
        saved.modified_at = utc_now()
        self.store.write(self.view_path(view.project_id), saved.model_dump(mode="json"))
        return saved

    def save_node_positions(
        self,
        project_id: str,
        positions: dict[str, NodeViewState | dict[str, Any]],
        *,
        graph_revision: int,
    ) -> GraphViewState:
        """Atomically merge final drag positions into the latest saved view.

        A custom Streamlit component can emit a node move and a delayed
        viewport callback from two different browser frames.  Replacing the
        whole ``view.json`` with the stale frame would lose positions saved by
        the newer event.  This method updates only the requested node entries
        under one file lock and marks them as deliberate manual positions.
        """

        path = self.view_path(project_id)
        holder: dict[str, GraphViewState] = {}

        def mutate(existing_payload: Any) -> dict[str, Any]:
            if isinstance(existing_payload, dict):
                try:
                    current = GraphViewState.model_validate(existing_payload)
                except Exception:
                    current = GraphViewState(project_id=project_id, graph_revision=int(graph_revision))
            else:
                current = GraphViewState(project_id=project_id, graph_revision=int(graph_revision))
            if current.project_id != project_id:
                current = GraphViewState(project_id=project_id, graph_revision=int(graph_revision))
            current.graph_revision = int(graph_revision)
            for instance_id, raw in dict(positions or {}).items():
                if isinstance(raw, NodeViewState):
                    state = raw.model_copy(deep=True)
                else:
                    state = NodeViewState.model_validate(dict(raw or {}))
                state.manual = True
                current.nodes[str(instance_id)] = state
            current.view_revision = int(current.view_revision or 0) + 1
            current.modified_at = utc_now()
            holder["saved"] = current.model_copy(deep=True)
            return current.model_dump(mode="json")

        self.store.update(path, mutate)
        return holder["saved"]

    def get_view(self, project_id: str) -> GraphViewState | None:
        payload = self.store.read(self.view_path(project_id))
        try:
            return GraphViewState.model_validate(payload) if isinstance(payload, dict) else None
        except Exception:
            return None

    def usages_of_definition(self, definition_id: str) -> list[dict[str, str]]:
        usages: list[dict[str, str]] = []
        for project in self.list_projects(include_archived=True):
            for instance in project.instances.values():
                if instance.definition_id == definition_id:
                    usages.append(
                        {
                            "project_id": project.project_id,
                            "project_name": project.name,
                            "project_status": str(project.status),
                            "instance_id": instance.instance_id,
                            "instance_name": instance.name,
                            "status": str(instance.status),
                            "version_mode": str(instance.version_mode),
                            "definition_version": str(instance.definition_version or ""),
                        }
                    )
        return usages

    def project_dependencies(self) -> dict[str, set[str]]:
        dependencies: dict[str, set[str]] = {project.project_id: set() for project in self.list_projects(include_archived=True)}
        for project in self.list_projects(include_archived=True):
            for connection in project.connections:
                if connection.source_project_id:
                    dependencies.setdefault(project.project_id, set()).add(connection.source_project_id)
        return dependencies


class ArtifactRepository:
    def __init__(self, projects: ProjectRepository, store: AtomicJsonStore | None = None) -> None:
        self.projects = projects
        self.store = store or AtomicJsonStore()

    def metadata_path(self, project_id: str, artifact_id: str) -> Path:
        return self.projects.project_dir(project_id) / "artifacts" / f"{safe_slug(artifact_id)}.json"

    def payload_dir(self, project_id: str) -> Path:
        path = self.projects.project_dir(project_id) / "artifacts" / "payloads"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def next_version(self, project_id: str, instance_id: str, output_port: str) -> int:
        versions = [
            artifact.artifact_version
            for artifact in self.list(project_id)
            if artifact.instance_id == instance_id and artifact.output_port == output_port
        ]
        return max(versions, default=0) + 1

    def next_versions(
        self,
        project_id: str,
        instance_id: str,
        output_ports: list[str] | tuple[str, ...],
    ) -> dict[str, int]:
        """Return the next version for several ports using one metadata scan.

        A multi-output block previously called :meth:`next_version` for every
        output.  Each call re-read and re-validated every artifact JSON file in
        the project.  On Windows, report/chart projects with a longer history
        could therefore appear frozen at the post-computation progress mark.
        The runtime now asks for all versions in one pass.
        """

        requested = [str(port) for port in output_ports]
        maxima = {port: 0 for port in requested}
        if not maxima:
            return {}
        for artifact in self.list(project_id):
            if artifact.instance_id != instance_id or artifact.output_port not in maxima:
                continue
            maxima[artifact.output_port] = max(
                maxima[artifact.output_port],
                int(artifact.artifact_version or 0),
            )
        return {port: version + 1 for port, version in maxima.items()}

    def save(self, artifact: Artifact) -> Artifact:
        self.store.write(self.metadata_path(artifact.project_id, artifact.artifact_id), artifact.model_dump(mode="json"))
        return artifact

    def get(self, project_id: str, artifact_id: str) -> Artifact | None:
        payload = self.store.read(self.metadata_path(project_id, artifact_id))
        try:
            return Artifact.model_validate(payload) if isinstance(payload, dict) else None
        except Exception:
            return None

    def list(self, project_id: str) -> list[Artifact]:
        root = self.projects.project_dir(project_id) / "artifacts"
        output: list[Artifact] = []
        try:
            paths = list(root.glob("*.json")) if root.exists() else []
        except OSError as exc:
            self.projects._record_access_error("list project artifacts", root, exc)
            return []
        for path in paths:
            payload = self.store.read(path)
            try:
                output.append(Artifact.model_validate(payload))
            except Exception:
                continue
        return sorted(output, key=lambda item: (item.created_at, item.artifact_version, item.artifact_id))

    def latest_for_port(self, project_id: str, instance_id: str, output_port: str) -> Artifact | None:
        items = [
            item
            for item in self.list(project_id)
            if item.instance_id == instance_id and item.output_port == output_port
        ]
        return max(items, key=lambda item: (item.artifact_version, item.created_at), default=None)

    def consumers_of(self, project_id: str, artifact_id: str) -> list[dict[str, str]]:
        """Derive reverse lineage without mutating an immutable input artifact.

        Every output artifact already records ``input_artifact_ids``.  Earlier
        runtime versions rewrote the source artifact after each downstream
        execution merely to append a convenience ``usage`` row.  On Windows a
        locked metadata file could therefore block the DAG at the lineage
        stage.  Reverse consumers are inexpensive to derive on demand and the
        source artifact remains immutable.
        """

        wanted = str(artifact_id or "").strip()
        if not wanted:
            return []
        consumers: list[dict[str, str]] = []
        for project in self.projects.list_projects(include_archived=True):
            for artifact in self.list(project.project_id):
                if wanted not in set(artifact.input_artifact_ids):
                    continue
                consumers.append(
                    {
                        "source_project_id": str(project_id),
                        "source_artifact_id": wanted,
                        "project_id": artifact.project_id,
                        "instance_id": artifact.instance_id,
                        "execution_id": artifact.execution_id,
                        "artifact_id": artifact.artifact_id,
                        "output_port": artifact.output_port,
                    }
                )
        return sorted(
            consumers,
            key=lambda item: (
                item["project_id"],
                item["instance_id"],
                item["execution_id"],
                item["artifact_id"],
            ),
        )


class ExecutionRepository:
    def __init__(self, projects: ProjectRepository, store: AtomicJsonStore | None = None) -> None:
        self.projects = projects
        self.store = store or AtomicJsonStore()

    def path(self, project_id: str, execution_id: str) -> Path:
        return self.projects.project_dir(project_id) / "runs" / f"{safe_slug(execution_id)}.json"

    def save(self, execution: ProjectExecution, *, durable: bool = True) -> ProjectExecution:
        self.store.write(
            self.path(execution.project_id, execution.execution_id),
            execution.model_dump(mode="json"),
            durable=durable,
        )
        return execution

    def get(self, project_id: str, execution_id: str) -> ProjectExecution | None:
        payload = self.store.read(self.path(project_id, execution_id))
        try:
            return ProjectExecution.model_validate(payload) if isinstance(payload, dict) else None
        except Exception:
            return None

    def list(self, project_id: str) -> list[ProjectExecution]:
        root = self.projects.project_dir(project_id) / "runs"
        output: list[ProjectExecution] = []
        try:
            paths = list(root.glob("*.json")) if root.exists() else []
        except OSError as exc:
            self.projects._record_access_error("list project executions", root, exc)
            return []
        for path in paths:
            payload = self.store.read(path)
            try:
                output.append(ProjectExecution.model_validate(payload))
            except Exception:
                continue
        return sorted(output, key=lambda item: item.created_at, reverse=True)


__all__ = [
    "ArtifactRepository",
    "AtomicJsonStore",
    "ExecutionRepository",
    "LibraryRepository",
    "PlatformPaths",
    "ProjectRepository",
]
