from __future__ import annotations

import os
from pathlib import Path

home = Path(os.environ["ANKIETERM_RUN_HOTFIX_TEST_HOME"]).resolve()
os.environ["ANKIETERM_HOME"] = str(home)
os.environ["ANKIETERM_BLOCK_LIBRARY"] = str(home / "BlockLibrary")
os.environ["ANKIETERM_GRAPH_PROJECTS"] = str(home / "Projects_Graph")

from core.app_state import AppState  # noqa: E402
from ui.panels.project_graph_panel import ProjectGraphPanel  # noqa: E402

panel = ProjectGraphPanel(
    state=AppState.instance(),
    mode="run",
    instance_id="project-graph-run-hotfix",
)
panel._key_slot = "project-graph-run-hotfix"
panel.render()
