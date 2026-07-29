"""Discovery of concrete and potential inputs for independent block tests.

A reusable block definition is project-independent, but its editor still needs
realistic inputs for previews and an independent smoke test.  This catalogue
keeps that test context separate from the saved block configuration and from
ProjectGraph connections.

Candidates come from four places:

* configured reusable data sources;
* latest artifacts produced by real projects;
* reusable definitions whose compatible output can be produced without a
  required upstream input;
* an explicit generated fixture matching the target block contract.

Definitions that *could* feed a port but still require upstream inputs are also
listed as unavailable potential providers.  They explain how the block can be
connected in a project without pretending that an artifact already exists.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

import pandas as pd

from .dataset_catalog import DatasetCatalog
from .executors import ArtifactValue
from .graph import artifact_type_compatible
from .models import BlockDefinition, PortSpec
from .runtime import ArtifactCodec
from .storage import ArtifactRepository, LibraryRepository, ProjectRepository
from .testing import DefinitionTester

TABULAR_ARTIFACT_TYPES = {
    "dataset",
    "grouped_dataset",
    "responses_dataset",
    "grouping_result",
    "matching_result",
}


@dataclass(frozen=True, slots=True)
class PotentialInputCandidate:
    candidate_id: str
    label: str
    artifact_type: str
    origin: str
    source_kind: str
    available: bool = True
    reason: str = ""
    reference_id: str = ""
    definition_id: str | None = None
    project_id: str | None = None
    instance_id: str | None = None
    output_port: str | None = None
    artifact_id: str | None = None
    version: int | None = None
    record_count: int | None = None
    columns: tuple[str, ...] = ()

    @property
    def display_label(self) -> str:
        details = [self.label, self.artifact_type]
        if self.version:
            details.append(f"v{self.version}")
        if self.record_count is not None:
            details.append(f"{self.record_count} rows")
        if not self.available:
            details.append("upstream input required")
        return " · ".join(str(item) for item in details if str(item).strip())


def _walk_filter_fields(node: Any) -> set[str]:
    fields: set[str] = set()
    if isinstance(node, Mapping):
        properties = node.get("properties")
        if isinstance(properties, Mapping):
            field = str(properties.get("field") or "").strip()
            if field:
                fields.add(field)
        for key in ("children1", "children", "rules"):
            child = node.get(key)
            if isinstance(child, Mapping):
                for value in child.values():
                    fields.update(_walk_filter_fields(value))
            elif isinstance(child, list):
                for value in child:
                    fields.update(_walk_filter_fields(value))
    elif isinstance(node, list):
        for value in node:
            fields.update(_walk_filter_fields(value))
    return fields


def _column_names_from_config(definition: BlockDefinition | None, *, slot_index: int = 0) -> list[str]:
    """Infer useful fixture columns from one strict native block configuration."""

    columns: list[str] = [
        "record_id",
        "respondent_id",
        "customer_id",
        "category",
        "score",
        "satisfaction",
        "department",
        "recommend",
        "active",
        "region",
        "age",
        "age_band",
        "edu_level",
        "education_level",
        "fav_animals",
        "fav_place",
        "gender",
        "comment",
        "_group_id",
    ]
    if definition is None:
        return columns
    config = dict(definition.default_config or {})

    def add(value: Any) -> None:
        text = str(value or "").strip()
        if text and text not in columns:
            columns.append(text)

    for key in ("types", "roles", "nullable", "mappings", "aggregations"):
        value = config.get(key)
        if isinstance(value, Mapping):
            for column in value:
                add(column)
    mapping = config.get("mapping")
    if isinstance(mapping, Mapping):
        for source, target in mapping.items():
            add(source)
            add(target)
    for key in (
        "feature_columns",
        "similar_features",
        "complementary_features",
        "anchor_features",
        "exclude_columns",
        "group_by",
    ):
        value = config.get(key)
        if isinstance(value, Iterable) and not isinstance(value, (str, bytes, Mapping)):
            for column in value:
                add(column)
    for key in (
        "group_column",
        "id_column",
        "name_column",
        "count_name",
        "subject_id_column",
        "subject_name_column",
    ):
        add(config.get(key))

    criteria = config.get("criteria")
    if isinstance(criteria, list):
        for criterion in criteria:
            if isinstance(criterion, Mapping):
                add(criterion.get("source_column"))

    condition_tree = config.get("condition_tree")
    for field in sorted(_walk_filter_fields(condition_tree)):
        add(field)

    operations = config.get("operations")
    if isinstance(operations, list):
        for operation in operations:
            if not isinstance(operation, Mapping):
                continue
            for key in ("column", "source", "target", "source_column", "target_column"):
                add(operation.get(key))
            raw_columns = operation.get("columns")
            if isinstance(raw_columns, list):
                for column in raw_columns:
                    add(column)

    specs: list[Mapping[str, Any]] = []
    raw_specs = config.get("specs") or config.get("charts") or []
    if isinstance(raw_specs, Mapping):
        raw_specs = [raw_specs]
    if isinstance(raw_specs, list):
        specs.extend(item for item in raw_specs if isinstance(item, Mapping))
    if isinstance(config.get("spec"), Mapping):
        specs.append(config["spec"])
    for spec in specs:
        for key in ("x", "y", "color", "facet_row", "facet_col"):
            add(spec.get(key))

    # JOIN has asymmetric left/right keys.  Both are retained so either side is
    # useful, while the slot-specific key is inserted first among custom names.
    join_steps = config.get("join_steps")
    if isinstance(join_steps, list):
        slot_specific: list[str] = []
        for step in join_steps:
            if not isinstance(step, Mapping):
                continue
            raw_on = step.get("on")
            if isinstance(raw_on, list):
                slot_specific.extend(str(item) for item in raw_on)
            elif raw_on:
                slot_specific.append(str(raw_on))
            key = "left_on" if slot_index == 0 else "right_on"
            raw_side = step.get(key)
            if isinstance(raw_side, list):
                slot_specific.extend(str(item) for item in raw_side)
            elif raw_side:
                slot_specific.append(str(raw_side))
            for other in ("left_on", "right_on"):
                raw = step.get(other)
                if isinstance(raw, list):
                    for item in raw:
                        add(item)
                else:
                    add(raw)
        for item in reversed(slot_specific):
            text = str(item or "").strip()
            if not text:
                continue
            if text in columns:
                columns.remove(text)
            columns.insert(0, text)
    return columns


def _fixture_dataset_label(definition: BlockDefinition | None, *, slot_index: int = 0) -> str:
    """Return a runtime-visible label that also satisfies strict JOIN plans."""

    if definition is not None and definition.implementation == "join":
        config = dict(definition.default_config or {})
        if slot_index == 0:
            requested = str(config.get("left_dataset") or "").strip()
            if requested:
                return requested
        steps = [item for item in list(config.get("join_steps") or []) if isinstance(item, Mapping)]
        step_index = slot_index - 1
        if 0 <= step_index < len(steps):
            requested = str(steps[step_index].get("right_dataset") or "").strip()
            if requested:
                return requested
    if definition is not None:
        return f"Generated compatible input — {definition.name}"
    return "Generated compatible input"


def compatible_test_frame(definition: BlockDefinition | None = None, *, slot_index: int = 0) -> pd.DataFrame:
    """Create a deterministic table containing columns expected by a block."""

    columns = _column_names_from_config(definition, slot_index=slot_index)
    row_count = 18
    data: dict[str, list[Any]] = {}
    departments = ["Sprzedaż", "Operacje", "IT"]
    regions = ["Północ", "Południe", "Wschód", "Zachód"]
    animals = ["psy", "koty", "ptaki"]
    places = ["morze", "góry", "miasto"]
    education = ["podstawowe", "średnie", "wyższe"]
    genders = ["K", "M", "Inna"]

    for column in columns:
        name = str(column)
        key = name.casefold()
        if key in {"active", "consent", "consent_match", "enabled", "is_active"} or key.startswith("is_"):
            values = [index % 3 != 0 for index in range(row_count)]
        elif key in {"recommend", "recommended", "recommendation"}:
            values = ["Tak" if index % 4 else "Nie" for index in range(row_count)]
        elif "department" in key or key in {"dzial", "dział"}:
            values = [departments[index % len(departments)] for index in range(row_count)]
        elif "region" in key:
            values = [regions[index % len(regions)] for index in range(row_count)]
        elif "animal" in key:
            values = [animals[index % len(animals)] for index in range(row_count)]
        elif "place" in key:
            values = [places[index % len(places)] for index in range(row_count)]
        elif "education" in key or key.startswith("edu"):
            values = [education[index % len(education)] for index in range(row_count)]
        elif "gender" in key or key in {"sex", "plec", "płeć"}:
            values = [genders[index % len(genders)] for index in range(row_count)]
        elif key == "age_band":
            bands = ["18–24", "25–34", "35–44", "45+"]
            values = [bands[index % len(bands)] for index in range(row_count)]
        elif key == "_group_id" or key.endswith("group_id") or key.endswith("cluster"):
            values = [index % 3 for index in range(row_count)]
        elif key.endswith("_id") or key == "id" or "identifier" in key:
            # Keep join keys overlapping between generated slots.
            values = [f"ID-{index + 1:03d}" for index in range(row_count)]
        elif any(token in key for token in ("score", "rating", "satisfaction", "amount", "value", "count", "number")):
            values = [(index % 5) + 1 for index in range(row_count)]
        elif key == "age" or key.endswith("_age"):
            values = [18 + (index * 3) % 45 for index in range(row_count)]
        elif "date" in key or key.endswith("_at"):
            values = [f"2026-07-{(index % 20) + 1:02d}" for index in range(row_count)]
        elif any(token in key for token in ("comment", "text", "description", "summary", "evidence", "next_step")):
            values = [
                (
                    f"Przykładowa odpowiedź {index + 1}: opis wykonanej pracy, "
                    "konkretny rezultat, sposób weryfikacji oraz następny krok poprawy."
                )
                for index in range(row_count)
            ]
        elif key == "category":
            values = [["A", "B", "C"][index % 3] for index in range(row_count)]
        else:
            values = [f"{name}_{(index % 4) + 1}" for index in range(row_count)]
        data[name] = values

    frame = pd.DataFrame(data)
    frame.attrs.update(
        ankieterm_source_label=_fixture_dataset_label(definition, slot_index=slot_index),
        ankieterm_source_id=f"fixture::{getattr(definition, 'definition_id', 'generic')}::{slot_index}",
        ankieterm_source_kind="generated compatible test input",
        ankieterm_source_reference="not persisted in the reusable definition",
        ankieterm_input_port="dataset",
    )
    return frame


def _form_schema_fixture(definition: BlockDefinition | None = None) -> dict[str, Any]:
    field_ids: list[str] = ["respondent_id", "satisfaction", "department", "recommend", "comment"]
    if definition is not None:
        rules = definition.default_config.get("rules")
        if isinstance(rules, list):
            for rule in rules:
                if not isinstance(rule, Mapping):
                    continue
                for key in ("source_field", "target"):
                    value = str(rule.get(key) or "").strip()
                    if value and value not in field_ids:
                        field_ids.append(value)
    fields: list[dict[str, Any]] = []
    for index, field_id in enumerate(field_ids, start=1):
        field_type = "number" if any(token in field_id.casefold() for token in ("score", "rating", "satisfaction")) else "text"
        fields.append(
            {
                "field_id": field_id,
                "section_id": "main",
                "label": field_id.replace("_", " ").title(),
                "field_type": field_type,
                "required": field_id != "comment",
                "options": [],
                "default": None,
                "help_text": "",
                "order": index * 10,
                "metadata": {},
            }
        )
    return {
        "schema_id": "generated-test-form",
        "name": "Generated compatible test form",
        "description": "Temporary input used only by an independent block test.",
        "purpose": "Block smoke test",
        "anonymous": True,
        "consent_text": "",
        "version": 1,
        "metadata": {},
        "sections": [
            {
                "section_id": "main",
                "title": "Pytania testowe",
                "description": "",
                "order": 10,
                "enabled": True,
                "fields": fields,
            }
        ],
    }


def fixture_value(
    artifact_type: str,
    *,
    definition: BlockDefinition | None = None,
    slot_index: int = 0,
) -> ArtifactValue:
    """Return one visible, deterministic input fixture for a typed port."""

    artifact_type = str(artifact_type or "configuration").strip() or "configuration"
    if artifact_type == "*":
        artifact_type = "dataset"
    if artifact_type in TABULAR_ARTIFACT_TYPES:
        frame = compatible_test_frame(definition, slot_index=slot_index)
        return ArtifactValue(
            artifact_type=artifact_type,
            data=frame,
            name=str(frame.attrs.get("ankieterm_source_label") or "Generated compatible test dataset"),
            mime_type="text/csv",
            extension=".csv",
            metadata={"fixture": True, "slot_index": slot_index},
        )
    schema = _form_schema_fixture(definition)
    values: dict[str, Any] = {
        "data_schema": {
            "columns": [
                {"name": str(column), "dtype": str(dtype)}
                for column, dtype in compatible_test_frame(definition, slot_index=slot_index).dtypes.items()
            ]
        },
        "field_mapping": {"source": "target"},
        "value_mapping": {"recommend": {"Tak": "YES", "Nie": "NO"}},
        "form_schema": schema,
        "validated_form_definition": {"schema": schema, "rules": [], "validated": True, "metadata": {}},
        "form_publication": {
            "publication_id": "generated-test-publication",
            "schema": schema,
            "rules": [],
            "version": 1,
            "status": "PUBLISHED",
            "url": "/forms/generated-test-publication",
            "token_mode": "optional",
        },
        "responses": [
            {
                "response_id": f"R-{index + 1:03d}",
                "status": "COMPLETED",
                "answers": {
                    "respondent_id": f"ID-{index + 1:03d}",
                    "satisfaction": (index % 5) + 1,
                    "department": ["Sprzedaż", "Operacje", "IT"][index % 3],
                    "recommend": "Tak" if index % 4 else "Nie",
                    "comment": f"Odpowiedź testowa {index + 1}",
                },
            }
            for index in range(12)
        ],
        "response_statuses": [
            {"response_id": f"R-{index + 1:03d}", "status": "COMPLETED"}
            for index in range(12)
        ],
        "model": {"model_type": "generated-test-model", "version": 1},
        "statistics": {"record_count": 18, "group_count": 3},
        "chart": {
            "spec": {"title": "Generated test chart", "chart_type": "bar", "x": "category", "aggregation": "count"},
            "specs": [{"title": "Generated test chart", "chart_type": "bar", "x": "category", "aggregation": "count"}],
            "html": "<section><h2>Generated test chart</h2></section>",
        },
        "report": {"title": "Generated test report", "html": "<h1>Generated test report</h1>"},
        "file": "generated-test-file.txt",
        "text": {"title": "Generated test text", "content": "Temporary evidence for an independent block test."},
        "configuration": {"generated_test_input": True},
    }
    return ArtifactValue(
        artifact_type=artifact_type,
        data=deepcopy(values.get(artifact_type, {})),
        name=f"Generated compatible {artifact_type}",
        metadata={"fixture": True, "slot_index": slot_index},
    )


class PotentialInputCatalog:
    """List compatible providers and materialize one selected test value."""

    def __init__(
        self,
        library: LibraryRepository,
        projects: ProjectRepository,
        *,
        artifacts: ArtifactRepository | None = None,
        tester: DefinitionTester | None = None,
        datasets: DatasetCatalog | None = None,
    ) -> None:
        self.library = library
        self.projects = projects
        self.artifacts = artifacts or ArtifactRepository(projects)
        self.tester = tester or DefinitionTester(library)
        self.datasets = datasets or DatasetCatalog(library, projects, artifacts=self.artifacts, tester=self.tester)
        self.codec = ArtifactCodec(self.artifacts)

    @staticmethod
    def _accepted(port: PortSpec) -> set[str]:
        return port.accepted_types()

    @staticmethod
    def _definition_runnable(definition: BlockDefinition) -> tuple[bool, str]:
        required = [port.name for port in definition.input_ports if port.required]
        if required:
            return False, "requires upstream input(s): " + ", ".join(required)
        return True, "can be executed independently"

    def candidates_for_port(
        self,
        port: PortSpec,
        *,
        exclude_definition_id: str | None = None,
        include_fixture: bool = True,
    ) -> list[PotentialInputCandidate]:
        accepted = self._accepted(port)
        output: list[PotentialInputCandidate] = []
        seen: set[str] = set()

        def add(candidate: PotentialInputCandidate) -> None:
            if candidate.candidate_id in seen:
                return
            seen.add(candidate.candidate_id)
            output.append(candidate)

        for dataset in self.datasets.candidates():
            if not artifact_type_compatible(dataset.artifact_type, accepted):
                continue
            add(
                PotentialInputCandidate(
                    candidate_id=f"dataset::{dataset.candidate_id}",
                    label=dataset.label,
                    artifact_type=dataset.artifact_type,
                    origin=dataset.origin,
                    source_kind="dataset",
                    available=dataset.available,
                    reason=("ready dataset" if dataset.available else "data source must be configured or uploaded first"),
                    reference_id=dataset.candidate_id,
                    definition_id=dataset.definition_id,
                    project_id=dataset.project_id,
                    instance_id=dataset.instance_id,
                    output_port=dataset.output_port,
                    artifact_id=dataset.artifact_id,
                    version=dataset.version,
                    record_count=dataset.record_count,
                    columns=dataset.columns,
                )
            )

        # Latest non-tabular artifacts produced by real project runs.
        latest: dict[tuple[str, str, str], Any] = {}
        projects = {project.project_id: project for project in self.projects.list_projects(include_archived=False)}
        for project_id in projects:
            for artifact in self.artifacts.list(project_id):
                if not artifact_type_compatible(artifact.artifact_type, accepted):
                    continue
                key = (project_id, artifact.instance_id, artifact.output_port)
                current = latest.get(key)
                if current is None or (artifact.artifact_version, artifact.created_at) > (
                    current.artifact_version,
                    current.created_at,
                ):
                    latest[key] = artifact
        for (project_id, instance_id, output_port), artifact in latest.items():
            candidate_id = f"artifact::{project_id}::{artifact.artifact_id}"
            if candidate_id in seen or artifact.artifact_type in TABULAR_ARTIFACT_TYPES:
                continue
            project = projects.get(project_id)
            instance = project.instances.get(instance_id) if project else None
            add(
                PotentialInputCandidate(
                    candidate_id=candidate_id,
                    label=f"{project.name if project else project_id} / {instance.name if instance else instance_id}.{output_port}",
                    artifact_type=artifact.artifact_type,
                    origin="latest project artifact",
                    source_kind="artifact",
                    available=True,
                    reason="real artifact produced by a project run",
                    project_id=project_id,
                    instance_id=instance_id,
                    output_port=output_port,
                    artifact_id=artifact.artifact_id,
                    version=artifact.artifact_version,
                    record_count=artifact.record_count,
                    columns=tuple(artifact.columns or ()),
                )
            )

        for definition in self.library.list_definitions(include_archived=False, include_drafts=True):
            if definition.definition_id == exclude_definition_id:
                continue
            runnable, reason = self._definition_runnable(definition)
            for output_port in definition.output_ports:
                if not artifact_type_compatible(output_port.artifact_type, accepted):
                    continue
                # Configured data-source outputs already have richer DatasetCatalog entries.
                if definition.category == "data_sources" and output_port.artifact_type in TABULAR_ARTIFACT_TYPES:
                    continue
                add(
                    PotentialInputCandidate(
                        candidate_id=f"definition::{definition.definition_id}::{output_port.name}",
                        label=f"{definition.name} → {output_port.name}",
                        artifact_type=output_port.artifact_type,
                        origin="reusable block output",
                        source_kind="definition",
                        available=runnable,
                        reason=reason,
                        definition_id=definition.definition_id,
                        output_port=output_port.name,
                        version=definition.version,
                    )
                )

        if include_fixture:
            fixture_type = port.artifact_type if port.artifact_type != "*" else "dataset"
            add(
                PotentialInputCandidate(
                    candidate_id=f"fixture::{fixture_type}",
                    label="Generated compatible test input",
                    artifact_type=fixture_type,
                    origin="temporary generated fixture",
                    source_kind="fixture",
                    available=True,
                    reason="generated from the target block contract; never saved in the reusable definition",
                )
            )

        priority = {
            "artifact": 0,
            "dataset": 1,
            "definition": 2,
            "fixture": 3,
        }
        return sorted(
            output,
            key=lambda item: (
                not item.available,
                priority.get(item.source_kind, 9),
                item.label.casefold(),
                item.candidate_id,
            ),
        )

    @staticmethod
    def recommended_candidate_id(
        candidates: Iterable[PotentialInputCandidate],
        *,
        prefer_fixture: bool = True,
    ) -> str | None:
        available = [item for item in candidates if item.available]
        if prefer_fixture:
            fixture = next((item for item in available if item.source_kind == "fixture"), None)
            if fixture is not None:
                return fixture.candidate_id
        return available[0].candidate_id if available else None

    def load_value(
        self,
        candidate: PotentialInputCandidate | str,
        *,
        target_definition: BlockDefinition | None = None,
        slot_index: int = 0,
    ) -> ArtifactValue:
        item = (
            next(
                (
                    value
                    for value in self._all_candidates_for_lookup(target_definition)
                    if value.candidate_id == candidate
                ),
                None,
            )
            if isinstance(candidate, str)
            else candidate
        )
        if item is None:
            raise FileNotFoundError(f"Potential input does not exist: {candidate}")
        if not item.available:
            raise ValueError(item.reason or "The selected provider has no materialized output yet.")
        if item.source_kind == "dataset":
            dataset = self.datasets.get(item.reference_id)
            if dataset is None:
                raise FileNotFoundError(item.reference_id)
            frame = self.datasets.load(dataset)
            return ArtifactValue(
                artifact_type=item.artifact_type,
                data=frame,
                name=item.label,
                mime_type="text/csv",
                extension=".csv",
                metadata={"candidate_id": item.candidate_id, "origin": item.origin},
            )
        if item.source_kind == "artifact":
            if not item.project_id or not item.artifact_id:
                raise ValueError("Project artifact candidate is incomplete.")
            artifact = self.artifacts.get(item.project_id, item.artifact_id)
            if artifact is None:
                raise FileNotFoundError(item.artifact_id)
            return self.codec.load(artifact)
        if item.source_kind == "definition":
            definition = self.library.get_draft(str(item.definition_id)) or self.library.get(str(item.definition_id))
            if definition is None:
                raise FileNotFoundError(str(item.definition_id))
            result, outputs = self.tester.run(definition, config=definition.default_config, inputs={})
            if result.status != "PASSED":
                raise ValueError(result.message)
            value = outputs.get(str(item.output_port or ""))
            if value is None:
                raise ValueError(f"Definition did not produce output port {item.output_port}.")
            return value
        if item.source_kind == "fixture":
            return fixture_value(item.artifact_type, definition=target_definition, slot_index=slot_index)
        raise ValueError(f"Unsupported potential input kind: {item.source_kind}")

    def _all_candidates_for_lookup(self, target_definition: BlockDefinition | None) -> list[PotentialInputCandidate]:
        if target_definition is None:
            return []
        output: list[PotentialInputCandidate] = []
        for port in target_definition.input_ports:
            output.extend(
                self.candidates_for_port(
                    port,
                    exclude_definition_id=target_definition.definition_id,
                    include_fixture=True,
                )
            )
        return output


__all__ = [
    "PotentialInputCandidate",
    "PotentialInputCatalog",
    "TABULAR_ARTIFACT_TYPES",
    "compatible_test_frame",
    "fixture_value",
]
