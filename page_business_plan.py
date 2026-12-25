"""Page 2 — Business Plan: Batch B assumption update and A/B comparison."""
from __future__ import annotations

import hashlib

import numpy as np
import pandas as pd
import streamlit as st

import services
import ui_common
import ui_tables


def _editor_signature(batch_b: dict, filters: dict[str, list[str]]) -> str:
    parts = [
        str(batch_b["batch_id"]),
        str(batch_b.get("modified_at", "")),
    ]
    for col, _ in services.DIM_FILTERS:
        parts.append(f"{col}={sorted(filters.get(col) or [])}")
    return hashlib.md5("|".join(parts).encode("utf-8")).hexdigest()[:10]


def _comparison_table(agg_a: pd.DataFrame, agg_b: pd.DataFrame) -> pd.DataFrame:
    merged = pd.merge(agg_a, agg_b, on="uy", how="outer", suffixes=("_a", "_b"))
    if merged.empty:
        return merged
    merged = merged.sort_values("uy").reset_index(drop=True)
    for col in ("epi", "ul", "eac"):
        merged[f"{col}_a"] = merged[f"{col}_a"].fillna(0.0)
        merged[f"{col}_b"] = merged[f"{col}_b"].fillna(0.0)
    return pd.DataFrame(
        {
            "UY": merged["uy"].astype(int),
            "EPI — Batch A": merged["epi_a"],
            "EPI — Batch B": merged["epi_b"],
            "EPI — Delta (B−A)": merged["epi_b"] - merged["epi_a"],
            "LR — Batch A": merged["lr_a"],
            "LR — Batch B": merged["lr_b"],
            "LR — Delta (B−A)": merged["lr_b"] - merged["lr_a"],
            "AcqR — Batch A": merged["acq_r_a"],
            "AcqR — Batch B": merged["acq_r_b"],
            "AcqR — Delta (B−A)": merged["acq_r_b"] - merged["acq_r_a"],
        }
    )


def _comparison_formatters() -> dict:
    fmt: dict = {"UY": ui_tables.fmt_year}
    for metric in ("EPI", "LR", "AcqR"):
        fmt[f"{metric} — Batch A"] = (
            ui_tables.fmt_money if metric == "EPI" else ui_tables.fmt_rate
        )
        fmt[f"{metric} — Batch B"] = fmt[f"{metric} — Batch A"]
        fmt[f"{metric} — Delta (B−A)"] = (
            ui_tables.fmt_money if metric == "EPI" else ui_tables.fmt_pp
        )
    return fmt


