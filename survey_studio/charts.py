from __future__ import annotations

from collections.abc import Mapping
from numbers import Real
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

from core.i18n import _tr
from core.telemetry import emit, operation, set_object_status

from .domain import ChartSpec, ChartType
from .storage import AtomicJsonStore, WorkspacePaths, safe_id, utc_now

REPORT_PALETTE = [
    "#2563EB",  # blue
    "#0D9488",  # teal
    "#F59E0B",  # amber
    "#E11D48",  # rose
    "#7C3AED",  # violet
    "#16A34A",  # green
    "#EA580C",  # orange
    "#0891B2",  # cyan
    "#DB2777",  # pink
    "#4F46E5",  # indigo
]


def _trace_sequence(value: Any) -> list[Any]:
    """Convert a Plotly vector to a list without NumPy truth-value errors."""

    if value is None:
        return []
    try:
        return list(value)
    except TypeError:
        return [value]


def _rgba(hex_color: str, alpha: float) -> str:
    value = str(hex_color).lstrip("#")
    if len(value) != 6:
        return hex_color
    try:
        red, green, blue = (int(value[index : index + 2], 16) for index in (0, 2, 4))
    except ValueError:
        return hex_color
    return f"rgba({red},{green},{blue},{max(0.0, min(1.0, alpha)):.3f})"


def style_plotly_traces(
    figure: go.Figure,
    palette: list[str] | tuple[str, ...] = REPORT_PALETTE,
    *,
    dark: bool = False,
) -> go.Figure:
    """Assign explicit accessible colours to every supported Plotly trace.

    A layout ``colorway`` alone does not colour categories in a one-trace bar
    chart and can be overridden by browser/Streamlit dark-mode defaults.  This
    function makes HTML reports deterministic: no data trace is left with the
    implicit black default.
    """

    colors = [str(color) for color in palette if str(color).strip()] or list(REPORT_PALETTE)
    traces = list(figure.data or ())
    bar_count = sum(str(getattr(trace, "type", "")).casefold() == "bar" for trace in traces)
    for index, trace in enumerate(traces):
        chart_type = str(getattr(trace, "type", "")).casefold()
        color = colors[index % len(colors)]
        try:
            if chart_type == "bar":
                categories = _trace_sequence(getattr(trace, "x", None))
                if not categories:
                    categories = _trace_sequence(getattr(trace, "y", None))
                marker = getattr(trace, "marker", None)
                existing_color = getattr(marker, "color", None) if marker is not None else None
                existing_values = [] if isinstance(existing_color, str) else _trace_sequence(existing_color)
                numeric_colour = bool(existing_values) and all(
                    item is None or isinstance(item, Real) for item in existing_values
                )
                if numeric_colour:
                    marker_update: dict[str, Any] = {
                        "color": existing_color,
                        "colorscale": "Turbo" if not dark else "Plasma",
                        "showscale": True,
                        "line": {"color": "#FFFFFF" if not dark else "#0F172A", "width": 0.8},
                    }
                else:
                    marker_color: Any = color
                    if bar_count == 1 and len(categories) > 1:
                        marker_color = [colors[item % len(colors)] for item in range(len(categories))]
                    marker_update = {
                        "color": marker_color,
                        "line": {"color": "#FFFFFF" if not dark else "#0F172A", "width": 0.8},
                    }
                trace.update(marker=marker_update, opacity=0.94)
            elif chart_type == "histogram":
                trace.update(
                    marker={
                        "color": color,
                        "line": {"color": "#FFFFFF" if not dark else "#0F172A", "width": 0.7},
                    },
                    opacity=0.88,
                )
            elif chart_type in {"scatter", "scattergl"}:
                mode = str(getattr(trace, "mode", "") or "")
                update: dict[str, Any] = {}
                if "markers" in mode or not mode:
                    marker = getattr(trace, "marker", None)
                    existing_color = getattr(marker, "color", None) if marker is not None else None
                    marker_update: dict[str, Any] = {
                        "size": 9,
                        "line": {"color": "#FFFFFF" if not dark else "#0F172A", "width": 0.7},
                    }
                    if existing_color is not None and not isinstance(existing_color, str):
                        existing_values = _trace_sequence(existing_color)
                        numeric_values = [item for item in existing_values if item is not None]
                        if numeric_values and all(isinstance(item, Real) for item in numeric_values):
                            # Preserve the semantic continuous-colour channel
                            # created by Plotly Express, but replace its theme
                            # dependent/default scale with a vivid one.
                            marker_update.update(
                                colorscale="Turbo" if not dark else "Plasma",
                                showscale=True,
                                colorbar={"outlinewidth": 0, "thickness": 12},
                            )
                        else:
                            marker_update["color"] = color
                    else:
                        existing_text = str(existing_color or "").strip().casefold()
                        marker_update["color"] = (
                            color
                            if existing_text in {
                                "",
                                "black",
                                "#000",
                                "#000000",
                                "rgb(0,0,0)",
                                "rgba(0,0,0,1)",
                            }
                            else existing_color
                        )
                    update["marker"] = marker_update
                if "lines" in mode or str(getattr(trace, "fill", "") or "") not in {"", "none"}:
                    update["line"] = {"color": color, "width": 2.6}
                if str(getattr(trace, "fill", "") or "") not in {"", "none"}:
                    update["fillcolor"] = _rgba(color, 0.23 if not dark else 0.34)
                if update:
                    trace.update(**update)
            elif chart_type == "pie":
                labels = _trace_sequence(getattr(trace, "labels", None))
                trace.update(
                    marker={
                        "colors": [colors[item % len(colors)] for item in range(max(1, len(labels)))],
                        "line": {"color": "#FFFFFF" if not dark else "#0F172A", "width": 1.2},
                    },
                    textinfo="percent+label",
                )
            elif chart_type == "box":
                trace.update(
                    fillcolor=_rgba(color, 0.38),
                    line={"color": color, "width": 2},
                    marker={"color": color},
                )
            elif chart_type == "violin":
                trace.update(
                    fillcolor=_rgba(color, 0.48),
                    line={"color": color, "width": 2},
                    marker={"color": color},
                    opacity=0.86,
                )
            elif chart_type in {"heatmap", "contour"}:
                trace.update(
                    colorscale=[
                        [0.0, colors[3 % len(colors)]],
                        [0.5, "#F8FAFC" if not dark else "#1E293B"],
                        [1.0, colors[0]],
                    ]
                )
            elif chart_type in {"funnel", "waterfall"}:
                trace.update(marker={"color": color})
            elif chart_type in {"treemap", "sunburst"}:
                labels = _trace_sequence(getattr(trace, "labels", None))
                trace.update(marker={"colors": [colors[item % len(colors)] for item in range(max(1, len(labels)))]})
            else:
                marker = getattr(trace, "marker", None)
                line = getattr(trace, "line", None)
                if marker is not None:
                    trace.update(marker={"color": color})
                if line is not None:
                    trace.update(line={"color": color, "width": 2.4})
        except Exception:
            # Presentation must never invalidate a valid data artifact.
            continue
    return figure


