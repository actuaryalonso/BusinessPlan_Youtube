"""Page 5 — Financial Year: Batch B FY-basis results, comparison by FY and UY source analysis."""
from __future__ import annotations

import pandas as pd
import streamlit as st

import services
import ui_common
import ui_tables

FY_METRICS: list[tuple[str, str]] = [
    ("GEP", "gep"),
    ("GEC", "gec"),
    ("GIL", "gil"),
    ("FY Profit", "fy_profit"),
]
VALUE_COLS = ["gep", "gec", "gil", "fy_profit"]


def _source_by_uy_table(src_a: pd.DataFrame, src_b: pd.DataFrame) -> pd.DataFrame:
    """FY contribution by source UY: rows = UY, grouped columns = metric x A/B/Δ."""
    merged = pd.merge(src_a, src_b, on="uy", how="outer", suffixes=("_a", "_b"))
    if merged.empty:
        return merged
    merged = merged.sort_values("uy").reset_index(drop=True)
    for col in VALUE_COLS:
        merged[f"{col}_a"] = merged[f"{col}_a"].fillna(0.0)
        merged[f"{col}_b"] = merged[f"{col}_b"].fillna(0.0)

    columns = pd.MultiIndex.from_product(
        [[label for label, _ in FY_METRICS], ["A", "B", "Δ"]]
    )
    rows = []
    for rec in merged.itertuples(index=False):
        row = []
        for _, col in FY_METRICS:
            a = float(getattr(rec, f"{col}_a"))
            b = float(getattr(rec, f"{col}_b"))
            row.extend([a, b, b - a])
        rows.append(row)
    index = pd.Index(merged["uy"].astype(int).tolist(), name="UY")
    return pd.DataFrame(rows, index=index, columns=columns)


