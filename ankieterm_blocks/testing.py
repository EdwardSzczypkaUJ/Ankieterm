"""Project-independent block definition testing utilities."""

from __future__ import annotations

import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pandas as pd

from .config_contracts import validate_block_config
from .executors import ArtifactValue, ExecutionContext, ExecutorRegistry, InteractiveInputRequired
from .graph import GraphExporter
from .models import (
    BlockDefinition,
    BlockInstance,
    DefinitionTestResult,
    ExecutionMode,
    ProjectExecution,
    ProjectGraph,
    RuntimeStatus,
    VersionMode,
)
from .storage import ArtifactRepository, LibraryRepository, ProjectRepository


def _deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    output = dict(base)
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(output.get(key), Mapping):
            output[key] = _deep_merge(dict(output[key]), value)
        else:
            output[key] = value
    return output


class DefinitionTester:
    def __init__(self, library: LibraryRepository, registry: ExecutorRegistry | None = None) -> None:
        self.library = library
        self.registry = registry or ExecutorRegistry()

    @staticmethod
    def _value(artifact_type: str, value: Any) -> ArtifactValue:
        if isinstance(value, ArtifactValue):
            return value
        if artifact_type in {"dataset", "grouped_dataset", "grouping_result", "matching_result"}:
            if isinstance(value, pd.DataFrame):
                data = value
            elif isinstance(value, list):
                data = pd.DataFrame(value)
            elif isinstance(value, Mapping):
                data = pd.DataFrame(value)
            else:
                raise TypeError(f"Test input for {artifact_type} must be tabular.")
            label = str(
                getattr(data, "attrs", {}).get("ankieterm_source_label")
                or getattr(data, "attrs", {}).get("ankieterm_source_id")
                or "Test dataset"
            )
            return ArtifactValue(artifact_type, data, label, "text/csv", ".csv")
        return ArtifactValue(artifact_type, value, "Test input")

    def run(
        self,
        definition: BlockDefinition,
        *,
        config: Mapping[str, Any] | None = None,
        inputs: Mapping[str, Any] | None = None,
    ) -> tuple[DefinitionTestResult, dict[str, ArtifactValue]]:
        project = ProjectGraph(project_id="definition_test", name=f"Definition test — {definition.name}")
        instance = BlockInstance(
            instance_id="definition_under_test",
            definition_id=definition.definition_id,
            name=definition.name,
            version_mode=VersionMode.PINNED,
            definition_version=definition.version,
            resolved_version=definition.version,
        )
        project.instances[instance.instance_id] = instance
        execution = ProjectExecution(project_id=project.project_id, project_revision=0, plan=[instance.instance_id])
        normalized_inputs: dict[str, list[ArtifactValue]] = {}
        raw_inputs = dict(inputs or {})
        for port in definition.input_ports:
            if port.name in raw_inputs:
                raw_value = raw_inputs[port.name]
                if port.multiple and isinstance(raw_value, (list, tuple)):
                    normalized_inputs[port.name] = [self._value(port.artifact_type, item) for item in raw_value]
                else:
                    normalized_inputs[port.name] = [self._value(port.artifact_type, raw_value)]
            elif port.required:
                raise ValueError(f"Required test input is missing: {port.name}")
        test_dir = Path(tempfile.mkdtemp(prefix="ankieterm_block_test_"))
        context = ExecutionContext(
            project=project,
            instance=instance,
            definition=definition,
            config=validate_block_config(definition.implementation, _deep_merge(definition.default_config, dict(config or {}))),
            inputs=normalized_inputs,
            input_artifacts={},
            execution=execution,
            project_dir=test_dir,
            base_dir=self.library.paths.base,
            exporter=GraphExporter(self.library),
        )
        try:
            outputs = self.registry.execute(context)
            summary = {
                name: {
                    "artifact_type": value.artifact_type,
                    "record_count": value.record_count,
                    "columns": value.columns,
                    "value_type": type(value.data).__name__,
                }
                for name, value in outputs.items()
            }
            result = DefinitionTestResult(status="PASSED", output_summary=summary, message="Definition test passed.")
            return result, outputs
        except InteractiveInputRequired as exc:
            result = DefinitionTestResult(
                status="PASSED",
                output_summary={
                    "interactive_wait": {
                        "code": exc.code,
                        "details": dict(exc.details),
                    }
                },
                message=f"Definition correctly waits for interactive input: {exc}",
            )
            return result, {}
        except Exception as exc:
            result = DefinitionTestResult(status="FAILED", output_summary={}, message=f"{exc.__class__.__name__}: {exc}")
            return result, {}


