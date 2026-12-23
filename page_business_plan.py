"""Page 2 · Business Plan: edit Batch B assumptions, compare EPI/LR/AcqR by UY."""
from __future__ import annotations

import math
from typing import Any

import pandas as pd
import streamlit as st

import services
from main import run_batch
from services import parse_batch_key
from ui_common import (
    A_LABEL,
    B_LABEL,
    DELTA_LABEL,
    batch_options,
    filter_result,
    filtered_bp_codes,
    invalidate_data,
    is_blank,
    load_dimensions,
    load_uy_result,
    page_header,
    render_batch_selectors,
    render_context,
    set_flash,
    sync_multi,
)
from ui_tables import (
    aggregate_uy_inputs,
    build_uy_input_comparison,
    style_table,
)


def _diff_edits(
    original: pd.DataFrame, edited: pd.DataFrame
) -> tuple[list[dict[str, Any]], list[str]]:
    changes: list[dict[str, Any]] = []
    invalid: list[str] = []
    if edited is None or len(edited) != len(original):
        return changes, ["The editor returned an unexpected number of rows; refresh the page."]
    for i in range(len(original)):
        bp_code = str(original.at[i, "bp_code"])
        uy = int(original.at[i, "uy"])
        uq = int(original.at[i, "uq"])
        for field in ("EPI", "LR", "AcqR"):
            old_raw = original.at[i, field]
            new_raw = edited.iloc[i][field]
            try:
                old = float(old_raw)
            except (TypeError, ValueError):
                old = float("nan")
            if is_blank(new_raw):
                invalid.append(f"{bp_code} UY {uy} Q{uq} {field}: value cannot be blank.")
                continue
            try:
                new = float(new_raw)
            except (TypeError, ValueError):
                invalid.append(f"{bp_code} UY {uy} Q{uq} {field}: value is not numeric.")
                continue
            if not math.isfinite(new) or new < 0:
                invalid.append(
                    f"{bp_code} UY {uy} Q{uq} {field}: must be a finite, non-negative number."
                )
                continue
            if not math.isfinite(old) or abs(new - old) > 1e-12:
                changes.append(
                    {
                        "bp_code": bp_code,
                        "UY": uy,
                        "UQ": uq,
                        "assumption_type": field,
                        "in_value": new,
                    }
                )
    return changes, list(dict.fromkeys(invalid))


