"""Excel template generation and upload validation for ODS inputs.

Template sheets mirror the three ODS input tables (ods_lob, ods_data_nb,
ods_pattern). Uploaded workbooks are parsed and validated in memory; no
database writes happen here.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any, Iterable

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

import config

QUARTER_RE = r"^\d{4}Q[1-4]$"
QUARTER_PATTERN = re.compile(QUARTER_RE)

LOB_COLS = ["bp_code", "region", "lob", "type", "nature"]
DATA_COLS = [
    "valuation_quarter",
    "valuation_round",
    "bp_code",
    "assumption_type",
    "uy",
    "uq",
    "in_value",
]
PATTERN_COLS = [
    "valuation_quarter",
    "valuation_round",
    "bp_code",
    "assumption_type",
    "ri_basis",
    "dq",
    "in_value",
]

DATA_HEADERS = [
    "valuation_quarter",
    "valuation_round",
    "bp_code",
    "assumption_type",
    "UY",
    "UQ",
    "in_value",
]
PATTERN_HEADERS = [
    "valuation_quarter",
    "valuation_round",
    "bp_code",
    "assumption_type",
    "ri_basis",
    "DQ",
    "in_value",
]

_ASSUMPTION_MAP = {
    "epi": "EPI",
    "lr": "LR",
    "acqr": "AcqR",
}
_PATTERN_MAP = {
    "written pattern": "Written Pattern",
    "written": "Written Pattern",
    "earned pattern": "Earned Pattern",
    "earned": "Earned Pattern",
    "payment pattern": "Payment Pattern",
    "payment": "Payment Pattern",
}


@dataclass
class ParsedUpload:
    """Validated (or partially validated) workbook contents."""

    lob: pd.DataFrame = field(
        default_factory=lambda: pd.DataFrame(columns=LOB_COLS)
    )
    data_nb: pd.DataFrame = field(
        default_factory=lambda: pd.DataFrame(columns=DATA_COLS)
    )
    pattern: pd.DataFrame = field(
        default_factory=lambda: pd.DataFrame(columns=PATTERN_COLS)
    )
    has_lob: bool = False
    has_data: bool = False
    has_pattern: bool = False
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def found_sheets(self) -> list[str]:
        names = []
        if self.has_lob:
            names.append("ods_lob")
        if self.has_data:
            names.append("ods_data_nb")
        if self.has_pattern:
            names.append("ods_pattern")
        return names


# ---------------------------------------------------------------------------
# Small parsing helpers
# ---------------------------------------------------------------------------
def _is_blank(value: Any) -> bool:
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        return False
    if isinstance(value, str) and not value.strip():
        return True
    return False


def _clean_str(series: pd.Series) -> pd.Series:
    return series.map(lambda v: None if _is_blank(v) else str(v).strip())


def _normalise_columns(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out.columns = [str(col).strip().lower() for col in out.columns]
    return out


def _parse_int_column(series: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Return (nullable Int64 values, bad_mask). Blanks are bad."""
    values: list[Any] = []
    bad: list[bool] = []
    for value in series:
        if _is_blank(value):
            values.append(pd.NA)
            bad.append(True)
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            values.append(pd.NA)
            bad.append(True)
            continue
        if not math.isfinite(number) or not number.is_integer():
            values.append(pd.NA)
            bad.append(True)
        else:
            values.append(int(number))
            bad.append(False)
    return (
        pd.array(values, dtype="Int64"),
        pd.Series(bad, index=series.index, dtype=bool),
    )


def _parse_float_column(series: pd.Series) -> tuple[pd.Series, pd.Series]:
    values: list[Any] = []
    bad: list[bool] = []
    for value in series:
        if _is_blank(value):
            values.append(pd.NA)
            bad.append(True)
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            values.append(pd.NA)
            bad.append(True)
            continue
        if not math.isfinite(number):
            values.append(pd.NA)
            bad.append(True)
        else:
            values.append(number)
            bad.append(False)
    return (
        pd.array(values, dtype="Float64"),
        pd.Series(bad, index=series.index, dtype=bool),
    )


