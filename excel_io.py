"""Excel template generation, ODS export and upload parsing/validation.

The upload format is a single ``.xlsx`` workbook with three sheets named
``ods_lob``, ``ods_data_nb`` and ``ods_pattern``. Parsing is strict and
side-effect free: the Data Management page previews the validated frames and
only then replaces the ODS tables.
"""
from __future__ import annotations

import io
import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable

import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

import config

SHEET_LOB = "ods_lob"
SHEET_NB = "ods_data_nb"
SHEET_PATTERN = "ods_pattern"
SHEET_INSTRUCTIONS = "Instructions"

HEADERS: dict[str, list[str]] = {
    SHEET_LOB: ["bp_code", "region", "lob", "type", "nature"],
    SHEET_NB: [
        "valuation_quarter", "valuation_round", "bp_code", "assumption_type",
        "UY", "UQ", "in_value",
    ],
    SHEET_PATTERN: [
        "valuation_quarter", "valuation_round", "bp_code", "assumption_type",
        "ri_basis", "DQ", "in_value",
    ],
}
REQUIRED_SHEETS = (SHEET_LOB, SHEET_NB, SHEET_PATTERN)

COLUMN_WIDTHS: dict[str, dict[str, int]] = {
    SHEET_LOB: {"bp_code": 12, "region": 12, "lob": 14, "type": 15, "nature": 20},
    SHEET_NB: {
        "valuation_quarter": 18, "valuation_round": 16, "bp_code": 12,
        "assumption_type": 16, "UY": 8, "UQ": 8, "in_value": 14,
    },
    SHEET_PATTERN: {
        "valuation_quarter": 18, "valuation_round": 16, "bp_code": 12,
        "assumption_type": 16, "ri_basis": 10, "DQ": 8, "in_value": 14,
    },
}

_NB_TYPE_MAP = {"epi": "EPI", "lr": "LR", "acqr": "AcqR"}
_PATTERN_TYPE_MAP = {t.lower(): t for t in config.PATTERN_TYPES}
_MAX_ERRORS = 25


def _empty(columns: list[str]) -> pd.DataFrame:
    return pd.DataFrame(columns=columns)


@dataclass
class ParsedUpload:
    """Result of parsing an uploaded workbook (validated even when errors exist)."""

    lobs: pd.DataFrame = field(default_factory=lambda: _empty(HEADERS[SHEET_LOB]))
    nb: pd.DataFrame = field(default_factory=lambda: _empty(HEADERS[SHEET_NB]))
    patterns: pd.DataFrame = field(default_factory=lambda: _empty(HEADERS[SHEET_PATTERN]))
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def counts(self) -> dict[str, int]:
        return {"lob": len(self.lobs), "nb": len(self.nb), "pattern": len(self.patterns)}


# ---------------------------------------------------------------------------
# Cell conversion helpers
# ---------------------------------------------------------------------------
def _blank(raw: Any) -> bool:
    return raw is None or (isinstance(raw, str) and raw.strip() == "")


def _to_text(raw: Any, upper: bool = False) -> str | None:
    if _blank(raw):
        return None
    text = str(raw).strip()
    return text.upper() if upper else text


def _to_int(raw: Any, lo: int | None = None, hi: int | None = None) -> int | None:
    if _blank(raw):
        return None
    if isinstance(raw, bool):
        raise ValueError("must be an integer")
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, float):
        if not math.isfinite(raw) or not raw.is_integer():
            raise ValueError("must be an integer")
        value = int(raw)
    else:
        try:
            num = float(str(raw).strip())
        except ValueError as exc:
            raise ValueError("must be an integer") from exc
        if not math.isfinite(num) or not num.is_integer():
            raise ValueError("must be an integer")
        value = int(num)
    if lo is not None and value < lo:
        raise ValueError(f"must be >= {lo}")
    if hi is not None and value > hi:
        raise ValueError(f"must be <= {hi}")
    return value


