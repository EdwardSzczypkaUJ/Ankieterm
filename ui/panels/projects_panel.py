from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import streamlit as st

from core.data_model_registry import DataModelRegistry
from core.fs_service import ProjectFS
from core.schema_mapping_registry import SchemaMappingRegistry
from core.shared_var import SharedVar
from core.source_registry import SourceRegistry
from core.value_mapping_registry import ValueMappingRegistry
from ui.panels.base_panel import BasePanel
from ui.widgets import Widgets as W

_WORKFLOW_STEPS = [
    ("sources", "📥 Sources"),
    ("data_modeler", "🧩 Data Modeler"),
    ("schema", "🧭 Schema mapping"),
    ("value_mapping", "🏷️ Value mapping"),
    ("profiling", "📊 Profiling"),
    ("filters", "🧹 Filters"),
    ("reports", "📝 Reports"),
]

_TECHNICAL_HIDE = {
    "meta.json",
    "mapping.json",
    "summary.json",
    "filters.json",
    "diagrams.json",
    "report.json",
    "01.mapping.json",
    "02.summary.json",
    "03.filters.json",
    "04.diagrams.json",
    "05.report.json",
}


@dataclass
class _Node:
    name: str
    abs: str
    children: List["_Node"]
    disabled: bool = False
    kind: str = "fs"
    payload: Optional[dict] = None


def _sort_key(entry: Path) -> Tuple[int, int, str]:
    is_file = 1 if entry.is_file() else 0
    name = entry.name.lower()
    m = re.match(r"^(\d{2})[.\-_ ]", name)
    if m:
        return (is_file, int(m.group(1)), name)
    return (is_file, 999, name)


