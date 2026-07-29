# Thin facade so legacy imports keep working, while reusing your rich core.debug

from .instance_decorators import InstanceEvent, InstanceStatus

# Re-export the entire rich debug API from core.debug
from core.debug import (
    dbg, info, warn, error, exception, dbg_exc,
    set_active, is_active, set_channel, get_channel,
    set_levels, configure_formats, ui_lines, ui_clear, ui_set_maxlen,
    set_maxrows, get_maxrows, set_newest_first, get_newest_first,
    _buf, dbg_kv, render_console, setup_debug,
)

__all__ = [
    "InstanceEvent", "InstanceStatus",
    "dbg", "info", "warn", "error", "exception", "dbg_exc",
    "set_active", "is_active", "set_channel", "get_channel",
    "set_levels", "configure_formats", "ui_lines", "ui_clear", "ui_set_maxlen",
    "set_maxrows", "get_maxrows", "set_newest_first", "get_newest_first",
    "_buf", "dbg_kv", "render_console", "setup_debug",
]
