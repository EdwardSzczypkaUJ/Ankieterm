"""Composable editor pipeline for the native block platform.

The block platform owns every editor.  The module deliberately contains no
adapter that renders a panel from the pre-block application.  Good Ankieterm
implementations are reused below the UI boundary as services and domain
components, while the visible editor remains a dedicated class registered for
one block implementation.

The patterns have narrow responsibilities:

* :class:`BlockEditorBridge` separates the editor abstraction from its render
  implementor;
* :class:`MethodEditorImplementor` binds one dedicated block-editor method;
* decorators add input contracts, configuration isolation and an error
  boundary without creating a universal business form.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Callable, Generic, TypeVar

ContextT = TypeVar("ContextT")
ConfigT = dict[str, Any]


class EditorImplementor(ABC, Generic[ContextT]):
    """Implementation side of the editor Bridge."""

    origin = "native-block-platform"

    @abstractmethod
    def render(self, context: ContextT) -> ConfigT:
        """Render one semantic editor and return its updated configuration."""


@dataclass(slots=True)
class MethodEditorImplementor(EditorImplementor[ContextT]):
    """Bind a dedicated editor class method to the Bridge.

    This is not a compatibility wrapper.  The callable belongs to the concrete
    block editor in the new platform and writes the canonical block contract.
    """

    renderer: Callable[[ContextT], ConfigT]
    component_name: str
    origin: str = "native-block-platform"

    def render(self, context: ContextT) -> ConfigT:
        return self.renderer(context)


class BlockEditorBridge(Generic[ContextT]):
    """Abstraction side of the Bridge used by concrete block editor classes."""

    def __init__(self, implementor: EditorImplementor[ContextT]) -> None:
        self.implementor = implementor

    @property
    def origin(self) -> str:
        return str(getattr(self.implementor, "origin", "native-block-platform"))

    @property
    def component_name(self) -> str:
        return str(getattr(self.implementor, "component_name", self.implementor.__class__.__name__))

    def render(self, context: ContextT) -> ConfigT:
        return self.implementor.render(context)


class EditorDecorator(EditorImplementor[ContextT]):
    """Base Decorator for cross-cutting editor behaviour."""

    def __init__(self, wrapped: EditorImplementor[ContextT]) -> None:
        self.wrapped = wrapped

    @property
    def origin(self) -> str:  # type: ignore[override]
        return str(getattr(self.wrapped, "origin", "native-block-platform"))

    @property
    def component_name(self) -> str:
        return str(getattr(self.wrapped, "component_name", self.wrapped.__class__.__name__))

    def render(self, context: ContextT) -> ConfigT:
        return self.wrapped.render(context)


class ConfigIsolationDecorator(EditorDecorator[ContextT]):
    """Prevent widgets from mutating the persisted configuration in-place."""

    def __init__(
        self,
        wrapped: EditorImplementor[ContextT],
        *,
        clone_context: Callable[[ContextT, ConfigT], ContextT],
        get_config: Callable[[ContextT], ConfigT],
    ) -> None:
        super().__init__(wrapped)
        self._clone_context = clone_context
        self._get_config = get_config

    def render(self, context: ContextT) -> ConfigT:
        cloned_config = deepcopy(dict(self._get_config(context) or {}))
        isolated = self._clone_context(context, cloned_config)
        rendered = self.wrapped.render(isolated)
        return deepcopy(dict(rendered or cloned_config))


class InputContractDecorator(EditorDecorator[ContextT]):
    """Render the exact input contract before the semantic form."""

    def __init__(self, wrapped: EditorImplementor[ContextT], *, render_contract: Callable[[ContextT], None]) -> None:
        super().__init__(wrapped)
        self._render_contract = render_contract

    def render(self, context: ContextT) -> ConfigT:
        self._render_contract(context)
        return self.wrapped.render(context)


class AIAssistanceDecorator(EditorDecorator[ContextT]):
    """Render review-first AI/local assistance without losing editor values.

    Streamlit widgets own their live values independently from the persisted
    configuration passed into the panel.  Rendering assistance *before* the
    semantic form meant that a generated proposal was based on yesterday's
    persisted values rather than the user's current unsaved draft.  Applying
    such a proposal then cleared widget state and could appear to reorder,
    delete or restore old values.

    The decorator now has two explicit phases:

    1. resolve any previously applied draft and render the normal block editor;
    2. render assistance against the complete draft returned by that editor.

    Applying a proposal therefore starts from the exact values visible to the
    user.  No suggestion is persisted automatically; the surrounding
    project/definition editor still owns the normal Save action.
    """

    def __init__(
        self,
        wrapped: EditorImplementor[ContextT],
        *,
        render_assistance: Callable[[ContextT], ConfigT],
        clone_context: Callable[[ContextT, ConfigT], ContextT],
        prepare_config: Callable[[ContextT], ConfigT] | None = None,
        clone_assistance_context: Callable[[ContextT, ConfigT], ContextT] | None = None,
        create_assistance_slot: Callable[[], Any] | None = None,
    ) -> None:
        super().__init__(wrapped)
        self._render_assistance = render_assistance
        self._clone_context = clone_context
        self._prepare_config = prepare_config
        self._clone_assistance_context = clone_assistance_context or clone_context
        self._create_assistance_slot = create_assistance_slot

    def render(self, context: ContextT) -> ConfigT:
        # Reserve the visual position before rendering potentially large data
        # previews and business forms.  The assistance panel is populated only
        # after the semantic editor has returned its complete live draft, so we
        # preserve Streamlit state correctness while keeping AI controls at the
        # top of every block editor.
        assistance_slot = self._create_assistance_slot() if self._create_assistance_slot else None

        # The normal semantic editor is always rendered first.  It therefore
        # returns the complete live Streamlit draft, including values typed by
        # the user during this rerun.  Assistance reviews that exact draft.
        prepared = self._prepare_config(context) if self._prepare_config is not None else None
        editor_context = self._clone_context(context, prepared) if prepared is not None else context
        edited = self.wrapped.render(editor_context)

        # Assistance controls deliberately use the original block namespace,
        # not the semantic widget-generation namespace.  Applying a proposal
        # can remount only the business form while preserving AI mode, goal,
        # provider and proposal-review state.
        assistance_context = self._clone_assistance_context(
            context, deepcopy(dict(edited or {}))
        )
        if assistance_slot is None:
            return self._render_assistance(assistance_context)
        with assistance_slot:
            return self._render_assistance(assistance_context)


class RequiredInputsDecorator(EditorDecorator[ContextT]):
    """Block a data-dependent editor until typed inputs are available."""

    def __init__(
        self,
        wrapped: EditorImplementor[ContextT],
        *,
        is_ready: Callable[[ContextT], bool],
        on_missing: Callable[[ContextT], ConfigT],
    ) -> None:
        super().__init__(wrapped)
        self._is_ready = is_ready
        self._on_missing = on_missing

    def render(self, context: ContextT) -> ConfigT:
        if not self._is_ready(context):
            return self._on_missing(context)
        return self.wrapped.render(context)


class ErrorBoundaryDecorator(EditorDecorator[ContextT]):
    """Keep one failing block editor from taking down the whole Streamlit panel."""

    def __init__(
        self,
        wrapped: EditorImplementor[ContextT],
        *,
        get_config: Callable[[ContextT], ConfigT],
        on_error: Callable[[ContextT, Exception, str], None],
    ) -> None:
        super().__init__(wrapped)
        self._get_config = get_config
        self._on_error = on_error

    def render(self, context: ContextT) -> ConfigT:
        try:
            return self.wrapped.render(context)
        except Exception as exc:  # panel boundary: preserve the user's draft
            self._on_error(context, exc, self.component_name)
            return deepcopy(dict(self._get_config(context) or {}))


__all__ = [
    "AIAssistanceDecorator",
    "BlockEditorBridge",
    "ConfigIsolationDecorator",
    "EditorDecorator",
    "EditorImplementor",
    "ErrorBoundaryDecorator",
    "InputContractDecorator",
    "MethodEditorImplementor",
    "RequiredInputsDecorator",
]
