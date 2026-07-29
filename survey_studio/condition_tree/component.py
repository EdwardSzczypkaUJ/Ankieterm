"""Streamlit adapter for the staged rich condition-tree component.

The browser keeps edits locally until the user presses **Apply changes**.  This
is intentionally different from the upstream ``streamlit-condition-tree``
behaviour, which calls ``Streamlit.setComponentValue`` on every keystroke and
therefore forces a full Streamlit rerun while a rule is still being edited.

The complete RAQB JSON remains the lossless model used by Tree, SQL, Value
Explorer and natural-language views.  The upstream package is retained only as
an emergency fallback when the bundled staged frontend is unavailable.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from core.i18n import _tr

from .tree import ensure_tree, plain_value, tree_signature, tree_to_component_wire

_FRONTEND_BUILD = Path(__file__).resolve().parent / "frontend" / "build"
if (_FRONTEND_BUILD / "index.html").is_file():
    _staged_condition_tree = components.declare_component(
        "stage_a_condition_tree",
        path=str(_FRONTEND_BUILD),
    )
else:  # pragma: no cover - protected by packaging tests
    _staged_condition_tree = None

try:  # emergency compatibility fallback
    from streamlit_condition_tree import condition_tree as _upstream_condition_tree
except Exception as exc:  # pragma: no cover - exercised by minimal installations
    _upstream_condition_tree = None
    _IMPORT_ERROR = exc
else:
    _IMPORT_ERROR = None


def staged_component_available() -> bool:
    """Return whether the bundled non-rerunning frontend is available."""

    return _staged_condition_tree is not None


def component_available() -> bool:
    return staged_component_available() or _upstream_condition_tree is not None


def _config_revision(config: Mapping[str, Any]) -> str:
    payload = json.dumps(config, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_component_config(
    frame: pd.DataFrame,
    *,
    column_labels: Mapping[str, str] | None = None,
    promote_low_cardinality: bool = False,
    select_threshold: int = 80,
) -> dict[str, Any]:
    """Build the RAQB field configuration from a concrete DataFrame.

    The type mapping follows the user's ``config_from_dataframe`` implementation.
    In addition, low-cardinality text columns can be promoted to ``select`` so
    that the original tree exposes operators such as *is one of* using real
    values from the active dataset.  High-cardinality text remains ``text`` and
    therefore keeps contains/starts-with/ends-with operators.
    """

    labels = {str(key): str(value) for key, value in (column_labels or {}).items() if value}
    fields: dict[str, Any] = {}
    for raw_column in frame.columns:
        column = str(raw_column)
        series = frame[raw_column]
        label = labels.get(column, column)
        config: dict[str, Any]

        if pd.api.types.is_bool_dtype(series):
            config = {"label": label, "type": "boolean"}
        elif pd.api.types.is_numeric_dtype(series):
            config = {"label": label, "type": "number"}
            numeric = pd.to_numeric(series, errors="coerce").dropna()
            if not numeric.empty:
                config["fieldSettings"] = {
                    "min": plain_value(numeric.min()),
                    "max": plain_value(numeric.max()),
                }
        elif pd.api.types.is_datetime64_any_dtype(series):
            config = {"label": label, "type": "datetime"}
        else:
            unique = series.dropna().drop_duplicates()
            is_category = isinstance(series.dtype, pd.CategoricalDtype)
            use_select = is_category or (
                promote_low_cardinality and 0 < len(unique) <= max(2, int(select_threshold))
            )
            if use_select:
                values = [plain_value(value) for value in unique.tolist()]
                values = sorted(values, key=lambda value: str(value).casefold())
                config = {
                    "label": label,
                    "type": "select",
                    "fieldSettings": {
                        "listValues": [
                            {"value": value, "title": str(value)}
                            for value in values
                        ]
                    },
                }
            else:
                config = {"label": label, "type": "text"}
        fields[column] = config
    return {"fields": fields}


class ConditionTreeComponent:
    """Render the rich tree while keeping uncommitted edits in the browser."""

    def __init__(self, config: dict[str, Any]):
        self.config = deepcopy(config)

    def _render_staged(
        self,
        seed: dict[str, Any],
        *,
        key: str,
        min_height: int,
        rendered_placeholder: str,
    ) -> dict[str, Any]:
        field_types = {
            str(field): str(definition.get("type") or "text")
            for field, definition in self.config.get("fields", {}).items()
            if isinstance(definition, Mapping)
        }
        seed_revision = tree_signature(seed)
        config_revision = _config_revision(self.config)
        result = _staged_condition_tree(
            config=deepcopy(self.config),
            return_type="sql",
            tree=tree_to_component_wire(seed, field_types=field_types),
            min_height=min_height,
            placeholder=rendered_placeholder,
            always_show_buttons=True,
            labels={
                "apply": _tr("Apply changes"),
                "reset": _tr("Discard draft changes"),
                "clear": _tr("Clear draft"),
                "unsaved": _tr("Unapplied changes"),
                "applied": _tr("The visual tree matches the applied filter"),
            },
            seed_revision=seed_revision,
            config_revision=config_revision,
            # The internal component key is intentionally different from the
            # Python-side state key used by the old adapter.
            key=f"_{key}",
            default=None,
        )
        if (
            isinstance(result, (list, tuple))
            and result
            and isinstance(result[0], dict)
        ):
            metadata = result[2] if len(result) > 2 and isinstance(result[2], Mapping) else {}
            # Streamlit returns the last value emitted by a component before the
            # browser receives new arguments.  A commit made for an older seed
            # must never overwrite a filter that has just been replaced through
            # SQL, natural language, Value Explorer or a saved definition.
            if (
                str(metadata.get("seed_revision") or "") != seed_revision
                or str(metadata.get("config_revision") or "") != config_revision
            ):
                return seed
            current = ensure_tree(result[0])
            st.session_state[key] = current
            return current
        return seed

    def _render_upstream_fallback(
        self,
        seed: dict[str, Any],
        *,
        key: str,
        min_height: int,
        rendered_placeholder: str,
    ) -> dict[str, Any]:
        if _upstream_condition_tree is None:
            st.error(
                _tr(
                    "The condition-tree frontend is unavailable. Reinstall the full application package. Details: {error}",
                    error=_IMPORT_ERROR,
                )
            )
            return seed

        field_types = {
            str(field): str(definition.get("type") or "text")
            for field, definition in self.config.get("fields", {}).items()
            if isinstance(definition, Mapping)
        }
        _upstream_condition_tree(
            deepcopy(self.config),
            return_type="sql",
            tree=tree_to_component_wire(seed, field_types=field_types),
            min_height=min_height,
            placeholder=rendered_placeholder,
            always_show_buttons=True,
            key=key,
        )
        current = st.session_state.get(key)
        return ensure_tree(current if isinstance(current, dict) else seed)

    def render(
        self,
        seed_tree: dict[str, Any] | None,
        *,
        key: str,
        min_height: int = 600,
        placeholder: str | None = None,
    ) -> dict[str, Any]:
        seed = ensure_tree(seed_tree)
        rendered_placeholder = placeholder or _tr("(Empty condition tree)")
        if staged_component_available():
            return self._render_staged(
                seed,
                key=key,
                min_height=min_height,
                rendered_placeholder=rendered_placeholder,
            )
        return self._render_upstream_fallback(
            seed,
            key=key,
            min_height=min_height,
            rendered_placeholder=rendered_placeholder,
        )


__all__ = [
    "ConditionTreeComponent",
    "build_component_config",
    "component_available",
    "staged_component_available",
]