def _row_refs(df: pd.DataFrame, mask: pd.Series, limit: int = 3) -> str:
    rows = [int(v) for v in df.loc[mask.fillna(False), "__row__"].tolist()]
    if not rows:
        return "no rows"
    shown = ", ".join(str(row) for row in rows[:limit])
    suffix = f" (+{len(rows) - limit} more)" if len(rows) > limit else ""
    word = "row" if len(rows) == 1 else "rows"
    return f"{word} {shown}{suffix}"


def _clean_sheet(
    raw: pd.DataFrame,
    required: list[str],
    sheet_name: str,
    errors: list[str],
) -> pd.DataFrame | None:
    df = _normalise_columns(raw)
    missing = [col for col in required if col not in df.columns]
    if missing:
        errors.append(
            f"{sheet_name}: missing required column(s): {', '.join(missing)}."
        )
        return None
    df = df.copy()
    df["__row__"] = range(2, len(df) + 2)
    # Drop fully blank rows (across the required columns) while keeping Excel row numbers.
    blank_rows = df[required].apply(lambda col: col.map(_is_blank)).all(axis=1)
    return df.loc[~blank_rows].reset_index(drop=True)


# ---------------------------------------------------------------------------
# Sheet parsers
# ---------------------------------------------------------------------------
def _parse_lob_sheet(raw: pd.DataFrame, errors: list[str]) -> pd.DataFrame:
    df = _clean_sheet(raw, LOB_COLS, "ods_lob", errors)
    if df is None:
        return pd.DataFrame(columns=LOB_COLS)
    if df.empty:
        return pd.DataFrame(columns=LOB_COLS)

    out = df[["__row__"]].copy()
    for col in LOB_COLS:
        out[col] = _clean_str(df[col])
    out["bp_code"] = out["bp_code"].map(
        lambda v: None if v is None else str(v).strip().upper()
    )
    for col in LOB_COLS:
        missing_mask = out[col].isna() | (out[col].astype(str).str.len() == 0)
        if missing_mask.any():
            errors.append(
                f"ods_lob: '{col}' is required ({_row_refs(out, missing_mask)})."
            )
    dup_mask = out["bp_code"].notna() & out.duplicated(subset=["bp_code"], keep=False)
    if dup_mask.any():
        errors.append(
            f"ods_lob: duplicate bp_code values ({_row_refs(out, dup_mask)})."
        )
    return out[LOB_COLS].reset_index(drop=True)