def _to_number(raw: Any, lo: float | None = None, hi: float | None = None) -> float | None:
    if _blank(raw):
        return None
    if isinstance(raw, bool):
        raise ValueError("must be a number")
    try:
        value = float(str(raw).strip()) if isinstance(raw, str) else float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("must be a number") from exc
    if not math.isfinite(value):
        raise ValueError("must be a finite number")
    if lo is not None and hi is not None and not (lo <= value <= hi):
        raise ValueError(f"must be between {lo:g} and {hi:g}")
    if lo is not None and value < lo:
        raise ValueError(f"must be >= {lo:g}")
    if hi is not None and value > hi:
        raise ValueError(f"must be <= {hi:g}")
    return value


def _to_valuation_quarter(raw: Any) -> str | None:
    text = _to_text(raw, upper=True)
    if text is None:
        return None
    if not re.match(config.VALUATION_QUARTER_PATTERN, text):
        raise ValueError("must look like 2026Q4")
    return text


def _to_choice(raw: Any, mapping: dict[str, str], expected: str) -> str | None:
    text = _to_text(raw)
    if text is None:
        return None
    if text.lower() not in mapping:
        raise ValueError(f"must be one of {expected}")
    return mapping[text.lower()]


def _field(
    errors: list[str],
    row_label: str,
    column: str,
    raw: Any,
    converter: Callable[..., Any],
    *args: Any,
    **kwargs: Any,
) -> Any:
    """Convert a cell, recording a readable error and returning None on failure."""
    try:
        value = converter(raw, *args, **kwargs)
    except ValueError as exc:
        errors.append(f"{row_label}: {column} {exc}.")
        return None
    if value is None:
        errors.append(f"{row_label}: {column} is required.")
    return value


# ---------------------------------------------------------------------------
# Workbook -> rows
# ---------------------------------------------------------------------------
def _read_sheet(
    ws: Any,
    sheet: str,
    errors: list[str],
    warnings: list[str],
) -> list[tuple[int, dict[str, Any]]]:
    """Return ``(excel_row_number, {canonical_column: raw_value})`` records."""
    columns = HEADERS[sheet]
    rows_iter = ws.iter_rows(values_only=True)
    header_index = None
    header_row_number = 0
    for idx, row in enumerate(rows_iter, start=1):
        if idx > 10:
            break
        if any(not _blank(v) for v in row):
            header_index = idx
            header_row_number = idx
            header = row
            break
    if header_index is None:
        errors.append(f"{sheet}: sheet is empty; expected a header row in row 1.")
        return []

    lookup: dict[str, int] = {}
    for i, cell in enumerate(header):
        if _blank(cell):
            continue
        key = str(cell).strip().lower()
        if key not in lookup:
            lookup[key] = i

    missing = [c for c in columns if c.lower() not in lookup]
    if missing:
        errors.append(f"{sheet}: missing required column(s): {', '.join(missing)}.")
        return []

    known = {c.lower() for c in columns} | {"id"}
    extras = sorted(
        {
            str(cell).strip()
            for cell in header
            if not _blank(cell) and str(cell).strip().lower() not in known
        }
    )
    if extras:
        warnings.append(f"{sheet}: ignored extra column(s): {', '.join(extras)}.")

    records: list[tuple[int, dict[str, Any]]] = []
    for row_number, row in enumerate(rows_iter, start=header_row_number + 1):
        if len(records) >= config.MAX_UPLOAD_ROWS:
            errors.append(
                f"{sheet}: more than {config.MAX_UPLOAD_ROWS} data rows; extra rows were ignored."
            )
            break
        values = {
            col: (row[lookup[col.lower()]] if lookup[col.lower()] < len(row) else None)
            for col in columns
        }
        if all(_blank(v) for v in values.values()):
            continue
        records.append((row_number, values))
    return records


# ---------------------------------------------------------------------------
# Sheet validation
# ---------------------------------------------------------------------------
def _parse_lob(records: list[tuple[int, dict[str, Any]]], errors: list[str]) -> pd.DataFrame:
    out: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    for row_number, values in records:
        label = f"ods_lob row {row_number}"
        bp_code = _field(errors, label, "bp_code", values["bp_code"], _to_text, upper=True)
        attrs = {
            col: _field(errors, label, col, values[col], _to_text)
            for col in ("region", "lob", "type", "nature")
        }
        if bp_code is None or any(v is None for v in attrs.values()):
            continue
        if bp_code in seen:
            errors.append(f"{label}: duplicate bp_code '{bp_code}' (first seen on row {seen[bp_code]}).")
            continue
        seen[bp_code] = row_number
        out.append({"bp_code": bp_code, **attrs})
    if not records:
        errors.append("ods_lob: at least one LOB row is required.")
    return pd.DataFrame(out, columns=HEADERS[SHEET_LOB])


