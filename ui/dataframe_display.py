"""Central Streamlit guard for Arrow-safe read-only table presentation."""

from __future__ import annotations

from functools import wraps
from typing import Any

from ankieterm_blocks.arrow_display import arrow_safe_display_value

_GUARD_MARKER = "_ankieterm_arrow_display_guard"


def _wrap_module_callable(module: Any, name: str) -> bool:
    original = getattr(module, name, None)
    if not callable(original) or getattr(original, _GUARD_MARKER, False):
        return False

    @wraps(original)
    def guarded(data: Any = None, *args: Any, **kwargs: Any) -> Any:
        return original(arrow_safe_display_value(data), *args, **kwargs)

    setattr(guarded, _GUARD_MARKER, True)
    guarded.__dict__["_ankieterm_original"] = original
    setattr(module, name, guarded)
    return True


def _wrap_delta_generator_method(delta_generator_class: Any, name: str) -> bool:
    original = getattr(delta_generator_class, name, None)
    if not callable(original) or getattr(original, _GUARD_MARKER, False):
        return False

    @wraps(original)
    def guarded(self: Any, data: Any = None, *args: Any, **kwargs: Any) -> Any:
        return original(self, arrow_safe_display_value(data), *args, **kwargs)

    setattr(guarded, _GUARD_MARKER, True)
    guarded.__dict__["_ankieterm_original"] = original
    setattr(delta_generator_class, name, guarded)
    return True


def install_streamlit_dataframe_guard(
    st_module: Any | None = None,
    delta_generator_class: Any | None = None,
) -> dict[str, bool]:
    """Install an idempotent guard around read-only Streamlit table methods.

    ``st.data_editor`` is deliberately not monkey-patched because its returned
    dataframe participates in business configuration.  Display-only editors
    can call :func:`safe_data_editor` explicitly.
    """

    if st_module is None:
        try:
            import streamlit as st_module  # type: ignore[no-redef]
        except ModuleNotFoundError:
            return {"dataframe": False, "table": False, "delta_generator": False}

    if delta_generator_class is None:
        try:
            from streamlit.delta_generator import DeltaGenerator

            delta_generator_class = DeltaGenerator
        except (ImportError, AttributeError):
            delta_generator_class = None

    result = {
        "dataframe": _wrap_module_callable(st_module, "dataframe"),
        "table": _wrap_module_callable(st_module, "table"),
        "delta_generator": False,
    }
    if delta_generator_class is not None:
        changed = False
        for name in ("dataframe", "table"):
            changed = _wrap_delta_generator_method(delta_generator_class, name) or changed
        result["delta_generator"] = changed
    return result


def safe_dataframe(data: Any = None, *args: Any, **kwargs: Any) -> Any:
    """Render a read-only table through the same Arrow-safe conversion."""

    import streamlit as st

    return st.dataframe(arrow_safe_display_value(data), *args, **kwargs)


def safe_data_editor(data: Any = None, *args: Any, **kwargs: Any) -> Any:
    """Use Arrow-safe values in an explicitly display-oriented data editor.

    Callers must not use this helper when preserving heterogeneous Python cell
    types in the editor return value is part of the business contract.
    """

    import streamlit as st

    return st.data_editor(arrow_safe_display_value(data), *args, **kwargs)


__all__ = [
    "install_streamlit_dataframe_guard",
    "safe_dataframe",
    "safe_data_editor",
]