class ProjectsPanel(BasePanel):
    key = "projects"

    def __init__(self, state) -> None:
        super().__init__(state=state)
        self.fs = ProjectFS()
        self._sv_project_name = SharedVar("projects.project_name_input", default="")
        self._sv_folder_name = SharedVar("projects.folder_name_input", default="")
        self._sv_analysis_name = SharedVar("projects.analysis_name_input", default="")
        self._sv_dup_name = SharedVar("projects.dup_name_input", default="")
        self._sv_rename = SharedVar("projects.rename_input", default="")

    # -------------------------
    # selection / tree helpers
    # -------------------------
    def _get_root(self) -> str:
        root = self.state.get("projects_root", None) or "Projects"
        root_abs = os.path.abspath(root)
        Path(root_abs).mkdir(parents=True, exist_ok=True)
        self.state.set("projects_root", root_abs)
        return root_abs

    def _get_selected_path(self) -> Optional[Tuple[str, ...]]:
        sp = self.state.get("projects.selected_path", None)
        if sp is None:
            return None
        if isinstance(sp, list):
            return tuple(sp)
        if isinstance(sp, tuple):
            return sp
        return None

    def _set_selected_path(self, path_tuple: Tuple[str, ...]) -> None:
        self.state.set("projects.selected_path", tuple(path_tuple))
        if len(path_tuple) >= 2:
            proj_name = path_tuple[1]
            self.state.set("project_name", proj_name)
            self.state.set("current_project", proj_name)

    def _workflow_dir(self, analysis_abs: str) -> Path:
        return Path(analysis_abs) / ".workflow"

    def _dir_has_json(self, path: Path) -> bool:
        return path.exists() and path.is_dir() and any(path.glob("*.json"))

    def _has_validated_dataset(self, analysis_abs: str) -> bool:
        ds_dir = self._workflow_dir(analysis_abs) / "datasets"
        if not ds_dir.exists():
            return False
        for p in ds_dir.glob("*.json"):
            try:
                row = json.loads(p.read_text(encoding="utf-8"))
                if not isinstance(row, dict):
                    continue
                status = str(row.get("status", "")).lower()
                kind = str(row.get("dataset_kind", "")).lower()
                if status in {"validated", "ready", "modeled"} and kind not in {"draft", "definition"}:
                    return True
            except Exception:
                continue
        return False

    def _has_modeled_dataset(self, analysis_abs: str) -> bool:
        ds_dir = self._workflow_dir(analysis_abs) / "datasets"
        if not ds_dir.exists():
            return False
        for p in ds_dir.glob("*.json"):
            try:
                row = json.loads(p.read_text(encoding="utf-8"))
                if not isinstance(row, dict):
                    continue
                if str(row.get("dataset_kind", "")).lower() == "modeled":
                    return True
                if "modeled" in p.name.lower():
                    return True
            except Exception:
                continue
        return False

    def _has_named_mapping(self, path: Path) -> bool:
        return path.exists() and path.is_dir() and any(p.name != "registry.json" for p in path.glob("*.json"))

    def _workflow_unlocks(self, analysis_abs: str) -> Dict[str, bool]:
        wf = self._workflow_dir(analysis_abs)
        has_validated_dataset = self._has_validated_dataset(analysis_abs)
        has_modeled_dataset = self._has_modeled_dataset(analysis_abs)
        has_schema_mapping = self._has_named_mapping(wf / "schema_mapping")
        has_profile = self._dir_has_json(wf / "profiling")
        has_filters = self._dir_has_json(wf / "filters")
        return {
            "sources": True,
            "data_modeler": has_validated_dataset,
            "schema": has_modeled_dataset or has_validated_dataset,
            "value_mapping": has_schema_mapping,
            "profiling": has_modeled_dataset or has_validated_dataset,
            "filters": has_schema_mapping,
            "reports": has_filters or has_profile,
        }

    def _build_tree(self, abs_root: str, max_depth: int = 5, hide_meta: bool = True) -> _Node:
        abs_root = str(Path(abs_root).resolve())
        root = _Node(name=Path(abs_root).name, abs=abs_root, children=[])

        def inject_workflow(analysis_node: _Node, analysis_abs: str) -> None:
            unlocks = self._workflow_unlocks(analysis_abs)
            src_reg = SourceRegistry(analysis_abs)
            schema_reg = SchemaMappingRegistry(analysis_abs)
            value_reg = ValueMappingRegistry(analysis_abs)
            model_reg = DataModelRegistry(analysis_abs)

            for step_key, step_label in _WORKFLOW_STEPS:
                step_node = _Node(
                    name=step_label,
                    abs=analysis_abs,
                    children=[],
                    disabled=not unlocks.get(step_key, False),
                    kind="workflow_step",
                    payload={"step": step_key},
                )

                if step_key == "sources":
                    for src in src_reg.list_sources():
                        step_node.children.append(_Node(
                            name=str(src.get("label") or src.get("source_id")),
                            abs=analysis_abs,
                            children=[],
                            kind="source",
                            payload={
                                "source_id": str(src.get("source_id")),
                                "label": str(src.get("label") or src.get("source_id")),
                            },
                        ))

                if step_key == "schema":
                    for sm in schema_reg.list_mappings():
                        step_node.children.append(_Node(
                            name=str(sm.get("mapping_name") or sm.get("mapping_id")),
                            abs=analysis_abs,
                            children=[],
                            kind="schema_mapping",
                            payload={
                                "mapping_id": str(sm.get("mapping_id")),
                                "label": str(sm.get("mapping_name") or sm.get("mapping_id")),
                            },
                        ))

                if step_key == "value_mapping":
                    for vm in value_reg.list_mappings():
                        step_node.children.append(_Node(
                            name=str(vm.get("mapping_name") or vm.get("mapping_id")),
                            abs=analysis_abs,
                            children=[],
                            kind="value_mapping",
                            payload={
                                "mapping_id": str(vm.get("mapping_id")),
                                "label": str(vm.get("mapping_name") or vm.get("mapping_id")),
                            },
                        ))

                if step_key == "data_modeler":
                    for dm in model_reg.list_models():
                        step_node.children.append(_Node(
                            name=str(dm.get("model_name") or dm.get("model_id")),
                            abs=analysis_abs,
                            children=[],
                            kind="data_model",
                            payload={
                                "model_id": str(dm.get("model_id")),
                                "label": str(dm.get("model_name") or dm.get("model_id")),
                            },
                        ))

                analysis_node.children.append(step_node)

        def walk(base: Path, parent: _Node, depth: int) -> None:
            if depth > max_depth:
                return
            try:
                entries = sorted(list(base.iterdir()), key=_sort_key)
            except Exception:
                entries = []

            for e in entries:
                if e.name.startswith("."):
                    continue
                if hide_meta and e.is_file() and e.name.lower() in _TECHNICAL_HIDE:
                    continue

                node = _Node(name=e.name, abs=str(e), children=[], kind="fs")
                parent.children.append(node)

                if e.is_dir():
                    walk(e, node, depth + 1)
                    if self.fs.is_analysis_dir(e):
                        node.kind = "analysis"
                        inject_workflow(node, str(e))

        walk(Path(abs_root), root, 1)
        return root

    def _to_tree_items(self, n: _Node) -> Any:
        label = n.name
        if n.kind == "analysis":
            label = f"🧪 {n.name}"
        elif n.kind == "fs":
            label = f"{'📁' if Path(n.abs).is_dir() else '📄'} {n.name}"
        elif n.kind in {"source", "schema_mapping", "value_mapping", "data_model"}:
            icon_map = {
                "source": "📥",
                "schema_mapping": "🧭",
                "value_mapping": "🏷️",
                "data_model": "🧩",
            }
            label = f"{icon_map.get(n.kind, '•')} {n.name}"
        if n.disabled:
            label = f"⛔ {label}"
        if n.children:
            return {"label": label, "children": [self._to_tree_items(ch) for ch in n.children]}
        return label

    def _build_index_maps_from_children(self, children: List[_Node], visible_root_name: str) -> dict:
        nodes: List[Tuple[str, ...]] = []

        def dfs(n: _Node, path: Tuple[str, ...]) -> None:
            nodes.append(path)
            for ch in n.children:
                dfs(ch, (*path, ch.name))

        for ch in children:
            dfs(ch, (visible_root_name, ch.name))

        return {"i2path": {i: nodes[i] for i in range(len(nodes))}}

    def _find_node_by_path(self, root: _Node, target: Tuple[str, ...]) -> Optional[_Node]:
        parts = list(target)
        if parts and parts[0] == root.name:
            parts = parts[1:]
        cur = root
        for p in parts:
            nxt = None
            for ch in cur.children:
                if ch.name == p:
                    nxt = ch
                    break
            if nxt is None:
                return None
            cur = nxt
        return cur

    def _to_single_index(self, v: Any) -> Optional[int]:
        if isinstance(v, int):
            return v
        if isinstance(v, list) and v:
            return v[0]
        return None

    def _path_parts_without_root(self, root_abs: str, t: Tuple[str, ...]) -> List[str]:
        parts = list(t)
        if parts and parts[0] == Path(root_abs).name:
            parts = parts[1:]
        return parts

    def _selection_context(self, root_abs: str, t: Optional[Tuple[str, ...]], tree_root: Optional[_Node] = None) -> Dict[str, Any]:
        if not t:
            return {"kind": "none", "abs": None, "analysis_abs": None, "step": None}

        node = self._find_node_by_path(tree_root, t) if tree_root else None
        if node and node.kind in {"workflow_step", "source", "schema_mapping", "value_mapping", "data_model"}:
            parts = self._path_parts_without_root(root_abs, t)
            analysis_parts = parts[:-1] if node.kind == "workflow_step" else parts[:-2]
            analysis_abs = str(Path(root_abs, *analysis_parts).resolve())
            payload = node.payload or {}
            if node.kind == "workflow_step":
                return {"kind": "workflow_step", "abs": analysis_abs, "analysis_abs": analysis_abs, "step": payload.get("step")}
            if node.kind == "source":
                return {"kind": "source", "abs": analysis_abs, "analysis_abs": analysis_abs, "step": "sources", "source_id": payload.get("source_id"), "label": payload.get("label")}
            if node.kind == "schema_mapping":
                return {"kind": "schema_mapping", "abs": analysis_abs, "analysis_abs": analysis_abs, "step": "schema", "mapping_id": payload.get("mapping_id"), "label": payload.get("label")}
            if node.kind == "value_mapping":
                return {"kind": "value_mapping", "abs": analysis_abs, "analysis_abs": analysis_abs, "step": "value_mapping", "mapping_id": payload.get("mapping_id"), "label": payload.get("label")}
            if node.kind == "data_model":
                return {"kind": "data_model", "abs": analysis_abs, "analysis_abs": analysis_abs, "step": "data_modeler", "model_id": payload.get("model_id"), "label": payload.get("label")}

        parts = self._path_parts_without_root(root_abs, t)
        if not parts:
            return {"kind": "root", "abs": root_abs, "analysis_abs": None, "step": None}

        abs_path = str(Path(root_abs, *parts).resolve())
        if self.fs.is_analysis_dir(abs_path):
            return {"kind": "analysis", "abs": abs_path, "analysis_abs": abs_path, "step": None}
        return {"kind": "fs", "abs": abs_path, "analysis_abs": None, "step": None}

    # -------------------------
    # delete actions
    # -------------------------
    def _delete_selected(self, selected_ctx: Dict[str, Any]) -> None:
        kind = selected_ctx.get("kind")
        analysis_abs = selected_ctx.get("analysis_abs")
        abs_path = selected_ctx.get("abs")

        if kind == "source" and analysis_abs:
            from survey_studio.source_management import SourceManager

            manager = SourceManager(str(analysis_abs))
            manager.delete(str(selected_ctx["source_id"]))
            self.state.set("workflow.active_source_id", None)
            self.state.set("workflow.active_dataset_id", manager.datasets.active_dataset_id())

        elif kind == "schema_mapping" and analysis_abs:
            SchemaMappingRegistry(analysis_abs).delete_mapping(str(selected_ctx["mapping_id"]))
            self.state.set("workflow.active_schema_mapping_id", None)

        elif kind == "value_mapping" and analysis_abs:
            ValueMappingRegistry(analysis_abs).delete_mapping(str(selected_ctx["mapping_id"]))
            self.state.set("workflow.active_value_mapping_id", None)

        elif kind == "data_model" and analysis_abs:
            DataModelRegistry(analysis_abs).delete_model(str(selected_ctx["model_id"]))
            self.state.set("workflow.active_data_model_id", None)
            self.state.set("workflow.active_data_model_model_id", None)

        elif kind in {"analysis", "fs"} and abs_path:
            p = Path(str(abs_path))
            if p.is_dir():
                self.fs.delete_dir(abs_path)
            elif p.exists():
                p.unlink()

        else:
            return

        self.state.set("projects.delete_target", None)
        st.session_state.pop("projects.delete_target.payload", None)
        self.state.set("projects.selected_path", None)
        self.state.set("projects.selected_ctx", {})

    def _render_delete_action(self, selected_ctx: Dict[str, Any]) -> None:
        kind = selected_ctx.get("kind")
        if kind not in {"source", "schema_mapping", "value_mapping", "data_model", "analysis", "fs"}:
            return

        entity_name = (
            selected_ctx.get("label")
            or selected_ctx.get("source_id")
            or selected_ctx.get("mapping_id")
            or selected_ctx.get("model_id")
            or (Path(selected_ctx.get("abs")).name if selected_ctx.get("abs") else None)
            or "item"
        )

        state_key = "projects.delete_target"

        if kind == "source":
            analysis_abs = selected_ctx.get("analysis_abs")
            source_id = str(selected_ctx.get("source_id") or "")
            if analysis_abs and source_id:
                try:
                    from survey_studio.source_management import SourceManager

                    manager = SourceManager(str(analysis_abs))
                    if manager.is_managed(source_id):
                        W.markdown(self, "---")
                        W.markdown(self, "**Delete selected item**")
                        W.info(
                            self,
                            "This source is managed by another module. Delete the survey or originating object instead of deleting its analytical source here.",
                        )
                        return
                except Exception:
                    pass
            title = "Delete source"
            message = f"Delete source [{entity_name}]?"
        elif kind == "schema_mapping":
            title = "Delete schema mapping"
            message = f"Delete schema mapping [{entity_name}]?"
        elif kind == "value_mapping":
            title = "Delete value mapping"
            message = f"Delete value mapping [{entity_name}]?"
        elif kind == "data_model":
            title = "Delete data model"
            message = f"Delete data model [{entity_name}]?"
        elif kind == "analysis":
            title = "Delete analysis"
            message = f"Delete analysis [{entity_name}]?"
        else:
            title = "Delete folder"
            message = f"Delete folder [{entity_name}]?"

        W.markdown(self,"---")
        W.markdown(self,"**Delete selected item**")

        if W.button(
            self,
            label="Delete selected item",
            widget_id=f"delete-open-{kind}",
            help="Delete the currently selected item",
        ):
            self.state.set(state_key, dict(selected_ctx))
            st.rerun()

        confirmed = W.confirm_delete(
            self,
            title=title,
            message=message,
            state_key=state_key,
            widget_id=f"delete-{kind}-{entity_name}",
        )

        if confirmed is True:
            delete_ctx = st.session_state.get(f"{state_key}.payload", None) or selected_ctx
            self._delete_selected(delete_ctx)
            W.success(self,f"Deleted: {entity_name}")
            st.rerun()

    # -------------------------
    # render
    # -------------------------
    def render(self, area: str = "body") -> None:
        root_abs = self._get_root()
        max_depth = int(self.state.get("projects.max_depth", 5) or 5)
        show_line = bool(self.state.get("projects.show_line", True))
        open_all = bool(self.state.get("projects.open_all", True))

        tree = self._build_tree(root_abs, max_depth=max_depth, hide_meta=True)
        disp_maps = self._build_index_maps_from_children(tree.children, visible_root_name=tree.name)
        items = [self._to_tree_items(ch) for ch in tree.children]

        W.header(self, "Projects tree", level=3)

        if not items:
            W.info(self,"No projects yet. Default root is 'Projects' under the current working directory. Create your first project with the form below.")
        else:
            selected = W.tree(
                self,
                items=items,
                return_index=True,
                checkbox=False,
                show_line=show_line,
                open_all=open_all,
                widget_id="projects-tree",                                                        
            )
            idx_now = self._to_single_index(selected)
            if idx_now is not None and idx_now in disp_maps["i2path"]:
                tpath_now = disp_maps["i2path"][idx_now]
                if tpath_now != self._get_selected_path():
                    self._set_selected_path(tpath_now)
                    ctx = self._selection_context(root_abs, tpath_now, tree)
                    self.state.set("projects.selected_ctx", ctx)
                    self.state.set("workflow.active_analysis", ctx.get("analysis_abs"))
                    self.state.set("workflow.active_step", ctx.get("step"))
                    self.state.set("workflow.selection_kind", ctx.get("kind"))

                    if ctx.get("source_id"):
                        source_id = str(ctx.get("source_id"))
                        analysis_abs = ctx.get("analysis_abs")
                        activated = False
                        if analysis_abs:
                            # Selecting a concrete source in the left project
                            # tree is the user's activation gesture.  Persist
                            # it in the source registry before rendering the
                            # right-hand editor so every downstream step uses
                            # the same source immediately.
                            try:
                                from survey_studio.source_management import SourceManager

                                active_dataset_id = SourceManager(str(analysis_abs)).activate(source_id)
                                self.state.set("workflow.active_dataset_id", active_dataset_id)
                                self.state.set("workflow.active_source_error", None)
                                activated = True
                            except Exception as exc:
                                # Keep the item selected for repair, but do not
                                # replace a working active dataset with a broken
                                # source.  The Sources workspace will display the
                                # validation error and corrective actions.
                                SourceRegistry(str(analysis_abs)).set_selected(source_id)
                                self.state.set("workflow.active_source_error", str(exc))
                        if activated:
                            self.state.set("workflow.active_source_id", source_id)
                        elif analysis_abs:
                            self.state.set(
                                "workflow.active_source_id",
                                SourceRegistry(str(analysis_abs)).active_source_id(),
                            )
                        self.state.set("workflow.selected_source_id", source_id)

                    if ctx.get("mapping_id") and ctx.get("step") == "schema":
                        self.state.set("workflow.active_schema_mapping_id", ctx.get("mapping_id"))

                    if ctx.get("mapping_id") and ctx.get("step") == "value_mapping":
                        self.state.set("workflow.active_value_mapping_id", ctx.get("mapping_id"))

                    if ctx.get("model_id"):
                        self.state.set("workflow.active_data_model_id", ctx.get("model_id"))
                        self.state.set("workflow.active_data_model_model_id", ctx.get("model_id"))

                    st.rerun()

        ctx = self._selection_context(root_abs, self._get_selected_path(), tree)
        self.state.set("projects.selected_ctx", ctx)

        sel_abs = ctx.get("abs")
        is_dir = bool(sel_abs and Path(str(sel_abs)).is_dir())
        is_analysis = bool(ctx.get("analysis_abs") and self.fs.is_analysis_dir(str(ctx.get("analysis_abs"))))

        with W.expander(self,"Project actions", expanded=False):
            parent_dir = sel_abs if is_dir else root_abs
            if is_analysis and ctx.get("kind") in {"analysis", "workflow_step", "source", "schema_mapping", "value_mapping", "data_model"}:
                parent_dir = str(Path(ctx["analysis_abs"]).parent)
            W.caption(self, f"Parent directory: `{parent_dir}`")

            W.markdown(self,"**Create project**")
            W.text(self, label="Project name", var=self._sv_project_name, default="", placeholder="My project")
            if W.button(self, label="Create project", use_container_width=False):
                proj_name = (self._sv_project_name.get("", trace="SVGET_0182") or "").strip()
                if proj_name:
                    try:
                        dst = self.fs.create_project(root_abs, proj_name)
                        W.success(self,f"Project created: {dst}")
                        self._set_selected_path((Path(root_abs).name, Path(dst).name))
                        self._sv_project_name.set("", trace="SVSET_0028")
                        st.rerun()
                    except Exception as e:
                        W.error(self,f"Create project failed: {e}")
                else:
                    W.warning(self,"Please enter a project name.")

            W.markdown(self,"---")

            if (not is_analysis) and (is_dir or ctx.get("kind") == "root"):
                W.markdown(self,"**Create folder under selection**")
                W.text(self, label="Folder name", var=self._sv_folder_name, default="", placeholder="New folder")
                if W.button(self, label="Create folder", use_container_width=False):
                    folder_name = (self._sv_folder_name.get("", trace="SVGET_0183") or "").strip()
                    if folder_name:
                        try:
                            dst = self.fs.create_folder(parent_dir, folder_name)
                            W.success(self,f"Folder created: {dst}")
                            self._sv_folder_name.set("", trace="SVSET_0029")
                            st.rerun()
                        except Exception as e:
                            W.error(self,f"Create folder failed: {e}")
                    else:
                        W.warning(self,"Please enter a folder name.")
                W.markdown(self,"---")

            if (not is_analysis) and (is_dir or ctx.get("kind") == "root"):
                W.markdown(self,"**Create analysis under selection**")
                W.text(self, label="Analysis name", var=self._sv_analysis_name, default="", placeholder="My analysis")
                if W.button(self, label="Create analysis", use_container_width=False):
                    analysis_name = (self._sv_analysis_name.get("", trace="SVGET_0184") or "").strip()
                    if analysis_name:
                        try:
                            dst = self.fs.create_analysis(parent_dir, analysis_name)
                            W.success(self,f"Analysis created: {dst}")
                            self._sv_analysis_name.set("", trace="SVSET_0030")
                            st.rerun()
                        except Exception as e:
                            W.error(self,f"Create analysis failed: {e}")
                    else:
                        W.warning(self,"Please enter an analysis name.")

            self._render_delete_action(ctx)

            if ctx.get("kind") == "data_model" and ctx.get("analysis_abs") and ctx.get("model_id"):
                W.markdown(self,"---")
                if W.button(
                    self,
                    label="Clear description",
                    widget_id=f"projects.clear.desc.{ctx['model_id']}",
                ):
                    DataModelRegistry(ctx["analysis_abs"]).clear_description(str(ctx["model_id"]))
                    W.success(self,"Description cleared")
                    st.rerun()