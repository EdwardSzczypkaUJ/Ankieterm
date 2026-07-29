#!/usr/bin/env python
"""
instrument_widgets_trace.py

Assigns and manages stable trace IDs (WID_0001, WID_0002, ...) for all
W.<widget>(...) calls in the project.

Supported modes:

    --mode assign   (default)
        - Find calls like W.text(...), W.number(...), etc.
        - If a call has no trace=..., add trace="WID_0001", "WID_0002", ...
        - Existing trace="WID_####" values are left unchanged.

    --mode renumber
        - Visit *all* W.<widget>(...) calls and assign a fresh sequence of
          trace IDs: WID_0001, WID_0002, ...
        - Existing trace values are overwritten.

    --mode clear
        - Ensure each W.<widget>(...) call has a trace argument, but set its
          value to "WID_0000" (neutral / cleared).
        - This keeps the code valid even though Widgets.* methods require
          the trace parameter.

Extra safety:
    - After rewriting a file we run ast.parse() on the *new* source.
      If there is ANY SyntaxError, the file is NOT written and the global
      counter is NOT advanced – so we never leave you with broken code.

Usage examples (from project root):

    # 1) First time: assign trace IDs where missing
    python instrument_widgets_trace.py --mode assign

    # 2) Renumber everything from scratch
    python instrument_widgets_trace.py --mode renumber

    # 3) Clear traces (set all to "WID_0000")
    python instrument_widgets_trace.py --mode clear

    # 4) Preview changes only
    python instrument_widgets_trace.py --mode renumber --dry-run

Note: ui/widgets.py is never modified by this script; that file must be
edited manually to accept a required trace: str argument and pass it into
Widgets._log_widget_call(meta={"trace": trace, ...}).
"""

from __future__ import annotations

import argparse
import ast
import os
import re
from pathlib import Path
from typing import Iterable, Tuple


# Widget methods that are centrally logged via Widgets._log_widget_call(...)
# and/or wymagają trace: str (zgodnie z Twoim widgets.py).
INSTRUMENTED_WIDGETS = {
    "text",
    "text_area",
    "text_area_display",
    "number",
    "slider",
    "select",
    "multiselect",
    "toggle",
    "radio",
    "date_input",
    "time_input",
    "color_picker",
    "button",
    "download_button",
    "tree",
    "write",      # now also instrument W.write(...)
    "password",   # and W.password(...)
}


def iter_py_files(root: Path) -> Iterable[Path]:
    """
    Recursively yield .py files under root, skipping venv/.git/etc.
    """
    skip_dirs = {
        ".venv",
        "venv",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".git",
        "env",
        "envs",
        "build",
        "dist",
    }

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs]
        for fname in filenames:
            if not fname.endswith(".py"):
                continue
            path = Path(dirpath) / fname
            # do not instrument this script itself
            if path.name == Path(__file__).name:
                continue
            yield path


def detect_max_wid(root: Path) -> int:
    """
    Scan all .py files and return the maximum WID_NNNN already present.
    If none, returns 0.
    """
    pattern = re.compile(r"WID_(\d{4})")
    max_id = 0

    for path in iter_py_files(root):
        try:
            txt = path.read_text(encoding="utf-8")
        except Exception:
            continue

        for m in pattern.finditer(txt):
            max_id = max(max_id, int(m.group(1)))

    return max_id


