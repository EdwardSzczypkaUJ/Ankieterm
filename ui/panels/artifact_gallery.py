from __future__ import annotations

"""User-facing result gallery shared by project Run and Results views.

A report or chart is not useful when it only exists as a row in a technical
artifact table.  This module turns persisted runtime artifacts into visible,
downloadable project results without introducing another project state model.
"""

from collections import OrderedDict
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from ankieterm_blocks.models import Artifact, ProjectExecution, ProjectGraph
from ankieterm_blocks.runtime import ArtifactCodec, ArtifactValue
from ankieterm_blocks.storage import ArtifactRepository, ProjectRepository
from core.i18n import _tr
from ui.grouping_quality import render_grouping_quality
from ui.report_pdf_controls import render_report_pdf_controls
from ui.report_formats import resolve_report_format_path


_REPORT_TYPES = {"report", "html", "report_html"}
_CHART_TYPES = {"chart", "chart_artifact"}
_ASSESSMENT_TYPES = {"assessment", "assessment_result", "preliminary_assessment"}
_DATASET_TYPES = {
    "dataset",
    "grouped_dataset",
    "grouping_result",
    "matching_result",
    "responses",
    "response_statuses",
}
_FORM_TYPES = {"form_schema", "validated_form_definition", "form_publication"}


def _chart_figure_payloads(payload: Mapping[str, Any]) -> list[str | Mapping[str, Any]]:
    """Return persisted Plotly figures in their original order.

    Chart artifacts are saved as self-contained HTML for portability, but the
    runtime also stores one or more ``figure_json`` payloads.  Rendering those
    figures natively in Streamlit avoids the nested iframe + nested scrollbar
    layout that made dashboards almost unreadable in the Results gallery.
    """

    values = payload.get("figures_json")
    if isinstance(values, list):
        output = [item for item in values if isinstance(item, (str, Mapping))]
        if output:
            return output
    single = payload.get("figure_json")
    return [single] if isinstance(single, (str, Mapping)) else []


def _chart_titles(payload: Mapping[str, Any], count: int) -> list[str]:
    specs = [item for item in list(payload.get("specs") or []) if isinstance(item, Mapping)]
    titles: list[str] = []
    for index in range(count):
        raw = specs[index] if index < len(specs) else {}
        title = str(raw.get("title") or "").strip()
        titles.append(title or _tr("Chart {number}", number=index + 1))
    return titles


def _render_chart_mapping(
    *,
    artifact: Artifact,
    payload: Mapping[str, Any],
    key_prefix: str,
) -> bool:
    """Render a chart artifact as full-width native Plotly figures.

    Returns ``True`` when native figures were available.  Older artifacts that
    only contain HTML fall back to the regular HTML renderer.
    """

    raw_figures = _chart_figure_payloads(payload)
    if not raw_figures:
        return False
    try:
        import plotly.graph_objects as go
        import plotly.io as pio
    except Exception:
        return False

    figures: list[Any] = []
    for raw in raw_figures:
        try:
            figure = pio.from_json(raw) if isinstance(raw, str) else go.Figure(dict(raw))
        except Exception:
            continue
        figures.append(figure)
    if not figures:
        return False

    dashboard_title = str(payload.get("dashboard_title") or artifact.name or _tr("Chart dashboard")).strip()
    titles = _chart_titles(payload, len(figures))
    chart_height = max(360, min(900, int(payload.get("chart_height") or artifact.metadata.get("chart_height") or 520)))
    recommendation_count = int(payload.get("auto_recommendation_count") or 0)

    st.markdown(f"#### 📊 {dashboard_title}")
    summary = _tr("{count} visualizations", count=len(figures))
    if recommendation_count:
        summary += " · " + _tr("{count} selected automatically", count=recommendation_count)
    st.caption(summary)

    modes = ["single", "vertical"]
    mode_labels = {
        "single": _tr("One chart at a time"),
        "vertical": _tr("All charts vertically"),
    }
    mode = st.radio(
        _tr("Chart display"),
        modes,
        index=0,
        format_func=lambda value: mode_labels[value],
        horizontal=True,
        key=f"{key_prefix}::chart-display-mode::{artifact.artifact_id}",
    )

    def render_one(index: int) -> None:
        figure = figures[index]
        # Plotly figures persisted before 3.3.33 often used ``height:100%``.
        # Give every chart a real viewport and enough lower margin for a legend.
        existing_margin = dict(figure.layout.margin.to_plotly_json()) if figure.layout.margin else {}
        figure.update_layout(
            autosize=True,
            height=chart_height,
            margin={
                "l": max(45, int(existing_margin.get("l") or 0)),
                "r": max(25, int(existing_margin.get("r") or 0)),
                "t": max(70, int(existing_margin.get("t") or 0)),
                "b": max(105, int(existing_margin.get("b") or 0)),
            },
            uirevision=f"{artifact.artifact_id}:{index}",
        )
        st.markdown(f"##### {index + 1}. {titles[index]}")
        st.plotly_chart(
            figure,
            width='stretch',
            config={
                "responsive": True,
                "displaylogo": False,
                "scrollZoom": False,
                "modeBarButtonsToRemove": ["lasso2d", "select2d"],
            },
            key=f"{key_prefix}::native-chart::{artifact.artifact_id}::{index}",
        )

    if mode == "single":
        selected_title = st.selectbox(
            _tr("Visualization"),
            titles,
            key=f"{key_prefix}::chart-picker::{artifact.artifact_id}",
        )
        render_one(titles.index(selected_title))
    else:
        for index in range(len(figures)):
            render_one(index)
            if index + 1 < len(figures):
                st.divider()

    with st.expander(_tr("Portable HTML dashboard and technical details"), expanded=False):
        st.caption(
            _tr(
                "The downloadable HTML contains the same charts. The native view above is used inside Ankieterm "
                "because it adapts to the available width without nested scrollbars."
            )
        )
        st.json(
            {
                "artifact_id": artifact.artifact_id,
                "output_port": artifact.output_port,
                "artifact_version": artifact.artifact_version,
                "fingerprint": artifact.fingerprint,
                "chart_count": len(figures),
                "dashboard_columns_in_html": payload.get("dashboard_columns"),
                "visual_style": payload.get("visual_style"),
            },
            expanded=False,
        )
    return True


