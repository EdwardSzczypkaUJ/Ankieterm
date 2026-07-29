from copy import deepcopy
from pathlib import Path

import pandas as pd
import streamlit as st

import survey_studio.filter_ui as filter_ui
from survey_studio.condition_tree import add_rule, empty_tree, ensure_tree
from survey_studio.condition_tree.component import ConditionTreeComponent as RealConditionTreeComponent
from survey_studio.studio import SurveyAnalyticsStudio

analysis = Path('/tmp/survey_filter_staged_apply_apptest')
analysis.mkdir(parents=True, exist_ok=True)
studio = SurveyAnalyticsStudio(analysis)
frame = pd.DataFrame({'age': [17, 18, 25, 42], 'city': ['A', 'B', 'C', 'D']})

adult_tree = add_rule(empty_tree(), field='age', operator='greater_or_equal', value=18)
manual_tree = add_rule(empty_tree(), field='age', operator='greater', value=30)
st.session_state.setdefault('stage.builder.tree', adult_tree)


def component_wire_tree(tree):
    node = deepcopy(ensure_tree(tree))

    def walk(current):
        current.pop('id', None)
        children = current.pop('children1', None)
        if isinstance(children, dict):
            current['children'] = [walk(child) for child in children.values()]
        return current

    return walk(node)


class FakeStagedConditionTreeComponent:
    """Mirror the bundled component: drafts stay in JS until Apply is pressed."""

    def __init__(self, _config):
        pass

    def render(self, seed_tree, *, key, min_height=600, placeholder=None):
        del key, min_height, placeholder
        if st.session_state.pop('stage.commit_once', False):
            return component_wire_tree(manual_tree)
        # A browser-only draft is intentionally invisible to Python.
        return component_wire_tree(seed_tree)


def set_selection(selected, description, definition):
    st.session_state['stage.result_count'] = len(selected)
    st.session_state['stage.result_description'] = description
    st.session_state['stage.result_definition'] = definition


if st.button('Create browser-only draft', key='stage.create_draft'):
    st.session_state['stage.browser_draft_exists'] = True
    st.rerun()

if st.button('Apply browser draft', key='stage.apply_draft'):
    st.session_state['stage.commit_once'] = True
    st.rerun()

filter_ui.ConditionTreeComponent = FakeStagedConditionTreeComponent
_real_staged_component_available = filter_ui.staged_component_available
filter_ui.staged_component_available = lambda: True
try:
    workspace = filter_ui.RichFilterWorkspace(
        studio=studio,
        dataset_id='demo',
        frame=frame,
        key=lambda suffix: f'stage.{suffix}',
        set_selection=set_selection,
        get_profile=lambda: studio.profiling.profile(frame, dataset_id='demo'),
    )
    if 'stage.result_count' not in st.session_state:
        workspace._apply_tree(notify=False)
    workspace.render()
finally:
    filter_ui.ConditionTreeComponent = RealConditionTreeComponent
    filter_ui.staged_component_available = _real_staged_component_available