def _parse_nb(
    records: list[tuple[int, dict[str, Any]]],
    lob_codes: set[str],
    errors: list[str],
) -> pd.DataFrame:
    out: list[dict[str, Any]] = []
    seen: dict[tuple, int] = {}
    for row_number, values in records:
        label = f"ods_data_nb row {row_number}"
        vq = _field(errors, label, "valuation_quarter", values["valuation_quarter"], _to_valuation_quarter)
        vr = _field(errors, label, "valuation_round", values["valuation_round"], _to_int, 1, None)
        bp = _field(errors, label, "bp_code", values["bp_code"], _to_text, upper=True)
        atype = _field(
            errors, label, "assumption_type", values["assumption_type"],
            _to_choice, _NB_TYPE_MAP, "EPI, LR or AcqR",
        )
        uy = _field(errors, label, "UY", values["UY"], _to_int, config.MIN_UY, config.MAX_UY)
        uq = _field(errors, label, "UQ", values["UQ"], _to_int, 1, config.QUARTERS_PER_YEAR)
        bounds = config.BOUNDS.get(atype) if atype else None
        if bounds is not None:
            lo, hi = bounds
            in_value = _field(errors, label, "in_value", values["in_value"], _to_number, lo, hi)
        else:
            in_value = None  # assumption_type already reported; still validate the number
            try:
                _to_number(values["in_value"])
            except ValueError as exc:
                errors.append(f"{label}: in_value {exc}.")

        if bp is not None and bp not in lob_codes:
            errors.append(f"{label}: bp_code '{bp}' is not defined in ods_lob.")
            continue
        if any(v is None for v in (vq, vr, bp, atype, uy, uq, in_value)):
            continue
        key = (vq, vr, bp, atype, uy, uq)
        if key in seen:
            errors.append(
                f"{label}: duplicate assumption row for bp_code {bp}, {atype}, {uy}Q{uq} "
                f"(first seen on row {seen[key]})."
            )
            continue
        seen[key] = row_number
        out.append(
            {
                "valuation_quarter": vq, "valuation_round": vr, "bp_code": bp,
                "assumption_type": atype, "UY": uy, "UQ": uq, "in_value": in_value,
            }
        )
    if not records:
        errors.append("ods_data_nb: at least one new-business assumption row is required.")
    return pd.DataFrame(out, columns=HEADERS[SHEET_NB])


def _parse_pattern(
    records: list[tuple[int, dict[str, Any]]],
    lob_codes: set[str],
    errors: list[str],
) -> pd.DataFrame:
    out: list[dict[str, Any]] = []
    seen: dict[tuple, int] = {}
    for row_number, values in records:
        label = f"ods_pattern row {row_number}"
        vq = _field(errors, label, "valuation_quarter", values["valuation_quarter"], _to_valuation_quarter)
        vr = _field(errors, label, "valuation_round", values["valuation_round"], _to_int, 1, None)
        bp = _field(errors, label, "bp_code", values["bp_code"], _to_text, upper=True)
        atype = _field(
            errors, label, "assumption_type", values["assumption_type"],
            _to_choice, _PATTERN_TYPE_MAP, "Written Pattern, Earned Pattern or Payment Pattern",
        )
        basis = _field(errors, label, "ri_basis", values["ri_basis"], _to_text, upper=True)
        dq = _field(errors, label, "DQ", values["DQ"], _to_int, 1, 200)
        in_value = _field(errors, label, "in_value", values["in_value"], _to_number, 0.0, None)

        if bp is not None and bp not in lob_codes:
            errors.append(f"{label}: bp_code '{bp}' is not defined in ods_lob.")
            continue
        if atype == config.EARNED_PATTERN_TYPE and basis is not None and basis != config.USED_PATTERN_BASIS:
            errors.append(
                f"{label}: Earned Pattern must use ri_basis = '{config.USED_PATTERN_BASIS}' in this demo."
            )
            continue
        if any(v is None for v in (vq, vr, bp, atype, basis, dq, in_value)):
            continue
        key = (vq, vr, bp, atype, basis, dq)
        if key in seen:
            errors.append(
                f"{label}: duplicate pattern row for bp_code {bp}, {atype}, {basis}, DQ {dq} "
                f"(first seen on row {seen[key]})."
            )
            continue
        seen[key] = row_number
        out.append(
            {
                "valuation_quarter": vq, "valuation_round": vr, "bp_code": bp,
                "assumption_type": atype, "ri_basis": basis, "DQ": dq, "in_value": in_value,
            }
        )
    if not records:
        errors.append("ods_pattern: at least one pattern row is required.")
    return pd.DataFrame(out, columns=HEADERS[SHEET_PATTERN])


