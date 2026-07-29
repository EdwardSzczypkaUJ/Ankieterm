from copy import deepcopy
from pathlib import Path

import pandas as pd
import streamlit as st

import survey_studio.filter_ui as filter_ui
from survey_studio.condition_tree import add_rule, empty_tree, ensure_tree
from survey_studio.condition_tree.component import ConditionTreeComponent as RealConditionTreeComponent
from survey_studio.studio import SurveyAnalyticsStudio

analysis = Path('/tmp/survey_filter_stale_component_apptest')
analysis.mkdir(parents=True, exist_ok=True)
studio = SurveyAnalyticsStudio(analysis)
frame = pd.DataFrame({'age': [17, 18, 25, 42], 'city': ['A', 'B', 'C', 'D']})

old_tree = add_rule(empty_tree(), field='age', operator='less', value=18)
adult_tree = add_rule(empty_tree(), field='age', operator='greater_or_equal', value=18)
manual_tree = add_rule(empty_tree(), field='age', operator='greater', value=30)
st.session_state.setdefault('sim.builder.tree', old_tree)


def component_wire_tree(tree):
    """Mirror the real component's browser-to-Python wire representation."""

    node = deepcopy(ensure_tree(tree))

    def walk(current):
        current.pop('id', None)
        children = current.pop('children1', None)
        if isinstance(children, dict):
            current['children'] = [walk(child) for child in children.values()]
        return current

    return walk(node)


class FakeConditionTreeComponent:
    def __init__(self, _config):
        pass

    def render(self, seed_tree, *, key, min_height=600, placeholder=None):
        del key, min_height, placeholder
        mode = st.session_state.get('sim.fake_mode', 'normal')
        if mode == 'stale_once' and not st.session_state.get('sim.stale_consumed'):
            st.session_state['sim.stale_consumed'] = True
            return component_wire_tree(old_tree)
        if mode == 'manual_edit_once' and not st.session_state.get('sim.edit_consumed'):
            st.session_state['sim.edit_consumed'] = True
            return component_wire_tree(manual_tree)
        return component_wire_tree(seed_tree)


def set_selection(selected, description, definition):
    st.session_state['sim.result_count'] = len(selected)
    st.session_state['sim.result_description'] = description
    st.session_state['sim.result_definition'] = definition


filter_ui.ConditionTreeComponent = FakeConditionTreeComponent
_real_staged_component_available = filter_ui.staged_component_available
filter_ui.staged_component_available = lambda: False
try:
    workspace = filter_ui.RichFilterWorkspace(
        studio=studio,
        dataset_id='demo',
        frame=frame,
        key=lambda suffix: f'sim.{suffix}',
        set_selection=set_selection,
        get_profile=lambda: studio.profiling.profile(frame, dataset_id='demo'),
    )
    workspace.render()

    if st.button('Generate adult with stale callback', key='sim.generate_adult'):
        st.session_state['sim.fake_mode'] = 'stale_once'
        st.session_state.pop('sim.stale_consumed', None)
        workspace._queue_tree_sync(
            adult_tree,
            origin='natural_language',
            text='adult generated',
            apply_selection=True,
        )

    if st.button('Simulate visual tree edit', key='sim.visual_edit'):
        st.session_state['sim.fake_mode'] = 'manual_edit_once'
        st.session_state.pop('sim.edit_consumed', None)
        st.rerun()
finally:
    filter_ui.ConditionTreeComponent = RealConditionTreeComponent
    filter_ui.staged_component_available = _real_staged_component_available
