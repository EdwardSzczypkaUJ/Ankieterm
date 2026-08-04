from __future__ import annotations

import json
import shutil
from pathlib import Path

from ankieterm_blocks.catalog import CatalogError, load_catalog
from ankieterm_blocks.dataset_catalog import DatasetCatalog
from ankieterm_blocks.graph import GraphEditorService
from ankieterm_blocks.models import (
    BlockDefinition,
    BlockInstance,
    Connection,
    PortSpec,
    ProjectGraph,
    RuntimeStatus,
    VersionMode,
)
from ankieterm_blocks.samples import install_samples
from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository
from ankieterm_blocks.ui_projection import GraphProjectionBuilder
from ankieterm_blocks.version import BLOCK_PLATFORM_VERSION

ROOT = Path(__file__).resolve().parents[1]


def _published(
    library: LibraryRepository,
    definition_id: str,
    *,
    inputs: list[PortSpec] | None = None,
    outputs: list[PortSpec] | None = None,
) -> BlockDefinition:
    library.create(
        BlockDefinition(
            definition_id=definition_id,
            block_type=definition_id,
            category="tests",
            name=definition_id,
            input_ports=inputs or [],
            output_ports=outputs or [],
            implementation="passthrough",
        )
    )
    return library.publish(definition_id, change_note="test")


def _instance(instance_id: str, definition_id: str) -> BlockInstance:
    return BlockInstance(
        instance_id=instance_id,
        definition_id=definition_id,
        name=instance_id,
        version_mode=VersionMode.PINNED,
        definition_version=1,
        resolved_version=1,
        status=RuntimeStatus.READY,
    )


def _sample_workspace(tmp_path: Path):
    source_data = ROOT / "examples" / "block_platform" / "data"
    target_data = tmp_path / "examples" / "block_platform" / "data"
    shutil.copytree(source_data, target_data, dirs_exist_ok=True)
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    return paths, library, projects


def test_examples_are_declarative_json_catalog_not_python_graphs() -> None:
    samples_source = (ROOT / "ankieterm_blocks" / "samples.py").read_text(encoding="utf-8")
    assert "ProjectGraph(" not in samples_source
    assert "BlockDefinition(" not in samples_source
    assert "load_catalog" in samples_source
    assert "install_catalog" in samples_source

    catalog = load_catalog(app_root=ROOT)
    assert len(catalog.definitions) == 46
    assert len(catalog.projects) == len(json.loads((ROOT / "examples/block_platform/catalog/catalog.json").read_text(encoding="utf-8"))["project_files"])
    assert catalog.project_aliases["ankieter"] == "project_ankieter_full"
    assert all(path.suffix in {".json", ".yaml", ".yml"} for path in catalog.source_files)
    assert all(project.metadata["catalog_file"].startswith("projects/") for project in catalog.projects)
    assert all(definition.metadata["catalog_file"].startswith("definitions/") for definition in catalog.definitions)


def test_catalog_rejects_path_escape(tmp_path: Path) -> None:
    root = tmp_path / "catalog"
    root.mkdir()
    (root / "catalog.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "definition_files": ["../outside.json"],
                "project_files": ["projects/project.json"],
            }
        ),
        encoding="utf-8",
    )
    try:
        load_catalog(root, app_root=tmp_path)
    except CatalogError as exc:
        assert "escapes its root" in str(exc)
    else:  # pragma: no cover - defensive
        raise AssertionError("Unsafe catalog path was accepted")


def test_declarative_catalog_install_is_idempotent_and_dataset_catalog_lists_sources(tmp_path: Path) -> None:
    _paths, library, projects = _sample_workspace(tmp_path)
    first = install_samples(library, projects)
    second = install_samples(library, projects)
    assert len(first["definitions"]) == 46
    assert len(first["projects"]) == len(load_catalog(app_root=ROOT).projects)
    assert second == {"definitions": [], "projects": []}

    datasets = DatasetCatalog(library, projects)
    candidates = datasets.candidates(include_artifacts=False)
    assert candidates
    assert all(candidate.source_kind == "definition" for candidate in candidates)
    generic = next(candidate for candidate in candidates if candidate.definition_id == "def_data_source_csv")
    assert generic.available is True
    ready_frame = datasets.load(generic)
    assert len(ready_frame) == 480
    assert len(ready_frame.columns) == 13

    unconfigured = library.get_draft("def_data_source_csv").model_copy(deep=True)
    unconfigured.definition_id = "unconfigured_source"
    unconfigured.name = "Unconfigured source"
    unconfigured.parent_definition_id = None
    unconfigured.parent_version = None
    unconfigured.default_config = {
        **unconfigured.default_config,
        "source_mode": "existing_path",
        "path": "",
        "url": "",
        "records": [],
        "original_filename": "",
        "managed_upload": False,
    }
    library.create(unconfigured)
    candidates = DatasetCatalog(library, projects).candidates(include_artifacts=False)
    blank = next(candidate for candidate in candidates if candidate.definition_id == unconfigured.definition_id)
    assert blank.available is False

    configured = library.get_draft("def_data_source_csv").model_copy(deep=True)
    configured.definition_id = "configured_inline_source"
    configured.name = "Configured inline source"
    configured.parent_definition_id = "def_data_source_csv"
    configured.parent_version = 1
    configured.default_config = {
        **configured.default_config,
        "source_mode": "inline",
        "records": [
            {"record_id": 1, "group": "A"},
            {"record_id": 2, "group": "B"},
        ],
    }
    library.create(configured)
    library.publish(configured.definition_id, change_note="configured test source")

    candidates = DatasetCatalog(library, projects).candidates(include_artifacts=False)
    example = next(candidate for candidate in candidates if candidate.definition_id == configured.definition_id)
    assert example.available is True
    frame = datasets.load(example)
    assert not frame.empty
    assert frame.attrs["ankieterm_source_id"] == example.candidate_id
    assert frame.attrs["ankieterm_source_kind"] == "reusable data source"


