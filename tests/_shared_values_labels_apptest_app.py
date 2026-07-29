from ui.panels.shared_values_test_panel import SharedValuesTestPanel

SharedValuesTestPanel(
    instance_id="test.shared.a",
    view_name="A",
    description="This is the first view of the same SharedVar values.",
).render()
SharedValuesTestPanel(
    instance_id="test.shared.b",
    view_name="B",
    description="This is the second view. Changes made in either view use the same SharedVar keys.",
).render()