def _parse_data_sheet(
    raw: pd.DataFrame,
    target_quarter: str,
    target_round: int,
    errors: list[str],
) -> pd.DataFrame:
    df = _clean_sheet(raw, DATA_COLS, "ods_data_nb", errors)
    if df is None:
        return pd.DataFrame(columns=DATA_COLS)
    if df.empty:
        return pd.DataFrame(columns=DATA_COLS)

    out = df[["__row__"]].copy()
    out["valuation_quarter"] = _clean_str(df["valuation_quarter"]).map(
        lambda v: None if v is None else str(v).upper()
    )
    out["valuation_round"], bad_round = _parse_int_column(df["valuation_round"])
    out["bp_code"] = _clean_str(df["bp_code"]).map(
        lambda v: None if v is None else str(v).strip().upper()
    )
    raw_type = _clean_str(df["assumption_type"])
    out["assumption_type"] = raw_type.map(
        lambda v: None if v is None else _ASSUMPTION_MAP.get(v.lower())
    )
    out["uy"], bad_uy = _parse_int_column(df["uy"])
    out["uq"], bad_uq = _parse_int_column(df["uq"])
    out["in_value"], bad_value = _parse_float_column(df["in_value"])

    # valuation_quarter
    valid_q = out["valuation_quarter"].notna() & out[
        "valuation_quarter"
    ].str.match(QUARTER_RE)
    if (~valid_q).any():
        errors.append(
            "ods_data_nb: valuation_quarter must look like 2026Q4 "
            f"({_row_refs(out, ~valid_q)})."
        )
    # integers
    if bad_round.any():
        errors.append(
            f"ods_data_nb: valuation_round must be a whole number ({_row_refs(out, bad_round)})."
        )
    if bad_uy.any():
        errors.append(
            f"ods_data_nb: UY must be a whole number ({_row_refs(out, bad_uy)})."
        )
    if bad_uq.any():
        errors.append(
            f"ods_data_nb: UQ must be a whole number ({_row_refs(out, bad_uq)})."
        )
    if bad_value.any():
        errors.append(
            f"ods_data_nb: in_value must be numeric ({_row_refs(out, bad_value)})."
        )
    # strings
    for col in ("bp_code", "assumption_type"):
        mask = out[col].isna()
        if mask.any():
            errors.append(
                f"ods_data_nb: '{col}' is required or not a valid value "
                f"(allowed assumption_type: EPI, LR, AcqR) ({_row_refs(out, mask)})."
            )
    # ranges
    valid_uy = ~bad_uy & out["uy"].notna()
    uy_range_bad = valid_uy & ~out["uy"].between(config.MIN_UY, config.MAX_UY).fillna(False)
    if uy_range_bad.any():
        errors.append(
            f"ods_data_nb: UY must be between {config.MIN_UY} and {config.MAX_UY} "
            f"({_row_refs(out, uy_range_bad)})."
        )
    valid_uq = ~bad_uq & out["uq"].notna()
    uq_range_bad = valid_uq & ~out["uq"].between(1, 4).fillna(False)
    if uq_range_bad.any():
        errors.append(
            f"ods_data_nb: UQ must be between 1 and 4 ({_row_refs(out, uq_range_bad)})."
        )
    negative_mask = ~bad_value & (out["in_value"] < 0).fillna(False)
    if negative_mask.any():
        errors.append(
            f"ods_data_nb: in_value cannot be negative ({_row_refs(out, negative_mask)})."
        )
    # target batch
    comparable = valid_q & ~bad_round & out["valuation_round"].notna()
    mismatch = comparable & (
        (out["valuation_quarter"] != target_quarter)
        | (out["valuation_round"] != target_round)
    )
    if mismatch.any():
        found = sorted(
            {
                f"{row['valuation_quarter']} R{int(row['valuation_round'])}"
                for _, row in out.loc[mismatch, ["valuation_quarter", "valuation_round"]].iterrows()
            }
        )
        errors.append(
            f"ods_data_nb: all rows must belong to target batch "
            f"{target_quarter} R{target_round}; found {', '.join(found)} "
            f"({_row_refs(out, mismatch)})."
        )
    # duplicates
    key_ok = valid_q & ~bad_round & out["bp_code"].notna() & out["assumption_type"].notna() & valid_uy & valid_uq
    dup = key_ok & out.duplicated(
        subset=[
            "valuation_quarter",
            "valuation_round",
            "bp_code",
            "assumption_type",
            "uy",
            "uq",
        ],
        keep=False,
    )
    if dup.any():
        errors.append(
            f"ods_data_nb: duplicate rows for the same batch/bp_code/UY/UQ/assumption_type "
            f"({_row_refs(out, dup)})."
        )
    # each (bp_code, UY, UQ) needs EPI, LR and AcqR
    key_cols = ["bp_code", "uy", "uq"]
    complete_mask = out["bp_code"].notna() & valid_uy & valid_uq
    complete = out.loc[complete_mask, ["__row__", *key_cols, "assumption_type"]]
    if not complete.empty:
        groups = complete.groupby(key_cols, dropna=True)
        incomplete_keys: list[str] = []
        incomplete_rows: list[int] = []
        for (bp_code, uy, uq), grp in groups:
            present = set(grp["assumption_type"].dropna().tolist())
            missing = [t for t in config.ASSUMPTION_TYPES if t not in present]
            if missing:
                incomplete_keys.append(
                    f"{bp_code} UY {int(uy)} Q{int(uq)} missing {', '.join(missing)}"
                )
                incomplete_rows.extend(int(v) for v in grp["__row__"].tolist())
        if incomplete_keys:
            shown = "; ".join(incomplete_keys[:3])
            more = f" (+{len(incomplete_keys) - 3} more)" if len(incomplete_keys) > 3 else ""
            errors.append(
                f"ods_data_nb: every UY/UQ needs EPI, LR and AcqR — {shown}{more} "
                f"(rows near {', '.join(str(r) for r in sorted(set(incomplete_rows))[:5])})."
            )

    clean = out[DATA_COLS].reset_index(drop=True)
    return clean