def _safe_columns(frame: pd.DataFrame) -> pd.DataFrame:
    """Return a display-only copy with unique string column names.

    PyArrow rejects duplicate column names.  Runtime data is left untouched;
    only the preview receives deterministic ``__2``/``__3`` suffixes.
    """

    names: list[str] = []
    counts: dict[str, int] = {}
    for raw in frame.columns:
        base = str(raw)
        counts[base] = counts.get(base, 0) + 1
        names.append(base if counts[base] == 1 else f"{base}__{counts[base]}")
    if names == [str(item) for item in frame.columns]:
        return frame
    output = frame.copy()
    output.columns = names
    return output


def _latest_per_output(artifacts: Iterable[Artifact]) -> list[Artifact]:
    latest: dict[tuple[str, str, str], Artifact] = {}
    for artifact in artifacts:
        key = (artifact.instance_id, artifact.output_port, artifact.artifact_type)
        current = latest.get(key)
        if current is None or (
            artifact.artifact_version,
            artifact.created_at,
            artifact.artifact_id,
        ) > (
            current.artifact_version,
            current.created_at,
            current.artifact_id,
        ):
            latest[key] = artifact
    return sorted(
        latest.values(),
        key=lambda item: (item.created_at, item.artifact_version, item.artifact_id),
        reverse=True,
    )


def _category(artifact: Artifact) -> str:
    kind = str(artifact.artifact_type or "").casefold()
    if kind in _REPORT_TYPES or artifact.mime_type == "text/html" and "report" in kind:
        return "reports"
    if kind in _CHART_TYPES:
        return "charts"
    if kind in _ASSESSMENT_TYPES:
        return "assessments"
    if kind in _DATASET_TYPES:
        return "data"
    if kind in _FORM_TYPES:
        return "forms"
    return "other"


def _artifact_title(project: ProjectGraph, artifact: Artifact) -> str:
    instance = project.instances.get(artifact.instance_id)
    return str(artifact.name or (instance.name if instance else "") or artifact.artifact_id)


def _artifact_expander_label(project: ProjectGraph, artifact: Artifact) -> str:
    title = _artifact_title(project, artifact)
    if _category(artifact) == "charts":
        count = int(artifact.metadata.get("chart_count") or 1)
        return _tr(
            "📊 {title} · {count} visualizations",
            title=title,
            count=count,
        )
    return _tr(
        "{title} · {artifact_type} · v{version}",
        title=title,
        artifact_type=artifact.artifact_type,
        version=artifact.artifact_version,
    )


