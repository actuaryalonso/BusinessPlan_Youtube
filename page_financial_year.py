"""Page 5 · Financial Year: FY basis results, comparison and UY profit source."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from services import parse_batch_key
from ui_common import (
    A_LABEL,
    B_LABEL,
    DELTA_LABEL,
    batch_options,
    filter_result,
    load_fy_by_uy,
    load_fy_result,
    money,
    page_header,
    render_batch_selectors,
    render_context,
    render_kpi,
    sync_multi,
)
from ui_tables import (
    append_total,
    build_profit_source,
    build_sum_comparison,
    money_formats,
    style_table,
)


def render(
    batches: pd.DataFrame,
    filters: dict[str, list[str]],
) -> None:
    page_header(
        "Financial Year",
        "Financial-year results for the current plan, with profit emergence attributed to source underwriting years.",
    )
    a_key, b_key = render_batch_selectors(batches)
    if not a_key or not b_key:
        st.info("Create a valuation batch first on Batch Administration.")
        return
    render_context(batches, filters, a_key, b_key)

    _, labels = batch_options(batches)
    qa, ra = parse_batch_key(a_key)
    qb, rb = parse_batch_key(b_key)
    res_b = filter_result(load_fy_result(qb, rb), filters)

    # ---- FY basis result (Batch B) -------------------------------------
    st.markdown("#### FY basis result")
    st.caption(f"Batch B — {labels.get(b_key, b_key)}")
    if res_b.empty:
        st.info(
            "No calculated FY results for Batch B match the current filters. "
            "Run the calculation on Data Management."
        )
    else:
        base = (
            res_b.groupby("FY", as_index=True)[["gep", "gil", "gec", "fy_profit"]]
            .sum()
            .sort_index()
        )
        base.columns = ["GEP", "GIL", "GEC", "FY Profit"]
        base.index.name = "FY"
        totals = base.sum()
        render_kpi(
            [
                ("GEP", money(totals["GEP"])),
                ("GIL", money(totals["GIL"])),
                ("GEC", money(totals["GEC"])),
                ("FY Profit", money(totals["FY Profit"])),
            ]
        )
        st.dataframe(style_table(append_total(base), "{:,.2f}"), width="stretch")
        st.caption(
            "GEP = EPI × Earned Pattern; GIL = GEP × LR; GEC = GEP × AcqR; "
            "FY Profit = GEP − GIL − GEC."
        )

    # ---- Batch comparison -----------------------------------------------
    st.markdown("#### Batch comparison — selected FY")
    detail_b = filter_result(load_fy_by_uy(qb, rb), filters)
    detail_a = filter_result(load_fy_by_uy(qa, ra), filters)
    fy_set: set[int] = set()
    uy_set: set[int] = set()
    for frame in (detail_a, detail_b):
        if frame is not None and not frame.empty:
            fy_set |= {int(v) for v in frame["FY"].dropna().unique()}
            uy_set |= {int(v) for v in frame["UY"].dropna().unique()}
    fy_options = sorted(fy_set)
    uy_options = sorted(uy_set)
    if not fy_options:
        st.info(
            "No calculated FY results match the current filters for Batch A or Batch B."
        )
        return

    metric_options = ["GEP", "GIL", "GEC", "FY Profit"]
    sync_multi("fy_compare_years", fy_options)
    if "fy_compare_years" not in st.session_state:
        st.session_state["fy_compare_years"] = list(fy_options)
    sync_multi("fy_uy_filter", uy_options)
    sync_multi("fy_compare_metrics", metric_options)
    if "fy_compare_metrics" not in st.session_state:
        st.session_state["fy_compare_metrics"] = list(metric_options)

    c1, c2, c3 = st.columns([1.15, 1.2, 1.5])
    with c1:
        selected_fy = st.multiselect(
            "Financial years",
            fy_options,
            key="fy_compare_years",
            placeholder="All FYs",
            help="Empty selection = all financial years.",
        )
    with c2:
        selected_uy = st.multiselect(
            "UY filter (profit source)",
            uy_options,
            key="fy_uy_filter",
            placeholder="All UYs",
            help="Restrict the comparison and source table to these underwriting "
            "years. Empty = all UYs.",
        )
    with c3:
        metrics = st.multiselect(
            "Metrics",
            metric_options,
            key="fy_compare_metrics",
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

    effective_fy = list(selected_fy) if selected_fy else list(fy_options)
    da, db = detail_a, detail_b
    if selected_uy:
        da = da[da["UY"].isin(selected_uy)] if da is not None and not da.empty else da
        db = db[db["UY"].isin(selected_uy)] if db is not None and not db.empty else db

    if (da is None or da.empty) and (db is None or db.empty):
        st.info("No FY results exist for the selected UY filter.")
    else:
        table = build_sum_comparison(
            da,
            db,
            "FY",
            effective_fy,
            metrics,
            {"GEP": "gep", "GIL": "gil", "GEC": "gec", "FY Profit": "fy_profit"},
        )
        st.dataframe(
            style_table(table, money_formats(metrics, set(metrics))), width="stretch"
        )
        st.caption(
            "Delta = Batch B − Batch A. Total is the sum over the selected "
            "financial years (after the UY filter)."
        )

        st.markdown("##### Source of FY profit by UY")
        source = build_profit_source(da, db, effective_fy)
        if source.empty:
            st.info(
                "No FY profit rows to attribute for the selected financial years "
                "and UY filter."
            )
        else:
            source_fmt = {
                A_LABEL: "{:,.2f}",
                B_LABEL: "{:,.2f}",
                DELTA_LABEL: "{:+,.2f}",
            }
            st.dataframe(
                style_table(source, source_fmt, bold_total=False), width="stretch"
            )
            st.caption(
                "Each row shows an underwriting year's contribution to FY profit "
                "for the selected financial years and UY filter."
            )