def _parse_pattern_sheet(
    raw: pd.DataFrame,
    target_quarter: str,
    target_round: int,
    errors: list[str],
    warnings: list[str],
) -> pd.DataFrame:
    df = _clean_sheet(raw, PATTERN_COLS, "ods_pattern", errors)
    if df is None:
        return pd.DataFrame(columns=PATTERN_COLS)
    if df.empty:
        return pd.DataFrame(columns=PATTERN_COLS)

    out = df[["__row__"]].copy()
    out["valuation_quarter"] = _clean_str(df["valuation_quarter"]).map(
        lambda v: None if v is None else str(v).upper()
    )
    out["valuation_round"], bad_round = _parse_int_column(df["valuation_round"])
    out["bp_code"] = _clean_str(df["bp_code"]).map(
        lambda v: None if v is None else str(v).strip().upper()
    )
    raw_type = _clean_str(df["assumption_type"])
    out["assumption_type"] = raw_type.map(
        lambda v: None if v is None else _PATTERN_MAP.get(v.lower())
    )
    out["ri_basis"] = _clean_str(df["ri_basis"]).map(
        lambda v: None if v is None else str(v).strip().upper()
    )
    out["dq"], bad_dq = _parse_int_column(df["dq"])
    out["in_value"], bad_value = _parse_float_column(df["in_value"])

    valid_q = out["valuation_quarter"].notna() & out[
        "valuation_quarter"
    ].str.match(QUARTER_RE)
    if (~valid_q).any():
        errors.append(
            "ods_pattern: valuation_quarter must look like 2026Q4 "
            f"({_row_refs(out, ~valid_q)})."
        )
    if bad_round.any():
        errors.append(
            f"ods_pattern: valuation_round must be a whole number ({_row_refs(out, bad_round)})."
        )
    if bad_dq.any():
        errors.append(
            f"ods_pattern: DQ must be a whole number ({_row_refs(out, bad_dq)})."
        )
    if bad_value.any():
        errors.append(
            f"ods_pattern: in_value must be numeric ({_row_refs(out, bad_value)})."
        )
    for col in ("bp_code", "assumption_type", "ri_basis"):
        mask = out[col].isna()
        if mask.any():
            errors.append(
                f"ods_pattern: '{col}' is required or not a valid value "
                f"(assumption_type: Written Pattern, Earned Pattern, Payment Pattern) "
                f"({_row_refs(out, mask)})."
            )
    valid_dq = ~bad_dq & out["dq"].notna()
    dq_bad = valid_dq & ~out["dq"].between(1, 100000).fillna(False)
    if dq_bad.any():
        errors.append(
            f"ods_pattern: DQ must be at least 1 ({_row_refs(out, dq_bad)})."
        )
    negative_mask = ~bad_value & (out["in_value"] < 0).fillna(False)
    if negative_mask.any():
        errors.append(
            f"ods_pattern: in_value cannot be negative ({_row_refs(out, negative_mask)})."
        )
    comparable = valid_q & ~bad_round & out["valuation_round"].notna()
    mismatch = comparable & (
        (out["valuation_quarter"] != target_quarter)
        | (out["valuation_round"] != target_round)
    )
    if mismatch.any():
        found = sorted(
            {
                f"{row['valuation_quarter']} R{int(row['valuation_round'])}"
                for _, row in out.loc[mismatch, ["valuation_quarter", "valuation_round"]].iterrows()
            }
        )
        errors.append(
            f"ods_pattern: all rows must belong to target batch "
            f"{target_quarter} R{target_round}; found {', '.join(found)} "
            f"({_row_refs(out, mismatch)})."
        )
    key_ok = valid_q & ~bad_round & out["bp_code"].notna() & out["assumption_type"].notna() & out["ri_basis"].notna() & valid_dq
    dup = key_ok & out.duplicated(
        subset=[
            "valuation_quarter",
            "valuation_round",
            "bp_code",
            "assumption_type",
            "ri_basis",
            "dq",
        ],
        keep=False,
    )
    if dup.any():
        errors.append(
            "ods_pattern: duplicate rows for the same batch/bp_code/assumption_type/"
            f"ri_basis/DQ ({_row_refs(out, dup)})."
        )

    # Earned Pattern sum preview (warnings, not hard errors unless normalisation is off)
    earned = out.loc[
        (out["assumption_type"] == config.EARNED_PATTERN)
        & (out["ri_basis"] == config.PATTERN_RI_BASIS)
        & ~bad_dq
        & ~bad_value
        & out["bp_code"].notna()
    ]
    if not earned.empty:
        for bp_code, grp in earned.groupby("bp_code", sort=True):
            total = float(grp["in_value"].astype(float).sum())
            if abs(total - 1.0) > config.PATTERN_SUM_TOLERANCE:
                if total <= 0:
                    errors.append(
                        f"ods_pattern: Earned Pattern for {bp_code} must have a "
                        f"positive total (currently {total:.6g})."
                    )
                elif config.NORMALIZE_EARNED_PATTERN:
                    warnings.append(
                        f"Earned Pattern for {bp_code} sums to {total:.6g} instead of "
                        f"1.0. The engine will rescale it proportionally and record "
                        f"a warning in the run log."
                    )
                else:
                    errors.append(
                        f"ods_pattern: Earned Pattern for {bp_code} sums to "
                        f"{total:.6g}; expected 1.0."
                    )
    return out[PATTERN_COLS].reset_index(drop=True)


