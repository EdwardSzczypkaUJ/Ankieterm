from __future__ import annotations

import ast
import json
from pathlib import Path

from core import i18n_autofill

ROOT = Path(__file__).resolve().parents[1]


def _approved_original_ui_paths() -> dict[str, str]:
    path = ROOT / "config" / "original_ui_exceptions.json"
    if not path.is_file():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    approved = payload.get("approved")
    if not isinstance(approved, dict):
        return {}
    return {
        str(relative): str(reason).strip()
        for relative, reason in approved.items()
        if str(relative).strip() and str(reason).strip()
    }


def test_original_shell_files_remain_byte_compatible() -> None:
    import hashlib

    manifest = json.loads((ROOT / "config" / "original_ui_manifest.json").read_text(encoding="utf-8"))
    assert manifest["algorithm"] == "sha256"
    intentional_exceptions = {
            # Block Platform 3.3.1 intentionally starts hierarchical menus
            # collapsed so definitions become visible only after the user
            # opens Data sources, Data models, Filters, etc.
            "config/config.json",
            "core/kernel.py",
        "core/i18n.py",
        # SAC 0.3.x reacts independently to ``index`` and widget-state.  The
        # menu now reconciles both values before rendering to prevent two-item
        # selection oscillation during reruns.
        "core/sac_menu.py",
        # The About page now displays the centrally managed application
        # version and release date.
        "ui/panels/about_panel.py",
        # Administrator package accounting is intentionally rebuilt so every requirement line is visible.
        "ui/panels/packages_panel.py",
        # Runtime translation hotfix: current-language-only autofill, no fake
        # key:key target entries, and no catalog writes when AI is unavailable.
        "core/i18n_autofill.py",
        "ui/widgets.py",
        # Debug 3.3.40: the Active switch now really stops collection and the
        # panel displays an explicit disabled state instead of a live console.
        "ui/panels/debug_console_panel.py",
        "ui/panels/value_mapping_step.py",
        # Functional hotfix: bind the preview executor to the active analysis
        # and render real modeled rows instead of the metadata-only fallback.
        "ui/panels/data_modeler_step.py",
        # Schema mapping is now an effective logical data view. This panel
        # refreshes physical columns and previews the mapped table used by all
        # downstream analytical modules.
        "ui/panels/analysis_step_panel.py",
        # Selecting a source node in the project tree now also activates it,
        # so the details pane and downstream analysis use the same source
        # without a second explicit activation click.
        "ui/panels/projects_panel.py",
        # Rich status details (time, source, object identifiers, tag and
        # comment) are restored as the default view for upgraded users.
        "ui/panels/status_panel.py",
        # Complete i18n coverage intentionally routes previously hard-coded
        # shell labels through the original _tr() service without changing
        # panel structure, routes or persisted state keys.
        "core/ui_sac.py",
        "ui/panels/control_panel.py",
        "ui/panels/events_panel.py",
        "ui/panels/playground_panel.py",
        "ui/panels/test_event_panel.py",
        "ui/panels/test_panel.py",
        "ui/panels/test_status_panel.py",
        # Security maintenance: the original 1.52.1 pin is intentionally
        # raised to the first patched Windows-safe release used by 3.3.0.
        "requirements_min.txt",
    }
    intentional_exceptions.update(_approved_original_ui_paths())
    for relative, expected in manifest["files"].items():
        if relative in intentional_exceptions:
            continue
        path = ROOT / relative
        assert path.is_file(), relative
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        assert actual == expected, relative


