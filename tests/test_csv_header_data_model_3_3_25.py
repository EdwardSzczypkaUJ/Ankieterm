from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from ankieterm_blocks.executors import ArtifactValue, data_model, data_source
from ankieterm_blocks.models import PortSpec
from ankieterm_blocks.source_io import read_configured_source, read_dataset_path
from survey_studio.source_management import SourceManager


SURVEY_LIKE_CSV = (
    "age;edu_level;fav_animals;fav_place;gender\n"
    "<18;Podstawowe;Brak ulubionych;;Kobieta\n"
    "25-34;Średnie;Psy;Nad wodą;Mężczyzna\n"
    "45-54;Wyższe;Psy;W lesie;Mężczyzna\n"
).encode("utf-8")


class _ExecutionStub:
    def __init__(self, *, config, definition, instance_name="block", first_value=None, base_dir: Path, project_dir: Path):
        self.config = dict(config)
        self.definition = definition
        self.instance = SimpleNamespace(name=instance_name)
        self.base_dir = base_dir
        self.project_dir = project_dir
        self._first_value = first_value
        self.inputs = {"dataset": [first_value]} if first_value is not None else {}

    def first(self, _port=None, *, required=True):
        if self._first_value is None and required:
            raise ValueError("missing input")
        return self._first_value


def _source_config(path: str, *, header: bool = True, separator: str = ";") -> dict[str, object]:
    return {
        "source_mode": "upload",
        "name": "Survey data",
        "format": "csv",
        "path": path,
        "url": "",
        "records": [],
        "separator": separator,
        "encoding": "utf-8",
        "header": header,
        "decimal": ".",
        "quotechar": '"',
        "sheet_name": 0,
        "lines": False,
        "original_filename": "survey.csv",
        "content_sha256": "",
        "managed_upload": True,
        "column_types": {},
        "detected_schema": {},
    }


def test_survey_like_csv_header_detection_does_not_demote_column_names() -> None:
    detected = SourceManager.detect_csv_settings(SURVEY_LIKE_CSV)
    assert detected["delimiter"] == ";"
    # csv.Sniffer.has_header() returns False for this categorical fixture on
    # CPython, so this assertion protects the Ankieterm-specific improvement.
    assert detected["header"] is True


def test_explicit_header_checkbox_controls_the_actual_preview(tmp_path: Path) -> None:
    path = tmp_path / "survey.csv"
    path.write_bytes(SURVEY_LIKE_CSV)

    with_header = SourceManager.preview_candidate(
        source_type="csv",
        config={"delimiter": ";", "encoding": "utf-8", "header": True, "quotechar": '"', "decimal": "."},
        path=path,
        limit=20,
    )
    assert with_header.columns.tolist() == ["age", "edu_level", "fav_animals", "fav_place", "gender"]
    assert with_header.iloc[0]["age"] == "<18"
    assert "age" not in with_header["age"].astype(str).tolist()

    without_header = SourceManager.preview_candidate(
        source_type="csv",
        config={"delimiter": ";", "encoding": "utf-8", "header": False, "quotechar": '"', "decimal": "."},
        path=path,
        limit=20,
    )
    assert without_header.columns.tolist() == [0, 1, 2, 3, 4]
    assert without_header.iloc[0].tolist() == ["age", "edu_level", "fav_animals", "fav_place", "gender"]


def test_auto_separator_and_header_are_identical_in_preview_and_runtime(tmp_path: Path) -> None:
    path = tmp_path / "survey.csv"
    path.write_bytes(SURVEY_LIKE_CSV)
    config = _source_config("survey.csv", header=True, separator="auto")

    runtime_frame = read_dataset_path(path, config)
    preview_frame = SourceManager.preview_candidate(
        source_type="csv",
        config={
            "delimiter": "auto",
            "encoding": "utf-8",
            "header": True,
            "quotechar": '"',
            "decimal": ".",
        },
        path=path,
        limit=100,
    )
    pd.testing.assert_frame_equal(runtime_frame.reset_index(drop=True), preview_frame.reset_index(drop=True))
    assert runtime_frame.columns.tolist() == ["age", "edu_level", "fav_animals", "fav_place", "gender"]


def test_connected_data_source_supplies_columns_and_rows_to_data_model_before_first_run(tmp_path: Path) -> None:
    app_root = tmp_path / "app"
    project_dir = app_root / "Projects_Graph" / "project-test"
    source_path = project_dir / "uploads" / "fixture" / "survey.csv"
    source_path.parent.mkdir(parents=True)
    source_path.write_bytes(SURVEY_LIKE_CSV)
    relative = source_path.relative_to(app_root).as_posix()
    config = _source_config(relative, header=True, separator=";")

    preview, resolved = read_configured_source(
        config,
        base_dir=app_root,
        project_dir=project_dir,
        limit=500,
    )
    assert Path(resolved) == source_path.resolve()
    assert preview.shape == (3, 5)
    assert preview.columns.tolist() == ["age", "edu_level", "fav_animals", "fav_place", "gender"]

    source_definition = SimpleNamespace(output_ports=[PortSpec(name="dataset", artifact_type="dataset")])
    source_ctx = _ExecutionStub(
        config=config,
        definition=source_definition,
        instance_name="Source",
        base_dir=app_root,
        project_dir=project_dir,
    )
    source_value = data_source(source_ctx)["dataset"]
    assert isinstance(source_value, ArtifactValue)
    assert source_value.data.shape == (3, 5)
    assert source_value.data.columns.tolist() == preview.columns.tolist()

    model_definition = SimpleNamespace(
        output_ports=[
            PortSpec(name="dataset", artifact_type="dataset"),
            PortSpec(name="schema", artifact_type="data_schema"),
        ]
    )
    model_ctx = _ExecutionStub(
        config={
            "types": {column: "string" for column in preview.columns},
            "roles": {column: "feature" for column in preview.columns},
            "nullable": {},
            "strict": True,
        },
        definition=model_definition,
        instance_name="Model",
        first_value=source_value,
        base_dir=app_root,
        project_dir=project_dir,
    )
    outputs = data_model(model_ctx)
    assert outputs["dataset"].data.shape == (3, 5)
    assert [item["name"] for item in outputs["schema"].data["columns"]] == preview.columns.tolist()