def sample_form_answers(publication: Mapping[str, Any]) -> dict[str, Any]:
    """Build deterministic valid answers for release tests and examples.

    This helper is never called by the runtime or UI.  It exists only so the
    verifier can complete an explicitly interactive project after first
    asserting that execution paused at the form gate.
    """

    schema = publication.get("schema") if isinstance(publication.get("schema"), Mapping) else {}
    answers: dict[str, Any] = {}
    for section in list(schema.get("sections") or []):
        if not isinstance(section, Mapping) or not section.get("enabled", True):
            continue
        for raw in list(section.get("fields") or []):
            if not isinstance(raw, Mapping):
                continue
            field_id = str(raw.get("field_id") or "").strip()
            if not field_id:
                continue
            field_type = str(raw.get("field_type") or "text").strip().casefold()
            options = [str(item) for item in list(raw.get("options") or [])]
            metadata = dict(raw.get("metadata") or {})
            if field_id == "respondent_id":
                value: Any = "R-001"
            elif field_id == "work_summary":
                value = (
                    "Zbudowałem działający przepływ danych, skonfigurowałem formularz, "
                    "mapowanie i raport. Sprawdziłem wykonanie na danych testowych, "
                    "zidentyfikowałem błąd oraz opisałem sposób jego poprawy."
                )
            elif field_id == "work_evidence":
                value = (
                    "Dowodem jest uruchamialny projekt, zapisane artefakty i raport HTML. "
                    "Kroki mają sprawdzone statusy, a wynik można odtworzyć z zapisanej "
                    "konfiguracji i danych wejściowych."
                )
            elif field_id == "next_step":
                value = (
                    "Następnie dodam przypadek błędnego wejścia, porównam wynik z oczekiwanym "
                    "rezultatem i doprecyzuję dokumentację kryteriów akceptacji."
                )
            elif field_id == "comment":
                value = "Odpowiedź testowa zapisana przez kontrolowany weryfikator interaktywnego przepływu."
            elif field_type in {"number", "float", "integer", "rating", "scale"}:
                maximum = metadata.get("max_value", metadata.get("max"))
                minimum = metadata.get("min_value", metadata.get("min", 1))
                value = maximum if maximum is not None else minimum
                if field_type == "integer":
                    value = int(value)
            elif field_type in {"single_choice", "select", "radio"}:
                preferred = next((item for item in options if item.casefold() in {"tak", "yes"}), None)
                value = preferred or (options[0] if options else "Wartość testowa")
            elif field_type in {"multiple_choice", "multiselect", "checkboxes"}:
                value = options[:1]
            elif field_type in {"boolean", "checkbox"}:
                value = True
            elif field_type == "email":
                value = "tester@example.invalid"
            elif field_type in {"date", "datetime"}:
                value = "2026-07-24"
            else:
                value = f"Wartość testowa pola {field_id}."
            answers[field_id] = value
    return answers


