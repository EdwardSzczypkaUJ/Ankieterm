from __future__ import annotations

import importlib
import json
import sys
import types
from copy import deepcopy
from pathlib import Path

from ankieterm_blocks.catalog import load_catalog
from ankieterm_blocks.editor_support import CATEGORY_NAVIGATION
from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS
from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository
from core.entity_i18n import definition_display_name

ROOT = Path(__file__).resolve().parents[1]


def _isolated_paths(tmp_path: Path) -> PlatformPaths:
    paths = PlatformPaths(tmp_path)
    # Runtime state is isolated in tmp_path, while built-in catalog and data are
    # resolved from the real application tree.
    paths.base = ROOT
    paths.library = tmp_path / "BlockLibrary"
    paths.projects = tmp_path / "Projects_Graph"
    paths.library.mkdir(parents=True, exist_ok=True)
    paths.projects.mkdir(parents=True, exist_ok=True)
    return paths


def _menu_module(monkeypatch, paths: PlatformPaths):
    fake_streamlit = types.ModuleType("streamlit")
    fake_streamlit.session_state = {}
    fake_sac = types.ModuleType("streamlit_antd_components")
    fake_sac.MenuItem = lambda *args, **kwargs: (args, kwargs)
    fake_sac.menu = lambda *args, **kwargs: 0
    monkeypatch.setitem(sys.modules, "streamlit", fake_streamlit)
    monkeypatch.setitem(sys.modules, "streamlit_antd_components", fake_sac)

    import ankieterm_blocks.storage as storage_module

    monkeypatch.setattr(storage_module, "PlatformPaths", lambda: paths)
    sys.modules.pop("core.sac_menu", None)
    return importlib.import_module("core.sac_menu")


def _block_library_menu() -> list[dict]:
    layout = json.loads((ROOT / "config" / "layouts" / "admin.json").read_text(encoding="utf-8"))
    top = next(item for item in layout["menu"] if item.get("key") == "block-library")
    return [deepcopy(top)]


def test_builtin_catalog_contains_real_ready_definitions_for_every_category() -> None:
    catalog = load_catalog(app_root=ROOT)

    assert len(catalog.definitions) == 46
    assert all(item.metadata.get("ready_to_use") is True for item in catalog.definitions)
    assert {item.category for item in catalog.definitions} == set(CATEGORY_NAVIGATION)

    by_id = {item.definition_id: item for item in catalog.definitions}
    expected_sources = {
        "def_data_source_csv": "Respondenci demonstracyjni — 480 rekordów",
        "def_data_source_v1": "DANE_PRZYKŁADOWE_V1 — 140 rekordów",
        "def_data_source_v2": "DANE_PRZYKŁADOWE_V2 — 229 rekordów",
        "def_data_source_crm": "CRM demonstracyjny — 12 klientów",
    }
    for definition_id, name in expected_sources.items():
        definition = by_id[definition_id]
        assert definition.name == name
        assert definition.category == "data_sources"
        path = Path(str(definition.default_config["path"]))
        assert path.is_file(), path
        assert int(definition.default_config["detected_schema"]["record_count"]) > 0
        assert int(definition.default_config["detected_schema"]["column_count"]) > 0

    for definition_id in ("def_filter", "def_filter_active_customers"):
        definition = by_id[definition_id]
        assert definition.category == "filters"
        assert definition.default_config["condition_tree"]
        assert definition.default_config["sql"].strip()
        assert definition.default_config["natural_language"].strip()


