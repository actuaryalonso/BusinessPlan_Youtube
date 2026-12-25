"""Presentation helpers for financial tables."""
from __future__ import annotations

from typing import Callable, Iterable

import pandas as pd
import streamlit as st

DASH = "—"


# ---------------------------------------------------------------------------
# Formatters
# ---------------------------------------------------------------------------
def fmt_money(value) -> str:
    if value is None or pd.isna(value):
        return DASH
    return f"{float(value):,.2f}"


def fmt_rate(value) -> str:
    if value is None or pd.isna(value):
        return DASH
    return f"{float(value):.2%}"


def fmt_pp(value) -> str:
    """Rate difference in percentage points, e.g. +0.05 -> '+5.00 pp'."""
    if value is None or pd.isna(value):
        return DASH
    v = float(value)
    if abs(v) < 1e-12:
        return "0.00 pp"
    return f"{v * 100:+.2f} pp"


def fmt_year(value) -> str:
    """Calendar / underwriting year without a thousands separator."""
    if value is None or pd.isna(value):
        return DASH
    return str(int(value))


def fmt_duration(value) -> str:
    if value is None or pd.isna(value):
        return DASH
    return f"{float(value):.2f}s"


# ---------------------------------------------------------------------------
# Styled dataframes
# ---------------------------------------------------------------------------
def render_styled_table(
    df: pd.DataFrame,
    formatters: dict[str, Callable],
    label_col: str | None = None,
    height: int | None = None,
) -> None:
    """Render ``df`` with column-specific formatters, no index, right-aligned numbers."""
    active = {col: fmt for col, fmt in formatters.items() if col in df.columns}
    styler = df.style.format(active, na_rep=DASH)
    if active:
        styler = styler.set_properties(subset=list(active.keys()), **{"text-align": "right"})
    if label_col and label_col in df.columns:
        styler = styler.set_properties(
            subset=[label_col], **{"text-align": "left", "font-weight": "600"}
        )
    styler = styler.set_properties(**{"white-space": "nowrap"})
    kwargs: dict = {"hide_index": True, "width": "stretch"}
    if height is not None:
        kwargs["height"] = height
    st.dataframe(styler, **kwargs)


def render_multiindex_table(df: pd.DataFrame) -> None:
    """Render an indexed DataFrame with MultiIndex columns and money formatting."""
    styler = df.style.format(formatter=fmt_money, na_rep=DASH)
    styler = styler.set_properties(**{"text-align": "right", "white-space": "nowrap"})
    st.dataframe(styler, width="stretch")


# ---------------------------------------------------------------------------
# Table builders shared by the comparison pages
# ---------------------------------------------------------------------------
def pivot_results_table(
    df: pd.DataFrame,
    period_col: str,
    metrics: Iterable[tuple[str, str]],
    index_label: str = "Metric",
) -> tuple[pd.DataFrame, list]:
    """Pivot long results into rows = metrics, columns = periods.

    ``metrics`` is an iterable of ``(display_label, column_name)``.  Returns the
    display DataFrame and the list of period column labels.
    """
    metrics = list(metrics)
    if df is None or df.empty:
        return pd.DataFrame(columns=[index_label]), []

    periods = sorted(int(p) for p in df[period_col].unique().tolist())
    indexed = df.set_index(period_col)
    data: dict = {index_label: [label for label, _ in metrics]}
    period_columns: list[str] = []
    for period in periods:
        row = indexed.loc[period]
        if isinstance(row, pd.DataFrame):
            row = row.iloc[0]
        column_label = str(period)
        data[column_label] = [float(row[col]) for _, col in metrics]
        period_columns.append(column_label)
    return pd.DataFrame(data), period_columns


def comparison_table(
    metrics: Iterable[tuple[str, str]],
    values_a: dict[str, float],
    values_b: dict[str, float],
    label_col: str = "Metric",
) -> pd.DataFrame:
    """Rows = metrics, columns = Batch A / Batch B / Delta (B−A)."""
    metrics = list(metrics)
    rows = []
    for label, col in metrics:
        a = float(values_a.get(col, 0.0))
        b = float(values_b.get(col, 0.0))
        rows.append({label_col: label, "Batch A": a, "Batch B": b, "Delta (B−A)": b - a})
    return pd.DataFrame(rows)


def period_formatters(periods: Iterable) -> dict:
    return {p: fmt_money for p in periods}


def ensure_zero_values(metrics: Iterable[tuple[str, str]], row: pd.Series | None) -> dict[str, float]:
    """Return metric column -> float, treating a missing row as zero."""
    metrics = list(metrics)
    if row is None:
        return {col: 0.0 for _, col in metrics}
    return {col: float(row[col]) for _, col in metrics}
