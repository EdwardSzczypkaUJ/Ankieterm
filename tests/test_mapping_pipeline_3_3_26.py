from __future__ import annotations

from pathlib import Path

import pandas as pd

from ankieterm_blocks.data_mapping import (
    apply_column_mapping_frame,
    apply_value_mapping_frame,
    value_mapping_for_column_from_rows,
)
from ankieterm_blocks.models import (
    BlockDefinition,
    BlockInstance,
    Connection,
    ExecutionMode,
    PortSpec,
    ProjectGraph,
    RuntimeStatus,
    VersionMode,
)
from ankieterm_blocks.runtime import ProjectRuntime
from ankieterm_blocks.storage import (
    ArtifactRepository,
    ExecutionRepository,
    LibraryRepository,
    PlatformPaths,
    ProjectRepository,
)

ROOT = Path(__file__).resolve().parents[1]


def _publish(
    library: LibraryRepository,
    *,
    definition_id: str,
    implementation: str,
    default_config: dict,
    inputs: list[PortSpec] | None = None,
    outputs: list[PortSpec] | None = None,
) -> None:
    library.create(
        BlockDefinition(
            definition_id=definition_id,
            block_type=implementation,
            category="tests",
            name=definition_id,
            implementation=implementation,
            default_config=default_config,
            input_ports=inputs or [],
            output_ports=outputs or [],
        )
    )
    library.publish(definition_id, change_note="3.3.26 mapping pipeline test")


def _instance(instance_id: str, definition_id: str) -> BlockInstance:
    return BlockInstance(
        instance_id=instance_id,
        definition_id=definition_id,
        definition_version=1,
        resolved_version=1,
        version_mode=VersionMode.PINNED,
        name=instance_id,
        status=RuntimeStatus.PENDING,
    )


def _pipeline(tmp_path: Path):
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    artifacts = ArtifactRepository(projects)
    executions = ExecutionRepository(projects)

    dataset_in = [PortSpec(name="dataset", artifact_type="dataset")]
    dataset_out = [PortSpec(name="dataset", artifact_type="dataset")]
    _publish(
        library,
        definition_id="def_source",
        implementation="data_source",
        default_config={
            "source_mode": "inline",
            "name": "People",
            "format": "auto",
            "records": [
                {"age": "18-24", "fav_place": "Mountains", "education": "Higher"},
                {"age": "25-34", "fav_place": "Sea", "education": "Secondary"},
                {"age": "25-34", "fav_place": "Mountains", "education": "Higher"},
            ],
        },
        outputs=dataset_out,
    )
    _publish(
        library,
        definition_id="def_model",
        implementation="data_model",
        default_config={"types": {}, "roles": {}, "nullable": {}, "strict": True},
        inputs=dataset_in,
        outputs=[
            PortSpec(name="dataset", artifact_type="dataset"),
            PortSpec(name="schema", artifact_type="data_schema"),
        ],
    )
    _publish(
        library,
        definition_id="def_columns",
        implementation="column_mapping",
        default_config={"mapping": {"fav_place": "favourite_place"}, "strict": True},
        inputs=dataset_in,
        outputs=dataset_out,
    )
    _publish(
        library,
        definition_id="def_values",
        implementation="value_mapping",
        default_config={
            "mappings": {
                "favourite_place": {"Mountains": "MOUNTAIN", "Sea": "SEA"},
                "education": {"Higher": "HIGHER_EDUCATION"},
            },
            "strict": False,
        },
        inputs=dataset_in,
        outputs=dataset_out,
    )

    project = ProjectGraph(
        project_id="mapping-pipeline",
        name="Mapping pipeline",
        instances={
            "source": _instance("source", "def_source"),
            "model": _instance("model", "def_model"),
            "columns": _instance("columns", "def_columns"),
            "values": _instance("values", "def_values"),
        },
        connections=[
            Connection(
                connection_id="c1",
                source_instance_id="source",
                source_port="dataset",
                target_instance_id="model",
                target_port="dataset",
            ),
            Connection(
                connection_id="c2",
                source_instance_id="model",
                source_port="dataset",
                target_instance_id="columns",
                target_port="dataset",
            ),
            Connection(
                connection_id="c3",
                source_instance_id="columns",
                source_port="dataset",
                target_instance_id="values",
                target_port="dataset",
            ),
        ],
    )
    projects.create(project)
    runtime = ProjectRuntime(library, projects, artifacts, executions)
    return library, projects, artifacts, runtime


def test_changed_target_automatically_enables_value_mapping() -> None:
    result = value_mapping_for_column_from_rows(
        [
            {
                "map": False,
                "source_value": "Mountains",
                "target_value": "MOUNTAIN",
            },
            {
                "map": False,
                "source_value": "Sea",
                "target_value": "Sea",
            },
        ]
    )
    assert result == {"Mountains": "MOUNTAIN"}


def test_column_then_multiple_value_mappings_share_one_canonical_result() -> None:
    source = pd.DataFrame(
        {
            "fav_place": ["Mountains", "Sea", "Mountains"],
            "education": ["Higher", "Secondary", "Higher"],
        }
    )
    renamed, column_meta = apply_column_mapping_frame(
        source,
        {"fav_place": "favourite_place"},
    )
    mapped, value_meta = apply_value_mapping_frame(
        renamed,
        {
            "favourite_place": {"Mountains": "MOUNTAIN", "Sea": "SEA"},
            "education": {"Higher": "HIGHER_EDUCATION"},
        },
    )

    assert renamed.columns.tolist() == ["favourite_place", "education"]
    assert column_meta["applied_mapping"] == {"fav_place": "favourite_place"}
    assert mapped["favourite_place"].tolist() == ["MOUNTAIN", "SEA", "MOUNTAIN"]
    assert mapped["education"].tolist() == ["HIGHER_EDUCATION", "Secondary", "HIGHER_EDUCATION"]
    assert value_meta["mapped_values"] == {"favourite_place": 3, "education": 2}