def _valuation_pairs(df: pd.DataFrame, sheet: str, errors: list[str]) -> tuple[str, int] | None:
    if df.empty:
        return None
    pairs = sorted({(str(q), int(r)) for q, r in zip(df["valuation_quarter"], df["valuation_round"])})
    if len(pairs) > 1:
        listing = ", ".join(f"{q} / round {r}" for q, r in pairs[:6])
        errors.append(
            f"{sheet}: all rows must share one valuation_quarter and valuation_round (found {listing})."
        )
        return None
    return pairs[0]


# ---------------------------------------------------------------------------
# Public: parse + validate an uploaded workbook
# ---------------------------------------------------------------------------
def parse_upload(data: bytes | io.BytesIO) -> ParsedUpload:
    """Parse and validate an uploaded ODS workbook. Never raises for bad input."""
    errors: list[str] = []
    warnings: list[str] = []
    lobs_df = _empty(HEADERS[SHEET_LOB])
    nb_df = _empty(HEADERS[SHEET_NB])
    pat_df = _empty(HEADERS[SHEET_PATTERN])

    try:
        wb = load_workbook(io.BytesIO(data) if isinstance(data, (bytes, bytearray)) else data,
                           read_only=True, data_only=True)
    except Exception:
        return ParsedUpload(errors=[
            "Could not read the file. Upload an .xlsx workbook built from the ODS template."
        ])

    try:
        sheets = {str(name).strip().lower(): name for name in wb.sheetnames}
        missing_sheets = [s for s in REQUIRED_SHEETS if s not in sheets]
        if missing_sheets:
            errors.append(
                "Workbook is missing required sheet(s): " + ", ".join(missing_sheets)
                + ". Sheet names must be ods_lob, ods_data_nb and ods_pattern."
            )

        records: dict[str, list[tuple[int, dict[str, Any]]]] = {}
        for sheet in REQUIRED_SHEETS:
            if sheet in sheets:
                records[sheet] = _read_sheet(wb[sheets[sheet]], sheet, errors, warnings)
            else:
                records[sheet] = []

        raw_lobs = _parse_lob(records[SHEET_LOB], errors) if records[SHEET_LOB] or SHEET_LOB in sheets else lobs_df
        lob_codes = set(raw_lobs["bp_code"].tolist())
        raw_nb = _parse_nb(records[SHEET_NB], lob_codes, errors) if records[SHEET_NB] or SHEET_NB in sheets else nb_df
        raw_pat = _parse_pattern(records[SHEET_PATTERN], lob_codes, errors) if records[SHEET_PATTERN] or SHEET_PATTERN in sheets else pat_df

        if not raw_lobs.empty:
            lobs_df = raw_lobs
        if not raw_nb.empty:
            nb_df = raw_nb.sort_values(["bp_code", "UY", "UQ", "assumption_type"]).reset_index(drop=True)
        if not raw_pat.empty:
            pat_df = raw_pat.sort_values(["bp_code", "assumption_type", "ri_basis", "DQ"]).reset_index(drop=True)

        nb_pair = _valuation_pairs(nb_df, SHEET_NB, errors)
        pat_pair = _valuation_pairs(pat_df, SHEET_PATTERN, errors)
        if nb_pair is not None and pat_pair is not None and nb_pair != pat_pair:
            errors.append(
                "ods_data_nb and ods_pattern must use the same valuation_quarter and valuation_round "
                f"(found {nb_pair[0]} / round {nb_pair[1]} vs {pat_pair[0]} / round {pat_pair[1]})."
            )

        # Every cohort quarter needs EPI, LR and AcqR.
        if not nb_df.empty:
            grid = nb_df.groupby(["bp_code", "UY", "UQ"])["assumption_type"].agg(set)
            incomplete = 0
            for (bp, uy, uq), types in grid.items():
                missing = [m for m in config.ASSUMPTION_TYPES if m not in types]
                if missing:
                    incomplete += 1
                    if incomplete <= 8:
                        errors.append(
                            f"ods_data_nb: incomplete assumption grid for {bp} {uy}Q{uq} "
                            f"(missing {', '.join(missing)})."
                        )
            if incomplete > 8:
                errors.append(f"ods_data_nb: … and {incomplete - 8} more incomplete cohort rows.")

            # Every bp_code with new business needs a complete Earned Pattern.
            for bp in sorted(nb_df["bp_code"].unique()):
                earned = pat_df[
                    (pat_df["bp_code"] == bp)
                    & (pat_df["assumption_type"] == config.EARNED_PATTERN_TYPE)
                    & (pat_df["ri_basis"] == config.USED_PATTERN_BASIS)
                ]
                if earned.empty:
                    errors.append(
                        f"ods_pattern: missing {config.EARNED_PATTERN_TYPE} for bp_code {bp} "
                        f"(ri_basis = '{config.USED_PATTERN_BASIS}'; required because {bp} has new business)."
                    )
                    continue
                total = float(earned["in_value"].sum())
                if abs(total - 1.0) > config.PATTERN_SUM_TOLERANCE:
                    errors.append(
                        f"ods_pattern: {config.EARNED_PATTERN_TYPE} for bp_code {bp} sums to "
                        f"{total:.6f}; it must equal 1.0."
                    )
    finally:
        wb.close()

    if len(errors) > _MAX_ERRORS:
        extra = len(errors) - _MAX_ERRORS
        errors = errors[:_MAX_ERRORS] + [f"… and {extra} more error(s)."]

    return ParsedUpload(lobs=lobs_df, nb=nb_df, patterns=pat_df, errors=errors, warnings=warnings)


