"""Page 3 — Data Management: template, upload, calculation run, run log."""
from __future__ import annotations

import pandas as pd
import streamlit as st

import excel_io
import services
import ui_common
import ui_tables

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def render() -> None:
    ui_common.page_header(
        "Data Management",
        "Download the input template, upload ODS inputs, run the calculation engine and "
        "review the run log.",
    )
    ui_common.show_flash()

    batches = services.list_batches()
    ordered = (
        batches.sort_values(["valuation_quarter", "valuation_round"]).reset_index(drop=True)
        if not batches.empty
        else batches
    )
    ids = [int(b) for b in ordered["batch_id"].tolist()] if not ordered.empty else []
    names = (
        dict(zip(ids, ordered["batch_name"].astype(str).tolist())) if not ordered.empty else {}
    )
    existing_names = set(batches["batch_name"].astype(str).tolist()) if not batches.empty else set()

    # ------------------------------------------------------------------
    # 1. Download template
    # ------------------------------------------------------------------
    with st.container(border=True):
        st.subheader("1 · Download template")
        st.caption(
            "The Excel template contains Instructions, ods_lob, ods_data_nb and ods_pattern sheets. "
            "Download a blank template (data sheets with headers only) or prefill it from an existing batch."
        )
        source_options = [0] + ids
        source_labels = {0: "Blank template (headers only)"}
        source_labels.update({i: f"Prefilled from {names[i]}" for i in ids})
        default_source = ids[-1] if ids else 0
        if st.session_state.get("template_source") not in source_options:
            st.session_state["template_source"] = default_source

        source_id = st.selectbox(
            "Template content",
            options=source_options,
            key="template_source",
            format_func=lambda i: source_labels.get(i, str(i)),
        )
        try:
            template_bytes = excel_io.build_template(None if source_id == 0 else int(source_id))
        except Exception as exc:  # noqa: BLE001
            st.error(f"Could not build the template: {exc}")
        else:
            st.download_button(
                "Download Excel template",
                data=template_bytes,
                file_name="business_plan_input_template.xlsx",
                mime=XLSX_MIME,
                key="download_template_btn",
            )

    # ------------------------------------------------------------------
    # 2. Upload inputs
    # ------------------------------------------------------------------
    with st.container(border=True):
        st.subheader("2 · Upload inputs")
        st.caption(
            "Upload a filled .xlsx template. The whole workbook is validated before anything is "
            "written. For the target batch, assumptions (ods_data_nb) and Earned Pattern rows "
            "are replaced; other batches are untouched. LOB rows in ods_lob are inserted or updated."
        )

        upload_nonce = int(st.session_state.get("upload_nonce", 0))
        uploaded = st.file_uploader(
            "Choose an Excel workbook (.xlsx)",
            type=["xlsx"],
            key=f"upload_file_{upload_nonce}",
        )

        parsed: excel_io.ParsedUpload | None = None
        if uploaded is not None:
            try:
                parsed = excel_io.parse_upload(uploaded.getvalue())
            except ValueError as exc:
                st.error(f"Upload rejected: {exc}")
            except Exception as exc:  # noqa: BLE001
                st.error(f"Could not validate the workbook: {exc}")
            else:
                exists = parsed.batch_name in existing_names
                mode = (
                    "existing batch — its ODS assumptions and Earned Pattern will be replaced"
                    if exists
                    else "new batch — it will be created"
                )
                st.markdown(f"**Validated workbook — target batch: {parsed.batch_name}** ({mode})")

                uy_values = parsed.uy_values
                uy_range = (
                    f"{uy_values[0]}–{uy_values[-1]}" if len(uy_values) > 1
                    else (str(uy_values[0]) if uy_values else "—")
                )
                pattern_summary = " · ".join(
                    f"{bp}: {total:.4f}" for bp, total in parsed.pattern_sums.items()
                )
                c1, c2, c3, c4, c5 = st.columns(5)
                c1.metric("LOB codes", ", ".join(parsed.bp_codes))
                c2.metric("UY range", uy_range)
                c3.metric("Assumption rows", f"{len(parsed.data_nb_df):,}")
                c4.metric("Earned Pattern rows", f"{len(parsed.pattern_df):,}")
                c5.metric("Pattern sum", pattern_summary if len(pattern_summary) <= 28 else "see preview")

                for warning in parsed.warnings:
                    st.warning(warning)

                with st.expander("Preview validated data"):
                    data_preview = parsed.data_nb_df.rename(
                        columns={
                            "valuation_quarter": "valuation_quarter",
                            "valuation_round": "valuation_round",
                            "bp_code": "bp_code",
                            "assumption_type": "assumption_type",
                            "uy": "UY",
                            "uq": "UQ",
                            "in_value": "in_value",
                        }
                    )
                    st.markdown("**ods_data_nb**")
                    st.dataframe(data_preview, hide_index=True, width="stretch")
                    pattern_preview = parsed.pattern_df.rename(
                        columns={
                            "valuation_quarter": "valuation_quarter",
                            "valuation_round": "valuation_round",
                            "bp_code": "bp_code",
                            "assumption_type": "assumption_type",
                            "ri_basis": "ri_basis",
                            "dq": "DQ",
                            "in_value": "in_value",
                        }
                    )
                    st.markdown("**ods_pattern (Earned Pattern rows)**")
                    st.dataframe(pattern_preview, hide_index=True, width="stretch")

                if st.button(
                    f"Upload inputs for {parsed.batch_name}",
                    type="primary",
                    key="upload_inputs_btn",
                ):
                    try:
                        result = services.upload_inputs(parsed)
                    except Exception as exc:  # noqa: BLE001
                        st.error(f"Upload failed and nothing was written: {exc}")
                    else:
                        verb = "Created" if result["created"] else "Updated"
                        lob_note = (
                            f" {result['lob_rows_upserted']} LOB master row(s) inserted/updated."
                            if result["lob_rows_upserted"]
                            else ""
                        )
                        ui_common.flash(
                            "success",
                            f"{verb} {result['batch_name']}: replaced {result['data_rows']} "
                            f"assumption rows and {result['pattern_rows']} Earned Pattern rows."
                            f"{lob_note} Now run the calculation in step 3 to refresh results.",
                        )
                        st.session_state["upload_nonce"] = upload_nonce + 1
                        st.session_state["calc_batch_sel"] = result["batch_id"]
                        st.rerun()

    # ------------------------------------------------------------------
    # 3. Run calculation
    # ------------------------------------------------------------------
    with st.container(border=True):
        st.subheader("3 · Run calculation")
        st.caption(
            "Runs the engine over every LOB in the selected batch: UY basis (UL, EAC, UY Profit) "
            "and FY basis (GEP, GIL, GEC, FY Profit). Existing DWD results for the batch are "
            "overwritten and a run log entry is written."
        )
        if not ids:
            st.info("No batches available. Upload inputs in step 2 to create the first batch.")
        else:
            calc_options = [0] + ids
            calc_labels = {0: "All batches"}
            calc_labels.update(names)
            pending = ordered[ordered["calc_status"] != "Calculated"]["batch_id"].tolist()
            default_calc = int(pending[0]) if pending else ids[-1]
            if st.session_state.get("calc_batch_sel") not in calc_options:
                st.session_state["calc_batch_sel"] = default_calc

            selected_batch = st.selectbox(
                "Batch to calculate",
                options=calc_options,
                key="calc_batch_sel",
                format_func=lambda i: calc_labels.get(i, str(i)),
            )
            if selected_batch != 0:
                row = ordered[ordered["batch_id"] == selected_batch].iloc[0]
                st.caption(
                    f"Status of {row['batch_name']}: {row['calc_status']} · "
                    f"last calculated {ui_common.format_ts(row['last_run_at'])}"
                )
            else:
                st.caption(f"{len(ids)} batch(es) will be calculated one after another.")

            if st.button("Run calculation", type="primary", key="run_calc_btn"):
                try:
                    results = services.run_calculation(
                        None if selected_batch == 0 else int(selected_batch)
                    )
                except Exception as exc:  # noqa: BLE001
                    st.error(f"Could not run calculation: {exc}")
                else:
                    if not results:
                        st.info("No batches to calculate.")
                    else:
                        ok = [r for r in results if r.status == "SUCCESS"]
                        failed = [r for r in results if r.status != "SUCCESS"]
                        if not failed:
                            detail = "; ".join(
                                f"{r.batch_name}: {r.message}" for r in ok
                            )
                            ui_common.flash(
                                "success",
                                f"Calculation completed for {len(ok)} batch(es). {detail}",
                            )
                        else:
                            parts = [
                                f"{r.batch_name} failed — {r.message}" for r in failed
                            ] + [
                                f"{r.batch_name} succeeded — {r.rows_written} DWD rows"
                                for r in ok
                            ]
                            ui_common.flash(
                                "error" if not ok else "warning",
                                f"Calculation finished with {len(failed)} failure(s). "
                                + " | ".join(parts),
                            )
                        st.rerun()

    # ------------------------------------------------------------------
    # 4. Run log
    # ------------------------------------------------------------------
    st.subheader("4 · Run log")
    try:
        log = services.get_run_log(50)
    except Exception as exc:  # noqa: BLE001
        st.error(f"Could not load the run log: {exc}")
        return

    if log.empty:
        st.info("No calculation runs yet.")
        return

    display = pd.DataFrame(
        {
            "Run": log["run_id"].astype(int),
            "Batch": log["batch_name"].fillna("—").astype(str),
            "Type": log["run_type"].astype(str),
            "Status": log["status"].astype(str),
            "Started": log["started_at"].map(ui_common.format_ts),
            "Finished": log["finished_at"].map(ui_common.format_ts),
            "Duration": log["duration_s"].map(ui_tables.fmt_duration),
            "LOBs": log["lobs_processed"].astype(int),
            "Rows written": log["rows_written"].astype(int),
            "Message": log["message"].fillna("").astype(str),
        }
    )
    st.dataframe(
        display,
        hide_index=True,
        width="stretch",
        column_config={
            "Message": st.column_config.TextColumn("Message", width="large"),
        },
    )
    st.caption("Showing the latest 50 calculation runs (newest first).")