def render() -> None:
    ui_common.page_header(
        "Financial Year",
        "FY-basis results (GEP, GEC, GIL, FY Profit) for Batch B, a Batch A vs Batch B "
        "comparison for a selected financial year, and the source of FY profit by underwriting year.",
    )
    ui_common.show_flash()

    batches = services.list_batches()
    if batches.empty:
        st.info(
            "No batches exist yet. Upload inputs on the Data Management page to create the first batch."
        )
        return

    batch_a, batch_b = ui_common.select_batches(batches, key_prefix="fy")
    ui_common.batch_status_notice(batch_a, batch_b)
    filters = ui_common.current_filters()
    st.caption(ui_common.filter_caption(filters))

    batch_ids = [batch_a["batch_id"], batch_b["batch_id"]]

    summary_all = services.filter_by_dims(services.get_ads_fy_summary(batch_ids), filters)
    summary_a = summary_all[summary_all["batch_id"] == batch_a["batch_id"]]
    summary_b = summary_all[summary_all["batch_id"] == batch_b["batch_id"]]
    fy_a = services.aggregate_fy_metrics(summary_a)
    fy_b = services.aggregate_fy_metrics(summary_b)

    byuy_all = services.filter_by_dims(services.get_ads_fy_by_uy(batch_ids), filters)
    byuy_a = byuy_all[byuy_all["batch_id"] == batch_a["batch_id"]]
    byuy_b = byuy_all[byuy_all["batch_id"] == batch_b["batch_id"]]

    # ------------------------------------------------------------------
    # 1. FY-basis results for Batch B (metrics as rows, FY as columns)
    # ------------------------------------------------------------------
    with st.container(border=True):
        st.subheader("1 · FY-basis results — Batch B")
        st.markdown(f"**Batch B** = {batch_b['batch_name']}")
        st.caption(
            "Columns are financial years. GEP = EPI × Earned Pattern; GIL = GEP × LR; "
            "GEC = GEP × AcqR; FY Profit = GEP − GIL − GEC. Earned Pattern DQ 1 is the "
            "underwriting quarter: FY = UY + floor((UQ − 1 + DQ − 1) / 4)."
        )
        if fy_b.empty:
            st.info(
                "No FY-basis results are available for Batch B with the current filters. "
                "Run calculation on the Data Management page or widen the sidebar filters."
            )
        else:
            table, periods = ui_tables.pivot_results_table(
                fy_b, "fy", FY_METRICS, index_label="Metric"
            )
            ui_tables.render_styled_table(
                table, ui_tables.period_formatters(periods), label_col="Metric"
            )

    # ------------------------------------------------------------------
    # 2. Batch comparison for selected FY + UY filter / source analysis
    # ------------------------------------------------------------------
    with st.container(border=True):
        st.subheader("2 · Batch comparison for a selected FY")
        st.markdown(
            f"**Batch A** = {batch_a['batch_name']} &nbsp;·&nbsp; "
            f"**Batch B** = {batch_b['batch_name']} &nbsp;·&nbsp; "
            "**Delta** = Batch B − Batch A",
            unsafe_allow_html=True,
        )

        fy_options: list[int] = []
        if not fy_a.empty:
            fy_options.extend(int(v) for v in fy_a["fy"].tolist())
        if not fy_b.empty:
            fy_options.extend(int(v) for v in fy_b["fy"].tolist())
        fy_options = sorted(set(fy_options))

        if not fy_options:
            st.info("No FY results are available for either batch with the current filters.")
            return

        if st.session_state.get("fy_selected") not in fy_options:
            st.session_state["fy_selected"] = fy_options[0]

        col_fy, col_uy = st.columns([1, 2.4])
        with col_fy:
            selected_fy = st.selectbox(
                "Financial Year",
                options=fy_options,
                key="fy_selected",
                format_func=lambda v: str(int(v)),
            )

        # UY source filter: only UYs that contribute to the selected FY.
        fy_rows_a = byuy_a[byuy_a["fy"] == selected_fy]
        fy_rows_b = byuy_b[byuy_b["fy"] == selected_fy]
        source_uy_options = sorted(
            {int(v) for v in fy_rows_a["uy"].tolist()}
            | {int(v) for v in fy_rows_b["uy"].tolist()}
        )
        uy_filter_key = f"fy_uy_filter_{selected_fy}"
        current_selection = st.session_state.get(uy_filter_key)
        if current_selection:
            valid = [int(u) for u in current_selection if int(u) in source_uy_options]
            if valid != current_selection:
                st.session_state[uy_filter_key] = valid

        with col_uy:
            selected_uys = st.multiselect(
                "UY filter — source underwriting years (empty = All UYs)",
                options=source_uy_options,
                key=uy_filter_key,
                placeholder="All UYs",
                format_func=lambda v: str(int(v)),
            )

        if selected_uys:
            keep = {int(u) for u in selected_uys}
            comp_a = fy_rows_a[fy_rows_a["uy"].isin(keep)]
            comp_b = fy_rows_b[fy_rows_b["uy"].isin(keep)]
            st.caption(
                f"FY {selected_fy} comparison restricted to source UY(s): "
                + ", ".join(str(u) for u in sorted(keep))
                + "."
            )
        else:
            comp_a, comp_b = fy_rows_a, fy_rows_b
            st.caption(f"FY {selected_fy} comparison includes all source underwriting years.")

        src_a = services.aggregate_fy_by_uy(comp_a)
        src_b = services.aggregate_fy_by_uy(comp_b)

        if src_a.empty and src_b.empty:
            st.info(
                f"No results are available for FY {selected_fy} with the current filters."
            )
            return

        values_a = {
            col: float(src_a[col].sum()) if not src_a.empty else 0.0
            for _, col in FY_METRICS
        }
        values_b = {
            col: float(src_b[col].sum()) if not src_b.empty else 0.0
            for _, col in FY_METRICS
        }
        comp_table = ui_tables.comparison_table(
            FY_METRICS, values_a, values_b, label_col="Metric"
        )
        st.markdown(f"**Batch comparison — FY {selected_fy}**")
        ui_tables.render_styled_table(
            comp_table,
            {
                "Batch A": ui_tables.fmt_money,
                "Batch B": ui_tables.fmt_money,
                "Delta (B−A)": ui_tables.fmt_money,
            },
            label_col="Metric",
        )

        notes = []
        if src_a.empty:
            notes.append(f"{batch_a['batch_name']} has no results for the selected FY / UY(s)")
        if src_b.empty:
            notes.append(f"{batch_b['batch_name']} has no results for the selected FY / UY(s)")
        if notes:
            st.caption("Note: " + "; ".join(notes) + "; missing values are treated as zero.")

        st.divider()
        st.markdown(f"**Source of FY profit by UY — FY {selected_fy}**")
        st.caption(
            "Each row shows an underwriting year's contribution to the selected financial year "
            "(premium earned in that FY and its loss and acquisition cost). "
            "A = Batch A, B = Batch B, Δ = Batch B − Batch A. Use the UY filter above to "
            "isolate specific source years."
        )
        source_table = _source_by_uy_table(src_a, src_b)
        ui_tables.render_multiindex_table(source_table)
