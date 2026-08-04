#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path


def patch_editor_support(repo: Path) -> None:
    path = repo / "ankieterm_blocks" / "editor_support.py"
    text = path.read_text(encoding="utf-8")

    import_marker = "import pandas as pd\n\nfrom .models import PortSpec\n"
    import_replacement = (
        "import pandas as pd\n\n"
        "from .arrow_display import prepare_arrow_safe_frame\n"
        "from .models import PortSpec\n"
    )
    if "from .arrow_display import prepare_arrow_safe_frame" not in text:
        if import_marker not in text:
            raise SystemExit("Could not add the Arrow display import safely.")
        text = text.replace(import_marker, import_replacement, 1)
        print("CHANGED: editor_support Arrow display import")
    else:
        print("UNCHANGED: editor_support Arrow display import")

    old_function = '''def dataframe_for_display(frame: pd.DataFrame) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    """Create a shallow display copy with unique labels and an alias report.

    The source dataframe is never mutated.  Returned aliases describe only the
    columns that had to be renamed for Streamlit/PyArrow rendering.
    """

    original = [str(column) for column in frame.columns]
    unique = unique_column_names(original)
    aliases = [
        {"position": index, "original": old, "display": new}
        for index, (old, new) in enumerate(zip(original, unique, strict=True))
        if old != new
    ]
    if not aliases:
        return frame, []
    rendered = frame.copy(deep=False)
    rendered.columns = unique
    return rendered, aliases
'''
    new_function = '''def dataframe_for_display(frame: pd.DataFrame) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    """Create a PyArrow-safe display copy without mutating business data.

    Duplicate labels receive deterministic aliases.  Heterogeneous object
    columns are normalised only in the presentation copy, so Streamlit never
    has to guess one Arrow type for values such as text, integers, bytes,
    dictionaries and lists stored in the same column.
    """

    rendered, diagnostics = prepare_arrow_safe_frame(frame)
    return rendered, list(diagnostics.get("column_aliases") or [])
'''
    if old_function in text:
        text = text.replace(old_function, new_function, 1)
        print("CHANGED: dataframe_for_display now covers mixed Arrow types")
    elif "rendered, diagnostics = prepare_arrow_safe_frame(frame)" in text:
        print("UNCHANGED: dataframe_for_display Arrow normalisation")
    else:
        raise SystemExit("Could not replace dataframe_for_display safely.")

    path.write_text(text, encoding="utf-8", newline="\n")



def patch_ui_init(repo: Path) -> None:
    path = repo / "ui" / "__init__.py"
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    legacy = (
        "\n# Install the read-only Arrow presentation guard before any panel renders.\n"
        "from .dataframe_display import (\n"
        "    install_streamlit_dataframe_guard as _install_streamlit_dataframe_guard,\n"
        ")\n\n"
        "_install_streamlit_dataframe_guard()\n"
        "del _install_streamlit_dataframe_guard\n"
    )
    text = text.replace(legacy, "").strip()
    if text and "install_streamlit_dataframe_guard" in text:
        raise SystemExit("Could not remove the legacy UI package side effect safely.")
    canonical = (
        '\"\"\"Ankieterm user-interface package.\n\n'
        "Runtime presentation guards are installed explicitly by the application kernel.\n"
        '\"\"\"\n'
    )
    if text and text != canonical.strip():
        canonical = text.rstrip() + "\n"
    if path.is_file() and path.read_text(encoding="utf-8") == canonical:
        print("UNCHANGED: side-effect-free UI package initialiser")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(canonical, encoding="utf-8", newline="\n")
    print("CHANGED: side-effect-free UI package initialiser")


def patch_kernel_bootstrap(repo: Path) -> None:
    path = repo / "core" / "kernel.py"
    text = path.read_text(encoding="utf-8")

    import_line = "from ui.dataframe_display import install_streamlit_dataframe_guard\n"
    if import_line not in text:
        marker = "from ui.theme_loader import"
        position = text.find(marker)
        if position < 0:
            raise SystemExit("Could not locate the UI theme-loader import safely.")
        text = text[:position] + import_line + text[position:]
        print("CHANGED: explicit dataframe-guard import in AppKernel")
    else:
        print("UNCHANGED: explicit dataframe-guard import in AppKernel")

    call = "        install_streamlit_dataframe_guard(st_module=st)\n"
    if call not in text:
        marker = "        self._apply_theme()\n"
        position = text.find(marker)
        if position < 0:
            raise SystemExit("Could not locate AppKernel theme application safely.")
        page_config_position = text.rfind("        st.set_page_config(", 0, position)
        if page_config_position < 0:
            raise SystemExit("Could not locate st.set_page_config before rendering.")
        insertion = (
            "        # Explicit bootstrap: package imports remain side-effect free.\n"
            "        install_streamlit_dataframe_guard(st_module=st)\n\n"
        )
        text = text[:position] + insertion + text[position:]
        print("CHANGED: explicit dataframe guard before theme and panel rendering")
    else:
        print("UNCHANGED: explicit dataframe guard before rendering")

    path.write_text(text, encoding="utf-8", newline="\n")


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: patch_arrow_safe_display.py REPO")
    repo = Path(sys.argv[1]).resolve()
    patch_editor_support(repo)
    patch_ui_init(repo)
    patch_kernel_bootstrap(repo)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
