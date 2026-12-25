"""Shared Streamlit helpers: styling, sidebar filters, batch selectors, flash messages."""
from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

import services

FILTER_LABELS: tuple[tuple[str, str], ...] = (
    ("region", "Region"),
    ("lob", "LOB"),
    ("type", "TYPE"),
    ("nature", "NATURE"),
)


# ---------------------------------------------------------------------------
# Page chrome
# ---------------------------------------------------------------------------
def inject_css() -> None:
    st.markdown(
        """
        <style>
          .block-container { padding-top: 4.5rem; padding-bottom: 3.0rem; max-width: 1500px; }
          h1 { letter-spacing: -0.01em; }
          .bp-kicker { color: #6b7280; font-size: 0.82rem; text-transform: uppercase;
                       letter-spacing: 0.08em; margin-bottom: -0.4rem; }
          .bp-caption { color: #6b7280; font-size: 0.90rem; }
        </style>
        """,
        unsafe_allow_html=True,
    )


def page_header(title: str, subtitle: str | None = None) -> None:
    st.markdown('<div class="bp-kicker">Reinsurance Business Plan</div>', unsafe_allow_html=True)
    st.title(title)
    if subtitle:
        st.caption(subtitle)


# ---------------------------------------------------------------------------
# Flash messages (survive st.rerun)
# ---------------------------------------------------------------------------
def flash(kind: str, message: str) -> None:
    """Queue a message to display after the next rerun (kind: success/info/warning/error)."""
    st.session_state.setdefault("_flash", []).append((kind, message))


def show_flash() -> None:
    for kind, message in st.session_state.pop("_flash", []):
        if kind == "success":
            st.success(message)
        elif kind == "warning":
            st.warning(message)
        elif kind == "error":
            st.error(message)
        else:
            st.info(message)


# ---------------------------------------------------------------------------
# Sidebar filters
# ---------------------------------------------------------------------------
def render_sidebar_filters() -> dict[str, list[str]]:
    """Render Region / LOB / TYPE / NATURE multi-selects in the sidebar.

    Empty selection means all values.  Returns the filter dictionary so app.py
    can publish it to ``st.session_state['filters']`` for the pages.
    """
    try:
        options = services.get_filter_options()
    except Exception as exc:  # noqa: BLE001 - show connection problems in the sidebar
        st.sidebar.error(f"Could not load filter options: {exc}")
        options = {col: [] for col, _ in FILTER_LABELS}

    filters: dict[str, list[str]] = {}
    with st.sidebar:
        st.markdown("### Filters")
        st.caption("Empty selection = All")
        for col, label in FILTER_LABELS:
            key = f"sidebar_filter_{col}"
            opts = options.get(col, [])
            current = st.session_state.get(key)
            if current:
                valid = [v for v in current if v in opts]
                if valid != current:
                    st.session_state[key] = valid
            filters[col] = st.multiselect(label, opts, key=key, placeholder="All")
        if any(filters.values()):
            st.caption("Active · " + services.describe_filters(filters))
    return filters


def current_filters() -> dict[str, list[str]]:
    return st.session_state.get("filters", {})


def filter_caption(filters: dict[str, list[str]] | None = None) -> str:
    return "Sidebar filters: " + services.describe_filters(
        current_filters() if filters is None else filters
    )


# ---------------------------------------------------------------------------
# Batch selection (comparison pages 2, 4, 5)
# ---------------------------------------------------------------------------
def _batch_dict(row: pd.Series) -> dict[str, Any]:
    modified = row.get("modified_at") if hasattr(row, "get") else None
    return {
        "batch_id": int(row["batch_id"]),
        "batch_name": str(row["batch_name"]),
        "valuation_quarter": str(row["valuation_quarter"]),
        "valuation_round": int(row["valuation_round"]),
        "calc_status": str(row["calc_status"]),
        "modified_at": "" if modified is None or pd.isna(modified) else pd.Timestamp(modified).isoformat(),
    }


def select_batches(
    batches: pd.DataFrame, key_prefix: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Render Batch A (old) / Batch B (new) selectors side by side at the top of a page.

    ``key_prefix`` gives each comparison page its own widget keys.  Streamlit
    scopes widget state by page, so sharing one key across pages would reset
    the selection to the first option when navigating between pages.
    """
    key_a = f"{key_prefix}_batch_a"
    key_b = f"{key_prefix}_batch_b"

    ordered = batches.sort_values(["valuation_quarter", "valuation_round"]).reset_index(drop=True)
    ids = [int(b) for b in ordered["batch_id"].tolist()]
    names = dict(zip(ids, [str(n) for n in ordered["batch_name"].tolist()]))

    if len(ids) >= 2:
        default_a, default_b = ids[-2], ids[-1]
    else:
        default_a = default_b = ids[-1]

    for key, default in ((key_a, default_a), (key_b, default_b)):
        if st.session_state.get(key) not in ids:
            st.session_state[key] = default

    col_a, col_b = st.columns(2)
    with col_a:
        a_id = st.selectbox(
            "Batch A (old)",
            options=ids,
            key=key_a,
            format_func=lambda i: names.get(i, str(i)),
        )
    with col_b:
        b_id = st.selectbox(
            "Batch B (new)",
            options=ids,
            key=key_b,
            format_func=lambda i: names.get(i, str(i)),
        )

    if len(ids) == 1:
        st.caption(
            "Only one batch exists. Create another batch on the Batch Administration page "
            "to compare versions."
        )

    row_a = ordered[ordered["batch_id"] == a_id].iloc[0]
    row_b = ordered[ordered["batch_id"] == b_id].iloc[0]
    return _batch_dict(row_a), _batch_dict(row_b)


def batch_status_notice(*batch_rows: dict[str, Any] | None) -> None:
    """Warn when a selected batch has not been calculated since its last input change."""
    pending = [
        b for b in batch_rows
        if b is not None and b.get("calc_status") != "Calculated"
    ]
    if pending:
        detail = ", ".join(f"{b['batch_name']} ({b['calc_status']})" for b in pending)
        st.warning(
            f"Results may be out of date: {detail}. "
            "Run calculation on the Data Management page to refresh the DWD results."
        )


def batch_label(batch: dict[str, Any], role: str) -> str:
    return f"{role} = {batch['batch_name']}"


def format_ts(value: Any) -> str:
    if value is None or pd.isna(value):
        return "—"
    return pd.Timestamp(value).strftime("%Y-%m-%d %H:%M:%S")
