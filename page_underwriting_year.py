"""Page 4 — Underwriting Year: Batch B UY-basis results and comparison by UY."""
from __future__ import annotations

import streamlit as st

import services
import ui_common
import ui_tables

UY_METRICS: list[tuple[str, str]] = [
    ("EPI", "epi"),
    ("EAC", "eac"),
    ("UL", "ul"),
    ("UY Profit", "uy_profit"),
]


def render() -> None:
    ui_common.page_header(
        "Underwriting Year",
        "UY-basis results (EPI, EAC, UL, UY Profit) for Batch B, and a Batch A vs Batch B "
        "comparison for a selected underwriting year.",
    )
    ui_common.show_flash()

    batches = services.list_batches()
    if batches.empty:
        st.info(
            "No batches exist yet. Upload inputs on the Data Management page to create the first batch."
        )
        return

    batch_a, batch_b = ui_common.select_batches(batches, key_prefix="uy")
    ui_common.batch_status_notice(batch_a, batch_b)
    filters = ui_common.current_filters()
    st.caption(ui_common.filter_caption(filters))

    raw_a = services.filter_by_dims(services.get_ads_uy([batch_a["batch_id"]]), filters)
    raw_b = services.filter_by_dims(services.get_ads_uy([batch_b["batch_id"]]), filters)
    agg_a = services.aggregate_uy_metrics(raw_a)
    agg_b = services.aggregate_uy_metrics(raw_b)

    # ------------------------------------------------------------------
    # 1. UY-basis results for Batch B (metrics as rows, UY as columns)
    # ------------------------------------------------------------------
    with st.container(border=True):
        st.subheader("1 · UY-basis results — Batch B")
        st.markdown(f"**Batch B** = {batch_b['batch_name']}")
        st.caption(
            "Columns are underwriting years. EAC = EPI × AcqR (ultimate acquisition cost, also "
            "referred to as UAC). UL = EPI × LR. UY Profit = EPI − UL − EAC."
        )
        if agg_b.empty:
            st.info(
                "No UY-basis results are available for Batch B with the current filters. "
                "Run calculation on the Data Management page or widen the sidebar filters."
            )
        else:
            table, periods = ui_tables.pivot_results_table(
                agg_b, "uy", UY_METRICS, index_label="Metric"
            )
            ui_tables.render_styled_table(
                table, ui_tables.period_formatters(periods), label_col="Metric"
            )

    # ------------------------------------------------------------------
    # 2. Batch comparison for a selected UY
    # ------------------------------------------------------------------
    with st.container(border=True):
        st.subheader("2 · Batch comparison for a selected UY")
        st.markdown(
            f"**Batch A** = {batch_a['batch_name']} &nbsp;·&nbsp; "
            f"**Batch B** = {batch_b['batch_name']} &nbsp;·&nbsp; "
            "**Delta** = Batch B − Batch A",
            unsafe_allow_html=True,
        )
        uy_options: list[int] = []
        if not agg_a.empty:
            uy_options.extend(int(v) for v in agg_a["uy"].tolist())
        if not agg_b.empty:
            uy_options.extend(int(v) for v in agg_b["uy"].tolist())
        uy_options = sorted(set(uy_options))

        if not uy_options:
            st.info("No UY results are available for either batch with the current filters.")
            return

        if st.session_state.get("uy_selected") not in uy_options:
            st.session_state["uy_selected"] = uy_options[0]
        selected_uy = st.selectbox(
            "Underwriting Year",
            options=uy_options,
            key="uy_selected",
            format_func=lambda v: str(int(v)),
        )

        row_a = agg_a[agg_a["uy"] == selected_uy].iloc[0] if not agg_a.empty and (agg_a["uy"] == selected_uy).any() else None
        row_b = agg_b[agg_b["uy"] == selected_uy].iloc[0] if not agg_b.empty and (agg_b["uy"] == selected_uy).any() else None

        values_a = ui_tables.ensure_zero_values(UY_METRICS, row_a)
        values_b = ui_tables.ensure_zero_values(UY_METRICS, row_b)
        table = ui_tables.comparison_table(UY_METRICS, values_a, values_b, label_col="Metric")
        ui_tables.render_styled_table(
            table,
            {
                "Batch A": ui_tables.fmt_money,
                "Batch B": ui_tables.fmt_money,
                "Delta (B−A)": ui_tables.fmt_money,
            },
            label_col="Metric",
        )

        notes = []
        if row_a is None:
            notes.append(f"{batch_a['batch_name']} has no results for UY {selected_uy}")
        if row_b is None:
            notes.append(f"{batch_b['batch_name']} has no results for UY {selected_uy}")
        if notes:
            st.caption("Note: " + "; ".join(notes) + "; missing values are treated as zero.")
