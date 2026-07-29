from __future__ import annotations

from pathlib import Path

import pandas as pd

from ankieterm_blocks.input_catalog import PotentialInputCatalog, fixture_value
from ankieterm_blocks.samples import install_samples
from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository
from ankieterm_blocks.testing import DefinitionTester

ROOT = Path(__file__).resolve().parents[1]


def _repositories(tmp_path: Path):
    paths = PlatformPaths(tmp_path)
    paths.base = ROOT
    paths.library = tmp_path / "BlockLibrary"
    paths.projects = tmp_path / "Projects_Graph"
    paths.library.mkdir(parents=True, exist_ok=True)
    paths.projects.mkdir(parents=True, exist_ok=True)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    install_samples(library, projects)
    return paths, library, projects


def _fixture_inputs(definition):
    inputs = {}
    for port in definition.input_ports:
        if not port.required:
            continue
        values = [
            fixture_value(port.artifact_type, definition=definition, slot_index=index)
            for index in range(2 if port.multiple and definition.implementation == "join" else 1)
        ]
        inputs[port.name] = values if port.multiple else values[0]
    return inputs


def test_filter_and_other_dataset_blocks_see_real_configured_sources(tmp_path: Path) -> None:
    _, library, projects = _repositories(tmp_path)
    catalog = PotentialInputCatalog(library, projects)
    definition = library.get_draft("def_filter")
    assert definition is not None
    dataset_port = definition.input_ports[0]

    candidates = catalog.candidates_for_port(dataset_port, exclude_definition_id=definition.definition_id)
    configured_sources = {
        item.definition_id: item
        for item in candidates
        if item.source_kind == "dataset" and item.definition_id
    }
    assert {
        "def_data_source_csv",
        "def_data_source_v1",
        "def_data_source_v2",
        "def_data_source_crm",
    }.issubset(configured_sources)
    assert all(configured_sources[item].available for item in configured_sources)
    assert any(item.source_kind == "fixture" and item.available for item in candidates)

    selected = configured_sources["def_data_source_csv"]
    value = catalog.load_value(selected, target_definition=definition)
    assert value.artifact_type == "dataset"
    assert isinstance(value.data, pd.DataFrame)
    assert len(value.data) == 480
    assert value.data.attrs["ankieterm_source_label"] == "Respondenci demonstracyjni — 480 rekordów"


def test_every_input_port_exposes_at_least_one_selectable_potential_input(tmp_path: Path) -> None:
    _, library, projects = _repositories(tmp_path)
    catalog = PotentialInputCatalog(library, projects)

    for definition in library.list_definitions(include_drafts=True):
        for port in definition.input_ports:
            candidates = catalog.candidates_for_port(
                port,
                exclude_definition_id=definition.definition_id,
                include_fixture=True,
            )
            assert candidates, f"{definition.definition_id}.{port.name} has no candidates"
            assert any(item.available for item in candidates), (
                f"{definition.definition_id}.{port.name} has no selectable candidate"
            )
            fixture = next((item for item in candidates if item.source_kind == "fixture"), None)
            assert fixture is not None and fixture.available
            value = catalog.load_value(fixture, target_definition=definition)
            assert value.artifact_type in port.accepted_types() or port.artifact_type == "*"


def test_all_ready_definitions_pass_independent_fixture_smoke_test(tmp_path: Path) -> None:
    _, library, _ = _repositories(tmp_path)
    tester = DefinitionTester(library)
    failures: dict[str, str] = {}

    definitions = library.list_definitions(include_drafts=True)
    assert len(definitions) == 46
    for definition in definitions:
        result, outputs = tester.run(
            definition,
            config=definition.default_config,
            inputs=_fixture_inputs(definition),
        )
        if result.status != "PASSED":
            failures[definition.definition_id] = result.message
            continue
        if result.output_summary.get("interactive_wait"):
            # A live Response Collector is healthy when it deliberately pauses
            # instead of fabricating a response during an isolated block test.
            assert outputs == {}
            continue
        assert outputs, definition.definition_id
        assert set(outputs).issubset({port.name for port in definition.output_ports})

    assert failures == {}
