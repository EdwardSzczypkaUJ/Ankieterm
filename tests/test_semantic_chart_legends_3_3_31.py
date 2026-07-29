from __future__ import annotations

import pandas as pd

from survey_studio.charts import ChartService
from survey_studio.domain import ChartSpec


def _group_frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "_group_id": [0, 1, 0, 2, 1, 2, 2],
            "age_band": ["18–24", "18–24", "25–34", "25–34", "35–44", "35–44", "45+"],
            "x": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0],
            "score": [0.05, 0.15, 0.30, 0.45, 0.60, 0.80, 0.95],
        }
    )


def test_numeric_group_identifier_is_rendered_as_discrete_legend() -> None:
    figure = ChartService().build(
        _group_frame(),
        ChartSpec(
            title="Cluster sizes",
            chart_type="bar",
            x="_group_id",
            aggregation="count",
            x_axis_title="Cluster",
        ),
    )

    assert figure.layout.showlegend is True
    assert figure.layout.legend.title.text == "Cluster"
    assert figure.layout.legend.orientation == "h"
    assert {str(trace.name) for trace in figure.data} == {"0", "1", "2"}
    assert all(trace.showlegend is True for trace in figure.data)


def test_explicit_numeric_group_color_has_named_series_and_legend_title() -> None:
    figure = ChartService().build(
        _group_frame(),
        ChartSpec(
            title="Age by cluster",
            chart_type="bar",
            x="age_band",
            color="_group_id",
            aggregation="count",
            legend_title="KMeans cluster",
        ),
    )

    assert figure.layout.showlegend is True
    assert figure.layout.legend.title.text == "KMeans cluster"
    assert {str(trace.name) for trace in figure.data} == {"0", "1", "2"}


def test_continuous_color_uses_titled_colorbar_instead_of_unlabelled_colors() -> None:
    figure = ChartService().build(
        _group_frame(),
        ChartSpec(
            title="Continuous score",
            chart_type="scatter",
            x="x",
            y="score",
            color="score",
            color_mode="continuous",
            legend_title="Probability score",
            aggregation="none",
        ),
    )

    assert figure.layout.showlegend is False
    assert figure.layout.coloraxis.showscale is True
    assert figure.layout.coloraxis.colorbar.title.text == "Probability score"


def test_legend_can_be_hidden_explicitly() -> None:
    figure = ChartService().build(
        _group_frame(),
        ChartSpec(
            title="Hidden legend",
            chart_type="bar",
            x="_group_id",
            aggregation="count",
            legend_mode="never",
        ),
    )

    assert figure.layout.showlegend is False
    assert all(trace.showlegend is False for trace in figure.data)


def test_single_series_can_receive_an_explicit_legend() -> None:
    figure = ChartService().build(
        _group_frame(),
        ChartSpec(
            title="Score distribution",
            chart_type="histogram",
            x="score",
            aggregation="none",
            legend_mode="always",
            legend_title="Distribution",
            legend_position="right",
        ),
    )

    assert figure.layout.showlegend is True
    assert figure.layout.legend.orientation == "v"
    assert figure.layout.legend.title.text == "Distribution"
    assert str(figure.data[0].name) == "Distribution"


def test_legend_configuration_survives_model_roundtrip() -> None:
    spec = ChartSpec(
        legend_mode="always",
        legend_position="top",
        color_mode="discrete",
        legend_title="Segment",
    )
    loaded = ChartSpec.model_validate(spec.model_dump(mode="json"))
    assert loaded.legend_mode == "always"
    assert loaded.legend_position == "top"
    assert loaded.color_mode == "discrete"
    assert loaded.legend_title == "Segment"
