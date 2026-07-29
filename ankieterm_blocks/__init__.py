"""Ankieterm generic block platform.

The package exposes one project abstraction only: ``ProjectGraph``.
"""

from .executors import ArtifactValue, ExecutionContext, ExecutorRegistry
from .graph import GraphEditorService, GraphExporter, GraphValidator, SelectionCoordinator
from .models import *  # noqa: F403
from .runtime import ArtifactCodec, ProjectRuntime
from .storage import ArtifactRepository, LibraryRepository, PlatformPaths, ProjectRepository
from .version import BASE_APP_VERSION, BLOCK_PLATFORM_LABEL, BLOCK_PLATFORM_RELEASE_DATE, BLOCK_PLATFORM_VERSION

__version__ = BLOCK_PLATFORM_VERSION

__all__ = [
    "ArtifactCodec",
    "ArtifactValue",
    "ArtifactRepository",
    "BASE_APP_VERSION",
    "BLOCK_PLATFORM_LABEL",
    "BLOCK_PLATFORM_RELEASE_DATE",
    "BLOCK_PLATFORM_VERSION",
    "ExecutionContext",
    "ExecutorRegistry",
    "GraphEditorService",
    "GraphExporter",
    "GraphValidator",
    "LibraryRepository",
    "PlatformPaths",
    "ProjectRepository",
    "ProjectRuntime",
    "SelectionCoordinator",
]
