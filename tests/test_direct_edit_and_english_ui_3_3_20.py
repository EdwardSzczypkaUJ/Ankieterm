from __future__ import annotations

import shutil
from pathlib import Path

from ankieterm_blocks.editor_support import profile_for
from ankieterm_blocks.friendly_preview import build_block_preview
from ankieterm_blocks.graph import GraphEditorService
from ankieterm_blocks.models import VersionMode
from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS, install_samples
from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository
from core.entity_i18n import definition_display_name, instance_display_name, project_display_name
from core.i18n import set_lang, translate

ROOT = Path(__file__).resolve().parents[1]


def _workspace(tmp_path: Path):
    shutil.copytree(
        ROOT / "examples" / "block_platform" / "data",
        tmp_path / "examples" / "block_platform" / "data",
        dirs_exist_ok=True,
    )
    # The declarative catalog itself is required by install_samples.
    shutil.copytree(
        ROOT / "examples" / "block_platform" / "catalog",
        tmp_path / "examples" / "block_platform" / "catalog",
        dirs_exist_ok=True,
    )
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    install_samples(library, projects)
    return library, projects, GraphEditorService(library, projects)


def test_ready_example_is_a_real_editable_project_graph(tmp_path: Path) -> None:
    library, projects, editor = _workspace(tmp_path)
    project_id = SAMPLE_PROJECT_IDS["ankieter"]
    project = projects.get(project_id)
    assert project is not None
    assert project.metadata.get("sample") is True

    original = project.instances["ank_columns"]
    updated = editor.update_instance(
        project_id,
        original.instance_id,
        name="Edited mapping",
        local_overrides={"mapping": {"satisfaction": "edited_score"}, "strict": True},
        version_mode=VersionMode.PINNED,
        definition_version=original.definition_version,
        disabled=False,
    )
    assert updated.instances[original.instance_id].name == "Edited mapping"
    assert updated.instances[original.instance_id].local_overrides["mapping"] == {
        "satisfaction": "edited_score"
    }

    before = set(updated.instances)
    saved = editor.add_instance(
        project_id,
        definition_id="def_filter",
        name="Additional filter",
        version_mode=VersionMode.PINNED,
    )
    added = set(saved.instances) - before
    assert len(added) == 1
    assert saved.instances[next(iter(added))].name == "Additional filter"
    assert library.get("def_filter") is not None


def test_english_ui_ignores_catalog_values_and_localizes_builtin_display_names(tmp_path: Path) -> None:
    library, projects, _editor = _workspace(tmp_path)
    set_lang("english")
    project = projects.get(SAMPLE_PROJECT_IDS["ankieter"])
    assert project is not None

    assert translate("Edit graph and blocks", lang="english") == "Edit graph and blocks"
    # Business/user content is not silently translated by the generic i18n API.
    assert translate("Mapowanie odpowiedzi", lang="english") == "Mapowanie odpowiedzi"
    # Built-in catalog entities use stable IDs for their display-only locale.
    assert project_display_name(project, language="english") == "Survey workflow — full flow"
    assert instance_display_name(project, project.instances["ank_columns"], language="english") == "Map response columns"
    assert definition_display_name(library.get("def_column_mapping"), language="english") == (
        "Training responses: satisfaction → score"
    )


def test_friendly_preview_and_creation_profiles_use_english_source_labels() -> None:
    set_lang("english")
    preview = build_block_preview(
        "column_mapping",
        {"mapping": {"satisfaction": "score"}, "strict": True},
    )
    assert preview["summary"] == [
        {"label": "Mappings", "value": "1"},
        {"label": "Strict mode", "value": "Yes"},
    ]
    assert preview["sections"][0]["rows"] == [
        {"Input column": "satisfaction", "Output column": "score"}
    ]
    assert preview["sections"][0]["empty_message"] == "No data to display."
    assert profile_for("data_source")["label"] == "Data source"
    assert profile_for("join")["label"] == "Data join"


def test_graph_callbacks_never_change_global_language_and_editors_have_inline_fallback() -> None:
    graph_source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    workspace_source = (ROOT / "ui" / "panels" / "project_workspace_panel.py").read_text(encoding="utf-8")

    locale_method = graph_source[
        graph_source.index("    def _restore_graph_locale(") : graph_source.index("    def _current_execution(")
    ]
    assert "set_lang(" not in locale_method
    assert "was ignored" in locale_method

    structure = graph_source[
        graph_source.index("    def _render_project_structure_editor(") : graph_source.index("    def _latest_form_publications(")
    ]
    assert "The complete add-block wizard is available here immediately" in structure
    assert "self._render_palette(project, view)" in structure
    assert "A real dedicated editor is always visible here" in structure
    assert "self._render_inspector(project, view)" in structure

    assert 'if target_view in {"graph", "forms"}' in workspace_source
    assert "return False" in workspace_source[
        workspace_source.index("        if entry.is_template:") : workspace_source.index("    def _render_graph(")
    ]
