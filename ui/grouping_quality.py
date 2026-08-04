"""Shared Streamlit renderer for the canonical grouping-quality contract."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from ankieterm_blocks.grouping_quality import (
    extract_grouping_quality,
    grouping_metric_rows,
)
from core.i18n import _tr


def _direction_label(value: str) -> str:
    return {
        "higher_is_better": _tr("Higher is better"),
        "lower_is_better": _tr("Lower is better"),
    }.get(str(value), str(value))


def render_grouping_quality(
    *payloads: Any,
    title: bool = True,
) -> bool:
    """Render grouping metrics found in payload/metadata; return whether found."""

    contract = extract_grouping_quality(*payloads)
    if contract is None:
        return False

    if title:
        st.markdown(f"##### {_tr('Clustering quality')}")
    summary = st.columns(4)
    summary[0].metric(_tr("Evaluation status"), str(contract.get("evaluation_status") or "UNAVAILABLE"))
    summary[1].metric(_tr("Detected groups"), int(contract.get("cluster_count") or 0))
    summary[2].metric(_tr("Noise records"), int(contract.get("noise_count") or 0))
    summary[3].metric(_tr("Evaluated records"), int(contract.get("evaluated_records") or 0))

    rows = []
    for row in grouping_metric_rows(contract):
        value = row.get("value")
        rows.append(
            {
                _tr("Metric"): row.get("label"),
                _tr("Status"): row.get("status"),
                _tr("Value"): f"{float(value):.6g}" if value is not None else "—",
                _tr("Interpretation direction"): _direction_label(str(row.get("direction") or "")),
                _tr("Unavailability reason"): str(row.get("reason") or ""),
            }
        )
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)

    engine = str(contract.get("engine") or "").strip()
    algorithm = str(contract.get("algorithm") or "").strip()
    detail = " / ".join(item for item in (engine, algorithm) if item)
    if detail:
        st.caption(_tr("Engine / algorithm: {value}", value=detail))
    note = str(contract.get("evaluation_note") or "").strip()
    if note:
        st.caption(note)
    return True


__all__ = ["render_grouping_quality"]