# ---------------------------------------------------------------------------
# Public parser
# ---------------------------------------------------------------------------
def parse_upload(
    content: bytes,
    target_quarter: str,
    target_round: int,
    known_bp_codes: Iterable[str],
) -> ParsedUpload:
    """Parse and validate an uploaded template workbook for a target batch."""
    result = ParsedUpload()
    target_quarter = str(target_quarter).strip().upper()
    target_round = int(target_round)

    try:
        sheets = pd.read_excel(
            BytesIO(content), sheet_name=None, dtype=object, engine="openpyxl"
        )
    except Exception as exc:
        result.errors.append(f"Could not read the Excel workbook: {exc}")
        return result

    normalised = {str(name).strip().lower(): frame for name, frame in sheets.items()}
    result.has_lob = "ods_lob" in normalised
    result.has_data = "ods_data_nb" in normalised
    result.has_pattern = "ods_pattern" in normalised

    if not (result.has_lob or result.has_data or result.has_pattern):
        result.errors.append(
            "No recognised sheets found. Expected at least one of: ods_lob, "
            "ods_data_nb, ods_pattern."
        )
        return result

    if result.has_lob:
        result.lob = _parse_lob_sheet(normalised["ods_lob"], result.errors)
    if result.has_data:
        result.data_nb = _parse_data_sheet(
            normalised["ods_data_nb"],
            target_quarter,
            target_round,
            result.errors,
        )
    if result.has_pattern:
        result.pattern = _parse_pattern_sheet(
            normalised["ods_pattern"],
            target_quarter,
            target_round,
            result.errors,
            result.warnings,
        )

    # Empty sheets are left unchanged (a blank template can be partially filled).
    has_rows = False
    for sheet_name, present, frame in (
        ("ods_lob", result.has_lob, result.lob),
        ("ods_data_nb", result.has_data, result.data_nb),
        ("ods_pattern", result.has_pattern, result.pattern),
    ):
        if not present:
            continue
        if frame.empty:
            result.warnings.append(
                f"{sheet_name}: sheet has no data rows and will be left unchanged."
            )
        else:
            has_rows = True
    if not has_rows:
        result.errors.append(
            "Workbook contains no data rows. Fill at least one of ods_lob, "
            "ods_data_nb or ods_pattern before uploading."
        )

    # ---- known bp_codes (existing dimensions + any uploaded ods_lob) -------
    known = {str(code).strip().upper() for code in known_bp_codes}
    if result.has_lob and not result.lob.empty:
        known |= set(result.lob["bp_code"].dropna().astype(str).tolist())

    for sheet_name, frame in (
        ("ods_data_nb", result.data_nb),
        ("ods_pattern", result.pattern),
    ):
        if frame.empty or "bp_code" not in frame.columns:
            continue
        codes = frame["bp_code"].dropna().astype(str)
        unknown = sorted(set(codes) - known)
        if unknown:
            result.errors.append(
                f"{sheet_name}: bp_code(s) not defined in ods_lob (or the uploaded "
                f"ods_lob sheet): {', '.join(unknown)}."
            )

    # ---- Earned Pattern must exist for every uploaded data bp_code --------
    if result.has_data and result.has_pattern and not result.data_nb.empty and not result.pattern.empty:
        data_codes = set(result.data_nb["bp_code"].dropna().astype(str))
        pattern_earned = result.pattern[
            (result.pattern["assumption_type"] == config.EARNED_PATTERN)
            & (result.pattern["ri_basis"] == config.PATTERN_RI_BASIS)
        ]
        earned_codes = set(pattern_earned["bp_code"].dropna().astype(str))
        missing = sorted(data_codes - earned_codes)
        if missing:
            result.errors.append(
                f"ods_pattern: missing '{config.EARNED_PATTERN}' rows with "
                f"ri_basis '{config.PATTERN_RI_BASIS}' for bp_code(s): "
                f"{', '.join(missing)}."
            )

    # ---- partial upload hint ----------------------------------------------
    if result.has_data and not result.has_pattern:
        result.warnings.append(
            "The workbook has no ods_pattern sheet; the batch's existing pattern "
            "rows will be kept."
        )
    if result.has_pattern and not result.has_data:
        result.warnings.append(
            "The workbook has no ods_data_nb sheet; the batch's existing assumption "
            "rows will be kept."
        )

    # De-duplicate messages while preserving order.
    result.errors = list(dict.fromkeys(result.errors))
    result.warnings = list(dict.fromkeys(result.warnings))
    return result