# ---------------------------------------------------------------------------
# Workbook builders
# ---------------------------------------------------------------------------
HEADER_FILL = PatternFill("solid", fgColor="1F3864")
HEADER_FONT = Font(bold=True, color="FFFFFF", size=11)
TITLE_FONT = Font(bold=True, color="1F3864", size=16)
SECTION_FONT = Font(bold=True, color="1F3864", size=12)
BODY_FONT = Font(color="1F2937", size=10)
THIN_BORDER = Border(bottom=Side(style="thin", color="D0D7E2"))


def _write_data_sheet(wb: Workbook, sheet: str, rows: list[list[Any]] | None = None) -> None:
    ws = wb.create_sheet(sheet)
    columns = HEADERS[sheet]
    ws.append(columns)
    for idx in range(1, len(columns) + 1):
        cell = ws.cell(row=1, column=idx)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="left", vertical="center")
        ws.column_dimensions[get_column_letter(idx)].width = COLUMN_WIDTHS[sheet].get(columns[idx - 1], 14)
    ws.row_dimensions[1].height = 22
    if rows:
        for row in rows:
            ws.append(row)
    ws.freeze_panes = "A2"


def _write_instructions(wb: Workbook, title: str, intro: list[str]) -> None:
    ws = wb.create_sheet(SHEET_INSTRUCTIONS, 0)
    ws.column_dimensions["A"].width = 130
    ws["A1"] = title
    ws["A1"].font = TITLE_FONT
    ws.row_dimensions[1].height = 24
    row = 3
    for line in intro:
        ws.cell(row=row, column=1, value=line).font = BODY_FONT
        ws.cell(row=row, column=1).alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[row].height = 32 if len(line) > 110 else 16
        row += 1

    sections = [
        ("Sheet ods_lob — one row per line of business", [
            "bp_code (required, unique): business plan code, e.g. ABAA.",
            "region, lob, type, nature (required): classification used by the sidebar filters.",
        ]),
        ("Sheet ods_data_nb — new-business assumptions", [
            "valuation_quarter (required): e.g. 2026Q4. valuation_round (required): integer >= 1.",
            "bp_code (required): must exist in ods_lob.",
            "assumption_type (required): EPI, LR or AcqR. EPI is in USD 000; LR and AcqR are decimals (0.5 = 50%).",
            "UY (required): underwriting year, e.g. 2027. UQ (required): underwriting quarter, 1 to 4.",
            "in_value (required): EPI >= 0, 0 <= LR <= 2, 0 <= AcqR <= 1.",
            "Every bp_code / UY / UQ cohort must have exactly one EPI, one LR and one AcqR row.",
        ]),
        ("Sheet ods_pattern — development patterns", [
            "valuation_quarter, valuation_round, bp_code (required): must match ods_data_nb (single valuation basis per upload).",
            "assumption_type (required): Written Pattern, Earned Pattern or Payment Pattern.",
            "ri_basis (required): use ALL. Earned Pattern must use ri_basis = ALL.",
            "DQ (required): development quarter, integer 1 to 200. in_value (required): factor >= 0.",
            "Earned Pattern is used by the engine and must sum to 1.0 for every bp_code with new business.",
            "Written Pattern and Payment Pattern are stored for completeness but are not used by the engine yet.",
        ]),
        ("Validation and loading rules", [
            "Only the sheets ods_lob, ods_data_nb and ods_pattern are read; the id column is managed by the database and is optional.",
            "A single upload must use one valuation_quarter and valuation_round across ods_data_nb and ods_pattern.",
            "Loading replaces the raw ODS tables only after the whole workbook passes validation.",
            "Existing batches keep their own input snapshots. To use a new upload, create a batch from ODS on Batch Administration.",
        ]),
    ]
    for heading, bullets in sections:
        ws.cell(row=row, column=1, value=heading).font = SECTION_FONT
        row += 1
        for bullet in bullets:
            cell = ws.cell(row=row, column=1, value="•  " + bullet)
            cell.font = BODY_FONT
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            ws.row_dimensions[row].height = 30 if len(bullet) > 110 else 16
            row += 1
        row += 1


