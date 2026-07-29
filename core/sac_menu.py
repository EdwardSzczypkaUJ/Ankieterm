from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import streamlit as st
import streamlit_antd_components as sac

from core.entity_i18n import definition_display_name, project_display_name
from core.i18n import _, get_lang

_ZWSP = "\u200b"  # ZERO WIDTH SPACE (used only to disambiguate duplicate labels)

# Dynamic menu construction used to reload every definition, every project and
# every usage diagnostic on every Streamlit rerun.  A single widget click can
# trigger several reruns, so this made the left menu appear to react seconds
# late.  Cache repository snapshots by the actual JSON file signature while
# keeping creation/edit operations immediately visible after their files change.
_MENU_SNAPSHOT_CACHE: dict[tuple[str, str, str], Any] = {}
_MENU_CACHE_LIMIT = 8


def _repository_signature(paths: Any) -> str:
    """Return a cheap but reliable revision signature for dynamic navigation.

    Atomic repository writes replace JSON files and therefore update the
    containing directory timestamp.  Hashing every historical run and artifact
    file on every Streamlit rerun was unnecessarily expensive on Windows.  The
    menu needs to know *that* a repository area changed, not hash its content,
    so directory/file metadata at the repository boundaries is sufficient.
    """

    digest = hashlib.blake2b(digest_size=16)

    def add(root: Path, item: Path) -> None:
        try:
            stat = item.stat()
        except OSError:
            return
        try:
            relative = item.relative_to(root)
        except ValueError:
            relative = item
        digest.update(str(relative).encode("utf-8", errors="replace"))
        digest.update(str(stat.st_mtime_ns).encode("ascii"))
        digest.update(str(stat.st_size).encode("ascii"))

    definitions_root = Path(paths.library) / "definitions"
    add(Path(paths.library), definitions_root)
    for definition_dir in sorted(
        (item for item in definitions_root.iterdir() if item.is_dir())
        if definitions_root.exists()
        else (),
        key=lambda value: value.name.casefold(),
    ):
        add(Path(paths.library), definition_dir)
        add(Path(paths.library), definition_dir / "index.json")
        add(Path(paths.library), definition_dir / "draft.json")
        add(Path(paths.library), definition_dir / "versions")

    projects_root = Path(paths.projects)
    add(projects_root, projects_root)
    for project_dir in sorted(
        (item for item in projects_root.iterdir() if item.is_dir())
        if projects_root.exists()
        else (),
        key=lambda value: value.name.casefold(),
    ):
        add(projects_root, project_dir)
        add(projects_root, project_dir / "project.json")
        add(projects_root, project_dir / "runs")
        add(projects_root, project_dir / "artifacts")
    return digest.hexdigest()


def _cache_put(key: tuple[str, str, str], value: Any) -> Any:
    _MENU_SNAPSHOT_CACHE[key] = value
    while len(_MENU_SNAPSHOT_CACHE) > _MENU_CACHE_LIMIT:
        _MENU_SNAPSHOT_CACHE.pop(next(iter(_MENU_SNAPSHOT_CACHE)))
    return value


