from __future__ import annotations
import streamlit as st
from core import debug as D   # new

EPOCH_KEY = "__shared_epoch__"

def get_epoch() -> int:
    return int(st.session_state.get(EPOCH_KEY, 0))  # GET 105

def bump_epoch(*, reason: str = "", key: str | None = None) -> None:
    old = get_epoch()
    new = old + 1
    st.session_state[EPOCH_KEY] = new
    D.dbg_kv("epoch.bump", {
        "old": old,
        "new": new,
        "reason": reason,
        "key": key,
    })