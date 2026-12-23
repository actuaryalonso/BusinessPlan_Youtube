"""Page 1 — Batch Administration: create, delete and inspect batches."""
from __future__ import annotations

import streamlit as st

import config
import db
import services
import ui_common as ui
import ui_tables as tables


def _status_label(value: str) -> str:
    return {
        config.BATCH_READY: "Ready",
        config.BATCH_FAILED: "Failed",
        config.BATCH_RUNNING: "Running",
        config.BATCH_PENDING: "Pending",
    }.get(str(value), str(value).title())


def render(filters: dict[str, list[str]] | None = None) -> None:
    ui.page_header("batch_admin")
    batches = services.get_batch_summary()
    n_total = len(batches)
    n_ready = int((batches["status"] == config.BATCH_READY).sum()) if n_total else 0
    n_assumptions = int(batches["n_assumptions"].sum()) if n_total else 0
    last_run = batches["last_run_at"].dropna().max() if n_total else None
    last_run_text = ui.fmt_timestamp(last_run)
    last_run_date = last_run_text.split(" ")[0] if last_run_text != "—" else "—"
    last_run_help = (
        f"Most recent batch calculation started at {last_run_text}."
        if last_run_text != "—"
        else "No batch calculation has run yet."
    )

    ui.metric_row(
        [
            {"label": "Batches", "value": str(n_total)},
            {"label": "Ready with results", "value": str(n_ready),
             "help": "Batches whose latest calculation produced UY and FY results."},
            {"label": "Assumption rows stored", "value": f"{n_assumptions:,}",
             "help": "EPI, LR and AcqR rows across all batch snapshots."},
            {"label": "Latest calculation", "value": last_run_date, "help": last_run_help},
        ]
    )

    left, right = st.columns([1.65, 1], gap="large")

    # ------------------------------------------------------------------
    # Create a batch
    # ------------------------------------------------------------------
    with left:
        with st.container(border=True):
            ui.section_header(
                "Create a batch",
                "A batch is an independent snapshot of inputs plus its own calculated results. "
                "Copy an existing batch or start from the current raw ODS inputs.",
            )
            batch_ids = [int(v) for v in batches["batch_id"].tolist()] if n_total else []
            names = {int(r.batch_id): str(r.batch_name) for r in batches.itertuples(index=False)} if n_total else {}
            source_options = batch_ids + [0]
            default_source = batch_ids[0] if batch_ids else 0

            def _source_label(value: int) -> str:
                if value == 0:
                    return "ODS raw inputs (current)"
                return f"Copy of {names.get(value, '?')} (snapshot)"

            with st.form("create_batch_form", clear_on_submit=False, border=False):
                name = st.text_input(
                    "Batch name",
                    key="create_batch_name",
                    max_chars=100,
                    placeholder="e.g. Batch C — Upside",
                    help="Unique name shown in the batch selectors on pages 2, 4 and 5.",
                )
                description = st.text_input(
                    "Description (optional)",
                    key="create_batch_desc",
                    max_chars=255,
                    placeholder="Short note about this scenario",
                )
                if "create_batch_source" in st.session_state and st.session_state["create_batch_source"] not in source_options:
                    del st.session_state["create_batch_source"]
                if "create_batch_source" not in st.session_state:
                    st.session_state["create_batch_source"] = default_source
                source_choice = st.selectbox(
                    "Copy inputs from",
                    options=source_options,
                    key="create_batch_source",
                    format_func=_source_label,
                    help="Copying from a batch takes that batch's own snapshot (including assumption edits), not the live ODS tables.",
                )
                submitted = st.form_submit_button("Create batch & calculate", type="primary")
            if submitted:
                try:
                    batch_id, summary = services.create_batch(
                        name,
                        description,
                        None if int(source_choice) == 0 else int(source_choice),
                        trigger="Batch Administration",
                    )
                except services.ServiceError as exc:
                    st.error(str(exc))
                except Exception as exc:
                    st.error("Could not create the batch: " + db.sanitize_error(exc))
                else:
                    st.session_state.pop("create_batch_name", None)
                    st.session_state.pop("create_batch_desc", None)
                    if summary.ok:
                        ui.set_flash(
                            "success",
                            f"Created '{summary.batch_name}' (Batch ID {batch_id}) from "
                            f"{'the current ODS inputs' if int(source_choice) == 0 else 'a batch snapshot'} "
                            f"and calculated it — {summary.n_rows_uy} UY rows and {summary.n_rows_fy} FY rows "
                            f"({summary.lobs_processed} LOB(s) processed).",
                        )
                    else:
                        ui.set_flash(
                            "warning",
                            f"Created '{summary.batch_name}' (Batch ID {batch_id}) but the calculation did not "
                            f"produce results: {summary.message}",
                        )
                    st.rerun()

    # ------------------------------------------------------------------
    # Delete a batch
    # ------------------------------------------------------------------
    with right:
        with st.container(border=True):
            ui.section_header(
                "Delete a batch",
                "Permanently removes the batch's snapshot and results. Run-log history is kept.",
            )
            if n_total == 0:
                st.caption("There are no batches to delete.")
            else:
                delete_options = [int(v) for v in batches["batch_id"].tolist()]
                if "delete_batch_select" in st.session_state and st.session_state["delete_batch_select"] not in delete_options:
                    del st.session_state["delete_batch_select"]
                chosen = st.selectbox(
                    "Batch to delete",
                    options=delete_options,
                    key="delete_batch_select",
                    format_func=lambda bid: names.get(int(bid), f"Batch {bid}"),
                )
                row = batches.loc[batches["batch_id"] == int(chosen)].iloc[0]
                st.caption(
                    f"Status: {_status_label(row['status'])} · "
                    f"{int(row['n_rows_uy']):,} UY rows · {int(row['n_rows_fy']):,} FY rows · "
                    f"{int(row['n_assumptions']):,} assumption rows"
                )
                confirm_key = f"delete_batch_confirm_{int(chosen)}"
                confirm = st.checkbox(
                    "I understand this permanently deletes the batch inputs and results.",
                    key=confirm_key,
                )
                if st.button("Delete batch", key="delete_batch_btn", disabled=not confirm, width="stretch"):
                    try:
                        deleted_name = services.delete_batch(int(chosen))
                    except services.ServiceError as exc:
                        st.error(str(exc))
                    except Exception as exc:
                        st.error("Could not delete the batch: " + db.sanitize_error(exc))
                    else:
                        for key in ("delete_batch_select", confirm_key):
                            st.session_state.pop(key, None)
                        ui.set_flash(
                            "success",
                            f"Deleted batch '{deleted_name}'. Its snapshot and results were removed; run-log history was kept.",
                        )
                        st.rerun()

    # ------------------------------------------------------------------
    # Current batches
    # ------------------------------------------------------------------
    st.write("")
    ui.section_header(
        "Current batches",
        "At a glance across every batch. Values reflect each batch's latest successful calculation.",
    )
    if n_total == 0:
        st.info(
            "No batches exist yet. Create one above. If the ODS inputs are empty, upload them first "
            "on the Data Management page."
        )
    else:
        st.dataframe(tables.build_batch_summary_table(batches), hide_index=True, width="stretch")
        ui.unit_note("Amounts in USD 000. 'Source' records where the batch snapshot was copied from.")
