from __future__ import annotations

import pandas as pd

from survey_studio.charts import ChartService
from survey_studio.domain import ChartSpec


def _titles(figure) -> tuple[str, str]:
    return str(figure.layout.xaxis.title.text or ""), str(figure.layout.yaxis.title.text or "")


def test_aggregated_chart_has_semantic_axis_titles_instead_of_internal_column() -> None:
    frame = pd.DataFrame({"Miasto": ["Warszawa", "Kraków", "Warszawa"], "Ocena": [4, 5, 3]})
    service = ChartService()

    count_figure = service.build(
        frame,
        ChartSpec(title="Liczba odpowiedzi", chart_type="bar", x="Miasto", aggregation="count"),
    )
    mean_figure = service.build(
        frame,
        ChartSpec(title="Średnia ocena", chart_type="bar", x="Miasto", y="Ocena", aggregation="mean"),
    )

    count_x, count_y = _titles(count_figure)
    mean_x, mean_y = _titles(mean_figure)
    assert count_x == "Miasto"
    assert count_y and count_y != "__value__"
    assert mean_x == "Miasto"
    assert "Ocena" in mean_y
    assert "__value__" not in mean_y


def test_horizontal_chart_swaps_semantic_axis_titles() -> None:
    frame = pd.DataFrame({"Dział": ["A", "B", "A"], "Wynik": [1, 2, 3]})
    figure = ChartService().build(
        frame,
        ChartSpec(
            title="Wynik według działu",
            chart_type="horizontal_bar",
            x="Dział",
            y="Wynik",
            aggregation="mean",
            orientation="h",
        ),
    )
    x_title, y_title = _titles(figure)
    assert "Wynik" in x_title
    assert y_title == "Dział"


def test_custom_axis_titles_and_legend_title_are_preserved() -> None:
    frame = pd.DataFrame({"city_code": ["WAW", "KRK"], "score": [4, 5], "segment": ["A", "B"]})
    spec = ChartSpec(
        title="Oceny",
        chart_type="scatter",
        x="city_code",
        y="score",
        color="segment",
        x_axis_title="Miejscowość respondenta",
        y_axis_title="Ocena w skali 1–5",
        legend_title="Segment klienta",
        aggregation="none",
    )
    figure = ChartService().build(frame, spec)

    assert _titles(figure) == ("Miejscowość respondenta", "Ocena w skali 1–5")
    assert figure.layout.legend.title.text == "Segment klienta"
    assert ChartSpec.model_validate(spec.model_dump(mode="json")).x_axis_title == "Miejscowość respondenta"


def test_mapped_column_labels_are_used_when_axis_titles_are_automatic() -> None:
    frame = pd.DataFrame({"city_code": ["WAW", "KRK"], "score": [4, 5]})
    figure = ChartService().build(
        frame,
        ChartSpec(title="Oceny", chart_type="scatter", x="city_code", y="score", aggregation="none"),
        column_labels={"city_code": "Miasto", "score": "Ocena ogólna"},
    )
    assert _titles(figure) == ("Miasto", "Ocena ogólna")


def test_one_hot_chart_keeps_answer_and_selection_axis_meaning() -> None:
    frame = pd.DataFrame({"Kanały__E-mail": [1, 0, 1], "Kanały__Telefon": [0, 1, 0]})
    spec = ChartSpec(
        title="Najczęściej wybierane odpowiedzi — Kanały",
        chart_type="horizontal_bar",
        x="__studio_one_hot_value__",
        y="__studio_one_hot_label__",
        aggregation="sum",
        orientation="h",
    )
    x_title, y_title = _titles(ChartService().build(frame, spec))
    assert x_title and y_title
    assert "__studio" not in x_title
    assert "__studio" not in y_title
    assert "Answer" in y_title or "Odpowied" in y_title


def test_tick_values_have_explicit_contrasting_font_and_are_not_hidden() -> None:
    frame = pd.DataFrame({"Miasto": ["Warszawa", "Kraków"], "Ocena": [4, 5]})
    figure = ChartService().build(
        frame,
        ChartSpec(title="Oceny", chart_type="bar", x="Miasto", y="Ocena", aggregation="mean"),
    )

    assert figure.layout.xaxis.showticklabels is True
    assert figure.layout.yaxis.showticklabels is True
    assert figure.layout.xaxis.tickfont.color == "#334155"
    assert figure.layout.yaxis.tickfont.color == "#334155"
    assert figure.layout.xaxis.ticks == "outside"
    assert figure.layout.yaxis.ticks == "outside"
