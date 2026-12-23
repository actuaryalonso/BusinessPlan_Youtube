"""Table builders and styling shared by the Streamlit pages.

Pages hand raw ADS rows to these helpers and receive display-ready frames or
pandas Stylers. All monetary values are USD 000.
"""
from __future__ import annotations

from typing import Any

import pandas as pd

import config
import ui_common as ui

# Neutral delta colours: direction only, not "good / bad".
_POS_COLOR = "#1D4ED8"
_NEG_COLOR = "#C2410C"
_ZERO_COLOR = "#64748B"
_GOOD_COLOR = "#15803D"
_BAD_COLOR = "#B91C1C"


# ---------------------------------------------------------------------------
# Styling helpers
# ---------------------------------------------------------------------------
def _delta_style(values: pd.Series) -> list[str]:
    styles: list[str] = []
    for value in values:
        text = str(value)
        if text.startswith("+"):
            color = _POS_COLOR
        elif text.startswith("-"):
            color = _NEG_COLOR
        else:
            color = _ZERO_COLOR
        styles.append(f"color: {color}; font-weight: 650;")
    return styles


def _status_style(values: pd.Series) -> list[str]:
    styles: list[str] = []
    for value in values:
        text = str(value).lower()
        if text in {"ready", "success"}:
            styles.append(f"color: {_GOOD_COLOR}; font-weight: 700;")
        elif text in {"failed", "error"}:
            styles.append(f"color: {_BAD_COLOR}; font-weight: 700;")
        else:
            styles.append(f"color: {_ZERO_COLOR}; font-weight: 650;")
    return styles


def _style(
    df: pd.DataFrame,
    *,
    delta_cols: list[Any] | None = None,
    status_cols: list[str] | None = None,
    bold_last_row: bool = False,
) -> pd.io.formats.style.Styler:
    styler = df.style
    for col in delta_cols or []:
        styler = styler.apply(_delta_style, subset=[col])
    for col in status_cols or []:
        styler = styler.apply(_status_style, subset=[col])
    if bold_last_row and len(df) > 0:
        last_label = df.index[-1]

        def _emphasize_total(row: pd.Series) -> list[str]:
            if row.name == last_label:
                return ["font-weight: 700; background-color: #EEF2F7;"] * len(row)
            return [""] * len(row)

        styler = styler.apply(_emphasize_total, axis=1)
    return styler


def _empty_frame(columns: list[str]) -> pd.DataFrame:
    return pd.DataFrame(columns=columns)


def _empty_styler(columns: list[str]) -> pd.io.formats.style.Styler:
    return _empty_frame(columns).style


# ---------------------------------------------------------------------------
# Business Plan - assumptions
# ---------------------------------------------------------------------------
def _empty_assumption_matrix() -> pd.DataFrame:
    index = pd.MultiIndex.from_arrays([[], []], names=["UY", "UQ"])
    return pd.DataFrame(columns=["EPI", "LR", "AcqR"], index=index, dtype=float)


def aggregate_assumption_matrix(detail: pd.DataFrame | None) -> pd.DataFrame:
    """Collapse assumption rows to a UY/UQ matrix (EPI sum, LR/AcqR EPI-weighted)."""
    if detail is None or detail.empty:
        return _empty_assumption_matrix()
    pivot = (
        detail.pivot_table(
            index=["bp_code", "UY", "UQ"],
            columns="assumption_type",
            values="in_value",
            aggfunc="first",
        )
        .reset_index()
    )
    for measure in config.ASSUMPTION_TYPES:
        if measure not in pivot.columns:
            pivot[measure] = 0.0
        pivot[measure] = pd.to_numeric(pivot[measure], errors="coerce").fillna(0.0).astype(float)

    keys = [pivot["UY"], pivot["UQ"]]
    epi = pivot["EPI"].groupby(keys).sum()
    lr = (pivot["EPI"] * pivot["LR"]).groupby(keys).sum().div(epi.where(epi != 0))
    acq = (pivot["EPI"] * pivot["AcqR"]).groupby(keys).sum().div(epi.where(epi != 0))
    matrix = pd.DataFrame(
        {
            "EPI": epi.astype(float),
            "LR": lr.fillna(0.0).astype(float),
            "AcqR": acq.fillna(0.0).astype(float),
        }
    )
    matrix.index = matrix.index.set_names(["UY", "UQ"])
    return matrix.sort_index()