def _resolve_html_path(
    project_repository: ProjectRepository,
    artifact: Artifact,
    payload: Mapping[str, Any],
) -> Path | None:
    candidates: list[Path] = []
    for value in (
        payload.get("html_path"),
        payload.get("path"),
        artifact.metadata.get("source_path"),
    ):
        if not value:
            continue
        candidate = Path(str(value))
        if not candidate.is_absolute():
            candidate = project_repository.project_dir(artifact.project_id) / candidate
        candidates.append(candidate)
    artifact_path = Path(artifact.path)
    if not artifact_path.is_absolute():
        artifact_path = project_repository.project_dir(artifact.project_id) / artifact_path
    if artifact_path.suffix.casefold() == ".html":
        candidates.append(artifact_path)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _download_payload(
    *,
    artifact: Artifact,
    project_repository: ProjectRepository,
    key: str,
) -> None:
    path = Path(artifact.path)
    if not path.is_absolute():
        path = project_repository.project_dir(artifact.project_id) / path
    if path.is_file():
        try:
            payload = path.read_bytes()
        except OSError as exc:
            st.warning(
                _tr(
                    "The artifact file is temporarily locked or inaccessible: {error}",
                    error=exc,
                )
            )
            return
        st.download_button(
            _tr("Download artifact"),
            payload,
            file_name=path.name,
            mime=artifact.mime_type,
            key=key,
            width='stretch',
        )


def _render_assessment(frame: pd.DataFrame) -> None:
    preview = _safe_columns(frame)
    if preview.empty:
        st.info(_tr("The assessment artifact contains no rows."))
        return
    row = preview.iloc[-1]
    metric_columns = [
        ("preliminary_score", _tr("Preliminary score")),
        ("preliminary_grade", _tr("Preliminary grade")),
        ("preliminary_level", _tr("Preliminary level")),
        ("evidence_coverage", _tr("Evidence coverage")),
        ("confidence", _tr("Confidence")),
    ]
    visible = [(column, label) for column, label in metric_columns if column in preview.columns]
    if visible:
        columns = st.columns(len(visible))
        for target, (column, label) in zip(columns, visible):
            value = row.get(column)
            if column in {"evidence_coverage", "confidence"}:
                try:
                    value = f"{float(value):.0%}"
                except Exception:
                    pass
            target.metric(label, value if value not in (None, "") else "—")
    if "preliminary_feedback" in preview.columns and str(row.get("preliminary_feedback") or "").strip():
        st.info(str(row.get("preliminary_feedback")))
    review_required = bool(
        row.get("requires_human_review")
        if "requires_human_review" in preview.columns
        else row.get("review_required")
    )
    if review_required:
        st.warning(
            _tr(
                "This is a preliminary automated assessment. A human reviewer must confirm the final evaluation."
            )
        )
    st.dataframe(preview.head(100), width='stretch', hide_index=True)


def _render_assessment_mapping(payload: Mapping[str, Any]) -> None:
    assessments = [item for item in list(payload.get("assessments") or []) if isinstance(item, Mapping)]
    latest = payload.get("latest") if isinstance(payload.get("latest"), Mapping) else None
    selected = dict(latest or (assessments[-1] if assessments else {}))
    if not selected:
        st.json(dict(payload), expanded=False)
        return
    metrics = [
        ("preliminary_score", _tr("Preliminary score")),
        ("preliminary_grade", _tr("Preliminary grade")),
        ("preliminary_level", _tr("Preliminary level")),
        ("evidence_coverage", _tr("Evidence coverage")),
        ("confidence", _tr("Confidence")),
    ]
    visible = [(key, label) for key, label in metrics if selected.get(key) not in (None, "")]
    if visible:
        columns = st.columns(len(visible))
        for target, (key, label) in zip(columns, visible):
            value = selected.get(key)
            if key in {"evidence_coverage", "confidence"}:
                try:
                    value = f"{float(value):.0%}"
                except Exception:
                    pass
            target.metric(label, value)
    feedback = str(selected.get("preliminary_feedback") or selected.get("feedback") or "").strip()
    if feedback:
        st.info(feedback)
    if bool(
        selected.get("requires_human_review")
        or selected.get("review_required")
        or payload.get("human_review_required")
    ):
        st.warning(
            _tr(
                "This is a preliminary automated assessment. A human reviewer must confirm the final evaluation."
            )
        )
    with st.expander(_tr("Assessment details"), expanded=False):
        st.json(dict(payload), expanded=False)


