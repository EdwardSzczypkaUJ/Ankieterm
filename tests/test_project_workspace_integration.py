from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from pydantic import ValidationError

from ankieterm_blocks.graph import GraphEditorService, GraphExporter, GraphValidator
from ankieterm_blocks.models import Connection, RuntimeStatus
from ankieterm_blocks.samples import SAMPLE_PROJECT_IDS, install_samples
from ankieterm_blocks.storage import LibraryRepository, PlatformPaths, ProjectRepository

ROOT = Path(__file__).resolve().parents[1]


def _workspace(tmp_path: Path):
    shutil.copytree(
        ROOT / "examples" / "block_platform" / "data",
        tmp_path / "examples" / "block_platform" / "data",
        dirs_exist_ok=True,
    )
    paths = PlatformPaths(tmp_path)
    library = LibraryRepository(paths)
    projects = ProjectRepository(paths)
    install_samples(library, projects)
    return library, projects


def test_project_workspace_is_only_the_generic_project_graph() -> None:
    import ankieterm_blocks.models as models

    assert hasattr(models, "ProjectGraph")
    assert not hasattr(models, "SurveyProject")
    for filename in ("admin.json", "customer.json", "customer_restricted.json"):
        layout = json.loads((ROOT / "config" / "layouts" / filename).read_text(encoding="utf-8"))
        serialized = json.dumps(layout, ensure_ascii=False)
        assert "projects.legacy-ankieterm" not in serialized
        assert "integrated_analysis_step_panel" not in serialized
        projects = next(item for item in layout["menu"] if item["key"] == "projects")
        classes = {child["key"]: child["panel"]["class"] for child in projects["children"]}
        assert classes == {
            "projects.workspace": "ui.panels.project_workspace_panel.ProjectWorkspacePanel",
            "projects.map": "ui.panels.project_graph_panel.ProjectGraphPanel",
        }


def test_all_sample_projects_share_the_same_validator_and_editor(tmp_path: Path) -> None:
    library, projects = _workspace(tmp_path)
    validator = GraphValidator(library, projects)
    editor = GraphEditorService(library, projects)

    assert sorted(project.project_id for project in projects.list_projects()) == sorted(set(SAMPLE_PROJECT_IDS.values()))
    for project in projects.list_projects():
        result = validator.validate(project)
        assert result.valid, [issue.message for issue in result.errors]
        assert result.topological_order

    changed = editor.update_instance(
        SAMPLE_PROJECT_IDS["ankieter"],
        "ank_form",
        name="Formularz szkoleniowy",
    )
    assert changed.instances["ank_form"].name == "Formularz szkoleniowy"
    assert changed.instances["ank_form"].status in {RuntimeStatus.PENDING, RuntimeStatus.STALE}


def test_graph_editor_rejects_a_cycle_without_mutating_project(tmp_path: Path) -> None:
    library, projects = _workspace(tmp_path)
    editor = GraphEditorService(library, projects)
    before = projects.get(SAMPLE_PROJECT_IDS["clustering"])
    assert before is not None
    revision = before.graph_revision

    with pytest.raises(ValueError, match="cycle|cykl|cyclic"):
        editor.connect(
            before.project_id,
            Connection(
                # grouped_dataset is compatible with dataset.  This proposal
                # is therefore rejected for the intended structural reason:
                # cl_group is downstream of cl_model and would close a cycle.
                source_instance_id="cl_group",
                source_port="grouped_dataset",
                target_instance_id="cl_model",
                target_port="dataset",
            ),
        )

    after = projects.get(before.project_id)
    assert after is not None
    assert after.graph_revision == revision
    assert all(
        not (
            connection.source_instance_id == "cl_report"
            and connection.target_instance_id == "cl_model"
        )
        for connection in after.connections
    )


def test_graph_editor_validates_instance_configuration_before_save(tmp_path: Path) -> None:
    library, projects = _workspace(tmp_path)
    editor = GraphEditorService(library, projects)

    with pytest.raises(ValidationError):
        editor.update_instance(
            SAMPLE_PROJECT_IDS["crm_join"],
            "crm_join",
            local_overrides={"how": "left", "on": "id"},
        )

    project = projects.get(SAMPLE_PROJECT_IDS["crm_join"])
    assert project is not None
    assert "how" not in project.instances["crm_join"].local_overrides


def test_graph_view_is_derived_and_vertical(tmp_path: Path) -> None:
    library, projects = _workspace(tmp_path)
    project = projects.get(SAMPLE_PROJECT_IDS["ankieter"])
    assert project is not None
    exporter = GraphExporter(library)
    view = exporter.auto_layout(project)

    for connection in project.connections:
        if connection.source_project_id:
            continue
        assert view.nodes[connection.target_instance_id].y > view.nodes[connection.source_instance_id].y
    assert exporter.to_mermaid(project).startswith("flowchart TB")
    assert "rankdir=TB" in exporter.to_dot(project)


def test_project_instance_editor_uses_same_effective_config_contract() -> None:
    source = (ROOT / "ui" / "panels" / "project_graph_panel.py").read_text(encoding="utf-8")
    assert "effective_config = deep_merge(definition.default_config, instance.local_overrides)" in source
    assert "render_friendly_config_editor(" in source
    assert "self.editor.update_instance(" in source
    assert "local_overrides=overrides_for_save" in source
