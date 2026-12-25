"""Page 1 — Batch Administration."""
from __future__ import annotations

import pandas as pd
import streamlit as st

import config
import services
import ui_common


def _summary_table(batches: pd.DataFrame) -> pd.DataFrame:
    df = batches.sort_values(
        ["valuation_quarter", "valuation_round"], ascending=False
    ).reset_index(drop=True)
    return pd.DataFrame(
        {
            "Batch": df["batch_name"].astype(str),
            "Valuation quarter": df["valuation_quarter"].astype(str),
            "Round": df["valuation_round"].astype(int),
            "Status": df["calc_status"].astype(str),
            "Source batch": df["source_batch_name"].fillna("—"),
            "Data rows": df["data_rows"].astype(int),
            "Earned pattern rows": df["pattern_rows"].astype(int),
            "Inputs modified": df["modified_at"].map(ui_common.format_ts),
            "Last calculated": df["last_run_at"].map(ui_common.format_ts),
        }
    )


def _apply_pending_state() -> None:
    """Apply widget-state changes before any widget is instantiated in this run."""
    next_source = st.session_state.pop("_next_create_source", None)
    if next_source is not None:
        st.session_state["create_source_batch"] = next_source
    if st.session_state.pop("_reset_new_batch_fields", False):
        st.session_state.pop("new_batch_quarter", None)
        st.session_state.pop("new_batch_round", None)
    if st.session_state.pop("_reset_batch_selectors", False):
        st.session_state.pop("delete_batch_sel", None)


def render() -> None:
    _apply_pending_state()
    ui_common.page_header(
        "Batch Administration",
        "Create and delete business-plan batches and monitor their calculation status. "
        "A batch is identified by valuation quarter and round, e.g. 2026Q4 R1.",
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
    # 1. Create a batch (copy from existing)
    # ------------------------------------------------------------------
    with st.container(border=True):
        st.subheader("1 · Create a batch")
        st.caption(
            "Copies the assumptions and patterns of an existing batch into a new valuation "
            "quarter and round, then runs the calculation for the new batch."
        )
        if ordered.empty:
            st.info(
                "No batches exist yet. Upload inputs on the Data Management page to create "
                "the first batch; afterwards you can copy it here."
            )
        else:
            if st.session_state.get("create_source_batch") not in ids:
                st.session_state["create_source_batch"] = ids[-1]
            source_id = st.selectbox(
                "Copy from (source batch)",
                options=ids,
                format_func=lambda i: names.get(i, str(i)),
                key="create_source_batch",
            )
            source_row = ordered[ordered["batch_id"] == source_id].iloc[0]
            default_quarter = config.next_quarter(str(source_row["valuation_quarter"]))

            if "new_batch_quarter" not in st.session_state:
                st.session_state["new_batch_quarter"] = default_quarter
            if "new_batch_round" not in st.session_state:
                st.session_state["new_batch_round"] = 1

            col_q, col_r, col_preview = st.columns([2, 1.4, 2.4])
            with col_q:
                quarter_raw = st.text_input(
                    "Valuation quarter",
                    key="new_batch_quarter",
                    placeholder="2027Q1",
                    help="Format YYYYQn, e.g. 2026Q4.",
                )
            with col_r:
                round_val = st.number_input(
                    "Valuation round",
                    min_value=1,
                    max_value=999,
                    step=1,
                    key="new_batch_round",
                )

            quarter: str | None = None
            new_name = "—"
            validation_error: str | None = None
            try:
                quarter = config.normalize_quarter(quarter_raw)
                new_name = config.make_batch_name(quarter, int(round_val))
            except ValueError as exc:
                validation_error = str(exc)
            duplicate = bool(quarter) and new_name in existing_names

            with col_preview:
                st.markdown("**New batch**")
                if validation_error:
                    st.error(validation_error)
                elif duplicate:
                    st.error(f"{new_name} already exists. Choose a different quarter or round.")
                else:
                    st.markdown(f"### {new_name}")
                    st.caption(f"Copied from {names.get(source_id, '')}")

            if st.button(
                "Create batch (copy & calculate)",
                type="primary",
                key="create_batch_btn",
                disabled=validation_error is not None or duplicate,
            ):
                try:
                    result = services.create_batch_copy(source_id, quarter, int(round_val))
                except Exception as exc:  # noqa: BLE001 - surface DB/validation errors
                    st.error(f"Could not create batch: {exc}")
                else:
                    run_result = result["run"]
                    if run_result.status == "SUCCESS":
                        ui_common.flash(
                            "success",
                            f"Created {result['batch_name']} from {result['source_batch_name']} "
                            f"({result['data_rows']} assumption rows copied) and calculated it. "
                            f"{run_result.message}",
                        )
                    else:
                        ui_common.flash(
                            "warning",
                            f"Created {result['batch_name']} from {result['source_batch_name']}, "
                            f"but the calculation failed: {run_result.message}",
                        )
                    st.session_state["_next_create_source"] = result["batch_id"]
                    st.session_state["_reset_new_batch_fields"] = True
                    st.session_state["_reset_batch_selectors"] = True
                    st.rerun()

    # ------------------------------------------------------------------
    # 2. Delete a batch
    # ------------------------------------------------------------------
    with st.container(border=True):
        st.subheader("2 · Delete a batch")
        st.caption(
            "Deletes the batch's ODS assumptions, patterns, Earned Pattern rows and DWD results. "
            "Run log history is kept; batches created from it keep their data but lose the source link."
        )
        if ordered.empty:
            st.info("There are no batches to delete.")
        else:
            if st.session_state.get("delete_batch_sel") not in ids:
                st.session_state["delete_batch_sel"] = ids[-1]
            delete_id = st.selectbox(
                "Batch to delete",
                options=ids,
                format_func=lambda i: names.get(i, str(i)),
                key="delete_batch_sel",
            )
            confirm = st.checkbox(
                f"I confirm I want to permanently delete {names.get(delete_id, '')} and its results",
                key=f"delete_confirm_{delete_id}",
            )
            if st.button("Delete batch", disabled=not confirm, key="delete_batch_btn"):
                try:
                    deleted = services.delete_batch(int(delete_id))
                except Exception as exc:  # noqa: BLE001
                    st.error(f"Could not delete batch: {exc}")
                else:
                    st.session_state["_reset_batch_selectors"] = True
                    ui_common.flash("success", f"Deleted batch {deleted['batch_name']}.")
                    st.rerun()

    # ------------------------------------------------------------------
    # 3. Summary table of existing batches
    # ------------------------------------------------------------------
    st.subheader("3 · Existing batches")
    if batches.empty:
        st.info("No batches exist yet.")
    else:
        st.caption(
            "Status is 'Calculated' when the latest successful calculation is newer than the "
            "last input change; otherwise 'Pending calculation' or 'Not calculated'."
        )
        st.dataframe(_summary_table(batches), hide_index=True, width="stretch")