def build_template_workbook() -> bytes:
    """Blank, formatted workbook with header rows and an Instructions sheet."""
    wb = Workbook()
    wb.remove(wb.active)
    _write_instructions(
        wb,
        "Reinsurance Business Plan — ODS input template",
        [
            "Complete the three data sheets, save as .xlsx and upload the file on Data Management → Upload inputs.",
            "Keep the sheet names and header rows unchanged, start data on row 2 and do not add total rows.",
            "The workbook is validated in full before any database table is changed.",
        ],
    )
    for sheet in REQUIRED_SHEETS:
        _write_data_sheet(wb, sheet)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def build_current_data_workbook(
    lobs: pd.DataFrame,
    nb: pd.DataFrame,
    patterns: pd.DataFrame,
) -> bytes:
    """Export the current ODS rows in the upload format (edit, then re-upload)."""
    wb = Workbook()
    wb.remove(wb.active)
    for sheet, df in ((SHEET_LOB, lobs), (SHEET_NB, nb), (SHEET_PATTERN, patterns)):
        rows: list[list[Any]] = []
        columns = HEADERS[sheet]
        if df is not None and not df.empty:
            for rec in df.reindex(columns=columns).itertuples(index=False, name=None):
                row: list[Any] = []
                for value in rec:
                    if value is None:
                        row.append(None)
                        continue
                    try:
                        if pd.isna(value):
                            row.append(None)
                            continue
                    except (TypeError, ValueError):
                        pass
                    if hasattr(value, "item"):
                        try:
                            value = value.item()
                        except (ValueError, AttributeError):
                            pass
                    row.append(value)
                rows.append(row)
        _write_data_sheet(wb, sheet, rows)
    _write_instructions(
        wb,
        "Reinsurance Business Plan — current ODS inputs",
        [
            "This workbook contains the current raw ODS tables. Edit the data sheets and upload the file on Data Management → Upload inputs.",
            "The sheet names, headers and validation rules are identical to the blank template.",
            "Loading replaces the raw ODS tables; existing batches keep their snapshots.",
        ],
    )
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