def test_first_menu_render_bootstraps_and_shows_actual_saved_blocks_in_all_categories(
    tmp_path: Path,
    monkeypatch,
) -> None:
    paths = _isolated_paths(tmp_path)
    menu_module = _menu_module(monkeypatch, paths)
    menu_cfg = _block_library_menu()

    assert LibraryRepository(paths).list_definitions() == []
    menu = menu_module.SacMenu(open_all=False)
    menu._augment_block_library(menu_cfg)

    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    definitions = library.list_definitions(include_drafts=True)
    assert len(definitions) == 46
    assert len(projects.list_projects()) == len(set(SAMPLE_PROJECT_IDS.values()))
    assert menu.open_all is False

    expected_by_category: dict[str, list] = {}
    for definition in definitions:
        expected_by_category.setdefault(definition.category, []).append(definition)

    categories = {item["panel"]["args"]["category"] if "panel" in item else item["key"].split(".")[-1]: item for item in menu_cfg[0]["children"]}
    assert set(categories) == set(CATEGORY_NAVIGATION)

    for category, navigation in CATEGORY_NAVIGATION.items():
        node = categories[category]
        expected = sorted(expected_by_category[category], key=lambda item: item.name.casefold())

        # Categories are navigation groups only. They start collapsed in SAC,
        # but the count is visible even before expansion.
        assert "panel" not in node
        assert f"· {len(expected)}" in node["label"]
        assert [item["key"] for item in node["children"]] == [
            f"blocks.category.{category}.existing",
            f"blocks.category.{category}.create",
        ]

        existing, create = node["children"]
        assert navigation["edit_label"] in existing["label"]
        assert f"({len(expected)})" in existing["label"]
        assert len(existing["children"]) == len(expected)

        expected_ids = {item.definition_id for item in expected}
        actual_ids = {
            item["panel"]["args"]["selected_definition_id"]
            for item in existing["children"]
        }
        assert actual_ids == expected_ids
        for item in existing["children"]:
            args = item["panel"]["args"]
            assert args["category"] == category
            assert args["mode"] == "edit"
            assert args["selected_definition_id"] in expected_ids
            definition = next(value for value in expected if value.definition_id == args["selected_definition_id"])
            assert definition_display_name(definition) in item["label"]

        create_args = create["panel"]["args"]
        assert navigation["create_label"] in create["label"]
        assert create_args["category"] == category
        assert create_args["mode"] == "create"
        if navigation["implementation"]:
            assert create_args["create_implementation"] == navigation["implementation"]
        else:
            assert "create_implementation" not in create_args


def test_repeated_menu_build_refreshes_drafts_without_duplicate_counters(
    tmp_path: Path,
    monkeypatch,
) -> None:
    paths = _isolated_paths(tmp_path)
    menu_module = _menu_module(monkeypatch, paths)
    menu_cfg = _block_library_menu()
    menu = menu_module.SacMenu(open_all=False)
    menu._augment_block_library(menu_cfg)

    library = LibraryRepository(paths)
    created_source = library.duplicate("def_data_source_csv", name="Moje źródło robocze")
    created_filter = library.duplicate("def_filter", name="Mój filtr roboczy")
    assert str(created_source.status) == "DRAFT"
    assert str(created_filter.status) == "DRAFT"

    # Streamlit may reuse one already-mutated layout object between reruns.
    # The dynamic builder must rebuild all categories from repository state.
    menu._augment_block_library(menu_cfg)
    categories = {item["key"].split(".")[-1]: item for item in menu_cfg[0]["children"]}

    source_node = categories["data_sources"]
    assert source_node["label"].count("· 6") == 1
    source_existing = source_node["children"][0]
    assert "(6)" in source_existing["label"]
    assert any(
        "Moje źródło robocze" in item["label"] and "draft" in item["label"]
        for item in source_existing["children"]
    )

    filter_node = categories["filters"]
    assert filter_node["label"].count("· 3") == 1
    filter_existing = filter_node["children"][0]
    assert "(3)" in filter_existing["label"]
    assert any(
        "Mój filtr roboczy" in item["label"] and "draft" in item["label"]
        for item in filter_existing["children"]
    )
    assert len({item["key"] for item in source_existing["children"]}) == 6
    assert len({item["key"] for item in filter_existing["children"]}) == 3
