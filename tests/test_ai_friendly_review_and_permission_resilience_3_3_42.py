from __future__ import annotations

import os
from pathlib import Path

from ankieterm_blocks.assistance_review import (
    column_mapping_collisions,
    column_mapping_from_review_rows,
    column_mapping_review_rows,
    data_model_review_rows,
    data_model_values_from_review_rows,
    decode_proposal_changes,
    value_mapping_review_rows,
    value_mappings_from_review_rows,
)
from ankieterm_blocks.storage import AtomicJsonStore, LibraryRepository, PlatformPaths, ProjectRepository
from survey_studio.ai import StructuredConfigChange

ROOT = Path(__file__).resolve().parents[1]


def test_column_mapping_ai_proposal_is_a_readable_editable_table() -> None:
    change = StructuredConfigChange(
        path="/mapping",
        value_json='{"age": "age_band", "edu_level": "education_level"}',
        reason="Use stable analytical names.",
        confidence=0.91,
    )
    decoded = decode_proposal_changes({"mapping": {"age": "age"}}, [change])
    assert decoded[0].proposed == {"age": "age_band", "edu_level": "education_level"}

    rows = column_mapping_review_rows(
        {"age": "age"},
        decoded[0].proposed,
        reason=decoded[0].reason,
        confidence=decoded[0].confidence,
    )
    assert rows == [
        {
            "apply": True,
            "source_column": "age",
            "current_output_name": "age",
            "proposed_output_name": "age_band",
            "reason": "Use stable analytical names.",
            "confidence": 0.91,
        },
        {
            "apply": True,
            "source_column": "edu_level",
            "current_output_name": "edu_level",
            "proposed_output_name": "education_level",
            "reason": "Use stable analytical names.",
            "confidence": 0.91,
        },
    ]

    rows[0]["proposed_output_name"] = "respondent_age_band"
    merged = column_mapping_from_review_rows({}, rows)
    assert merged == {
        "age": "respondent_age_band",
        "edu_level": "education_level",
    }
    assert column_mapping_collisions(merged, ["age", "edu_level", "gender"]) == {}


def test_column_mapping_ai_review_detects_duplicate_target_names() -> None:
    mapping = column_mapping_from_review_rows(
        {},
        [
            {"apply": True, "source_column": "age", "proposed_output_name": "segment"},
            {"apply": True, "source_column": "edu_level", "proposed_output_name": "segment"},
        ],
    )
    assert column_mapping_collisions(mapping, ["age", "edu_level"]) == {
        "segment": ["age", "edu_level"]
    }


def test_value_mapping_ai_proposal_shows_original_current_and_proposed_values() -> None:
    rows = value_mapping_review_rows(
        {"fav_place": {"W górach": "góry"}},
        {"fav_place": {"W górach": "mountains", "Nad wodą": "water"}},
        reason="Normalise labels.",
        confidence=0.8,
    )
    assert rows[0]["column"] == "fav_place"
    assert rows[0]["source_value"] == "W górach"
    assert rows[0]["current_mapped_value"] == "góry"
    assert rows[0]["proposed_mapped_value"] == "mountains"
    rows[1]["proposed_mapped_value"] = "waterside"
    merged = value_mappings_from_review_rows(
        {"fav_place": {"W górach": "góry"}},
        {"fav_place": {"W górach": "mountains", "Nad wodą": "water"}},
        rows,
    )
    assert merged["fav_place"] == {
        "W górach": "mountains",
        "Nad wodą": "waterside",
    }


def test_data_model_ai_proposal_is_reviewed_per_column_and_setting() -> None:
    rows = data_model_review_rows(
        {"age": "string"},
        {"age": "feature"},
        {"age": True},
        {"age": "category", "score": "float"},
        {"age": "feature", "score": "target"},
        {"age": False, "score": True},
    )
    assert [row["column"] for row in rows] == ["age", "score"]
    rows[1]["proposed_role"] = "feature"
    types, roles, nullable = data_model_values_from_review_rows({}, {}, {}, rows)
    assert types == {"age": "category", "score": "float"}
    assert roles == {"age": "feature", "score": "feature"}
    assert nullable == {"age": False, "score": True}


