"""Table formatting and comparison builders shared by pages 2, 4 and 5."""
from __future__ import annotations

from typing import Any

import pandas as pd

from ui_common import A_LABEL, B_LABEL, DELTA_LABEL, TOTAL_LABEL


def style_table(table: pd.DataFrame, fmt: Any, bold_total: bool = True) -> pd.io.formats.style.Styler:
    styler = table.style.format(fmt, na_rep="—")
    if bold_total:
        def _bold_total(s: pd.Series) -> list[str]:
            return [
                "font-weight: 700; background-color: #f2f5f9; color: #12304f;"
                if idx == TOTAL_LABEL
                else ""
                for idx in s.index
            ]

        styler = styler.apply(_bold_total, axis=0)
    styler = styler.set_table_styles(
        [
            {
                "selector": "thead th",
                "props": [
                    ("background-color", "#edf2f7"),
                    ("color", "#1c2f42"),
                    ("font-weight", "600"),
                    ("border-bottom", "2px solid #cfdae6"),
                ],
            },
            {"selector": "tbody td", "props": [("padding", "0.38rem 0.65rem")]},
            {
                "selector": "tbody th",
                "props": [("padding", "0.38rem 0.65rem"), ("font-weight", "600")],
            },
        ]
    )
    return styler


def append_total(table: pd.DataFrame) -> pd.DataFrame:
    if table.empty:
        return table
    table = table.copy()
    # Use a string index once the "Total" label is added so Arrow can serialize
    # the column cleanly.
    table.index = pd.Index([str(v) for v in table.index], name=table.index.name)
    total = table.sum(axis=0, numeric_only=True)
    total_row = pd.DataFrame(
        [total],
        index=pd.Index([TOTAL_LABEL], name=table.index.name),
        columns=table.columns,
    )
    return pd.concat([table, total_row])


def money_formats(metrics: list[str], money_metrics: set[str]) -> dict[Any, str]:
    fmt: dict[Any, str] = {}
    for metric in metrics:
        if metric in money_metrics:
            fmt[(metric, A_LABEL)] = "{:,.2f}"
            fmt[(metric, B_LABEL)] = "{:,.2f}"
            fmt[(metric, DELTA_LABEL)] = "{:+,.2f}"
        else:
            fmt[(metric, A_LABEL)] = "{:.2%}"
            fmt[(metric, B_LABEL)] = "{:.2%}"
            fmt[(metric, DELTA_LABEL)] = "{:+.2%}"
    return fmt


def comparison_columns(metrics: list[str]) -> pd.MultiIndex:
    return pd.MultiIndex.from_product(
        [metrics, [A_LABEL, B_LABEL, DELTA_LABEL]]
    )


def build_sum_comparison(
    df_a: pd.DataFrame,
    df_b: pd.DataFrame,
    index_col: str,
    keys: list[Any],
    metrics: list[str],
    col_map: dict[str, str],
) -> pd.DataFrame:
    """Compare summed result metrics for Batch A / Batch B by an index column."""
    columns = comparison_columns(metrics)
    index = pd.Index(keys, name=index_col)
    table = pd.DataFrame(0.0, index=index, columns=columns, dtype=float)

    def _agg(df: pd.DataFrame) -> pd.DataFrame:
        if df is None or df.empty:
            return pd.DataFrame(0.0, index=index, columns=list(col_map.keys()))
        grouped = df.groupby(index_col)[list(col_map.values())].sum()
        grouped = grouped.reindex(index).fillna(0.0)
        grouped.columns = list(col_map.keys())
        return grouped.astype(float)

    agg_a = _agg(df_a)
    agg_b = _agg(df_b)
    for metric in metrics:
        table[(metric, A_LABEL)] = agg_a[metric].to_numpy()
        table[(metric, B_LABEL)] = agg_b[metric].to_numpy()
        table[(metric, DELTA_LABEL)] = agg_b[metric].to_numpy() - agg_a[metric].to_numpy()
    return append_total(table)


