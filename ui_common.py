"""Shared Streamlit UI building blocks: theme, sidebar, headers, filters, formatting."""
from __future__ import annotations

import html
import time
from typing import Any

import pandas as pd
import streamlit as st

import config
import services

_FLASH_KEY = "_rbp_flash"

# ---------------------------------------------------------------------------
# Theme
# ---------------------------------------------------------------------------
_CSS = """
<style>
:root {
  --rbp-navy: #0F2A4A;
  --rbp-blue: #1D4ED8;
  --rbp-ink: #0F172A;
  --rbp-muted: #64748B;
  --rbp-line: #E2E8F0;
  --rbp-soft: #F1F5F9;
  --rbp-green: #15803D;
  --rbp-red: #B91C1C;
  --rbp-amber: #B45309;
}
html, body, [class*="css"] { font-family: "Segoe UI", "Inter", system-ui, -apple-system, sans-serif; }
.block-container { padding-top: 4.3rem; padding-bottom: 3rem; max-width: 1480px; }
[data-testid="stSidebar"] { background: #FFFFFF; border-right: 1px solid var(--rbp-line); }
[data-testid="stSidebar"] .block-container { padding-top: 1rem; }

.rbp-brand { display: flex; align-items: center; gap: 11px; padding: 2px 0 14px 0; }
.rbp-brand-mark {
  width: 40px; height: 40px; border-radius: 11px; flex: 0 0 40px;
  background: linear-gradient(135deg, #0F2A4A 0%, #1D4ED8 100%);
  color: #FFFFFF; font-weight: 800; font-size: 0.82rem; letter-spacing: 0.04em;
  display: flex; align-items: center; justify-content: center;
}
.rbp-brand-title { font-weight: 750; font-size: 1.0rem; color: var(--rbp-navy); line-height: 1.2; }
.rbp-brand-sub { font-size: 0.72rem; color: var(--rbp-muted); margin-top: 2px; }
.rbp-side-rule { height: 1px; background: var(--rbp-line); margin: 0.85rem 0 0.75rem 0; }
.rbp-filter-title {
  font-size: 0.68rem; font-weight: 750; letter-spacing: 0.12em; color: var(--rbp-muted);
  margin: 0.2rem 0 0.1rem 0;
}
[data-testid="stSidebar"] [data-testid="stRadio"] label { padding: 3px 0; }

.rbp-page-head { margin-bottom: 1.05rem; }
.rbp-eyebrow {
  font-size: 0.69rem; font-weight: 750; letter-spacing: 0.14em;
  color: var(--rbp-blue); text-transform: uppercase;
}
.rbp-page-title {
  font-size: 1.95rem; font-weight: 760; color: var(--rbp-navy);
  line-height: 1.15; letter-spacing: -0.02em; margin-top: 2px;
}
.rbp-page-sub { color: var(--rbp-muted); font-size: 0.93rem; margin-top: 4px; }

.rbp-section {
  display: flex; align-items: center; gap: 8px;
  font-size: 1.05rem; font-weight: 720; color: var(--rbp-navy);
  margin: 0.35rem 0 0.15rem 0; letter-spacing: -0.01em;
}
.rbp-section::before {
  content: ""; width: 4px; height: 17px; border-radius: 2px; background: var(--rbp-blue);
  display: inline-block;
}
.rbp-section-sub { color: var(--rbp-muted); font-size: 0.84rem; margin: 0 0 0.35rem 12px; }
.rbp-unit-note { color: var(--rbp-muted); font-size: 0.78rem; margin-top: -0.25rem; }

div[data-testid="stMetric"] {
  background: #FFFFFF; border: 1px solid var(--rbp-line); border-radius: 12px;
  padding: 13px 16px 12px 16px; box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
}
div[data-testid="stMetricLabel"] p { color: var(--rbp-muted); font-weight: 600; font-size: 0.82rem; }
div[data-testid="stMetricValue"] { color: var(--rbp-navy); font-weight: 730; }

.stTabs [data-baseweb="tab-list"] { gap: 4px; }
.stTabs [data-baseweb="tab"] { padding: 8px 14px; }

[data-testid="stDataFrame"] { border: 1px solid var(--rbp-line); border-radius: 10px; }
[data-testid="stExpander"] details { border-radius: 10px; border-color: var(--rbp-line); }

.rbp-batch-caption { color: var(--rbp-muted); font-size: 0.82rem; margin-top: -0.35rem; }
.rbp-pill {
  display: inline-block; padding: 1px 9px; border-radius: 999px;
  font-size: 0.72rem; font-weight: 700; letter-spacing: 0.02em;
}
.rbp-pill-ready { background: #DCFCE7; color: #166534; }
.rbp-pill-failed { background: #FEE2E2; color: #991B1B; }
.rbp-pill-other { background: #E2E8F0; color: #334155; }
</style>
"""


