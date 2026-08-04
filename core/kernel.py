from __future__ import annotations
from typing import Optional
from pathlib import Path
import os
import streamlit as st, json
from core.router import Router
from core.sac_menu import SacMenu
from core.ui_sac import UIBinderSAC
from core.app_state import AppState
from core import debug as D
from core.shared_var import SharedVar
from core.layout_catalog import default_layout_name, list_layout_names, resolve_layout

from core.i18n import set_lang as set_ui_lang 
from ui.dataframe_display import install_streamlit_dataframe_guard
from ui.theme_loader import ( get_theme_names, get_active_theme, inject_theme_from_files )


class AppKernel:
    _instance: Optional["AppKernel"] = None
    def __init__(self, config_path: str = "config/config.json"):
        if AppKernel._instance is not None: raise RuntimeError("singleton")
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                self.config = json.load(f) or {}
        except Exception:
            self.config = {}

        persist_path = self.config.get("state", {}).get("persist_path")  # GET 109
        self.state = AppState.configure(persist_path)

        debug_cfg = self.config.get("debug", {}) or {}
        self._debug_default_active = bool(debug_cfg.get("default_active", False))
        self._debug_default_channel = str(debug_cfg.get("default_channel", "console+ui") or "console+ui")
        if self.state.get("debug.active", None) is None:
            self.state.set("debug.active", self._debug_default_active)
            self.state.set_persistent("debug.active", True)
        if self.state.get("debug.channel", None) is None:
            self.state.set("debug.channel", self._debug_default_channel)
            self.state.set_persistent("debug.channel", True)

        self.router = Router()
        self.menu   = None
        self.layout = None
        self.binder = None
        self._config_default_theme = ( self.config.get("theme", {}).get("default") or "Dark" )  # GET 110
        self._theme_var = SharedVar( "ui.theme_name", default=self._config_default_theme, persist=True )

        AppKernel._instance = self

        self._config_default_locale = ( self.config.get("i18n", {}).get("default_locale") or "english" )  # GET 111
        self._locale = SharedVar( "ui.locale", default=self._config_default_locale, persist=True )
        self._config_default_layout = default_layout_name(self.config)
        self._layout_name = SharedVar("ui.layout_name", default=self._config_default_layout, persist=True)
        self._active_layout_name = None

        # --- MML: providers + env from config ---
        mml_cfg = self.config.get("mml", {}) or {}  # GET 112

        # 1) providers registry from config (package name, np. "mml.providers")
        providers_pkg = mml_cfg.get("providers_package")  # GET 113
        if providers_pkg:
            try:
                from mml import providers as mml_providers
                mml_providers.configure_from_package(providers_pkg)
            except Exception:
                # cicho: fallback w mml.providers zrobi swoje
                pass

        # 2) env root / name → zapisujemy do AppState, żeby panel mógł użyć
        env_root = mml_cfg.get("env_root")  # GET 114
        if env_root:
            self.state.set("mml.env_root", env_root)  # SET 24

        env_name = mml_cfg.get("env_name")  # GET 115
        if env_name:
            self.state.set("mml.env_name", env_name)  # SET 25






    @classmethod
    def get(cls) -> "AppKernel":
        return cls._instance or AppKernel()

    def _sync_debug_preferences(self) -> None:
        """Apply the persisted debug switch before any panel is rendered.

        Streamlit reruns the script from the top.  Previously ``build()`` forced
        debug on at the beginning of every rerun and the DebugConsolePanel only
        switched it off near the end.  As a result the application kept
        collecting most of the run even when the toggle showed inactive.
        """
        active = bool(self.state.get("debug.active", self._debug_default_active))
        channel = str(self.state.get("debug.channel", self._debug_default_channel) or self._debug_default_channel)

        # An explicit force flag is reserved for diagnostics started by an
        # administrator.  Ordinary DEBUG/UI_DEBUG variables do not override the
        # user's persisted switch.
        force = str(os.environ.get("ANKIETERM_DEBUG_FORCE", "")).strip().lower() in {"1", "true", "yes", "on"}
        if force:
            active = True
        D.setup_debug(enabled=active, channel=channel)

    def build(self):
        self._sync_debug_preferences()

        requested = str(self._layout_name.get(trace="SVGET_LAYOUT_NAME") or self._config_default_layout).strip()
        names = list_layout_names(self.config)
        if names and requested not in names:
            requested = self._config_default_layout if self._config_default_layout in names else names[0]
            self._layout_name.set(requested, trace="SVSET_LAYOUT_NAME_CLAMP")

        layout_name, layout_path, layout_data = resolve_layout(self.config, requested)
        self._active_layout_name = layout_name
        self.layout = layout_data
        self.menu = SacMenu(layout_path=str(layout_path), open_all=self.config.get("sac", {}).get("open_all", False))
        self.binder = UIBinderSAC(
            state=self.state,
            panel_factory=None,
            menu=self.menu,
            router=self.router,
            layout=self.layout,
            layout_name=layout_name,
        )

    def _inject_nav_css(self):
        st.markdown("""
        <style>
          [data-testid="stSidebar"] { min-width: 260px !important; }
          .ant-menu-item, .ant-menu-submenu-title { line-height: 40px !important; height: 40px !important; }
          .ant-menu-item .ant-menu-title-content { font-weight: 600; }
          .ant-menu-submenu .ant-menu-title-content { opacity: .95; }
        </style>
        """, unsafe_allow_html=True)

    def _apply_theme(self):
        # 1) Determine current theme name
        name = self._theme_var.get(trace="SVGET_0061") or ""  # GET 118

        if not name:
            # Not set in state yet -> use config default if any
            if self._config_default_theme:
                name = self._config_default_theme
            else:
                # No config default -> first discovered theme, if any
                names = get_theme_names()
                if names:
                    name = names[0]

        # Keep SharedVar in sync (in case we picked first theme)
        if name and name != (self._theme_var.get(trace="SVGET_0062") or ""):  # GET 119
            self._theme_var.set(name, trace="SVSET_0013")  # SET 26

        # 2) Apply theme if we actually have any
        if not name:
            return  # no themes at all; fail-safe

        active = get_active_theme(name)
        inject_theme_from_files( st, css_template_path=active["css"], tokens_path=active["tokens"])

    def run(self):
        # Apply the current toggle at the very beginning of every Streamlit
        # rerun, before SharedVar/widget instrumentation can emit anything.
        self._sync_debug_preferences()
        current_layout = str(self._layout_name.get(trace="SVGET_LAYOUT_NAME_RUN") or self._config_default_layout).strip()
        if self.binder is None or current_layout != self._active_layout_name:
            self.build()
        st.set_page_config(page_title=self.config.get("app",{}).get("title","Ankieterm Block Platform"), layout="wide")  # GET 120

        # Explicit bootstrap: package imports remain side-effect free.
        install_streamlit_dataframe_guard(st_module=st)

        self._apply_theme()
        #self._inject_nav_css()

        self.binder.render()
#        st.markdown("""
#        <script>
#        const applySidebarFix = () => {
#            // znajdź shadowRoot menu SAC (uwaga: różne wersje mają różne struktury)
#            const roots = document.querySelectorAll('streamlit-component');
#            roots.forEach(root => {
#                try {
#                    const shadow = root.shadowRoot;
#                    if (!shadow) return;
#        
#                    const menus = shadow.querySelectorAll('.ant-menu, ul[class*="ant-menu"]');
#                    menus.forEach(m => {
#                        m.style.backgroundColor = "%(bg)s";
#                        m.style.color = "%(fg)s";
#                    });
#                } catch (e) {}
#            });
#        };
#        
#        setTimeout(applySidebarFix, 300);
#        setTimeout(applySidebarFix, 1000);
#        </script>
#        """ % {
#            "bg": "{sidebar_bg}",
#            "fg": "{sidebar_text}",
#        }, unsafe_allow_html=True)









