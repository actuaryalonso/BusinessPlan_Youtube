"""Excel template generation and validation for data uploads.

Download flow
    ``build_template(batch_id)`` returns an .xlsx workbook with sheets
    ``Instructions``, ``ods_lob``, ``ods_data_nb`` and ``ods_pattern``.  It can
    be blank (headers only for the data sheets) or prefilled from an existing
    batch.

Upload flow
    ``parse_upload(file_bytes)`` validates the workbook and returns a
    :class:`ParsedUpload` with normalised DataFrames.  It raises ``ValueError``
    with a user-facing message when the workbook is invalid, so that nothing
    is written for a partially valid file.
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import db
from config import (
    ASSUMPTION_TYPE_MAP,
    ASSUMPTION_TYPES,
    DEFAULT_RI_BASIS,
    EARNED_PATTERN,
    LOB_COLUMNS,
    QUARTER_REGEX,
    SHEET_DATA_NB,
    SHEET_INSTRUCTIONS,
    SHEET_LOB,
    SHEET_PATTERN,
    make_batch_name,
)

# Column headers used in the workbook (ods_data_nb / ods_pattern mirror ODS names).
DATA_TEMPLATE_COLUMNS = [
    "valuation_quarter", "valuation_round", "bp_code", "assumption_type",
    "UY", "UQ", "in_value",
]
PATTERN_TEMPLATE_COLUMNS = [
    "valuation_quarter", "valuation_round", "bp_code", "assumption_type",
    "ri_basis", "DQ", "in_value",
]

_DATA_REQUIRED = ["valuation_quarter", "valuation_round", "bp_code", "assumption_type", "uy", "uq", "in_value"]
_PATTERN_REQUIRED = ["valuation_quarter", "valuation_round", "bp_code", "assumption_type", "dq", "in_value"]


@dataclass
class ParsedUpload:
    """A validated upload, ready to be written to the ODS tables."""

    quarter: str
    valuation_round: int
    lob_df: pd.DataFrame
    data_nb_df: pd.DataFrame
    pattern_df: pd.DataFrame
    warnings: list[str] = field(default_factory=list)

    @property
    def batch_name(self) -> str:
        return make_batch_name(self.quarter, self.valuation_round)

    @property
    def bp_codes(self) -> list[str]:
        return sorted(self.data_nb_df["bp_code"].unique().tolist())

    @property
    def uy_values(self) -> list[int]:
        return sorted(int(v) for v in self.data_nb_df["uy"].unique().tolist())

    @property
    def pattern_sums(self) -> dict[str, float]:
        sums = self.pattern_df.groupby("bp_code")["in_value"].sum()
        return {str(k): float(v) for k, v in sums.items()}

    @property
    def dq_counts(self) -> dict[str, int]:
        counts = self.pattern_df.groupby("bp_code")["dq"].nunique()
        return {str(k): int(v) for k, v in counts.items()}


# ---------------------------------------------------------------------------
# Template generation
# ---------------------------------------------------------------------------
def _instructions_rows() -> list[tuple[str, str]]:
    return [
        (
            "Purpose",
            "Input template for the reinsurer business plan model "
            "(ODS inputs -> Python engine -> DWD results -> ADS views -> Streamlit).",
        ),
        (
            "Workflow",
            "1) Edit the sheets in this workbook. "
            "2) Open Data Management -> Upload inputs and upload the file. "
            "3) Run calculation for the batch. "
            "4) Review the Business Plan, Underwriting Year and Financial Year pages.",
        ),
        (
            "Batch identity",
            "Each upload covers exactly one batch: valuation_quarter (format YYYYQn, e.g. 2026Q4) "
            "and valuation_round (integer >= 1). The batch label is '<quarter> R<round>'. "
            "Uploading creates the batch if it does not exist; otherwise it replaces that batch's inputs. "
            "Other batches are not touched.",
        ),
        (
            "Sheet ods_data_nb",
            "Required columns: valuation_quarter, valuation_round, bp_code, assumption_type, UY, UQ, in_value. "
            "assumption_type must be EPI, LR or AcqR (LR and AcqR are decimals: 0.60 = 60%). "
            "UQ must be 1-4. Every (bp_code, UY, UQ) needs all three assumptions. Values must be non-negative.",
        ),
        (
            "Sheet ods_pattern",
            "Required columns: valuation_quarter, valuation_round, bp_code, assumption_type, ri_basis, DQ, in_value. "
            "Only rows with assumption_type = 'Earned Pattern' are used; Written Pattern and Payment Pattern are ignored. "
            "ri_basis defaults to ALL if blank. DQ is the development quarter; DQ 1 is the underwriting quarter itself. "
            "The Earned Pattern is applied to EPI by underwriting quarter: "
            "FY = UY + FLOOR((UQ - 1 + DQ - 1) / 4). The weights for each bp_code should sum to 1.0.",
        ),
        (
            "Sheet ods_lob",
            "Columns: bp_code, region, lob, type, nature. Existing LOBs are listed. "
            "Add rows to introduce a new bp_code. Rows present in this sheet are inserted or updated by bp_code; "
            "leave the sheet with headers only to keep the current LOB master unchanged.",
        ),
        (
            "Replace / ignore rules",
            "Upload replaces all ods_data_nb rows for the target batch and all Earned Pattern rows for the target batch. "
            "Non-earned pattern rows in the file are ignored. Invalid files are rejected as a whole.",
        ),
        (
            "Validation",
            "Sheets must be named ods_lob, ods_data_nb and ods_pattern. "
            "Duplicate keys, blank required cells, non-numeric values, negative values and incomplete assumptions are rejected.",
        ),
        (
            "After upload",
            "The batch status becomes 'Pending calculation'. Run the calculation on the Data Management page "
            "to refresh DWD results and ADS views.",
        ),
    ]


def _style_workbook(writer: pd.ExcelWriter) -> None:
    header_fill = PatternFill("solid", fgColor="1F4E78")
    header_font = Font(bold=True, color="FFFFFF")
    widths = {
        SHEET_INSTRUCTIONS: [26, 110],
        SHEET_LOB: [12, 14, 14, 16, 20],
        SHEET_DATA_NB: [17, 16, 12, 17, 9, 9, 14],
        SHEET_PATTERN: [17, 16, 12, 17, 11, 9, 14],
    }
    for sheet_name, ws in writer.sheets.items():
        for cell in ws[1]:
            if cell.value is not None:
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal="left", vertical="center")
        ws.freeze_panes = "A2"
        if sheet_name == SHEET_INSTRUCTIONS:
            for row in ws.iter_rows(min_row=2, max_row=ws.max_row, min_col=2, max_col=2):
                for cell in row:
                    cell.alignment = Alignment(wrap_text=True, vertical="top")
            for row in ws.iter_rows(min_row=2, max_row=ws.max_row, min_col=1, max_col=1):
                for cell in row:
                    cell.font = Font(bold=True)
                    cell.alignment = Alignment(vertical="top")
        for idx, width in enumerate(widths.get(sheet_name, []), start=1):
            ws.column_dimensions[get_column_letter(idx)].width = width


def build_template(batch_id: int | None = None) -> bytes:
    """Build the Excel input template, optionally prefilled from a batch."""
    lob_df = db.read_sql(
        """
        SELECT bp_code, region, lob, `type` AS `type`, nature
        FROM ads_lob_dim
        ORDER BY bp_code
        """
    )

    if batch_id is not None:
        batch = db.read_sql(
            "SELECT batch_name, valuation_quarter, valuation_round FROM ods_batch WHERE batch_id = :id",
            {"id": batch_id},
        )
        if batch.empty:
            raise ValueError(f"Batch {batch_id} does not exist.")
        quarter = str(batch.iloc[0]["valuation_quarter"])
        valuation_round = int(batch.iloc[0]["valuation_round"])
        params = {"q": quarter, "r": valuation_round}
        data_df = db.read_sql(
            """
            SELECT valuation_quarter, valuation_round, bp_code, assumption_type,
                   UY AS `UY`, UQ AS `UQ`, in_value
            FROM ods_data_nb
            WHERE valuation_quarter = :q AND valuation_round = :r
            ORDER BY bp_code, UY, UQ, FIELD(assumption_type, 'EPI', 'LR', 'AcqR')
            """,
            params,
        )
        pattern_df = db.read_sql(
            """
            SELECT valuation_quarter, valuation_round, bp_code, assumption_type,
                   ri_basis, DQ AS `DQ`, in_value
            FROM ods_pattern
            WHERE valuation_quarter = :q AND valuation_round = :r
              AND LOWER(TRIM(assumption_type)) = 'earned pattern'
            ORDER BY bp_code, DQ
            """,
            params,
        )
    else:
        data_df = pd.DataFrame(columns=DATA_TEMPLATE_COLUMNS)
        pattern_df = pd.DataFrame(columns=PATTERN_TEMPLATE_COLUMNS)

    lob_out = lob_df.reindex(columns=LOB_COLUMNS)
    data_out = data_df.reindex(columns=DATA_TEMPLATE_COLUMNS)
    pattern_out = pattern_df.reindex(columns=PATTERN_TEMPLATE_COLUMNS)

    instructions = pd.DataFrame(_instructions_rows(), columns=["Topic", "Guidance"])

    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        instructions.to_excel(writer, sheet_name=SHEET_INSTRUCTIONS, index=False)
        lob_out.to_excel(writer, sheet_name=SHEET_LOB, index=False)
        data_out.to_excel(writer, sheet_name=SHEET_DATA_NB, index=False)
        pattern_out.to_excel(writer, sheet_name=SHEET_PATTERN, index=False)
        _style_workbook(writer)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# Upload validation
# ---------------------------------------------------------------------------
def _row_list(df: pd.DataFrame, mask: pd.Series, limit: int = 5) -> str:
    """Human-friendly Excel row numbers (header is row 1) for a boolean mask."""
    rows = [int(idx) + 2 for idx in df.index[mask.fillna(False)]]
    shown = ", ".join(str(r) for r in rows[:limit])
    if len(rows) > limit:
        shown += f", ... ({len(rows)} rows in total)"
    return f"row(s) {shown}" if rows else "unknown rows"


def _clean_text(series: pd.Series) -> pd.Series:
    return series.map(lambda v: "" if pd.isna(v) else str(v).strip())


def _prepare_sheet(df: pd.DataFrame, required: list[str], sheet_name: str) -> pd.DataFrame:
    out = df.copy()
    out.columns = [str(c).strip().lower() for c in out.columns]
    missing = [c for c in required if c not in out.columns]
    if missing:
        raise ValueError(
            f"Sheet '{sheet_name}' is missing required column(s): {', '.join(missing)}."
        )
    return out.dropna(how="all").copy()


def _validate_lobs(raw: pd.DataFrame) -> pd.DataFrame:
    if raw is None or raw.empty:
        return pd.DataFrame(columns=LOB_COLUMNS)

    df = raw.copy()
    for col in LOB_COLUMNS:
        df[col] = _clean_text(df[col])
    df["bp_code"] = df["bp_code"].str.upper()

    blank = (df[LOB_COLUMNS] == "").any(axis=1)
    if blank.any():
        raise ValueError(
            "Sheet 'ods_lob': bp_code, region, lob, type and nature are all required "
            f"({_row_list(df, blank)})."
        )

    duplicated = df["bp_code"].duplicated(keep=False)
    if duplicated.any():
        raise ValueError(
            f"Sheet 'ods_lob': duplicate bp_code values at {_row_list(df, duplicated)}."
        )

    return df[LOB_COLUMNS].reset_index(drop=True)


def _validate_data_nb(raw: pd.DataFrame) -> tuple[pd.DataFrame, str, int]:
    df = raw.copy()

    df["bp_code"] = _clean_text(df["bp_code"]).str.upper()
    blank = df["bp_code"] == ""
    if blank.any():
        raise ValueError(f"Sheet 'ods_data_nb': bp_code is blank at {_row_list(df, blank)}.")

    quarter = _clean_text(df["valuation_quarter"]).str.upper()
    bad_quarter = ~quarter.str.fullmatch(QUARTER_REGEX.pattern)
    if bad_quarter.any():
        raise ValueError(
            "Sheet 'ods_data_nb': valuation_quarter must look like 2026Q4 "
            f"({_row_list(df, bad_quarter)})."
        )

    valuation_round = pd.to_numeric(df["valuation_round"], errors="coerce")
    bad_round = (
        valuation_round.isna()
        | ~np.isfinite(valuation_round.astype(float))
        | ((valuation_round % 1) != 0)
        | (valuation_round < 1)
    )
    if bad_round.any():
        raise ValueError(
            "Sheet 'ods_data_nb': valuation_round must be a positive whole number "
            f"({_row_list(df, bad_round)})."
        )
    valuation_round = valuation_round.astype(int)

    pairs = pd.DataFrame({"q": quarter, "r": valuation_round}).drop_duplicates()
    if len(pairs) > 1:
        found = ", ".join(f"{r.q} R{r.r}" for r in pairs.itertuples(index=False))
        raise ValueError(
            "Sheet 'ods_data_nb' must contain exactly one batch (valuation_quarter, "
            f"valuation_round). Found: {found}."
        )
    target_quarter = str(pairs.iloc[0]["q"])
    target_round = int(pairs.iloc[0]["r"])

    raw_type = _clean_text(df["assumption_type"])
    canonical_type = raw_type.str.lower().map(ASSUMPTION_TYPE_MAP)
    bad_type = canonical_type.isna()
    if bad_type.any():
        found = ", ".join(sorted(set(raw_type[bad_type].tolist()))[:5])
        raise ValueError(
            "Sheet 'ods_data_nb': assumption_type must be EPI, LR or AcqR "
            f"(found '{found}' at {_row_list(df, bad_type)})."
        )

    for col, label in (("uy", "UY"), ("uq", "UQ"), ("in_value", "in_value")):
        df[col] = pd.to_numeric(df[col], errors="coerce")
        bad = df[col].isna() | ~np.isfinite(df[col].astype(float))
        if bad.any():
            raise ValueError(
                f"Sheet 'ods_data_nb': {label} must be a finite number at {_row_list(df, bad)}."
            )

    bad_uy = ((df["uy"] % 1) != 0) | (df["uy"] <= 0)
    if bad_uy.any():
        raise ValueError(
            f"Sheet 'ods_data_nb': UY must be a positive whole number at {_row_list(df, bad_uy)}."
        )
    bad_uq = ((df["uq"] % 1) != 0) | (df["uq"] < 1) | (df["uq"] > 4)
    if bad_uq.any():
        raise ValueError(
            f"Sheet 'ods_data_nb': UQ must be 1, 2, 3 or 4 at {_row_list(df, bad_uq)}."
        )
    negative = df["in_value"] < 0
    if negative.any():
        raise ValueError(
            "Sheet 'ods_data_nb': EPI, LR and AcqR must be non-negative "
            f"({_row_list(df, negative)})."
        )

    out = pd.DataFrame(
        {
            "valuation_quarter": target_quarter,
            "valuation_round": target_round,
            "bp_code": df["bp_code"],
            "assumption_type": canonical_type,
            "uy": df["uy"].astype(int),
            "uq": df["uq"].astype(int),
            "in_value": df["in_value"].astype(float),
        },
        index=df.index,
    )

    duplicated = out.duplicated(["bp_code", "assumption_type", "uy", "uq"], keep=False)
    if duplicated.any():
        raise ValueError(
            "Sheet 'ods_data_nb': duplicate rows for the same bp_code, assumption_type, "
            f"UY and UQ at {_row_list(out, duplicated)}."
        )

    combinations = out.groupby(["bp_code", "uy", "uq"])["assumption_type"].agg(lambda s: set(s))
    incomplete = combinations[combinations.map(lambda s: s != set(ASSUMPTION_TYPES))]
    if not incomplete.empty:
        examples = []
        for (bp_code, uy, uq), types in list(incomplete.items())[:5]:
            missing = [t for t in ASSUMPTION_TYPES if t not in types]
            examples.append(f"{bp_code} UY {uy} UQ {uq} missing {', '.join(missing)}")
        raise ValueError(
            "Sheet 'ods_data_nb': every (bp_code, UY, UQ) needs EPI, LR and AcqR. "
            + "; ".join(examples)
            + "."
        )

    return (
        out[["valuation_quarter", "valuation_round", "bp_code", "assumption_type", "uy", "uq", "in_value"]]
        .reset_index(drop=True),
        target_quarter,
        target_round,
    )


def _validate_pattern(
    raw: pd.DataFrame,
    target_quarter: str,
    target_round: int,
    data_bp_codes: list[str],
    warnings: list[str],
) -> pd.DataFrame:
    df = raw.copy()

    pattern_type = _clean_text(df["assumption_type"]).str.lower()
    earned_mask = pattern_type == EARNED_PATTERN.lower()
    ignored = int((~earned_mask).sum())
    if ignored:
        warnings.append(
            f"Ignored {ignored} non-Earned Pattern row(s) in ods_pattern "
            "(Written Pattern and Payment Pattern are not used)."
        )
    df = df[earned_mask].copy()
    if df.empty:
        raise ValueError(
            "Sheet 'ods_pattern' must contain at least one row with assumption_type = "
            f"'{EARNED_PATTERN}'."
        )

    df["bp_code"] = _clean_text(df["bp_code"]).str.upper()
    blank = df["bp_code"] == ""
    if blank.any():
        raise ValueError(f"Sheet 'ods_pattern': bp_code is blank at {_row_list(df, blank)}.")

    quarter = _clean_text(df["valuation_quarter"]).str.upper()
    bad_quarter = ~quarter.str.fullmatch(QUARTER_REGEX.pattern)
    if bad_quarter.any():
        raise ValueError(
            "Sheet 'ods_pattern': valuation_quarter must look like 2026Q4 "
            f"({_row_list(df, bad_quarter)})."
        )

    valuation_round = pd.to_numeric(df["valuation_round"], errors="coerce")
    bad_round = (
        valuation_round.isna()
        | ~np.isfinite(valuation_round.astype(float))
        | ((valuation_round % 1) != 0)
        | (valuation_round < 1)
    )
    if bad_round.any():
        raise ValueError(
            "Sheet 'ods_pattern': valuation_round must be a positive whole number "
            f"({_row_list(df, bad_round)})."
        )
    valuation_round = valuation_round.astype(int)

    mismatch = (quarter != target_quarter) | (valuation_round != target_round)
    if mismatch.any():
        raise ValueError(
            "Sheet 'ods_pattern': Earned Pattern rows must belong to the same batch as "
            f"ods_data_nb ({target_quarter} R{target_round}); mismatch at {_row_list(df, mismatch)}."
        )

    if "ri_basis" in df.columns:
        ri_basis = _clean_text(df["ri_basis"]).str.upper()
        ri_basis = ri_basis.where(ri_basis != "", DEFAULT_RI_BASIS)
    else:
        ri_basis = pd.Series(DEFAULT_RI_BASIS, index=df.index)

    for col, label in (("dq", "DQ"), ("in_value", "in_value")):
        df[col] = pd.to_numeric(df[col], errors="coerce")
        bad = df[col].isna() | ~np.isfinite(df[col].astype(float))
        if bad.any():
            raise ValueError(
                f"Sheet 'ods_pattern': {label} must be a finite number at {_row_list(df, bad)}."
            )

    bad_dq = ((df["dq"] % 1) != 0) | (df["dq"] < 1)
    if bad_dq.any():
        raise ValueError(
            f"Sheet 'ods_pattern': DQ must be a whole number >= 1 at {_row_list(df, bad_dq)}."
        )
    negative = df["in_value"] < 0
    if negative.any():
        raise ValueError(
            f"Sheet 'ods_pattern': Earned Pattern weights must be non-negative at {_row_list(df, negative)}."
        )

    out = pd.DataFrame(
        {
            "valuation_quarter": target_quarter,
            "valuation_round": target_round,
            "bp_code": df["bp_code"],
            "assumption_type": EARNED_PATTERN,
            "ri_basis": ri_basis,
            "dq": df["dq"].astype(int),
            "in_value": df["in_value"].astype(float),
        },
        index=df.index,
    )

    duplicated = out.duplicated(["bp_code", "dq"], keep=False)
    if duplicated.any():
        raise ValueError(
            f"Sheet 'ods_pattern': duplicate Earned Pattern DQ for a bp_code at {_row_list(out, duplicated)}."
        )

    missing_pattern = sorted(set(data_bp_codes) - set(out["bp_code"]))
    if missing_pattern:
        raise ValueError(
            "Sheet 'ods_pattern': missing Earned Pattern rows for bp_code(s): "
            + ", ".join(missing_pattern)
            + "."
        )

    unused_pattern = sorted(set(out["bp_code"]) - set(data_bp_codes))
    if unused_pattern:
        warnings.append(
            "Earned Pattern rows exist for bp_code(s) with no ods_data_nb rows and will not be "
            "used in the calculation: " + ", ".join(unused_pattern) + "."
        )

    sums = out.groupby("bp_code")["in_value"].sum()
    for bp_code, total in sums.items():
        if abs(float(total) - 1.0) > 1e-6:
            warnings.append(
                f"Earned Pattern for {bp_code} sums to {float(total):.4f} (expected 1.0)."
            )

    return (
        out[
            [
                "valuation_quarter", "valuation_round", "bp_code", "assumption_type",
                "ri_basis", "dq", "in_value",
            ]
        ]
        .reset_index(drop=True)
    )


def parse_upload(file_bytes: bytes) -> ParsedUpload:
    """Validate an uploaded workbook and return normalised tables.

    Raises ValueError with a user-facing message when the workbook is invalid.
    """
    if not file_bytes:
        raise ValueError("The uploaded file is empty.")

    try:
        sheets = pd.read_excel(io.BytesIO(file_bytes), sheet_name=None, engine="openpyxl")
    except Exception as exc:  # noqa: BLE001 - any reader error is a user-facing problem
        raise ValueError(f"Could not read the uploaded Excel file: {exc}") from exc

    sheet_map: dict[str, pd.DataFrame] = {}
    for name, df in sheets.items():
        key = str(name).strip().lower()
        if key not in sheet_map:
            sheet_map[key] = df

    if SHEET_DATA_NB.lower() not in sheet_map:
        raise ValueError(
            f"Missing sheet '{SHEET_DATA_NB}' in the uploaded workbook. Use the downloaded template."
        )
    if SHEET_PATTERN.lower() not in sheet_map:
        raise ValueError(
            f"Missing sheet '{SHEET_PATTERN}' in the uploaded workbook. Use the downloaded template."
        )

    warnings: list[str] = []

    lob_raw = sheet_map.get(SHEET_LOB.lower())
    if lob_raw is not None:
        lob_prepared = _prepare_sheet(lob_raw, LOB_COLUMNS, SHEET_LOB)
    else:
        lob_prepared = pd.DataFrame(columns=LOB_COLUMNS)
    lob_df = _validate_lobs(lob_prepared)

    data_prepared = _prepare_sheet(sheet_map[SHEET_DATA_NB.lower()], _DATA_REQUIRED, SHEET_DATA_NB)
    if data_prepared.empty:
        raise ValueError(f"Sheet '{SHEET_DATA_NB}' contains no data rows.")
    data_nb_df, target_quarter, target_round = _validate_data_nb(data_prepared)

    pattern_prepared = _prepare_sheet(sheet_map[SHEET_PATTERN.lower()], _PATTERN_REQUIRED, SHEET_PATTERN)
    if pattern_prepared.empty:
        raise ValueError(f"Sheet '{SHEET_PATTERN}' contains no data rows.")
    pattern_df = _validate_pattern(
        pattern_prepared,
        target_quarter,
        target_round,
        sorted(data_nb_df["bp_code"].unique().tolist()),
        warnings,
    )

    existing_lobs = db.read_sql("SELECT bp_code FROM ads_lob_dim")
    existing_codes = set(existing_lobs["bp_code"].astype(str).str.strip().str.upper().tolist())
    uploaded_codes = set(lob_df["bp_code"].tolist()) if not lob_df.empty else set()
    unknown = sorted(set(data_nb_df["bp_code"].unique().tolist()) - (existing_codes | uploaded_codes))
    if unknown:
        raise ValueError(
            "Unknown bp_code(s) in ods_data_nb: " + ", ".join(unknown)
            + ". Add them to the ods_lob sheet (bp_code, region, lob, type, nature) and upload again."
        )

    return ParsedUpload(
        quarter=target_quarter,
        valuation_round=target_round,
        lob_df=lob_df,
        data_nb_df=data_nb_df,
        pattern_df=pattern_df,
        warnings=warnings,
    )
