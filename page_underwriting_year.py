"""Page 4 — Underwriting Year: UY-basis results and batch comparison."""
from __future__ import annotations

import pandas as pd
import streamlit as st

import services
import ui_common as ui
import ui_tables as tables

_GRID_MEASURES = [
    ("epi", "EPI"),
    ("eac", "EAC"),
    ("ul", "UL"),
    ("uy_profit", "UY Profit"),
]
_GRID_LABELS = dict(_GRID_MEASURES)


def _annual_for_uy(df: pd.DataFrame, uy: int) -> dict[str, float]:
    sub = df[df["UY"] == uy] if df is not None and not df.empty else pd.DataFrame()
    epi = float(sub["epi"].sum()) if not sub.empty else 0.0
    profit = float(sub["uy_profit"].sum()) if not sub.empty else 0.0
    return {
        "epi": epi,
        "eac": float(sub["eac"].sum()) if not sub.empty else 0.0,
        "ul": float(sub["ul"].sum()) if not sub.empty else 0.0,
        "uy_profit": profit,
        "margin": profit / epi if epi else 0.0,
    }


def render(filters: dict[str, list[str]] | None = None) -> None:
    ui.page_header("underwriting_year")
    batches = services.get_batch_summary()
    selected = ui.select_batches(batches, key_prefix="uy")
    if selected is None:
        return
    batch_a, batch_b = selected
    a_id, b_id = int(batch_a["batch_id"]), int(batch_b["batch_id"])
    filters = filters or {}

    df_a = ui.apply_filters(services.get_uy_result(a_id), filters)
    df_b = ui.apply_filters(services.get_uy_result(b_id), filters)

    # ------------------------------------------------------------------
    # UY-basis results per batch
    # ------------------------------------------------------------------
    ui.section_header(
        "UY-basis results",
        "Ultimate view by underwriting year: EPI, EAC (UAC = EPI × AcqR), UL (= EPI × LR) "
        "and UY Profit (= EPI − EAC − UL).",
    )
    tabs = st.tabs(ui.batch_tab_labels(batch_a, batch_b))
    for tab, batch, df, slot in zip(tabs, (batch_a, batch_b), (df_a, df_b), ("a", "b")):
        with tab:
            if df is None or df.empty:
                st.info(
                    "No UY results match this batch and the sidebar filters. Check the batch status on "
                    "Batch Administration or widen the sidebar filters."
                )
                continue
            epi = float(df["epi"].sum())
            eac = float(df["eac"].sum())
            ul = float(df["ul"].sum())
            profit = float(df["uy_profit"].sum())
            ui.metric_row(
                [
                    {"label": "EPI", "value": ui.fmt_money(epi)},
                    {"label": "EAC (UAC)", "value": ui.fmt_money(eac),
                     "help": "Ultimate acquisition cost = EPI × AcqR."},
                    {"label": "UL", "value": ui.fmt_money(ul),
                     "help": "Ultimate loss = EPI × LR."},
                    {"label": "UY Profit", "value": ui.fmt_money(profit),
                     "help": "EPI − EAC − UL."},
                    {"label": "UY Profit Margin", "value": ui.fmt_pct(profit / epi if epi else 0.0)},
                ]
            )
            st.write("")
            st.dataframe(tables.build_uy_annual_table(df), hide_index=True, width="stretch")
            ui.unit_note("Rows indexed by underwriting year (UY) in USD 000. Total row sums all filtered cohorts.")
            with st.expander("Quarterly grid — UQ rows, UY across columns (UY column index)"):
                measure = st.selectbox(
                    "Measure",
                    options=[key for key, _ in _GRID_MEASURES],
                    format_func=lambda key: _GRID_LABELS.get(key, key),
                    key=f"uy_grid_measure_{slot}_{int(batch['batch_id'])}",
                )
                st.dataframe(tables.build_uy_grid(df, measure), width="stretch")
                st.caption(
                    "USD 000. Rows are underwriting quarters (UQ); columns are underwriting years (UY). "
                    "Totals are shown on the right and bottom."
                )

    # ------------------------------------------------------------------
    # Batch comparison for a selected UY
    # ------------------------------------------------------------------
    st.write("")
    ui.section_header(
        "Batch comparison — selected underwriting year",
        "Annual UY totals for the chosen underwriting year. Columns ordered Batch A, Batch B, Delta (B−A).",
    )
    years_available = sorted(
        {int(v) for v in df_a["UY"].tolist()} | {int(v) for v in df_b["UY"].tolist()}
    ) if (not df_a.empty or not df_b.empty) else []
    if not years_available:
        st.info("No UY results are available for the current filters, so there is nothing to compare.")
        return
    if st.session_state.get("uy_compare_year") not in years_available:
        st.session_state["uy_compare_year"] = years_available[0]
    selected_uy = st.selectbox("Underwriting year (UY)", options=years_available, key="uy_compare_year")

    value_a = _annual_for_uy(df_a, int(selected_uy))
    value_b = _annual_for_uy(df_b, int(selected_uy))
    rows = [
        ("EPI", value_a["epi"], value_b["epi"], "money"),
        ("EAC", value_a["eac"], value_b["eac"], "money"),
        ("UL", value_a["ul"], value_b["ul"], "money"),
        ("UY Profit", value_a["uy_profit"], value_b["uy_profit"], "money"),
        ("UY Profit Margin", value_a["margin"], value_b["margin"], "pct"),
    ]
    st.dataframe(tables.build_measure_comparison(rows), hide_index=True, width="stretch")
    ui.unit_note(
        f"USD 000 · UY Profit Margin = UY Profit ÷ EPI (delta in percentage points) · Selected UY: {int(selected_uy)}."
    )