def build_assumption_comparison(mat_a: pd.DataFrame, mat_b: pd.DataFrame) -> pd.io.formats.style.Styler:
    """Formatted table: rows UY/UQ, column groups EPI/LR/AcqR x Batch A, B, Delta."""
    index = mat_a.index.union(mat_b.index).sort_values()
    a = mat_a.reindex(index).fillna(0.0)
    b = mat_b.reindex(index).fillna(0.0)
    data: dict[tuple[str, str], Any] = {}
    for measure in config.ASSUMPTION_TYPES:
        data[(measure, config.LABEL_A)] = [float(v) for v in a[measure]]
        data[(measure, config.LABEL_B)] = [float(v) for v in b[measure]]
        data[(measure, config.LABEL_DELTA)] = [float(v) for v in (b[measure] - a[measure])]
    columns = pd.MultiIndex.from_tuples(list(data.keys()), names=["Assumption", "Scenario"])

    formatted_data: dict[tuple[str, str], Any] = {}
    for measure in config.ASSUMPTION_TYPES:
        is_money = measure == "EPI"
        for scenario in (config.LABEL_A, config.LABEL_B):
            values = data[(measure, scenario)]
            formatted_data[(measure, scenario)] = [
                ui.fmt_money(v) if is_money else ui.fmt_pct(v) for v in values
            ]
        delta_values = data[(measure, config.LABEL_DELTA)]
        formatted_data[(measure, config.LABEL_DELTA)] = [
            ui.fmt_money(v, signed=True) if is_money else ui.fmt_pp(v) for v in delta_values
        ]
    formatted = pd.DataFrame(formatted_data, index=index)
    formatted.columns = columns
    formatted.index = formatted.index.set_names(["UY", "UQ"])
    delta_cols = [(m, config.LABEL_DELTA) for m in config.ASSUMPTION_TYPES]
    return _style(formatted, delta_cols=delta_cols)


# ---------------------------------------------------------------------------
# Measure comparison (UY and FY batch comparisons)
# ---------------------------------------------------------------------------
def build_measure_comparison(rows: list[tuple[str, float, float, str]]) -> pd.io.formats.style.Styler:
    """Formatted measure rows x [Batch A, Batch B, Delta (B-A)].

    ``rows`` is a list of ``(label, batch_a_value, batch_b_value, kind)`` where
    ``kind`` is ``"money"`` or ``"pct"`` (delta shown in percentage points).
    """
    records: list[dict[str, str]] = []
    for label, value_a, value_b, kind in rows:
        delta = float(value_b) - float(value_a)
        if kind == "pct":
            record = {
                "Measure": label,
                config.LABEL_A: ui.fmt_pct(value_a),
                config.LABEL_B: ui.fmt_pct(value_b),
                config.LABEL_DELTA: ui.fmt_pp(delta),
            }
        else:
            record = {
                "Measure": label,
                config.LABEL_A: ui.fmt_money(value_a),
                config.LABEL_B: ui.fmt_money(value_b),
                config.LABEL_DELTA: ui.fmt_money(delta, signed=True),
            }
        records.append(record)
    df = pd.DataFrame(records, columns=["Measure", config.LABEL_A, config.LABEL_B, config.LABEL_DELTA])
    return _style(df, delta_cols=[config.LABEL_DELTA])


