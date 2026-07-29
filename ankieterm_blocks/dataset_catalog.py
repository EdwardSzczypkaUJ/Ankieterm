"""Unified discovery and loading of tabular inputs for block editors.

The service deliberately keeps editor-preview selection separate from the
persisted block configuration.  A reusable definition may be tested against a
catalog dataset without becoming coupled to it, while a project instance still
receives its execution input only through typed ProjectGraph connections.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from .models import Artifact, BlockDefinition
from .runtime import ArtifactCodec
from .storage import ArtifactRepository, LibraryRepository, ProjectRepository
from .testing import DefinitionTester

_TABULAR_ARTIFACT_TYPES = {
    "dataset",
    "grouped_dataset",
    "responses_dataset",
    "grouping_result",
    "matching_result",
}


def source_config_available(config: dict[str, Any], *, base_path: Path | None = None) -> bool:
    """Return whether a data-source configuration can produce data now.

    Generic templates deliberately have no file attached.  They stay visible
    in the catalogue, but must not be offered as executable filter/JOIN inputs
    until the user uploads a file, enters a URL or provides inline records.
    """

    if config.get("records") or config.get("data"):
        return True
    if str(config.get("url") or "").strip():
        return True
    raw_path = str(config.get("path") or config.get("file") or "").strip()
    if not raw_path:
        return False
    path = Path(raw_path)
    if not path.is_absolute() and base_path is not None:
        path = (base_path / path).resolve()
    return path.is_file()


@dataclass(frozen=True, slots=True)
class DatasetCandidate:
    candidate_id: str
    label: str
    origin: str
    reference: str
    source_kind: str
    artifact_type: str = "dataset"
    definition_id: str | None = None
    project_id: str | None = None
    instance_id: str | None = None
    output_port: str | None = None
    artifact_id: str | None = None
    version: int | None = None
    record_count: int | None = None
    columns: tuple[str, ...] = ()
    available: bool = True

    @property
    def display_label(self) -> str:
        details: list[str] = [self.label]
        if self.version:
            details.append(f"v{self.version}")
        if self.record_count is not None:
            details.append(f"{self.record_count} rows")
        if not self.available:
            details.append("configuration required")
        return " · ".join(details)


class DatasetCatalog:
    """List and load datasets available to independent and project editors."""

    def __init__(
        self,
        library: LibraryRepository,
        projects: ProjectRepository,
        *,
        artifacts: ArtifactRepository | None = None,
        tester: DefinitionTester | None = None,
    ) -> None:
        self.library = library
        self.projects = projects
        self.artifacts = artifacts or ArtifactRepository(projects)
        self.codec = ArtifactCodec(self.artifacts)
        self.tester = tester or DefinitionTester(library)

    def candidates(
        self,
        *,
        include_definitions: bool = True,
        include_artifacts: bool = True,
    ) -> list[DatasetCandidate]:
        output: list[DatasetCandidate] = []
        if include_definitions:
            output.extend(self._definition_candidates())
        if include_artifacts:
            output.extend(self._artifact_candidates())
        return sorted(output, key=lambda item: (item.source_kind, item.label.casefold(), item.candidate_id))

    def get(self, candidate_id: str) -> DatasetCandidate | None:
        return next((item for item in self.candidates() if item.candidate_id == candidate_id), None)

    def load(self, candidate: DatasetCandidate | str) -> pd.DataFrame:
        item = self.get(candidate) if isinstance(candidate, str) else candidate
        if item is None:
            raise FileNotFoundError(f"Dataset candidate does not exist: {candidate}")
        if item.source_kind == "definition":
            frame = self._load_definition(item)
        elif item.source_kind == "artifact":
            frame = self._load_artifact(item)
        else:
            raise ValueError(f"Unsupported dataset candidate kind: {item.source_kind}")
        return self.annotate(frame, item)

    @staticmethod
    def annotate(frame: pd.DataFrame, candidate: DatasetCandidate) -> pd.DataFrame:
        output = frame.copy()
        output.attrs.update(
            ankieterm_source_label=candidate.label,
            ankieterm_source_id=candidate.candidate_id,
            ankieterm_source_kind=candidate.origin,
            ankieterm_source_reference=candidate.reference,
            ankieterm_input_port="dataset",
        )
        return output

    def _definition_candidates(self) -> list[DatasetCandidate]:
        output: list[DatasetCandidate] = []
        definitions = self.library.list_definitions(
            category="data_sources",
            include_archived=False,
            include_drafts=True,
        )
        for definition in definitions:
            config = dict(definition.default_config or {})
            reference = str(
                config.get("original_filename")
                or config.get("path")
                or config.get("url")
                or ("inline records" if config.get("records") else "—")
            )
            available = source_config_available(config, base_path=self.library.paths.base)
            output.append(
                DatasetCandidate(
                    candidate_id=f"__definition__::{definition.definition_id}",
                    label=definition.name,
                    origin="reusable data source",
                    reference=reference,
                    source_kind="definition",
                    definition_id=definition.definition_id,
                    version=definition.version,
                    available=available,
                )
            )
        return output

    def _artifact_candidates(self) -> list[DatasetCandidate]:
        latest: dict[tuple[str, str, str], Artifact] = {}
        projects = {project.project_id: project for project in self.projects.list_projects(include_archived=False)}
        for project_id, project in projects.items():
            for artifact in self.artifacts.list(project_id):
                if artifact.artifact_type not in _TABULAR_ARTIFACT_TYPES:
                    continue
                key = (project_id, artifact.instance_id, artifact.output_port)
                current = latest.get(key)
                if current is None or (artifact.artifact_version, artifact.created_at) > (
                    current.artifact_version,
                    current.created_at,
                ):
                    latest[key] = artifact
        output: list[DatasetCandidate] = []
        for (project_id, instance_id, output_port), artifact in latest.items():
            project = projects.get(project_id)
            instance = project.instances.get(instance_id) if project else None
            project_name = project.name if project else project_id
            instance_name = instance.name if instance else instance_id
            output.append(
                DatasetCandidate(
                    candidate_id=f"artifact::{project_id}::{artifact.artifact_id}",
                    label=f"{project_name} / {instance_name}.{output_port}",
                    origin="project result",
                    reference=artifact.artifact_id,
                    source_kind="artifact",
                    artifact_type=artifact.artifact_type,
                    project_id=project_id,
                    instance_id=instance_id,
                    output_port=output_port,
                    artifact_id=artifact.artifact_id,
                    version=artifact.artifact_version,
                    record_count=artifact.record_count,
                    columns=tuple(artifact.columns or ()),
                )
            )
        return output

    def _load_definition(self, candidate: DatasetCandidate) -> pd.DataFrame:
        if not candidate.available:
            raise ValueError(
                "The selected reusable data source has no file, URL or inline records yet. Open it in Data sources and configure or upload data first."
            )
        definition = self.library.get_draft(str(candidate.definition_id)) or self.library.get(str(candidate.definition_id))
        if not isinstance(definition, BlockDefinition):
            raise FileNotFoundError(f"Data-source definition is unavailable: {candidate.definition_id}")
        result, outputs = self.tester.run(definition, config=definition.default_config, inputs={})
        if result.status != "PASSED":
            raise ValueError(result.message)
        for value in outputs.values():
            if isinstance(value.data, pd.DataFrame):
                return value.data.copy()
            if isinstance(value.data, list):
                return pd.DataFrame(value.data)
            if isinstance(value.data, dict):
                return pd.DataFrame(value.data)
        raise ValueError("The selected data-source definition did not produce a dataset.")

    def _load_artifact(self, candidate: DatasetCandidate) -> pd.DataFrame:
        if not candidate.project_id or not candidate.artifact_id:
            raise ValueError("Project artifact reference is incomplete.")
        artifact = self.artifacts.get(candidate.project_id, candidate.artifact_id)
        if artifact is None:
            raise FileNotFoundError(f"Dataset artifact is unavailable: {candidate.artifact_id}")
        value = self.codec.load(artifact).data
        if isinstance(value, pd.DataFrame):
            return value.copy()
        if isinstance(value, list):
            return pd.DataFrame(value)
        if isinstance(value, dict):
            return pd.DataFrame(value)
        raise TypeError(f"Artifact {artifact.artifact_id} is not tabular.")


__all__ = ["DatasetCandidate", "DatasetCatalog", "source_config_available"]