def test_bind_input_replaces_single_dataset_connection_atomically(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    editor = GraphEditorService(library, projects)
    _published(library, "source", outputs=[PortSpec(name="dataset", artifact_type="dataset")])
    _published(
        library,
        "filter",
        inputs=[PortSpec(name="dataset", artifact_type="dataset")],
        outputs=[PortSpec(name="dataset", artifact_type="dataset")],
    )
    project = ProjectGraph(
        project_id="binding-project",
        name="Binding project",
        status=RuntimeStatus.READY,
        instances={
            "s1": _instance("s1", "source"),
            "s2": _instance("s2", "source"),
            "f": _instance("f", "filter"),
        },
    )
    projects.create(project)
    editor.connect(
        project.project_id,
        Connection(source_instance_id="s1", source_port="dataset", target_instance_id="f", target_port="dataset"),
    )
    editor.bind_input(
        project.project_id,
        Connection(source_instance_id="s2", source_port="dataset", target_instance_id="f", target_port="dataset"),
    )
    saved = projects.get(project.project_id)
    assert saved is not None
    incoming = [item for item in saved.connections if item.target_instance_id == "f" and item.target_port == "dataset"]
    assert len(incoming) == 1
    assert incoming[0].source_instance_id == "s2"
    assert saved.instances["f"].status == RuntimeStatus.STALE


def test_graph_projection_hides_occupied_single_input_and_invalid_drag_targets(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    editor = GraphEditorService(library, projects)
    _published(library, "source", outputs=[PortSpec(name="dataset", artifact_type="dataset")])
    _published(
        library,
        "filter",
        inputs=[PortSpec(name="dataset", artifact_type="dataset", multiple=False)],
        outputs=[PortSpec(name="dataset", artifact_type="dataset")],
    )
    project = ProjectGraph(
        project_id="projection-project",
        name="Projection project",
        instances={
            "s1": _instance("s1", "source"),
            "s2": _instance("s2", "source"),
            "f": _instance("f", "filter"),
        },
    )
    projects.create(project)
    editor.connect(
        project.project_id,
        Connection(source_instance_id="s1", source_port="dataset", target_instance_id="f", target_port="dataset"),
    )
    saved = projects.get(project.project_id)
    assert saved is not None
    nodes, _edges = GraphProjectionBuilder(library, projects).build(saved)
    filter_node = next(node for node in nodes if node["id"] == "f")
    input_port = filter_node["inputs"][0]
    assert input_port["connected"] is True
    assert input_port["connection_count"] == 1
    assert input_port["compatible_sources"] == []
    assert "replace" in input_port["incompatibility_reason"].casefold()


def test_static_ui_contract_exposes_visible_dataset_and_question_workflows() -> None:
    library_panel = (ROOT / "ui" / "panels" / "block_library_panel.py").read_text(encoding="utf-8")
    graph_panel = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    friendly = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    projection = (ROOT / "ankieterm_blocks" / "ui_projection.py").read_text(encoding="utf-8")
    frontend = (ROOT / "ankieterm_blocks" / "graph_component" / "frontend" / "build" / "index.html").read_text(encoding="utf-8")
    config = json.loads((ROOT / "config" / "config.json").read_text(encoding="utf-8"))

    assert config["sac"]["open_all"] is False
    assert "Available datasets" in library_panel
    assert "Latest project datasets" in library_panel
    assert "definition-item::" in library_panel
    assert "NEEDS ATTENTION" in library_panel
    assert "Execution input dataset" in graph_panel
    assert "Input dataset for port {port}" in graph_panel
    assert "JOIN input datasets" in graph_panel
    assert "Only type-compatible, non-cyclic datasets" in graph_panel
    assert "Add first question" in friendly
    assert "Question cards" in friendly
    assert "Bulk table" in friendly
    assert "connection_count" in projection
    assert "animateView" in frontend
    assert "prefers-reduced-motion" in frontend


def test_release_has_no_legacy_patch_or_migration_tooling() -> None:
    assert not (ROOT / "scripts" / "apply_patch_3_3_template.py").exists()
    assert not (ROOT / "scripts" / "build_release_3_3.py").exists()
    installation_path = ROOT / f"INSTALLATION_{BLOCK_PLATFORM_VERSION}.md"
    assert installation_path.is_file(), installation_path
    installation = installation_path.read_text(encoding="utf-8")
    assert "apply_patch.py" not in installation
    assert "nowego katalogu" in installation or "nowym katalogu" in installation