def test_value_mapping_migrates_an_old_column_key_using_upstream_lineage() -> None:
    source = pd.DataFrame({"fav_place": ["Mountains", "Sea"]})
    renamed, _metadata = apply_column_mapping_frame(
        source,
        {"fav_place": "favourite_place"},
    )
    mapped, metadata = apply_value_mapping_frame(
        renamed,
        {"fav_place": {"Mountains": "MOUNTAIN", "Sea": "SEA"}},
    )
    assert mapped["favourite_place"].tolist() == ["MOUNTAIN", "SEA"]
    assert metadata["migrated_mapping_columns"] == [
        {"source": "fav_place", "target": "favourite_place"}
    ]

def test_single_value_mapping_run_executes_all_missing_prerequisites(tmp_path: Path) -> None:
    _library, _projects, artifacts, runtime = _pipeline(tmp_path)

    preview = runtime.preview_plan(
        "mapping-pipeline",
        mode=ExecutionMode.SINGLE_NODE,
        from_instance_id="values",
    )
    assert preview.blockers == ()
    assert preview.plan == ("source", "model", "columns", "values")
    assert preview.prerequisite_nodes == ("source", "model", "columns")

    execution = runtime.run(
        "mapping-pipeline",
        mode=ExecutionMode.SINGLE_NODE,
        from_instance_id="values",
    )
    assert execution.status == RuntimeStatus.READY, execution.error
    assert execution.plan == ["source", "model", "columns", "values"]

    artifact = artifacts.latest_for_port("mapping-pipeline", "values", "dataset")
    assert artifact is not None
    loaded = runtime.codec.load(artifact)
    assert isinstance(loaded.data, pd.DataFrame)
    assert set(loaded.data.columns) == {"age", "favourite_place", "education"}
    assert loaded.data["favourite_place"].tolist() == ["MOUNTAIN", "SEA", "MOUNTAIN"]
    assert loaded.data["education"].tolist() == ["HIGHER_EDUCATION", "Secondary", "HIGHER_EDUCATION"]

    column_artifact = artifacts.latest_for_port("mapping-pipeline", "columns", "dataset")
    assert column_artifact is not None
    column_loaded = runtime.codec.load(column_artifact)
    assert column_loaded.data.attrs["ankieterm_column_mapping"] == {"fav_place": "favourite_place"}


def test_planner_recalculates_ready_prerequisite_when_saved_config_drifted(tmp_path: Path) -> None:
    _library, projects, _artifacts, runtime = _pipeline(tmp_path)
    first = runtime.run(
        "mapping-pipeline",
        mode=ExecutionMode.SINGLE_NODE,
        from_instance_id="values",
    )
    assert first.status == RuntimeStatus.READY

    # Simulate a project saved by an older/interrupted UI: the config changed,
    # but status propagation did not. Artifact/config comparison must still add
    # the changed prerequisite and every affected intermediate block.
    project = projects.get("mapping-pipeline")
    assert project is not None
    project.instances["model"].local_overrides = {
        "roles": {"age": "identifier"},
    }
    project.instances["model"].local_revision += 1
    for instance in project.instances.values():
        instance.status = RuntimeStatus.READY
    projects.save(project, expected_revision=project.graph_revision, increment_revision=True)

    preview = runtime.preview_plan(
        "mapping-pipeline",
        mode=ExecutionMode.SINGLE_NODE,
        from_instance_id="values",
    )
    assert preview.blockers == ()
    assert preview.plan == ("model", "columns", "values")
    assert preview.prerequisite_nodes == ("model", "columns")
    assert "source" in preview.reused_prerequisite_nodes



def test_mapping_local_override_round_trip_is_not_empty(tmp_path: Path) -> None:
    from ankieterm_blocks.editor_support import deep_diff, deep_merge
    from ankieterm_blocks.graph import GraphEditorService

    library, projects, _artifacts, _runtime = _pipeline(tmp_path)
    editor = GraphEditorService(library, projects)
    definition = library.get("def_columns", version=1)
    assert definition is not None
    effective = deep_merge(
        definition.default_config,
        {"mapping": {"fav_place": "preferred_place", "education": "education_level"}},
    )
    override = deep_diff(definition.default_config, effective)
    assert override == {
        "mapping": {
            "fav_place": "preferred_place",
            "education": "education_level",
        }
    }

    editor.update_instance(
        "mapping-pipeline",
        "columns",
        local_overrides=override,
    )
    saved = projects.get("mapping-pipeline")
    assert saved is not None
    assert saved.instances["columns"].local_overrides == override
    assert saved.instances["columns"].status == RuntimeStatus.STALE
    assert saved.instances["values"].status == RuntimeStatus.STALE

def test_project_editor_exposes_draft_overrides_and_prerequisite_plan() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    assert "Local override to be saved" in source
    assert "Effective configuration" in source
    assert "prerequisite block(s) will run first" in source
    assert "Execution order" in source
    assert "reset_editor_state(" in source[source.index("def _save_instance_configuration") :]


def test_mapping_editors_use_stable_internal_columns_and_shared_runtime_helpers() -> None:
    editor = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    executor = (ROOT / "ankieterm_blocks" / "executors.py").read_text(encoding="utf-8")
    assert '"source_column"' in editor
    assert '"target_column"' in editor
    assert '"source_value"' in editor
    assert '"target_value"' in editor
    assert "value_mapping.rows.v2" in editor
    assert "apply_column_mapping_frame" in executor
    assert "apply_value_mapping_frame" in executor
