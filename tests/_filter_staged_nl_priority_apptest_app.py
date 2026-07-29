from copy import deepcopy
from pathlib import Path

import pandas as pd
import streamlit as st

import survey_studio.filter_ui as filter_ui
from survey_studio.condition_tree import add_rule, empty_tree, ensure_tree
from survey_studio.condition_tree.component import ConditionTreeComponent as RealConditionTreeComponent
from survey_studio.studio import SurveyAnalyticsStudio

analysis = Path('/tmp/survey_filter_staged_nl_priority_apptest')
analysis.mkdir(parents=True, exist_ok=True)
studio = SurveyAnalyticsStudio(analysis)
frame = pd.DataFrame({'age': [17, 25, 42, 55], 'city': ['A', 'B', 'C', 'D']})

initial_tree = add_rule(empty_tree(), field='age', operator='greater_or_equal', value=18)
visual_tree = add_rule(empty_tree(), field='age', operator='less', value=20)
st.session_state.setdefault('prio.builder.tree', initial_tree)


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
    """Emit a visual commit on the same run as the later NL button click."""

    def __init__(self, _config):
        pass

    def render(self, seed_tree, *, key, min_height=600, placeholder=None):
        del key, min_height, placeholder
        # Widget values are hydrated before the script starts.  This mirrors a
        # real custom component whose last output is returned before Python
        # reaches the NL tab during the button-click rerun.
        if st.session_state.get('prio.builder.natural_filter'):
            return component_wire_tree(visual_tree)
        return component_wire_tree(seed_tree)


def set_selection(selected, description, definition):
    st.session_state['prio.result_count'] = len(selected)
    st.session_state['prio.result_description'] = description
    st.session_state['prio.result_definition'] = definition


filter_ui.ConditionTreeComponent = FakeStagedConditionTreeComponent
_real_staged_component_available = filter_ui.staged_component_available
filter_ui.staged_component_available = lambda: True
try:
    workspace = filter_ui.RichFilterWorkspace(
        studio=studio,
        dataset_id='demo',
        frame=frame,
        key=lambda suffix: f'prio.{suffix}',
        set_selection=set_selection,
        get_profile=lambda: studio.profiling.profile(frame, dataset_id='demo'),
    )
    if 'prio.result_count' not in st.session_state:
        workspace._apply_tree(notify=False)
    workspace.render()
finally:
    filter_ui.ConditionTreeComponent = RealConditionTreeComponent
    filter_ui.staged_component_available = _real_staged_component_available