def inject_css() -> None:
    st.markdown(_CSS, unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# Flash messages (survive a st.rerun)
# ---------------------------------------------------------------------------
def set_flash(kind: str, text: str) -> None:
    st.session_state[_FLASH_KEY] = {"kind": kind, "text": text, "created_at": time.time()}


def _display_flash(kind: str, text: str) -> None:
    {"success": st.success, "error": st.error, "warning": st.warning, "info": st.info}.get(kind, st.info)(text)


def show_flash() -> None:
    """Display a pending flash message across immediate follow-up reruns.

    Widgets such as st.data_editor can trigger one or more frontend reruns
    right after a script-driven rerun. The message is therefore re-rendered
    for a short window after it is set, then removed silently on a later
    rerun instead of appearing again.
    """
    item = st.session_state.get(_FLASH_KEY)
    if not item:
        return
    if time.time() - float(item.get("created_at", 0.0)) <= 8.0:
        _display_flash(item["kind"], item["text"])
    else:
        st.session_state.pop(_FLASH_KEY, None)


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------
def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def fmt_money(value: Any, decimals: int = 1, signed: bool = False) -> str:
    """Format a USD 000 amount, e.g. ``1,234.5`` or ``+12.3``."""
    if _is_missing(value):
        return "—"
    number = float(value)
    if signed:
        if abs(number) < 0.5 * 10 ** (-decimals):
            return f"{0:.{decimals}f}"
        return f"{number:+,.{decimals}f}"
    return f"{number:,.{decimals}f}"


def fmt_pct(value: Any, decimals: int = 1, signed: bool = False) -> str:
    """Format a decimal ratio as a percentage, e.g. 0.512 -> ``51.2%``."""
    if _is_missing(value):
        return "—"
    number = float(value) * 100.0
    if signed:
        if abs(number) < 0.5 * 10 ** (-decimals):
            return f"{0:.{decimals}f}%"
        return f"{number:+,.{decimals}f}%"
    return f"{number:,.{decimals}f}%"


def fmt_pp(value: Any, decimals: int = 1, signed: bool = True) -> str:
    """Format a ratio difference as percentage points, e.g. +2.0 pp."""
    if _is_missing(value):
        return "—"
    number = float(value) * 100.0
    if signed:
        if abs(number) < 0.5 * 10 ** (-decimals):
            return f"{0:.{decimals}f} pp"
        return f"{number:+,.{decimals}f} pp"
    return f"{number:,.{decimals}f} pp"


def fmt_timestamp(value: Any, with_seconds: bool = False) -> str:
    if _is_missing(value):
        return "—"
    try:
        ts = pd.Timestamp(value)
    except (TypeError, ValueError):
        return str(value)
    return ts.strftime("%Y-%m-%d %H:%M:%S" if with_seconds else "%Y-%m-%d %H:%M")


def fmt_int(value: Any) -> str:
    if _is_missing(value):
        return "—"
    return f"{int(value):,}"


# ---------------------------------------------------------------------------
# Layout helpers
# ---------------------------------------------------------------------------
def page_header(page_key: str) -> None:
    page = config.PAGE_BY_KEY[page_key]
    total = len(config.PAGES)
    st.markdown(
        f"""
        <div class="rbp-page-head">
          <div class="rbp-eyebrow">Page {page['number']} of {total}</div>
          <div class="rbp-page-title">{html.escape(page['label'])}</div>
          <div class="rbp-page-sub">{html.escape(page['subtitle'])}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def section_header(title: str, subtitle: str | None = None) -> None:
    st.markdown(f'<div class="rbp-section">{html.escape(title)}</div>', unsafe_allow_html=True)
    if subtitle:
        st.markdown(f'<div class="rbp-section-sub">{html.escape(subtitle)}</div>', unsafe_allow_html=True)


def unit_note(text: str | None = None) -> None:
    st.markdown(
        f'<div class="rbp-unit-note">{html.escape(text or f"All monetary amounts in {config.CURRENCY_UNIT}.")}</div>',
        unsafe_allow_html=True,
    )


def metric_row(items: list[dict[str, Any]]) -> None:
    """Render a row of bordered metric tiles.

    Each item: ``{"label", "value", "delta" (optional), "delta_color" (optional),
    "help" (optional)}``.
    """
    if not items:
        return
    cols = st.columns(len(items))
    for col, item in zip(cols, items):
        with col:
            st.metric(
                label=item["label"],
                value=item["value"],
                delta=item.get("delta"),
                delta_color=item.get("delta_color", "normal"),
                delta_arrow=item.get("delta_arrow", "auto"),
                help=item.get("help"),
                border=True,
            )


# ---------------------------------------------------------------------------
# Sidebar (navigation + global filters)
# ---------------------------------------------------------------------------
def render_sidebar() -> tuple[str, dict[str, list[str]]]:
    """Render brand, page navigation and the four global LOB filters."""
    options = services.get_filter_options()
    with st.sidebar:
        st.markdown(
            """
            <div class="rbp-brand">
              <div class="rbp-brand-mark">RB</div>
              <div>
                <div class="rbp-brand-title">Reinsurance Business Plan</div>
                <div class="rbp-brand-sub">Demo model · USD 000</div>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        labels = [f"{p['number']}.  {p['label']}" for p in config.PAGES]
        selected = st.radio("Page", labels, key="rbp_nav", label_visibility="collapsed")
        page_key = config.PAGES[labels.index(selected)]["key"]

        st.markdown('<div class="rbp-side-rule"></div>', unsafe_allow_html=True)
        st.markdown('<div class="rbp-filter-title">GLOBAL FILTERS</div>', unsafe_allow_html=True)
        filters: dict[str, list[str]] = {}
        for label, column in config.FILTERS:
            filters[column] = st.multiselect(
                label,
                options=options.get(column, []),
                key=f"rbp_filter_{column}",
                placeholder="All",
                help="Leave empty to include every value.",
            )
        st.caption("Empty selection = All. Filters apply to pages 2, 4 and 5.")
    return page_key, filters


def apply_filters(df: pd.DataFrame | None, filters: dict[str, list[str]] | None) -> pd.DataFrame:
    """Filter a result/assumption frame by the sidebar selections (empty = all)."""
    if df is None or df.empty:
        return df if df is not None else pd.DataFrame()
    out = df
    for _, column in config.FILTERS:
        selected = (filters or {}).get(column) or []
        if selected and column in out.columns:
            out = out[out[column].isin(selected)]
    return out.reset_index(drop=True)


def filters_active(filters: dict[str, list[str]] | None) -> bool:
    return any((filters or {}).get(col) for _, col in config.FILTERS)


# ---------------------------------------------------------------------------
# Batch selectors (pages 2, 4 and 5 — intentionally not in the sidebar)
# ---------------------------------------------------------------------------
def _batch_option_label(row: dict[str, Any] | None) -> str:
    if not row:
        return "?"
    name = str(row.get("batch_name", "?"))
    status = str(row.get("status", ""))
    if status and status != config.BATCH_READY:
        return f"{name} ({status.title()})"
    return name


def batch_tab_labels(batch_a: dict[str, Any], batch_b: dict[str, Any]) -> list[str]:
    """Tab labels for the per-batch result tabs on pages 4 and 5."""
    a_name = str(batch_a.get("batch_name", "Batch A"))
    b_name = str(batch_b.get("batch_name", "Batch B"))
    if int(batch_a.get("batch_id", -1)) == int(batch_b.get("batch_id", -2)) or a_name == b_name:
        return [f"{a_name} · Batch A", f"{b_name} · Batch B"]
    return [a_name, b_name]


def select_batches(batches: pd.DataFrame, key_prefix: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Top-of-page Batch A (old) / Batch B (new) selectors.

    Returns two batch-summary records, or ``None`` when no batches exist.
    """
    if batches is None or batches.empty:
        st.info("No batches exist yet. Create one on the Batch Administration page.")
        return None

    records = batches.to_dict("records")
    for rec in records:
        rec["batch_id"] = int(rec["batch_id"])
    options = [rec["batch_id"] for rec in records]
    by_id = {rec["batch_id"]: rec for rec in records}

    def default_id(preferred_name: str, fallback_index: int) -> int:
        for rec in records:
            if str(rec["batch_name"]).strip().lower() == preferred_name.strip().lower():
                return rec["batch_id"]
        return options[min(fallback_index, len(options) - 1)]

    columns = st.columns(2)
    specs = [
        ("Batch A (old)", "a", config.DEFAULT_BATCH_A, 0),
        ("Batch B (new)", "b", config.DEFAULT_BATCH_B, 1),
    ]
    for col, (label, suffix, preferred, fallback) in zip(columns, specs):
        key = f"{key_prefix}_batch_{suffix}"
        if key in st.session_state and st.session_state[key] not in options:
            del st.session_state[key]
        if key not in st.session_state:
            st.session_state[key] = default_id(preferred, fallback)
        with col:
            st.selectbox(
                label,
                options=options,
                key=key,
                format_func=lambda bid, _by_id=by_id: _batch_option_label(_by_id.get(int(bid))),
            )

    batch_a = by_id[int(st.session_state[f"{key_prefix}_batch_a"])]
    batch_b = by_id[int(st.session_state[f"{key_prefix}_batch_b"])]

    if batch_a["batch_id"] == batch_b["batch_id"]:
        st.caption("Batch A and Batch B are the same batch — all deltas (B−A) are zero.")
    for label, rec in (("Batch A", batch_a), ("Batch B", batch_b)):
        if rec.get("status") != config.BATCH_READY:
            st.warning(
                f"{label} · {rec.get('batch_name')} has status {rec.get('status')}. "
                "Open Batch Administration to see its last run message, or recalculate on Data Management."
            )
    return batch_a, batch_b