def submit_sample_form_response(
    projects: ProjectRepository,
    artifacts: ArtifactRepository,
    project_id: str,
    *,
    publisher_instance_id: str | None = None,
    respondent_id: str = "R-001",
):
    """Submit one controlled response to the newest publication of a project."""

    from .form_publication import FormResponseStore, mark_response_pipeline_stale
    from .runtime import ArtifactCodec

    project = projects.get(project_id)
    if project is None:
        raise KeyError(f"Unknown project: {project_id}")
    candidates = [
        item
        for item in artifacts.list(project_id)
        if item.artifact_type == "form_publication"
        and (publisher_instance_id is None or item.instance_id == publisher_instance_id)
    ]
    if not candidates:
        raise RuntimeError(f"Project {project_id} has no published form artifact.")
    artifact = max(candidates, key=lambda item: (item.created_at, item.artifact_version))
    publication_value = ArtifactCodec(artifacts).load(artifact)
    if not isinstance(publication_value.data, Mapping):
        raise TypeError("Published form artifact does not contain a mapping payload.")
    publication = dict(publication_value.data)
    answers = sample_form_answers(publication)
    response = FormResponseStore(projects.project_dir(project_id)).save(
        publication,
        answers,
        respondent_id=respondent_id,
        consent=bool((publication.get("schema") or {}).get("consent_text")),
        metadata={
            "source": "release_verifier",
            "publication_artifact_id": artifact.artifact_id,
        },
    )
    publisher = str(publication.get("publisher_instance_id") or artifact.instance_id)
    collectors = mark_response_pipeline_stale(projects, LibraryRepository(projects.paths), project_id, publisher)
    return response, publication, collectors


def complete_waiting_form_execution(
    runtime: Any,
    projects: ProjectRepository,
    artifacts: ArtifactRepository,
    project_id: str,
    *,
    initial_execution: ProjectExecution | None = None,
) -> tuple[ProjectExecution, ProjectExecution | None, Any | None]:
    """Run a project, assert its form gate, then submit and resume in tests.

    The first returned execution is always the initial execution.  The second
    is the resumed execution or ``None`` when the project did not wait.
    """

    initial = initial_execution or runtime.run(project_id, mode=ExecutionMode.ALL)
    if initial.status != RuntimeStatus.WAITING:
        return initial, None, None
    if str(initial.waiting_details.get("code") or "") != "FORM_RESPONSE_REQUIRED":
        raise AssertionError(f"Unexpected interactive wait: {initial.waiting_details}")
    from .form_publication import FormResponseStore, mark_response_pipeline_stale
    from .runtime import ArtifactCodec

    candidates = [item for item in artifacts.list(project_id) if item.artifact_type == "form_publication"]
    if not candidates:
        raise AssertionError("WAITING execution did not create a form_publication artifact.")
    artifact = max(candidates, key=lambda item: (item.created_at, item.artifact_version))
    publication = ArtifactCodec(artifacts).load(artifact).data
    if not isinstance(publication, Mapping):
        raise AssertionError("form_publication payload is not a mapping.")
    response = FormResponseStore(projects.project_dir(project_id)).save(
        publication,
        sample_form_answers(publication),
        respondent_id="R-001",
        consent=bool((publication.get("schema") or {}).get("consent_text")),
        metadata={"source": "release_verifier", "publication_artifact_id": artifact.artifact_id},
    )
    publisher = str(publication.get("publisher_instance_id") or artifact.instance_id)
    collectors = mark_response_pipeline_stale(runtime.projects, runtime.library, project_id, publisher)
    if not collectors:
        raise AssertionError("Published form has no connected response collector.")
    resumed = runtime.resume_waiting(project_id, execution_id=initial.execution_id)
    return initial, resumed, response


def run_interactive_sample_to_ready(
    runtime: Any,
    projects: ProjectRepository,
    artifacts: ArtifactRepository,
    project_id: str,
    *,
    mode: ExecutionMode = ExecutionMode.ALL,
) -> tuple[ProjectExecution, ProjectExecution, Any | None]:
    """Complete a sample project while preserving the human-input assertion.

    Release generators and regression tests may need a final rich report from
    the interactive Ankieter example.  They must first prove that the normal
    run returned ``WAITING`` and produced a real publication.  Only then does
    this test-only helper submit a controlled answer and resume from the
    collector.  Production runtime and UI never call this helper.
    """

    initial = runtime.run(project_id, mode=mode)
    first, resumed, response = complete_waiting_form_execution(
        runtime,
        projects,
        artifacts,
        project_id,
        initial_execution=initial,
    )
    final = resumed or first
    return first, final, response


__all__ = [
    "DefinitionTester",
    "complete_waiting_form_execution",
    "run_interactive_sample_to_ready",
    "sample_form_answers",
    "submit_sample_form_response",
]