def aggregate_uy_inputs(df: pd.DataFrame) -> pd.DataFrame:
    """Effective EPI, LR and AcqR by UY (rates EPI-weighted across LOB/UQ)."""
    columns = ["EPI", "LR", "AcqR"]
    empty = pd.DataFrame(columns=columns, index=pd.Index([], name="UY", dtype="int64"))
    if df is None or df.empty:
        return empty
    rows = []
    for uy, grp in df.groupby("UY", sort=True):
        epi = float(grp["epi"].fillna(0.0).sum())
        if epi > 0:
            lr = float((grp["epi"].fillna(0.0) * grp["lr"].fillna(0.0)).sum() / epi)
            acq = float((grp["epi"].fillna(0.0) * grp["acq_r"].fillna(0.0)).sum() / epi)
        else:
            lr = 0.0
            acq = 0.0
        rows.append({"UY": int(uy), "EPI": epi, "LR": lr, "AcqR": acq})
    return pd.DataFrame(rows).set_index("UY")[columns]


def build_uy_input_comparison(
    agg_a: pd.DataFrame,
    agg_b: pd.DataFrame,
    metrics: list[str],
) -> pd.DataFrame:
    index = pd.Index(
        sorted(set(agg_a.index.tolist()) | set(agg_b.index.tolist())), name="UY"
    )
    columns = comparison_columns(metrics)
    table = pd.DataFrame(0.0, index=index, columns=columns, dtype=float)
    if index.empty:
        return table

    for metric in metrics:
        a_values = (
            agg_a[metric].reindex(index).fillna(0.0).astype(float)
            if metric in agg_a.columns
            else pd.Series(0.0, index=index)
        )
        b_values = (
            agg_b[metric].reindex(index).fillna(0.0).astype(float)
            if metric in agg_b.columns
            else pd.Series(0.0, index=index)
        )
        table[(metric, A_LABEL)] = a_values
        table[(metric, B_LABEL)] = b_values
        table[(metric, DELTA_LABEL)] = b_values - a_values

    epi_a = float(agg_a["EPI"].sum()) if "EPI" in agg_a.columns else 0.0
    epi_b = float(agg_b["EPI"].sum()) if "EPI" in agg_b.columns else 0.0
    total: dict[tuple[str, str], float] = {}
    for metric in metrics:
        if metric == "EPI":
            ta, tb = epi_a, epi_b
        else:
            ta = (
                float((agg_a[metric] * agg_a["EPI"]).sum() / epi_a)
                if epi_a > 0 and not agg_a.empty
                else 0.0
            )
            tb = (
                float((agg_b[metric] * agg_b["EPI"]).sum() / epi_b)
                if epi_b > 0 and not agg_b.empty
                else 0.0
            )
        total[(metric, A_LABEL)] = ta
        total[(metric, B_LABEL)] = tb
        total[(metric, DELTA_LABEL)] = tb - ta
    table.index = pd.Index([str(v) for v in table.index], name="UY")
    total_row = pd.DataFrame(
        [total], index=pd.Index([TOTAL_LABEL], name="UY"), columns=columns
    )
    return pd.concat([table, total_row])


def build_profit_source(
    df_a: pd.DataFrame,
    df_b: pd.DataFrame,
    financial_years: list[int],
) -> pd.DataFrame:
    """FY profit by (FY, UY) source for Batch A, Batch B and the delta."""
    parts: dict[str, pd.DataFrame] = {}
    for label, df in ((A_LABEL, df_a), (B_LABEL, df_b)):
        if df is None or df.empty:
            parts[label] = pd.DataFrame(columns=["FY", "UY", label])
        else:
            part = (
                df[df["FY"].isin(financial_years)]
                .groupby(["FY", "UY"], as_index=False)["fy_profit"]
                .sum()
                .rename(columns={"fy_profit": label})
            )
            parts[label] = part
    merged = parts[A_LABEL].merge(parts[B_LABEL], on=["FY", "UY"], how="outer")
    if merged.empty:
        return pd.DataFrame(columns=[A_LABEL, B_LABEL, DELTA_LABEL])
    merged["FY"] = merged["FY"].astype(int)
    merged["UY"] = merged["UY"].astype(int)
    merged[A_LABEL] = merged[A_LABEL].fillna(0.0).astype(float)
    merged[B_LABEL] = merged[B_LABEL].fillna(0.0).astype(float)
    merged[DELTA_LABEL] = merged[B_LABEL] - merged[A_LABEL]
    merged = merged.sort_values(["FY", "UY"]).set_index(["FY", "UY"])
    merged.index.names = ["FY", "UY"]
    return merged[[A_LABEL, B_LABEL, DELTA_LABEL]]