# ---------------------------------------------------------------------------
# Excel template builder
# ---------------------------------------------------------------------------
_HEADER_FILL = PatternFill("solid", fgColor="17324D")
_HEADER_FONT = Font(bold=True, color="FFFFFF", size=11)
_TITLE_FONT = Font(bold=True, size=16, color="17324D")
_SUBTITLE_FONT = Font(bold=True, size=11, color="17324D")
_BODY_FONT = Font(size=10, color="263545")


def _write_table_sheet(
    wb: Workbook,
    title: str,
    headers: list[str],
    df: pd.DataFrame | None,
    internal_cols: list[str],
    validations: dict[str, str] | None = None,
) -> None:
    ws = wb.create_sheet(title)
    ws.append(headers)
    for cell in ws[1]:
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 22
    ws.freeze_panes = "A2"

    if df is not None and not df.empty:
        for record in df.reindex(columns=internal_cols).itertuples(index=False, name=None):
            values = []
            for value in record:
                if _is_blank(value):
                    values.append(None)
                elif hasattr(value, "item"):
                    values.append(value.item())
                else:
                    values.append(value)
            ws.append(values)

    last_row = max(ws.max_row, 1)
    last_col = len(headers)
    ws.auto_filter.ref = f"A1:{get_column_letter(last_col)}{last_row}"

    # Column widths from the widest value (header or data), capped.
    for idx, header in enumerate(headers, start=1):
        max_len = len(str(header))
        for (cell,) in ws.iter_rows(min_row=2, min_col=idx, max_col=idx):
            if cell.value is not None:
                max_len = max(max_len, len(str(cell.value)))
        ws.column_dimensions[get_column_letter(idx)].width = min(max(max_len + 3, 12), 42)

    # Optional dropdowns for a better upload experience.
    if validations:
        for header, formula in validations.items():
            if header not in headers:
                continue
            col_letter = get_column_letter(headers.index(header) + 1)
            dv = DataValidation(
                type="list",
                formula1=formula,
                allow_blank=True,
                showDropDown=False,
            )
            dv.error = "Please choose a value from the list."
            dv.errorTitle = "Invalid value"
            ws.add_data_validation(dv)
            dv.add(f"{col_letter}2:{col_letter}5000")