def render_artifact_preview(
    *,
    project: ProjectGraph,
    artifact: Artifact,
    codec: ArtifactCodec,
    project_repository: ProjectRepository,
    key_prefix: str,
) -> None:
    """Render one persisted artifact using its real runtime payload."""

    category = _category(artifact)
    if category == "charts":
        chart_count = int(artifact.metadata.get("chart_count") or 1)
        st.caption(
            _tr(
                "Chart dashboard · {count} visualizations · artifact version {version}",
                count=chart_count,
                version=artifact.artifact_version,
            )
        )
    else:
        st.caption(
            _tr("{port} · {artifact_type} · v{version} · {records} records · {fingerprint}").format(
                port=f"`{artifact.output_port}`",
                artifact_type=artifact.artifact_type,
                version=artifact.artifact_version,
                records=artifact.record_count if artifact.record_count is not None else "—",
                fingerprint=f"`{artifact.fingerprint[:12]}`",
            )
        )
    data: Any = None
    try:
        value: ArtifactValue = codec.load(artifact)
        data = value.data
        render_grouping_quality(
            data,
            value.metadata,
            artifact.metadata,
            title=True,
        )
        if isinstance(data, pd.DataFrame):
            if _category(artifact) == "assessments":
                _render_assessment(data)
            else:
                frame = _safe_columns(data)
                st.caption(
                    _tr("Preview: {rows} rows × {columns} columns", rows=len(frame), columns=len(frame.columns))
                )
                st.dataframe(frame.head(200), width='stretch', hide_index=True)
        elif isinstance(data, Mapping):
            if category == "assessments":
                _render_assessment_mapping(data)
                _download_payload(
                    artifact=artifact,
                    project_repository=project_repository,
                    key=f"{key_prefix}::payload::{artifact.artifact_id}",
                )
                return
            if category == "charts" and _render_chart_mapping(
                artifact=artifact,
                payload=data,
                key_prefix=key_prefix,
            ):
                html = data.get("html")
                if isinstance(html, str) and html.strip():
                    st.download_button(
                        _tr("Download HTML dashboard"),
                        html.encode("utf-8"),
                        file_name=f"{artifact.artifact_id}.html",
                        mime="text/html",
                        key=f"{key_prefix}::html-native-chart::{artifact.artifact_id}",
                        width='stretch',
                    )
                else:
                    _download_payload(
                        artifact=artifact,
                        project_repository=project_repository,
                        key=f"{key_prefix}::payload::{artifact.artifact_id}",
                    )
                return
            html = data.get("html")
            html_path = _resolve_html_path(project_repository, artifact, data)
            if isinstance(html, str) and html.strip():
                st.components.v1.html(
                    html,
                    height=760 if category == "reports" else 900,
                    scrolling=True,
                )
                st.download_button(
                    _tr("Download HTML"),
                    html.encode("utf-8"),
                    file_name=f"{artifact.artifact_id}.html",
                    mime="text/html",
                    key=f"{key_prefix}::html-inline::{artifact.artifact_id}",
                    width='stretch',
                )
            elif html_path is not None:
                html_bytes = html_path.read_bytes()
                st.components.v1.html(
                    html_bytes.decode("utf-8", errors="replace"),
                    height=900,
                    scrolling=True,
                )
                st.download_button(
                    _tr("Download HTML"),
                    html_bytes,
                    file_name=html_path.name,
                    mime="text/html",
                    key=f"{key_prefix}::html-file::{artifact.artifact_id}",
                    width='stretch',
                )
            elif artifact.artifact_type == "form_publication":
                schema = data.get("schema") if isinstance(data.get("schema"), Mapping) else {}
                st.success(
                    _tr(
                        "Published form: {title}. Open Published forms and responses in the project menu to fill it.",
                        title=str(schema.get("name") or artifact.name or artifact.artifact_id),
                    )
                )
                st.json({key: item for key, item in data.items() if key != "html"}, expanded=False)
            else:
                st.json(dict(data), expanded=False)
            if category == "reports":
                pdf_path = resolve_report_format_path(
                    data,
                    artifact.metadata,
                    project_dir=project_repository.project_dir(artifact.project_id),
                    format_name="pdf",
                )
                if pdf_path is not None:
                    st.download_button(
                        _tr("Download PDF"),
                        pdf_path.read_bytes(),
                        file_name=pdf_path.name,
                        mime="application/pdf",
                        key=f"{key_prefix}::pdf::{artifact.artifact_id}",
                        width="stretch",
                    )
        elif isinstance(data, str):
            if artifact.mime_type == "text/html":
                st.components.v1.html(
                    data,
                    height=900,
                    scrolling=True,
                )
                st.download_button(
                    _tr("Download HTML"),
                    data.encode("utf-8"),
                    file_name=f"{artifact.artifact_id}.html",
                    mime="text/html",
                    key=f"{key_prefix}::text-html::{artifact.artifact_id}",
                    width='stretch',
                )
            else:
                st.text(data[:12000])
        else:
            st.write(data)
    except Exception as exc:
        st.warning(f"{_tr('Preview unavailable')}: {exc}")

    if category == "reports":
        render_report_pdf_controls(
            payload=(
                data
                if isinstance(data, Mapping)
                else {"html": data}
                if isinstance(data, str)
                else {}
            ),
            metadata=artifact.metadata,
            project_dir=project_repository.project_dir(
                artifact.project_id
            ),
            artifact_path=artifact.path,
            key_prefix=(
                f"{key_prefix}::report-pdf::{artifact.artifact_id}"
            ),
        )

    _download_payload(
        artifact=artifact,
        project_repository=project_repository,
        key=f"{key_prefix}::payload::{artifact.artifact_id}",
    )


