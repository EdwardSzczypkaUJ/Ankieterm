from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

from core.schema_mapping_registry import SchemaMappingRegistry
from core.source_registry import SourceRegistry
from ui.panels.integrated_analysis_step_panel import IntegratedAnalysisStepPanel

fixture_root = Path(tempfile.gettempdir()) / "stage_a_value_mapping_hotfix_apptest"
if fixture_root.exists():
    shutil.rmtree(fixture_root)
analysis = fixture_root / "Projects" / "Demo" / "Analysis"
analysis.mkdir(parents=True)

csv_path = analysis / "data.csv"
csv_path.write_text("category,value\nA,1\nB,2\nA,3\n", encoding="utf-8")
source = SourceRegistry(analysis).create_source(
    label="Test data",
    source_type="csv",
    source_id="source_demo",
    status="validated",
    config={
        "path": str(csv_path),
        "delimiter": ",",
        "encoding": "utf-8",
        "header": True,
    },
)

workflow = analysis / ".workflow"
(workflow / "datasets").mkdir(parents=True, exist_ok=True)
(workflow / "datasets" / "dataset_demo.json").write_text(
    json.dumps(
        {
            "dataset_id": "dataset_demo",
            "source_id": source["source_id"],
            "source_label": source["label"],
            "status": "validated",
            "columns": ["category", "value"],
            "dtypes": {"category": "object", "value": "int64"},
        },
        ensure_ascii=False,
        indent=2,
    ),
    encoding="utf-8",
)
SchemaMappingRegistry(analysis).create_mapping(
    mapping_name="Demo schema",
    dataset_id="dataset_demo",
    source_id=source["source_id"],
    status="ready",
    columns=[
        {
            "raw_name": "category",
            "dtype": "object",
            "use": True,
            "display_label": "Category",
            "semantic_name": "Category",
        },
        {
            "raw_name": "value",
            "dtype": "int64",
            "use": True,
            "display_label": "Value",
            "semantic_name": "Value",
        },
    ],
)


class TestState:
    def __init__(self) -> None:
        self.values = {
            "workflow.active_analysis": str(analysis),
            "workflow.active_step": "value_mapping",
            "workflow.selection_kind": "workflow_step",
            "workflow.active_source_id": source["source_id"],
        }

    def get(self, key: str, default=None):
        return self.values.get(key, default)

    def set(self, key: str, value) -> None:
        self.values[key] = value


panel = IntegratedAnalysisStepPanel(TestState())
panel._instance_id = "tests.value_mapping"
panel._key_slot = "tests.value_mapping"
panel._area = "body"
panel.render()