class WidgetTraceInstrumenter(ast.NodeTransformer):
    """
    AST transformer that manipulates trace="WID_####" on W.<widget>(...) calls.

    Modes:
        assign   – only add trace where missing.
        renumber – force all traces to a new sequence.
        clear    – set all traces to "WID_0000".
    """

    def __init__(self, mode: str, counter_start: int) -> None:
        self.mode = mode
        self.counter = counter_start
        self.added = 0
        self.modified = False
        super().__init__()

    def visit_Call(self, node: ast.Call) -> ast.AST:
        # First recurse into children
        self.generic_visit(node)

        # Check pattern: W.<name>(...)
        if not (
            isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "W"
        ):
            return node

        name = node.func.attr
        if name not in INSTRUMENTED_WIDGETS:
            return node

        # Find trace kwarg if present
        trace_kw = None
        for kw in node.keywords:
            if kw.arg == "trace":
                trace_kw = kw
                break

        if self.mode == "assign":
            if trace_kw is None:
                trace_id = f"WID_{self.counter:04d}"
                self.counter += 1
                node.keywords.append(
                    ast.keyword(arg="trace", value=ast.Constant(trace_id))
                )
                self.added += 1
                self.modified = True

        elif self.mode == "renumber":
            trace_id = f"WID_{self.counter:04d}"
            self.counter += 1
            if trace_kw is None:
                node.keywords.append(
                    ast.keyword(arg="trace", value=ast.Constant(trace_id))
                )
            else:
                trace_kw.value = ast.Constant(trace_id)
            self.added += 1
            self.modified = True

        elif self.mode == "clear":
            # We keep the required param, but neutralise its value.
            neutral = ast.Constant("WID_0000")
            if trace_kw is None:
                node.keywords.append(ast.keyword(arg="trace", value=neutral))
            else:
                trace_kw.value = neutral
            self.added += 1
            self.modified = True

        return node


def instrument_file(
    path: Path, mode: str, counter_start: int, dry_run: bool
) -> Tuple[int, int]:
    """
    Instrument a single .py file.

    Returns:
        (new_counter, modified_calls_count)
    """
    # Never touch the widget implementation itself – that must be edited manually
    if path.name == "widgets.py":
        return counter_start, 0

    try:
        original_src = path.read_text(encoding="utf-8")
    except Exception:
        return counter_start, 0

    try:
        tree = ast.parse(original_src, filename=str(path))
    except SyntaxError as exc:
        print(f"[WARN] Skipping {path} (syntax error BEFORE): {exc}")
        return counter_start, 0

    inst = WidgetTraceInstrumenter(mode=mode, counter_start=counter_start)
    new_tree = inst.visit(tree)

    if not inst.modified:
        return counter_start, 0

    # Unparse to source string
    try:
        new_src = ast.unparse(new_tree)
    except Exception as exc:
        print(f"[WARN] Could not unparse {path}: {exc!r}")
        # no changes applied, counter stays as before
        return counter_start, 0

    # SAFETY CHECK: does the new code still parse?
    try:
        ast.parse(new_src, filename=str(path))
    except SyntaxError as exc:
        print(
            f"[ERROR] New source for {path} has SyntaxError, NOT writing file.\n"
            f"        Reason: {exc}"
        )
        # revert counter – nothing was actually persisted
        return counter_start, 0

    if dry_run:
        print(f"[DRY-RUN] {path} -> modified {inst.added} widget calls")
    else:
        path.write_text(new_src, encoding="utf-8")
        print(f"[OK] {path} -> modified {inst.added} widget calls")

    # Only now (after successful parse) we advance the global counter
    return inst.counter, inst.added


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--root",
        type=str,
        default=".",
        help="Project root (default: current directory)",
    )
    parser.add_argument(
        "--mode",
        type=str,
        choices=["assign", "renumber", "clear"],
        default="assign",
        help="How to treat trace IDs (default: assign).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Only analyse and report, do not modify files.",
    )
    args = parser.parse_args()

    root = Path(args.root).resolve()
    if not root.exists():
        print(f"Root does not exist: {root}")
        raise SystemExit(1)

    print(f"Root: {root}")
    print(f"Mode: {args.mode}")
    print(f"Dry run: {args.dry_run}")

    # For assign mode, we want to continue numbering after the maximum existing ID.
    if args.mode == "assign":
        max_existing = detect_max_wid(root)
        if max_existing:
            print(f"Existing max WID: WID_{max_existing:04d}")
        else:
            print("No existing WID_#### found.")
        counter = max_existing + 1 if max_existing > 0 else 1
    else:
        # For renumber / clear we always start from WID_0001 (or neutral).
        counter = 1

    print(f"Starting counter: WID_{counter:04d}")

    total_modified = 0
    for path in iter_py_files(root):
        counter, added = instrument_file(path, args.mode, counter, args.dry_run)
        total_modified += added

    print(
        f"Done. Modified {total_modified} widget call(s). "
        f"Final counter = WID_{counter - 1:04d}"
    )


if __name__ == "__main__":
    main()
