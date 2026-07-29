from copy import deepcopy

import pandas as pd
import streamlit as st

import survey_studio.condition_tree.component as component_module
from survey_studio.condition_tree import (
    ConditionTreeComponent,
    add_rule,
    build_component_config,
    empty_tree,
    ensure_tree,
    tree_signature,
    tree_to_component_wire,
    tree_to_mask,
)

frame = pd.DataFrame({"age": [17, 18, 25, 42]})
adult_tree = add_rule(empty_tree(), field="age", operator="greater_or_equal", value=18)
manual_tree = add_rule(empty_tree(), field="age", operator="greater", value=30)
external_tree = add_rule(empty_tree(), field="age", operator="less", value=25)
st.session_state.setdefault("revision.canonical", adult_tree)
st.session_state.setdefault("revision.emit_mode", "none")

if st.button("Emit a valid applied commit", key="revision.valid_commit"):
    st.session_state["revision.emit_mode"] = "fresh"

if st.button("Replace canonical filter externally", key="revision.external_replace"):
    st.session_state["revision.canonical"] = external_tree
    # Keep the previous component value available, exactly as Streamlit does
    # before the browser receives the new seed arguments.
    st.session_state["revision.emit_mode"] = "stale"


def fake_component(**kwargs):
    mode = st.session_state.get("revision.emit_mode")
    if mode == "fresh":
        metadata = {
            "seed_revision": kwargs["seed_revision"],
            "config_revision": kwargs["config_revision"],
        }
        st.session_state["revision.last_tree"] = deepcopy(manual_tree)
        st.session_state["revision.last_metadata"] = metadata
        st.session_state["revision.emit_mode"] = "stale"
        return [tree_to_component_wire(manual_tree), "", metadata]
    if mode == "stale":
        return [
            tree_to_component_wire(st.session_state["revision.last_tree"]),
            "",
            deepcopy(st.session_state["revision.last_metadata"]),
        ]
    return None


real_component = component_module._staged_condition_tree
component_module._staged_condition_tree = fake_component
try:
    seed = ensure_tree(st.session_state["revision.canonical"])
    rendered = ConditionTreeComponent(build_component_config(frame)).render(
        seed,
        key="revision.component",
    )
finally:
    component_module._staged_condition_tree = real_component

if tree_signature(rendered) != tree_signature(seed):
    st.session_state["revision.canonical"] = rendered

canonical = ensure_tree(st.session_state["revision.canonical"])
st.session_state["revision.result_count"] = int(tree_to_mask(frame, canonical).sum())
st.session_state["revision.signature"] = tree_signature(canonical)
