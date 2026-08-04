from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _module(relative_path: str) -> ast.Module:
    source = (ROOT / relative_path).read_text(encoding="utf-8")
    return ast.parse(source)


def test_chart_editor_imports_canonical_chart_spec() -> None:
    tree = _module("ankieterm_blocks/friendly_editors.py")
    imported = {
        alias.name
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module == "assistance_application"
        for alias in node.names
    }
    assert "canonical_chart_spec" in imported


def test_block_library_defines_workspace_before_pdf_resolution() -> None:
    tree = _module("ui/panels/block_library_panel.py")
    panel = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "BlockLibraryPanel"
    )
    render_test = next(
        node
        for node in panel.body
        if isinstance(node, ast.FunctionDef) and node.name == "_render_test"
    )
    stores = [
        node.lineno
        for node in ast.walk(render_test)
        if isinstance(node, ast.Name)
        and node.id == "workspace_dir"
        and isinstance(node.ctx, ast.Store)
    ]
    loads = [
        node.lineno
        for node in ast.walk(render_test)
        if isinstance(node, ast.Name)
        and node.id == "workspace_dir"
        and isinstance(node.ctx, ast.Load)
    ]
    assert stores
    assert loads
    assert min(stores) < min(loads)
