from __future__ import annotations

import os
from pathlib import Path

home = Path(os.environ["ANKIETERM_HOTFIX_TEST_HOME"]).resolve()
os.environ["ANKIETERM_HOME"] = str(home)
os.environ["ANKIETERM_BLOCK_LIBRARY"] = str(home / "BlockLibrary")
os.environ["ANKIETERM_GRAPH_PROJECTS"] = str(home / "Projects_Graph")

from core.app_state import AppState  # noqa: E402
from core.i18n import set_lang  # noqa: E402
from ui.panels.block_library_panel import BlockLibraryPanel  # noqa: E402

set_lang("english")

panel = BlockLibraryPanel(
    state=AppState.instance(),
    category="value_mappings",
    instance_id="hotfix-value-mapping",
)
panel._key_slot = "hotfix-value-mapping"
panel.render()
