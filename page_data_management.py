"""Page 3 · Data Management: template download, upload inputs, run engine, run log."""
from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

import excel_io
import services
from main import run_all, run_batch
from services import parse_batch_key
from ui_common import (
    batch_options,
    default_batch_key,
    fmt_ts_full,
    invalidate_data,
    is_blank,
    load_dimensions,
    page_header,
    query,
    set_flash,
    sync_multi,
    sync_select,
)

BLANK_TEMPLATE = "Blank (headers only)"


def _render_outcomes(outcomes: list[dict[str, Any]]) -> None:
    st.markdown("##### Latest engine run")
    for outcome in outcomes:
        label = f"{outcome['valuation_quarter']} R{outcome['valuation_round']}"
        status = outcome.get("status")
        if status == "SUCCESS":
            st.success(
                f"**{label} — SUCCESS** (run {outcome.get('run_id')}, "
                f"{outcome.get('duration_ms', 0):,} ms)  \n{outcome.get('message', '')}"
            )
            cols = st.columns(4)
            cols[0].metric("Rows read", f"{int(outcome.get('rows_read') or 0):,}")
            cols[1].metric("Rows written", f"{int(outcome.get('rows_written') or 0):,}")
            cols[2].metric("UY rows", f"{int(outcome.get('uy_rows') or 0):,}")
            cols[3].metric("FY rows", f"{int(outcome.get('fy_rows') or 0):,}")
        else:
            st.error(
                f"**{label} — FAILED** (run {outcome.get('run_id')}, "
                f"{outcome.get('duration_ms', 0):,} ms)  \n{outcome.get('message', '')}"
            )
        for warning in outcome.get("warnings") or []:
            st.warning(warning)


