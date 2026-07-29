from __future__ import annotations

from types import SimpleNamespace

import pandas as pd

from ankieterm_blocks.config_contracts import validate_block_config
from ankieterm_blocks.dataset_context import (
    canonical_dataset_ref,
    publish_shared_input_context,
    select_primary_artifact_value,
    select_primary_frame,
    set_shared_primary_dataset_ref,
    shared_input_context_key,
    shared_primary_dataset_ref,
)
from core.app_state import AppState


def _frame(columns: dict[str, list[object]], *, source_id: str, source_port: str, artifact_type: str) -> pd.DataFrame:
    frame = pd.DataFrame(columns)
    frame.attrs.update(
        ankieterm_source_label=f"{source_id}.{source_port}",
        ankieterm_source_id=source_id,
        ankieterm_source_port=source_port,
        ankieterm_artifact_type=artifact_type,
        ankieterm_input_port="datasets",
    )
    return frame


def test_clustering_report_prefers_grouped_dataset_even_when_matching_is_first() -> None:
    matching = _frame(
        {"source_record": [1], "candidate_record": [2], "final_score": [0.8]},
        source_id="matching",
        source_port="matching",
        artifact_type="matching_result",
    )
    grouped = _frame(
        {"age_band": ["25-34"], "_group_id": [2]},
        source_id="grouping",
        source_port="grouped_dataset",
        artifact_type="grouped_dataset",
    )
    ref, selected, descriptors = select_primary_frame(
        {"datasets ← matching": matching, "datasets ← grouping": grouped},
        {"report_type": "clustering", "group_column": "_group_id"},
    )
    assert ref == "grouping::grouped_dataset"
    assert selected is grouped
    assert "_group_id" in selected.columns
    assert any(item["group_column"] == "_group_id" for item in descriptors)


def test_explicit_primary_dataset_reference_is_respected() -> None:
    raw = _frame(
        {"age_band": ["25-34"]},
        source_id="raw",
        source_port="dataset",
        artifact_type="dataset",
    )
    grouped = _frame(
        {"age_band": ["25-34"], "cluster_id": [1]},
        source_id="grouping",
        source_port="grouped_dataset",
        artifact_type="grouped_dataset",
    )
    ref, selected, _ = select_primary_frame(
        {"raw": raw, "grouped": grouped},
        {
            "report_type": "general",
            "primary_dataset_ref": "raw::dataset",
            "group_column": "_group_id",
        },
    )
    assert ref == "raw::dataset"
    assert selected is raw


def test_sharedvar_publishes_safe_descriptors_and_selection() -> None:
    state = AppState.instance()
    state._store.clear()
    state._persistent_keys.clear()
    grouped = _frame(
        {"age_band": ["25-34"], "_group_id": [3]},
        source_id="grouping",
        source_port="grouped_dataset",
        artifact_type="grouped_dataset",
    )
    descriptors = publish_shared_input_context("project", "report", {"grouped": grouped})
    assert descriptors[0]["ref"] == "grouping::grouped_dataset"
    assert descriptors[0]["columns"] == ["age_band", "_group_id"]
    stored = state.get(shared_input_context_key("project", "report"))
    assert stored == descriptors
    set_shared_primary_dataset_ref("project", "report", "grouping::grouped_dataset")
    assert shared_primary_dataset_ref("project", "report") == "grouping::grouped_dataset"
    # Raw frames are deliberately not copied into SharedVar/AppState.
    assert all(not isinstance(value, pd.DataFrame) for value in state._store.values())


def test_runtime_primary_selection_uses_grouped_artifact_and_group_column() -> None:
    raw = SimpleNamespace(
        artifact_type="dataset",
        data=pd.DataFrame({"age_band": ["25-34"]}),
        columns=["age_band"],
        metadata={
            "connection_source_id": "raw",
            "connection_source_port": "dataset",
        },
    )
    grouped = SimpleNamespace(
        artifact_type="grouped_dataset",
        data=pd.DataFrame({"age_band": ["25-34"], "_group_id": [1]}),
        columns=["age_band", "_group_id"],
        metadata={
            "connection_source_id": "grouping",
            "connection_source_port": "grouped_dataset",
            "group_column": "_group_id",
        },
    )
    selected, descriptor = select_primary_artifact_value(
        {"datasets": [raw, grouped]},
        {"report_type": "clustering", "group_column": "_group_id"},
    )
    assert selected is grouped
    assert descriptor["ref"] == canonical_dataset_ref(source_id="grouping", source_port="grouped_dataset")
    assert descriptor["group_column"] == "_group_id"


def test_report_contract_accepts_primary_dataset_and_group_column() -> None:
    config = validate_block_config(
        "report",
        {
            "report_type": "clustering",
            "primary_dataset_ref": "grouping::grouped_dataset",
            "group_column": "_group_id",
        },
    )
    assert config["primary_dataset_ref"] == "grouping::grouped_dataset"
    assert config["group_column"] == "_group_id"


def test_sample_clustering_report_uses_grouped_dataset_with_group_id(tmp_path) -> None:
    from tests.test_guided_report_builder_3_3_30 import _workspace
    from ankieterm_blocks.models import ExecutionMode, RuntimeStatus
    from ankieterm_blocks.runtime import ProjectRuntime
    from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS
    from ankieterm_blocks.storage import ArtifactRepository, ExecutionRepository

    library, projects, _editor, _validator = _workspace(tmp_path)
    artifacts = ArtifactRepository(projects)
    runtime = ProjectRuntime(library, projects, artifacts, ExecutionRepository(projects))
    execution = runtime.run(SAMPLE_PROJECT_IDS["clustering"], mode=ExecutionMode.ALL)
    assert execution.status == RuntimeStatus.READY, execution.error
    report_artifact = artifacts.latest_for_port(
        SAMPLE_PROJECT_IDS["clustering"],
        "cl_report",
        "report",
    )
    assert report_artifact is not None
    assert report_artifact.metadata["primary_dataset_ref"] == "cl_group::grouped_dataset"
    assert report_artifact.metadata["primary_dataset_type"] == "grouped_dataset"
    assert report_artifact.metadata["group_column"] == "_group_id"
    assert "_group_id" in report_artifact.metadata["columns"]