def render(
    batches: pd.DataFrame,
    filters: dict[str, list[str]],
) -> None:
    page_header(
        "Business Plan",
        "Refine underwriting assumptions for the current plan and compare them with the prior batch.",
    )
    a_key, b_key = render_batch_selectors(batches)
    if not a_key or not b_key:
        st.info("Create a valuation batch first on Batch Administration.")
        return
    render_context(batches, filters, a_key, b_key)

    _, labels = batch_options(batches)
    qa, ra = parse_batch_key(a_key)
    qb, rb = parse_batch_key(b_key)
    dims = load_dimensions()
    bp_codes = filtered_bp_codes(dims, filters)

    # ---- Assumption update (Batch B) -----------------------------------
    st.markdown("#### Assumption update")
    st.caption(
        f"Editing **Batch B — {labels.get(b_key, b_key)}**. EPI, LR and AcqR "
        "are entered as decimals (LR 0.60 = 60 %, AcqR 0.20 = 20 %). Saving "
        "writes to ODS and recalculates Batch B."
    )
    if not bp_codes:
        st.info("No lines of business match the current portfolio filters.")
    else:
        inputs = services.get_editable_inputs(qb, rb)
        if inputs.empty:
            st.info(
                f"Batch B — {labels.get(b_key, b_key)} — has no assumption rows "
                "to edit. Copy an existing batch or upload inputs first."
            )
        else:
            subset = (
                inputs[inputs["bp_code"].astype(str).isin(bp_codes)]
                .reset_index(drop=True)
            )
            if subset.empty:
                st.info(
                    "Batch B has no assumption rows for the lines of business in "
                    "the current filter."
                )
            else:
                display = subset.rename(
                    columns={"bp_code": "BP Code", "uy": "UY", "uq": "UQ"}
                )[["BP Code", "UY", "UQ", "EPI", "LR", "AcqR"]]
                editor_version = int(st.session_state.get("editor_version", 0))
                sig = abs(hash("|".join(bp_codes)))
                edited = st.data_editor(
                    display,
                    key=f"plan_editor_{qb}_{rb}_{editor_version}_{sig}",
                    hide_index=True,
                    width="stretch",
                    num_rows="fixed",
                    disabled=["BP Code", "UY", "UQ"],
                    column_config={
                        "EPI": st.column_config.NumberColumn(
                            "EPI",
                            min_value=0.0,
                            step=10.0,
                            format="%.2f",
                            help="Estimated Premium Income for the underwriting quarter.",
                        ),
                        "LR": st.column_config.NumberColumn(
                            "LR",
                            min_value=0.0,
                            step=0.01,
                            format="%.3f",
                            help="Loss ratio as a decimal: 0.60 = 60%.",
                        ),
                        "AcqR": st.column_config.NumberColumn(
                            "AcqR",
                            min_value=0.0,
                            step=0.01,
                            format="%.3f",
                            help="Acquisition cost ratio as a decimal: 0.20 = 20%.",
                        ),
                    },
                )
                changes, invalid = _diff_edits(subset, edited)

                button_col, note_col = st.columns([1.05, 2.2])
                with button_col:
                    save_clicked = st.button(
                        "Save changes & recalculate Batch B",
                        type="primary",
                        width="stretch",
                        disabled=(not changes or bool(invalid)),
                        key=f"plan_save_{editor_version}",
                    )
                with note_col:
                    if invalid:
                        st.error(" ".join(invalid))
                    elif changes:
                        st.caption(f"{len(changes)} pending change(s) to Batch B.")
                    else:
                        st.caption(
                            "No changes pending. Edit an EPI, LR or AcqR cell to "
                            "update the plan."
                        )
                if save_clicked:
                    try:
                        services.update_assumptions(qb, rb, changes)
                        outcome = run_batch(qb, rb)
                    except Exception as exc:
                        st.error(f"Could not save the changes: {exc}")
                    else:
                        invalidate_data()
                        if outcome.status == "SUCCESS":
                            set_flash(
                                "success",
                                f"Batch B ({labels.get(b_key, b_key)}) updated and "
                                f"recalculated: {outcome.message}",
                            )
                            for warning in outcome.warnings:
                                set_flash("warning", warning)
                        else:
                            set_flash(
                                "warning",
                                "Assumptions were saved to Batch B, but the "
                                f"recalculation failed: {outcome.message}",
                            )
                        st.session_state["editor_version"] = editor_version + 1
                        st.rerun()

    # ---- Batch comparison ----------------------------------------------
    st.markdown("#### Batch comparison — EPI, LR, AcqR")
    sync_multi("plan_compare_metrics", ["EPI", "LR", "AcqR"])
    if "plan_compare_metrics" not in st.session_state:
        st.session_state["plan_compare_metrics"] = ["EPI", "LR", "AcqR"]
    metrics = st.multiselect(
        "Inputs to compare",
        ["EPI", "LR", "AcqR"],
        key="plan_compare_metrics",
        placeholder="Select inputs",
    )
    if a_key == b_key:
        st.caption(
            "Batch A and Batch B are currently the same; choose a different "
            "batch in the sidebar to see movement."
        )
    if not metrics:
        st.info("Select at least one input to compare.")
        return

    raw_a = filter_result(load_uy_result(qa, ra), filters)
    raw_b = filter_result(load_uy_result(qb, rb), filters)
    if raw_a.empty and raw_b.empty:
        st.info(
            "No calculated results match the current portfolio filters for "
            "Batch A or Batch B. Run the calculation on Data Management."
        )
        return
    if raw_a.empty:
        st.caption(
            f"Batch A ({labels.get(a_key, a_key)}) has no calculated results for "
            "the current filters; its values are shown as zero."
        )
    if raw_b.empty:
        st.caption(
            f"Batch B ({labels.get(b_key, b_key)}) has no calculated results for "
            "the current filters; its values are shown as zero."
        )

    agg_a = aggregate_uy_inputs(raw_a)
    agg_b = aggregate_uy_inputs(raw_b)
    table = build_uy_input_comparison(agg_a, agg_b, metrics)
    fmt: dict[Any, str] = {}
    for metric in metrics:
        if metric == "EPI":
            fmt[(metric, A_LABEL)] = "{:,.2f}"
            fmt[(metric, B_LABEL)] = "{:,.2f}"
            fmt[(metric, DELTA_LABEL)] = "{:+,.2f}"
        else:
            fmt[(metric, A_LABEL)] = "{:.2%}"
            fmt[(metric, B_LABEL)] = "{:.2%}"
            fmt[(metric, DELTA_LABEL)] = "{:+.2%}"
    st.dataframe(style_table(table, fmt), width="stretch")
    st.caption(
        "UY effective LR and AcqR are EPI-weighted across underwriting quarters "
        "and lines of business. Delta = Batch B − Batch A."
    )