# ---------------------------------------------------------------------------
# Underwriting Year page
# ---------------------------------------------------------------------------
def build_uy_annual_table(df: pd.DataFrame | None) -> pd.io.formats.style.Styler:
    """UY index rows: EPI, EAC, UL, UY Profit, UY Profit Margin (plus Total)."""
    columns = ["UY", "EPI", "EAC", "UL", "UY Profit", "UY Profit Margin"]
    if df is None or df.empty:
        return _empty_styler(columns)
    grouped = (
        df.groupby("UY", as_index=False)[["epi", "eac", "ul", "uy_profit"]]
        .sum()
        .sort_values("UY")
    )
    records: list[dict[str, str]] = []
    for rec in grouped.itertuples(index=False):
        margin = rec.uy_profit / rec.epi if rec.epi else 0.0
        records.append(
            {
                "UY": str(int(rec.UY)),
                "EPI": ui.fmt_money(rec.epi),
                "EAC": ui.fmt_money(rec.eac),
                "UL": ui.fmt_money(rec.ul),
                "UY Profit": ui.fmt_money(rec.uy_profit),
                "UY Profit Margin": ui.fmt_pct(margin),
            }
        )
    total_epi = float(grouped["epi"].sum())
    total_profit = float(grouped["uy_profit"].sum())
    records.append(
        {
            "UY": "Total",
            "EPI": ui.fmt_money(total_epi),
            "EAC": ui.fmt_money(grouped["eac"].sum()),
            "UL": ui.fmt_money(grouped["ul"].sum()),
            "UY Profit": ui.fmt_money(total_profit),
            "UY Profit Margin": ui.fmt_pct(total_profit / total_epi if total_epi else 0.0),
        }
    )
    return _style(pd.DataFrame(records, columns=columns), bold_last_row=True)


def build_uy_grid(df: pd.DataFrame | None, measure: str) -> pd.io.formats.style.Styler:
    """Quarter grid: rows UQ, columns = UY (UY column index), plus totals."""
    if df is None or df.empty or measure not in df.columns:
        return _empty_styler(["UQ"])
    pivot = (
        df.pivot_table(index="UQ", columns="UY", values=measure, aggfunc="sum", fill_value=0.0)
        .sort_index()
        .sort_index(axis=1)
    )
    pivot.index = [f"Q{int(q)}" for q in pivot.index]
    pivot.index.name = "UQ"
    pivot.columns = [str(int(y)) for y in pivot.columns]
    pivot["Total"] = pivot.sum(axis=1)
    total_row = pivot.sum(axis=0).to_frame().T
    total_row.index = ["Total"]
    pivot = pd.concat([pivot, total_row])
    formatted = pivot.map(lambda v: ui.fmt_money(v))
    return _style(formatted, bold_last_row=True)


# ---------------------------------------------------------------------------
# Financial Year page
# ---------------------------------------------------------------------------
def build_fy_table(df_annual: pd.DataFrame | None) -> pd.io.formats.style.Styler:
    """Measures as rows, financial years as columns (FY column index) + Total."""
    measures = [
        ("GEP", "gep", "money"),
        ("GEC", "gec", "money"),
        ("GIL", "gil", "money"),
        ("FY Profit", "fy_profit", "money"),
        ("FY Profit Margin", None, "margin"),
    ]
    if df_annual is None or df_annual.empty:
        return _empty_styler(["Measure"])
    grouped = (
        df_annual.groupby("fy_year", as_index=False)[["gep", "gec", "gil", "fy_profit"]]
        .sum()
        .sort_values("fy_year")
    ).set_index("fy_year")
    years = [int(y) for y in grouped.index.tolist()]
    columns = ["Measure"] + [str(y) for y in years] + ["Total"]
    records: list[dict[str, str]] = []
    for label, col, kind in measures:
        row: dict[str, str] = {"Measure": label}
        if kind == "margin":
            for y in years:
                gep = float(grouped.loc[y, "gep"])
                row[str(y)] = ui.fmt_pct(float(grouped.loc[y, "fy_profit"]) / gep if gep else 0.0)
            total_gep = float(grouped["gep"].sum())
            row["Total"] = ui.fmt_pct(float(grouped["fy_profit"].sum()) / total_gep if total_gep else 0.0)
        else:
            for y in years:
                row[str(y)] = ui.fmt_money(float(grouped.loc[y, col]))
            row["Total"] = ui.fmt_money(float(grouped[col].sum()))
        records.append(row)
    return pd.DataFrame(records, columns=columns).style