def render() -> None:
    ui_common.page_header(
        "Business Plan",
        "Update the assumptions for Batch B (EPI, LR, AcqR) and compare them with Batch A "
        "by underwriting year.",
    )
    ui_common.show_flash()

    batches = services.list_batches()
    if batches.empty:
        st.info(
            "No batches exist yet. Upload inputs on the Data Management page to create the first batch."
        )
        return

    batch_a, batch_b = ui_common.select_batches(batches, key_prefix="bp")
    ui_common.batch_status_notice(batch_a, batch_b)
    filters = ui_common.current_filters()
    st.caption(ui_common.filter_caption(filters))

    # ------------------------------------------------------------------
    # 1. Assumption update for Batch B
    # ------------------------------------------------------------------
    with st.container(border=True):
        st.subheader("1 · Assumption update for Batch B")
        st.caption(
            f"Edit EPI, LR and AcqR for {batch_b['batch_name']}. Assumptions are stored at "
            "UY × UQ in ods_data_nb; saving replaces these LOBs' assumptions for Batch B and "
            "recalculates Batch B."
        )

        assumptions = services.filter_by_dims(
            services.get_batch_assumptions(batch_b["batch_id"]), filters
        )
        if assumptions.empty:
            st.info(
                f"No assumption rows for {batch_b['batch_name']} match the current sidebar filters."
            )
        else:
            original = pd.DataFrame(
                {
                    "BP Code": assumptions["bp_code"].astype(str),
                    "UY": assumptions["uy"].astype(int),
                    "UQ": assumptions["uq"].astype(int),
                    "EPI": pd.to_numeric(assumptions["epi"], errors="coerce").astype(float),
                    "LR": pd.to_numeric(assumptions["lr"], errors="coerce").astype(float),
                    "AcqR": pd.to_numeric(assumptions["acq_r"], errors="coerce").astype(float),
                }
            ).reset_index(drop=True)

            editor_key = f"bp_editor_{_editor_signature(batch_b, filters)}"
            edited = st.data_editor(
                original,
                hide_index=True,
                width="stretch",
                height=430,
                num_rows="fixed",
                disabled=["BP Code", "UY", "UQ"],
                column_config={
                    "EPI": st.column_config.NumberColumn(
                        "EPI",
                        min_value=0.0,
                        step=1.0,
                        format="%.2f",
                        help="Ultimate premium for this underwriting year and quarter.",
                    ),
                    "LR": st.column_config.NumberColumn(
                        "LR",
                        min_value=0.0,
                        step=0.01,
                        format="%.4f",
                        help="Loss ratio as a decimal (0.60 = 60%).",
                    ),
                    "AcqR": st.column_config.NumberColumn(
                        "AcqR",
                        min_value=0.0,
                        step=0.01,
                        format="%.4f",
                        help="Acquisition cost ratio as a decimal (0.20 = 20%).",
                    ),
                },
                key=editor_key,
            )
            st.caption(
                "LR and AcqR are decimals (0.20 = 20%). Only the LOBs passing the sidebar "
                "filters are shown; other LOBs are unchanged when you save."
            )

            if st.button(
                "Save assumptions & recalculate Batch B",
                type="primary",
                key="bp_save_btn",
            ):
                try:
                    new = edited.reset_index(drop=True).copy()
                    for col in ("EPI", "LR", "AcqR"):
                        new[col] = pd.to_numeric(new[col], errors="coerce")
                    if new[["EPI", "LR", "AcqR"]].isna().any().any():
                        raise ValueError("EPI, LR and AcqR must be filled in for every row.")
                    if (new[["EPI", "LR", "AcqR"]] < 0).any().any():
                        raise ValueError("EPI, LR and AcqR must be non-negative.")

                    changed_mask = pd.Series(False, index=new.index)
                    for col in ("EPI", "LR", "AcqR"):
                        old_vals = original[col].astype(float).to_numpy()
                        new_vals = new[col].astype(float).to_numpy()
                        changed_mask |= ~np.isclose(
                            old_vals, new_vals, rtol=0.0, atol=1e-12, equal_nan=True
                        )
                    changed_cells = int(changed_mask.sum())

                    if changed_cells == 0:
                        st.info("No changes to save. Edit EPI, LR or AcqR for Batch B first.")
                    else:
                        payload = pd.DataFrame(
                            {
                                "bp_code": new["BP Code"].astype(str),
                                "uy": new["UY"].astype(int),
                                "uq": new["UQ"].astype(int),
                                "epi": new["EPI"].astype(float),
                                "lr": new["LR"].astype(float),
                                "acq_r": new["AcqR"].astype(float),
                            }
                        )
                        result = services.update_batch_assumptions(
                            batch_b["batch_id"], payload
                        )
                        run_result = result["run"]
                        if run_result.status == "SUCCESS":
                            ui_common.flash(
                                "success",
                                f"Saved {changed_cells} changed cell(s) across "
                                f"{result['saved_rows']} assumption row(s) for "
                                f"{result['batch_name']} and recalculated it. {run_result.message}",
                            )
                        else:
                            ui_common.flash(
                                "warning",
                                f"Saved assumptions for {result['batch_name']}, but "
                                f"recalculation failed: {run_result.message}",
                            )
                        st.rerun()
                except ValueError as exc:
                    st.error(str(exc))
                except Exception as exc:  # noqa: BLE001 - surface DB errors
                    st.error(f"Could not save assumptions: {exc}")

    # ------------------------------------------------------------------
    # 2. Comparison table: EPI, LR, AcqR by UY (Batch A / Batch B / Delta)
    # ------------------------------------------------------------------
    with st.container(border=True):
        st.subheader("2 · Assumption comparison — Batch A vs Batch B")
        st.markdown(
            f"**Batch A** = {batch_a['batch_name']} &nbsp;·&nbsp; "
            f"**Batch B** = {batch_b['batch_name']} &nbsp;·&nbsp; "
            "**Delta** = Batch B − Batch A",
            unsafe_allow_html=True,
        )
        st.caption(
            "Rows are underwriting years. EPI is summed over UQ and the selected LOBs; LR and "
            "AcqR are weighted by EPI. Rate deltas are in percentage points (pp)."
        )

        agg_a = services.aggregate_uy_metrics(
            services.filter_by_dims(
                services.get_ads_uy([batch_a["batch_id"]]), filters
            )
        )
        agg_b = services.aggregate_uy_metrics(
            services.filter_by_dims(
                services.get_ads_uy([batch_b["batch_id"]]), filters
            )
        )
        table = _comparison_table(agg_a, agg_b)
        if table.empty:
            st.info(
                "No calculated UY results are available for the selected batches and filters. "
                "Run calculation on the Data Management page, or widen the sidebar filters."
            )
        else:
            ui_tables.render_styled_table(
                table, _comparison_formatters(), label_col="UY"
            )