def test_original_visual_defaults_are_preserved() -> None:
    config = json.loads((ROOT / "config" / "config.json").read_text(encoding="utf-8"))
    assert config["app"]["title"] == "Ankieterm Block Platform"
    assert config["layout"]["default"] == "admin"
    # Explicit 3.3.1 usability change requested for the block catalogue:
    # categories are initially closed rather than rendering the whole tree.
    assert config["sac"]["open_all"] is False
    assert config["theme"]["default"] == "Dark"
    assert config["i18n"]["default_locale"] == "english"

    streamlit_config = (ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8")
    assert "[theme]" not in streamlit_config


def test_generic_block_library_and_projects_are_the_primary_workspaces() -> None:
    expected = {
        "admin.json": ["about", "block-library", "projects", "tests", "setup"],
        "customer.json": ["about", "block-library", "projects"],
        "customer_restricted.json": ["about", "block-library", "projects"],
    }
    required_project_children = {
        "projects.workspace",
        "projects.map",
    }
    for filename, expected_keys in expected.items():
        layout = json.loads((ROOT / "config" / "layouts" / filename).read_text(encoding="utf-8"))
        keys = [item["key"] for item in layout["menu"]]
        assert keys == expected_keys
        assert "survey-studio" not in keys
        assert not any((item.get("label") or item.get("title")) in {"Surveys", "Ankiety"} for item in layout["menu"])

        library = next(item for item in layout["menu"] if item["key"] == "block-library")
        assert len(library["children"]) >= 18
        assert all(
            child["panel"]["class"] == "ui.panels.block_library_panel.BlockLibraryPanel"
            for child in library["children"]
        )

        projects = next(item for item in layout["menu"] if item["key"] == "projects")
        assert {child["key"] for child in projects["children"]} == required_project_children
        classes = {child["key"]: child["panel"]["class"] for child in projects["children"]}
        assert classes["projects.workspace"] == "ui.panels.project_workspace_panel.ProjectWorkspacePanel"
        assert classes["projects.map"] == "ui.panels.project_graph_panel.ProjectGraphPanel"
        assert "legacy-ankieterm" not in json.dumps(projects, ensure_ascii=False)


def test_polish_navigation_uses_one_surveys_and_responses_area() -> None:
    english = json.loads((ROOT / "config" / "i18n" / "english.json").read_text(encoding="utf-8"))
    polish = json.loads((ROOT / "config" / "i18n" / "polski.json").read_text(encoding="utf-8"))
    assert english["Surveys & responses"] == "Surveys & responses"
    assert polish["Surveys & responses"] == "Ankiety i odpowiedzi"
    assert polish["Projects tree"] == "Ankiety i analizy"
    assert polish["Project actions"] == "Akcje projektu"


def test_survey_navigation_labels_exist_in_every_language_catalog() -> None:
    required = {
        "Surveys & responses",
        "Overview",
        "Survey designer",
        "Collect responses",
        "Responses",
        "Projects tree",
        "Project actions",
        "Analysis workflow",
        "Analysis: {name}",
    }
    for path in (ROOT / "config" / "i18n").glob("*.json"):
        if path.name == "critical_ui_keys.json":
            continue
        catalog = json.loads(path.read_text(encoding="utf-8"))
        missing = sorted(key for key in required if not catalog.get(key))
        assert not missing, f"{path.name}: missing {missing}"


def test_old_project_and_survey_panel_wrappers_are_removed() -> None:
    assert not (ROOT / "ui" / "panels" / "integrated_projects_panel.py").exists()
    assert not (ROOT / "ui" / "panels" / "integrated_analysis_step_panel.py").exists()
    assert not (ROOT / "ui" / "panels" / "survey_studio_panel.py").exists()
    library_source = (ROOT / "ui" / "panels" / "block_library_panel.py").read_text(encoding="utf-8")
    project_source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    assert "render_friendly_config_editor" in library_source
    assert "render_friendly_config_editor" in project_source
    assert "SurveyStudioPanel" not in library_source + project_source


def test_minimal_bootstrap_still_needs_only_the_original_two_packages() -> None:
    lines = [
        line.split("#", 1)[0].strip()
        for line in (ROOT / "requirements_min.txt").read_text(encoding="utf-8").splitlines()
    ]
    requirements = [line for line in lines if line]
    assert requirements == ["streamlit==1.54.0", "streamlit-antd-components==0.3.2"]


def test_full_install_preserves_the_original_ui_versions() -> None:
    lines = [
        line.split("#", 1)[0].strip()
        for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
    ]
    requirements = {line for line in lines if line}
    assert "streamlit==1.54.0" in requirements
    assert "streamlit-antd-components==0.3.2" in requirements
    assert "streamlit-tree-select==0.0.5" in requirements


def test_launchers_use_the_original_interactive_bootstrap() -> None:
    assert "streamlit_sac.py" in (ROOT / "run.bat").read_text(encoding="utf-8")
    assert "streamlit_sac.py" in (ROOT / "run.sh").read_text(encoding="utf-8")


def test_new_block_panels_do_not_embed_the_optional_studio_bridge() -> None:
    assert not (ROOT / "ui" / "panels" / "survey_studio_panel.py").exists()
    combined = (ROOT / "ui" / "panels" / "block_library_panel.py").read_text(encoding="utf-8")
    combined += (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    assert "SurveyStudioPanel" not in combined
    assert "AnalysisStepPanel" not in combined


def test_new_workspace_routes_user_facing_text_through_i18n() -> None:
    source = (ROOT / "survey_studio" / "streamlit_workspace.py").read_text(encoding="utf-8")
    filter_source = (ROOT / "survey_studio" / "filter_ui.py").read_text(encoding="utf-8")
    assert "from core.i18n import _tr" in source
    assert "from core.i18n import _tr" in filter_source
    assert source.count("_tr(") + filter_source.count("_tr(") >= 150
    # These used to be hard-coded Polish labels in the replacement UI.
    for forbidden in ("Pulpit analizy", "Ankiety i odpowiedzi", "Dane i wybór rekordów"):
        assert forbidden not in source



def test_settings_and_theme_implementation_are_still_the_original_files() -> None:
    import hashlib

    manifest = json.loads((ROOT / "config" / "original_ui_manifest.json").read_text(encoding="utf-8"))
    # The Control Panel is an intentional exception in 2.6.21: its language
    # creator now rejects copied-English pseudo-translations and leaves target
    # catalogs untouched when no AI translator is available.
    approved_original_ui = _approved_original_ui_paths()
    for relative in (
        "ui/panels/custom_control_panel.py",
        "ui/panels/mml_settings_panel.py",
        "ui/theme_loader.py",
        "themes/styles.css",
    ):
        if relative in approved_original_ui:
            # The immutable baseline is retained. An intentional modification
            # must have a non-empty reason in the Admin exception registry.
            assert approved_original_ui[relative], relative
            continue
        actual = hashlib.sha256((ROOT / relative).read_bytes()).hexdigest()
        assert actual == manifest["files"][relative], relative

    exceptions = json.loads((ROOT / "config/original_ui_exceptions.json").read_text(encoding="utf-8"))
    assert "ui/panels/packages_panel.py" in exceptions["approved"]

    config = json.loads((ROOT / "config/config.json").read_text(encoding="utf-8"))
    assert config["sac"]["open_all"] is False


def test_i18n_runtime_preserves_placeholders_and_rejects_fake_translations() -> None:
    source = (ROOT / "core" / "i18n.py").read_text(encoding="utf-8")
    autofill = (ROOT / "core" / "i18n_autofill.py").read_text(encoding="utf-8")
    quality = (ROOT / "core" / "i18n_quality.py").read_text(encoding="utf-8")
    assert "def _render_brackets" in source
    assert "ensure_key_translated" in source
    assert "_resolve_source_key" in source
    assert "target catalogs are never populated with an English fallback" in autofill
    assert "is_meaningful_translation" in autofill
    assert "is_untranslated_copy" in quality

def test_original_autofill_translates_unknown_catalog_keys(tmp_path: Path, monkeypatch) -> None:
    i18n_dir = tmp_path / "i18n"
    i18n_dir.mkdir()
    (i18n_dir / "english.json").write_text("{}", encoding="utf-8")
    (i18n_dir / "polski.json").write_text("{}", encoding="utf-8")

    class DummyTranslator:
        def translate(self, text: str, *, target_language: str) -> str:
            assert target_language == "Polish"
            return f"PL:{text}"

    monkeypatch.setattr(i18n_autofill, "I18N_DIR", i18n_dir)
    monkeypatch.setattr(i18n_autofill, "_get_active_translator", lambda: DummyTranslator())
    i18n_autofill._INFLIGHT.clear()

    i18n_autofill.ensure_key_translated(key="A completely new command")

    english = json.loads((i18n_dir / "english.json").read_text(encoding="utf-8"))
    polish = json.loads((i18n_dir / "polski.json").read_text(encoding="utf-8"))
    assert english["A completely new command"] == "A completely new command"
    assert polish["A completely new command"] == "PL:A completely new command"


def test_widget_hotfix_only_adds_the_missing_read_only_log_output() -> None:
    source = (ROOT / "ui" / "widgets.py").read_text(encoding="utf-8")
    assert "def log_output(" in source
    assert "disabled=True" in source
    assert "label_visibility=" in source


def test_value_mapping_hotfix_uses_the_supplied_panel_context() -> None:
    source = (ROOT / "ui" / "panels" / "value_mapping_step.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "render_value_mapping_step"
    )
    undefined_self = [
        node
        for node in ast.walk(function)
        if isinstance(node, ast.Name) and node.id == "self"
    ]
    assert not undefined_self
    assert "W.header(panel" in source