class ChartError(ValueError):
    pass


class ChartService:
    """Heuristic chart recommendations and Plotly rendering from portable specs."""

    def __init__(self, analysis_dir: str | Path | None = None) -> None:
        self.paths = WorkspacePaths(analysis_dir).ensure() if analysis_dir else None
        self.store = AtomicJsonStore()

    @staticmethod
    def _style_figure(figure: go.Figure) -> go.Figure:
        """Apply an explicit colorful theme that survives HTML embedding."""

        style_plotly_traces(figure, REPORT_PALETTE, dark=False)
        figure.update_layout(
            template="plotly_white",
            colorway=REPORT_PALETTE,
            paper_bgcolor="#FFFFFF",
            plot_bgcolor="#F8FAFC",
            font={"family": "Inter, Segoe UI, Arial, sans-serif", "color": "#172033", "size": 13},
            title={"font": {"color": "#172033", "size": 20}, "x": 0.02, "xanchor": "left"},
            legend={
                "bgcolor": "rgba(255,255,255,0.88)",
                "bordercolor": "#D8E1EC",
                "borderwidth": 1,
                "title": {"font": {"color": "#334155"}},
            },
            margin={"l": 62, "r": 34, "t": 72, "b": 58},
            hoverlabel={"bgcolor": "#172033", "font": {"color": "#FFFFFF"}},
        )
        axis_title_font = {"color": "#172033", "size": 14, "family": "Inter, Segoe UI, Arial, sans-serif"}
        axis_tick_font = {"color": "#334155", "size": 12, "family": "Inter, Segoe UI, Arial, sans-serif"}
        figure.update_xaxes(
            gridcolor="#E2E8F0",
            zerolinecolor="#CBD5E1",
            linecolor="#CBD5E1",
            title_font=axis_title_font,
            tickfont=axis_tick_font,
            tickcolor="#64748B",
            showticklabels=True,
            ticks="outside",
            automargin=True,
        )
        figure.update_yaxes(
            gridcolor="#E2E8F0",
            zerolinecolor="#CBD5E1",
            linecolor="#CBD5E1",
            title_font=axis_title_font,
            tickfont=axis_tick_font,
            tickcolor="#64748B",
            showticklabels=True,
            ticks="outside",
            automargin=True,
        )
        return figure

    @staticmethod
    def _column_label(column: str | None, labels: Mapping[str, str] | None = None) -> str:
        name = str(column or "").strip()
        if not name:
            return ""
        synthetic = {
            "__studio_one_hot_value__": _tr("Number of selections"),
            "__studio_one_hot_label__": _tr("Answer"),
            "__value__": _tr("Value"),
        }
        return str((labels or {}).get(name) or synthetic.get(name) or name)

    @classmethod
    def _aggregation_title(cls, spec: ChartSpec, labels: Mapping[str, str] | None = None) -> str:
        value_label = cls._column_label(spec.y, labels)
        aggregation = str(spec.aggregation or "none")
        if aggregation == "count" or not spec.y:
            return _tr("Number of records")
        if aggregation == "none":
            return value_label or _tr("Value")
        names = {
            "sum": _tr("Sum"),
            "mean": _tr("Mean"),
            "median": _tr("Median"),
            "min": _tr("Minimum"),
            "max": _tr("Maximum"),
        }
        operation_name = names.get(aggregation, aggregation)
        return f"{operation_name}: {value_label}" if value_label else operation_name

    @classmethod
    def _axis_titles(
        cls,
        spec: ChartSpec,
        labels: Mapping[str, str] | None = None,
    ) -> tuple[str, str, str]:
        """Return visible X, Y and legend titles for every supported chart.

        Plotly's defaults are not sufficient after aggregation because the
        generated value column is called ``__value__``.  Explicit titles also
        make static HTML/PDF/DOCX exports consistent with the interactive view.
        """

        chart_type = str(spec.chart_type)
        x_field = cls._column_label(spec.x, labels)
        y_field = cls._column_label(spec.y, labels)
        aggregated = cls._aggregation_title(spec, labels)
        legend = str(spec.legend_title or "").strip() or cls._column_label(spec.color, labels)

        if spec.x == "__studio_one_hot_value__" or spec.y == "__studio_one_hot_label__":
            default_x, default_y = _tr("Number of selections"), _tr("Answer")
        elif chart_type == ChartType.HISTOGRAM.value:
            default_x, default_y = x_field, _tr("Number of records")
        elif chart_type == ChartType.HEATMAP.value:
            default_x = default_y = _tr("Variable")
        elif chart_type == ChartType.PIE.value:
            default_x = default_y = ""
            legend = legend or x_field
        elif chart_type == ChartType.BOX.value:
            if spec.y:
                default_x, default_y = x_field, y_field
            else:
                default_x, default_y = x_field, _tr("Value")
        elif chart_type == ChartType.SCATTER.value:
            default_x, default_y = x_field, y_field
        elif chart_type in {ChartType.HORIZONTAL_BAR.value} or spec.orientation == "h":
            default_x, default_y = aggregated, x_field
        elif chart_type in {ChartType.BAR.value, ChartType.LINE.value, ChartType.AREA.value}:
            default_x, default_y = x_field, aggregated
        else:
            default_x, default_y = x_field, y_field

        return (
            str(spec.x_axis_title or "").strip() or default_x,
            str(spec.y_axis_title or "").strip() or default_y,
            legend,
        )

    @classmethod
    def _apply_axis_titles(
        cls,
        figure: go.Figure,
        spec: ChartSpec,
        labels: Mapping[str, str] | None = None,
    ) -> go.Figure:
        x_title, y_title, legend_title = cls._axis_titles(spec, labels)
        if str(spec.chart_type) != ChartType.PIE.value:
            figure.update_xaxes(title_text=x_title)
            figure.update_yaxes(title_text=y_title)
        if legend_title:
            figure.update_layout(legend_title_text=legend_title)
        return figure

    @staticmethod
    def _legend_value(value: Any) -> str:
        """Return a stable, human-readable category label for a legend."""

        try:
            if pd.isna(value):
                return _tr("Missing")
        except (TypeError, ValueError):
            pass
        if isinstance(value, bool):
            return _tr("Yes") if value else _tr("No")
        if isinstance(value, Real) and not isinstance(value, bool):
            numeric = float(value)
            if numeric.is_integer():
                return str(int(numeric))
        text = str(value).strip()
        return text or _tr("Missing")

    @classmethod
    def _discrete_color_dimension(cls, frame: pd.DataFrame, column: str | None, spec: ChartSpec) -> bool:
        """Decide whether a colour column represents categories or a scale."""

        if not column or column not in frame.columns:
            return False
        mode = str(getattr(spec, "color_mode", "auto") or "auto").casefold()
        if mode == "discrete":
            return True
        if mode == "continuous":
            return False
        chart_type = str(spec.chart_type)
        if chart_type in {
            ChartType.BAR.value,
            ChartType.HORIZONTAL_BAR.value,
            ChartType.BOX.value,
            ChartType.PIE.value,
            ChartType.LINE.value,
            ChartType.AREA.value,
        }:
            return True
        series = frame[column]
        if (
            pd.api.types.is_bool_dtype(series)
            or isinstance(series.dtype, pd.CategoricalDtype)
            or pd.api.types.is_object_dtype(series)
            or pd.api.types.is_string_dtype(series)
        ):
            return True
        normalized_name = str(column).casefold().replace("-", "_").replace(" ", "_")
        semantic_category = any(
            token in normalized_name
            for token in ("group", "cluster", "segment", "class", "category", "status", "band", "bucket")
        ) or normalized_name.endswith("_id")
        unique = int(series.nunique(dropna=True))
        threshold = max(12, min(30, int(spec.top_n or 20)))
        return semantic_category or unique <= threshold

    @classmethod
    def _prepare_color_dimension(
        cls,
        frame: pd.DataFrame,
        column: str | None,
        spec: ChartSpec,
        labels: Mapping[str, str] | None = None,
    ) -> tuple[pd.DataFrame, str | None, dict[str, str], bool]:
        """Return a Plotly-ready colour column and its semantic labels.

        Plotly interprets numeric ``_group_id`` columns as continuous scales.
        For bar/series charts those numbers are category identifiers.  A small
        hidden string column forces a proper discrete legend without changing
        the X/Y values or the dataset returned by the block.
        """

        if not column or column not in frame.columns:
            return frame, column, {}, False
        title = cls._column_label(column, labels)
        discrete = cls._discrete_color_dimension(frame, column, spec)
        if not discrete:
            return frame, column, {column: title}, True
        helper = "__ankieterm_legend_category__"
        counter = 2
        while helper in frame.columns:
            helper = f"__ankieterm_legend_category_{counter}__"
            counter += 1
        prepared = frame.copy()
        prepared[helper] = prepared[column].map(cls._legend_value).astype("string")
        return prepared, helper, {helper: title}, False

    @staticmethod
    def _legend_layout(position: str) -> tuple[dict[str, Any], dict[str, int]]:
        normalized = str(position or "bottom").casefold()
        common: dict[str, Any] = {
            "bgcolor": "rgba(255,255,255,0.92)",
            "bordercolor": "#D8E1EC",
            "borderwidth": 1,
            "itemsizing": "constant",
            "itemclick": "toggle",
            "itemdoubleclick": "toggleothers",
            "traceorder": "normal",
        }
        if normalized == "right":
            return (
                common | {"orientation": "v", "x": 1.02, "xanchor": "left", "y": 1.0, "yanchor": "top"},
                {"l": 62, "r": 190, "t": 72, "b": 58},
            )
        if normalized == "top":
            return (
                common | {"orientation": "h", "x": 0.5, "xanchor": "center", "y": 1.05, "yanchor": "bottom"},
                {"l": 62, "r": 34, "t": 118, "b": 58},
            )
        return (
            common | {"orientation": "h", "x": 0.5, "xanchor": "center", "y": -0.22, "yanchor": "top"},
            {"l": 62, "r": 34, "t": 72, "b": 122},
        )

    @classmethod
    def _apply_semantic_legend(
        cls,
        figure: go.Figure,
        frame: pd.DataFrame,
        spec: ChartSpec,
        labels: Mapping[str, str] | None = None,
    ) -> go.Figure:
        """Make colour meaning explicit in interactive and exported charts."""

        chart_type = str(spec.chart_type)
        effective_color = spec.color
        if not effective_color and chart_type in {
            ChartType.BAR.value,
            ChartType.HORIZONTAL_BAR.value,
            ChartType.PIE.value,
            ChartType.BOX.value,
        }:
            effective_color = spec.x
        if spec.x == "__studio_one_hot_value__" or spec.y == "__studio_one_hot_label__":
            effective_color = "__studio_one_hot_label__"

        _, _, automatic_title = cls._axis_titles(spec, labels)
        legend_title = str(spec.legend_title or "").strip()
        if not legend_title and effective_color == spec.x:
            legend_title = str(spec.x_axis_title or "").strip()
        if not legend_title:
            legend_title = automatic_title or cls._column_label(effective_color, labels)

        mode = str(getattr(spec, "legend_mode", "auto") or "auto").casefold()
        position = str(getattr(spec, "legend_position", "bottom") or "bottom")
        traces = list(figure.data or ())
        discrete = bool(
            effective_color
            and (
                effective_color in {"__studio_one_hot_label__", "__studio_one_hot_value__"}
                or cls._discrete_color_dimension(frame, effective_color, spec)
            )
        )
        is_pie = chart_type == ChartType.PIE.value
        named_trace_count = 0
        for index, trace in enumerate(traces, start=1):
            name = str(getattr(trace, "name", "") or "").strip()
            if name.casefold() in {"", "trace 0", "__value__", "none"}:
                group = str(getattr(trace, "legendgroup", "") or "").strip()
                if group and group.casefold() not in {"trace 0", "__value__", "none"}:
                    name = group
                elif len(traces) == 1:
                    name = legend_title or cls._aggregation_title(spec, labels) or spec.title
                else:
                    name = f"{_tr('Series')} {index}"
                trace.name = name
            if name:
                named_trace_count += 1

        has_discrete_legend = is_pie or (discrete and (len(traces) > 1 or named_trace_count > 1))
        continuous_color = bool(spec.color and not cls._discrete_color_dimension(frame, spec.color, spec))
        if mode == "never":
            show_legend = False
        elif mode == "always":
            show_legend = True
        else:
            show_legend = has_discrete_legend

        legend_layout, margin = cls._legend_layout(position)
        legend_layout["title"] = {"text": legend_title, "font": {"color": "#334155"}}
        figure.update_layout(showlegend=show_legend, legend=legend_layout, margin=margin)
        for trace in traces:
            if is_pie:
                trace.showlegend = show_legend
            elif continuous_color:
                trace.showlegend = bool(mode == "always" and not getattr(trace, "showscale", False))
            else:
                trace.showlegend = show_legend

        # Continuous colours use a colour bar rather than a discrete legend.
        # Its title must be equally explicit.
        show_scale = mode != "never"
        coloraxis = getattr(figure.layout, "coloraxis", None)
        if continuous_color and coloraxis is not None:
            try:
                figure.update_layout(
                    coloraxis={
                        "showscale": show_scale,
                        "colorbar": {
                            "title": {"text": legend_title},
                            "outlinewidth": 0,
                            "thickness": 14,
                        },
                    }
                )
            except Exception:
                pass
        for trace in traces:
            if str(getattr(trace, "type", "")).casefold() in {"heatmap", "contour"}:
                try:
                    trace.update(
                        showscale=show_scale,
                        colorbar={"title": {"text": legend_title or _tr("Value")}, "outlinewidth": 0},
                    )
                except Exception:
                    pass
        return figure

    @staticmethod
    def _column_groups(frame: pd.DataFrame) -> dict[str, list[str]]:
        numeric = [str(c) for c in frame.select_dtypes(include="number").columns]
        datetime = [str(c) for c in frame.select_dtypes(include=["datetime", "datetimetz"]).columns]
        boolean = [str(c) for c in frame.select_dtypes(include="bool").columns]
        categorical: list[str] = []
        text: list[str] = []
        for column in frame.columns:
            name = str(column)
            if name in numeric or name in datetime or name in boolean:
                continue
            unique = int(frame[column].nunique(dropna=True))
            non_null = max(int(frame[column].notna().sum()), 1)
            looks_like_id = name.casefold().endswith(("_id", " id")) or name.casefold() in {"id", "uuid", "guid"}
            if looks_like_id or unique / non_null > 0.8:
                text.append(name)
            elif unique <= 50:
                categorical.append(name)
            else:
                text.append(name)
        return {"numeric": numeric, "datetime": datetime, "boolean": boolean, "categorical": categorical, "text": text}

    def recommend(
        self,
        frame: pd.DataFrame,
        *,
        max_charts: int = 6,
        column_labels: Mapping[str, str] | None = None,
    ) -> list[ChartSpec]:
        groups = self._column_groups(frame)
        specs: list[ChartSpec] = []

        # Survey one-hot fields provide a useful ranked summary.
        one_hot = [
            column
            for column in groups["numeric"]
            if "__" in column and set(frame[column].dropna().unique()).issubset({0, 1})
        ]
        if one_hot:
            melted_name = one_hot[0].split("__", 1)[0]
            specs.append(
                ChartSpec(
                    title=f"Najczęściej wybierane odpowiedzi — {melted_name}",
                    chart_type=ChartType.HORIZONTAL_BAR,
                    x="__studio_one_hot_value__",
                    y="__studio_one_hot_label__",
                    aggregation="sum",
                    orientation="h",
                    top_n=min(20, len(one_hot)),
                    legend_title=_tr("Answer"),
                    legend_position="bottom",
                    explanation="Ranking odpowiedzi wielokrotnego wyboru.",
                )
            )

        for column in groups["categorical"][:2]:
            specs.append(
                ChartSpec(
                    title=f"{_tr('Distribution')}: {self._column_label(column, column_labels)}",
                    chart_type=ChartType.BAR,
                    x=column,
                    aggregation="count",
                    legend_title=self._column_label(column, column_labels),
                    legend_position="bottom",
                    explanation="Porównanie liczebności najczęstszych kategorii.",
                )
            )
        for column in groups["numeric"][:2]:
            if column in one_hot:
                continue
            specs.append(
                ChartSpec(
                    title=f"{_tr('Value distribution')}: {self._column_label(column, column_labels)}",
                    chart_type=ChartType.HISTOGRAM,
                    x=column,
                    aggregation="none",
                    explanation="Histogram pokazujący kształt rozkładu i wartości odstające.",
                )
            )
        if groups["categorical"] and groups["numeric"]:
            specs.append(
                ChartSpec(
                    title=(
                        f"{_tr('Mean')} {self._column_label(groups['numeric'][0], column_labels)} "
                        f"{_tr('by')} {self._column_label(groups['categorical'][0], column_labels)}"
                    ),
                    chart_type=ChartType.BAR,
                    x=groups["categorical"][0],
                    y=groups["numeric"][0],
                    aggregation="mean",
                    legend_title=self._column_label(groups["categorical"][0], column_labels),
                    legend_position="bottom",
                    explanation="Porównanie średniej wartości między kategoriami.",
                )
            )
        if len(groups["numeric"]) >= 2:
            specs.append(
                ChartSpec(
                    title=(
                        f"{_tr('Relationship')}: {self._column_label(groups['numeric'][0], column_labels)} "
                        f"— {self._column_label(groups['numeric'][1], column_labels)}"
                    ),
                    chart_type=ChartType.SCATTER,
                    x=groups["numeric"][0],
                    y=groups["numeric"][1],
                    aggregation="none",
                    explanation="Wykres punktowy do oceny zależności między zmiennymi liczbowymi.",
                )
            )
        if groups["datetime"]:
            y = groups["numeric"][0] if groups["numeric"] else None
            specs.append(
                ChartSpec(
                    title=f"{_tr('Trend over time')}: {self._column_label(groups['datetime'][0], column_labels)}",
                    chart_type=ChartType.LINE,
                    x=groups["datetime"][0],
                    y=y,
                    aggregation="mean" if y else "count",
                    explanation="Trend odpowiedzi lub średniej wartości w czasie.",
                )
            )
        if len(groups["numeric"]) >= 3:
            specs.append(
                ChartSpec(
                    title="Korelacje zmiennych liczbowych",
                    chart_type=ChartType.HEATMAP,
                    aggregation="none",
                    explanation="Macierz korelacji pomaga znaleźć współzmienność cech.",
                )
            )
        return specs[: max(1, int(max_charts))]

    @staticmethod
    def _validate_columns(frame: pd.DataFrame, spec: ChartSpec) -> None:
        synthetic = {"__studio_one_hot_value__", "__studio_one_hot_label__"}
        for name in (spec.x, spec.y, spec.color):
            if name and name not in frame.columns and name not in synthetic:
                raise ChartError(f"Kolumna „{name}” nie istnieje w zbiorze danych.")

    @staticmethod
    def _aggregate(frame: pd.DataFrame, spec: ChartSpec) -> pd.DataFrame:
        group_columns = [name for name in (spec.x, spec.color) if name]
        if not group_columns:
            return frame
        if spec.aggregation == "count" or not spec.y:
            return frame.groupby(group_columns, dropna=False).size().reset_index(name="__value__")
        if spec.aggregation == "none":
            return frame
        method = spec.aggregation
        grouped = frame.groupby(group_columns, dropna=False)[spec.y]
        if method == "sum":
            values = grouped.sum(min_count=1)
        elif method == "mean":
            values = grouped.mean()
        elif method == "median":
            values = grouped.median()
        elif method == "min":
            values = grouped.min()
        elif method == "max":
            values = grouped.max()
        else:
            values = grouped.count()
        return values.reset_index(name="__value__")

    def build(
        self,
        frame: pd.DataFrame,
        spec: ChartSpec | dict[str, Any],
        *,
        column_labels: Mapping[str, str] | None = None,
    ) -> go.Figure:
        normalized = spec if isinstance(spec, ChartSpec) else ChartSpec.model_validate(spec)
        try:
            figure = self._build_figure(frame, normalized, column_labels=column_labels)
            figure = self._apply_semantic_legend(figure, frame, normalized, column_labels)
        except Exception as exc:
            emit(
                "chart.build.failed",
                message=f"Chart build failed: {exc}",
                level="ERROR",
                source="survey_studio.charts",
                object_type="chart",
                object_id=normalized.chart_id,
                tag="chart-build",
                payload={
                    "chart_type": str(normalized.chart_type),
                    "x": normalized.x,
                    "y": normalized.y,
                    "color": normalized.color,
                    "input_rows": int(len(frame)),
                    "input_columns": int(len(frame.columns)),
                    "error_type": exc.__class__.__name__,
                },
            )
            raise
        set_object_status(
            object_type="chart",
            object_id=normalized.chart_id,
            level="SUCCESS",
            message="Chart is ready.",
            source="survey_studio.charts",
            tag="chart-build",
            extra={
                "chart_type": str(normalized.chart_type),
                "x": normalized.x,
                "y": normalized.y,
                "color": normalized.color,
                "input_rows": int(len(frame)),
            },
        )
        return figure

    def _build_figure(
        self,
        frame: pd.DataFrame,
        spec: ChartSpec | dict[str, Any],
        *,
        column_labels: Mapping[str, str] | None = None,
    ) -> go.Figure:
        spec = spec if isinstance(spec, ChartSpec) else ChartSpec.model_validate(spec)
        self._validate_columns(frame, spec)
        chart_type = str(spec.chart_type)

        # Synthetic aggregation of one-hot survey options.
        if spec.x == "__studio_one_hot_value__" or spec.y == "__studio_one_hot_label__":
            prefix = spec.title.split("—", 1)[-1].strip() if "—" in spec.title else ""
            columns = [c for c in frame.columns if "__" in str(c) and (not prefix or str(c).startswith(prefix + "__"))]
            values = (
                pd.to_numeric(frame[columns].stack(), errors="coerce")
                .groupby(level=1)
                .sum()
                .sort_values(ascending=False)
                .head(spec.top_n)
            )
            chart_frame = pd.DataFrame(
                {
                    "__studio_one_hot_label__": [
                        str(name).split("__", 1)[-1].replace("_", " ") for name in values.index
                    ],
                    "__studio_one_hot_value__": values.values,
                }
            )
            figure = px.bar(
                chart_frame,
                x="__studio_one_hot_value__",
                y="__studio_one_hot_label__",
                color="__studio_one_hot_label__",
                color_discrete_sequence=REPORT_PALETTE,
                orientation="h",
                title=spec.title,
                labels={"__studio_one_hot_value__": "Liczba wskazań", "__studio_one_hot_label__": "Odpowiedź"},
            )
            figure.update_layout(yaxis={"categoryorder": "total ascending"})
            return self._apply_axis_titles(self._style_figure(figure), spec, column_labels)

        if chart_type == ChartType.HISTOGRAM.value:
            chart_frame, color_arg, color_labels, _continuous = self._prepare_color_dimension(
                frame, spec.color, spec, column_labels
            )
            return self._apply_axis_titles(
                self._style_figure(
                    px.histogram(
                        chart_frame,
                        x=spec.x,
                        color=color_arg,
                        title=spec.title,
                        labels=color_labels,
                        color_discrete_sequence=REPORT_PALETTE,
                    )
                ),
                spec,
                column_labels,
            )
        if chart_type == ChartType.BOX.value:
            color_source = spec.color or spec.x
            chart_frame, color_arg, color_labels, _continuous = self._prepare_color_dimension(
                frame, color_source, spec, column_labels
            )
            return self._apply_axis_titles(
                self._style_figure(
                    px.box(
                        chart_frame,
                        x=spec.x,
                        y=spec.y,
                        color=color_arg,
                        title=spec.title,
                        points="outliers",
                        labels=color_labels,
                        color_discrete_sequence=REPORT_PALETTE,
                    )
                ),
                spec,
                column_labels,
            )
        if chart_type == ChartType.SCATTER.value:
            chart_frame, color_arg, color_labels, _continuous = self._prepare_color_dimension(
                frame, spec.color, spec, column_labels
            )
            return self._apply_axis_titles(
                self._style_figure(
                    px.scatter(
                        chart_frame,
                        x=spec.x,
                        y=spec.y,
                        color=color_arg,
                        title=spec.title,
                        labels=color_labels,
                        color_discrete_sequence=REPORT_PALETTE,
                    )
                ),
                spec,
                column_labels,
            )
        if chart_type == ChartType.HEATMAP.value:
            numeric = frame.select_dtypes(include="number")
            if numeric.empty:
                raise ChartError("Macierz korelacji wymaga co najmniej jednej kolumny liczbowej.")
            correlation = numeric.corr(numeric_only=True)
            return self._apply_axis_titles(
                self._style_figure(
                    px.imshow(
                        correlation,
                        text_auto=".2f",
                        aspect="auto",
                        title=spec.title,
                        color_continuous_scale="RdBu_r",
                        zmin=-1,
                        zmax=1,
                    )
                ),
                spec,
                column_labels,
            )
        if chart_type == ChartType.PIE.value:
            chart_frame = self._aggregate(frame, spec).head(spec.top_n)
            value_column = "__value__" if "__value__" in chart_frame else spec.y
            color_source = spec.color or spec.x
            chart_frame, color_arg, color_labels, _continuous = self._prepare_color_dimension(
                chart_frame, color_source, spec, column_labels
            )
            return self._apply_axis_titles(
                self._style_figure(
                    px.pie(
                        chart_frame,
                        names=spec.x,
                        values=value_column,
                        color=color_arg,
                        title=spec.title,
                        labels=color_labels,
                        color_discrete_sequence=REPORT_PALETTE,
                    )
                ),
                spec,
                column_labels,
            )

        chart_frame = self._aggregate(frame, spec)
        value_column = "__value__" if "__value__" in chart_frame.columns else spec.y
        if spec.x and "__value__" in chart_frame.columns and not spec.color:
            chart_frame = chart_frame.sort_values("__value__", ascending=False).head(spec.top_n)

        if chart_type in {ChartType.BAR.value, ChartType.HORIZONTAL_BAR.value}:
            horizontal = chart_type == ChartType.HORIZONTAL_BAR.value or spec.orientation == "h"
            x = value_column if horizontal else spec.x
            y = spec.x if horizontal else value_column
            color_source = spec.color or spec.x
            chart_frame, color_arg, color_labels, _continuous = self._prepare_color_dimension(
                chart_frame, color_source, spec, column_labels
            )
            figure = px.bar(
                chart_frame,
                x=x,
                y=y,
                color=color_arg,
                orientation="h" if horizontal else "v",
                title=spec.title,
                labels=color_labels,
                color_discrete_sequence=REPORT_PALETTE,
            )
            if horizontal:
                figure.update_layout(yaxis={"categoryorder": "total ascending"})
            return self._apply_axis_titles(self._style_figure(figure), spec, column_labels)
        if chart_type == ChartType.LINE.value:
            chart_frame = chart_frame.sort_values(spec.x) if spec.x else chart_frame
            chart_frame, color_arg, color_labels, _continuous = self._prepare_color_dimension(
                chart_frame, spec.color, spec, column_labels
            )
            return self._apply_axis_titles(
                self._style_figure(
                    px.line(
                        chart_frame,
                        x=spec.x,
                        y=value_column,
                        color=color_arg,
                        markers=True,
                        title=spec.title,
                        labels=color_labels,
                        color_discrete_sequence=REPORT_PALETTE,
                    )
                ),
                spec,
                column_labels,
            )
        if chart_type == ChartType.AREA.value:
            chart_frame = chart_frame.sort_values(spec.x) if spec.x else chart_frame
            chart_frame, color_arg, color_labels, _continuous = self._prepare_color_dimension(
                chart_frame, spec.color, spec, column_labels
            )
            return self._apply_axis_titles(
                self._style_figure(
                    px.area(
                        chart_frame,
                        x=spec.x,
                        y=value_column,
                        color=color_arg,
                        title=spec.title,
                        labels=color_labels,
                        color_discrete_sequence=REPORT_PALETTE,
                    )
                ),
                spec,
                column_labels,
            )
        raise ChartError(f"Nieobsługiwany typ wykresu: {chart_type}")

    def save_spec(self, spec: ChartSpec, *, dataset_id: str) -> Path:
        with operation(
            "chart.save",
            object_type="chart",
            object_id=spec.chart_id,
            source="survey_studio.charts",
            started_message="Saving chart definition.",
            success_message="Chart definition saved.",
            failure_message="Chart definition could not be saved",
            tag="chart-save",
            metadata={
                "dataset_id": dataset_id,
                "chart_type": str(spec.chart_type),
                "x": spec.x,
                "y": spec.y,
                "color": spec.color,
            },
        ) as span:
            if not self.paths:
                raise RuntimeError("Aby zapisać wykres, podaj analysis_dir przy tworzeniu ChartService.")
            payload = spec.model_dump(mode="json") | {"dataset_id": dataset_id, "updated_at": utc_now()}
            path = self.paths.charts / f"chart_{safe_id(spec.chart_id)}.json"
            self.store.write(path, payload)
            span.add(path_name=path.name)
            return path

    def list_specs(self, dataset_id: str | None = None) -> list[ChartSpec]:
        if not self.paths:
            return []
        specs: list[ChartSpec] = []
        for path in sorted(self.paths.charts.glob("chart_*.json")):
            payload = self.store.read(path, None)
            if not isinstance(payload, dict) or (dataset_id and payload.get("dataset_id") != dataset_id):
                continue
            try:
                specs.append(ChartSpec.model_validate(payload))
            except Exception:
                continue
        return specs
