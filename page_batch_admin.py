"""Page 1 · Batch Administration: create/copy batches, delete batches, summary."""
from __future__ import annotations

import pandas as pd
import streamlit as st

import services
from main import run_batch
from services import NO_COPY_LABEL, format_batch_label, parse_batch_key
from ui_common import (
    batch_options,
    default_batch_key,
    fmt_copied_from,
    fmt_int_range,
    fmt_last_run,
    fmt_ts,
    invalidate_data,
    is_blank,
    load_dimensions,
    money,
    page_header,
    render_kpi,
    set_flash,
    sync_select,
)

NEW_QUARTER = "New quarter…"


def render(batches: pd.DataFrame) -> None:
    page_header(
        "Batch Administration",
        "Create and copy valuation batches, retire old ones, and monitor the current plan book.",
    )
    keys, labels = batch_options(batches)
    dims = load_dimensions()

    latest = batches.iloc[-1].to_dict() if not batches.empty else {}
    render_kpi(
        [
            ("Valuation batches", f"{len(keys)}"),
            ("Lines of business", f"{len(dims)}"),
            ("Latest batch", str(latest.get("batch_label", "—"))),
            ("Latest total EPI", money(latest.get("total_epi", 0.0))),
            ("Latest UY profit", money(latest.get("total_uy_profit", 0.0))),
        ]
    )

    st.markdown("#### Current batches")
    if batches.empty:
        st.info("No batches exist yet. Create one below.")
    else:
        rows = []
        for rec in batches.to_dict("records"):
            rows.append(
                {
                    "Batch": format_batch_label(rec),
                    "Created": fmt_ts(rec.get("created_at")),
                    "Copied from": fmt_copied_from(rec),
                    "LOBs": int(rec.get("lob_count") or 0),
                    "Inputs": int(rec.get("input_rows") or 0),
                    "Patterns": int(rec.get("pattern_rows") or 0),
                    "UY": fmt_int_range(rec.get("min_uy"), rec.get("max_uy")),
                    "FY": fmt_int_range(rec.get("min_fy"), rec.get("max_fy")),
                    "Total EPI": float(rec.get("total_epi") or 0.0),
                    "UY Profit": float(rec.get("total_uy_profit") or 0.0),
                    "Total GEP": float(rec.get("total_gep") or 0.0),
                    "FY Profit": float(rec.get("total_fy_profit") or 0.0),
                    "Last calculation": fmt_last_run(
                        rec.get("last_run_status"), rec.get("last_run_at")
                    ),
                }
            )
        summary = pd.DataFrame(rows)
        st.dataframe(
            summary,
            hide_index=True,
            width="stretch",
            column_config={
                "LOBs": st.column_config.NumberColumn(format="%d"),
                "Inputs": st.column_config.NumberColumn(format="%d"),
                "Patterns": st.column_config.NumberColumn(format="%d"),
                "Total EPI": st.column_config.NumberColumn(format="%.2f"),
                "UY Profit": st.column_config.NumberColumn(format="%.2f"),
                "Total GEP": st.column_config.NumberColumn(format="%.2f"),
                "FY Profit": st.column_config.NumberColumn(format="%.2f"),
            },
        )
        warned = [
            rec
            for rec in batches.to_dict("records")
            if not is_blank(rec.get("last_run_warnings"))
        ]
        if warned:
            with st.expander("⚠️ Data-quality warnings from the latest calculations"):
                for rec in warned:
                    st.warning(
                        f"**{format_batch_label(rec)}** — {rec['last_run_warnings']}"
                    )

    left, right = st.columns([1.15, 1.0], gap="large")

    # ---- Create ---------------------------------------------------------
    with left:
        st.markdown("#### Create a new batch")
        version = int(st.session_state.get("admin_form_version", 0))
        existing_quarters = (
            sorted(batches["valuation_quarter"].astype(str).unique().tolist())
            if not batches.empty
            else []
        )
        quarter_options = existing_quarters + [NEW_QUARTER]
        q_choice_key = f"cb_qchoice_{version}"
        sync_select(q_choice_key, quarter_options)
        if q_choice_key not in st.session_state:
            st.session_state[q_choice_key] = (
                existing_quarters[-1] if existing_quarters else NEW_QUARTER
            )
        quarter_choice = st.selectbox(
            "Valuation quarter",
            quarter_options,
            key=q_choice_key,
            help="Pick an existing quarter to add a new round, or create a new quarter.",
        )

        if quarter_choice == NEW_QUARTER:
            q_text = st.text_input(
                "New quarter (YYYYQn)",
                value="",
                placeholder="e.g. 2027Q1",
                key=f"cb_newq_{version}",
            )
            round_val = st.number_input(
                "Valuation round",
                min_value=1,
                step=1,
                value=1,
                key=f"cb_newr_{version}",
            )
        else:
            q_text = quarter_choice
            same_quarter = batches[
                batches["valuation_quarter"].astype(str) == quarter_choice
            ]
            max_round = (
                int(same_quarter["valuation_round"].astype(int).max())
                if not same_quarter.empty
                else 0
            )
            rounds_text = ", ".join(
                str(int(v))
                for v in sorted(same_quarter["valuation_round"].astype(int).unique())
            )
            st.caption(f"Existing round(s) for {quarter_choice}: {rounds_text}.")
            round_key = f"cb_r_{version}_{quarter_choice}"
            if round_key not in st.session_state:
                st.session_state[round_key] = max_round + 1
            round_val = st.number_input(
                "Valuation round",
                min_value=max_round + 1,
                step=1,
                key=round_key,
            )

        copy_options = keys + [NO_COPY_LABEL]
        copy_key = f"cb_copy_{version}"
        sync_select(copy_key, copy_options)
        if copy_key not in st.session_state:
            st.session_state[copy_key] = keys[-1] if keys else NO_COPY_LABEL
        copy_from = st.selectbox(
            "Copy inputs from",
            copy_options,
            key=copy_key,
            format_func=lambda k: labels.get(k, k),
            help="Assumption and pattern rows are copied from the source batch. "
            "LOB dimensions are shared.",
        )
        new_name = st.text_input(
            "Batch name (optional)",
            value="",
            placeholder="e.g. Plan v2",
            key=f"cb_name_{version}",
        )
        new_desc = st.text_input(
            "Description (optional)",
            value="",
            placeholder="What changed in this batch?",
            key=f"cb_desc_{version}",
        )
        if st.button(
            "Create batch",
            type="primary",
            width="stretch",
            key=f"cb_create_{version}",
        ):
            try:
                created = services.create_batch(
                    q_text,
                    int(round_val),
                    copy_from=copy_from,
                    batch_name=new_name,
                    description=new_desc,
                    created_by="streamlit",
                )
            except ValueError as exc:
                st.error(str(exc))
            else:
                new_key = created["batch_key"]
                new_label = f"{created['valuation_quarter']} R{created['valuation_round']}"
                if created["copied_data_rows"] > 0:
                    outcome = run_batch(
                        created["valuation_quarter"], created["valuation_round"]
                    )
                    if outcome.status == "SUCCESS":
                        set_flash(
                            "success",
                            f"Created batch {new_label} from the source batch and "
                            f"calculated {outcome.lobs_calculated} LOB(s) "
                            f"({outcome.rows_written} result rows).",
                        )
                        for warning in outcome.warnings:
                            set_flash("warning", warning)
                    else:
                        set_flash(
                            "warning",
                            f"Batch {new_label} was created, but the automatic "
                            f"calculation failed: {outcome.message}",
                        )
                else:
                    set_flash(
                        "success",
                        f"Created batch {new_label}. Upload inputs or edit "
                        f"assumptions before running the calculation.",
                    )
                invalidate_data()
                old_b = st.session_state.get("batch_b")
                if old_b and old_b != new_key:
                    st.session_state["batch_a"] = old_b
                st.session_state["batch_b"] = new_key
                st.session_state["admin_form_version"] = version + 1
                st.rerun()

    # ---- Delete ---------------------------------------------------------
    with right:
        st.markdown("#### Delete a batch")
        if not keys:
            st.info("There are no batches to delete.")
        elif len(keys) <= 1:
            st.info(
                "At least one batch must remain. Create another batch before "
                "deleting this one."
            )
        else:
            del_version = int(st.session_state.get("admin_delete_version", 0))
            del_key_name = f"del_batch_{del_version}"
            sync_select(del_key_name, keys)
            if del_key_name not in st.session_state:
                st.session_state[del_key_name] = default_batch_key(keys)
            del_key = st.selectbox(
                "Batch to delete",
                keys,
                key=del_key_name,
                format_func=lambda k: labels.get(k, k),
            )
            confirmed = st.checkbox(
                "I understand this permanently deletes the batch's inputs, "
                "results and outputs.",
                key=f"del_confirm_{del_version}",
            )
            if st.button(
                "Delete batch",
                disabled=not confirmed,
                width="stretch",
                key=f"del_btn_{del_version}",
            ):
                tq, tr = parse_batch_key(del_key)
                try:
                    services.delete_batch(tq, tr)
                except Exception as exc:
                    st.error(str(exc))
                else:
                    for state_key in ("batch_a", "batch_b"):
                        if st.session_state.get(state_key) == del_key:
                            st.session_state.pop(state_key, None)
                    invalidate_data()
                    set_flash("success", f"Deleted batch {labels.get(del_key, del_key)}.")
                    st.session_state["admin_delete_version"] = del_version + 1
                    st.rerun()
