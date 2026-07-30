"""Project-scoped filter workspace using the user's rich RAQB condition tree.

The uploaded ``25.12.28-02`` implementation is the foundation of this module:
its condition-tree component, AST, SQL parser, SQL generator and DataFrame
evaluator are integrated as one lossless model.  Value Explorer, SQL, natural
language/speech and saved filters are interchangeable projections of that same
RAQB document; no second simplified visual tree is maintained.
"""

from __future__ import annotations

import inspect
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from core.i18n import _tr
from core.telemetry import emit, set_object_status
from survey_studio.condition_tree import (
    ConditionTreeComponent,
    add_rule,
    add_value_selection,
    build_component_config,
    condition_fields,
    empty_tree,
    ensure_tree,
    first_rule,
    iter_groups,
    normalize_sql_identifiers,
    remap_tree_fields,
    sql_to_tree,
    staged_component_available,
    tree_counts,
    tree_signature,
    tree_to_mask,
    tree_to_natural,
    tree_to_select,
    tree_to_sql,
)
from survey_studio.condition_tree.bridge import filter_group_to_tree, tree_to_filter_group
from survey_studio.domain import FilterGroup, FilterOperator
from survey_studio.profiling import ProfilingService


@dataclass(slots=True)
class FilterPreview:
    """Validated preview retained for API compatibility with earlier releases."""

    group: FilterGroup
    frame: pd.DataFrame
    sql: str
    errors: list[str]


SetSelection = Callable[[pd.DataFrame, str, dict[str, Any]], None]
ProfileGetter = Callable[[], dict[str, Any]]
KeyFactory = Callable[[str], str]

_NULL_OPERATORS = {FilterOperator.IS_NULL.value, FilterOperator.NOT_NULL.value}
_MULTI_OPERATORS = {FilterOperator.IN.value, FilterOperator.NOT_IN.value}
_RANGE_OPERATORS = {FilterOperator.BETWEEN.value, FilterOperator.NOT_BETWEEN.value}


def _python_scalar(value: Any) -> Any:
    if value is None:
        return None
    if hasattr(value, "item"):
        try:
            value = value.item()
        except Exception:
            pass
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    return value


