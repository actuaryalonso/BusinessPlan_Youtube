"""Page 2 — Business Plan: update Batch B assumptions and compare with Batch A."""
from __future__ import annotations

import numpy as np
import pandas as pd
import streamlit as st

import config
import db
import services
import ui_common as ui
import ui_tables as tables


def _editor_frame(detail: pd.DataFrame) -> pd.DataFrame:
    """Wide editable frame (EPI, LR %, AcqR %) from long assumption detail rows."""
    pivot = (
        detail.pivot_table(
            index=["bp_code", "UY", "UQ"],
            columns="assumption_type",
            values="in_value",
            aggfunc="first",
        )
        .reset_index()
        .sort_values(["bp_code", "UY", "UQ"])
        .reset_index(drop=True)
    )
    for measure in config.ASSUMPTION_TYPES:
        if measure not in pivot.columns:
            pivot[measure] = float("nan")
    return pd.DataFrame(
        {
            "bp_code": pivot["bp_code"].astype(str),
            "UY": pivot["UY"].astype(int),
            "UQ": pivot["UQ"].astype(int),
            "EPI": pd.to_numeric(pivot["EPI"], errors="coerce").astype(float),
            "LR (%)": pd.to_numeric(pivot["LR"], errors="coerce").astype(float) * 100.0,
            "AcqR (%)": pd.to_numeric(pivot["AcqR"], errors="coerce").astype(float) * 100.0,
        }
    )


def _compare_editor(original: pd.DataFrame, edited: pd.DataFrame) -> tuple[bool, str | None]:
    """Return (has_changes, blocking_message) for the edited assumption grid."""
    has_changes = False
    for col in ("EPI", "LR (%)", "AcqR (%)"):
        before = pd.to_numeric(original[col], errors="coerce").astype(float)
        after = pd.to_numeric(edited[col], errors="coerce").astype(float)
        if after.isna().any():
            return True, f"'{col}' contains a blank or non-numeric value. Enter a number or discard the edit."
        if not np.allclose(before.to_numpy(), after.to_numpy(), rtol=0.0, atol=1e-9, equal_nan=True):
            has_changes = True
    return has_changes, None


def _weighted(matrix: pd.DataFrame, measure: str) -> float:
    epi = float(matrix["EPI"].sum())
    if epi == 0.0:
        return 0.0
    return float((matrix["EPI"] * matrix[measure]).sum() / epi)


