"""Shared UI helpers, cached data access and flash messages.

Used by app.py (shell/sidebar) and by each page_*.py module.
"""
from __future__ import annotations

import html
import math
from typing import Any

import pandas as pd
import streamlit as st

from db import read_sql
from services import batch_key, format_batch_label

A_LABEL = "Batch A"
B_LABEL = "Batch B"
DELTA_LABEL = "Delta (B-A)"
TOTAL_LABEL = "Total"


@st.cache_data(ttl=20, show_spinner=False)
def _cached_read(sql: str, params_items: tuple[tuple[str, Any], ...]) -> pd.DataFrame:
    return read_sql(sql, dict(params_items))


def query(sql: str, params: dict[str, Any] | None = None) -> pd.DataFrame:
    """Read via ADS views, cached briefly to keep editors responsive."""
    items = tuple(sorted((params or {}).items()))
    return _cached_read(sql, items).copy()


def invalidate_data() -> None:
    _cached_read.clear()


def set_flash(kind: str, message: str) -> None:
    st.session_state.setdefault("_flash", []).append((kind, message))


def show_flash() -> None:
    for kind, message in st.session_state.pop("_flash", []):
        if kind == "success":
            st.success(message)
        elif kind == "error":
            st.error(message)
        elif kind == "warning":
            st.warning(message)
        else:
            st.info(message)


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------
def page_header(title: str, subtitle: str) -> None:
    st.markdown(
        f'<div class="bp-hero"><div class="kicker">Reinsurance Business Plan</div>'
        f"<h1>{html.escape(title)}</h1><p>{html.escape(subtitle)}</p></div>",
        unsafe_allow_html=True,
    )


def is_blank(value: Any) -> bool:
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        return False
    return isinstance(value, str) and not value.strip()


