"""Domain models for the generic, versioned block platform.

There is intentionally no ``SurveyProject`` or other privileged project type.
Every project is represented by :class:`ProjectGraph` and references reusable
block definitions stored independently in the global library.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def new_id(prefix: str) -> str:
    safe = re.sub(r"[^a-z0-9_]+", "_", str(prefix).strip().lower()).strip("_") or "id"
    return f"{safe}_{uuid4().hex[:12]}"


def safe_slug(value: str, *, fallback: str = "item") -> str:
    text = re.sub(r"[^a-zA-Z0-9_.-]+", "-", str(value or "").strip()).strip("-.")
    return text or fallback


class PlatformModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True, use_enum_values=False)


class DefinitionStatus(StrEnum):
    DRAFT = "DRAFT"
    PUBLISHED = "PUBLISHED"
    ARCHIVED = "ARCHIVED"


class RuntimeStatus(StrEnum):
    DRAFT = "DRAFT"
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    WAITING = "WAITING"
    READY = "READY"
    STALE = "STALE"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"
    ARCHIVED = "ARCHIVED"
    DISABLED = "DISABLED"


class VersionMode(StrEnum):
    PINNED = "PINNED"
    LATEST = "LATEST"


class ArtifactVisibility(StrEnum):
    PRIVATE = "PRIVATE"
    PROJECT = "PROJECT"
    PUBLIC = "PUBLIC"


class ProjectVisibility(StrEnum):
    """Discovery scope of a project publication.

    PRIVATE is visible only to its owner/context, INTERNAL is discoverable in
    the local Ankieterm installation, and PUBLIC may be exposed to other
    projects or exported as a public release.
    """

    PRIVATE = "PRIVATE"
    INTERNAL = "INTERNAL"
    PUBLIC = "PUBLIC"


class ExecutionMode(StrEnum):
    ALL = "ALL"
    PENDING_AND_STALE = "PENDING_AND_STALE"
    FROM_NODE = "FROM_NODE"
    RETRY_FAILED = "RETRY_FAILED"
    SINGLE_NODE = "SINGLE_NODE"


class GraphMode(StrEnum):
    DESIGN = "DESIGN"
    EXECUTION = "EXECUTION"
    LINEAGE = "LINEAGE"


class PortSpec(PlatformModel):
    """Typed block port.

    ``artifact_type`` is the canonical output type. Input ports may additionally
    accept compatible aliases through ``accepts``. ``*`` means any artifact and
    is reserved for generic report/text aggregation blocks.
    """

    name: str
    artifact_type: str
    description: str = ""
    required: bool = True
    multiple: bool = False
    accepts: list[str] = Field(default_factory=list)
    contract_schema: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name", "artifact_type")
    @classmethod
    def non_empty(cls, value: str) -> str:
        text = str(value or "").strip()
        if not text:
            raise ValueError("Port name and artifact type cannot be empty.")
        return text

    @field_validator("accepts", mode="before")
    @classmethod
    def normalize_accepts(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            value = [value]
        output: list[str] = []
        for item in value:
            text = str(item or "").strip()
            if text and text not in output:
                output.append(text)
        return output

    def accepted_types(self) -> set[str]:
        return {self.artifact_type, *self.accepts}


class DefinitionTestResult(PlatformModel):
    tested_at: str = Field(default_factory=utc_now)
    status: Literal["PASSED", "FAILED", "NOT_RUN"] = "NOT_RUN"
    input_artifact_ids: list[str] = Field(default_factory=list)
    output_summary: dict[str, Any] = Field(default_factory=dict)
    message: str = ""


class BlockDefinition(PlatformModel):
    """A reusable, project-independent block definition version."""

    definition_id: str = Field(default_factory=lambda: new_id("definition"))
    block_type: str
    category: str
    name: str
    description: str = ""
    version: int = 1
    status: DefinitionStatus = DefinitionStatus.DRAFT
    input_ports: list[PortSpec] = Field(default_factory=list)
    output_ports: list[PortSpec] = Field(default_factory=list)
    input_requirements: dict[str, Any] = Field(default_factory=dict)
    parameter_schema: dict[str, Any] = Field(default_factory=dict)
    default_config: dict[str, Any] = Field(default_factory=dict)
    validation_rules: list[dict[str, Any]] = Field(default_factory=list)
    package_dependencies: list[str] = Field(default_factory=list)
    implementation: str = "passthrough"
    author: str = "system"
    created_at: str = Field(default_factory=utc_now)
    modified_at: str = Field(default_factory=utc_now)
    parent_definition_id: str | None = None
    parent_version: int | None = None
    change_note: str = ""
    latest_test: DefinitionTestResult | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("definition_id", "block_type", "category", "name", "implementation")
    @classmethod
    def definition_text(cls, value: str) -> str:
        text = str(value or "").strip()
        if not text:
            raise ValueError("Definition fields cannot be empty.")
        return text

    @field_validator("version")
    @classmethod
    def positive_version(cls, value: int) -> int:
        if int(value) < 1:
            raise ValueError("Definition version must be positive.")
        return int(value)

    @model_validator(mode="after")
    def validate_native_contract(self) -> BlockDefinition:
        for ports, label in ((self.input_ports, "input"), (self.output_ports, "output")):
            names = [port.name for port in ports]
            if len(names) != len(set(names)):
                raise ValueError(f"Duplicate {label} port names are not allowed.")
        # Built-in implementations use one strict, canonical configuration.
        # Deprecated aliases are intentionally rejected in the 3.3 schema.
        from .config_contracts import validate_block_config

        object.__setattr__(
            self,
            "default_config",
            validate_block_config(self.implementation, self.default_config),
        )
        return self

    def input_port(self, name: str) -> PortSpec | None:
        return next((port for port in self.input_ports if port.name == name), None)

    def output_port(self, name: str) -> PortSpec | None:
        return next((port for port in self.output_ports if port.name == name), None)


class BlockInstance(PlatformModel):
    """A project-local reference to a reusable definition version."""

    instance_id: str = Field(default_factory=lambda: new_id("instance"))
    definition_id: str
    name: str
    version_mode: VersionMode = VersionMode.PINNED
    definition_version: int | None = None
    resolved_version: int | None = None
    local_overrides: dict[str, Any] = Field(default_factory=dict)
    disabled: bool = False
    status: RuntimeStatus = RuntimeStatus.PENDING
    public_output_ports: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now)
    modified_at: str = Field(default_factory=utc_now)
    local_revision: int = 0
    notes: str = ""

    @field_validator("definition_id", "name")
    @classmethod
    def instance_text(cls, value: str) -> str:
        text = str(value or "").strip()
        if not text:
            raise ValueError("Instance definition and name cannot be empty.")
        return text

    @model_validator(mode="after")
    def version_contract(self) -> BlockInstance:
        if self.version_mode == VersionMode.PINNED and not self.definition_version:
            raise ValueError("PINNED instances require definition_version.")
        return self


class Connection(PlatformModel):
    connection_id: str = Field(default_factory=lambda: new_id("connection"))
    source_instance_id: str
    source_port: str
    target_instance_id: str
    target_port: str
    source_project_id: str | None = None
    source_public_output_id: str | None = None
    version_mode: VersionMode = VersionMode.LATEST
    pinned_artifact_id: str | None = None
    status: RuntimeStatus = RuntimeStatus.PENDING
    created_at: str = Field(default_factory=utc_now)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def pinned_artifact_contract(self) -> Connection:
        if self.version_mode == VersionMode.PINNED and self.source_project_id and not self.pinned_artifact_id:
            # Project-local connections can be pinned before the first artifact
            # exists. Cross-project references must identify the concrete public
            # artifact to prevent silent upgrades.
            raise ValueError("Cross-project PINNED connection requires pinned_artifact_id.")
        return self

    @property
    def is_cross_project(self) -> bool:
        return bool(self.source_project_id)


class PublicOutput(PlatformModel):
    output_id: str = Field(default_factory=lambda: new_id("public_output"))
    name: str
    instance_id: str
    port: str
    artifact_type: str
    description: str = ""
    version_mode: VersionMode = VersionMode.LATEST
    artifact_id: str | None = None
    artifact_version: int | None = None
    visibility: ArtifactVisibility = ArtifactVisibility.PUBLIC
    publication_revision: int = 1
    published_at: str = Field(default_factory=utc_now)
    published_by: str = ""
    release_note: str = ""
    slug: str = ""
    created_at: str = Field(default_factory=utc_now)
    modified_at: str = Field(default_factory=utc_now)


class ProjectGraph(PlatformModel):
    """The only project model in the platform: a graph of block instances.

    ``graph_revision`` is an internal optimistic-lock revision.  The separate
    publication fields are user-facing release metadata and are changed only
    by explicit publish/draft actions.
    """

    project_id: str = Field(default_factory=lambda: new_id("project"))
    name: str
    description: str = ""
    status: RuntimeStatus = RuntimeStatus.DRAFT
    publication_status: DefinitionStatus = DefinitionStatus.DRAFT
    visibility: ProjectVisibility = ProjectVisibility.PRIVATE
    release_revision: int = 0
    release_label: str = ""
    published_graph_revision: int | None = None
    published_at: str | None = None
    published_by: str = ""
    publication_note: str = ""
    tags: list[str] = Field(default_factory=list)
    icon: str = "🧩"
    template_key: str | None = None
    instances: dict[str, BlockInstance] = Field(default_factory=dict)
    connections: list[Connection] = Field(default_factory=list)
    public_outputs: dict[str, PublicOutput] = Field(default_factory=dict)
    final_artifact_ids: list[str] = Field(default_factory=list)
    execution_history: list[str] = Field(default_factory=list)
    graph_revision: int = 0
    created_at: str = Field(default_factory=utc_now)
    modified_at: str = Field(default_factory=utc_now)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def project_name(cls, value: str) -> str:
        text = str(value or "").strip()
        if not text:
            raise ValueError("Project name cannot be empty.")
        return text

    @model_validator(mode="after")
    def instance_keys(self) -> ProjectGraph:
        for key, instance in self.instances.items():
            if key != instance.instance_id:
                raise ValueError("Project instance dictionary key must equal instance_id.")
        for key, output in self.public_outputs.items():
            if key != output.output_id:
                raise ValueError("Project public output dictionary key must equal output_id.")
        return self


class ProjectRelease(PlatformModel):
    """Immutable snapshot of a published ProjectGraph revision."""

    project_id: str
    revision: int
    label: str
    visibility: ProjectVisibility = ProjectVisibility.PRIVATE
    graph_revision: int
    published_at: str = Field(default_factory=utc_now)
    published_by: str = ""
    note: str = ""
    project_snapshot: dict[str, Any] = Field(default_factory=dict)
    view_snapshot: dict[str, Any] = Field(default_factory=dict)
    public_output_ids: list[str] = Field(default_factory=list)
    final_artifact_ids: list[str] = Field(default_factory=list)
    artifact_manifest: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator("revision")
    @classmethod
    def positive_release_revision(cls, value: int) -> int:
        if int(value) < 1:
            raise ValueError("Published project revision must be positive.")
        return int(value)


class NodeViewState(PlatformModel):
    x: float = 0.0
    y: float = 0.0
    collapsed: bool = False
    # ``manual`` distinguishes a position deliberately chosen by the user
    # from a slot produced by automatic layout/reconciliation.  A manual
    # position is never silently rearranged on the next Streamlit rerun or
    # browser reload.
    manual: bool = False


class ViewportState(PlatformModel):
    x: float = 0.0
    y: float = 0.0
    zoom: float = 1.0


class GraphViewState(PlatformModel):
    """Pure presentation state for the native vertical project canvas.

    Deleting the view never damages project logic and never marks data STALE;
    automatic layout recreates it from the canonical ProjectGraph.
    """

    project_id: str
    graph_revision: int = 0
    view_revision: int = 0
    layout_version: int = 4
    viewport: ViewportState = Field(default_factory=ViewportState)
    nodes: dict[str, NodeViewState] = Field(default_factory=dict)
    mode: GraphMode = GraphMode.DESIGN
    simplified: bool = False
    modified_at: str = Field(default_factory=utc_now)


class Artifact(PlatformModel):
    artifact_id: str = Field(default_factory=lambda: new_id("artifact"))
    artifact_type: str
    project_id: str
    instance_id: str
    definition_id: str
    definition_version: int
    execution_id: str
    output_port: str
    artifact_version: int = 1
    visibility: ArtifactVisibility = ArtifactVisibility.PROJECT
    name: str = ""
    path: str = ""
    mime_type: str = "application/json"
    fingerprint: str = ""
    input_artifact_ids: list[str] = Field(default_factory=list)
    configuration: dict[str, Any] = Field(default_factory=dict)
    record_count: int | None = None
    columns: list[str] = Field(default_factory=list)
    data_schema: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=utc_now)
    usage: list[dict[str, str]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class StepExecution(PlatformModel):
    instance_id: str
    status: RuntimeStatus = RuntimeStatus.PENDING
    attempt: int = 0
    progress: float = 0.0
    stage: str = ""
    current_output_port: str = ""
    current_output_index: int = 0
    total_outputs: int = 0
    persistence_elapsed_seconds: float = 0.0
    last_heartbeat_at: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    duration_seconds: float | None = None
    input_artifact_ids: list[str] = Field(default_factory=list)
    output_artifact_ids: list[str] = Field(default_factory=list)
    input_record_count: int | None = None
    output_record_count: int | None = None
    log_path: str = ""
    error: str = ""
    message: str = ""


class ProjectExecution(PlatformModel):
    execution_id: str = Field(default_factory=lambda: new_id("run"))
    project_id: str
    project_revision: int
    mode: ExecutionMode = ExecutionMode.ALL
    status: RuntimeStatus = RuntimeStatus.PENDING
    requested_from_instance_id: str | None = None
    plan: list[str] = Field(default_factory=list)
    steps: dict[str, StepExecution] = Field(default_factory=dict)
    started_at: str | None = None
    finished_at: str | None = None
    duration_seconds: float | None = None
    final_artifact_ids: list[str] = Field(default_factory=list)
    resumed_from_execution_id: str | None = None
    submitted_response_id: str | None = None
    waiting_instance_id: str | None = None
    waiting_reason: str = ""
    waiting_details: dict[str, Any] = Field(default_factory=dict)
    waiting_artifact_ids: list[str] = Field(default_factory=list)
    # Progress rendering belongs to the UI and must never abort the business
    # execution.  When a Streamlit session is refreshed/disconnected while a
    # run is active, the runtime disables only the failing callback and keeps
    # executing the remaining DAG.  The diagnostic is persisted for support
    # without changing the run result.
    progress_callback_disabled: bool = False
    progress_callback_error: str = ""
    error: str = ""
    created_at: str = Field(default_factory=utc_now)


class CallbackToken(PlatformModel):
    """Guards tree/graph/editor callbacks against delayed browser events."""

    project_id: str
    node_id: str | None = None
    graph_revision: int
    selection_epoch: int
    view_revision: int = 0
    issued_at: str = Field(default_factory=utc_now)


class ValidationIssue(PlatformModel):
    code: str
    severity: Literal["ERROR", "WARNING", "INFO"] = "ERROR"
    message: str
    instance_id: str | None = None
    connection_id: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class ValidationResult(PlatformModel):
    issues: list[ValidationIssue] = Field(default_factory=list)
    topological_order: list[str] = Field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not any(issue.severity == "ERROR" for issue in self.issues)

    @property
    def errors(self) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.severity == "ERROR"]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.severity == "WARNING"]


__all__ = [
    "Artifact",
    "ArtifactVisibility",
    "BlockDefinition",
    "BlockInstance",
    "CallbackToken",
    "Connection",
    "DefinitionStatus",
    "DefinitionTestResult",
    "ExecutionMode",
    "GraphMode",
    "GraphViewState",
    "NodeViewState",
    "PlatformModel",
    "PortSpec",
    "ProjectExecution",
    "ProjectGraph",
    "ProjectRelease",
    "ProjectVisibility",
    "PublicOutput",
    "RuntimeStatus",
    "StepExecution",
    "ValidationIssue",
    "ValidationResult",
    "VersionMode",
    "ViewportState",
    "new_id",
    "safe_slug",
    "utc_now",
]
