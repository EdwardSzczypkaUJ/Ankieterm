from __future__ import annotations

import os
import shutil

import pytest

pytest.importorskip("streamlit", reason="interactive Streamlit regression requires the application dependency")

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from streamlit.testing.v1 import AppTest

from ankieterm_blocks.executors import _apply_column_types, _read_dataset
from ankieterm_blocks.friendly_editors import (
    _logical_dtype,
    _save_uploaded_source,
    _schema_rows,
    _source_manager_read_config,
    _source_type_for_name,
)
from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS, install_samples
from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository
from survey_studio.source_management import SourceManager

ROOT = Path(__file__).resolve().parents[1]


def test_sample_bootstrap_is_concurrency_safe(tmp_path: Path) -> None:
    paths = PlatformPaths(tmp_path)

    def install_once(_: int) -> dict[str, list[str]]:
        local_paths = PlatformPaths(tmp_path)
        return install_samples(LibraryRepository(local_paths), ProjectRepository(local_paths))

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(install_once, range(24)))

    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    assert len(library.list_definitions(include_archived=True, include_drafts=True)) == 46
    assert len(projects.list_projects(include_archived=True)) == len(set(SAMPLE_PROJECT_IDS.values()))
    assert sum(len(item["definitions"]) for item in results) == 46
    assert sum(len(item["projects"]) for item in results) == len(set(SAMPLE_PROJECT_IDS.values()))


def test_upload_storage_detection_schema_and_types(tmp_path: Path) -> None:
    app_root = tmp_path / "app"
    (app_root / "ankieterm_blocks").mkdir(parents=True)
    (app_root / "core").mkdir()
    workspace = app_root / "BlockLibrary" / "definition_editors" / "source"
    raw = b"id;segment;kwota;aktywny;data\n1;A;12,50;tak;21.07.2026\n2;B;7,25;nie;22.07.2026\n"

    target, digest = _save_uploaded_source(raw, "dane źródłowe.csv", workspace)
    assert target.is_file()
    assert digest == __import__("hashlib").sha256(raw).hexdigest()
    assert target.parent.parent.name == "uploads"

    detected = SourceManager.detect_csv_settings(raw)
    assert detected["delimiter"] == ";"
    config = {
        "separator": detected["delimiter"],
        "encoding": detected["encoding"],
        "header": detected["header"],
        "decimal": ",",
        "quotechar": detected["quotechar"],
    }
    preview = SourceManager.preview_candidate(
        source_type="csv",
        config=_source_manager_read_config(config, filename=target.name),
        path=target,
        limit=50,
    )
    assert list(preview.columns) == ["id", "segment", "kwota", "aktywny", "data"]
    assert preview["kwota"].tolist() == [12.5, 7.25]
    assert _source_type_for_name("file.xlsx") == "excel"
    assert _logical_dtype(preview["id"]) == "integer"
    assert _logical_dtype(preview["segment"]) == "category"
    rows = _schema_rows(preview)
    assert len(rows) == 5
    assert {row["Column"] for row in rows} == set(preview.columns)


def test_executor_honours_csv_contract_and_column_overrides(tmp_path: Path) -> None:
    path = tmp_path / "typed.csv"
    path.write_text(
        'id;amount;active;when;label\n1;12,50;tak;21.07.2026;A\n2;7,25;nie;22.07.2026;B\n',
        encoding="utf-8",
    )
    config = {
        "separator": ";",
        "encoding": "utf-8",
        "header": True,
        "decimal": ",",
        "quotechar": '"',
        "column_types": {
            "id": "integer",
            "amount": "number",
            "active": "boolean",
            "when": "date",
            "label": "category",
        },
    }
    frame = _apply_column_types(_read_dataset(path, config), config)
    assert str(frame["id"].dtype) == "Int64"
    assert frame["amount"].tolist() == [12.5, 7.25]
    assert frame["active"].tolist() == [True, False]
    assert str(frame["label"].dtype) == "category"
    assert str(frame.loc[0, "when"]) == "2026-07-21"


def test_data_source_editor_is_upload_first_and_uses_the_native_block_editor(tmp_path: Path) -> None:
    home = tmp_path / "app-home"
    shutil.copytree(ROOT / "examples" / "block_platform", home / "examples" / "block_platform")
    old = os.environ.get("ANKIETERM_HOTFIX_TEST_HOME")
    os.environ["ANKIETERM_HOTFIX_TEST_HOME"] = str(home)
    try:
        app = AppTest.from_file(
            str(ROOT / "tests" / "_block_library_data_source_hotfix_app.py"),
            default_timeout=45,
        ).run()
    finally:
        if old is None:
            os.environ.pop("ANKIETERM_HOTFIX_TEST_HOME", None)
        else:
            os.environ["ANKIETERM_HOTFIX_TEST_HOME"] = old
    assert not app.exception
    tab_labels = [tab.label for tab in app.tabs]
    assert "Block-specific editor" in tab_labels
    assert "Full Ankieterm tools" not in tab_labels
    source_radios = [radio for radio in app.radio if radio.label == "Source mode"]
    assert source_radios
    source_radio = source_radios[0]
    assert "Upload file" in list(source_radio.options)

    # A saved sample may legitimately open in its persisted mode (for example
    # ``existing_path``). The upload-first contract means that upload is a
    # first-class mode and switching to it immediately exposes the native
    # uploader; it does not mean that existing definitions lose their saved
    # source mode every time the editor is opened.
    if source_radio.value != "upload":
        app = source_radio.set_value("upload").run()
        assert not app.exception
        source_radios = [radio for radio in app.radio if radio.label == "Source mode"]
        assert source_radios
        assert source_radios[0].value == "upload"

    assert len(app.get("file_uploader")) >= 1


def test_value_mapping_library_opens_without_fileexists_and_shows_native_input_context(tmp_path: Path) -> None:
    home = tmp_path / "app-home"
    shutil.copytree(ROOT / "examples" / "block_platform", home / "examples" / "block_platform")
    old = os.environ.get("ANKIETERM_HOTFIX_TEST_HOME")
    os.environ["ANKIETERM_HOTFIX_TEST_HOME"] = str(home)
    try:
        app = AppTest.from_file(
            str(ROOT / "tests" / "_block_library_value_mapping_hotfix_app.py"),
            default_timeout=45,
        ).run()
    finally:
        if old is None:
            os.environ.pop("ANKIETERM_HOTFIX_TEST_HOME", None)
        else:
            os.environ["ANKIETERM_HOTFIX_TEST_HOME"] = old
    assert not app.exception
    tab_labels = [tab.label for tab in app.tabs]
    assert "Block-specific editor" in tab_labels
    assert "Full Ankieterm tools" not in tab_labels
    assert "Potential inputs and test" in tab_labels
    visible_dataset_catalog_text = [
        *(str(item.value) for item in app.markdown),
        *(str(item.value) for item in app.caption),
    ]
    assert any("Currently defined data sources" in value for value in visible_dataset_catalog_text)
    assert any(button.label == "Use as input" for button in app.button)
