# core/wrap_registry.py
from __future__ import annotations
from typing import Any, Dict, List
import streamlit as st

class _WrapRegistry:
    _KEY = "__wrap_registry_items__"

    def _lst(self) -> List[Dict[str, Any]]:
        if self._KEY not in st.session_state:
            st.session_state[self._KEY] = []
        return st.session_state[self._KEY]

    def clear(self) -> None:
        st.session_state[self._KEY] = []

    def put(self, item: Dict[str, Any]) -> None:
        self._lst().append(item)

    def items(self) -> List[Dict[str, Any]]:
        return list(self._lst())

WRAPS = _WrapRegistry()
