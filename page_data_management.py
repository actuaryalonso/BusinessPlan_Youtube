"""Page 3 — Data Management: templates, ODS upload, engine run and run log."""
from __future__ import annotations

import streamlit as st

import config
import db
import excel_io
import services
import ui_common as ui
import ui_tables as tables

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def render(filters: dict[str, list[str]] | None = None) -> None:
    ui.page_header("data_management")

    ods = services.get_ods_tables()
    batches = services.get_batch_summary()
    n_ready = int((batches["status"] == config.BATCH_READY).sum()) if not batches.empty else 0

    ui.metric_row(
        [
            {"label": "ODS · LOB master rows", "value": f"{len(ods['lob']):,}",
             "help": "Rows in ods_lob."},
            {"label": "ODS · NB assumption rows", "value": f"{len(ods['nb']):,}",
             "help": "Rows in ods_data_nb (EPI, LR, AcqR)."},
            {"label": "ODS · Pattern rows", "value": f"{len(ods['pattern']):,}",
             "help": "Rows in ods_pattern (Written, Earned, Payment)."},
            {"label": "Batches ready", "value": f"{n_ready} / {len(batches)}",
             "help": "Batches whose latest calculation produced results."},
        ]
    )

    # ------------------------------------------------------------------
    # 1. Download template
    # ------------------------------------------------------------------
    st.write("")
    ui.section_header(
        "1 · Download template",
        "Use the blank workbook for a fresh upload, or export the current ODS tables, edit them and upload the result.",
    )
    with st.container(border=True):
        template_bytes = excel_io.build_template_workbook()
        current_bytes = excel_io.build_current_data_workbook(ods["lob"], ods["nb"], ods["pattern"])
        col1, col2 = st.columns(2)
        with col1:
            st.download_button(
                "Download blank template",
                data=template_bytes,
                file_name="ods_template.xlsx",
                mime=XLSX_MIME,
                key="dl_ods_template",
                width="stretch",
            )
        with col2:
            st.download_button(
                "Download current ODS data",
                data=current_bytes,
                file_name="ods_current_inputs.xlsx",
                mime=XLSX_MIME,
                key="dl_ods_current",
                width="stretch",
            )
        st.caption(
            "Workbook sheets: ods_lob, ods_data_nb and ods_pattern, plus an Instructions sheet. "
            "Do not rename the sheets or the header row; leave the database-managed id column out."
        )

    # ------------------------------------------------------------------
    # 2. Upload inputs
    # ------------------------------------------------------------------
    st.write("")
    ui.section_header(
        "2 · Upload inputs",
        "Upload a completed .xlsx workbook. The whole file is validated first; ODS tables are replaced only when there are no errors.",
    )
    version = int(st.session_state.get("ods_uploader_version", 0))
    with st.container(border=True):
        uploaded = st.file_uploader(
            "ODS workbook (.xlsx)",
            type=["xlsx"],
            key=f"ods_upload_{version}",
            help="Use the template structure: sheets ods_lob, ods_data_nb and ods_pattern.",
        )
        if uploaded is None:
            st.caption(
                "No file selected — the current ODS tables are unchanged. After loading, existing batches "
                "keep their snapshots; create a batch from ODS on Batch Administration to use the new inputs."
            )
        else:
            parsed = excel_io.parse_upload(uploaded.getvalue())
            if parsed.errors:
                st.error(
                    f"Validation failed with {len(parsed.errors)} error(s). Nothing was written to the ODS tables.\n\n"
                    + "\n".join(f"- {message}" for message in parsed.errors)
                )
            else:
                st.success(
                    f"Validation passed — ods_lob {len(parsed.lobs):,} rows · "
                    f"ods_data_nb {len(parsed.nb):,} rows · ods_pattern {len(parsed.patterns):,} rows."
                )
            if parsed.warnings:
                st.warning("Notes: " + " ".join(parsed.warnings))

            any_rows = not (parsed.lobs.empty and parsed.nb.empty and parsed.patterns.empty)
            if any_rows:
                with st.expander("Preview parsed rows", expanded=parsed.ok):
                    tab_lob, tab_nb, tab_pat = st.tabs(
                        [
                            f"ods_lob ({len(parsed.lobs):,})",
                            f"ods_data_nb ({len(parsed.nb):,})",
                            f"ods_pattern ({len(parsed.patterns):,})",
                        ]
                    )
                    with tab_lob:
                        st.dataframe(parsed.lobs.head(200), hide_index=True, width="stretch")
                        if len(parsed.lobs) > 200:
                            st.caption("Showing the first 200 parsed rows.")
                    with tab_nb:
                        st.dataframe(parsed.nb.head(200), hide_index=True, width="stretch")
                        if len(parsed.nb) > 200:
                            st.caption("Showing the first 200 parsed rows.")
                    with tab_pat:
                        st.dataframe(parsed.patterns.head(200), hide_index=True, width="stretch")
                        if len(parsed.patterns) > 200:
                            st.caption("Showing the first 200 parsed rows.")

            if parsed.ok:
                confirm = st.checkbox(
                    "Replace the current ODS tables with this validated upload. "
                    "Existing batches keep their own snapshots.",
                    key=f"ods_confirm_{version}",
                )
                if st.button(
                    "Load into ODS",
                    type="primary",
                    key=f"ods_load_{version}",
                    disabled=not confirm,
                ):
                    try:
                        counts = services.load_ods_inputs(
                            parsed.lobs, parsed.nb, parsed.patterns, trigger="Data Management"
                        )
                    except Exception as exc:
                        st.error("Could not load the ODS inputs: " + db.sanitize_error(exc))
                    else:
                        for key in (f"ods_confirm_{version}", f"ods_upload_{version}"):
                            st.session_state.pop(key, None)
                        st.session_state["ods_uploader_version"] = version + 1
                        ui.set_flash(
                            "success",
                            f"ODS inputs loaded — ods_lob {counts['lob']}, ods_data_nb {counts['nb']}, "
                            f"ods_pattern {counts['pattern']} rows. Existing batches were not changed. "
                            "Create a new batch from ODS on Batch Administration to use this upload.",
                        )
                        st.rerun()

    # ------------------------------------------------------------------
    # 3. Run calculation
    # ------------------------------------------------------------------
    st.write("")
    ui.section_header(
        "3 · Run calculation",
        "Recalculate one batch or all batches from their own input snapshots. Every run is appended to the run log.",
    )
    with st.container(border=True):
        if batches.empty:
            st.info("No batches exist yet. Create one on Batch Administration once the ODS inputs are populated.")
        else:
            names = {int(r.batch_id): str(r.batch_name) for r in batches.itertuples(index=False)}
            scope_options = [0] + [int(v) for v in batches["batch_id"].tolist()]
            if "dm_run_scope" in st.session_state and st.session_state["dm_run_scope"] not in scope_options:
                del st.session_state["dm_run_scope"]
            if "dm_run_scope" not in st.session_state:
                st.session_state["dm_run_scope"] = 0

            def _scope_label(value: int) -> str:
                if value == 0:
                    return f"All batches ({len(names)})"
                return f"{names.get(value, '?')} (Batch ID {value})"

            col_scope, col_btn = st.columns([2.2, 1.0], vertical_alignment="bottom")
            with col_scope:
                scope = st.selectbox("Scope", options=scope_options, key="dm_run_scope", format_func=_scope_label)
            with col_btn:
                run_clicked = st.button("Run calculation", type="primary", key="dm_run_btn", width="stretch")
            if run_clicked:
                try:
                    summaries = services.run_calculation(
                        None if int(scope) == 0 else int(scope), trigger="Data Management"
                    )
                except Exception as exc:
                    st.error("Calculation could not start: " + db.sanitize_error(exc))
                else:
                    if not summaries:
                        ui.set_flash("info", "No batches exist to calculate.")
                    else:
                        parts: list[str] = []
                        for summary in summaries:
                            status_text = "Success" if summary.ok else "Failed"
                            part = (
                                f"{summary.batch_name}: {status_text} — {summary.lobs_processed} LOB(s) processed, "
                                f"{summary.n_rows_uy} UY rows, {summary.n_rows_fy} FY rows"
                            )
                            if not summary.ok:
                                part += f" ({summary.message})"
                            parts.append(part)
                        ui.set_flash(
                            "success" if all(s.ok for s in summaries) else "warning",
                            f"Calculation finished for {len(summaries)} batch(es). " + " · ".join(parts),
                        )
                    st.rerun()

    # ------------------------------------------------------------------
    # 4. Run log
    # ------------------------------------------------------------------
    st.write("")
    ui.section_header(
        "4 · Run log",
        "Most recent 100 engine calculations and ODS loads, newest first.",
    )
    log = services.get_run_log(100)
    if log.empty:
        st.info("No runs recorded yet.")
    else:
        st.dataframe(tables.build_run_log_table(log), hide_index=True, width="stretch")
        ui.unit_note(
            "LOBs = processed / skipped · Rows UY/FY = result rows written · Duration in milliseconds on the app server."
        )