def money(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(number):
        return "—"
    return f"{number:,.2f}"


def render_kpi(items: list[tuple[str, str]]) -> None:
    cols = st.columns(len(items))
    for col, (label, value) in zip(cols, items):
        col.metric(label, value)


def fmt_ts(value: Any) -> str:
    if is_blank(value):
        return "—"
    try:
        return pd.Timestamp(value).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return str(value)


def fmt_ts_full(value: Any) -> str:
    if is_blank(value):
        return "—"
    try:
        return pd.Timestamp(value).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return str(value)


def fmt_int_range(low: Any, high: Any) -> str:
    if is_blank(low) or is_blank(high):
        return "—"
    return f"{int(low)}–{int(high)}"


def fmt_copied_from(rec: dict[str, Any]) -> str:
    if is_blank(rec.get("copied_from_quarter")):
        return "—"
    return f"{rec['copied_from_quarter']} R{int(rec['copied_from_round'])}"


def fmt_last_run(status: Any, at: Any) -> str:
    if is_blank(status):
        return "Not calculated"
    status_text = str(status)
    icon = "✅ " if status_text == "SUCCESS" else "❌ " if status_text == "FAILED" else ""
    when = fmt_ts(at)
    return f"{icon}{status_text}" + (f" · {when}" if when != "—" else "")


def batch_options(batches: pd.DataFrame) -> tuple[list[str], dict[str, str]]:
    keys: list[str] = []
    labels: dict[str, str] = {}
    if batches is None or batches.empty:
        return keys, labels
    for rec in batches.to_dict("records"):
        key = batch_key(rec["valuation_quarter"], int(rec["valuation_round"]))
        keys.append(key)
        labels[key] = format_batch_label(rec)
    return keys, labels


def sync_multi(key: str, options: list[Any]) -> None:
    """Drop stale selections before a multiselect widget is created."""
    if key in st.session_state and isinstance(st.session_state[key], list):
        current = st.session_state[key]
        filtered = [value for value in current if value in options]
        if filtered != current:
            st.session_state[key] = filtered


def sync_select(key: str, options: list[Any]) -> None:
    if key in st.session_state and st.session_state[key] not in options:
        del st.session_state[key]


def sync_batch_state(keys: list[str]) -> None:
    if not keys:
        return
    for key in ("batch_a", "batch_b"):
        if key in st.session_state and st.session_state[key] not in keys:
            del st.session_state[key]
    if "batch_a" not in st.session_state:
        st.session_state["batch_a"] = keys[-2] if len(keys) >= 2 else keys[0]
    if "batch_b" not in st.session_state:
        st.session_state["batch_b"] = keys[-1]


def render_batch_selectors(
    batches: pd.DataFrame,
) -> tuple[str | None, str | None]:
    """Render the Batch A (old) / Batch B (new) selectors at the top of a
    comparison page (pages 2, 4 and 5). Batch selection is not shown in the
    sidebar."""
    keys, labels = batch_options(batches)
    if not keys:
        return None, None
    sync_batch_state(keys)
    with st.container(border=True):
        col_a, col_b = st.columns(2)
        with col_a:
            a_key = st.selectbox(
                "Batch A (old)",
                keys,
                key="batch_a",
                format_func=lambda k: labels.get(k, k),
            )
        with col_b:
            b_key = st.selectbox(
                "Batch B (new)",
                keys,
                key="batch_b",
                format_func=lambda k: labels.get(k, k),
            )
        st.caption(
            "Batch A is the comparison base (old). Batch B is the current / "
            "editable plan (new)."
        )
    return a_key, b_key


def clear_filters() -> None:
    for key in ("f_region", "f_lob", "f_type", "f_nature"):
        st.session_state[key] = []


def default_batch_key(keys: list[str]) -> str:
    current = st.session_state.get("batch_b")
    return current if current in keys else keys[-1]


# ---------------------------------------------------------------------------
# Data loading + portfolio filters
# ---------------------------------------------------------------------------
def load_batches() -> pd.DataFrame:
    return query(
        "SELECT * FROM ads_batch_summary "
        "ORDER BY valuation_quarter, valuation_round"
    )


def load_dimensions() -> pd.DataFrame:
    return query("SELECT bp_code, region, lob, `type`, nature FROM ods_lob ORDER BY id")


def load_uy_result(quarter: str, round_no: int) -> pd.DataFrame:
    return query(
        "SELECT * FROM ads_uy_result "
        "WHERE valuation_quarter = :q AND valuation_round = :r",
        {"q": quarter, "r": int(round_no)},
    )


def load_fy_result(quarter: str, round_no: int) -> pd.DataFrame:
    return query(
        "SELECT * FROM ads_fy_result "
        "WHERE valuation_quarter = :q AND valuation_round = :r",
        {"q": quarter, "r": int(round_no)},
    )


def load_fy_by_uy(quarter: str, round_no: int) -> pd.DataFrame:
    return query(
        "SELECT * FROM ads_fy_by_uy "
        "WHERE valuation_quarter = :q AND valuation_round = :r",
        {"q": quarter, "r": int(round_no)},
    )


def filter_dimensions(dims: pd.DataFrame, filters: dict[str, list[str]]) -> pd.DataFrame:
    out = dims.copy()
    for key, col in (
        ("region", "region"),
        ("lob", "lob"),
        ("type", "type"),
        ("nature", "nature"),
    ):
        selected = filters.get(key) or []
        if selected and not out.empty:
            out = out[out[col].isin(selected)]
    return out


def filtered_bp_codes(dims: pd.DataFrame, filters: dict[str, list[str]]) -> list[str]:
    filtered = filter_dimensions(dims, filters)
    if filtered.empty:
        return []
    return sorted(filtered["bp_code"].astype(str).tolist())


def filter_result(df: pd.DataFrame, filters: dict[str, list[str]]) -> pd.DataFrame:
    if df is None or df.empty:
        return df
    out = df
    for key in ("region", "lob", "type", "nature"):
        selected = filters.get(key) or []
        if selected:
            out = out[out[key].isin(selected)]
    return out


def render_context(
    batches: pd.DataFrame,
    filters: dict[str, list[str]],
    a_key: str | None,
    b_key: str | None,
) -> None:
    _, labels = batch_options(batches)
    a_lbl = html.escape(labels.get(a_key or "", a_key or "—"))
    b_lbl = html.escape(labels.get(b_key or "", b_key or "—"))
    bits = []
    for key, title in (
        ("region", "Region"),
        ("lob", "LOB"),
        ("type", "TYPE"),
        ("nature", "NATURE"),
    ):
        selected = filters.get(key) or []
        if selected:
            bits.append(f"{title}: {', '.join(selected)}")
    scope = html.escape(" · ".join(bits)) if bits else "All lines of business"
    st.markdown(
        f"""
        <div class="bp-banner">
          <div><span class="tag">Batch A · old</span><b>{a_lbl}</b></div>
          <div><span class="tag b">Batch B · new</span><b>{b_lbl}</b></div>
          <div><span class="tag f">Portfolio</span>{scope}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
