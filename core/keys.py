# core/keys.py
from __future__ import annotations

import re
from typing import Any

_SAN_RE = re.compile(r"[^a-zA-Z0-9_.:@/\-|=]+")


def _sanitize(part: Any) -> str:
    """
    Light sanitisation for Streamlit widget keys:
    - stringify
    - strip
    - collapse whitespace to '_'
    - drop unsafe characters
    """
    s = str(part or "").strip()
    s = re.sub(r"\s+", "_", s)
    s = _SAN_RE.sub("", s)
    return s or "x"


def widget_key(iid: str, area: str, name: str) -> str:
    """
    Build the final Streamlit widget key.

    We keep a simple, readable scheme:
        "{iid}/{area}::{name}"

    Where `name` is expected to already include enough entropy (sv/pn/pc/sfx/id/cs).
    """
    iid_s = _sanitize(iid or "app")
    area_s = _sanitize(area or "root")
    name_s = _sanitize(name or "widget")
    return f"{iid_s}/{area_s}::{name_s}"
