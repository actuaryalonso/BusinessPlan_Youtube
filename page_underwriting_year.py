"""Page 4 · Underwriting Year: UY basis results and batch comparison."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from services import parse_batch_key
from ui_common import (
    batch_options,
    filter_result,
    load_uy_result,
    money,
    page_header,
    render_batch_selectors,
    render_context,
    render_kpi,
    sync_multi,
)
from ui_tables import (
    append_total,
    build_sum_comparison,
    money_formats,
    style_table,
)


def render(
    batches: pd.DataFrame,
    filters: dict[str, list[str]],
) -> None:
    page_header(
        "Underwriting Year",
        "Underwriting-year results for the current plan and movement versus the comparison batch.",
    )
    a_key, b_key = render_batch_selectors(batches)
    if not a_key or not b_key:
        st.info("Create a valuation batch first on Batch Administration.")
        return
    render_context(batches, filters, a_key, b_key)

    _, labels = batch_options(batches)
    qa, ra = parse_batch_key(a_key)
    qb, rb = parse_batch_key(b_key)
    res_b = filter_result(load_uy_result(qb, rb), filters)

    # ---- UY basis result (Batch B) -------------------------------------
    st.markdown("#### UY basis result")
    st.caption(f"Batch B — {labels.get(b_key, b_key)}")
    if res_b.empty:
        st.info(
            "No calculated UY results for Batch B match the current filters. "
            "Run the calculation on Data Management."
        )
    else:
        base = (
            res_b.groupby("UY", as_index=True)[["epi", "eac", "ul", "uy_profit"]]
            .sum()
            .sort_index()
        )
        base.columns = ["EPI", "EAC", "UL", "UY Profit"]
        base.index.name = "UY"
        totals = base.sum()
        render_kpi(
            [
                ("EPI", money(totals["EPI"])),
                ("EAC", money(totals["EAC"])),
                ("UL", money(totals["UL"])),
                ("UY Profit", money(totals["UY Profit"])),
            ]
        )
        st.dataframe(style_table(append_total(base), "{:,.2f}"), width="stretch")
        st.caption(
            "EAC is the acquisition cost on an underwriting-year basis "
            "(UAC = EPI × AcqR). UY Profit = EPI − EAC − UL."
        )

    # ---- Batch comparison -----------------------------------------------
    st.markdown("#### Batch comparison — selected UY")
    res_a = filter_result(load_uy_result(qa, ra), filters)
    uy_set: set[int] = set()
    for frame in (res_a, res_b):
        if frame is not None and not frame.empty:
            uy_set |= {int(v) for v in frame["UY"].dropna().unique()}
    uy_options = sorted(uy_set)
    if not uy_options:
        st.info(
            "No calculated UY results match the current filters for Batch A or Batch B."
        )
        return

    sync_multi("uy_compare_years", uy_options)
    if "uy_compare_years" not in st.session_state:
        st.session_state["uy_compare_years"] = list(uy_options)
    metric_options = ["EPI", "EAC", "UL", "UY Profit"]
    sync_multi("uy_compare_metrics", metric_options)
    if "uy_compare_metrics" not in st.session_state:
        st.session_state["uy_compare_metrics"] = list(metric_options)

    c1, c2 = st.columns([1.25, 1.6])
    with c1:
        selected_uy = st.multiselect(
            "Underwriting years",
            uy_options,
            key="uy_compare_years",
            placeholder="All UYs",
            help="Empty selection = all underwriting years.",
        )
    with c2:
        metrics = st.multiselect(
            "Metrics",
            metric_options,
            key="uy_compare_metrics",
            placeholder="Select metrics",
        )
    if a_key == b_key:
        st.caption(
            "Batch A and Batch B are currently the same; choose a different "
            "batch in the sidebar to see movement."
        )
    if not metrics:
        st.info("Select at least one metric to compare.")
        return

    effective_uy = list(selected_uy) if selected_uy else list(uy_options)
    table = build_sum_comparison(
        res_a,
        res_b,
        "UY",
        effective_uy,
        metrics,
        {"EPI": "epi", "EAC": "eac", "UL": "ul", "UY Profit": "uy_profit"},
    )
    st.dataframe(
        style_table(table, money_formats(metrics, set(metrics))), width="stretch"
    )
    st.caption(
        "Delta = Batch B − Batch A. Total is the sum over the selected "
        "underwriting years."
    )