def render_project_result_gallery(
    *,
    project: ProjectGraph,
    artifact_repository: ArtifactRepository,
    project_repository: ProjectRepository,
    codec: ArtifactCodec | None = None,
    execution: ProjectExecution | None = None,
    key_prefix: str,
    title: str | None = None,
    latest_only: bool = True,
) -> None:
    """Show actual reports, charts and datasets instead of a metadata-only table."""

    all_artifacts = artifact_repository.list(project.project_id)
    if latest_only:
        artifacts = _latest_per_output(all_artifacts)
    else:
        artifacts = sorted(all_artifacts, key=lambda item: item.created_at, reverse=True)

    # Put the current execution's final outputs first while retaining supporting
    # chart/assessment artifacts that make the result understandable.
    if execution and execution.final_artifact_ids:
        priority = {artifact_id: index for index, artifact_id in enumerate(execution.final_artifact_ids)}
        artifacts.sort(
            key=lambda item: (
                0 if item.artifact_id in priority else 1,
                priority.get(item.artifact_id, 10_000),
                -item.artifact_version,
            )
        )

    st.markdown(f"### 📦 {title or _tr('Project results gallery')}")
    if not artifacts:
        st.info(_tr("No artifacts yet. Run the project or a selected flow to create visible results."))
        return

    grouped: OrderedDict[str, list[Artifact]] = OrderedDict(
        (key, [])
        for key in ("reports", "charts", "assessments", "data", "forms", "other")
    )
    for artifact in artifacts:
        grouped[_category(artifact)].append(artifact)
    grouped = OrderedDict((key, items) for key, items in grouped.items() if items)

    report_count = len(grouped.get("reports", []))
    chart_count = len(grouped.get("charts", []))
    data_count = len(grouped.get("data", []))
    assessment_count = len(grouped.get("assessments", []))
    summary_cols = st.columns(4)
    summary_cols[0].metric(_tr("Reports"), report_count)
    summary_cols[1].metric(_tr("Charts"), chart_count)
    summary_cols[2].metric(_tr("Datasets"), data_count)
    summary_cols[3].metric(_tr("Assessments"), assessment_count)

    labels = {
        "reports": f"📄 {_tr('Reports')} ({report_count})",
        "charts": f"📊 {_tr('Charts')} ({chart_count})",
        "assessments": f"🧭 {_tr('Preliminary assessments')} ({assessment_count})",
        "data": f"🗃️ {_tr('Data')} ({data_count})",
        "forms": f"📝 {_tr('Forms')} ({len(grouped.get('forms', []))})",
        "other": f"📎 {_tr('Other artifacts')} ({len(grouped.get('other', []))})",
    }
    tabs = st.tabs([labels[key] for key in grouped])
    active_codec = codec or ArtifactCodec(artifact_repository)
    for tab, (category, items) in zip(tabs, grouped.items()):
        with tab:
            for index, artifact in enumerate(items):
                with st.expander(
                    _artifact_expander_label(project, artifact),
                    expanded=index == 0 and category in {"reports", "charts", "assessments"},
                ):
                    render_artifact_preview(
                        project=project,
                        artifact=artifact,
                        codec=active_codec,
                        project_repository=project_repository,
                        key_prefix=f"{key_prefix}::{category}::{index}",
                    )


__all__ = ["render_artifact_preview", "render_project_result_gallery"]
