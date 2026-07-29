from __future__ import annotations

from pathlib import Path
from typing import List
import json

import streamlit as st

from ui.panels.base_panel import BasePanel
from core.shared_var import SharedVar
from ui.widgets import Widgets as W
from ui.theme_loader import get_theme_names
from core.i18n import _tr, get_supported_languages, set_lang


class CustomControlPanel(BasePanel):
    """
    Restricted control panel intended for customer-facing layouts.

    Available options:
    - Theme/background
    - UI language (existing catalogs only)
    - Active layout (loaded from config/layouts/*.json)

    Intentionally NOT available here:
    - create language
    - active translator
    - panel controls / wrappers / internal settings
    """

    key = "custom-control"

    def __init__(self, state=None):
        super().__init__(state=state)
        self._theme = SharedVar("ui.theme_name", default="funky", persist=True)
        self._locale = SharedVar("ui.locale", default="english", persist=True)
        self._layout_name = SharedVar("ui.layout_name", default=self._default_layout_name(), persist=True)

    def _set_flash(self, level: str, message: str) -> None:
        st.session_state["custom_control_panel_flash"] = {"level": str(level), "message": str(message)}

    def _consume_flash(self) -> None:
        flash = st.session_state.pop("custom_control_panel_flash", None)
        if not isinstance(flash, dict):
            return
        level = str(flash.get("level") or "info").lower()
        msg = str(flash.get("message") or "").strip()
        if not msg:
            return
        if level == "success":
            W.success(self,msg)
        elif level == "warning":
            W.warning(self,msg)
        else:
            W.info(self,msg)

    @property
    def _base_dir(self) -> Path:
        return Path(__file__).resolve().parents[2]

    @property
    def _config_path(self) -> Path:
        return self._base_dir / "config" / "config.json"

    @property
    def _layouts_dir(self) -> Path:
        cfg = self._load_config()
        rel = str(((cfg.get("layout") or {}).get("layouts_dir") or "config/layouts")).strip()
        return (self._base_dir / rel).resolve() if not Path(rel).is_absolute() else Path(rel)

    def _load_config(self) -> dict:
        try:
            if self._config_path.exists():
                data = json.loads(self._config_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
        return {}

    def _default_layout_name(self) -> str:
        cfg = self._load_config()
        layout_cfg = cfg.get("layout") or {}
        default_name = str(layout_cfg.get("default") or "").strip()
        if default_name:
            return default_name
        path_name = str(layout_cfg.get("path") or "config/layout.json").strip()
        return Path(path_name).stem or "layout"

    def _list_layout_names(self) -> List[str]:
        names: List[str] = []
        d = self._layouts_dir
        if d.exists():
            for p in sorted(d.glob("*.json")):
                if p.is_file():
                    names.append(p.stem)
        if not names:
            names.append(self._default_layout_name())
        return sorted(dict.fromkeys(names))

    def render(self, **kwargs) -> None:
        self._consume_flash()

        theme_names = get_theme_names() or ["funky"]
        current_theme = str(self._theme.get(trace="SVGET_CUSTOM_CTRL_THEME") or theme_names[0])
        if current_theme not in theme_names:
            current_theme = theme_names[0]

        langs = get_supported_languages() or ["english"]
        current_lang = str(self._locale.get(trace="SVGET_CUSTOM_CTRL_LANG") or langs[0])
        if current_lang not in langs:
            current_lang = langs[0]

        layouts = self._list_layout_names()
        current_layout = str(self._layout_name.get(trace="SVGET_CUSTOM_CTRL_LAYOUT") or layouts[0])
        if current_layout not in layouts:
            current_layout = layouts[0]
            self._layout_name.set(current_layout, trace="SVSET_CUSTOM_CTRL_LAYOUT_CLAMP")

        prev_theme = current_theme
        prev_lang = current_lang
        prev_layout = current_layout

        W.header(self, "Global settings", icon="⚙️", level=3)
        W.select(
            self,
            label=_tr("Theme"),
            var=self._theme,
            options=theme_names,
            default=current_theme,
            widget_id="custom_control.theme",
        )
        W.select(
            self,
            label=_tr("Language"),
            var=self._locale,
            options=langs,
            default=current_lang,
            widget_id="custom_control.language",
        )
        W.select(
            self,
            label=_tr("Layout"),
            var=self._layout_name,
            options=layouts,
            default=current_layout,
            widget_id="custom_control.layout",
        )

        new_theme = str(self._theme.get(trace="SVGET_CUSTOM_CTRL_THEME_AFTER") or prev_theme)
        new_lang = str(self._locale.get(trace="SVGET_CUSTOM_CTRL_LANG_AFTER") or prev_lang)
        new_layout = str(self._layout_name.get(trace="SVGET_CUSTOM_CTRL_LAYOUT_AFTER") or prev_layout)

        changed = False

        if new_lang != prev_lang:
            set_lang(new_lang)
            changed = True

        if new_theme != prev_theme:
            changed = True

        if new_layout != prev_layout:
            changed = True

        if changed:
            self._set_flash("success", _tr("Settings updated."))
            st.rerun()