def render(filters: dict[str, list[str]] | None = None) -> None:
    ui.page_header("business_plan")
    batches = services.get_batch_summary()
    selected = ui.select_batches(batches, key_prefix="bp")
    if selected is None:
        return
    batch_a, batch_b = selected
    a_id, b_id = int(batch_a["batch_id"]), int(batch_b["batch_id"])
    a_name, b_name = str(batch_a["batch_name"]), str(batch_b["batch_name"])
    filters = filters or {}

    detail_a = ui.apply_filters(services.get_assumption_detail(a_id), filters)
    detail_b = ui.apply_filters(services.get_assumption_detail(b_id), filters)
    mat_a = tables.aggregate_assumption_matrix(detail_a)
    mat_b = tables.aggregate_assumption_matrix(detail_b)

    # ------------------------------------------------------------------
    # 1. Assumption update for Batch B
    # ------------------------------------------------------------------
    ui.section_header(
        "Update Batch B assumptions",
        f"Edit EPI (USD 000), LR (%) and AcqR (%) for '{b_name}'. Saving writes to Batch B's "
        "snapshot (not ODS) and recalculates Batch B immediately.",
    )
    if detail_b.empty:
        st.info(
            "No new-business assumptions for Batch B match the current sidebar filters. "
            "Adjust the filters or choose another batch."
        )
    else:
        editor_df = _editor_frame(detail_b)
        editor_key = f"bp_editor_b_{b_id}"
        with st.container(border=True):
            edited_df = st.data_editor(
                editor_df,
                key=editor_key,
                hide_index=True,
                width="stretch",
                disabled=["bp_code", "UY", "UQ"],
                num_rows="fixed",
                column_config={
                    "bp_code": st.column_config.TextColumn("bp_code", help="Line of business code."),
                    "UY": st.column_config.NumberColumn("UY", format="%d", help="Underwriting year."),
                    "UQ": st.column_config.NumberColumn("UQ", format="%d", help="Underwriting quarter (1–4)."),
                    "EPI": st.column_config.NumberColumn(
                        "EPI", format="%.1f", min_value=0.0, step=1.0,
                        help="Earned / planned premium, USD 000.",
                    ),
                    "LR (%)": st.column_config.NumberColumn(
                        "LR (%)", format="%.2f", min_value=0.0, max_value=200.0, step=1.0,
                        help="Loss ratio in percent (50.0 = 0.50).",
                    ),
                    "AcqR (%)": st.column_config.NumberColumn(
                        "AcqR (%)", format="%.2f", min_value=0.0, max_value=100.0, step=1.0,
                        help="Acquisition cost ratio in percent (20.0 = 0.20).",
                    ),
                },
            )
            has_changes, blocking = _compare_editor(editor_df, edited_df)
            btn_cols = st.columns([1.55, 1.0, 3.2])
            with btn_cols[0]:
                save_clicked = st.button(
                    "Save & recalculate Batch B",
                    type="primary",
                    key=f"bp_save_b_{b_id}",
                    disabled=not has_changes,
                    width="stretch",
                )
            with btn_cols[1]:
                reset_clicked = st.button(
                    "Discard edits",
                    key=f"bp_reset_b_{b_id}",
                    disabled=not has_changes,
                    width="stretch",
                )
            with btn_cols[2]:
                if has_changes:
                    st.caption("Unsaved edits — save to write them to Batch B and refresh all results.")
                else:
                    st.caption(
                        f"{len(editor_df)} cohort row(s) loaded from Batch B's snapshot. "
                        "Only EPI, LR (%) and AcqR (%) are editable."
                    )
            if reset_clicked:
                st.session_state.pop(editor_key, None)
                st.rerun()
            if save_clicked:
                if blocking:
                    st.error(blocking)
                else:
                    updates = pd.DataFrame(
                        {
                            "bp_code": edited_df["bp_code"].astype(str),
                            "UY": edited_df["UY"].astype(int),
                            "UQ": edited_df["UQ"].astype(int),
                            "EPI": edited_df["EPI"].astype(float),
                            "LR": edited_df["LR (%)"].astype(float) / 100.0,
                            "AcqR": edited_df["AcqR (%)"].astype(float) / 100.0,
                        }
                    )
                    try:
                        summary = services.update_batch_assumptions(b_id, updates, trigger="Business Plan")
                    except services.ServiceError as exc:
                        st.error(str(exc))
                    except Exception as exc:
                        st.error("Could not save assumptions: " + db.sanitize_error(exc))
                    else:
                        # Keep the editor widget mounted after saving (its edited values now
                        # match the freshly read snapshot); unmounting it would trigger an
                        # extra frontend rerun that clears the flash message.
                        if summary.ok:
                            ui.set_flash(
                                "success",
                                f"Saved {len(updates)} cohort row(s) to '{b_name}' and recalculated — "
                                f"{summary.lobs_processed} LOB(s) processed, {summary.n_rows_uy} UY rows, "
                                f"{summary.n_rows_fy} FY rows. Pages 4 and 5 now reflect the update.",
                            )
                        else:
                            ui.set_flash(
                                "warning",
                                f"Saved assumptions to '{b_name}', but the recalculation did not produce "
                                f"results: {summary.message}",
                            )
                        st.rerun()

    # ------------------------------------------------------------------
    # 2. Comparison: Batch A, Batch B, Delta (B - A)
    # ------------------------------------------------------------------
    st.write("")
    ui.section_header(
        "Assumption comparison — Batch A vs Batch B",
        "Rows indexed by underwriting year (UY) and quarter (UQ); columns ordered "
        "Batch A, Batch B, Delta (B−A) for EPI, LR and AcqR.",
    )
    if mat_a.empty and mat_b.empty:
        st.info("No assumptions to compare for the current batch and sidebar filter selection.")
        return

    same = a_id == b_id
    epi_a, epi_b = float(mat_a["EPI"].sum()), float(mat_b["EPI"].sum())
    lr_a, lr_b = _weighted(mat_a, "LR"), _weighted(mat_b, "LR")
    acq_a, acq_b = _weighted(mat_a, "AcqR"), _weighted(mat_b, "AcqR")

    def _delta(value: float, money: bool, decimals: int = 1) -> tuple[str, bool]:
        """Signed delta text plus a 'no change' flag for neutral styling."""
        step = 0.5 * 10 ** (-decimals)
        scaled = float(value) if money else float(value) * 100.0
        if same or abs(scaled) < step:
            return ("0.0" if money else "0.0 pp"), True
        return (ui.fmt_money(value, signed=True) if money else ui.fmt_pp(value)), False

    epi_delta, epi_zero = _delta(epi_b - epi_a, money=True)
    lr_delta, lr_zero = _delta(lr_b - lr_a, money=False)
    acq_delta, acq_zero = _delta(acq_b - acq_a, money=False)
    ui.metric_row(
        [
            {
                "label": f"Total EPI · {b_name}",
                "value": ui.fmt_money(epi_b),
                "delta": epi_delta,
                "delta_color": "off" if epi_zero else "normal",
                "delta_arrow": "off" if epi_zero else "auto",
                "help": f"Batch B total EPI in USD 000; delta is {b_name} minus {a_name}.",
            },
            {
                "label": f"EPI-weighted LR · {b_name}",
                "value": ui.fmt_pct(lr_b),
                "delta": lr_delta,
                "delta_color": "off" if lr_zero else "inverse",
                "delta_arrow": "off" if lr_zero else "auto",
                "help": "Loss ratio weighted by EPI across the filtered cohorts; delta vs Batch A in percentage points.",
            },
            {
                "label": f"EPI-weighted AcqR · {b_name}",
                "value": ui.fmt_pct(acq_b),
                "delta": acq_delta,
                "delta_color": "off" if acq_zero else "inverse",
                "delta_arrow": "off" if acq_zero else "auto",
                "help": "Acquisition cost ratio weighted by EPI across the filtered cohorts; delta vs Batch A in percentage points.",
            },
        ]
    )
    st.dataframe(tables.build_assumption_comparison(mat_a, mat_b), width="stretch")
    ui.unit_note(
        "EPI in USD 000 · LR and AcqR in % · Delta (B−A) for LR and AcqR is in percentage points (pp). "
        "Where several LOBs are selected, LR and AcqR are EPI-weighted at each UY/UQ."
    )