def _write_instructions(wb: Workbook) -> None:
    ws = wb.active
    ws.title = "Instructions"
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 4
    ws.column_dimensions["B"].width = 118

    lines: list[tuple[str, str]] = [
        ("title", "Reinsurance Business Plan — Input Template"),
        (
            "body",
            "Use this workbook to upload ODS inputs for one valuation batch. "
            "Keep the sheet names and column headers unchanged. Blank rows are ignored.",
        ),
        ("blank", ""),
        ("subtitle", "Sheets"),
        ("body", "• ods_lob — line-of-business dimensions: bp_code, region, lob, type, nature."),
        ("body", "• ods_data_nb — assumptions per bp_code, UY and UQ: EPI, LR and AcqR."),
        ("body", "• ods_pattern — premium earning patterns per bp_code, assumption_type, ri_basis and DQ."),
        ("blank", ""),
        ("subtitle", "Rules"),
        ("body", "• valuation_quarter must look like 2026Q4; valuation_round is a positive whole number."),
        ("body", "• Every row in ods_data_nb and ods_pattern must belong to the target batch selected on the Upload tab."),
        ("body", "• ods_data_nb: assumption_type is EPI, LR or AcqR; UQ is 1–4; each bp_code / UY / UQ needs all three assumptions."),
        ("body", "• ods_pattern: assumption_type is Written Pattern, Earned Pattern or Payment Pattern; DQ starts at 1."),
        ("body", "• Earned Pattern (ri_basis = ALL) is required for each bp_code with assumptions. It should sum to 1.0 across DQ."),
        ("body", "• If an Earned Pattern does not sum to 1.0, the calculation engine rescales it proportionally and records a warning in the run log."),
        ("body", "• Written Pattern and Payment Pattern are optional for this demo and are not used by the calculation engine."),
        ("blank", ""),
        ("subtitle", "How to upload"),
        ("body", "1. Edit the sheets (or start from a blank template and fill them in)."),
        ("body", "2. Open Data Management → Upload inputs."),
        ("body", "3. Select the target batch and upload this workbook; fix any validation errors shown."),
        ("body", "4. Apply the upload, then run the calculation (or tick the option to run it automatically)."),
        ("blank", ""),
        ("body", "Values are proportions expressed as decimals: LR = 0.60 means 60%; AcqR = 0.20 means 20%."),
    ]

    row = 2
    for kind, text in lines:
        cell = ws.cell(row=row, column=2, value=text)
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        if kind == "title":
            cell.font = _TITLE_FONT
            ws.row_dimensions[row].height = 26
        elif kind == "subtitle":
            cell.font = _SUBTITLE_FONT
        elif kind == "body":
            cell.font = _BODY_FONT
        row += 1


def build_template(
    lobs_df: pd.DataFrame | None = None,
    data_df: pd.DataFrame | None = None,
    pattern_df: pd.DataFrame | None = None,
) -> bytes:
    """Build an Excel template. Pass None frames for a blank (headers-only) file."""
    wb = Workbook()
    _write_instructions(wb)

    _write_table_sheet(
        wb,
        "ods_lob",
        LOB_COLS,
        lobs_df,
        LOB_COLS,
    )
    _write_table_sheet(
        wb,
        "ods_data_nb",
        DATA_HEADERS,
        data_df,
        DATA_COLS,
        validations={
            "assumption_type": '"EPI,LR,AcqR"',
            "UQ": '"1,2,3,4"',
        },
    )
    _write_table_sheet(
        wb,
        "ods_pattern",
        PATTERN_HEADERS,
        pattern_df,
        PATTERN_COLS,
        validations={
            "assumption_type": '"Written Pattern,Earned Pattern,Payment Pattern"',
        },
    )

    wb.properties.title = "Reinsurance Business Plan — Input Template"
    wb.properties.creator = "Business Plan Model"
    stream = BytesIO()
    wb.save(stream)
    return stream.getvalue()