def test_ai_proposal_source_uses_friendly_tables_before_optional_json() -> None:
    source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    assert "Column rename suggestions" in source
    assert "Value normalisation suggestions" in source
    assert "Column model suggestions" in source
    assert "AI/local proposal" in source
    assert "Complete technical proposal JSON — expert use only" in source
    assert source.index("Column rename suggestions") < source.index("Complete technical proposal JSON — expert use only")


def test_list_releases_is_read_only_and_does_not_create_a_directory(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)
    projects = ProjectRepository(paths)
    project_id = "project_read_only_overview"
    projects.project_dir(project_id).mkdir(parents=True, exist_ok=True)
    release_dir = projects.project_dir(project_id) / "releases"
    assert not release_dir.exists()
    assert projects.list_releases(project_id) == []
    assert not release_dir.exists()


def test_project_scan_records_permission_error_instead_of_crashing(tmp_path: Path, monkeypatch) -> None:
    paths = PlatformPaths(tmp_path)
    projects = ProjectRepository(paths)
    original_iterdir = Path.iterdir

    def guarded_iterdir(path: Path):
        if path == paths.projects:
            raise PermissionError(13, "Access denied")
        return original_iterdir(path)

    monkeypatch.setattr(Path, "iterdir", guarded_iterdir)
    assert projects.list_projects(include_archived=True) == []
    issues = projects.access_errors(clear=True)
    assert len(issues) == 1
    assert issues[0]["operation"] == "list projects"
    assert issues[0]["error_type"] == "PermissionError"


def test_atomic_json_replace_retries_a_transient_windows_permission_error(
    tmp_path: Path, monkeypatch
) -> None:
    target = tmp_path / "state.json"
    store = AtomicJsonStore()
    real_replace = os.replace
    calls = {"count": 0}

    def flaky_replace(source, destination):
        calls["count"] += 1
        if calls["count"] <= 2:
            raise PermissionError(13, "Access denied")
        return real_replace(source, destination)

    monkeypatch.setattr(os, "replace", flaky_replace)
    store.write(target, {"ready": True}, durable=False)
    assert calls["count"] == 3
    assert store.read(target) == {"ready": True}


def test_project_workspace_handles_permission_errors_in_body() -> None:
    source = (ROOT / "ui" / "panels" / "project_workspace_panel.py").read_text(encoding="utf-8")
    assert "_render_storage_access_error" in source
    assert "_bootstrap_access_error" in source
    assert "building the project catalog" in source
    assert "rendering this project view" in source
    assert "Retry project workspace" in source


def test_platform_path_and_library_initialisation_record_access_denied_without_crashing(
    tmp_path: Path, monkeypatch
) -> None:
    real_mkdir = Path.mkdir
    blocked = {
        (tmp_path / "BlockLibrary").resolve(),
        (tmp_path / "Projects_Graph").resolve(),
        (tmp_path / "BlockLibrary" / "definitions").resolve(),
    }

    def guarded_mkdir(path: Path, *args, **kwargs):
        if path.resolve() in blocked:
            raise PermissionError(13, "Access denied", str(path))
        return real_mkdir(path, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", guarded_mkdir)
    paths = PlatformPaths(tmp_path)
    assert len(paths.initialization_errors) == 2
    library = LibraryRepository(paths)
    assert len(library.initialization_errors) == 1
    assert library.initialization_errors[0]["error_type"] == "PermissionError"


def test_project_workspace_has_one_outer_permission_boundary() -> None:
    source = (ROOT / "ui" / "panels" / "project_workspace_panel.py").read_text(encoding="utf-8")
    assert "def _render_workspace_body" in source
    assert "def render(self, **kwargs" in source
    assert "rendering the project workspace" in source
    wrapper = source[source.rindex("    def render(self, **kwargs"): source.index("__all__")]
    assert "except OSError as exc" in wrapper
    assert "self._render_storage_access_error" in wrapper


def test_grouping_preview_passes_a_dataframe_not_the_display_helper_tuple() -> None:
    source = (ROOT / "ankieterm_blocks" / "friendly_editors.py").read_text(encoding="utf-8")
    grouping = source[source.index("def _grouping_editor"): source.index("def _matching_editor")]
    assert "display_preview, _display_aliases = dataframe_for_display" in grouping
    assert "st.dataframe(\n                        dataframe_for_display(" not in grouping