def build_fy_quarterly_table(df_quarterly: pd.DataFrame | None) -> pd.io.formats.style.Styler:
    columns = ["FY Quarter", "GEP", "GEC", "GIL", "FY Profit"]
    if df_quarterly is None or df_quarterly.empty:
        return _empty_styler(columns)
    grouped = (
        df_quarterly.groupby(["fy_year", "fy_q", "fy_quarter"], as_index=False)[
            ["gep", "gec", "gil", "fy_profit"]
        ]
        .sum()
        .sort_values(["fy_year", "fy_q"])
    )
    records = [
        {
            "FY Quarter": str(rec.fy_quarter),
            "GEP": ui.fmt_money(rec.gep),
            "GEC": ui.fmt_money(rec.gec),
            "GIL": ui.fmt_money(rec.gil),
            "FY Profit": ui.fmt_money(rec.fy_profit),
        }
        for rec in grouped.itertuples(index=False)
    ]
    return pd.DataFrame(records, columns=columns).style


def _source_sums(df: pd.DataFrame | None, fy_year: int, uy_filter: list[int], measures: list[tuple[str, str]]) -> pd.DataFrame:
    keys = [k for k, _ in measures]
    if df is None or df.empty:
        return pd.DataFrame(columns=keys, dtype=float)
    out = df[df["fy_year"] == fy_year]
    if uy_filter:
        out = out[out["UY"].isin(uy_filter)]
    if out.empty:
        return pd.DataFrame(columns=keys, dtype=float)
    return out.groupby("UY")[keys].sum().sort_index()


def build_fy_source_table(
    source_a: pd.DataFrame | None,
    source_b: pd.DataFrame | None,
    fy_year: int,
    uy_filter: list[int],
    measures: list[tuple[str, str]],
) -> pd.io.formats.style.Styler:
    """Source of FY results by underwriting year for the selected FY.

    Rows = UY (+ Total), column groups = measure x Batch A, Batch B, Delta (B-A).
    """
    a = _source_sums(source_a, fy_year, uy_filter, measures)
    b = _source_sums(source_b, fy_year, uy_filter, measures)
    index = a.index.union(b.index).sort_values()
    if len(index) == 0:
        cols = pd.MultiIndex.from_tuples(
            [(label, scen) for _, label in measures for scen in (config.LABEL_A, config.LABEL_B, config.LABEL_DELTA)]
        )
        return pd.DataFrame(columns=cols, index=pd.Index([], name="UY")).style

    a = a.reindex(index).fillna(0.0)
    b = b.reindex(index).fillna(0.0)
    a.loc["Total"] = a.sum(axis=0)
    b.loc["Total"] = b.sum(axis=0)

    row_labels = [str(int(y)) for y in index] + ["Total"]
    data: dict[tuple[str, str], list[str]] = {}
    for key, label in measures:
        data[(label, config.LABEL_A)] = [ui.fmt_money(v) for v in a[key].tolist()]
        data[(label, config.LABEL_B)] = [ui.fmt_money(v) for v in b[key].tolist()]
        data[(label, config.LABEL_DELTA)] = [
            ui.fmt_money(float(bv) - float(av), signed=True)
            for av, bv in zip(a[key].tolist(), b[key].tolist())
        ]
    formatted = pd.DataFrame(data, index=pd.Index(row_labels, name="UY"))
    formatted.columns = pd.MultiIndex.from_tuples(
        list(data.keys()), names=["Measure", "Scenario"]
    )
    delta_cols = [(label, config.LABEL_DELTA) for _, label in measures]
    return _style(formatted, delta_cols=delta_cols, bold_last_row=True)