class SacMenu:
    def __init__(self, layout_path: str = "config/layout.json", open_all: bool = False):
        self.layout_path = layout_path
        self.open_all = open_all
        self._build_repository_signatures: dict[str, str] = {}
        self._building_dynamic_menu = False

    def _signature_for(self, paths: Any) -> str:
        """Compute one repository signature per menu build, not per branch."""

        key = str(Path(paths.base).resolve())
        if not self._building_dynamic_menu:
            # Unit tests, diagnostics and a few administrative paths call an
            # augment method directly.  Those calls are separate logical
            # refreshes and must observe files created between invocations.
            return _repository_signature(paths)
        if key not in self._build_repository_signatures:
            self._build_repository_signatures[key] = _repository_signature(paths)
        return self._build_repository_signatures[key]

    # ------------------------- helpers -------------------------

    def _title(self, n: dict[str, Any]) -> str:
        raw = n.get("label") or n.get("title") or n.get("key") or "?"
        return _(raw) if raw else "?"

    def _route(self, n: dict[str, Any]) -> str:
        r = n.get("route")
        if r:
            return r
        k = n.get("key")
        return str(k) if k else ""

    def _has_panel(self, n: dict[str, Any] | None) -> bool:
        if not n:
            return False
        return isinstance(n.get("panel"), dict) or isinstance(n.get("panels"), list)

    def _iter_children(self, lst: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Deterministic ordering shared by rendering + flatten + leaf selection.

        - If any node has an explicit `order`, sort by (order, key/route).
        - Otherwise preserve the JSON order (no sorting).
        """
        if not isinstance(lst, list):
            return []
        if any(isinstance(x, dict) and ("order" in x) for x in lst):

            def _k(x: dict[str, Any]):
                return (int(x.get("order", 0) or 0), str(x.get("key") or x.get("route") or ""))

            try:
                return sorted(lst, key=_k)
            except Exception:
                return list(lst)
        return list(lst)

    def _ensure_keys(self, menu_cfg: list[dict[str, Any]]) -> None:
        """Ensure every node has a stable unique `key`.

        Priority:
        - keep explicit key
        - else use route
        - else auto-generate from tree position

        Duplicate keys get a stable suffix based on position.
        """
        used: dict[str, str] = {}  # key -> first_pos

        def walk(lst: list[dict[str, Any]], prefix: str) -> None:
            for idx, it in enumerate(self._iter_children(lst)):
                pos = f"{prefix}{idx}"

                key = it.get("key")
                if isinstance(key, str):
                    key = key.strip()

                route = it.get("route")
                if isinstance(route, str):
                    route = route.strip()

                if not key:
                    key = route or f"auto:{pos}"
                    it["key"] = key

                if key in used and used[key] != pos:
                    it["key"] = f"{key}@{pos}"
                else:
                    used[key] = pos

                ch = it.get("children")
                if isinstance(ch, list) and ch:
                    walk(ch, pos + ".")

        walk(menu_cfg, "")

    def _flatten(self, cfg: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        idx: dict[str, dict[str, Any]] = {}

        def walk(lst: list[dict[str, Any]]):
            for it in self._iter_children(lst):
                k = it.get("key")
                if k:
                    idx[str(k)] = it
                ch = it.get("children")
                if isinstance(ch, list) and ch:
                    walk(ch)

        walk(cfg)
        return idx

    def _first_leaf(self, node: dict[str, Any] | None) -> dict[str, Any] | None:
        if not node:
            return None
        if self._has_panel(node):
            return node
        ch = node.get("children")
        if isinstance(ch, list) and ch:
            for c in self._iter_children(ch):
                leaf = self._first_leaf(c)
                if leaf:
                    return leaf
        return None

    def _global_first_leaf(self, cfg: list[dict[str, Any]]) -> dict[str, Any] | None:
        for it in self._iter_children(cfg):
            leaf = self._first_leaf(it)
            if leaf:
                return leaf
        return None

    def _make_items_and_maps(self, cfg: list[dict[str, Any]]) -> tuple[list[Any], list[str], list[str], dict[str, str]]:
        """Build SAC items and stable maps.

        Returns:
          - items: SAC MenuItem tree
          - flat_keys: keys in traversal order
          - flat_labels: labels (may contain invisible ZWSP suffix to ensure uniqueness)
          - label_to_key: exact label string -> key
        """
        keys: list[str] = []
        labels: list[str] = []
        label_to_key: dict[str, str] = {}

        title_counts: dict[str, int] = {}

        def uniq_label(title: str) -> str:
            c = int(title_counts.get(title, 0))
            title_counts[title] = c + 1
            return title if c == 0 else title + (_ZWSP * c)

        def rec(lst: list[dict[str, Any]]) -> list[Any]:
            out: list[Any] = []
            for it in self._iter_children(lst):
                key = str(it.get("key") or "")
                title = self._title(it)
                icon = it.get("icon")
                children = it.get("children")

                sac_label = uniq_label(title)
                it["_sac_label"] = sac_label  # debug / mapping

                keys.append(key)
                labels.append(sac_label)
                label_to_key[sac_label] = key

                if isinstance(children, list) and children:
                    out.append(sac.MenuItem(sac_label, icon=icon, children=rec(children)))
                else:
                    out.append(sac.MenuItem(sac_label, icon=icon))
            return out

        items = rec(cfg)
        return items, keys, labels, label_to_key

    @staticmethod
    def _selection_index(
        value: Any,
        *,
        flat_keys: list[str],
        label_to_key: dict[str, str],
    ) -> int | None:
        """Normalize values returned/stored by different SAC releases.

        ``streamlit-antd-components`` 0.3.x stores an integer index when
        ``return_index=True``.  Older/fallback paths may expose a label, a
        stable key, or a tuple/list.  Returning one normalized index keeps the
        reconciliation logic deterministic.
        """

        def valid_index(candidate: Any) -> int | None:
            if isinstance(candidate, bool) or not isinstance(candidate, int):
                return None
            return candidate if 0 <= candidate < len(flat_keys) else None

        direct = valid_index(value)
        if direct is not None:
            return direct

        if isinstance(value, str):
            key = label_to_key.get(value, value if value in flat_keys else None)
            if key in flat_keys:
                return flat_keys.index(str(key))
            return None

        if isinstance(value, (tuple, list)):
            # Some SAC/fallback versions return ``(label, index)`` while
            # others return a single-element list.  Prefer a valid explicit
            # index, then fall back to a label/key.
            for candidate in reversed(value):
                idx = valid_index(candidate)
                if idx is not None:
                    return idx
            for candidate in value:
                if isinstance(candidate, str):
                    key = label_to_key.get(candidate, candidate if candidate in flat_keys else None)
                    if key in flat_keys:
                        return flat_keys.index(str(key))
        return None

    @staticmethod
    def _reconcile_indices(
        *,
        logical_idx: int,
        widget_idx: int | None,
        last_synced_idx: int | None,
    ) -> int:
        """Choose one menu index before the SAC component is instantiated.

        SAC 0.3.x listens independently to both ``index`` and the Streamlit
        widget-state value.  If those values differ, its React effect emits
        both selections one after another, which can make the UI oscillate
        between two menu entries.

        The previous synchronized value lets us distinguish a real user click
        (widget changed) from intentional programmatic navigation (logical key
        changed).  The chosen value is written to both sides *before* rendering
        the component, so SAC receives identical ``index`` and ``stValue``.
        """
        if widget_idx is None:
            return logical_idx
        if last_synced_idx is None:
            # Existing widget state is the best evidence of what the user saw
            # before an upgrade/session-state migration.
            return widget_idx
        if widget_idx == logical_idx:
            return widget_idx
        if widget_idx != last_synced_idx and logical_idx == last_synced_idx:
            return widget_idx  # user clicked a different item
        if logical_idx != last_synced_idx and widget_idx == last_synced_idx:
            return logical_idx  # code requested navigation
        # Both sides changed or the history is ambiguous.  Prefer committed
        # widget state; it represents the latest browser interaction.
        return widget_idx

    # ------------------------- i/o -------------------------

    # NOTE:
    # We intentionally do NOT sync menu selection to URL query params.
    # Deep-linking (`?key=...`) caused selection churn and hard-to-reproduce
    # routing glitches during reruns. Selection is kept strictly in session_state.

    def _read_layout(self) -> dict[str, Any]:
        try:
            with open(self.layout_path, encoding="utf-8") as f:
                return json.load(f) or {}
        except Exception:
            return {}

    def _augment_block_library(self, menu_cfg: list[dict[str, Any]]) -> None:
        """Expose reusable definitions directly in the collapsed application menu.

        Every category uses the same explicit two-branch interaction:

        - create a new reusable element;
        - edit an existing reusable element.

        Existing definitions are real saved library objects, not editor
        mechanisms or templates. Selecting one passes its ``definition_id``
        to the dedicated ``BlockLibraryPanel`` editor.  The category itself is
        only a collapsed navigation group, so opening it never lands on an
        ambiguous universal creation mechanism.
        """

        try:
            from ankieterm_blocks.editor_support import navigation_for_category
            from ankieterm_blocks.project_management import ProjectManager
            from ankieterm_blocks.samples import ensure_samples_installed
            from ankieterm_blocks.storage import (
                ArtifactRepository,
                ExecutionRepository,
                LibraryRepository,
                PlatformPaths,
                ProjectRepository,
            )
        except Exception:
            return
        try:
            paths = PlatformPaths()
            library = LibraryRepository(paths)
            projects = ProjectRepository(paths)
            artifacts = ArtifactRepository(projects)
            executions = ExecutionRepository(projects)
            manager = ProjectManager(library, projects, artifacts, executions)
            # Bootstrap once per application home. The helper verifies tiny
            # sentinel files, so a deliberate state reset is still repaired.
            base_key = str(paths.base)
            ensure_samples_installed(library, projects)
            signature = self._signature_for(paths)
            cache_key = (base_key, signature, "blocks")
            snapshot = _MENU_SNAPSHOT_CACHE.get(cache_key)
            if snapshot is None:
                all_definitions = library.list_definitions(
                    include_archived=False,
                    include_drafts=True,
                )
                definitions_by_category: dict[str, list[Any]] = {}
                # One batch scan validates every project only once.  The
                # previous per-definition loop repeated the same repository
                # work dozens of times and was the dominant source of slow
                # left-menu reactions on Windows.
                try:
                    usage_by_id: dict[str, list[Any]] = manager.definition_usage_diagnostics_index()
                except Exception:
                    usage_by_id = {}
                latest_by_id: dict[str, int | None] = {}
                unpublished_by_id: dict[str, bool] = {}
                for definition in all_definitions:
                    definitions_by_category.setdefault(str(definition.category), []).append(definition)
                    usage_by_id.setdefault(definition.definition_id, [])
                    latest_by_id[definition.definition_id] = library.latest_published_version(
                        definition.definition_id
                    )
                    unpublished_by_id[definition.definition_id] = library.has_unpublished_changes(
                        definition.definition_id
                    )
                for items in definitions_by_category.values():
                    items.sort(key=lambda item: (definition_display_name(item).casefold(), item.definition_id))
                snapshot = _cache_put(
                    cache_key,
                    {
                        "definitions_by_category": definitions_by_category,
                        "usage_by_id": usage_by_id,
                        "latest_by_id": latest_by_id,
                        "unpublished_by_id": unpublished_by_id,
                    },
                )
            definitions_by_category = snapshot["definitions_by_category"]
            usage_by_id = snapshot["usage_by_id"]
            latest_by_id = snapshot["latest_by_id"]
            unpublished_by_id = snapshot["unpublished_by_id"]
        except Exception:
            return

        problematic = {"STALE", "FAILED", "BLOCKED"}

        def compact(text: str, limit: int = 104) -> str:
            value = " ".join(str(text or "").split())
            return value if len(value) <= limit else value[: max(1, limit - 1)].rstrip() + "…"

        def definition_item(
            definition: Any,
            *,
            panel_template: dict[str, Any],
            category: str,
        ) -> dict[str, Any]:
            usages = list(usage_by_id.get(definition.definition_id) or [])
            affected = [item for item in usages if item.attention_required]
            waiting = [item for item in usages if item.status.value == "WAITING"]
            latest_published = latest_by_id.get(definition.definition_id)
            has_unpublished_changes = bool(unpublished_by_id.get(definition.definition_id))
            if affected:
                icon = "exclamation-circle"
                first = affected[0]
                suffix = _("requires attention ({count})", count=len(affected))
                label = f"↻ {definition_display_name(definition)} · {suffix} — {compact(first.reason)}"
            elif waiting:
                icon = "pause-circle"
                first = waiting[0]
                label = f"⏸ {definition_display_name(definition)} · {_('waiting for input')} — {compact(first.reason)}"
            elif latest_published is None:
                icon = "pencil-square"
                label = f"○ {definition_display_name(definition)} · {_('draft')}"
            elif has_unpublished_changes:
                icon = "pencil-square"
                label = f"○ {definition_display_name(definition)} · {_('unpublished changes over v{version}', version=latest_published)}"
            else:
                icon = "check-circle"
                label = f"✓ {definition_display_name(definition)} · v{latest_published}"

            child_panel = deepcopy(panel_template)
            child_args = dict(child_panel.get("args") or {})
            child_args.update(
                {
                    "category": category,
                    "mode": "edit",
                    "selected_definition_id": definition.definition_id,
                }
            )
            child_args.pop("create_implementation", None)
            child_panel["args"] = child_args
            child_panel["id"] = f"blocks.definition.{definition.definition_id}.body"
            for wrapper in child_panel.get("wrappers") or []:
                if not isinstance(wrapper, dict) or wrapper.get("name") != "Header":
                    continue
                wrapper_args = dict(wrapper.get("args") or {})
                wrapper_args["default_title"] = definition_display_name(definition)
                wrapper["args"] = wrapper_args
            return {
                "key": f"blocks.definition.{definition.definition_id}",
                "label": label,
                "icon": icon,
                "panel": child_panel,
                "_dynamic_block_definition": True,
            }

        for top in menu_cfg:
            if str(top.get("key") or "") != "block-library":
                continue
            categories = top.get("children")
            if not isinstance(categories, list):
                return
            for category_node in categories:
                panel = category_node.get("panel")
                if not isinstance(panel, dict):
                    panel = category_node.get("_block_library_panel_template")
                if not isinstance(panel, dict):
                    continue
                category_node.setdefault("_block_library_panel_template", deepcopy(panel))
                args = panel.get("args") if isinstance(panel.get("args"), dict) else {}
                category = str(args.get("category") or "").strip()
                if not category:
                    continue
                # Drafts are existing reusable elements too and remain
                # reachable immediately after creation.  The repository snapshot
                # is shared by every category in this rerun.
                definitions = list(definitions_by_category.get(category) or [])

                items = [
                    definition_item(definition, panel_template=panel, category=category)
                    for definition in definitions
                ]

                # Keep the collapsed category informative: even before it is
                # expanded the user can see that real reusable definitions
                # already exist.  Preserve the original translated layout
                # label so repeated Streamlit reruns never append counters to
                # counters.
                category_node.setdefault(
                    "_block_library_original_label",
                    category_node.get("label") or category_node.get("title") or category,
                )
                original_label = str(category_node.get("_block_library_original_label") or category)
                attention_count = sum(
                    1
                    for definition in definitions
                    if any(
                        item.attention_required
                        for item in list(usage_by_id.get(definition.definition_id) or [])
                    )
                )
                category_node["label"] = (
                    f"{original_label} · {len(definitions)}"
                    + (f" · ⚠ {attention_count}" if attention_count else "")
                )

                navigation = navigation_for_category(category)
                if navigation:
                    create_panel = deepcopy(panel)
                    create_args = dict(create_panel.get("args") or {})
                    create_args.pop("selected_definition_id", None)
                    create_args.update(
                        {
                            "category": category,
                            "mode": "create",
                            "create_implementation": navigation.get("implementation"),
                        }
                    )
                    if not create_args.get("create_implementation"):
                        create_args.pop("create_implementation", None)
                    create_panel["args"] = create_args
                    create_panel["id"] = f"blocks.category.{category}.create.body"
                    for wrapper in create_panel.get("wrappers") or []:
                        if not isinstance(wrapper, dict) or wrapper.get("name") != "Header":
                            continue
                        wrapper_args = dict(wrapper.get("args") or {})
                        wrapper_args["default_title"] = _(navigation["create_title"])
                        wrapper["args"] = wrapper_args

                    existing_children = items
                    if not existing_children:
                        empty_panel = deepcopy(panel)
                        empty_args = dict(empty_panel.get("args") or {})
                        empty_args.pop("selected_definition_id", None)
                        empty_args.update({"category": category, "mode": "catalog", "show_create": False})
                        empty_panel["args"] = empty_args
                        empty_panel["id"] = f"blocks.category.{category}.empty.body"
                        existing_children = [
                            {
                                "key": f"blocks.category.{category}.empty",
                                "label": _("No existing reusable elements"),
                                "icon": "info-circle",
                                "panel": empty_panel,
                                "_dynamic_block_definition": True,
                            }
                        ]

                    # The category remains a pure collapsed navigation group.
                    # It no longer opens an ambiguous universal manager.
                    category_node.pop("panel", None)
                    category_node["children"] = [
                        {
                            "key": f"blocks.category.{category}.existing",
                            "label": f"✎ {_(navigation['edit_label'])} ({len(definitions)})",
                            "icon": "collection",
                            "children": existing_children,
                            "_dynamic_block_definition": True,
                        },
                        {
                            "key": f"blocks.category.{category}.create",
                            "label": f"＋ {_(navigation['create_label'])}",
                            "icon": "plus-circle",
                            "panel": create_panel,
                            "_dynamic_block_definition": True,
                        },
                    ]
                    continue
            return

    def _augment_projects(self, menu_cfg: list[dict[str, Any]]) -> None:
        """Expose actual stored projects directly in the application menu.

        The main body is reserved for editing the selected ``ProjectGraph``.
        Project discovery, creation and import live under the single collapsed
        ``Projects`` branch in the existing left menu, using the same pattern
        as reusable block definitions:

        - edit an existing project;
        - create a new project;
        - import a project;
        - open the global project-dependency map.

        The function rebuilds the dynamic branch from repository state on every
        Streamlit rerun.  It therefore also makes newly created, imported,
        archived or restored projects immediately visible without maintaining a
        second catalog inside the page body.
        """

        try:
            from ankieterm_blocks.project_management import ProjectManager
            from ankieterm_blocks.samples import ensure_samples_installed
            from ankieterm_blocks.storage import (
                ArtifactRepository,
                ExecutionRepository,
                LibraryRepository,
                PlatformPaths,
                ProjectRepository,
            )
        except Exception:
            return

        try:
            paths = PlatformPaths()
            library = LibraryRepository(paths)
            projects = ProjectRepository(paths)
            artifacts = ArtifactRepository(projects)
            executions = ExecutionRepository(projects)
            base_key = str(paths.base)
            ensure_samples_installed(library, projects)
            signature = self._signature_for(paths)
            cache_key = (base_key, signature, "projects")
            entries = _MENU_SNAPSHOT_CACHE.get(cache_key)
            if entries is None:
                manager = ProjectManager(library, projects, artifacts, executions)
                entries = _cache_put(cache_key, manager.catalog(include_archived=True))
        except Exception:
            return

        def copy_header_title(panel: dict[str, Any], title: str) -> None:
            for wrapper in panel.get("wrappers") or []:
                if not isinstance(wrapper, dict) or wrapper.get("name") != "Header":
                    continue
                wrapper_args = dict(wrapper.get("args") or {})
                wrapper_args["default_title"] = title
                wrapper["args"] = wrapper_args

        def compact_reason(text: str, limit: int = 110) -> str:
            value = " ".join(str(text or "").split())
            return value if len(value) <= limit else value[: max(1, limit - 1)].rstrip() + "…"

        def project_item(entry: Any, panel_template: dict[str, Any]) -> dict[str, Any]:
            """Build one collapsible project with all of its real functions.

            Selecting a project is no longer the end of the navigation path.
            The project expands in the existing left menu and exposes overview,
            graphical editing, form/tree editing, execution, results, lineage
            and the dependency map.  The body is therefore reserved entirely
            for the chosen function and never contains a replacement project
            catalog or a large view switcher.
            """

            project = entry.project

            def action(view: str, label: str, icon: str) -> dict[str, Any]:
                panel = deepcopy(panel_template)
                args = dict(panel.get("args") or {})
                args.update(
                    {
                        "selected_project_id": project.project_id,
                        "route_mode": "project",
                        "workspace_view": view,
                    }
                )
                panel["args"] = args
                panel["id"] = f"projects.project.{project.project_id}.{view}.body"
                copy_header_title(panel, f"{project_display_name(project)} — {_(label)}")
                return {
                    "key": f"projects.project.{project.project_id}.{view}",
                    "label": _(label),
                    "icon": icon,
                    "panel": panel,
                    "_dynamic_project": True,
                }

            if entry.is_archived:
                role = _("Archived")
                icon = "archive"
            elif entry.is_template:
                role = _("Ready project/template")
                icon = "stars"
            else:
                role = _("Working project")
                icon = "folder2-open"
            label = f"{entry.health.badge} {project.icon} {project_display_name(project)} · {role}"
            if str(entry.health.status).upper().split(".")[-1] in {
                "STALE",
                "FAILED",
                "BLOCKED",
                "WAITING",
            } and entry.health.reasons:
                label += f" — {compact_reason(entry.health.reasons[0])}"
            return {
                "key": f"projects.project.{project.project_id}",
                "label": label,
                "icon": icon,
                "children": [
                    action("overview", "Overview and management", "sliders"),
                    action("publication", "Publication and revisions", "box-arrow-up"),
                    action("graph", "Edit graph and blocks", "diagram-3"),
                    action("forms", "Edit table, tree and friendly forms", "list-task"),
                    action("run", "Run project", "play-circle"),
                    action("published_forms", "Published forms and responses", "ui-checks"),
                    action("results", "Results, history and dependencies", "clock-history"),
                    action("lineage", "Provenance / Lineage", "signpost-split"),
                    action("map", "Project map", "bezier2"),
                ],
                "_dynamic_project": True,
            }

        for top in menu_cfg:
            if str(top.get("key") or "") != "projects":
                continue

            # Preserve immutable templates because the same layout dictionary is
            # reused across reruns after its children have already been replaced.
            original_children = top.get("_project_original_children")
            if not isinstance(original_children, list):
                original_children = deepcopy(top.get("children") or [])
                top["_project_original_children"] = deepcopy(original_children)

            workspace_node = next(
                (item for item in original_children if str(item.get("key") or "") == "projects.workspace"),
                None,
            )
            map_node = next(
                (item for item in original_children if str(item.get("key") or "") == "projects.map"),
                None,
            )
            if not isinstance(workspace_node, dict) or not isinstance(workspace_node.get("panel"), dict):
                return
            workspace_panel = deepcopy(workspace_node["panel"])

            project_items = [project_item(entry, workspace_panel) for entry in entries]
            if project_items:
                existing_children = project_items
            else:
                empty_panel = deepcopy(workspace_panel)
                empty_args = dict(empty_panel.get("args") or {})
                empty_args.update({"route_mode": "empty"})
                empty_args.pop("selected_project_id", None)
                empty_panel["args"] = empty_args
                empty_panel["id"] = "projects.empty.body"
                copy_header_title(empty_panel, _("Projects"))
                existing_children = [
                    {
                        "key": "projects.empty",
                        "label": _("No stored projects"),
                        "icon": "info-circle",
                        "panel": empty_panel,
                        "_dynamic_project": True,
                    }
                ]

            create_panel = deepcopy(workspace_panel)
            create_args = dict(create_panel.get("args") or {})
            create_args.update({"route_mode": "create"})
            create_args.pop("selected_project_id", None)
            create_panel["args"] = create_args
            create_panel["id"] = "projects.create.body"
            copy_header_title(create_panel, _("Create new project"))

            import_panel = deepcopy(workspace_panel)
            import_args = dict(import_panel.get("args") or {})
            import_args.update({"route_mode": "import"})
            import_args.pop("selected_project_id", None)
            import_panel["args"] = import_args
            import_panel["id"] = "projects.import.body"
            copy_header_title(import_panel, _("Import project"))

            top.setdefault("_project_original_label", top.get("label") or top.get("title") or "Projects")
            original_label = str(top.get("_project_original_label") or "Projects")
            attention = sum(
                1
                for entry in entries
                if str(entry.health.status).upper().split(".")[-1] in {"STALE", "FAILED", "BLOCKED"}
            )
            waiting = sum(
                1
                for entry in entries
                if str(entry.health.status).upper().split(".")[-1] == "WAITING"
            )
            top["label"] = (
                f"{original_label} · {len(entries)}"
                + (f" · ⚠ {attention}" if attention else "")
                + (f" · ⏸ {waiting}" if waiting else "")
            )
            top.pop("panel", None)

            children: list[dict[str, Any]] = [
                {
                    "key": "projects.existing",
                    "label": f"✎ {_('Edit existing projects ({count})', count=len(entries))}",
                    "icon": "collection",
                    "children": existing_children,
                    "_dynamic_project": True,
                },
                {
                    "key": "projects.create",
                    "label": f"＋ {_('Create new project')}",
                    "icon": "plus-circle",
                    "panel": create_panel,
                    "_dynamic_project": True,
                },
                {
                    "key": "projects.import",
                    "label": f"⇧ {_('Import project')}",
                    "icon": "upload",
                    "panel": import_panel,
                    "_dynamic_project": True,
                },
            ]
            if isinstance(map_node, dict):
                children.append(deepcopy(map_node))
            top["children"] = children
            return

    # ------------------------- main -------------------------

    def build(self, layout: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """Render a menu whose browser widget is retired after each selection.

        SAC's frontend may deliver a delayed value from the previously selected
        item.  A single permanent widget key cannot distinguish that stale
        callback from a new click.  The menu therefore keeps one stable logical
        key for routing, but gives the browser component an epoch-scoped key.
        Once a selection changes, the old component key is retired; any later
        callback can only update obsolete session state and can no longer route
        the application back from e.g. ``Ready projects`` to ``Templates``.
        """
        # A build can augment both reusable blocks and projects.  Share the
        # filesystem revision calculation between them, then discard it so a
        # later Streamlit rerun can observe newly written repository state.
        self._build_repository_signatures = {}
        layout_name = str((layout or {}).get("__layout_name__") or Path(self.layout_path).stem or "default")
        COMP_KEY = f"__menu_sel_key__::{layout_name}"
        LANG_KEY = f"__menu_lang__::{layout_name}"
        SIG_KEY = f"__menu_layout_sig__::{layout_name}"
        WIDGET_ALIAS_KEY = f"__menu_sel_widget__::{layout_name}"
        SYNC_KEY = f"__menu_sel_synced_idx__::{layout_name}"
        EPOCH_KEY = f"__menu_sel_epoch__::{layout_name}"
        WIDGET_PREFIX = f"{WIDGET_ALIAS_KEY}::epoch::"

        layout = layout or self._read_layout()
        menu_cfg = layout.get("menu", [])
        if not isinstance(menu_cfg, list) or not menu_cfg:
            return None

        self._building_dynamic_menu = True
        try:
            self._augment_block_library(menu_cfg)
            self._augment_projects(menu_cfg)
        finally:
            self._building_dynamic_menu = False

        self._ensure_keys(menu_cfg)
        index = self._flatten(menu_cfg)
        items, flat_keys, _flat_labels, label_to_key = self._make_items_and_maps(menu_cfg)
        if not flat_keys:
            return None

        current_lang = get_lang()
        layout_sig = f"{self.layout_path}|{','.join(flat_keys)}"
        if st.session_state.get(SIG_KEY) != layout_sig:
            for key in list(st.session_state):
                if str(key).startswith(WIDGET_PREFIX):
                    st.session_state.pop(key, None)
            st.session_state.pop(WIDGET_ALIAS_KEY, None)
            st.session_state.pop(SYNC_KEY, None)
            st.session_state[EPOCH_KEY] = 0
            st.session_state[SIG_KEY] = layout_sig
        st.session_state[LANG_KEY] = current_lang

        first_leaf = self._global_first_leaf(menu_cfg)
        default_key = str(first_leaf.get("key")) if isinstance(first_leaf, dict) and first_leaf.get("key") else flat_keys[0]
        if default_key not in flat_keys:
            default_key = flat_keys[0]
        default_idx = flat_keys.index(default_key)

        logical_key = st.session_state.get(COMP_KEY)
        logical_idx = flat_keys.index(str(logical_key)) if str(logical_key) in flat_keys else default_idx
        last_synced_idx = self._selection_index(
            st.session_state.get(SYNC_KEY), flat_keys=flat_keys, label_to_key=label_to_key
        )
        epoch = int(st.session_state.get(EPOCH_KEY, 0) or 0)
        active_widget_key = f"{WIDGET_PREFIX}{epoch}"
        active_idx = self._selection_index(
            st.session_state.get(active_widget_key), flat_keys=flat_keys, label_to_key=label_to_key
        )
        # The alias is retained for migration, diagnostics and programmatic
        # tests. The live SAC component never uses it as its browser key.
        alias_idx = self._selection_index(
            st.session_state.get(WIDGET_ALIAS_KEY), flat_keys=flat_keys, label_to_key=label_to_key
        )

        widget_idx = active_idx
        if last_synced_idx is not None:
            if active_idx is not None and active_idx != last_synced_idx:
                widget_idx = active_idx
            elif alias_idx is not None and alias_idx != last_synced_idx:
                widget_idx = alias_idx
        elif active_idx is None:
            widget_idx = alias_idx

        sel_idx = self._reconcile_indices(
            logical_idx=logical_idx,
            widget_idx=widget_idx,
            last_synced_idx=last_synced_idx,
        )
        sel_key = flat_keys[sel_idx]

        # Rotate the browser key whenever the selection changed or this is the
        # first render. Stale callbacks to the previous key are then inert.
        selection_changed = last_synced_idx is None or sel_idx != last_synced_idx
        if active_idx is None or active_idx != sel_idx or selection_changed:
            epoch += 1
            st.session_state[EPOCH_KEY] = epoch
            active_widget_key = f"{WIDGET_PREFIX}{epoch}"
        st.session_state[active_widget_key] = sel_idx
        st.session_state[WIDGET_ALIAS_KEY] = sel_idx
        st.session_state[COMP_KEY] = sel_key
        st.session_state[SYNC_KEY] = sel_idx

        with st.sidebar:
            selected = sac.menu(
                items,
                index=sel_idx,
                open_all=self.open_all,
                key=active_widget_key,
                return_index=True,
            )

        returned_idx = self._selection_index(selected, flat_keys=flat_keys, label_to_key=label_to_key)
        committed_widget_idx = self._selection_index(
            st.session_state.get(active_widget_key), flat_keys=flat_keys, label_to_key=label_to_key
        )
        # A committed value under the current epoch always wins over a return
        # value. Old epochs are never inspected here.
        effective_idx = committed_widget_idx if committed_widget_idx is not None else returned_idx
        if effective_idx is None:
            effective_idx = sel_idx
        effective_key = flat_keys[effective_idx]
        st.session_state[COMP_KEY] = effective_key
        st.session_state[WIDGET_ALIAS_KEY] = effective_idx
        st.session_state[SYNC_KEY] = effective_idx

        # Bound session-state growth while leaving the current and two recent
        # epochs available for Streamlit's component lifecycle.
        minimum_epoch = max(0, int(st.session_state.get(EPOCH_KEY, epoch) or epoch) - 2)
        for key in list(st.session_state):
            text = str(key)
            if not text.startswith(WIDGET_PREFIX):
                continue
            try:
                key_epoch = int(text.rsplit("::", 1)[-1])
            except ValueError:
                continue
            if key_epoch < minimum_epoch:
                st.session_state.pop(key, None)

        node = index.get(effective_key)
        leaf = self._first_leaf(node) or node
        if not leaf:
            leaf = self._global_first_leaf(menu_cfg)
        return leaf

