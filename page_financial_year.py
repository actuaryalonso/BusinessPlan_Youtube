"""Page 5 — Financial Year: FY-basis results, batch comparison and UY source."""
from __future__ import annotations

import pandas as pd
import streamlit as st

import services
import ui_common as ui
import ui_tables as tables

_COMPACT_MEASURES = [("gep", "GEP"), ("fy_profit", "FY Profit")]
_FULL_MEASURES = [("gep", "GEP"), ("gil", "GIL"), ("gec", "GEC"), ("fy_profit", "FY Profit")]


def _annual_for_fy(df: pd.DataFrame, fy_year: int) -> dict[str, float]:
    sub = df[df["fy_year"] == fy_year] if df is not None and not df.empty else pd.DataFrame()
    gep = float(sub["gep"].sum()) if not sub.empty else 0.0
    profit = float(sub["fy_profit"].sum()) if not sub.empty else 0.0
    return {
        "gep": gep,
        "gec": float(sub["gec"].sum()) if not sub.empty else 0.0,
        "gil": float(sub["gil"].sum()) if not sub.empty else 0.0,
        "fy_profit": profit,
        "margin": profit / gep if gep else 0.0,
    }


def render(filters: dict[str, list[str]] | None = None) -> None:
    ui.page_header("financial_year")
    batches = services.get_batch_summary()
    selected = ui.select_batches(batches, key_prefix="fy")
    if selected is None:
        return
    batch_a, batch_b = selected
    a_id, b_id = int(batch_a["batch_id"]), int(batch_b["batch_id"])
    filters = filters or {}

    df_a = ui.apply_filters(services.get_fy_result(a_id), filters)
    df_b = ui.apply_filters(services.get_fy_result(b_id), filters)
    fq_a = ui.apply_filters(services.get_fy_quarterly(a_id), filters)
    fq_b = ui.apply_filters(services.get_fy_quarterly(b_id), filters)
    src_a = ui.apply_filters(services.get_fy_by_source(a_id), filters)
    src_b = ui.apply_filters(services.get_fy_by_source(b_id), filters)

    # ------------------------------------------------------------------
    # FY-basis results per batch
    # ------------------------------------------------------------------
    ui.section_header(
        "FY-basis results",
        "Earned view by calendar financial year: GEP, GEC (= GEP × AcqR), GIL (= GEP × LR) "
        "and FY Profit (= GEP − GEC − GIL).",
    )
    tabs = st.tabs(ui.batch_tab_labels(batch_a, batch_b))
    for tab, batch, df, dfq, slot in zip(tabs, (batch_a, batch_b), (df_a, df_b), (fq_a, fq_b), ("a", "b")):
        with tab:
            if df is None or df.empty:
                st.info(
                    "No FY results match this batch and the sidebar filters. Check the batch status on "
                    "Batch Administration or widen the sidebar filters."
                )
                continue
            gep = float(df["gep"].sum())
            gec = float(df["gec"].sum())
            gil = float(df["gil"].sum())
            profit = float(df["fy_profit"].sum())
            ui.metric_row(
                [
                    {"label": "GEP", "value": ui.fmt_money(gep),
                     "help": "Gross earned premium = EPI × Earned Pattern, by calendar quarter."},
                    {"label": "GEC", "value": ui.fmt_money(gec),
                     "help": "Gross earned commission / acquisition cost = GEP × AcqR."},
                    {"label": "GIL", "value": ui.fmt_money(gil),
                     "help": "Gross incurred loss = GEP × LR."},
                    {"label": "FY Profit", "value": ui.fmt_money(profit),
                     "help": "GEP − GEC − GIL."},
                    {"label": "FY Profit Margin", "value": ui.fmt_pct(profit / gep if gep else 0.0)},
                ]
            )
            st.write("")
            st.dataframe(tables.build_fy_table(df), hide_index=True, width="stretch")
            ui.unit_note(
                "Rows are measures; columns are financial years (FY column index) in USD 000, including full "
                "run-off of the Earned Pattern. Total column sums the filtered financial years."
            )
            with st.expander("Quarterly FY detail"):
                st.dataframe(tables.build_fy_quarterly_table(dfq), hide_index=True, width="stretch")
                st.caption("Calendar-quarter earned results in USD 000, aggregated across the filtered LOBs.")

    # ------------------------------------------------------------------
    # Batch comparison for a selected FY
    # ------------------------------------------------------------------
    st.write("")
    ui.section_header(
        "Batch comparison — selected financial year",
        "Annual FY totals for the chosen financial year. Columns ordered Batch A, Batch B, Delta (B−A).",
    )
    years_available = sorted(
        {int(v) for v in df_a["fy_year"].tolist()} | {int(v) for v in df_b["fy_year"].tolist()}
    ) if (not df_a.empty or not df_b.empty) else []
    if not years_available:
        st.info("No FY results are available for the current filters, so there is nothing to compare.")
        return
    if st.session_state.get("fy_compare_year") not in years_available:
        st.session_state["fy_compare_year"] = years_available[0]
    selected_fy = int(
        st.selectbox("Financial year (FY)", options=years_available, key="fy_compare_year")
    )

    value_a = _annual_for_fy(df_a, selected_fy)
    value_b = _annual_for_fy(df_b, selected_fy)
    rows = [
        ("GEP", value_a["gep"], value_b["gep"], "money"),
        ("GEC", value_a["gec"], value_b["gec"], "money"),
        ("GIL", value_a["gil"], value_b["gil"], "money"),
        ("FY Profit", value_a["fy_profit"], value_b["fy_profit"], "money"),
        ("FY Profit Margin", value_a["margin"], value_b["margin"], "pct"),
    ]
    st.dataframe(tables.build_measure_comparison(rows), hide_index=True, width="stretch")
    ui.unit_note(f"USD 000 · FY Profit Margin = FY Profit ÷ GEP (delta in percentage points) · Selected FY: {selected_fy}.")

    # ------------------------------------------------------------------
    # UY filter: source of FY profit by underwriting year
    # ------------------------------------------------------------------
    st.write("")
    ui.section_header(
        "Source of FY profit by underwriting year",
        f"FY {selected_fy}: which originating underwriting years (UY) generate the earned result. "
        "Each UY/UQ cohort earns into this financial year through the Earned Pattern.",
    )
    if src_a is not None and not src_a.empty:
        uy_from_a = {int(v) for v in src_a.loc[src_a["fy_year"] == selected_fy, "UY"].tolist()}
    else:
        uy_from_a = set()
    if src_b is not None and not src_b.empty:
        uy_from_b = {int(v) for v in src_b.loc[src_b["fy_year"] == selected_fy, "UY"].tolist()}
    else:
        uy_from_b = set()
    uy_options = sorted(uy_from_a | uy_from_b)
    if not uy_options:
        st.info("No underwriting-year sources feed this financial year for the current filters.")
        return
    if "fy_source_uy_filter" in st.session_state:
        st.session_state["fy_source_uy_filter"] = [
            int(v) for v in st.session_state["fy_source_uy_filter"] if int(v) in uy_options
        ]
    uy_filter = st.multiselect(
        "UY filter — source underwriting years",
        options=uy_options,
        key="fy_source_uy_filter",
        placeholder="All underwriting years",
        help="Leave empty to include every UY. This filter affects only the source tables in this section.",
    )
    selected_uys = [int(v) for v in uy_filter]

    st.dataframe(
        tables.build_fy_source_table(src_a, src_b, selected_fy, selected_uys, _COMPACT_MEASURES),
        width="stretch",
    )
    ui.unit_note(
        f"Rows = originating UY (plus Total); column groups = GEP and FY Profit × "
        f"Batch A, Batch B, Delta (B−A) in USD 000 · FY {selected_fy}."
    )
    with st.expander("Full breakdown by UY — GEP, GEC, GIL and FY Profit"):
        st.dataframe(
            tables.build_fy_source_table(src_a, src_b, selected_fy, selected_uys, _FULL_MEASURES),
            width="stretch",
        )
        st.caption("Same UY rows and UY filter as the compact table, with GEC and GIL added.")
