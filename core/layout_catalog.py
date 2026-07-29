from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Tuple
import json


BASE_DIR = Path(__file__).resolve().parent.parent


def _layout_cfg(config: Dict[str, Any] | None) -> Dict[str, Any]:
    return dict((config or {}).get("layout") or {})


def _fallback_layout_path(config: Dict[str, Any] | None) -> Path:
    cfg = _layout_cfg(config)
    raw = str(cfg.get("path") or "config/layout.json").strip() or "config/layout.json"
    p = Path(raw)
    if not p.is_absolute():
        p = BASE_DIR / p
    return p


def _layouts_dir(config: Dict[str, Any] | None) -> Path:
    cfg = _layout_cfg(config)
    raw = str(cfg.get("layouts_dir") or "config/layouts").strip() or "config/layouts"
    p = Path(raw)
    if not p.is_absolute():
        p = BASE_DIR / p
    return p


def _read_json(path: Path) -> Dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def list_layout_names(config: Dict[str, Any] | None) -> List[str]:
    names: List[str] = []

    d = _layouts_dir(config)
    if d.exists():
        for p in sorted(d.glob("*.json")):
            if p.is_file():
                names.append(p.stem)

    fallback = _fallback_layout_path(config)
    if fallback.exists():
        names.append(fallback.stem)

    # preserve order, dedupe
    out: List[str] = []
    seen = set()
    for n in names:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


def default_layout_name(config: Dict[str, Any] | None) -> str:
    cfg = _layout_cfg(config)
    explicit = str(cfg.get("default") or "").strip()
    names = list_layout_names(config)
    if explicit and explicit in names:
        return explicit
    if names:
        return names[0]
    return _fallback_layout_path(config).stem


def resolve_layout(config: Dict[str, Any] | None, name: str | None) -> Tuple[str, Path, Dict[str, Any]]:
    names = list_layout_names(config)
    wanted = (name or "").strip() or default_layout_name(config)
    if wanted not in names and names:
        wanted = default_layout_name(config)

    d = _layouts_dir(config)
    cand = d / f"{wanted}.json"
    fallback = _fallback_layout_path(config)

    if cand.exists():
        path = cand
    elif fallback.exists():
        path = fallback
        wanted = fallback.stem
    else:
        path = cand

    try:
        data = _read_json(path) if path.exists() else {"menu": [], "global": []}
    except Exception:
        data = {"menu": [], "global": []}

    data.setdefault("menu", [])
    data.setdefault("global", data.get("globals", []))
    data["__layout_name__"] = wanted
    data["__layout_path__"] = str(path)
    return wanted, path, data