def _json_default(value: Any) -> Any:
    value = _python_scalar(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    try:
        if pd.isna(value):
            return None
    except Exception:
        pass
    return str(value)


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [_python_scalar(item) for item in value]
    if isinstance(value, str):
        return [
            item.strip()
            for item in value.replace("\r", "").replace("\n", ",").split(",")
            if item.strip()
        ]
    return [_python_scalar(value)]


def _safe_unique(series: pd.Series, *, limit: int = 500) -> list[Any]:
    values: list[Any] = []
    for value in series.dropna().drop_duplicates().head(limit).tolist():
        scalar = _python_scalar(value)
        try:
            hash(scalar)
        except Exception:
            scalar = str(scalar)
        values.append(scalar)
    return values


def _is_filter_only_sql(query: str) -> bool:
    """Return whether SQL is losslessly representable by a row-filter tree."""

    text = re.sub(r"--[^\n]*|/\*.*?\*/", " ", str(query or ""), flags=re.DOTALL).strip().rstrip(";")
    if not text:
        return False
    if not re.match(r"(?is)^\s*(?:select|with)\b", text):
        return True
    if re.match(r"(?is)^\s*with\b", text):
        return False
    if re.search(
        r"(?is)\b(?:distinct|join|group\s+by|having|order\s+by|limit|offset|union|intersect|except)\b",
        text,
    ):
        return False
    match = re.match(r'(?is)^\s*select\s+(.*?)\s+from\s+(?:"data"|`data`|data)\b', text)
    if not match:
        return False
    projection = re.sub(r"\s+", "", match.group(1)).casefold()
    return projection in {"*", '"data".*', "`data`.*", "data.*"}


def validate_filter(group: FilterGroup, frame: pd.DataFrame) -> list[str]:
    """Validate the backward-compatible FilterGroup projection."""

    errors: list[str] = []

    def walk(node: FilterGroup, path: str) -> None:
        for index, condition in enumerate(node.conditions, start=1):
            location = f"{path}.{index}"
            if condition.column not in frame.columns:
                errors.append(
                    _tr(
                        "Condition {location}: column {column} does not exist.",
                        location=location,
                        column=condition.column,
                    )
                )
                continue
            operator = str(condition.operator)
            if operator in _NULL_OPERATORS:
                continue
            if operator in _MULTI_OPERATORS and not _as_list(condition.value):
                errors.append(_tr("Condition {location}: select at least one value.", location=location))
            elif operator in _RANGE_OPERATORS and (
                condition.value in {None, ""} or condition.value_to in {None, ""}
            ):
                errors.append(_tr("Condition {location}: provide both range boundaries.", location=location))
            elif operator not in _MULTI_OPERATORS | _RANGE_OPERATORS and condition.value in {None, ""}:
                errors.append(_tr("Condition {location}: provide a value.", location=location))

            series = frame[condition.column]
            values = _as_list(condition.value) if operator in _MULTI_OPERATORS else [condition.value]
            if operator in _RANGE_OPERATORS:
                values.append(condition.value_to)
            if pd.api.types.is_numeric_dtype(series):
                invalid = [
                    value
                    for value in values
                    if value not in {None, ""}
                    and pd.isna(pd.to_numeric(pd.Series([value]), errors="coerce").iloc[0])
                ]
                if invalid:
                    errors.append(_tr("Condition {location}: value is not a valid number.", location=location))
            if pd.api.types.is_datetime64_any_dtype(series):
                invalid = [
                    value
                    for value in values
                    if value not in {None, ""} and pd.isna(pd.to_datetime(value, errors="coerce"))
                ]
                if invalid:
                    errors.append(_tr("Condition {location}: value is not a valid date.", location=location))
        for index, child in enumerate(node.groups, start=1):
            walk(child, f"{path}.{index}")

    walk(group, "1")
    return errors


def build_preview(studio: Any, frame: pd.DataFrame, tree: dict[str, Any]) -> FilterPreview:
    """Execute either a RAQB tree or a legacy tree through the supplied engine."""

    normalized = ensure_tree(tree)
    errors: list[str] = []
    unknown = sorted(condition_fields(normalized) - {str(column) for column in frame.columns})
    if unknown:
        errors.append(_tr("The filter uses unknown columns: {columns}", columns=", ".join(unknown)))
    try:
        sql = tree_to_select(normalized)
    except Exception as exc:
        sql = ""
        errors.append(str(exc))
    try:
        group = tree_to_filter_group(normalized)
    except Exception:
        group = FilterGroup()
    if errors:
        return FilterPreview(group, frame.iloc[0:0].copy(), sql, errors)
    try:
        selected = frame.loc[tree_to_mask(frame, normalized)].copy()
    except Exception as exc:
        errors.append(str(exc))
        selected = frame.iloc[0:0].copy()
    return FilterPreview(group, selected, sql, errors)


class RichFilterWorkspace:
    """Render the original rich tree and synchronize all alternate builders."""

    def __init__(
        self,
        *,
        studio: Any,
        dataset_id: str,
        frame: pd.DataFrame,
        key: KeyFactory,
        set_selection: SetSelection,
        get_profile: ProfileGetter,
        column_labels: Mapping[str, str] | None = None,
        column_aliases: Mapping[str, str] | None = None,
        assistance_mode: str = "ai_preferred",
    ) -> None:
        self.studio = studio
        self.dataset_id = dataset_id
        self.frame = frame
        self.key = key
        self.set_selection = set_selection
        self.get_profile = get_profile
        self.columns = [str(column) for column in frame.columns]
        self.column_labels = {str(name): str(label) for name, label in (column_labels or {}).items() if label}
        self.column_aliases = {str(name): str(target) for name, target in (column_aliases or {}).items() if name and target}
        normalized_mode = str(assistance_mode or "manual").strip().casefold()
        self.assistance_mode = normalized_mode if normalized_mode in {"manual", "local", "ai_preferred", "ai_required"} else "manual"

        # Keep the historical state names so existing sessions migrate in place.
        self.tree_key = key("builder.tree")
        self.sql_key = key("builder.sql")
        self.sql_editor_revision_key = key("builder.sql_editor_revision")
        self.component_revision_key = key("builder.condition_tree_revision")
        self.value_editor_revision_key = key("builder.value_editor_revision")
        self.value_seed_key = key("builder.value_explorer_seed")
        self.natural_description_key = key("builder.natural_description")
        self.origin_key = key("builder.origin")
        self.signature_key = key("builder.signature")
        self.pending_tree_key = key("builder.pending_tree")
        self.pending_sql_key = key("builder.pending_sql")
        self.pending_origin_key = key("builder.pending_origin")
        self.pending_apply_key = key("builder.pending_apply_selection")
        self.component_draft_key = key("builder.condition_tree_draft")
        # Recent canonical signatures are retained because the browser-side
        # condition-tree component can emit a delayed callback from an older
        # mount.  A small history lets us reject more than just the immediately
        # previous tree without confusing a genuine user edit with stale data.
        self.component_stale_signature_key = key("builder.condition_tree_stale_signature")
        self.component_stale_retry_key = key("builder.condition_tree_stale_retry")
        self.message_key = key("builder.message")
        self.assistance_outcome_key = key("builder.assistance_outcome")
        # A visual-tree commit must never interrupt handlers rendered later in
        # the page (SQL, NL, Value Explorer, saved filters).  Custom component
        # values are therefore collected during the tree tab and committed only
        # after every alternate input route had a chance to run.
        self._deferred_visual_tree: dict[str, Any] | None = None
        self._alternate_action_attempted = False
        self._ensure_state()

    @property
    def tree(self) -> dict[str, Any]:
        normalized = ensure_tree(st.session_state.get(self.tree_key))
        st.session_state[self.tree_key] = normalized
        return normalized

    def _remap_tree(self, tree: Any) -> dict[str, Any]:
        remapped, changes = remap_tree_fields(
            tree,
            self.column_aliases,
            valid_fields=set(self.columns),
        )
        resolved = [item for item in changes if item.get("new")]
        unresolved = [item for item in changes if not item.get("new")]
        if resolved:
            emit(
                "filter.columns.remapped",
                message="Historical filter fields were adapted to the current schema mapping.",
                level="SUCCESS",
                source="filter_workspace",
                object_type="dataset",
                object_id=self.dataset_id,
                tag="filter-schema-sync",
                payload={"changes": resolved[:50], "change_count": len(resolved)},
            )
        if unresolved:
            st.session_state[self.message_key] = {
                "level": "warning",
                "text": _tr(
                    "Some filter fields no longer exist in the selected mapped dataset. Review the highlighted condition tree before applying it."
                ),
            }
        return remapped

    def _component_config(self) -> dict[str, Any]:
        promote = bool(st.session_state.get(self.key("builder.promote_low_cardinality"), False))
        config = build_component_config(
            self.frame,
            column_labels=self.column_labels,
            promote_low_cardinality=promote,
        )

        # A low-cardinality text column is normally rendered as a select field.
        # If an imported SQL/tree uses a free-text or relational operator on it,
        # keep that rule editable by demoting only that field back to text.
        select_operators = {
            "select_equals",
            "select_not_equals",
            "select_any_in",
            "select_not_any_in",
            "is_null",
            "is_not_null",
        }

        def walk(node: Mapping[str, Any]) -> None:
            if node.get("type") == "rule":
                properties = node.get("properties") if isinstance(node.get("properties"), Mapping) else {}
                field = str(properties.get("field") or "")
                operator = str(properties.get("operator") or "")
                field_config = config.get("fields", {}).get(field)
                if (
                    isinstance(field_config, dict)
                    and field_config.get("type") == "select"
                    and operator
                    and operator not in select_operators
                ):
                    config["fields"][field] = {
                        "label": field_config.get("label", field),
                        "type": "text",
                    }
                return
            children = node.get("children1") if isinstance(node.get("children1"), Mapping) else {}
            for child in children.values():
                if isinstance(child, Mapping):
                    walk(child)

        walk(self.tree)
        return config

    def _field_types(self) -> dict[str, str]:
        fields = self._component_config().get("fields", {})
        return {
            str(field): str(config.get("type") or "text")
            for field, config in fields.items()
            if isinstance(config, Mapping)
        }

    @staticmethod
    def _planner_accepts_keyword(planner: Callable[..., Any], keyword: str) -> bool:
        """Return whether a planner supports a keyword without executing it.

        Third-party and older test providers may implement ``plan_filter`` or
        ``plan_sql`` without the newer ``require_ai`` keyword. The built-in
        SurveyAI still receives the strict-mode flag.
        """

        try:
            parameters = inspect.signature(planner).parameters.values()
        except (TypeError, ValueError):
            return True
        return any(
            parameter.name == keyword or parameter.kind is inspect.Parameter.VAR_KEYWORD
            for parameter in parameters
        )

    def _call_ai_planner(
        self,
        planner_name: str,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        """Call a modern or legacy planner without masking real TypeErrors."""

        planner = getattr(self.studio.ai, planner_name)
        call_kwargs = dict(kwargs)
        if (
            "require_ai" in call_kwargs
            and not self._planner_accepts_keyword(planner, "require_ai")
        ):
            call_kwargs.pop("require_ai", None)
        try:
            return planner(*args, **call_kwargs)
        except TypeError as exc:
            message = str(exc)
            if (
                "require_ai" in call_kwargs
                and "require_ai" in message
                and ("unexpected keyword" in message or "invalid keyword" in message)
            ):
                retry_kwargs = dict(call_kwargs)
                retry_kwargs.pop("require_ai", None)
                return planner(*args, **retry_kwargs)
            raise

    def _planner_outcome(self, operation: str) -> dict[str, Any]:
        """Read SurveyAI outcome metadata without requiring it on adapters."""

        outcomes = getattr(self.studio.ai, "last_operation_outcome", None)
        if isinstance(outcomes, Mapping):
            item = outcomes.get(operation)
            if isinstance(item, Mapping):
                return dict(item)
        source = "local" if getattr(self.studio.ai, "available", None) is False else "ai"
        return {"operation": operation, "source": source, "error": ""}

    def _ensure_state(self) -> None:
        st.session_state.setdefault(self.sql_editor_revision_key, 0)
        st.session_state.setdefault(self.component_revision_key, 0)
        st.session_state.setdefault(self.value_editor_revision_key, 0)

        pending = st.session_state.pop(self.pending_tree_key, None)
        pending_sql = st.session_state.pop(self.pending_sql_key, None)
        pending_origin = str(st.session_state.pop(self.pending_origin_key, "") or "")
        pending_apply = bool(st.session_state.pop(self.pending_apply_key, True))
        if pending is not None:
            self._synchronize_tree(
                self._remap_tree(ensure_tree(pending)),
                origin=pending_origin or "external",
                preserve_sql=str(pending_sql) if pending_sql is not None else None,
                remount_component=True,
                apply_selection=pending_apply,
            )
            return

        tree = self._remap_tree(ensure_tree(st.session_state.get(self.tree_key)))
        st.session_state[self.tree_key] = tree
        st.session_state.setdefault(self.sql_key, tree_to_select(tree))
        st.session_state.setdefault(
            self.natural_description_key,
            tree_to_natural(tree, column_labels=self.column_labels),
        )
        st.session_state.setdefault(self.signature_key, tree_signature(tree))
        st.session_state.setdefault(self.origin_key, "tree")
        if self.value_seed_key not in st.session_state:
            self._prime_value_explorer(tree, bump_revision=False)

    def _flash(self) -> None:
        message = st.session_state.pop(self.message_key, None)
        if not isinstance(message, dict):
            return
        level = str(message.get("level") or "info")
        text = str(message.get("text") or "")
        getattr(st, level if level in {"success", "warning", "error", "info"} else "info")(text)

    def _queue_tree_sync(
        self,
        tree: dict[str, Any],
        *,
        origin: str,
        text: str,
        level: str = "success",
        preserve_sql: str | None = None,
        apply_selection: bool = True,
    ) -> None:
        normalized = self._remap_tree(ensure_tree(tree))

        # Apply the business selection before st.rerun(). Streamlit AppTest and
        # a real browser both treat rerun as an execution boundary; deferring
        # set_selection until the next pass made AI/SQL appear successful while
        # downstream modules still held the old selection.
        selection_applied_immediately = False
        if apply_selection:
            selection_applied_immediately = self._apply_tree(
                notify=False,
                tree=normalized,
                sql_override=preserve_sql,
            )

        st.session_state[self.pending_tree_key] = normalized
        st.session_state[self.pending_origin_key] = origin
        # A failed immediate preview may still be retried on the synchronized
        # pass; a successful one must not duplicate callbacks/events.
        st.session_state[self.pending_apply_key] = bool(
            apply_selection and not selection_applied_immediately
        )
        if preserve_sql is None:
            st.session_state.pop(self.pending_sql_key, None)
        else:
            st.session_state[self.pending_sql_key] = preserve_sql
        st.session_state[self.message_key] = {"level": level, "text": text}
        rules, groups, depth = tree_counts(normalized)
        emit(
            "filter.views.synchronize",
            message="Filter views were queued for synchronization.",
            level="SUCCESS" if level == "success" else ("WARNING" if level == "warning" else "INFO"),
            source="filter_workspace",
            object_type="dataset",
            object_id=self.dataset_id,
            tag="filter-sync",
            payload={
                "origin": origin,
                "condition_count": rules,
                "group_count": groups,
                "depth": depth,
                "preserved_sql": preserve_sql is not None,
                "selection_applied_immediately": selection_applied_immediately,
            },
        )
        st.rerun()

    def _synchronize_tree(
        self,
        tree: dict[str, Any],
        *,
        origin: str,
        preserve_sql: str | None = None,
        remount_component: bool,
        apply_selection: bool = True,
    ) -> None:
        previous = ensure_tree(st.session_state.get(self.tree_key))
        previous_signature = tree_signature(previous)
        normalized = self._remap_tree(ensure_tree(tree))
        normalized_signature = tree_signature(normalized)
        st.session_state[self.tree_key] = normalized
        st.session_state[self.sql_key] = preserve_sql if preserve_sql is not None else tree_to_select(normalized)
        st.session_state[self.sql_editor_revision_key] = int(
            st.session_state.get(self.sql_editor_revision_key, 0)
        ) + 1
        st.session_state[self.natural_description_key] = tree_to_natural(
            normalized,
            column_labels=self.column_labels,
        )
        st.session_state[self.signature_key] = normalized_signature
        st.session_state[self.origin_key] = origin
        self._prime_value_explorer(normalized)
        if remount_component:
            # The third-party React component may emit delayed callbacks from
            # more than one old mount.  Keep a bounded signature history so none
            # of them can restore a filter that was active before NL/SQL/Value
            # Explorer synchronization.
            stale_raw = st.session_state.get(self.component_stale_signature_key, [])
            if isinstance(stale_raw, str):
                stale_signatures = [stale_raw] if stale_raw else []
            elif isinstance(stale_raw, (list, tuple, set)):
                stale_signatures = [str(item) for item in stale_raw if item]
            else:
                stale_signatures = []
            if previous_signature != normalized_signature and previous_signature:
                stale_signatures.append(previous_signature)
            # Preserve order while deduplicating and keep only recent mounts.
            stale_signatures = list(dict.fromkeys(stale_signatures))[-8:]
            if stale_signatures:
                st.session_state[self.component_stale_signature_key] = stale_signatures
                st.session_state[self.component_stale_retry_key] = {}
            else:
                st.session_state.pop(self.component_stale_signature_key, None)
                st.session_state.pop(self.component_stale_retry_key, None)
            st.session_state.pop(self.component_draft_key, None)
            st.session_state[self.component_revision_key] = int(
                st.session_state.get(self.component_revision_key, 0)
            ) + 1
        rules, groups, depth = tree_counts(normalized)
        set_object_status(
            object_type="dataset",
            object_id=self.dataset_id,
            level="SUCCESS",
            message="The filter tree, SQL, natural-language description and Value Explorer are synchronized.",
            source="filter_workspace",
            tag="filter-synchronized",
            extra={"origin": origin, "conditions": rules, "groups": groups, "depth": depth},
        )
        if apply_selection:
            # Every creation route produces the same active selection.  In
            # previous releases NL/SQL/Value Explorer updated only the preview,
            # while the project silently kept an older selection below it.
            self._apply_tree(notify=False)

    def _synchronize_group(
        self,
        group: FilterGroup | dict[str, Any],
        *,
        origin: str,
        update_tree: bool = True,
        preserve_sql: str | None = None,
        apply_selection: bool = True,
    ) -> None:
        """Compatibility route used by older integrations and late callbacks.

        The method writes only canonical, non-widget state.  It is therefore
        safe even when the SQL editor and condition-tree component have already
        been instantiated in the current Streamlit pass.
        """

        tree = filter_group_to_tree(group, field_types=self._field_types())
        self._synchronize_tree(
            tree,
            origin=origin,
            preserve_sql=preserve_sql,
            remount_component=bool(update_tree),
            apply_selection=apply_selection,
        )

    def _prime_value_explorer(self, tree: dict[str, Any], *, bump_revision: bool = True) -> None:
        compatible = {
            "equal",
            "select_equals",
            "not_equal",
            "select_not_equals",
            "select_any_in",
            "select_not_any_in",
            "is_null",
            "is_not_null",
        }
        match = first_rule(tree, allowed_operators=compatible)
        seed: dict[str, Any] = {}
        if match:
            group_id, properties = match
            value = properties.get("value")
            seed = {
                "column": str(properties.get("field") or ""),
                "target": group_id,
                "selected": _as_list(value),
                "mode": "exclude"
                if str(properties.get("operator") or "") in {"not_equal", "select_not_equals", "select_not_any_in"}
                else "include",
            }
        st.session_state[self.value_seed_key] = seed
        if bump_revision:
            st.session_state[self.value_editor_revision_key] = int(
                st.session_state.get(self.value_editor_revision_key, 0)
            ) + 1

    def _preview(self) -> FilterPreview:
        return build_preview(self.studio, self.frame, self.tree)

    def _apply_tree(
        self,
        preview: FilterPreview | None = None,
        *,
        notify: bool = True,
        tree: dict[str, Any] | None = None,
        sql_override: str | None = None,
    ) -> bool:
        active_tree = self._remap_tree(
            ensure_tree(tree if tree is not None else self.tree)
        )
        preview = preview or build_preview(self.studio, self.frame, active_tree)
        if preview.errors:
            emit(
                "filter.apply.failed",
                message="The filter could not be applied because it contains errors.",
                level="ERROR",
                source="filter_workspace",
                object_type="dataset",
                object_id=self.dataset_id,
                tag="filter-apply",
                payload={"error_count": len(preview.errors), "errors": preview.errors},
            )
            if notify:
                for error in preview.errors:
                    st.error(error)
            return False
        description = tree_to_natural(active_tree, column_labels=self.column_labels)
        effective_sql = str(sql_override or preview.sql or tree_to_select(active_tree))
        definition: dict[str, Any] = {
            "mode": "condition_tree",
            "format": "raqb_condition_tree_v1",
            "tree": active_tree,
            "sql": effective_sql,
            "where": tree_to_sql(active_tree),
            "natural_language": description,
        }
        try:
            definition["filter"] = tree_to_filter_group(active_tree).model_dump(mode="json")
        except Exception:
            pass
        self.set_selection(preview.frame, description, definition)
        rules, groups, depth = tree_counts(active_tree)
        emit(
            "filter.applied",
            message="The condition tree was applied to the dataset.",
            level="SUCCESS",
            source="filter_workspace",
            object_type="dataset",
            object_id=self.dataset_id,
            tag="filter-apply",
            payload={
                "selected_rows": len(preview.frame),
                "rejected_rows": len(self.frame) - len(preview.frame),
                "condition_count": rules,
                "group_count": groups,
                "depth": depth,
            },
        )
        if notify:
            st.success(_tr("The filter selected {count} records.", count=len(preview.frame)))
        return True

    def _render_result_preview(self, preview: FilterPreview) -> None:
        if preview.errors:
            for error in preview.errors:
                st.error(error)
            return
        selected_mask = tree_to_mask(self.frame, self.tree)
        selected_count = int(selected_mask.sum())
        metric1, metric2, metric3 = st.columns(3)
        metric1.metric(_tr("Selected records"), selected_count)
        metric2.metric(_tr("Rejected records"), len(self.frame) - selected_count)
        metric3.metric(_tr("Share"), f"{selected_count / max(len(self.frame), 1):.1%}")

        mode_labels = {
            "accepted": _tr("Accepted records only"),
            "rejected": _tr("Rejected records only"),
            "all": _tr("Accepted and rejected records with status"),
        }
        mode = st.radio(
            _tr("Display mode"),
            options=list(mode_labels),
            format_func=lambda value: mode_labels[value],
            horizontal=False,
            key=self.key("builder.results_mode_v2"),
        )
        limit = 1000
        if mode == "accepted":
            accepted = self.frame.loc[selected_mask].head(limit)
            st.caption(_tr("Showing accepted records that satisfy the current filter."))
            st.dataframe(accepted, width="stretch", hide_index=True)
        elif mode == "rejected":
            rejected = self.frame.loc[~selected_mask].head(limit)
            st.caption(_tr("Showing rejected records that do not satisfy the current filter."))
            st.dataframe(rejected, width="stretch", hide_index=True)
        else:
            shown = self.frame.head(limit).copy()
            shown_mask = selected_mask.iloc[: len(shown)].fillna(False).astype(bool).to_numpy()
            status_column = _tr("Filter result")
            while status_column in shown.columns:
                status_column += " ·"
            accepted_label = f"✓ {_tr('Accepted')}"
            rejected_label = f"✕ {_tr('Rejected')}"
            shown.insert(
                0,
                status_column,
                [accepted_label if accepted else rejected_label for accepted in shown_mask],
            )

            def style_row(row: pd.Series) -> list[str]:
                accepted = str(row.get(status_column, "")).startswith("✓")
                background = (
                    "background-color: rgba(25, 135, 84, 0.18);"
                    if accepted
                    else "background-color: rgba(220, 53, 69, 0.20);"
                )
                return [background] * len(row)

            st.caption(
                _tr(
                    "Every row is marked explicitly: accepted records are green and rejected records are red."
                )
            )
            st.dataframe(shown.style.apply(style_row, axis=1), width="stretch", hide_index=True)

        if len(self.frame) > limit:
            st.caption(_tr("The preview is limited to the first {count} records.", count=limit))

    def _render_condition_tree(self) -> None:
        staged = staged_component_available()
        if staged:
            st.info(
                _tr(
                    "Visual tree edits stay inside the editor and do not rerun Streamlit. "
                    "Press Apply changes in the tree toolbar only when the draft is ready."
                )
            )
        else:
            st.warning(
                _tr(
                    "The staged condition-tree frontend is unavailable, so the compatibility "
                    "component may refresh the page while a rule is being edited."
                )
            )
        st.caption(
            _tr(
                "The rich condition tree supports nested AND/OR groups, group negation, "
                "type-aware operators and direct editing of every node. Only an explicitly "
                "applied draft updates SQL, natural language and the active data selection."
            )
        )
        st.toggle(
            _tr("Use real value lists for low-cardinality text columns"),
            value=False,
            key=self.key("builder.promote_low_cardinality"),
            help=_tr(
                "Enabled: fields with few values use select operators. Disabled: all text "
                "fields retain free-text operators such as contains."
            ),
        )
        config = self._component_config()
        revision = int(st.session_state.get(self.component_revision_key, 0))
        component_key = self.key(f"builder.condition_tree_component.{revision}")
        rendered = ConditionTreeComponent(config).render(self.tree, key=component_key)
        canonical = self.tree
        canonical_signature = tree_signature(canonical)
        rendered_signature = tree_signature(rendered)

        if staged:
            # The bundled frontend sends a value only after the user presses its
            # Apply button. Merely adding/editing a rule never reaches Python and
            # therefore cannot trigger a Streamlit rerun or overwrite the applied
            # filter.  Do not rerun from this point, though: the Tree tab is
            # rendered before the SQL and NL tabs, and an immediate rerun here
            # would swallow a button click made in one of those later tabs.  The
            # explicit visual commit is applied at the very end of ``render``.
            if rendered_signature != canonical_signature:
                self._deferred_visual_tree = ensure_tree(rendered)
            st.session_state.pop(self.component_draft_key, None)
            st.session_state.pop(self.component_stale_signature_key, None)
            st.session_state.pop(self.component_stale_retry_key, None)
        else:
            # Compatibility path for installations that somehow lack the bundled
            # staged frontend. Preserve the older stale-callback guard.
            stale_raw = st.session_state.get(self.component_stale_signature_key, [])
            if isinstance(stale_raw, str):
                stale_signatures = [stale_raw] if stale_raw else []
            elif isinstance(stale_raw, (list, tuple, set)):
                stale_signatures = [str(item) for item in stale_raw if item]
            else:
                stale_signatures = []

            if rendered_signature != canonical_signature:
                if rendered_signature in stale_signatures:
                    retry_raw = st.session_state.get(self.component_stale_retry_key, {})
                    retry_map = dict(retry_raw) if isinstance(retry_raw, Mapping) else {}
                    retries = int(retry_map.get(rendered_signature, 0) or 0)
                    if retries < 2:
                        retry_map[rendered_signature] = retries + 1
                        st.session_state[self.component_stale_retry_key] = retry_map
                        st.session_state[self.component_revision_key] = revision + 1
                        st.rerun()
                else:
                    self._queue_tree_sync(
                        ensure_tree(rendered),
                        origin="tree",
                        text=_tr(
                            "The condition tree was synchronized through the compatibility "
                            "frontend."
                        ),
                        apply_selection=True,
                    )
            else:
                st.session_state.pop(self.component_draft_key, None)
                st.session_state.pop(self.component_stale_signature_key, None)
                st.session_state.pop(self.component_stale_retry_key, None)

        st.caption(
            _tr(
                "The result preview above and every downstream module use the last applied "
                "tree. Unapplied browser-side edits are intentionally excluded."
            )
        )

        if st.button(
            _tr("Reload visual editor from the applied filter"),
            key=self.key("builder.reload_tree_editor"),
            width="stretch",
            help=_tr(
                "Discard any unapplied browser-side draft and load the currently applied "
                "condition tree again."
            ),
        ):
            st.session_state[self.component_revision_key] = revision + 1
            st.rerun()

        if st.button(
            _tr("Clear the applied condition tree"),
            key=self.key("builder.clear_applied_tree"),
            width="stretch",
            help=_tr(
                "Clear the synchronized filter immediately. To clear only the unfinished "
                "draft, use Clear draft inside the tree toolbar."
            ),
        ):
            self._queue_tree_sync(
                empty_tree(),
                origin="tree",
                text=_tr("The applied condition tree was cleared."),
                level="info",
                apply_selection=True,
            )

        preview = build_preview(self.studio, self.frame, canonical)
        if preview.errors:
            with st.expander(_tr("Applied selection preview errors"), expanded=True):
                for error in preview.errors:
                    st.error(error)
        with st.expander(_tr("Applied RAQB tree JSON"), expanded=False):
            st.json(canonical)
        st.download_button(
            _tr("Download applied condition tree JSON"),
            data=json.dumps(canonical, ensure_ascii=False, indent=2, default=_json_default),
            file_name=f"condition_tree_{self.dataset_id}.json",
            mime="application/json",
            key=self.key("builder.download_tree"),
            width="stretch",
        )

    def _render_value_explorer(self) -> None:
        st.caption(
            _tr(
                "Select real values and add them to any group of the same condition tree. The generated SQL and natural-language description update automatically."
            )
        )
        if not self.columns:
            st.info(_tr("The dataset has no columns."))
            return
        revision = int(st.session_state.get(self.value_editor_revision_key, 0))
        namespace = self.key(f"builder.value_editor.{revision}")
        seed = dict(st.session_state.get(self.value_seed_key) or {})

        default_column = str(seed.get("column") or self.columns[0])
        if default_column not in self.columns:
            default_column = self.columns[0]
        column = st.selectbox(
            _tr("Column to explore"),
            options=self.columns,
            index=self.columns.index(default_column),
            format_func=lambda value: self.column_labels.get(value, value),
            key=f"{namespace}.column",
        )
        series = self.frame[column]
        counts = series.value_counts(dropna=False).rename_axis(_tr("Value")).reset_index(name=_tr("Count"))
        st.dataframe(counts.head(500), width="stretch", hide_index=True)

        groups = list(iter_groups(self.tree))
        group_labels = {
            group_id: (_tr("Main group") if not path else _tr("Group {path}", path=label))
            for group_id, label, path, _node in groups
        }
        target_ids = list(group_labels)
        default_target = str(seed.get("target") or (target_ids[0] if target_ids else ""))
        if default_target not in target_ids and target_ids:
            default_target = target_ids[0]
        target = st.selectbox(
            _tr("Target group"),
            options=target_ids,
            index=target_ids.index(default_target) if default_target in target_ids else 0,
            format_func=lambda value: group_labels[value],
            key=f"{namespace}.target",
        )

        mode_labels = {
            "include": _tr("Include selected values"),
            "exclude": _tr("Exclude selected values"),
            "is_null": _tr("Only empty values"),
            "is_not_null": _tr("Only non-empty values"),
        }
        default_mode = str(seed.get("mode") or "include")
        if default_mode not in mode_labels:
            default_mode = "include"
        mode = st.selectbox(
            _tr("Condition type"),
            options=list(mode_labels),
            index=list(mode_labels).index(default_mode),
            format_func=lambda value: mode_labels[value],
            key=f"{namespace}.mode",
        )

        unique = _safe_unique(series, limit=1000)
        defaults = [value for value in _as_list(seed.get("selected")) if value in unique]
        selected: list[Any] = []
        if mode in {"include", "exclude"}:
            selected = st.multiselect(
                _tr("Values"),
                options=unique,
                default=defaults,
                format_func=str,
                key=f"{namespace}.values",
            )
        if st.button(
            _tr("Add Value Explorer condition to tree"),
            type="primary",
            disabled=mode in {"include", "exclude"} and not selected,
            key=f"{namespace}.add",
            width="stretch",
        ):
            try:
                config = self._component_config()
                field_type = str(config.get("fields", {}).get(column, {}).get("type") or "text")
                if mode == "is_null":
                    updated = add_rule(
                        self.tree,
                        field=column,
                        operator="is_null",
                        target_group_id=target,
                    )
                elif mode == "is_not_null":
                    updated = add_rule(
                        self.tree,
                        field=column,
                        operator="is_not_null",
                        target_group_id=target,
                    )
                else:
                    updated = add_value_selection(
                        self.tree,
                        field=column,
                        values=selected,
                        negated=mode == "exclude",
                        target_group_id=target,
                        field_type=field_type,
                    )
                self._queue_tree_sync(
                    updated,
                    origin="value_explorer",
                    text=_tr("The selected values were added to the condition tree and synchronized with SQL and natural language."),
                )
            except Exception as exc:
                st.error(str(exc))

        with st.expander(_tr("SQL generated from Value Explorer / tree"), expanded=False):
            st.code(tree_to_select(self.tree), language="sql")
        with st.expander(_tr("Natural-language interpretation"), expanded=False):
            st.write(tree_to_natural(self.tree, column_labels=self.column_labels))

    def _render_sql(self) -> None:
        st.caption(
            _tr(
                "SQL and the condition tree are bidirectional. A full SELECT may be executed; its WHERE clause is synchronized with Tree, Value Explorer and natural language."
            )
        )
        revision = int(st.session_state.get(self.sql_editor_revision_key, 0))
        editor_key = self.key(f"builder.sql_editor.{revision}")
        query = st.text_area(
            _tr("SQL query"),
            value=str(st.session_state.get(self.sql_key) or tree_to_select(self.tree)),
            height=220,
            key=editor_key,
        )
        # Canonical SQL is not a widget key, so this assignment is safe even
        # after the editor itself has been instantiated.
        st.session_state[self.sql_key] = str(query or "")

        tree_col, sql_col, run_col = st.columns(3)
        with tree_col:
            if st.button(
                _tr("SQL → tree + natural language"),
                key=self.key("builder.sql_to_tree"),
                width="stretch",
                disabled=self.assistance_mode == "manual",
            ):
                self._alternate_action_attempted = True
                query_text = str(st.session_state.get(editor_key, query) or "").strip()
                if not query_text:
                    st.warning(_tr("Enter a SQL query before converting it to the condition tree."))
                else:
                    try:
                        normalized_query = normalize_sql_identifiers(query_text, self.columns)
                        parsed = sql_to_tree(
                            normalized_query,
                            columns=self.columns,
                            field_types=self._field_types(),
                        )
                        filter_only = _is_filter_only_sql(normalized_query)
                        repaired_note = (
                            " "
                            + _tr(
                                "Unquoted business column names were quoted automatically before conversion."
                            )
                            if normalized_query != query_text
                            else ""
                        )
                        self._queue_tree_sync(
                            parsed,
                            origin="sql",
                            preserve_sql=normalized_query,
                            text=(
                                _tr(
                                    "SQL was converted into the condition tree, Value Explorer and natural-language description."
                                )
                                if filter_only
                                else _tr(
                                    "The WHERE clause was synchronized. Projection, aggregation, ordering and limits remain available only in SQL."
                                )
                            )
                            + repaired_note,
                            level="success" if filter_only else "warning",
                        )
                    except Exception as exc:
                        st.error(
                            _tr("Could not convert SQL to the condition tree: {error}", error=exc)
                        )
        with sql_col:
            if st.button(
                _tr("Tree → SQL"),
                key=self.key("builder.tree_to_sql"),
                width="stretch",
            ):
                self._queue_tree_sync(
                    self.tree,
                    origin="tree",
                    text=_tr("SQL was generated from the complete condition tree."),
                )
        with run_col:
            if st.button(
                _tr("Run SQL"),
                type="primary",
                key=self.key("builder.run_sql"),
                width="stretch",
            ):
                self._alternate_action_attempted = True
                query_text = str(st.session_state.get(editor_key, query) or "").strip()
                if not query_text:
                    st.warning(_tr("Enter a SQL query before running it."))
                else:
                    try:
                        normalized_query = normalize_sql_identifiers(query_text, self.columns)
                        result = self.studio.sql.execute(self.frame, normalized_query)
                        definition: dict[str, Any] = {"mode": "sql", "sql": result.executed_sql}
                        description = _tr("SQL selection")
                        parsed: dict[str, Any] | None = None
                        try:
                            parsed = sql_to_tree(
                                normalized_query,
                                columns=self.columns,
                                field_types=self._field_types(),
                            )
                            description = tree_to_natural(parsed, column_labels=self.column_labels)
                            definition.update(
                                {
                                    "format": "raqb_condition_tree_v1",
                                    "tree": parsed,
                                    "where": tree_to_sql(parsed),
                                    "natural_language": description,
                                    "filter_only_sql": _is_filter_only_sql(normalized_query),
                                }
                            )
                        except Exception:
                            parsed = None
                        self.set_selection(result.frame, description, definition)
                        repaired_query = normalized_query != query_text
                        st.session_state[self.message_key] = {
                            "level": "warning" if result.truncated else "success",
                            "text": (
                                _tr("The query returned {count} records.", count=len(result.frame))
                                + (
                                    " "
                                    + _tr(
                                        "Unquoted business column names were quoted automatically."
                                    )
                                    if repaired_query
                                    else ""
                                )
                            ),
                        }
                        if parsed is not None:
                            st.session_state[self.pending_tree_key] = parsed
                            st.session_state[self.pending_sql_key] = normalized_query
                            st.session_state[self.pending_origin_key] = "sql"
                            # The full SQL result may contain projection,
                            # aggregation or ordering that a row-filter tree cannot
                            # represent.  Keep that exact result as the active
                            # selection while synchronizing only its WHERE clause.
                            st.session_state[self.pending_apply_key] = False
                        elif repaired_query:
                            # No representable WHERE tree (for example an aggregate
                            # query), but the editor should still show the valid SQL
                            # that was actually executed rather than the model's
                            # unquoted variant.
                            st.session_state[self.sql_key] = normalized_query
                            st.session_state[self.sql_editor_revision_key] = int(
                                st.session_state.get(self.sql_editor_revision_key, 0)
                            ) + 1
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

        with st.expander(_tr("Current tree as SQL WHERE"), expanded=False):
            st.code(tree_to_sql(self.tree), language="sql")
        with st.expander(_tr("Current filter in natural language"), expanded=False):
            st.write(tree_to_natural(self.tree, column_labels=self.column_labels))
        with st.expander(_tr("Dataset schema and SQL safety rules"), expanded=False):
            st.json(self.studio.sql.schema(self.frame))
            st.caption(
                _tr(
                    "Only one read-only SELECT/CTE is allowed. INSERT, UPDATE, DELETE, DDL, PRAGMA, ATTACH and extensions are blocked."
                )
            )

    def _render_natural_language(self) -> None:
        st.caption(
            _tr(
                "A natural-language or spoken command can create the same condition tree and SQL. The reverse direction is always visible as a normalized description."
            )
        )
        mode_labels = {
            "manual": _tr("Manual only — use Tree or SQL; no AI/local NL planner"),
            "local": _tr("Local deterministic parser — no external AI"),
            "ai_preferred": _tr("AI preferred — local fallback is disclosed"),
            "ai_required": _tr("AI required — no silent local fallback"),
        }
        st.info(_tr("Natural-language planner mode: {mode}", mode=mode_labels[self.assistance_mode]))
        prompt_key = self.key("builder.natural_prompt")
        if hasattr(st, "audio_input"):
            audio = st.audio_input(_tr("Speak the filtering command"), key=self.key("builder.natural_audio"))
            speech_enabled = self.assistance_mode in {"ai_preferred", "ai_required"}
            if not speech_enabled:
                st.caption(_tr("Speech transcription is disabled in Manual and Local modes because it uses the configured external speech service."))
            if audio is not None and st.button(
                _tr("Transcribe"),
                key=self.key("builder.natural_transcribe"),
                disabled=not speech_enabled,
            ):
                try:
                    st.session_state[prompt_key] = self.studio.speech.transcribe(audio, language="pl")
                    st.session_state[self.assistance_outcome_key] = {
                        "operation": "speech",
                        "source": "ai",
                        "error": "",
                    }
                    st.rerun()
                except Exception as exc:
                    st.session_state[self.assistance_outcome_key] = {
                        "operation": "speech",
                        "source": "none",
                        "error": str(exc),
                    }
                    st.error(str(exc))

        request = st.text_area(
            _tr("Filtering command"),
            placeholder=_tr("For example: people from Warsaw aged 25–45 who selected product A or B"),
            key=prompt_key,
            height=140,
        )
        filter_col, advanced_col = st.columns(2)
        with filter_col:
            if st.button(
                _tr("Natural language → tree + SQL"),
                type="primary",
                key=self.key("builder.natural_filter"),
                width="stretch",
            ):
                self._alternate_action_attempted = True
                request_text = str(st.session_state.get(prompt_key, request) or "").strip()
                if not request_text:
                    st.warning(_tr("Enter a filtering command before generating the filter."))
                else:
                    try:
                        context = ProfilingService.compact_context(self.get_profile())
                        if self.assistance_mode == "local":
                            plan = self.studio.ai.heuristic_filter(request_text, context)
                            outcome = {"operation": "filter", "source": "local", "error": ""}
                        else:
                            plan = self._call_ai_planner(
                                "plan_filter",
                                request_text,
                                context,
                                require_ai=self.assistance_mode == "ai_required",
                            )
                            outcome = self._planner_outcome("filter")
                        st.session_state[self.assistance_outcome_key] = outcome
                        generated = filter_group_to_tree(plan.filter, field_types=self._field_types())
                        unknown = sorted(condition_fields(generated) - set(self.columns))
                        if unknown:
                            raise ValueError(
                                _tr(
                                    "The generated filter uses unknown columns: {columns}",
                                    columns=", ".join(unknown),
                                )
                            )
                        explanation = str(plan.explanation or "").strip()
                        has_conditions = bool(condition_fields(generated))
                        message = (
                            _tr(
                                "The command was converted into the original condition tree, SQL, Value Explorer and a normalized description."
                            )
                            if has_conditions
                            else _tr(
                                "No unambiguous condition was recognized. The SQL and tree were still synchronized; refine the command or use the advanced SQL option."
                            )
                        )
                        self._queue_tree_sync(
                            generated,
                            origin="natural_language",
                            text=f"{explanation} {message}".strip(),
                            level="success" if has_conditions else "warning",
                        )
                    except Exception as exc:
                        st.error(str(exc))
        with advanced_col:
            if st.button(
                _tr("Natural language → advanced SQL"),
                key=self.key("builder.natural_sql"),
                width="stretch",
                disabled=self.assistance_mode == "manual",
            ):
                self._alternate_action_attempted = True
                request_text = str(st.session_state.get(prompt_key, request) or "").strip()
                if not request_text:
                    st.warning(_tr("Enter a filtering command before generating SQL."))
                else:
                    try:
                        context = ProfilingService.compact_context(self.get_profile())
                        if self.assistance_mode == "local":
                            plan = self.studio.ai.heuristic_sql(request_text, context, table_name="data")
                            outcome = {"operation": "sql", "source": "local", "error": ""}
                        else:
                            plan = self._call_ai_planner(
                                "plan_sql",
                                request_text,
                                context,
                                table_name="data",
                                require_ai=self.assistance_mode == "ai_required",
                            )
                            outcome = self._planner_outcome("sql")
                        st.session_state[self.assistance_outcome_key] = outcome
                        raw_generated_sql = str(plan.sql or "").strip()
                        generated_sql = normalize_sql_identifiers(raw_generated_sql, self.columns)
                        fallback_used = False
                        try:
                            generated_tree = sql_to_tree(
                                generated_sql,
                                columns=self.columns,
                                field_types=self._field_types(),
                            )
                        except Exception as exc:
                            if self.assistance_mode == "local":
                                fallback_plan = self.studio.ai.heuristic_filter(request_text, context)
                            else:
                                fallback_plan = self._call_ai_planner(
                                    "plan_filter",
                                    request_text,
                                    context,
                                    require_ai=self.assistance_mode == "ai_required",
                                )
                            generated_tree = filter_group_to_tree(
                                fallback_plan.filter,
                                field_types=self._field_types(),
                            )
                            unknown = sorted(condition_fields(generated_tree) - set(self.columns))
                            if unknown:
                                raise ValueError(
                                    _tr(
                                        "The generated filter uses unknown columns: {columns}",
                                        columns=", ".join(unknown),
                                    )
                                ) from exc
                            if not condition_fields(generated_tree):
                                raise exc
                            generated_sql = tree_to_select(generated_tree)
                            fallback_used = True
                        explanation = str(plan.explanation or "").strip()
                        repaired = generated_sql != raw_generated_sql and not fallback_used
                        if fallback_used:
                            synchronization_message = _tr(
                                "The advanced SQL could not be represented by the condition tree, so a validated filter fallback was applied instead."
                            )
                        else:
                            synchronization_message = _tr(
                                "Advanced SQL was generated; its WHERE clause was synchronized with the condition tree."
                            )
                        if repaired:
                            synchronization_message += " " + _tr(
                                "Unquoted business column names were quoted automatically."
                            )
                        self._queue_tree_sync(
                            generated_tree,
                            origin="natural_language",
                            preserve_sql=generated_sql,
                            text=(f"{explanation} " + synchronization_message).strip(),
                            level=(
                                "warning"
                                if fallback_used or not _is_filter_only_sql(generated_sql)
                                else "success"
                            ),
                        )
                    except Exception as exc:
                        st.error(str(exc))

        outcome = st.session_state.get(self.assistance_outcome_key)
        if isinstance(outcome, Mapping):
            source = str(outcome.get("source") or "none")
            icon = "🤖" if source == "ai" else "⚙️" if source == "local" else "⚠️"
            st.caption(
                _tr(
                    "Last natural-language action: {icon} {source}{error}",
                    icon=icon,
                    source=source.upper(),
                    error=(f" · {outcome.get('error')}" if outcome.get("error") else ""),
                )
            )
        st.markdown(f"**{_tr('Normalized description of the current filter')}**")
        st.info(tree_to_natural(self.tree, column_labels=self.column_labels))
        with st.expander(_tr("SQL generated from this condition tree"), expanded=False):
            st.code(tree_to_select(self.tree), language="sql")
        st.info(
            _tr(
                "Privacy: the planner receives schema, aggregates and common values, not the complete table of respondent answers."
            )
        )

    def _saved_tree(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        if isinstance(payload.get("condition_tree"), dict):
            return self._remap_tree(ensure_tree(payload["condition_tree"]))
        if isinstance(payload.get("tree"), dict):
            return self._remap_tree(ensure_tree(payload["tree"]))
        definition = payload.get("definition")
        if isinstance(definition, dict):
            return self._remap_tree(
                filter_group_to_tree(
                    FilterGroup.model_validate(definition),
                    field_types=self._field_types(),
                )
            )
        return self._remap_tree(ensure_tree(payload))

    def _render_saved_filters(self) -> None:
        saved = self.studio.filters.list_saved(self.dataset_id)
        by_id = {str(item.get("filter_id")): item for item in saved}
        if saved:
            selected_id = st.selectbox(
                _tr("Saved filter"),
                options=list(by_id),
                format_func=lambda value: str(by_id[value].get("name") or value),
                key=self.key("builder.saved_selected"),
            )
            load_col, delete_col = st.columns(2)
            with load_col:
                if st.button(_tr("Load filter"), key=self.key("builder.saved_load"), width="stretch"):
                    try:
                        row = by_id[selected_id]
                        self._queue_tree_sync(
                            self._saved_tree(row),
                            origin="saved_filter",
                            preserve_sql=str(row.get("sql")) if row.get("sql") else None,
                            text=_tr("The saved condition tree was loaded and synchronized with every view."),
                        )
                    except Exception as exc:
                        st.error(str(exc))
            with delete_col:
                if st.button(_tr("Delete saved filter"), key=self.key("builder.saved_delete"), width="stretch"):
                    try:
                        self.studio.filters.delete(selected_id)
                        st.session_state[self.message_key] = {
                            "level": "info",
                            "text": _tr("The saved filter was deleted."),
                        }
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))
        else:
            st.caption(_tr("There are no saved filters for this dataset yet."))

        st.divider()
        name = st.text_input(_tr("Filter name"), key=self.key("builder.saved_name"))
        description = st.text_area(
            _tr("Description"),
            height=90,
            key=self.key("builder.saved_description"),
        )
        if st.button(
            _tr("Save current condition tree"),
            type="primary",
            disabled=not str(name or "").strip(),
            key=self.key("builder.saved_save"),
            width="stretch",
        ):
            preview = self._preview()
            if preview.errors:
                for error in preview.errors:
                    st.error(error)
            else:
                try:
                    group = tree_to_filter_group(self.tree)
                except Exception:
                    group = None
                path = self.studio.filters.save(
                    str(name).strip(),
                    group,
                    dataset_id=self.dataset_id,
                    description=str(description or "").strip(),
                    condition_tree=self.tree,
                    sql=str(st.session_state.get(self.sql_key) or tree_to_select(self.tree)),
                    natural_language=tree_to_natural(self.tree, column_labels=self.column_labels),
                )
                st.success(_tr("Filter saved in {path}.", path=Path(path).name))

        st.divider()
        payload: dict[str, Any] = {
            "version": 2,
            "format": "raqb_condition_tree_v1",
            "dataset_id": self.dataset_id,
            "tree": self.tree,
            "sql": st.session_state.get(self.sql_key, ""),
            "where": tree_to_sql(self.tree),
            "natural_language": tree_to_natural(self.tree, column_labels=self.column_labels),
        }
        try:
            payload["definition"] = tree_to_filter_group(self.tree).model_dump(mode="json")
        except Exception:
            pass
        st.download_button(
            _tr("Download complete filter bundle"),
            data=json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default),
            file_name=f"filter_{self.dataset_id}.json",
            mime="application/json",
            key=self.key("builder.saved_download"),
            width="stretch",
        )
        uploaded = st.file_uploader(
            _tr("Import condition tree / filter JSON"),
            type=["json"],
            key=self.key("builder.saved_upload"),
        )
        if uploaded is not None and st.button(
            _tr("Import definition"),
            key=self.key("builder.saved_import"),
            width="stretch",
        ):
            try:
                raw = json.loads(uploaded.getvalue().decode("utf-8-sig"))
                if not isinstance(raw, dict):
                    raise ValueError(_tr("The imported JSON must be an object."))
                imported = self._saved_tree(raw)
                unknown = sorted(condition_fields(imported) - set(self.columns))
                if unknown:
                    raise ValueError(
                        _tr("The imported filter uses unknown columns: {columns}", columns=", ".join(unknown))
                    )
                self._queue_tree_sync(
                    imported,
                    origin="imported_filter",
                    preserve_sql=str(raw.get("sql")) if raw.get("sql") else None,
                    text=_tr("The condition tree JSON was imported and synchronized with every view."),
                )
            except Exception as exc:
                st.error(_tr("Invalid filter file: {error}", error=exc))

    def render(self) -> None:
        self._flash()
        rules, groups, depth = tree_counts(self.tree)
        top = st.columns([3.2, 1, 1, 1])
        top[0].caption(
            _tr(
                "One lossless condition tree for this dataset. Tree, Value Explorer, SQL and natural language can all create and update the same filter."
            )
        )
        top[1].metric(_tr("Conditions"), rules)
        top[2].metric(_tr("Groups"), groups)
        top[3].metric(_tr("Depth"), depth)

        origin_labels = {
            "tree": _tr("condition tree"),
            "value_explorer": _tr("value explorer"),
            "sql": "SQL",
            "natural_language": _tr("natural language"),
            "saved_filter": _tr("saved filter"),
            "imported_filter": _tr("imported definition"),
            "external": _tr("external definition"),
        }
        origin = str(st.session_state.get(self.origin_key, "tree"))
        st.caption(_tr("Last synchronized from: {source}", source=origin_labels.get(origin, origin)))
        with st.expander(_tr("Current synchronized filter"), expanded=False):
            st.markdown(f"**{_tr('Natural-language description')}**")
            st.write(tree_to_natural(self.tree, column_labels=self.column_labels))
            st.markdown(f"**{_tr('SQL')}**")
            st.code(st.session_state.get(self.sql_key, tree_to_select(self.tree)), language="sql")

        with st.expander(_tr("Filter result preview"), expanded=True):
            self._render_result_preview(self._preview())

        tree_tab, values_tab, sql_tab, natural_tab, saved_tab = st.tabs(
            [
                _tr("Condition tree"),
                _tr("Value explorer"),
                _tr("SQL ↔ Tree ↔ NL"),
                _tr("Natural language / speech"),
                _tr("Saved filters"),
            ]
        )
        with tree_tab:
            self._render_condition_tree()
        with values_tab:
            self._render_value_explorer()
        with sql_tab:
            self._render_sql()
        with natural_tab:
            self._render_natural_language()
        with saved_tab:
            self._render_saved_filters()

        # A custom component is rendered before the alternate input tabs.
        # Applying its value immediately from ``_render_condition_tree`` used
        # to abort this Streamlit pass and discard a simultaneous NL/SQL button
        # click.  Commit the visual draft only after every later handler has
        # been evaluated.  Explicit alternate-route actions always win.
        if self._deferred_visual_tree is not None and not self._alternate_action_attempted:
            self._queue_tree_sync(
                self._deferred_visual_tree,
                origin="tree",
                text=_tr(
                    "The condition-tree draft was applied and synchronized with SQL, natural language, Value Explorer and the active data selection."
                ),
                apply_selection=True,
            )


__all__ = [
    "FilterPreview",
    "RichFilterWorkspace",
    "build_preview",
    "validate_filter",
]