# ---------------------------------------------------------------------------
# Batch Administration and Data Management
# ---------------------------------------------------------------------------
def _text_or_dash(value: Any, default: str = "—") -> str:
    if value is None:
        return default
    try:
        if pd.isna(value):
            return default
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    return text if text else default


def _status_label(value: Any) -> str:
    text = "" if value is None or _text_or_dash(value, "") == "" else str(value).strip()
    return {
        config.BATCH_READY: "Ready",
        config.BATCH_FAILED: "Failed",
        config.BATCH_RUNNING: "Running",
        config.BATCH_PENDING: "Pending",
        config.RUN_SUCCESS: "Success",
        config.RUN_FAILED: "Failed",
    }.get(text, text.title() if text else "—")


def build_batch_summary_table(batches: pd.DataFrame | None) -> pd.io.formats.style.Styler:
    columns = [
        "Batch", "Description", "Status", "Source",
        "Total EPI", "UY Profit", "FY Profit", "Last run", "Run status",
    ]
    if batches is None or batches.empty:
        return _empty_styler(columns)
    records: list[dict[str, str]] = []
    for rec in batches.sort_values("batch_id").itertuples(index=False):
        records.append(
            {
                "Batch": _text_or_dash(rec.batch_name, "?"),
                "Description": _text_or_dash(rec.description),
                "Status": _status_label(rec.status),
                "Source": _text_or_dash(rec.source_label),
                "Total EPI": ui.fmt_money(rec.total_epi) if rec.n_rows_uy else "—",
                "UY Profit": ui.fmt_money(rec.total_uy_profit) if rec.n_rows_uy else "—",
                "FY Profit": ui.fmt_money(rec.total_fy_profit) if rec.n_rows_fy else "—",
                "Last run": ui.fmt_timestamp(rec.last_run_at),
                "Run status": _status_label(rec.last_run_status),
            }
        )
    df = pd.DataFrame(records, columns=columns)
    return _style(df, status_cols=["Status", "Run status"])


def build_run_log_table(log: pd.DataFrame | None) -> pd.io.formats.style.Styler:
    columns = [
        "Run", "Time", "Type", "Batch", "Trigger", "Status",
        "LOBs calc/skip", "Rows UY/FY", "Duration (ms)", "Message",
    ]
    if log is None or log.empty:
        return _empty_styler(columns)
    records: list[dict[str, str]] = []
    for rec in log.itertuples(index=False):
        run_type = str(rec.run_type)
        default_batch = "ODS inputs" if run_type == config.RUN_TYPE_ODS_LOAD else "—"
        duration = "—" if rec.duration_ms is None or pd.isna(rec.duration_ms) else ui.fmt_int(rec.duration_ms)
        records.append(
            {
                "Run": str(int(rec.run_id)),
                "Time": ui.fmt_timestamp(rec.started_at, with_seconds=True),
                "Type": config.RUN_TYPE_LABELS.get(run_type, run_type),
                "Batch": _text_or_dash(rec.batch_name, default_batch),
                "Trigger": _text_or_dash(rec.trigger_source),
                "Status": _status_label(rec.status),
                "LOBs calc/skip": f"{int(rec.lobs_processed)} / {int(rec.lobs_skipped)}",
                "Rows UY/FY": f"{int(rec.n_rows_uy):,} / {int(rec.n_rows_fy):,}",
                "Duration (ms)": duration,
                "Message": _text_or_dash(rec.message),
            }
        )
    df = pd.DataFrame(records, columns=columns)
    return _style(df, status_cols=["Status"])