def render(batches: pd.DataFrame) -> None:
    page_header(
        "Data Management",
        "Download an input template, upload ODS inputs, run the Python calculation engine and review the run log.",
    )
    keys, labels = batch_options(batches)
    tab_template, tab_upload, tab_run, tab_log = st.tabs(
        ["📥 Download template", "📤 Upload inputs", "⚙️ Run calculation", "📜 Run log"]
    )

    # ---- Download template ---------------------------------------------
    with tab_template:
        st.markdown("##### Build an input template")
        st.write(
            "The workbook mirrors the three ODS input tables. Pick an existing "
            "batch to prefill the template with its current inputs, or choose a "
            "blank template to start from headers only."
        )
        template_options = keys + [BLANK_TEMPLATE]
        sync_select("tpl_choice", template_options)
        if "tpl_choice" not in st.session_state:
            st.session_state["tpl_choice"] = (
                default_batch_key(keys) if keys else BLANK_TEMPLATE
            )
        template_choice = st.selectbox(
            "Template contents",
            template_options,
            key="tpl_choice",
            format_func=lambda k: labels.get(k, k),
        )
        if template_choice == BLANK_TEMPLATE:
            content = excel_io.build_template(None, None, None)
            file_name = "business_plan_template_blank.xlsx"
            caption = (
                "Blank template: headers only for ods_lob, ods_data_nb and "
                "ods_pattern, plus validation rules and instructions."
            )
        else:
            tq, tr = parse_batch_key(template_choice)
            lobs_df = services.export_lob()
            data_df = services.export_data_nb(tq, tr)
            pattern_df = services.export_pattern(tq, tr)
            content = excel_io.build_template(lobs_df, data_df, pattern_df)
            file_name = f"business_plan_template_{tq}_R{tr}.xlsx"
            caption = (
                f"Prefilled from {labels.get(template_choice, template_choice)}: "
                f"{len(lobs_df):,} LOB row(s), {len(data_df):,} assumption row(s), "
                f"{len(pattern_df):,} pattern row(s)."
            )
        st.download_button(
            "Download Excel template",
            data=content,
            file_name=file_name,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            type="primary",
            width="stretch",
            key="tpl_download",
        )
        st.caption(caption)

    # ---- Upload inputs --------------------------------------------------
    with tab_upload:
        st.markdown("##### Upload ODS inputs")
        st.caption(
            "Select the target batch, then upload a workbook built from the "
            "template. ods_lob rows are upserted by bp_code; ods_data_nb and "
            "ods_pattern sheets replace the target batch's rows for those sheets."
        )
        if not keys:
            st.info("No batches exist. Create one on Batch Administration first.")
        else:
            sync_select("upload_target", keys)
            if "upload_target" not in st.session_state:
                st.session_state["upload_target"] = default_batch_key(keys)
            target_key = st.selectbox(
                "Target batch",
                keys,
                key="upload_target",
                format_func=lambda k: labels.get(k, k),
            )
            tq, tr = parse_batch_key(target_key)
            up_ver = int(st.session_state.get("upload_version", 0))
            uploaded = st.file_uploader(
                "Input workbook (.xlsx)",
                type=["xlsx"],
                key=f"uploader_{up_ver}",
                help="Use the template from the Download template tab.",
            )
            recalc_after = st.checkbox(
                "Run calculation for the target batch after upload",
                value=True,
                key=f"upload_recalc_{up_ver}",
            )
            if uploaded is not None:
                dims = load_dimensions()
                known_codes = (
                    set(dims["bp_code"].astype(str).tolist()) if not dims.empty else set()
                )
                parsed = excel_io.parse_upload(
                    uploaded.getvalue(), tq, tr, known_codes
                )
                if parsed.errors:
                    st.error(
                        f"Found {len(parsed.errors)} validation issue(s) — fix the "
                        "workbook and upload it again:"
                    )
                    for error in parsed.errors:
                        st.markdown(f"- {error}")
                if parsed.warnings:
                    st.warning("Warnings:")
                    for warning in parsed.warnings:
                        st.markdown(f"- {warning}")

                previews: list[tuple[str, pd.DataFrame]] = []
                if parsed.has_lob:
                    previews.append(("ods_lob", parsed.lob))
                if parsed.has_data:
                    previews.append(("ods_data_nb", parsed.data_nb))
                if parsed.has_pattern:
                    previews.append(("ods_pattern", parsed.pattern))
                if previews:
                    st.caption("Preview — first 10 rows per sheet:")
                    for name, frame in previews:
                        with st.expander(f"{name} — {len(frame):,} row(s)", expanded=False):
                            if frame.empty:
                                st.info("No parsed rows.")
                            else:
                                st.dataframe(
                                    frame.head(10), hide_index=True, width="stretch"
                                )

                if parsed.ok:
                    st.success(
                        f"Workbook is valid for {labels.get(target_key, target_key)}."
                    )
                    apply_label = (
                        "Apply upload & recalculate"
                        if recalc_after
                        else "Apply upload"
                    )
                    if st.button(
                        apply_label,
                        type="primary",
                        width="stretch",
                        key=f"apply_upload_{up_ver}",
                    ):
                        try:
                            applied = services.apply_upload(parsed, tq, tr)
                            outcome = run_batch(tq, tr) if recalc_after else None
                        except Exception as exc:
                            st.error(f"Upload failed: {exc}")
                        else:
                            invalidate_data()
                            set_flash(
                                "success",
                                f"Upload applied to {labels.get(target_key, target_key)}: "
                                f"{applied['data_rows']:,} assumption row(s), "
                                f"{applied['pattern_rows']:,} pattern row(s), "
                                f"{applied['lob_rows']:,} LOB row(s).",
                            )
                            for warning in applied.get("warnings", []):
                                set_flash("info", warning)
                            if outcome is not None:
                                if outcome.status == "SUCCESS":
                                    set_flash(
                                        "success",
                                        f"Calculation succeeded: {outcome.message}",
                                    )
                                    for warning in outcome.warnings:
                                        set_flash("warning", warning)
                                else:
                                    set_flash(
                                        "error",
                                        "Upload saved, but the calculation failed: "
                                        f"{outcome.message}",
                                    )
                            st.session_state["upload_version"] = up_ver + 1
                            st.rerun()

    # ---- Run calculation ------------------------------------------------
    with tab_run:
        st.markdown("##### Run the calculation engine")
        st.caption(
            "The Python engine reads ODS inputs and writes DWD results for the "
            "selected batch. Every run is recorded in the run log."
        )
        if not keys:
            st.info("No batches exist. Create one on Batch Administration first.")
        else:
            sync_select("run_batch_key", keys)
            if "run_batch_key" not in st.session_state:
                st.session_state["run_batch_key"] = default_batch_key(keys)
            run_key = st.selectbox(
                "Batch to calculate",
                keys,
                key="run_batch_key",
                format_func=lambda k: labels.get(k, k),
            )
            col_one, col_all = st.columns([1.25, 1.0])
            with col_one:
                run_one = st.button(
                    "Run calculation",
                    type="primary",
                    width="stretch",
                    key="run_one_btn",
                )
            with col_all:
                run_every = st.button(
                    "Recalculate all batches",
                    width="stretch",
                    key="run_all_btn",
                )
            if run_one:
                rq, rr = parse_batch_key(run_key)
                outcome = run_batch(rq, rr)
                invalidate_data()
                st.session_state["last_outcomes"] = [outcome.as_dict()]
            if run_every:
                outcomes = run_all()
                invalidate_data()
                st.session_state["last_outcomes"] = [o.as_dict() for o in outcomes]
            outcomes = st.session_state.get("last_outcomes") or []
            if outcomes:
                _render_outcomes(outcomes)
        with st.expander("Calculation formulas and scope"):
            st.markdown(
                """
- **UL** = EPI × LR
- **UAC / EAC** = EPI × AcqR
- **GEP** = EPI × Earned Pattern (by duration quarter DQ)
- **GIL** = GEP × LR
- **GEC** = GEP × AcqR
- **UY Profit** = EPI − UL − UAC
- **FY Profit** = GEP − GIL − GEC

Calendar year and quarter are derived from UY, UQ and DQ: calendar index =
UY × 4 + (UQ − 1) + (DQ − 1). Out of scope for this demo: retro recoveries,
ULAE, discounting, risk margin, written premium and claim payments.
                """
            )

    # ---- Run log --------------------------------------------------------
    with tab_log:
        st.markdown("##### Run log")
        log = query("SELECT * FROM ads_run_log LIMIT 500")
        if log.empty:
            st.info(
                "No runs have been recorded yet. Run the calculation engine or "
                "upload inputs to create log entries."
            )
        else:
            batch_choices = sorted(log["batch_label"].dropna().astype(str).unique().tolist())
            type_choices = sorted(log["run_type"].dropna().astype(str).unique().tolist())
            status_choices = sorted(log["status"].dropna().astype(str).unique().tolist())
            sync_multi("log_filter_batch", batch_choices)
            sync_multi("log_filter_type", type_choices)
            sync_multi("log_filter_status", status_choices)
            c1, c2, c3 = st.columns(3)
            with c1:
                f_batch = st.multiselect(
                    "Batch", batch_choices, key="log_filter_batch", placeholder="All batches"
                )
            with c2:
                f_type = st.multiselect(
                    "Run type", type_choices, key="log_filter_type", placeholder="All types"
                )
            with c3:
                f_status = st.multiselect(
                    "Status", status_choices, key="log_filter_status", placeholder="All statuses"
                )
            view = log.copy()
            if f_batch:
                view = view[view["batch_label"].astype(str).isin(f_batch)]
            if f_type:
                view = view[view["run_type"].astype(str).isin(f_type)]
            if f_status:
                view = view[view["status"].astype(str).isin(f_status)]
            st.caption(
                f"{len(view):,} of {len(log):,} log entries (latest 500 shown)."
            )
            display = pd.DataFrame(
                {
                    "Run": view["run_id"].astype("Int64"),
                    "Batch": view["batch_label"],
                    "Type": view["run_type"],
                    "Status": view["status"].map(
                        {"SUCCESS": "✅ SUCCESS", "FAILED": "❌ FAILED"}
                    ).fillna(view["status"]),
                    "Started": view["started_at"].map(fmt_ts_full),
                    "Duration (ms)": view["duration_ms"].astype("Int64"),
                    "Rows read": view["rows_read"].astype("Int64"),
                    "Rows written": view["rows_written"].astype("Int64"),
                    "LOBs": view["lobs_calculated"].map(
                        lambda v: "—" if is_blank(v) else str(int(v))
                    ),
                    "Message": view["message"].fillna(""),
                    "Warnings": view["warnings"].fillna("—"),
                }
            )
            st.dataframe(
                display,
                hide_index=True,
                width="stretch",
                column_config={
                    "Message": st.column_config.TextColumn(width="large"),
                    "Warnings": st.column_config.TextColumn(width="large"),
                },
            )