def test_source_editor_rebuilds_preview_after_reading_header_widget() -> None:
    source = (Path(__file__).resolve().parents[1] / "ankieterm_blocks" / "friendly_editors.py").read_text(
        encoding="utf-8"
    )
    function = source[source.index("def _data_source_editor(") : source.index("def _data_model_editor(")]
    checkbox_position = function.index('result["header"] = c3.checkbox')
    preview_comment_position = function.index("Crucially, build the preview *after* reading the current import widgets")
    preview_call_position = function.index("preview = SourceManager.preview_candidate", preview_comment_position)
    assert checkbox_position < preview_comment_position < preview_call_position
    assert "source.detected-content-sha256" in function


def test_data_model_editor_shows_connected_rows_and_columns_in_an_expanded_preview() -> None:
    source = (Path(__file__).resolve().parents[1] / "ankieterm_blocks" / "friendly_editors.py").read_text(
        encoding="utf-8"
    )
    function = source[source.index("def _data_model_editor(") : source.index("def _column_mapping_editor(")]
    assert 'render_preview_dataset(frame, title="Data Model input preview", expanded=True)' in function
    assert 'Available columns' in function
    assert 'ankieterm_schema_only' in function


def test_real_example_files_keep_their_header_and_expected_shapes() -> None:
    root = Path(__file__).resolve().parents[1]
    expected = {
        "DANE_PRZYKLADOWE_V1.csv": 140,
        "DANE_PRZYKLADOWE_V2.csv": 229,
    }
    for filename, rows in expected.items():
        path = root / "examples" / "block_platform" / "data" / filename
        detected = SourceManager.detect_csv_settings(path.read_bytes())
        assert detected["delimiter"] == ";"
        assert detected["header"] is True
        frame = SourceManager.preview_candidate(
            source_type="csv",
            config=detected,
            path=path,
            limit=500,
        )
        assert frame.shape == (rows, 5)
        assert frame.columns.tolist() == ["age", "edu_level", "fav_animals", "fav_place", "gender"]
        assert frame.iloc[0]["age"] != "age"


def test_header_heuristic_does_not_promote_ordinary_categorical_first_record() -> None:
    raw = (
        "Anna;Krakow;Kobieta\n"
        "Piotr;Warszawa;Mezczyzna\n"
        "Ewa;Gdansk;Kobieta\n"
    ).encode("utf-8")
    detected = SourceManager.detect_csv_settings(raw)
    assert detected["delimiter"] == ";"
    assert detected["header"] is False


def test_real_example_csv_files_keep_their_header_row() -> None:
    data_root = Path(__file__).resolve().parents[1] / "examples" / "block_platform" / "data"
    for filename, expected_rows in (("DANE_PRZYKLADOWE_V1.csv", 140), ("DANE_PRZYKŁADOWE_V2.csv", 229)):
        path = data_root / filename
        if not path.is_file():
            # Some historical packages use ASCII-only names.  Keep the test
            # portable while still exercising the shipped V2 fixture.
            path = data_root / filename.replace("Ł", "L")
        detected = SourceManager.detect_csv_settings(path.read_bytes())
        assert detected["delimiter"] == ";"
        assert detected["header"] is True
        frame = SourceManager.preview_candidate(
            source_type="csv",
            config=detected,
            path=path,
            limit=500,
        )
        assert frame.columns.tolist()[:5] == ["age", "edu_level", "fav_animals", "fav_place", "gender"]
        assert len(frame) == expected_rows
        assert "age" not in frame["age"].astype(str).tolist()


def test_data_model_preview_prefers_current_stale_data_source_config_over_old_artifact() -> None:
    source = (Path(__file__).resolve().parents[1] / "ui" / "panels" / "project_graph_panel.py").read_text(
        encoding="utf-8"
    )
    function = source[source.index("def _instance_editor_frames(") : source.index("def _render_form_step_selector(")]
    assert 'source_instance.status != RuntimeStatus.READY' in function
    assert 'prefer_live_preview = bool(' in function
    assert 'self._artifact_matches_instance_configuration(' in function
    assert 'self._configured_pipeline_preview_with_error(' in function
    assert function.index('prefer_live_preview = bool(') < function.index(
        'if frame is None and artifact is not None'
    )
